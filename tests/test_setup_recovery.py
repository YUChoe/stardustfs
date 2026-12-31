"""새 사용자가 막히던 경로의 회귀 테스트: 초기화 실패, 재마운트, 복제본 읽기, 상태 전파."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

import stardustfs
from stardustlib import chunker
from stardustlib.exceptions import (
    CoreInitError,
    HolderUnavailableError,
    InsufficientStorageError,
)
from stardustlib.gui.worker import Worker
from stardustlib.remote_mounts import RemoteMounter
from stardustlib.storage_pool import StoragePool


def _config(tmp_path) -> dict:
    return {
        "version": 2, "metadata_db": str(tmp_path / "meta.db"),
        "key_file": str(tmp_path / "master.key"),
        "sources": [{"id": "s1", "type": "directory", "path": str(tmp_path)}],
    }


# --- 라이브러리는 예외를 던지고, 종료는 진입점만 한다 ---


def test_build_core_raises_instead_of_exiting(tmp_path):
    with pytest.raises(CoreInitError):
        stardustfs._build_core(_config(tmp_path))  # 키 파일 없음


def test_cli_still_exits_with_code_1_without_a_key(tmp_path):
    from stardustlib.cli.dispatcher import run_cli

    path = tmp_path / "config.json"
    path.write_text(json.dumps(_config(tmp_path)), encoding="utf-8")
    args = SimpleNamespace(
        command="ls", config=str(path), path="/", long=False, json=False)
    assert run_cli(args) == 1


@pytest.mark.parametrize("error", [SystemExit(1), KeyboardInterrupt(), ValueError("x")])
def test_worker_survives_any_exception_and_reports_it(error):
    worker = Worker()
    results: list = []

    def fail():
        raise error

    worker.submit(fail, lambda ok, payload: results.append((ok, payload)))
    worker.submit(lambda: "after", lambda ok, payload: results.append((ok, payload)))
    deadline = time.monotonic() + 5
    while len(results) < 2 and time.monotonic() < deadline:
        worker.poll()
        time.sleep(0.01)
    assert results == [(False, error), (True, "after")]


def test_worker_poll_continues_after_a_failing_callback():
    worker = Worker()
    seen: list = []

    def bad(_ok, _payload):
        raise RuntimeError("callback")

    worker.submit(lambda: 1, bad)
    worker.submit(lambda: 2, lambda _ok, payload: seen.append(payload))
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        worker.poll()
        time.sleep(0.01)
    assert seen == [2]


# --- daemon이 도는 중에 등록된 기기 ---


class _Remote:
    """RemoteSource 대역."""

    online: set[str] = set()
    blobs: dict[str, bytes] = {}

    def __init__(self, source_id, device_id, auth_client, server_url):
        self.source_id, self.device_id = source_id, device_id
        self.is_remote, self.is_active, self.udp = True, False, None
        self.reads = 0

    def initialize(self):
        self.is_active = self.device_id in self.online

    def refresh(self, *, force=False):
        self.initialize()
        return self.is_active

    def set_udp_transport(self, fn):
        self.udp = fn

    def update_address(self, address):
        self.address = address

    def read_from_source(self, ref, source_id, file_size=None):
        self.reads += 1
        if self.device_id not in self.online:
            raise HolderUnavailableError("unreachable", self.device_id)
        return self.blobs[ref]


@pytest.fixture()
def remote(monkeypatch):
    monkeypatch.setattr("stardustlib.remote_source.RemoteSource", _Remote)
    monkeypatch.setattr(_Remote, "online", {"dev-b"})
    monkeypatch.setattr(_Remote, "blobs", {"ref-0": b"cipher"})
    return _Remote


def _pool():
    pool = StoragePool([], SimpleNamespace(), None, device_id="dev-a")
    mounter = RemoteMounter({}, pool, None, "http://x", "dev-a")
    pool.mount_fn = mounter.resolve
    return pool, mounter


def _chunk(digest=None):
    from stardustlib.models import ChunkRef

    return ChunkRef(index=0, chunk_ref="ref-0", source_id="s", device_id="dev-b",
                    size=6, hash=digest or chunker.chunk_hash(b"cipher"))


def test_unknown_device_is_mounted_on_first_read(remote):
    pool, _mounter = _pool()
    assert pool._read_chunk_bytes("/f", _chunk()) == b"cipher"
    assert "dev-b" in pool._remote_devices


def test_unreachable_unknown_device_is_named_and_not_mounted(remote):
    remote.online = set()
    pool, _mounter = _pool()
    with pytest.raises(HolderUnavailableError) as e:
        pool._read_chunk_bytes("/f", _chunk())
    assert e.value.holder == "dev-b" and pool._remote_devices == {}


@pytest.mark.asyncio
async def test_new_device_is_mounted_periodically_with_udp(remote):
    pool, mounter = _pool()
    mounter.mount_devices([{"id": "dev-a"}])
    transport = object()
    mounter.set_udp_transport(transport)

    async def devices():
        return [{"id": "dev-a"}, {"id": "dev-b"}]

    task = asyncio.create_task(mounter.run(devices, interval=0.01))
    for _ in range(200):
        if pool._remote_devices:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    assert list(pool._remote_devices) == ["dev-b"]
    assert pool._remote_devices["dev-b"].udp is transport
    assert mounter.mount_devices(await devices()) == 0  # 두 번 마운트하지 않는다


def test_mounted_device_follows_its_new_address(remote):
    pool, mounter = _pool()
    mounter.mount_devices([{"id": "dev-b", "connection_address": "10.0.0.2:9090"}])
    mounter.mount_devices([{"id": "dev-b", "connection_address": "10.0.0.7:9090"}])
    assert pool._remote_devices["dev-b"].address == "10.0.0.7:9090"


def test_remote_source_changes_address_only_while_active():
    from stardustlib.remote_source import RemoteSource

    source = RemoteSource("r", "dev-b", None, "https://x")
    source._peer_address = "10.0.0.2:9090"
    source.update_address("10.0.0.7:9090")
    assert source._peer_address == "10.0.0.2:9090"  # 비활성은 refresh가 맡는다
    source._active = True
    source.update_address(None)
    source.update_address("10.0.0.7:9090")
    assert source._peer_address == "10.0.0.7:9090"


# --- 보관 기기가 꺼졌을 때 복제본으로 읽기 ---


def test_replica_is_used_when_the_holder_is_off_without_repeated_timeouts(remote):
    pool, mounter = _pool()
    mounter.mount_devices([{"id": "dev-b"}])
    remote.online = set()  # 서버는 온라인으로 보지만 실제로는 닿지 않는다
    source = pool._remote_devices["dev-b"]
    skipped = []
    pool.replica_fetch_fn = lambda path, index, digest, skip: (
        skipped.append(skip) or b"cipher")
    assert pool._read_chunk_bytes("/f", _chunk()) == b"cipher"
    source.is_active, before = True, source.reads
    assert pool._read_chunk_bytes("/f", _chunk()) == b"cipher"
    assert source.reads == before  # 다음 청크는 꺼진 기기를 먼저 기다리지 않는다
    assert skipped == [{"dev-b"}] * 2  # 복제본 조회도 꺼진 기기를 다시 묻지 않는다


def test_copy_hosted_on_this_device_is_read_without_network(remote):
    pool, _mounter = _pool()
    pool.mount_fn = lambda _d: pytest.fail("다른 기기에 묻지 않아야 한다")
    pool.hosted_fetch_fn = lambda path, index, digest: b"cipher"
    assert pool._read_chunk_bytes("/f", _chunk()) == b"cipher"


def test_hosted_copy_is_verified_and_owner_checked():
    from stardustlib.replication_manager import ReplicationManager

    manager = ReplicationManager.__new__(ReplicationManager)
    manager._auth = SimpleNamespace(user_id="u1")
    asked = []
    manager.hosted_store = SimpleNamespace(
        fetch=lambda chunk_id, user: asked.append(user) or b"cipher")
    digest = chunker.chunk_hash(b"cipher")
    assert manager.fetch_hosted_chunk("/f", 0, digest) == b"cipher"
    assert manager.fetch_hosted_chunk("/f", 0, "0" * 64) is None  # 손상된 사본
    assert asked == ["u1", "u1"]

    def missing(*_a):
        raise FileNotFoundError

    manager.hosted_store = SimpleNamespace(fetch=missing)
    assert manager.fetch_hosted_chunk("/f", 0, digest) is None


def test_holder_is_retried_when_no_replica_exists(remote):
    pool, _mounter = _pool()
    remote.online = set()
    pool.replica_fetch_fn = lambda *_a: None
    with pytest.raises(HolderUnavailableError):
        pool._read_chunk_bytes("/f", _chunk())
    remote.online = {"dev-b"}
    pool.mount_fn = lambda _d: SimpleNamespace(
        is_active=True, read_from_source=lambda *_a: b"cipher")
    assert pool._read_chunk_bytes("/f", _chunk()) == b"cipher"  # 켜면 곧바로 된다


def test_unreachable_replication_holder_is_not_chosen_again():
    from stardustlib.replication_manager import ReplicationManager

    async def run():
        mgr = ReplicationManager.__new__(ReplicationManager)
        mgr._unreachable, mgr._quota_blocked, mgr._target_copies = {}, {}, 3
        mgr._udp_send = None
        excluded, calls = [], []

        async def placement(_t, _size, exclude, exclude_locations=None):
            excluded.append(list(exclude))
            return [] if "dev-b" in exclude else [{"device_id": "dev-b"}]

        async def relay(device_id, _op, _payload):
            calls.append(device_id)
            raise OSError("Relay timeout")

        async def peer(_device_id, _body):
            return None

        mgr._placement, mgr._relay_op, mgr._peer_payload = placement, relay, peer
        mgr._storage_pool = SimpleNamespace(sources=[])
        for _ in range(3):
            await mgr._fill_locations(
                "t", "c", b"x", [], {}, 1, self_dev="dev-a", origin=None,
                virtual_path="/f", chunk=None, digest="", chunk_index=0)
        return excluded, calls

    excluded, calls = asyncio.run(run())
    assert calls == ["dev-b"]  # 첫 청크에서만 기다린다
    assert "dev-b" in excluded[1] and "dev-b" in excluded[2]


# --- daemon 위임 오류가 종류를 유지한다 ---


@pytest.mark.asyncio
@pytest.mark.parametrize("error, check", [
    (HolderUnavailableError("off", "dev-b"), lambda e: e.holder == "dev-b"),
    (InsufficientStorageError("full"), lambda e: True),
])
async def test_transfer_errors_keep_their_type_over_the_daemon_channel(
    tmp_path, error, check
):
    from stardustlib.daemon_control import DaemonControlServer, transfer_via_daemon

    def fail(_path):
        raise error

    db = str(tmp_path / "meta.db")
    server = DaemonControlServer(SimpleNamespace(read_file=fail), None, db)
    await server.start()
    try:
        with pytest.raises(type(error)) as e:
            await asyncio.to_thread(
                transfer_via_daemon, db, "get", "/f", str(tmp_path / "out"))
        assert check(e.value)
    finally:
        await server.stop()


# --- 업로드 중에 바뀐 상태를 잃지 않는다 ---


def test_change_during_upload_stays_pending(tmp_path):
    from stardustlib.metadata_store import MetadataStore

    store = MetadataStore(str(tmp_path / "m.db"), None)
    store.initialize()
    try:
        store.insert("/f", "s1", "p", 1, 0.0, 0.0)
        uploaded = store.get_pending_files()[0]
        store.set_replication_status("/f", "replicated")  # 업로드하는 사이 백업 완료
        store.mark_synced("/f", uploaded.version)
        assert [f.virtual_path for f in store.get_pending_files()] == ["/f"]
        store.mark_synced("/f", store.get_pending_files()[0].version)
        assert store.get_pending_files() == []
    finally:
        store.close()


def test_uploaded_record_carries_the_backup_status(tmp_path):
    """다른 기기의 백업 열이 항상 '—'로 보이던 원인: 업로드 대상에서 상태가 빠졌다."""
    from stardustlib.metadata_records import (
        deserialize_metadata, serialize_metadata)
    from stardustlib.metadata_store import MetadataStore

    store = MetadataStore(str(tmp_path / "m.db"), None)
    store.initialize()
    store.insert("/f", "s1", "p", 1, 1.0, 1.0, device_id="dev-a")
    store.set_replication_status("/f", "pending")
    (record,) = store.get_pending_files()
    assert deserialize_metadata(
        serialize_metadata(record)).replication_status == "pending"
