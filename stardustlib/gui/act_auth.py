"""GUI 백엔드 — 등록 해제와 등록 상태 조회(등록·키 설정은 act_setup).

기기 토큰은 CredentialStore(메타데이터 DB 옆 파일)에 저장된다.
"""

from __future__ import annotations

import asyncio

from stardustlib.config_loader import ConfigLoader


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
