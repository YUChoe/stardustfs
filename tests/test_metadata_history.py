"""메타데이터 버전 조회·선택 버전 복원(정방향 쓰기) 테스트.

HTTP는 pytest-httpx로 모킹한다(운영 서버 접속 없음).
"""

from __future__ import annotations

import base64
import json
import os
import time

import pytest
import pytest_asyncio

from stardustlib import metadata_history
from stardustlib.auth_client import AuthClient
from stardustlib.conflict_resolver import ConflictResolver
from stardustlib.exceptions import SyncError
from stardustlib.metadata_history import VersionNotRetainedError
from stardustlib.metadata_store import MetadataStore
from stardustlib.models import ChunkRef
from stardustlib.sync_client import SyncClient

BASE = "http://test-server"
KEY = b"\x00" * 32


@pytest_asyncio.fixture
async def auth():
    client = AuthClient(BASE, timeout=5.0)
    client._access_token = "tok"
    client._refresh_token_value = "r"
    client._token_expires_at = time.time() + 3600
    client._device_id = "dev-1"
    return client


def _store(tmp_path, name: str) -> MetadataStore:
    store = MetadataStore(str(tmp_path / name), KEY)
    store.initialize()
    return store


def _sync_client(auth, store, record_mode: bool) -> SyncClient:
    client = SyncClient(
        auth, BASE, store, ConflictResolver(store, "dev-1"), 1, encryption_key=None,
    )
    client._record_mode = record_mode
    client._last_synced_version = 5
    return client


def _snapshot_blob(tmp_path) -> bytes:
    """버전 3 시점의 서버 DB: /a.txt(v2), /b.txt(v1)."""
    snap = _store(tmp_path, "snap.db")
    now = time.time()
    snap.insert("/a.txt", "vol1", "a-old", 10, now, now)
    snap.insert("/b.txt", "vol1", "b-old", 20, now, now)
    conn = snap._get_conn()
    conn.execute("UPDATE files SET version = 2, sync_status = 'synced' "
                 "WHERE virtual_path = '/a.txt'")
    conn.execute("UPDATE files SET version = 1, sync_status = 'synced' "
                 "WHERE virtual_path = '/b.txt'")
    conn.commit()
    snap.close()
    with open(tmp_path / "snap.db", "rb") as f:
        return f.read()


@pytest.mark.asyncio
async def test_fetch_versions_blob_mode(auth, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/versions", method="GET",
        json={"mode": "blob", "current_version": 5, "versions": [
            {"version": 5, "uploaded_at": "t", "size": 1,
             "uploaded_by_device_id": "dev-1"}]},
    )
    info = await metadata_history.fetch_versions(auth)
    assert info["mode"] == "blob" and info["versions"][0]["version"] == 5
    assert httpx_mock.get_requests()[0].headers["Authorization"] == "Bearer tok"


@pytest.mark.asyncio
async def test_fetch_versions_old_server_404(auth, httpx_mock):
    httpx_mock.add_response(url=f"{BASE}/sync/metadata/versions", status_code=404)
    with pytest.raises(SyncError, match="서버 업데이트"):
        await metadata_history.fetch_versions(auth)


@pytest.mark.asyncio
async def test_restore_blob_version_is_a_forward_write(auth, httpx_mock, tmp_path):
    """복원은 서버를 되감지 않고 version을 올려 pending 으로 새로 쓴다."""
    store = _store(tmp_path, "local.db")
    now = time.time()
    # 현재 로컬: /a.txt 는 수정됨(v4), /c.txt 는 로컬에만 있음, /b.txt 는 삭제됨(없음)
    store.insert("/a.txt", "vol1", "a-new", 99, now, now)
    store.insert("/c.txt", "vol1", "c", 5, now, now)
    conn = store._get_conn()
    conn.execute("UPDATE files SET version = 4, sync_status = 'synced'")
    conn.commit()
    client = _sync_client(auth, store, record_mode=False)

    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/versions", method="GET",
        json={"mode": "blob", "current_version": 5, "versions": []},
    )
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata?version=3", method="GET",
        content=_snapshot_blob(tmp_path),
    )
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata", method="PUT", json={"version": 6},
    )

    report = await metadata_history.restore_version(client, 3)

    assert sorted(report.restored) == ["/a.txt", "/b.txt"]
    assert report.tombstoned == ["/c.txt"]
    assert report.uploaded is True

    a = store.lookup("/a.txt")
    assert a.physical_path == "a-old" and a.file_size == 10
    assert a.version == 5  # max(local 4, snapshot 2) + 1 → 다른 기기가 최신으로 받아들인다
    b = store.lookup("/b.txt")
    assert b is not None and b.physical_path == "b-old" and b.version == 2
    c = store.lookup_any("/c.txt")
    assert c.deleted is True and c.version == 5  # tombstone(version+1)

    put = [r for r in httpx_mock.get_requests() if r.method == "PUT"][0]
    assert put.headers["X-Base-Version"] == "5"  # 현재 버전 기준 CAS
    assert client._last_synced_version == 6
    assert store.get_pending_files() == []
    store.close()


@pytest.mark.asyncio
async def test_restore_unchanged_records_are_not_rewritten(auth, httpx_mock, tmp_path):
    """이미 같은 내용이면 version을 올리지 않는다(불필요한 쓰기 없음)."""
    store = _store(tmp_path, "local.db")
    snap_blob = _snapshot_blob(tmp_path)
    # 로컬을 스냅샷과 동일하게 맞춘다
    now = time.time()
    snap = MetadataStore(str(tmp_path / "snap.db"), KEY)
    snap.initialize()
    for rec in (snap.lookup("/a.txt"), snap.lookup("/b.txt")):
        store.insert(rec.virtual_path, rec.source_id, rec.physical_path,
                     rec.file_size, rec.created_at, rec.modified_at)
        store._get_conn().execute(
            "UPDATE files SET modified_at = ?, version = ?, sync_status = 'synced' "
            "WHERE virtual_path = ?",
            (rec.modified_at, rec.version, rec.virtual_path),
        )
    store._get_conn().commit()
    snap.close()
    client = _sync_client(auth, store, record_mode=False)

    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/versions", method="GET",
        json={"mode": "blob", "current_version": 5, "versions": []},
    )
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata?version=3", method="GET", content=snap_blob,
    )

    report = await metadata_history.restore_version(client, 3)
    assert report.restored == [] and report.tombstoned == []
    assert store.lookup("/a.txt").version == 2
    assert [r for r in httpx_mock.get_requests() if r.method == "PUT"] == []
    store.close()


@pytest.mark.asyncio
async def test_restore_410_leaves_local_untouched(auth, httpx_mock, tmp_path):
    store = _store(tmp_path, "local.db")
    now = time.time()
    store.insert("/keep.txt", "vol1", "k", 1, now, now)
    client = _sync_client(auth, store, record_mode=False)
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/versions", method="GET",
        json={"mode": "blob", "current_version": 30, "versions": []},
    )
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata?version=1", status_code=410,
        json={"code": "version_not_retained"},
    )
    with pytest.raises(VersionNotRetainedError):
        await metadata_history.restore_version(client, 1)
    assert store.lookup("/keep.txt").sync_status == "pending"
    assert [r for r in httpx_mock.get_requests() if r.method == "PUT"] == []
    store.close()


@pytest.mark.asyncio
async def test_restore_reports_missing_local_chunks(auth, httpx_mock, tmp_path):
    """복원한 파일의 로컬 청크가 이미 없으면 누락 목록에 올린다."""
    from stardustlib.storage_source import DirectorySource
    from stardustlib.storage_pool import StoragePool

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    source = DirectorySource("vol1", str(src_dir))
    source.initialize()
    store = _store(tmp_path, "local.db")
    pool = StoragePool([source], store)
    client = SyncClient(
        auth, BASE, store, ConflictResolver(store, "dev-1"), 1,
        encryption_key=None, storage_pool=pool,
    )
    client._record_mode = False
    client._last_synced_version = 5

    # 스냅샷의 /a.txt 는 청크 표현, 청크 파일은 디스크에 없다
    snap = _store(tmp_path, "snap.db")
    now = time.time()
    snap.insert("/a.txt", "vol1", "", 10, now, now)
    snap.put_chunks("/a.txt", [ChunkRef(0, "ab/missing_c0000", "vol1", None, 10, "h")])
    snap.commit()
    snap.close()
    with open(tmp_path / "snap.db", "rb") as f:
        blob = f.read()

    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/versions", method="GET",
        json={"mode": "blob", "current_version": 5, "versions": []},
    )
    httpx_mock.add_response(url=f"{BASE}/sync/metadata?version=3", content=blob)
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata", method="PUT", json={"version": 6},
    )

    report = await metadata_history.restore_version(client, 3)
    assert "/a.txt" in report.restored
    assert report.missing == ["/a.txt"]
    store.close()


@pytest.mark.asyncio
async def test_restore_records_mode_snapshot(auth, httpx_mock, tmp_path):
    """records 모드는 snapshot 응답(암호화 레코드)을 복호화해 같은 규칙으로 복원한다."""
    from stardustlib.metadata_records import (
        pad_plaintext,
        record_id_for,
        serialize_metadata,
    )
    from stardustlib.models import FileMetadata

    store = _store(tmp_path, "local.db")
    now = time.time()
    store.insert("/gone.txt", "vol1", "g", 1, now, now)
    store._get_conn().execute("UPDATE files SET sync_status='synced', version=3")
    store._get_conn().commit()
    key = os.urandom(32)
    client = SyncClient(
        auth, BASE, store, ConflictResolver(store, "dev-1"), 1, encryption_key=key,
    )
    client._record_mode = True
    client._last_synced_version = 5

    rec = FileMetadata("/old.txt", "vol1", "old", 7, now, now, version=2)
    padded = pad_plaintext(serialize_metadata(rec, []))
    encrypted = client._encrypt_blob(padded)
    subkey = client._get_record_subkey()
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/versions", method="GET",
        json={"mode": "records", "current_version": 5, "restorable_from_version": 1},
    )
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/records/snapshot?version=2", method="GET",
        json={"version": 2, "current_version": 5, "records": [{
            "record_id": record_id_for(subkey, "/old.txt"),
            "record_version": 2,
            "encrypted_record": base64.b64encode(encrypted).decode("ascii"),
        }]},
    )
    httpx_mock.add_response(
        url=f"{BASE}/sync/metadata/records", method="PUT", json={"version": 6},
    )

    report = await metadata_history.restore_version(client, 2)

    assert report.restored == ["/old.txt"] and report.tombstoned == ["/gone.txt"]
    old = store.lookup("/old.txt")
    assert old.physical_path == "old" and old.version == 3
    put = [r for r in httpx_mock.get_requests() if r.method == "PUT"][0]
    assert json.loads(put.content)["base_version"] == 5
    store.close()


@pytest.mark.asyncio
async def test_restore_refused_in_key_mismatch_state(auth, httpx_mock, tmp_path):
    store = _store(tmp_path, "local.db")
    client = _sync_client(auth, store, record_mode=False)
    client._key_mismatch = True
    with pytest.raises(SyncError, match="키 불일치"):
        await metadata_history.restore_version(client, 1)
    assert httpx_mock.get_requests() == []
    store.close()
