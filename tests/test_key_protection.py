"""키 백업이 서버 데이터와 다른 키로 바뀌거나 만들어지지 않는지 확인한다.

로컬 mock 서버만 쓴다(운영 서버 접속 없음).
"""

from __future__ import annotations

import argparse
import asyncio
import os

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from stardustlib.cli import commands_security
from stardustlib.exceptions import KeyBackupError
from stardustlib.gui import actions
from stardustlib.key_backup_engine import KeyBackupEngine
from stardustlib.key_check import derive_metadata_key
from tests.key_mock import MockKeyServer

K1, K2 = b"\x01" * 32, b"\x02" * 32
OLD, NEW = "first-password", "second-password"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


@pytest_asyncio.fixture
async def server():
    s = MockKeyServer()
    await s.start()
    yield s
    await s.stop()


def _server_data(key: bytes) -> bytes:
    """서버 형식(iv + tag + ciphertext)의 암호화 메타데이터."""
    iv = os.urandom(12)
    sealed = AESGCM(derive_metadata_key(key)).encrypt(iv, b"metadata", None)
    return iv + sealed[-16:] + sealed[:-16]


async def _pc(tmp_path, server, local_key: bytes | None = None) -> str:
    """등록까지 마친 PC. local_key가 있으면 키 파일도 둔다."""
    cfg = actions.create_config(str(tmp_path / "pc"), server.url, "pc")
    server.codes["AAAA1111"] = "dev-a"
    await asyncio.to_thread(actions.enroll_code, cfg, "AAAA-1111", None)
    if local_key is not None:
        (tmp_path / "pc" / "master.key").write_bytes(local_key)
    return cfg


def _backup_key(server, password: str) -> bytes:
    return KeyBackupEngine().decrypt_from_backup(server.blob, password)


# --- 현재 암호 없이 바꾸기 ---


@pytest.mark.asyncio
async def test_forgotten_password_is_replaced_when_the_key_opens_the_data(
        tmp_path, server):
    server.seed(KeyBackupEngine().encrypt_for_backup(K1, OLD))
    server.metadata_blob = _server_data(K1)
    cfg = await _pc(tmp_path, server, K1)
    await asyncio.to_thread(actions.change_password, cfg, "", NEW)
    assert _backup_key(server, NEW) == K1


@pytest.mark.asyncio
@pytest.mark.parametrize("data, code", [
    (_server_data(K1), "mismatch"),
    (None, "unverified"),  # 비교할 데이터가 없으면 맞는 키인지 알 수 없다
])
async def test_other_key_never_replaces_the_backup(tmp_path, server, data, code):
    server.seed(KeyBackupEngine().encrypt_for_backup(K1, OLD))
    server.metadata_blob = data
    before = server.blob
    cfg = await _pc(tmp_path, server, K2)
    with pytest.raises(KeyBackupError) as e:
        await asyncio.to_thread(actions.change_password, cfg, "", NEW)
    assert e.value.code == code
    assert server.blob == before and server.put_log == []


@pytest.mark.asyncio
async def test_backup_is_kept_when_the_server_cannot_be_checked(tmp_path, server):
    server.seed(KeyBackupEngine().encrypt_for_backup(K1, OLD))
    cfg = await _pc(tmp_path, server, K1)
    before = server.blob
    await server.stop()
    with pytest.raises(KeyBackupError) as e:
        await asyncio.to_thread(actions.change_password, cfg, "", NEW)
    assert e.value.code == "network" and server.blob == before


# --- 데이터는 있는데 키 백업이 없는 계정 ---


@pytest.mark.asyncio
async def test_new_pc_does_not_create_a_key_for_existing_data(tmp_path, server):
    server.metadata_blob = _server_data(K1)
    cfg = await _pc(tmp_path, server)
    status = await asyncio.to_thread(actions.key_status, cfg)
    assert status == {"backup_exists": False, "has_data": True, "local_key": False}
    with pytest.raises(KeyBackupError) as e:
        await asyncio.to_thread(actions.create_key, cfg, NEW)
    assert e.value.code == "data_without_backup"
    assert server.blob is None and actions.setup_state(cfg) == "key"


@pytest.mark.asyncio
async def test_existing_pc_backs_up_first_then_the_new_pc_restores(tmp_path, server):
    server.metadata_blob = _server_data(K1)
    old_pc = await _pc(tmp_path / "old", server, K1)
    new_pc = await _pc(tmp_path / "new", server)
    await asyncio.to_thread(actions.change_password, old_pc, "", NEW)
    assert await asyncio.to_thread(actions.restore_key, new_pc, NEW) == "restored"
    assert (tmp_path / "new" / "pc" / "master.key").read_bytes() == K1


@pytest.mark.asyncio
async def test_unrelated_local_key_is_not_backed_up(tmp_path, server):
    server.metadata_blob = _server_data(K1)
    cfg = await _pc(tmp_path, server, K2)
    with pytest.raises(KeyBackupError) as e:
        await asyncio.to_thread(actions.create_key, cfg, NEW)
    assert e.value.code == "mismatch" and server.blob is None


@pytest.mark.asyncio
async def test_new_account_still_creates_its_first_key(tmp_path, server):
    cfg = await _pc(tmp_path, server)
    status = await asyncio.to_thread(actions.key_status, cfg)
    assert status["has_data"] is False
    assert await asyncio.to_thread(actions.create_key, cfg, NEW) == "created"
    assert _backup_key(server, NEW) == (tmp_path / "pc" / "master.key").read_bytes()


# --- CLI ---


def _args(cfg, **kw):
    return argparse.Namespace(config=cfg, server=None, replace=False, **kw)


@pytest.mark.asyncio
async def test_cli_enrol_points_to_the_existing_pc(
        tmp_path, server, monkeypatch, capsys):
    server.metadata_blob = _server_data(K1)
    server.codes["BBBB2222"] = "dev-b"
    cfg = actions.create_config(str(tmp_path / "pc"), server.url, "pc")
    monkeypatch.setattr(commands_security.getpass, "getpass",
                        lambda _p: pytest.fail("암호를 묻기 전에 멈춰야 한다"))
    assert await commands_security.cmd_enroll(_args(cfg, code="BBBB-2222")) == 3
    out = "".join(capsys.readouterr())
    assert "stardustfs key backup" in out and "stardustfs key restore" in out
    assert server.blob is None


@pytest.mark.asyncio
async def test_cli_key_backup(tmp_path, server, monkeypatch):
    server.metadata_blob = _server_data(K1)
    cfg = await _pc(tmp_path, server, K1)
    monkeypatch.setattr(commands_security.getpass, "getpass", lambda _p: NEW)
    assert await commands_security.cmd_key(_args(cfg, key_command="backup")) == 0
    assert _backup_key(server, NEW) == K1
