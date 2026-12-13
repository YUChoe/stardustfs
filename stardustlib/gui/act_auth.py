"""GUI 백엔드 — 기기 등록/해제/키 복원/상태.

기기 토큰은 CredentialStore(메타데이터 DB)에 저장된다. 계정 이메일/비밀번호는 다루지
않고, 키 백업 암호는 호출 안에서만 쓰며 저장·로그하지 않는다.
"""

from __future__ import annotations

import asyncio

from stardustlib.config_loader import ConfigLoader


def enroll(
    config_path: str, code: str, server_url: str | None,
    key_password: str, key_password_confirm: str = "",
) -> dict:
    """등록 코드로 이 기기를 등록하고 키를 생성/복원한다(웹 계정 비밀번호는 쓰지 않는다).

    키 백업 암호는 이 호출 안에서만 쓰고 저장하지 않는다. 서버에 키 백업이 없으면
    새로 만들 암호(8자 이상, 확인 입력과 일치)로, 있으면 기존 암호로 복호화한다.
    반환: {"device_id", "key_status", "key_error"}. 등록 코드는 1회용이라 키 단계가
    실패해도 기기 등록은 이미 끝났다(key_error 에 사유 — '키 복원'으로 이어서 처리).
    """
    from stardustlib import key_setup
    from stardustlib.enrollment import enroll_device, set_server_url
    from stardustlib.exceptions import KeyBackupError

    if server_url:
        set_server_url(config_path, server_url)
    config = ConfigLoader(config_path).load()

    def new_password() -> str:
        if len(key_password) < 8:
            raise KeyBackupError("키 백업 암호는 8자 이상이어야 합니다")
        if key_password != key_password_confirm:
            raise KeyBackupError("키 백업 암호 확인이 일치하지 않습니다")
        return key_password

    attempts = {"n": 0}

    def existing_password() -> str:
        # 같은 암호로 PBKDF2를 반복하지 않는다(틀리면 바로 알린다).
        attempts["n"] += 1
        if attempts["n"] > 1:
            raise KeyBackupError("키 백업 암호가 올바르지 않습니다")
        return key_password

    prompts = key_setup.KeyPrompts(new_password, existing_password)
    result = asyncio.run(enroll_device(config, code, prompts))
    return {
        "device_id": result.device_id,
        "key_status": result.key_status,
        "key_error": result.key_error,
    }


def restore_key(
    config_path: str, key_password: str, replace: bool = False
) -> str:
    """서버 키 백업에서 키를 복원한다(로컬 키가 없을 때만 기록, 다르면 중단).

    replace=True 는 사용자가 GUI에서 명시적으로 확인한 경우만 쓴다. 기존 키 파일은
    ``.bak-<timestamp>`` 로 보존한 뒤 교체한다.
    """
    from stardustlib import client_state, key_setup
    from stardustlib.auth_client import AuthClient
    from stardustlib.credential_store import CredentialStore
    from stardustlib.exceptions import KeyBackupError
    from stardustlib.enrollment import server_url_of

    config = ConfigLoader(config_path).load()
    key_file = config.get("key_file")
    server_url = server_url_of(config)
    if not key_file or not server_url:
        raise RuntimeError("key_file 또는 server.url 이 설정되어 있지 않습니다.")

    used = {"n": 0}

    def password() -> str:
        used["n"] += 1
        if used["n"] > 1:
            raise KeyBackupError("키 백업 암호가 올바르지 않습니다")
        return key_password

    async def _do() -> str:
        auth = AuthClient(
            server_url, credential_store=CredentialStore(config["metadata_db"])
        )
        try:
            if not auth.load_from_store():
                raise RuntimeError("등록된 기기가 아닙니다. 먼저 기기 등록을 하세요.")
            prompts = key_setup.KeyPrompts(
                lambda: key_password, password, confirm_replace=lambda: True
            )
            return await key_setup.restore_key(
                auth, key_file, prompts, replace=replace
            )
        finally:
            await auth.close()

    result = asyncio.run(_do())
    client_state.set_state(config["metadata_db"], client_state.KEY, None)
    return result


def client_problems(config_path: str | None) -> list[str]:
    """사용자 조치가 필요한 상태 코드 목록(GUI 배너용).

    ``enrollment_required`` / ``key_missing`` / ``key_mismatch`` / ``sync_rejected``.
    상태 파일은 작은 JSON이라 메인 스레드에서 읽어도 된다(실패는 빈 목록).
    """
    if not config_path:
        return []
    from stardustlib import client_state

    try:
        db = ConfigLoader(config_path).load()["metadata_db"]
        state = client_state.read_state(db)
    except Exception:  # noqa: BLE001 — 표시용 조회
        return []
    out: list[str] = []
    if state.get(client_state.ENROLLMENT) == "required":
        out.append("enrollment_required")
    if state.get(client_state.KEY) == "missing":
        out.append("key_missing")
    if state.get(client_state.KEY) == "mismatch":
        out.append("key_mismatch")
    if state.get(client_state.SYNC):
        out.append("sync_rejected")
    return out

def logout(config_path: str) -> None:
    from stardustlib.auth_client import AuthClient
    from stardustlib.credential_store import CredentialStore

    async def _do():
        config = ConfigLoader(config_path).load()
        store = CredentialStore(config["metadata_db"])
        if not store.exists():
            return
        server = config.get("server") or {}
        server_url = (server.get("url") if isinstance(server, dict) else "") or ""
        auth = AuthClient(server_url, credential_store=store)
        auth.load_from_store()
        if server_url:
            await auth.logout()
        await auth.close()
        store.clear()

    asyncio.run(_do())


def is_logged_in(config_path: str) -> bool:
    """이 기기가 등록되어 토큰을 가지고 있는지(재등록 필요 상태는 False).

    v1(구버전) 저장소는 데몬이 기동 때 자동 이행하므로 등록된 것으로 본다.
    """
    config = ConfigLoader(config_path).load()
    from stardustlib import client_state
    from stardustlib.credential_store import CredentialStore, is_legacy_store

    store = CredentialStore(config["metadata_db"])
    if not store.exists():
        return False
    if client_state.read_state(config["metadata_db"]).get(
        client_state.ENROLLMENT
    ) == "required":
        return False
    try:
        data = store.load() or {}
    except Exception:  # noqa: BLE001
        return False
    if is_legacy_store(data):
        return bool(data.get("refresh_token"))
    return bool(data.get("access_token") or data.get("refresh_token"))


def account_label(config_path: str | None) -> str:
    """등록된 기기 이름(없거나 읽을 수 없으면 빈 문자열). 화면 표시용.

    자격증명 저장소는 JSON 파일이라 메인 스레드에서 읽어도 sqlite 스레드 제약을
    타지 않는다. 표시용이므로 실패는 빈 문자열로 흡수한다.
    """
    if not config_path:
        return ""
    from stardustlib.credential_store import CredentialStore

    try:
        config = ConfigLoader(config_path).load()
        data = CredentialStore(config["metadata_db"]).load() or {}
        return str(data.get("device_name") or data.get("email") or "")
    except Exception:  # noqa: BLE001 — 표시용 조회
        return ""