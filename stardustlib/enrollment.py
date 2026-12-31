"""기기 등록(enrollment)과 구버전 자격증명 자동 이행.

CLI(`stardustfs enroll`)와 GUI 첫 실행 화면, 데몬 기동 시 v1 저장소 이행이 공유한다.
계정 이메일/비밀번호는 다루지 않는다. 키 백업 암호는 ``KeyPrompts`` 콜백으로만 받는다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from stardustlib import client_state, key_setup
from stardustlib.auth_client import AuthClient
from stardustlib.credential_store import CredentialStore
from stardustlib.device_manager import _get_local_ip, _get_os_info
from stardustlib.exceptions import (
    AuthenticationError,
    EnrollmentError,
    InvalidServerUrlError,
    KeyBackupError,
    ServerUpdateRequiredError,
)
from stardustlib.file_util import write_json_atomic

logger = logging.getLogger(__name__)

_CLIENT_VERSION = "mvp16-security-hardening"
# 등록 응답이 유실됐을 때 같은 코드를 같은 nonce로 다시 보내기 위한 보관 시간(코드 수명 10분 + 여유)
_NONCE_TTL_SECONDS = 15 * 60


def _nonce_path(metadata_db: str) -> str:
    return metadata_db + ".enroll-nonce.json"


def _code_digest(code: str) -> str:
    normalised = "".join(ch for ch in code.upper() if ch.isalnum())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def _load_nonce(metadata_db: str, code: str) -> str:
    """직전 시도가 결과 불명(네트워크 오류/5xx)으로 끝난 같은 코드면 그 nonce를 재사용한다.

    코드 자체는 저장하지 않고 해시만 둔다. 없거나 오래됐으면 새 nonce를 만든다.
    """
    try:
        with open(_nonce_path(metadata_db), encoding="utf-8") as f:
            data = json.load(f)
        if (
            data.get("code_sha256") == _code_digest(code)
            and time.time() - float(data.get("at", 0)) < _NONCE_TTL_SECONDS
        ):
            return str(data["nonce"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return str(uuid.uuid4())


def _save_nonce(metadata_db: str, code: str, nonce: str) -> None:
    try:
        with open(_nonce_path(metadata_db), "w", encoding="utf-8") as f:
            json.dump({"code_sha256": _code_digest(code), "nonce": nonce,
                       "at": time.time()}, f)
    except OSError as e:
        logger.warning("등록 nonce 저장 실패(재시도 보호 없음): %s", e)


def _clear_nonce(metadata_db: str) -> None:
    try:
        os.remove(_nonce_path(metadata_db))
    except OSError:
        pass


@dataclass
class EnrollResult:
    """등록 결과. 키 단계가 실패해도 기기 등록 자체는 성공으로 남는다."""

    device_id: str
    user_id: str
    key_status: str | None = None  # created | restored | unchanged | None(미수행)
    key_error: str | None = None  # 키 단계 실패 사유(등록 코드는 이미 소모됨)
    key_error_code: str = ""  # KeyBackupError.code


def server_url_of(config: dict) -> str | None:
    server = config.get("server")
    return server.get("url") if isinstance(server, dict) else None


def normalise_server_url(url: str) -> str:
    """사용자가 입력한 서버 주소를 정규화한다(스킴 생략 → https, 끝 슬래시 제거).

    daemon 은 https 주소만 받는다(config_loader). http 는 루프백(개발·테스트)만 허용한다.

    Raises:
        InvalidServerUrlError: 호스트가 없거나 https 가 아닌 주소.
    """
    text = url.strip()
    if "://" not in text:
        text = "https://" + text
    text = text.rstrip("/")
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
        _ = parts.port  # 숫자가 아니면 ValueError
    except ValueError as e:
        raise InvalidServerUrlError(f"서버 주소가 올바르지 않습니다: {url}") from e
    local = host in ("127.0.0.1", "localhost", "::1")
    if not host or any(ch.isspace() for ch in text) or not (
        parts.scheme == "https" or (parts.scheme == "http" and local)
    ):
        raise InvalidServerUrlError(f"서버 주소가 올바르지 않습니다: {url}")
    return text


def _update_server(config_path: str, **values) -> None:
    """config.json의 ``server`` 섹션에서 주어진 필드만 갱신한다(다른 필드 보존)."""
    with open(config_path, encoding="utf-8") as f:
        data = json.load(f)
    server = data.get("server")
    if not isinstance(server, dict):
        server = {"device_name": "unknown"}
    if all(server.get(k) == v for k, v in values.items()):
        return
    server.update(values)
    data["server"] = server
    write_json_atomic(config_path, data)


def set_server_url(config_path: str, url: str) -> None:
    """config.json의 ``server.url`` 만 갱신한다(다른 필드 보존)."""
    _update_server(config_path, url=url)


def set_device_name(config_path: str, name: str) -> None:
    """웹에서 정한 기기 이름을 ``server.device_name`` 에 맞춘다(다른 필드 보존)."""
    _update_server(config_path, device_name=name)


def _connection_address(config: dict) -> str:
    port = (config.get("p2p") or {}).get("port", 9090)
    return f"{_get_local_ip()}:{port}"


def _open_auth(config: dict, server_url: str | None) -> AuthClient:
    url = server_url or server_url_of(config)
    if not url:
        raise EnrollmentError("server.url 이 설정되어 있지 않습니다(--server 필요)")
    return AuthClient(url, credential_store=CredentialStore(config["metadata_db"]))


async def _exchange(auth: AuthClient, config: dict, code: str) -> dict:
    """등록 코드를 기기 토큰으로 바꾼다(응답 유실에 대비해 nonce를 보존한다)."""
    db = config["metadata_db"]
    nonce = _load_nonce(db, code)
    # 결과를 알 수 없는 실패(네트워크/5xx)에 대비해 시도 전에 nonce를 남긴다.
    _save_nonce(db, code, nonce)
    try:
        info = await auth.enroll(
            code,
            os_info=_get_os_info(),
            connection_address=_connection_address(config),
            client_version=_CLIENT_VERSION,
            client_nonce=nonce,
        )
    except (EnrollmentError, ServerUpdateRequiredError):
        _clear_nonce(db)  # 서버가 명확히 거부함 → 재사용할 nonce 없음
        raise
    _clear_nonce(db)
    return info


async def exchange_code(config: dict, code: str) -> dict:
    """등록 코드만 교환한다(키는 이어지는 별도 단계에서 정한다 — GUI 등록).

    반환: ``{"device_id", "device_name", "backup_exists", "has_data"}``. 예외는
    enroll_device 와 같다.
    """
    auth = _open_auth(config, None)
    try:
        info = await _exchange(auth, config, code)
        return {
            "device_id": auth.device_id or "",
            "device_name": auth.device_name or "",
            "backup_exists": bool((info.get("key_backup") or {}).get("exists")),
            "has_data": bool((info.get("metadata") or {}).get("version")),
        }
    finally:
        await auth.close()


async def enroll_device(
    config: dict, code: str, prompts: key_setup.KeyPrompts,
    server_url: str | None = None,
) -> EnrollResult:
    """등록 코드를 교환하고 키를 결정한다(생성 또는 복원).

    Raises:
        EnrollmentError: 코드 무효/만료/속도 제한.
        ServerUpdateRequiredError: 서버가 /enroll 을 모름(서버 업데이트 필요).
        AuthenticationError: 네트워크 오류 등.
    """
    auth = _open_auth(config, server_url)
    try:
        info = await _exchange(auth, config, code)
        result = EnrollResult(auth.device_id or "", auth.user_id or "")
        key_file = config.get("key_file")
        if not key_file:
            result.key_error = "config 에 key_file 이 없어 키 설정을 건너뛰었습니다"
            return result
        try:
            result.key_status = await key_setup.provision_key(
                auth, key_file, info.get("key_backup") or {}, prompts
            )
            client_state.set_state(config["metadata_db"], client_state.KEY, None)
        except (KeyBackupError, AuthenticationError) as e:
            logger.error("키 설정 실패(기기 등록은 완료): %s", e)
            result.key_error = str(e)
            result.key_error_code = getattr(e, "code", "")
        return result
    finally:
        await auth.close()


async def migrate_if_needed(
    auth: AuthClient, config: dict, key_file: str | None = None
) -> bool:
    """v1 저장소를 발견하면 자동 이행한다. 성공(기기 토큰 확보) 여부를 반환한다.

    1. ``POST /auth/device-migrate`` 로 Legacy refresh를 Device_Token으로 바꾼다
       (성공 시 저장소가 v2로 다시 쓰이고 email/key_password가 지워진다).
    2. 이 한 번에 한해, v1 저장소에 있던 키 백업 암호로 서버 백업을 v2로 승격한다
       (로컬 키와 일치할 때만, 실패해도 이행은 성공).
    3. 구버전 비밀을 메모리에서 버린다.
    이행 실패(401/404 등)면 False를 반환하며 등록 코드 입력이 필요하다.
    """
    if not auth.has_legacy_credentials:
        return False
    server = config.get("server") or {}
    try:
        await auth.migrate_legacy(
            name=server.get("device_name", "unknown"),
            os_info=_get_os_info(),
            connection_address=_connection_address(config),
        )
    except ServerUpdateRequiredError:
        logger.error(
            "서버가 /auth/device-migrate 를 지원하지 않습니다(404). 서버 업데이트가 "
            "필요하거나 이행이 종료되었습니다. 등록 코드로 다시 등록하세요"
        )
        auth.discard_legacy()
        return False
    except (AuthenticationError, EnrollmentError) as e:
        logger.warning("자동 이행 실패(%s). 등록 코드로 다시 등록하세요", e)
        auth.discard_legacy()
        return False

    key_password = auth.legacy_key_password
    auth.discard_legacy()
    if key_password and key_file and os.path.exists(key_file):
        await key_setup.upgrade_after_migration(auth, key_file, key_password)
    logger.info("구버전 자격증명을 기기 토큰으로 이행했습니다")
    return True
