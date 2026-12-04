#!/usr/bin/env python3
"""새 디바이스 key 복원 통합 테스트(로컬 mock 서버, 운영 서버 접속 없음).

멀티디바이스의 가장 기본 전제(새 PC에서 같은 계정으로 데이터 접근)를 검증한다.
  1. PC-A(첫 기기): 등록 시 키를 정해 v2 백업을 생성(``If-None-Match: *``)하고,
     같은 키로 암호화한 metadata 를 서버에 올린다(``X-Base-Version: 0``).
  2. PC-B(새 기기, key_file 없음): 등록 시 키 백업 암호로 키를 복원하고,
     복원한 키로 PC-A 의 metadata 를 복호화·병합한다.
  3. 키 불일치: 다른 키를 가진 기기는 동기화를 멈추고 로컬 키를 바꾸지 않는다.

서버는 ``tests/key_mock.py`` 의 조건부 쓰기 계약 mock 이다.
"""

from __future__ import annotations

import os
import tempfile
import time

import pytest
import pytest_asyncio

from stardustlib import client_state, key_setup
from stardustlib.conflict_resolver import ConflictResolver
from stardustlib.exceptions import KeyBackupError, KeyMismatchError
from stardustlib.key_backup_engine import KeyBackupEngine
from stardustlib.key_setup import KeyPrompts
from stardustlib.metadata_store import MetadataStore
from stardustlib.sync_client import SyncClient
from tests.key_mock import MockKeyServer

pytestmark = pytest.mark.asyncio

_PASSWORD = "user-key-password-1234"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


class _FakeAuthClient:
    """key_setup / SyncClient 가 요구하는 최소 인터페이스만 갖춘 AuthClient 대역."""

    def __init__(self, server_url: str) -> None:
        self.server_url = server_url.rstrip("/")

    async def get_valid_token(self) -> str:
        return "test-token"


@pytest_asyncio.fixture
async def key_server():
    server = MockKeyServer()
    await server.start()
    yield server
    await server.stop()


def _prompts(password: str = _PASSWORD) -> KeyPrompts:
    return KeyPrompts(new_password=lambda: password, password=lambda: password)


def _derive_db_key(master_key: bytes) -> bytes:
    """master_key에서 metadata DB 암호화 키를 파생한다 (stardustfs.py와 동일)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"stardustfs-metadata-db",
        info=b"db-encryption-key",
    )
    return hkdf.derive(master_key)


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


async def test_first_device_backup_then_new_device_restore_roundtrip(key_server):
    """PC-A 가 만든 백업을 PC-B 가 복원하면 같은 master_key 를 얻는다."""
    tmp = tempfile.mkdtemp()
    auth = _FakeAuthClient(key_server.url)
    key_file_a = os.path.join(tmp, "a", "master.key")
    key_file_b = os.path.join(tmp, "b", "master.key")

    assert await key_setup.provision_key(
        auth, key_file_a, {"exists": False}, _prompts()
    ) == "created"
    assert await key_setup.provision_key(
        auth, key_file_b, {"exists": True}, _prompts()
    ) == "restored"
    assert _read(key_file_a) == _read(key_file_b)


async def test_second_registration_never_overwrites_existing_backup(key_server):
    """이미 백업이 있으면 다른 기기가 생성 전용 쓰기로 덮어쓰지 못한다."""
    tmp = tempfile.mkdtemp()
    auth = _FakeAuthClient(key_server.url)
    await key_setup.provision_key(
        auth, os.path.join(tmp, "a.key"), {"exists": False}, _prompts()
    )
    first_blob = key_server.blob

    # 등록 응답이 'exists=false' 라고 (잘못) 알려도 서버가 412 로 막고 복원한다
    await key_setup.provision_key(
        auth, os.path.join(tmp, "b.key"), {"exists": False}, _prompts()
    )
    assert key_server.blob == first_blob, "기존 key 백업이 덮어쓰였음"
    assert _read(os.path.join(tmp, "a.key")) == _read(os.path.join(tmp, "b.key"))


async def test_restored_key_decrypts_metadata(key_server):
    """PC-B가 복원한 key로 PC-A가 올린 metadata를 복호화할 수 있다 (end-to-end)."""
    tmp = tempfile.mkdtemp()
    auth = _FakeAuthClient(key_server.url)
    key_file_a = os.path.join(tmp, "a", "master.key")
    await key_setup.provision_key(auth, key_file_a, {"exists": False}, _prompts())
    master_key = _read(key_file_a)

    # PC-A: metadata DB에 파일 기록 후 SyncClient로 암호화 업로드(첫 업로드는 생성 전용)
    db_key = _derive_db_key(master_key)
    store_a = MetadataStore(os.path.join(tmp, "a", "metadata.db"), db_key)
    store_a.initialize()
    store_a.insert("/shared.txt", "vol1", "phys/shared.txt", 123, time.time(), time.time())
    sync_a = SyncClient(auth, key_server.url, store_a,
                        ConflictResolver(store_a, "device-A"), encryption_key=db_key)
    sync_a._record_mode = False
    await sync_a._create_upload()
    assert key_server.metadata_blob is not None

    # PC-B: 새 디바이스 — 서버에서 key 복원
    key_file_b = os.path.join(tmp, "b", "master.key")
    await key_setup.provision_key(auth, key_file_b, {"exists": True}, _prompts())
    db_key_b = _derive_db_key(_read(key_file_b))
    store_b = MetadataStore(os.path.join(tmp, "b", "metadata.db"), db_key_b)
    store_b.initialize()
    sync_b = SyncClient(auth, key_server.url, store_b,
                        ConflictResolver(store_b, "device-B"), encryption_key=db_key_b)
    sync_b._record_mode = False

    await sync_b.initial_sync()
    rec = store_b.lookup("/shared.txt")
    assert rec is not None, "복원한 key로 PC-A의 metadata를 복호화하지 못함"
    assert rec.file_size == 123

    await sync_a.stop()
    await sync_b.stop()
    store_a.close()
    store_b.close()


async def test_wrong_key_stops_sync_and_keeps_local_key(key_server):
    """다른 키를 가진 기기는 서버 metadata 를 복호화하지 못해 동기화를 멈춘다.

    로컬 키 파일은 바이트 단위로 그대로이고, 상태 파일에 key_mismatch 가 남는다.
    """
    tmp = tempfile.mkdtemp()
    auth = _FakeAuthClient(key_server.url)

    # 서버 metadata 는 PC-A 의 키로 암호화돼 있다
    key_a = os.urandom(32)
    store_a = MetadataStore(os.path.join(tmp, "a.db"), _derive_db_key(key_a))
    store_a.initialize()
    store_a.insert("/x.txt", "vol1", "x", 1, time.time(), time.time())
    sync_a = SyncClient(auth, key_server.url, store_a,
                        ConflictResolver(store_a, "A"),
                        encryption_key=_derive_db_key(key_a))
    sync_a._record_mode = False
    await sync_a._create_upload()

    # PC-C 는 다른 키를 로컬에 가지고 있다
    key_c = os.urandom(32)
    key_file_c = os.path.join(tmp, "c.key")
    with open(key_file_c, "wb") as f:
        f.write(key_c)
    store_c = MetadataStore(os.path.join(tmp, "c.db"), _derive_db_key(key_c))
    store_c.initialize()
    sync_c = SyncClient(auth, key_server.url, store_c,
                        ConflictResolver(store_c, "C"),
                        encryption_key=_derive_db_key(key_c))
    sync_c._record_mode = False

    with pytest.raises(KeyMismatchError):
        await sync_c.initial_sync()
    assert sync_c.key_mismatch is True
    assert _read(key_file_c) == key_c  # 로컬 키 불변
    assert client_state.read_state(store_c._db_path)["key"] == "mismatch"
    puts_before = key_server.metadata_blob
    await sync_c.upload_metadata()  # 중단 상태: 서버 데이터를 건드리지 않는다
    assert key_server.metadata_blob == puts_before

    await sync_a.stop()
    await sync_c.stop()
    store_a.close()
    store_c.close()


async def test_wrong_password_fails_restore_and_creates_no_key_file(key_server):
    """잘못된 암호로는 복원이 실패하고 key_file 이 생성되지 않는다."""
    tmp = tempfile.mkdtemp()
    auth = _FakeAuthClient(key_server.url)
    await key_setup.provision_key(
        auth, os.path.join(tmp, "a.key"), {"exists": False}, _prompts()
    )
    key_file_b = os.path.join(tmp, "b.key")
    with pytest.raises(KeyBackupError):
        await key_setup.provision_key(
            auth, key_file_b, {"exists": True}, _prompts("wrong-password")
        )
    assert not os.path.isfile(key_file_b)


async def test_unreachable_server_raises_and_creates_no_key_file():
    """서버에 연결되지 않으면 오류로 알리고 로컬 키는 만들지 않는다."""
    tmp = tempfile.mkdtemp()
    auth = _FakeAuthClient("http://127.0.0.1:1")
    key_file = os.path.join(tmp, "a.key")
    with pytest.raises(KeyBackupError):
        await key_setup.provision_key(auth, key_file, {"exists": True}, _prompts())
    assert not os.path.exists(key_file)
