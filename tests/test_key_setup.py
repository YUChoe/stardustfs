"""key_setup 단위 테스트 — 등록 시 키 결정, 복원, 교체, rewrap, v1→v2 승격.

서버는 ``tests/key_mock.py`` 의 로컬 mock(조건부 쓰기 계약 구현)을 쓴다. 운영 서버에는
접속하지 않는다. PBKDF2 반복 횟수는 속도를 위해 낮춘다(형식·AAD 검증은 동일).
"""

from __future__ import annotations

import logging
import os
import stat

import pytest
import pytest_asyncio

from stardustlib import key_setup
from stardustlib.exceptions import (
    IntegrityError,
    KeyBackupError,
    KeyBackupPreconditionError,
)
from stardustlib.key_backup_engine import KeyBackupEngine, blob_format
from stardustlib.key_setup import BackupInfo, KeyBackupClient, KeyPrompts
from tests.key_mock import MockKeyServer

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


class _Auth:
    """KeyBackupClient 가 쓰는 최소 AuthClient 대역."""

    def __init__(self, url: str) -> None:
        self.server_url = url

    async def get_valid_token(self) -> str:
        return "device-token"


@pytest_asyncio.fixture
async def server():
    s = MockKeyServer()
    await s.start()
    yield s
    await s.stop()


@pytest.fixture
def auth(server):
    return _Auth(server.url)


def _prompts(password: str = PASSWORD, new: str | None = None, confirm=lambda: False):
    return KeyPrompts(
        new_password=lambda: new or password,
        password=lambda: password,
        confirm_replace=confirm,
    )


def _v1_blob(key: bytes, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    engine = KeyBackupEngine()
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(engine._derive_key(password, salt)).encrypt(iv, key, None)
    return salt + iv + ct[-16:] + ct[:-16]


def _read(path) -> bytes:
    with open(path, "rb") as f:
        return f.read()


# --- 등록 시 키 결정 ---


@pytest.mark.asyncio
async def test_first_device_generates_and_uploads_v2_with_create_only(
    server, auth, tmp_path
):
    key_file = str(tmp_path / "master.key")
    result = await key_setup.provision_key(
        auth, key_file, {"exists": False}, _prompts()
    )
    assert result == "created"

    key = _read(key_file)
    assert len(key) == 32
    # 서버에는 v2 blob 이 If-None-Match: * 로 올라갔고 같은 암호로 복호화된다
    assert server.put_log[0]["headers"]["If-None-Match"] == "*"
    assert server.put_log[0]["status"] == 201
    assert blob_format(server.blob) == 2
    assert KeyBackupEngine().decrypt_from_backup(server.blob, PASSWORD) == key
    assert not os.path.exists(key_file + ".tmp")


@pytest.mark.asyncio
async def test_first_device_uses_existing_local_key_instead_of_generating(
    server, auth, tmp_path
):
    """로컬 키가 이미 있으면(오프라인 전용으로 쓰던 기기) 그 키를 백업한다."""
    key_file = str(tmp_path / "master.key")
    existing = os.urandom(32)
    with open(key_file, "wb") as f:
        f.write(existing)
    await key_setup.provision_key(auth, key_file, {"exists": False}, _prompts())
    assert _read(key_file) == existing
    assert KeyBackupEngine().decrypt_from_backup(server.blob, PASSWORD) == existing


@pytest.mark.asyncio
async def test_second_device_restores_without_generating(server, auth, tmp_path):
    original = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(original, PASSWORD))
    key_file = str(tmp_path / "master.key")

    result = await key_setup.provision_key(
        auth, key_file, {"exists": True, "format": 2}, _prompts()
    )
    assert result == "restored"
    assert _read(key_file) == original
    assert server.put_log == []  # v2 백업이므로 서버에 아무것도 쓰지 않는다


@pytest.mark.asyncio
async def test_create_race_412_discards_generated_key_and_restores(
    server, auth, tmp_path
):
    """다른 기기가 먼저 생성했다면(412) 생성한 키를 버리고 서버 키를 복원한다."""
    winner = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(winner, PASSWORD))
    key_file = str(tmp_path / "master.key")

    # 등록 응답은 'exists=false' 였지만 그 사이 다른 기기가 만들었다
    result = await key_setup.provision_key(
        auth, key_file, {"exists": False}, _prompts()
    )
    assert result == "restored"
    assert server.put_log[0]["status"] == 412
    assert _read(key_file) == winner  # 생성했던 임의 키가 아니다


@pytest.mark.asyncio
async def test_wrong_password_leaves_no_local_key(server, auth, tmp_path):
    """암호가 틀리면 로컬 키 파일을 만들지 않는다(재입력 3회 후 중단)."""
    server.seed(KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD))
    key_file = str(tmp_path / "master.key")
    attempts = []

    def bad() -> str:
        attempts.append(1)
        return "wrong-password"

    prompts = KeyPrompts(new_password=bad, password=bad)
    with pytest.raises(KeyBackupError, match="올바르지"):
        await key_setup.provision_key(auth, key_file, {"exists": True}, prompts)
    assert len(attempts) == 3
    assert not os.path.exists(key_file)


# --- 복원 / 명시 교체 ---


@pytest.mark.asyncio
async def test_restore_with_different_local_key_aborts_and_keeps_bytes(
    server, auth, tmp_path
):
    """로컬 키가 서버 백업과 다르면 중단한다. 로컬 키는 한 바이트도 바뀌지 않는다."""
    server.seed(KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD))
    key_file = str(tmp_path / "master.key")
    local = os.urandom(32)
    with open(key_file, "wb") as f:
        f.write(local)

    with pytest.raises(KeyBackupError, match="--replace"):
        await key_setup.restore_key(auth, key_file, _prompts())
    assert _read(key_file) == local
    assert not [p for p in os.listdir(tmp_path) if ".bak-" in p]


@pytest.mark.asyncio
async def test_restore_same_key_is_unchanged(server, auth, tmp_path):
    key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(key, PASSWORD))
    key_file = str(tmp_path / "master.key")
    with open(key_file, "wb") as f:
        f.write(key)
    assert await key_setup.restore_key(auth, key_file, _prompts()) == "unchanged"


@pytest.mark.asyncio
async def test_replace_preserves_old_key_as_timestamped_backup(
    server, auth, tmp_path
):
    new_key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(new_key, PASSWORD))
    key_file = str(tmp_path / "master.key")
    old_key = os.urandom(32)
    with open(key_file, "wb") as f:
        f.write(old_key)

    result = await key_setup.restore_key(
        auth, key_file, _prompts(confirm=lambda: True), replace=True
    )
    assert result == "replaced"
    assert _read(key_file) == new_key
    backups = [p for p in os.listdir(tmp_path) if p.startswith("master.key.bak-")]
    assert len(backups) == 1
    assert _read(str(tmp_path / backups[0])) == old_key


@pytest.mark.asyncio
async def test_replace_without_confirmation_changes_nothing(server, auth, tmp_path):
    server.seed(KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD))
    key_file = str(tmp_path / "master.key")
    old_key = os.urandom(32)
    with open(key_file, "wb") as f:
        f.write(old_key)

    with pytest.raises(KeyBackupError, match="취소"):
        await key_setup.restore_key(
            auth, key_file, _prompts(confirm=lambda: False), replace=True
        )
    assert _read(key_file) == old_key
    assert not [p for p in os.listdir(tmp_path) if ".bak-" in p]


def test_atomic_write_failure_keeps_original_and_cleans_temp(tmp_path, monkeypatch):
    key_file = str(tmp_path / "master.key")
    with open(key_file, "wb") as f:
        f.write(b"A" * 32)

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        key_setup.write_key_file_atomic(key_file, b"B" * 32)
    monkeypatch.undo()
    assert _read(key_file) == b"A" * 32
    assert not os.path.exists(key_file + ".tmp")


@pytest.mark.skipif(os.name != "posix", reason="POSIX 권한 비트 확인")
def test_key_file_is_owner_only(tmp_path):
    key_file = str(tmp_path / "master.key")
    key_setup.write_key_file_atomic(key_file, b"K" * 32)
    assert stat.S_IMODE(os.stat(key_file).st_mode) == 0o600


# --- v1 → v2 승격 ---


@pytest.mark.asyncio
async def test_restoring_v1_backup_upgrades_to_v2_with_if_match(
    server, auth, tmp_path
):
    key = os.urandom(32)
    v1 = _v1_blob(key, PASSWORD)
    server.seed(v1)
    key_file = str(tmp_path / "master.key")

    await key_setup.restore_key(auth, key_file, _prompts())

    assert _read(key_file) == key
    assert blob_format(server.blob) == 2
    assert KeyBackupEngine().decrypt_from_backup(server.blob, PASSWORD) == key
    put = server.put_log[0]
    assert put["headers"]["If-Match"] == f'"{server.sha(v1)}"'
    assert [b for _v, b in server.history] == [v1]  # 교체된 v1 은 이력에 보존


@pytest.mark.asyncio
async def test_upgrade_failure_does_not_fail_restore(server, auth, tmp_path):
    """승격이 412 등으로 실패해도 복원은 성공한다(키는 이미 기록됨)."""
    key = os.urandom(32)
    v1 = _v1_blob(key, PASSWORD)
    server.seed(v1)
    server.fail_next_put_with = 412
    key_file = str(tmp_path / "master.key")

    assert await key_setup.restore_key(auth, key_file, _prompts()) == "restored"
    assert _read(key_file) == key
    assert server.blob == v1  # 서버는 그대로


@pytest.mark.asyncio
async def test_explicit_upgrade_backup(server, auth, tmp_path):
    key = os.urandom(32)
    server.seed(_v1_blob(key, PASSWORD))
    key_file = str(tmp_path / "master.key")
    with open(key_file, "wb") as f:
        f.write(key)
    assert await key_setup.upgrade_backup(auth, key_file, _prompts()) == "upgraded"
    assert blob_format(server.blob) == 2
    # 이미 v2 면 아무것도 쓰지 않는다
    before = len(server.put_log)
    assert await key_setup.upgrade_backup(auth, key_file, _prompts()) == "already_v2"
    assert len(server.put_log) == before


@pytest.mark.asyncio
async def test_upgrade_backup_refuses_when_local_key_differs(server, auth, tmp_path):
    v1 = _v1_blob(os.urandom(32), PASSWORD)
    server.seed(v1)
    key_file = str(tmp_path / "master.key")
    with open(key_file, "wb") as f:
        f.write(os.urandom(32))
    with pytest.raises(KeyBackupError, match="로컬 키와 다릅니다"):
        await key_setup.upgrade_backup(auth, key_file, _prompts())
    assert server.blob == v1


@pytest.mark.asyncio
async def test_migration_upgrade_uses_old_password_once(server, auth, tmp_path):
    key = os.urandom(32)
    server.seed(_v1_blob(key, PASSWORD))
    key_file = str(tmp_path / "master.key")
    with open(key_file, "wb") as f:
        f.write(key)
    assert await key_setup.upgrade_after_migration(auth, key_file, PASSWORD) is True
    assert blob_format(server.blob) == 2


@pytest.mark.asyncio
async def test_migration_upgrade_requires_matching_local_key(server, auth, tmp_path):
    v1 = _v1_blob(os.urandom(32), PASSWORD)
    server.seed(v1)
    key_file = str(tmp_path / "master.key")
    with open(key_file, "wb") as f:
        f.write(os.urandom(32))
    assert await key_setup.upgrade_after_migration(auth, key_file, PASSWORD) is False
    assert server.blob == v1 and server.put_log == []


@pytest.mark.asyncio
async def test_migration_upgrade_failures_never_raise(server, auth, tmp_path):
    key = os.urandom(32)
    server.seed(_v1_blob(key, PASSWORD))
    key_file = str(tmp_path / "master.key")
    with open(key_file, "wb") as f:
        f.write(key)
    assert await key_setup.upgrade_after_migration(auth, key_file, "wrong") is False
    # 서버 백업 없음 / 이미 v2 → False
    server.blob = None
    assert await key_setup.upgrade_after_migration(auth, key_file, PASSWORD) is False


# --- rewrap ---


@pytest.mark.asyncio
async def test_rewrap_changes_password_and_keeps_master_key(server, auth):
    key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(key, PASSWORD))
    before_sha = server.sha(server.blob)

    prompts = KeyPrompts(new_password=lambda: "brand new secret", password=lambda: PASSWORD)
    info = await key_setup.rewrap_key(auth, prompts)

    assert info.version == 2
    assert server.put_log[0]["headers"]["If-Match"] == f'"{before_sha}"'
    engine = KeyBackupEngine()
    assert engine.decrypt_from_backup(server.blob, "brand new secret") == key
    with pytest.raises(IntegrityError):
        engine.decrypt_from_backup(server.blob, PASSWORD)


@pytest.mark.asyncio
async def test_rewrap_aborts_on_412(server, auth):
    key = os.urandom(32)
    original = KeyBackupEngine().encrypt_for_backup(key, PASSWORD)
    server.seed(original)
    server.fail_next_put_with = 412
    prompts = KeyPrompts(new_password=lambda: "new secret 123", password=lambda: PASSWORD)
    with pytest.raises(KeyBackupPreconditionError):
        await key_setup.rewrap_key(auth, prompts)
    assert server.blob == original


# --- 서버 계약 / 비밀 취급 ---


@pytest.mark.asyncio
async def test_client_never_sends_unconditional_put(server, auth):
    client = KeyBackupClient(auth)
    blob = KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD)
    await client.create(blob)
    await client.replace(blob, server.sha(blob))
    for entry in server.put_log:
        assert "If-None-Match" in entry["headers"] or "If-Match" in entry["headers"]


@pytest.mark.asyncio
async def test_fetch_returns_none_when_missing_and_info_when_present(server, auth):
    client = KeyBackupClient(auth)
    assert await client.fetch() is None
    blob = KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD)
    await client.create(blob)
    fetched = await client.fetch()
    assert fetched is not None
    assert fetched[0] == blob
    assert fetched[1] == BackupInfo(1, server.sha(blob), 2)


@pytest.mark.asyncio
async def test_server_unreachable_raises_key_backup_error(tmp_path):
    client = KeyBackupClient(_Auth("http://127.0.0.1:1"))
    with pytest.raises(KeyBackupError):
        await client.fetch()


@pytest.mark.asyncio
async def test_password_never_logged_or_persisted(server, auth, tmp_path, caplog):
    """키 백업 암호는 로그·디스크 어디에도 남지 않는다(Q6)."""
    caplog.set_level(logging.DEBUG)
    secret = "super-secret-backup-pw"
    key_file = str(tmp_path / "master.key")
    await key_setup.provision_key(
        auth, key_file, {"exists": False}, _prompts(password=secret)
    )
    with pytest.raises(KeyBackupError):
        await key_setup.restore_key(
            auth, str(tmp_path / "other.key"), _prompts(password="wrong-secret-pw")
        )

    assert secret not in caplog.text and "wrong-secret-pw" not in caplog.text
    for name in os.listdir(tmp_path):
        data = _read(str(tmp_path / name))
        assert secret.encode() not in data and b"wrong-secret-pw" not in data
