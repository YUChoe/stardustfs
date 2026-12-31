"""GUI 백엔드 — 기기 연결(등록 코드)과 암호화 키 설정.

등록 코드는 1회용이므로 코드 교환과 키 설정을 나눈다. 코드를 확인한 뒤 서버의 키 백업
유무로 '새 암호 만들기'와 '기존 암호 입력'을 구분하고, 암호 단계가 실패하거나 앱을
닫아도 등록은 유지한 채 암호만 다시 받는다. 암호는 호출 안에서만 쓰고 저장하지 않는다.
"""

from __future__ import annotations

import asyncio
import os

from stardustlib.config_loader import ConfigLoader

# setup_state() 의 값. READY 가 아니면 패널 갱신과 daemon 시작을 하지 않는다.
NO_CONFIG = "no_config"
NEED_ENROLL = "enroll"
NEED_KEY = "key"
READY = "ready"


def default_base_dir() -> str:
    """첫 연결에서 제안하는 저장 위치."""
    return os.path.join(os.path.expanduser("~"), "StardustFS")


def _has_key_file(config: dict) -> bool:
    key_file = config.get("key_file")
    return bool(key_file and os.path.exists(key_file))


def setup_state(config_path: str | None) -> str:
    """이 기기의 준비 단계. 로컬 파일만 읽으므로 메인 스레드에서 불러도 된다."""
    from stardustlib.enrollment import server_url_of
    from stardustlib.gui.act_auth import is_logged_in

    if not config_path:
        return NO_CONFIG
    try:
        config = ConfigLoader(config_path).load()
        if not server_url_of(config):
            return READY  # 오프라인 전용
        if not is_logged_in(config_path):
            return NEED_ENROLL
        has_key = _has_key_file(config) or bool(os.environ.get("STARDUST_KEY"))
        return READY if has_key else NEED_KEY
    except Exception:  # noqa: BLE001 — 읽을 수 없는 설정은 연결 전으로 본다
        return NEED_ENROLL


def enroll_code(config_path: str, code: str, server_url: str | None) -> dict:
    """등록 코드를 교환한다(키는 정하지 않는다).

    반환: {"config_path", "device_id", "device_name", "backup_exists", "has_data",
    "local_key"}.
    """
    from stardustlib.enrollment import (
        exchange_code,
        normalise_server_url,
        set_device_name,
        set_server_url,
    )

    if server_url:
        set_server_url(config_path, normalise_server_url(server_url))
    config = ConfigLoader(config_path).load()
    result = asyncio.run(exchange_code(config, code))
    if result["device_name"]:
        set_device_name(config_path, result["device_name"][:64])
    return {"config_path": config_path, "local_key": _has_key_file(config), **result}


def connect_new(base_dir: str, server_url: str, code: str, device_name: str) -> dict:
    """설정을 만들고 등록 코드를 교환한다. 실패하면 방금 만든 설정을 치운다.

    남겨 두면 저장 위치를 고쳐 다시 시도할 때 '이미 설정이 있음'에 걸린다. 응답 유실
    재시도용 nonce 파일은 같은 폴더에 남는다.
    """
    from stardustlib.enrollment import normalise_server_url
    from stardustlib.gui.act_storage import create_config

    config_path = create_config(base_dir, normalise_server_url(server_url), device_name)
    try:
        return enroll_code(config_path, code, None)
    except BaseException:
        base = os.path.dirname(config_path)
        try:
            os.remove(config_path)
            os.rmdir(os.path.join(base, "storage"))  # 비어 있을 때만 지워진다
            os.rmdir(base)
        except OSError:
            pass
        raise


async def _with_auth(config: dict, operation):
    """등록된 기기 토큰으로 operation(auth)을 실행한다."""
    from stardustlib.auth_client import AuthClient
    from stardustlib.credential_store import CredentialStore
    from stardustlib.enrollment import server_url_of
    from stardustlib.exceptions import EnrollmentRequiredError

    server_url = server_url_of(config)
    if not config.get("key_file") or not server_url:
        raise RuntimeError("key_file 또는 server.url 이 설정되어 있지 않습니다.")
    auth = AuthClient(
        server_url, credential_store=CredentialStore(config["metadata_db"]))
    try:
        if not auth.load_from_store():
            raise EnrollmentRequiredError(
                "등록된 기기가 아닙니다. 먼저 기기 등록을 하세요.")
        return await operation(auth)
    finally:
        await auth.close()


def _once(password: str):
    """한 번만 암호를 내주는 콜백. 같은 암호로 PBKDF2를 반복하지 않는다."""
    from stardustlib.exceptions import KeyBackupError

    used = []

    def ask() -> str:
        if used:
            raise KeyBackupError(
                "키 백업 암호가 올바르지 않습니다", code="wrong_password")
        used.append(True)
        return password

    return ask


def _finish_key(config: dict) -> None:
    from stardustlib import client_state

    client_state.set_state(config["metadata_db"], client_state.KEY, None)


def key_status(config_path: str) -> dict:
    """키 설정 화면을 고르기 위한 상태(서버 조회): {"backup_exists", "has_data", "local_key"}."""
    from stardustlib.key_check import server_sample
    from stardustlib.key_setup import KeyBackupClient

    config = ConfigLoader(config_path).load()

    async def _do(auth):
        exists = await KeyBackupClient(auth).fetch() is not None
        return {
            "backup_exists": exists,
            "has_data": exists or await server_sample(auth) is not None,
            "local_key": _has_key_file(config),
        }

    return asyncio.run(_with_auth(config, _do))


def create_key(config_path: str, new_password: str) -> str:
    """새 암호로 키 백업을 만든다(로컬 키가 있으면 그 키를, 없으면 새 키를).

    그 사이 다른 기기가 먼저 만들었으면 아무것도 쓰지 않고
    KeyBackupError(code="backup_exists")를 낸다 — 화면은 기존 암호 입력으로 바꾼다.
    서버에 이 기기의 키로 만들지 않은 데이터가 있어도 만들지 않는다(provision_key).
    """
    from stardustlib import key_setup
    from stardustlib.exceptions import KeyBackupError

    if len(new_password) < key_setup.MIN_PASSWORD_LEN:
        raise KeyBackupError("키 백업 암호는 8자 이상이어야 합니다")

    def already_exists() -> str:
        raise KeyBackupError("서버에 이미 키 백업이 있습니다", code="backup_exists")

    config = ConfigLoader(config_path).load()
    prompts = key_setup.KeyPrompts(lambda: new_password, already_exists)
    result = asyncio.run(_with_auth(config, lambda auth: key_setup.provision_key(
        auth, config["key_file"], {"exists": False}, prompts)))
    _finish_key(config)
    return result


def restore_key(config_path: str, key_password: str, replace: bool = False) -> str:
    """서버 키 백업에서 키를 복원한다(로컬 키가 없을 때만 기록, 다르면 중단).

    replace=True 는 사용자가 GUI에서 명시적으로 확인한 경우만 쓴다. 기존 키 파일은
    ``.bak-<timestamp>`` 로 보존한 뒤 교체한다.
    """
    from stardustlib import key_setup

    config = ConfigLoader(config_path).load()
    prompts = key_setup.KeyPrompts(
        lambda: key_password, _once(key_password), confirm_replace=lambda: True)
    result = asyncio.run(_with_auth(config, lambda auth: key_setup.restore_key(
        auth, config["key_file"], prompts, replace=replace)))
    _finish_key(config)
    return result


def change_password(config_path: str, old_password: str, new_password: str) -> None:
    """키 백업 암호를 바꾼다(마스터키는 그대로).

    old_password 가 비면 암호를 잊은 경우다. 이 기기의 키가 서버 데이터와 맞는지 확인한
    뒤 새 암호로 다시 백업한다.
    """
    from stardustlib import key_setup
    from stardustlib.key_rebackup import rebackup_local_key

    config = ConfigLoader(config_path).load()

    def _op(auth):
        if not old_password:
            return rebackup_local_key(auth, config["key_file"], new_password)
        return key_setup.rewrap_key(
            auth, key_setup.KeyPrompts(lambda: new_password, _once(old_password)))

    asyncio.run(_with_auth(config, _op))
