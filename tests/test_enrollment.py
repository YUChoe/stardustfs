"""기기 등록(enroll_device)과 v1 자격증명 자동 이행(migrate_if_needed) 테스트.

로컬 mock 서버(``tests/key_mock.py``)로 등록 응답 처리, 키 결정, 저장소 형식,
이행 성공/실패, key_password 미저장을 검증한다. 운영 서버에는 접속하지 않는다.
"""

from __future__ import annotations

import json
import logging
import os

import pytest
import pytest_asyncio

from stardustlib import client_state
from stardustlib.auth_client import AuthClient
from stardustlib.credential_store import CredentialStore
from stardustlib.enrollment import enroll_device, migrate_if_needed, set_server_url
from stardustlib.exceptions import (
    EnrollmentError,
    ServerUpdateRequiredError,
)
from stardustlib.key_backup_engine import KeyBackupEngine, blob_format
from stardustlib.key_setup import KeyPrompts
from tests.key_mock import MockKeyServer

PASSWORD = "enroll-key-password"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


@pytest_asyncio.fixture
async def server():
    s = MockKeyServer()
    await s.start()
    yield s
    await s.stop()


def _config(tmp_path, server) -> dict:
    return {
        "version": 2,
        "server": {"url": server.url, "device_name": "pc-1"},
        "metadata_db": str(tmp_path / "metadata.db"),
        "key_file": str(tmp_path / "master.key"),
        "p2p": {"port": 9090},
    }


def _prompts(password: str = PASSWORD) -> KeyPrompts:
    return KeyPrompts(new_password=lambda: password, password=lambda: password)


def _store(config) -> CredentialStore:
    return CredentialStore(config["metadata_db"])


# --- 등록 ---


@pytest.mark.asyncio
async def test_enroll_first_device_creates_key_and_saves_v2_store(tmp_path, server):
    server.codes["7KQ2M9XD"] = "dev-new"
    config = _config(tmp_path, server)

    result = await enroll_device(config, "7kq2-m9xd", _prompts())

    assert result.device_id == "dev-new" and result.key_error is None
    assert result.key_status == "created"
    assert os.path.getsize(config["key_file"]) == 32
    saved = _store(config).load()
    assert saved["version"] == 2 and saved["device_id"] == "dev-new"
    assert saved["audience"] == "device"
    assert "key_password" not in saved and "email" not in saved
    # 요청에 계정 비밀번호/공개키는 없다
    sent = server.enroll_log[0]
    assert "password" not in sent and "email" not in sent
    assert "device_public_key" not in sent
    assert PASSWORD not in json.dumps(saved)


@pytest.mark.asyncio
async def test_enroll_second_device_restores_existing_key(tmp_path, server):
    key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(key, PASSWORD))
    server.codes["AAAA2222"] = "dev-2"
    config = _config(tmp_path, server)

    result = await enroll_device(config, "AAAA-2222", _prompts())
    assert result.key_status == "restored"
    with open(config["key_file"], "rb") as f:
        assert f.read() == key


@pytest.mark.asyncio
async def test_enroll_with_v1_backup_restores_then_upgrades(tmp_path, server):
    from tests.test_key_setup import _v1_blob

    key = os.urandom(32)
    server.seed(_v1_blob(key, PASSWORD))
    server.codes["BBBB3333"] = "dev-3"
    config = _config(tmp_path, server)

    await enroll_device(config, "BBBB-3333", _prompts())
    assert blob_format(server.blob) == 2  # 복원 직후 v2로 승격


@pytest.mark.asyncio
async def test_enroll_key_failure_keeps_device_registered(tmp_path, server):
    """키 단계(암호 오류)가 실패해도 기기 등록(1회용 코드 소모)은 유지된다."""
    server.seed(KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD))
    server.codes["CCCC4444"] = "dev-4"
    config = _config(tmp_path, server)

    result = await enroll_device(config, "CCCC-4444", _prompts("totally-wrong"))
    assert result.device_id == "dev-4"
    assert result.key_error and "올바르지" in result.key_error
    assert not os.path.exists(config["key_file"])
    assert _store(config).load()["device_id"] == "dev-4"


@pytest.mark.asyncio
async def test_enroll_invalid_code(tmp_path, server):
    config = _config(tmp_path, server)
    with pytest.raises(EnrollmentError) as exc:
        await enroll_device(config, "NOPE-0000", _prompts())
    assert exc.value.code == "invalid_code"
    assert not _store(config).exists()
    assert not os.path.exists(config["key_file"])


@pytest.mark.asyncio
async def test_enroll_clears_reenrollment_state(tmp_path, server):
    """재등록에 성공하면 '재등록 필요' 상태 파일 항목이 지워진다."""
    config = _config(tmp_path, server)
    client_state.set_state(
        config["metadata_db"], client_state.ENROLLMENT, "required", "device_revoked"
    )
    server.codes["DDDD5555"] = "dev-5"
    await enroll_device(config, "DDDD-5555", _prompts())
    assert client_state.read_state(config["metadata_db"]).get("enrollment") is None


@pytest.mark.asyncio
async def test_enroll_requires_server_url(tmp_path, server):
    config = _config(tmp_path, server)
    config["server"] = {"url": None, "device_name": "pc-1"}
    with pytest.raises(EnrollmentError, match="server.url"):
        await enroll_device(config, "ABCD-1234", _prompts())


def test_set_server_url_updates_only_that_field(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"version": 2, "server": {"url": None, "device_name": "d"},
                    "sources": [1]}),
        encoding="utf-8",
    )
    set_server_url(str(path), "https://example.test")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["server"] == {"url": "https://example.test", "device_name": "d"}
    assert data["sources"] == [1] and data["version"] == 2


# --- 응답 유실 대비 nonce 재사용 ---


@pytest.mark.asyncio
async def test_nonce_survives_unknown_outcome_and_is_reused(tmp_path, server):
    """네트워크 오류로 결과를 모르면 같은 코드 재시도에 같은 client_nonce를 쓴다."""
    from stardustlib.exceptions import AuthenticationError

    config = _config(tmp_path, server)
    dead = dict(config, server={"url": "http://127.0.0.1:1", "device_name": "pc-1"})
    with pytest.raises(AuthenticationError):
        await enroll_device(dead, "NNNN-1010", _prompts())
    nonce_file = config["metadata_db"] + ".enroll-nonce.json"
    saved = json.load(open(nonce_file, encoding="utf-8"))
    assert "NNNN1010" not in json.dumps(saved)  # 코드 원문은 저장하지 않는다

    server.codes["NNNN1010"] = "dev-n"
    await enroll_device(config, "nnnn-1010", _prompts())
    assert server.enroll_log[0]["client_nonce"] == saved["nonce"]
    assert not os.path.exists(nonce_file)  # 성공하면 지운다


@pytest.mark.asyncio
async def test_nonce_cleared_after_definite_rejection_and_new_code_gets_new_nonce(
    tmp_path, server
):
    config = _config(tmp_path, server)
    nonce_file = config["metadata_db"] + ".enroll-nonce.json"
    with pytest.raises(EnrollmentError):
        await enroll_device(config, "ZZZZ-1111", _prompts())
    assert not os.path.exists(nonce_file)

    server.codes["ZZZZ2222"] = "d1"
    server.codes["ZZZZ3333"] = "d2"
    await enroll_device(config, "ZZZZ-2222", _prompts())
    await enroll_device(config, "ZZZZ-3333", _prompts())
    n1, n2 = (e["client_nonce"] for e in server.enroll_log[-2:])
    assert n1 != n2

# --- v1 자동 이행 ---


def _write_v1(config, refresh="legacy-refresh", key_password=PASSWORD):
    _store(config).save({
        "version": 1, "server_url": config["server"]["url"],
        "access_token": "old-access", "refresh_token": refresh,
        "access_expires_at": 0, "user_id": "user-1",
        "email": "u@example.com", "key_password": key_password,
    })


async def _legacy_auth(config) -> AuthClient:
    auth = AuthClient(config["server"]["url"], credential_store=_store(config))
    assert auth.load_from_store() is False
    return auth


@pytest.mark.asyncio
async def test_migration_success_rewrites_store_and_drops_secrets(tmp_path, server):
    config = _config(tmp_path, server)
    server.legacy_refresh = "legacy-refresh"
    _write_v1(config)
    key = os.urandom(32)
    with open(config["key_file"], "wb") as f:
        f.write(key)
    server.seed(_v1_blob_for(key))  # 서버 백업은 v1

    auth = await _legacy_auth(config)
    assert await migrate_if_needed(auth, config, config["key_file"]) is True

    saved = _store(config).load()
    assert saved["version"] == 2 and saved["device_id"] == "dev-existing"
    assert "key_password" not in saved and "email" not in saved
    assert auth.legacy_key_password is None  # 메모리에서도 버려졌다
    assert auth.is_authenticated
    # 이행 1회 한정: v1 암호로 서버 백업을 v2로 승격
    assert blob_format(server.blob) == 2
    # 이행 요청은 refresh 토큰만 보낸다(access 토큰 아님)
    sent = server.migrate_log[0]
    assert sent["refresh_token"] == "legacy-refresh"
    assert set(sent) == {"refresh_token", "name", "os", "connection_address"}
    await auth.close()


def _v1_blob_for(key: bytes) -> bytes:
    from tests.test_key_setup import _v1_blob

    return _v1_blob(key, PASSWORD)


@pytest.mark.asyncio
async def test_migration_does_not_upgrade_when_local_key_differs(tmp_path, server):
    config = _config(tmp_path, server)
    server.legacy_refresh = "legacy-refresh"
    _write_v1(config)
    with open(config["key_file"], "wb") as f:
        f.write(os.urandom(32))
    v1 = _v1_blob_for(os.urandom(32))
    server.seed(v1)

    auth = await _legacy_auth(config)
    assert await migrate_if_needed(auth, config, config["key_file"]) is True
    assert server.blob == v1  # 승격하지 않음, 이행은 성공
    await auth.close()


@pytest.mark.asyncio
async def test_migration_rejected_requires_enrollment_code(tmp_path, server):
    """Legacy refresh 가 거부(401)되면 이행 실패 → 등록 코드를 요구한다."""
    config = _config(tmp_path, server)
    server.legacy_refresh = "someone-elses"
    _write_v1(config, refresh="expired-legacy")

    auth = await _legacy_auth(config)
    assert await migrate_if_needed(auth, config, config["key_file"]) is False
    assert auth.legacy_key_password is None and not auth.has_legacy_credentials
    assert not auth.is_authenticated
    await auth.close()


@pytest.mark.asyncio
async def test_migration_disabled_server_is_not_a_crash(tmp_path, server, caplog):
    caplog.set_level(logging.ERROR)
    config = _config(tmp_path, server)
    server.migrate_enabled = False
    _write_v1(config)
    auth = await _legacy_auth(config)
    assert await migrate_if_needed(auth, config, None) is False
    assert "device-migrate" in caplog.text
    await auth.close()


@pytest.mark.asyncio
async def test_migration_without_legacy_credentials_is_noop(tmp_path, server):
    config = _config(tmp_path, server)
    auth = AuthClient(server.url, credential_store=_store(config))
    assert await migrate_if_needed(auth, config) is False
    assert server.migrate_log == []
    await auth.close()


@pytest.mark.asyncio
async def test_server_without_enroll_endpoint_reports_update_required(tmp_path):
    """/enroll 404(구서버)면 '서버 업데이트 필요' 오류로 구분한다."""
    from aiohttp import web

    from tests.key_mock import free_port

    port = free_port()
    runner = web.AppRunner(web.Application())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    try:
        config = {
            "server": {"url": f"http://127.0.0.1:{port}", "device_name": "d"},
            "metadata_db": str(tmp_path / "m.db"),
            "key_file": str(tmp_path / "k"),
        }
        with pytest.raises(ServerUpdateRequiredError):
            await enroll_device(config, "ABCD-1234", _prompts())
    finally:
        await runner.cleanup()
