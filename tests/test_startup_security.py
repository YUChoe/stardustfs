"""기동 흐름 회귀: 키 자동 생성·백업·복원이 없고, v1 저장소는 자동 이행한다.

로컬 mock 서버만 쓴다(운영 서버 접속 없음). ``daemon.serve`` 는 정리 콜백만 부르고 돌려보낸다.
"""

from __future__ import annotations

import inspect
import json
import os
import time

import pytest
import pytest_asyncio

import stardustfs
from stardustlib import client_state, daemon
from stardustlib.credential_store import CredentialStore
from stardustlib.key_backup_engine import KeyBackupEngine
from tests.key_mock import MockKeyServer, make_jwt


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


@pytest_asyncio.fixture
async def server():
    s = MockKeyServer()
    await s.start()
    yield s
    await s.stop()


@pytest.fixture
def fake_serve(monkeypatch):
    """상주 루프 대신 정리 콜백만 실행하고, 로컬 http mock 서버를 허용하도록 검증을 푼다."""
    from stardustlib.config_loader import ConfigLoader

    monkeypatch.setattr(ConfigLoader, "validate", lambda self, config: [])

    async def serve(metadata_db, cleanup, on_reload=None):
        await cleanup()

    monkeypatch.setattr(daemon, "serve", serve)


def _config(tmp_path, server, with_key: bool) -> dict:
    storage = tmp_path / "storage"
    storage.mkdir(exist_ok=True)
    config = {
        "version": 2,
        "server": {"url": server.url, "device_name": "pc-1"},
        "sources": [{"type": "directory", "id": "local-1", "path": str(storage)}],
        "metadata_db": str(tmp_path / "metadata.db"),
        "key_file": str(tmp_path / "master.key"),
        "sync": {"interval_seconds": 30, "conflict_strategy": "copy"},
        "p2p": {"port": 0, "enabled": False, "relay_enabled": False},
        "replication": {"enabled": False},
    }
    if with_key:
        with open(config["key_file"], "wb") as f:
            f.write(os.urandom(32))
    return config


def _v2_store(config, server) -> None:
    exp = time.time() + 900
    CredentialStore(config["metadata_db"]).save({
        "version": 2, "server_url": server.url, "user_id": "user-1",
        "device_id": "dev-1", "device_name": "pc-1", "audience": "device",
        "access_token": make_jwt({"sub": "user-1", "device_id": "dev-1", "exp": exp}),
        "refresh_token": "r", "access_expires_at": exp,
    })


def test_removed_auto_key_functions_are_gone():
    assert not hasattr(stardustfs, "_restore_key_from_server")
    assert not hasattr(stardustfs, "_backup_key_to_server")
    source = inspect.getsource(stardustfs)
    assert "STARDUST_KEY_PASSWORD" not in source
    assert "write_bytes" not in source  # 키 파일을 덮어쓰는 경로가 없다


@pytest.mark.asyncio
async def test_missing_key_file_is_reported_not_auto_restored(
    tmp_path, server, fake_serve
):
    """key_file 이 없으면 서버 백업이 있어도 자동 복원하지 않고 상태만 기록한다."""
    server.seed(KeyBackupEngine().encrypt_for_backup(os.urandom(32), "pw-123456"))
    config = _config(tmp_path, server, with_key=False)
    _v2_store(config, server)
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(SystemExit):
        await stardustfs.startup_v2(config, str(cfg_path))

    assert not os.path.exists(config["key_file"])
    assert server.key_get_count == 0 and server.put_log == []
    state = client_state.read_state(config["metadata_db"])
    assert state["key"] == "missing"


@pytest.mark.asyncio
async def test_startup_never_uploads_or_creates_key_when_present(
    tmp_path, server, fake_serve
):
    """키 파일이 있어도 기동 때 서버 키 백업을 읽거나 쓰지 않는다."""
    config = _config(tmp_path, server, with_key=True)
    _v2_store(config, server)
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(config), encoding="utf-8")
    key_before = open(config["key_file"], "rb").read()

    await stardustfs.startup_v2(config, str(cfg_path))

    assert server.key_get_count == 0 and server.put_log == []
    assert open(config["key_file"], "rb").read() == key_before
    assert client_state.read_state(config["metadata_db"]).get("key") is None


@pytest.mark.asyncio
async def test_startup_migrates_v1_store_automatically(tmp_path, server, fake_serve):
    config = _config(tmp_path, server, with_key=True)
    server.legacy_refresh = "legacy-refresh"
    store = CredentialStore(config["metadata_db"])
    store.save({
        "version": 1, "server_url": server.url, "access_token": "old",
        "refresh_token": "legacy-refresh", "access_expires_at": 0,
        "user_id": "user-1", "email": "u@example.com", "key_password": "kp",
    })
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(config), encoding="utf-8")

    await stardustfs.startup_v2(config, str(cfg_path))

    assert len(server.migrate_log) == 1
    saved = store.load()
    assert saved["version"] == 2 and saved["device_id"] == "dev-existing"
    assert "key_password" not in saved and "email" not in saved
