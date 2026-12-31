"""마스터키 설정: 등록 시 생성/복원, 명시적 교체, 백업 암호 변경, v1→v2 승격.

키 결정은 기기 등록 시 한 번만 한다(design 6장). 기동 때 자동 생성·업로드·복원은 하지
않는다. 모든 서버 쓰기는 조건부(``If-None-Match: *`` / ``If-Match``)이며 서버 백업은
v2 형식만 새로 쓴다(``key_backup_engine``).

키 백업 암호는 호출마다 콜백으로 입력받아 메모리에서만 쓰고 디스크·로그·설정에 남기지
않는다(Q6). 서버 저장소 API(`/sync/key`)는 인증된 기기 토큰으로 호출한다.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from stardustlib.credential_store import _restrict_permissions
from stardustlib.exceptions import (
    AuthenticationError,
    IntegrityError,
    KeyBackupError,
    KeyBackupPreconditionError,
)
from stardustlib.key_backup_engine import KeyBackupEngine, blob_format
from stardustlib.key_check import require_match, server_sample

logger = logging.getLogger(__name__)

_TIMEOUT = 10.0
_MAX_PASSWORD_ATTEMPTS = 3
MIN_PASSWORD_LEN = 8  # 새 키 백업 암호의 최소 길이(CLI·GUI 공용)
KEY_SIZE = 32


@dataclass(frozen=True)
class BackupInfo:
    """서버 키 백업의 버전·해시·형식."""

    version: int
    sha256: str
    format: int


@dataclass
class KeyPrompts:
    """사용자 입력 콜백 묶음. UI(CLI/GUI)가 채운다. 취소는 예외로 알린다."""

    new_password: Callable[[], str]  # 새 백업 암호(확인 입력 포함)
    password: Callable[[], str]  # 기존 백업 암호
    confirm_replace: Callable[[], bool] = lambda: False  # 로컬 키 교체 확인


# --- 로컬 키 파일 ---


def write_key_file_atomic(path: str, key: bytes) -> None:
    """키 파일을 임시 파일 기록 → fsync → os.replace 로 원자적으로 쓴다(소유자 전용)."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    _restrict_permissions(tmp)
    try:
        os.replace(tmp, path)
    except OSError:
        # 교체 실패 시 기존 키 파일은 그대로 두고 임시 파일만 치운다.
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    _restrict_permissions(path)


def preserve_key_file(path: str) -> str:
    """기존 키 파일을 ``<path>.bak-YYYYmmddHHMMSS`` 로 이름 변경해 보존하고 새 경로를 반환한다."""
    stamp = time.strftime("%Y%m%d%H%M%S")
    backup = f"{path}.bak-{stamp}"
    n = 1
    while os.path.exists(backup):
        backup = f"{path}.bak-{stamp}-{n}"
        n += 1
    os.replace(path, backup)
    return backup


def _read_local_key(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


# --- 서버 /sync/key 클라이언트 ---


class KeyBackupClient:
    """``/sync/key`` 조건부 읽기/쓰기. 호출마다 짧은 HTTP 클라이언트를 쓴다."""

    def __init__(self, auth_client, timeout: float = _TIMEOUT) -> None:
        self._auth = auth_client
        self._url = f"{auth_client.server_url}/sync/key"
        self._timeout = timeout

    async def _headers(self, extra: dict | None = None) -> dict:
        token = await self._auth.get_valid_token()
        headers = {"Authorization": f"Bearer {token}"}
        headers.update(extra or {})
        return headers

    async def fetch(self) -> tuple[bytes, BackupInfo] | None:
        """현재 백업을 받는다. 없으면(404) None. 본문 해시가 ETag와 다르면 KeyBackupError."""
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(self._url, headers=await self._headers())
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise KeyBackupError(
                f"서버에 연결할 수 없습니다: {e}", code="network"
            ) from e
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise KeyBackupError(f"키 백업 조회 실패: HTTP {resp.status_code}")
        blob = resp.content
        digest = hashlib.sha256(blob).hexdigest()
        etag = resp.headers.get("etag", "").strip('"')
        if etag and etag != digest:
            raise KeyBackupError("받은 키 백업의 해시가 서버 응답과 다릅니다. 다시 시도하세요")
        info = BackupInfo(
            version=int(resp.headers.get("x-key-version") or 0),
            sha256=digest,
            format=int(resp.headers.get("x-key-format") or blob_format(blob)),
        )
        return blob, info

    async def create(self, blob: bytes) -> BackupInfo:
        """생성 전용 쓰기(``If-None-Match: *``). 이미 있으면 KeyBackupPreconditionError."""
        return await self._put(blob, {"If-None-Match": "*"})

    async def replace(self, blob: bytes, if_match_sha256: str) -> BackupInfo:
        """해시 조건 교체(``If-Match``). 불일치면 KeyBackupPreconditionError."""
        return await self._put(blob, {"If-Match": f'"{if_match_sha256}"'})

    async def _put(self, blob: bytes, condition: dict) -> BackupInfo:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.put(
                    self._url, headers=await self._headers(condition), content=blob
                )
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise KeyBackupError(
                f"서버에 연결할 수 없습니다: {e}", code="network"
            ) from e
        if resp.status_code == 412:
            raise KeyBackupPreconditionError("다른 기기가 먼저 키 백업을 변경했습니다")
        if resp.status_code >= 400:
            raise KeyBackupError(f"키 백업 쓰기 실패: HTTP {resp.status_code}")
        try:
            data = resp.json()
            return BackupInfo(
                int(data["version"]), str(data["sha256"]), int(data.get("format", 2))
            )
        except (ValueError, KeyError, TypeError):
            return BackupInfo(0, hashlib.sha256(blob).hexdigest(), blob_format(blob))


# --- 복호화/승격 보조 ---


def _decrypt_with_retries(
    blob: bytes, prompts: KeyPrompts, engine: KeyBackupEngine
) -> tuple[bytes, str]:
    """암호를 입력받아 복호화한다. 틀리면 최대 3회 재입력(로컬 변경 없음)."""
    last: IntegrityError | None = None
    for _ in range(_MAX_PASSWORD_ATTEMPTS):
        password = prompts.password()
        try:
            return engine.decrypt_from_backup(blob, password), password
        except IntegrityError as e:
            last = e
            logger.warning("키 백업 암호가 올바르지 않습니다")
    raise KeyBackupError(
        "키 백업 암호가 올바르지 않습니다", code="wrong_password"
    ) from last


async def _fetch_required(client: KeyBackupClient) -> tuple[bytes, BackupInfo]:
    """서버 백업을 받는다. 없으면 KeyBackupError(code="no_backup")."""
    fetched = await client.fetch()
    if fetched is None:
        raise KeyBackupError("서버에 키 백업이 없습니다", code="no_backup")
    return fetched


async def _try_upgrade_to_v2(
    client: KeyBackupClient, engine: KeyBackupEngine, key: bytes,
    password: str, info: BackupInfo,
) -> bool:
    """v1 백업을 같은 암호의 v2로 다시 싸서 If-Match로 올린다. 실패해도 예외는 없다."""
    if info.format >= 2:
        return False
    try:
        await client.replace(engine.encrypt_for_backup(key, password), info.sha256)
    except (KeyBackupError, AuthenticationError, httpx.HTTPError) as e:
        logger.warning("키 백업 v2 승격 실패(복원은 성공): %s", e)
        return False
    logger.info("키 백업을 v2 형식으로 승격했습니다")
    return True


# --- 공개 흐름 ---


async def _check_existing_data(auth_client, local_key: bytes | None) -> None:
    """키 백업을 처음 만들기 전에 서버 데이터가 이 키의 것인지 확인한다.

    데이터가 없으면(신규 계정) 통과한다. 데이터가 있는데 이 기기에 키가 없으면 새 키를
    만들 수 없다 — 기존 파일을 열 수 없는 키가 계정의 백업이 된다.
    """
    sample = await server_sample(auth_client)
    if sample is None:
        return
    if local_key is None:
        raise KeyBackupError(
            "이 계정에는 이미 파일이 있지만 키 백업이 없습니다. 새 키는 만들지 않았습니다",
            code="data_without_backup",
        )
    require_match(local_key, sample)


async def provision_key(
    auth_client, key_file: str, key_backup: dict, prompts: KeyPrompts,
    engine: KeyBackupEngine | None = None,
) -> str:
    """등록 직후 키를 결정한다(design 6장). 결과: ``created`` | ``restored``.

    - 서버에 백업이 없고 데이터만 있으면: 로컬 키가 그 데이터의 키일 때만 백업한다.
      아니면 KeyBackupError(code="data_without_backup" | "mismatch").
    - 서버에 백업이 없으면: 로컬 키 파일이 있으면 그 키를, 없으면 새 32바이트 키를
      메모리에서 만들어 v2로 암호화해 ``If-None-Match: *`` 로 올린다. 201 이면 키 파일을
      원자적으로 기록한다. 412(다른 기기가 먼저 생성)이면 생성 키를 버리고 복원한다.
    - 있으면: 복원한다(``restore_key``).
    """
    engine = engine or KeyBackupEngine()
    if not key_backup.get("exists"):
        local = _read_local_key(key_file)
        await _check_existing_data(auth_client, local)
        key = local if local is not None else os.urandom(KEY_SIZE)
        password = prompts.new_password()
        client = KeyBackupClient(auth_client)
        try:
            await client.create(engine.encrypt_for_backup(key, password))
        except KeyBackupPreconditionError:
            logger.info("다른 기기가 먼저 키를 생성했습니다. 생성한 키를 버리고 복원합니다")
            del key, password
            return await restore_key(auth_client, key_file, prompts, engine=engine)
        if local is None:
            write_key_file_atomic(key_file, key)
        logger.info("키 백업을 생성했습니다")
        return "created"
    return await restore_key(auth_client, key_file, prompts, engine=engine)


async def restore_key(
    auth_client, key_file: str, prompts: KeyPrompts, *, replace: bool = False,
    engine: KeyBackupEngine | None = None,
) -> str:
    """서버 백업에서 키를 복원한다. 결과: ``restored`` | ``unchanged`` | ``replaced``.

    - 로컬 키 파일이 없으면 원자적으로 기록한다.
    - 있고 내용이 같으면 아무것도 바꾸지 않는다.
    - 있고 다르면 기본은 중단(KeyBackupError). ``replace=True`` 이고 사용자가 확인하면
      기존 파일을 ``.bak-<timestamp>`` 로 보존한 뒤 교체한다.
    복호화 성공 후 백업이 v1이면 같은 암호로 v2 승격을 시도한다(실패해도 복원 성공).
    """
    engine = engine or KeyBackupEngine()
    client = KeyBackupClient(auth_client)
    blob, info = await _fetch_required(client)
    key, password = _decrypt_with_retries(blob, prompts, engine)
    if len(key) != KEY_SIZE:
        raise KeyBackupError("복원된 키 길이가 올바르지 않습니다")

    local = _read_local_key(key_file)
    result = "restored"
    if local is None:
        write_key_file_atomic(key_file, key)
    elif local == key:
        result = "unchanged"
    elif not replace:
        raise KeyBackupError(
            "로컬 키가 서버 백업과 다릅니다. 로컬 키는 변경하지 않았습니다. "
            "교체하려면 'stardustfs key restore --replace' 를 사용하세요",
            code="conflict",
        )
    else:
        if not prompts.confirm_replace():
            raise KeyBackupError("키 교체를 취소했습니다. 로컬 키는 변경하지 않았습니다")
        backup = preserve_key_file(key_file)
        write_key_file_atomic(key_file, key)
        logger.warning("기존 키를 %s 로 보존하고 교체했습니다", backup)
        result = "replaced"
    await _try_upgrade_to_v2(client, engine, key, password, info)
    return result


async def rewrap_key(
    auth_client, prompts: KeyPrompts, engine: KeyBackupEngine | None = None,
) -> BackupInfo:
    """키 백업 암호를 바꾼다: 이전 암호로 복호화 → 새 암호로 v2 암호화 → If-Match 교체.

    `prompts.password` 가 이전 암호, `prompts.new_password` 가 새 암호다.
    마스터키 자체는 바꾸지 않는다. 412이면 중단한다(KeyBackupPreconditionError).
    """
    engine = engine or KeyBackupEngine()
    client = KeyBackupClient(auth_client)
    blob, info = await _fetch_required(client)
    key, _old = _decrypt_with_retries(blob, prompts, engine)
    new_blob = engine.encrypt_for_backup(key, prompts.new_password())
    return await client.replace(new_blob, info.sha256)


async def upgrade_backup(
    auth_client, key_file: str, prompts: KeyPrompts,
    engine: KeyBackupEngine | None = None,
) -> str:
    """서버 백업이 v1이면 v2로 승격한다. 결과: ``already_v2`` | ``upgraded``.

    복호화한 키가 로컬 키 파일과 다르면 중단한다(잘못된 키를 승격하지 않는다).
    """
    engine = engine or KeyBackupEngine()
    client = KeyBackupClient(auth_client)
    blob, info = await _fetch_required(client)
    if info.format >= 2:
        return "already_v2"
    key, password = _decrypt_with_retries(blob, prompts, engine)
    if _read_local_key(key_file) != key:
        raise KeyBackupError("서버 백업의 키가 로컬 키와 다릅니다. 승격을 중단합니다")
    await client.replace(engine.encrypt_for_backup(key, password), info.sha256)
    return "upgraded"


async def upgrade_after_migration(
    auth_client, key_file: str, key_password: str,
    engine: KeyBackupEngine | None = None,
) -> bool:
    """v1 저장소 이행 1회에 한해 저장돼 있던 암호로 백업을 v2로 승격한다.

    서버 백업이 v1이고 복호화한 키가 로컬 키와 같을 때만 올린다. 어떤 실패도 이행을
    막지 않는다(False 반환). 암호는 이 호출 안에서만 쓴다.
    """
    engine = engine or KeyBackupEngine()
    try:
        client = KeyBackupClient(auth_client)
        fetched = await client.fetch()
        if fetched is None or fetched[1].format >= 2:
            return False
        blob, info = fetched
        key = engine.decrypt_from_backup(blob, key_password)
        if _read_local_key(key_file) != key:
            logger.warning("서버 키 백업이 로컬 키와 달라 승격하지 않습니다")
            return False
        return await _try_upgrade_to_v2(client, engine, key, key_password, info)
    except (KeyBackupError, IntegrityError, AuthenticationError, httpx.HTTPError) as e:
        logger.warning("이행 시 키 백업 승격 건너뜀: %s", e)
        return False
