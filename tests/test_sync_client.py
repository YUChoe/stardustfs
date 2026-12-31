"""SyncClient 단위 테스트.

초기 동기화, 주기적 업로드, 오프라인→온라인 복구, 조건부 쓰기(첫 업로드·CAS),
키 불일치 처리를 검증한다. 키 백업 API는 key_setup 테스트에서 검증한다.
"""

import asyncio
import os
import tempfile
import time

import httpx
import pytest
import pytest_asyncio

from stardustlib.auth_client import AuthClient
from stardustlib.conflict_resolver import ConflictResolver
from stardustlib.metadata_store import MetadataStore
from stardustlib.sync_client import SyncClient


@pytest.fixture
def tmp_db_path(tmp_path):
    """임시 DB 경로."""
    return str(tmp_path / "metadata.db")


@pytest.fixture
def metadata_store(tmp_db_path):
    """초기화된 MetadataStore."""
    store = MetadataStore(tmp_db_path, b"\x00" * 32)
    store.initialize()
    return store


@pytest.fixture
def conflict_resolver(metadata_store):
    """ConflictResolver 인스턴스."""
    return ConflictResolver(metadata_store, "test-device")


@pytest_asyncio.fixture
async def auth_client(httpx_mock):
    """Mock된 AuthClient."""
    client = AuthClient("http://test-server", timeout=5.0)
    # 토큰을 직접 설정
    client._access_token = "test-token"
    client._refresh_token_value = "test-refresh"
    client._token_expires_at = time.time() + 3600
    client._user_id = "user-123"
    client._offline = False
    return client


@pytest_asyncio.fixture
async def sync_client(auth_client, metadata_store, conflict_resolver):
    """SyncClient 인스턴스."""
    sc = SyncClient(
        auth_client=auth_client,
        server_url="http://test-server",
        metadata_store=metadata_store,
        conflict_resolver=conflict_resolver,
        interval_seconds=1,
    )
    # 이 파일의 테스트는 전체 blob(레거시/폴백) 경로를 검증한다.
    # 레코드(증분) 경로는 test_sync_records_client.py에서 별도로 검증한다.
    sc._record_mode = False
    yield sc
    await sc.stop()


class TestInitialSync:
    """initial_sync() 테스트."""

    @pytest.mark.asyncio
    async def test_initial_sync_no_server_metadata(
        self, sync_client, httpx_mock
    ):
        """서버에 metadata가 없으면 (404) 로컬 DB를 강제 업로드한다."""
        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="GET",
            status_code=404,
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="PUT",
            json={"version": 1},
            status_code=200,
        )
        await sync_client.initial_sync()
        # 404 → force_upload PUT 수행, 에러 없이 완료

    @pytest.mark.asyncio
    async def test_initial_sync_network_error(
        self, sync_client, httpx_mock
    ):
        """네트워크 오류 시 로컬 DB 사용."""
        httpx_mock.add_exception(
            httpx.ConnectError("Connection refused"),
            url="http://test-server/sync/metadata",
        )
        await sync_client.initial_sync()
        # 에러 없이 완료 (오프라인 모드)

    @pytest.mark.asyncio
    async def test_initial_sync_server_error(
        self, sync_client, httpx_mock
    ):
        """서버 5xx 응답 시 로컬 DB 사용."""
        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="GET",
            status_code=500,
        )
        await sync_client.initial_sync()

    @pytest.mark.asyncio
    async def test_initial_sync_merges_new_records(
        self, sync_client, metadata_store, httpx_mock, tmp_path
    ):
        """서버 DB에 새 레코드가 있으면 로컬에 삽입."""
        # 서버 DB 생성
        server_db_path = str(tmp_path / "server.db")
        server_store = MetadataStore(server_db_path, b"\x00" * 32)
        server_store.initialize()
        server_store.insert(
            "/docs/readme.txt", "vol1", "readme.txt",
            100, time.time(), time.time(),
        )
        # version을 2로 설정
        conn = server_store._get_conn()
        conn.execute(
            "UPDATE files SET version = 2, sync_status = 'synced' "
            "WHERE virtual_path = '/docs/readme.txt'"
        )
        conn.commit()
        server_store.close()

        with open(server_db_path, "rb") as f:
            server_blob = f.read()

        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="GET",
            content=server_blob,
        )

        await sync_client.initial_sync()

        # 로컬에 레코드가 삽입되었는지 확인
        rec = metadata_store.lookup("/docs/readme.txt")
        assert rec is not None
        assert rec.version == 2
        assert rec.sync_status == "synced"

    @pytest.mark.asyncio
    async def test_initial_sync_server_version_higher(
        self, sync_client, metadata_store, httpx_mock, tmp_path
    ):
        """서버 version이 높으면 서버 메타데이터로 갱신."""
        # 로컬에 version=1 레코드 삽입
        metadata_store.insert(
            "/docs/file.txt", "vol1", "file.txt",
            50, time.time(), time.time(),
        )
        # sync_status를 synced로 설정
        metadata_store.set_sync_status("/docs/file.txt", "synced")
        conn = metadata_store._get_conn()
        conn.execute(
            "UPDATE files SET version = 1 WHERE virtual_path = '/docs/file.txt'"
        )
        conn.commit()

        # 서버 DB: version=3
        server_db_path = str(tmp_path / "server.db")
        server_store = MetadataStore(server_db_path, b"\x00" * 32)
        server_store.initialize()
        server_store.insert(
            "/docs/file.txt", "vol1", "file.txt",
            200, time.time(), time.time(),
        )
        conn2 = server_store._get_conn()
        conn2.execute(
            "UPDATE files SET version = 3, sync_status = 'synced' "
            "WHERE virtual_path = '/docs/file.txt'"
        )
        conn2.commit()
        server_store.close()

        with open(server_db_path, "rb") as f:
            server_blob = f.read()

        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="GET",
            content=server_blob,
        )

        await sync_client.initial_sync()

        rec = metadata_store.lookup("/docs/file.txt")
        assert rec is not None
        assert rec.version == 3
        assert rec.file_size == 200

    @pytest.mark.asyncio
    async def test_initial_sync_local_version_higher(
        self, sync_client, metadata_store, httpx_mock, tmp_path
    ):
        """로컬 version이 높으면 변경 없음 (다음 업로드 시 반영)."""
        # 로컬: version=5
        metadata_store.insert(
            "/docs/local.txt", "vol1", "local.txt",
            300, time.time(), time.time(),
        )
        conn = metadata_store._get_conn()
        conn.execute(
            "UPDATE files SET version = 5, sync_status = 'pending' "
            "WHERE virtual_path = '/docs/local.txt'"
        )
        conn.commit()

        # 서버: version=2
        server_db_path = str(tmp_path / "server.db")
        server_store = MetadataStore(server_db_path, b"\x00" * 32)
        server_store.initialize()
        server_store.insert(
            "/docs/local.txt", "vol1", "local.txt",
            100, time.time(), time.time(),
        )
        conn2 = server_store._get_conn()
        conn2.execute(
            "UPDATE files SET version = 2, sync_status = 'synced' "
            "WHERE virtual_path = '/docs/local.txt'"
        )
        conn2.commit()
        server_store.close()

        with open(server_db_path, "rb") as f:
            server_blob = f.read()

        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="GET",
            content=server_blob,
        )

        await sync_client.initial_sync()

        # 로컬 레코드 변경 없음
        rec = metadata_store.lookup("/docs/local.txt")
        assert rec is not None
        assert rec.version == 5
        assert rec.file_size == 300


class TestUploadMetadata:
    """upload_metadata() 테스트."""

    @pytest.mark.asyncio
    async def test_upload_success(
        self, sync_client, metadata_store, httpx_mock
    ):
        """업로드 성공 시 pending → synced."""
        metadata_store.insert(
            "/test.txt", "vol1", "test.txt",
            10, time.time(), time.time(),
        )
        # insert는 pending으로 설정됨

        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="PUT",
            status_code=200,
        )

        await sync_client.upload_metadata()

        rec = metadata_store.lookup("/test.txt")
        assert rec is not None
        assert rec.sync_status == "synced"

    @pytest.mark.asyncio
    async def test_upload_network_failure(
        self, sync_client, metadata_store, httpx_mock
    ):
        """업로드 실패 시 pending 유지."""
        metadata_store.insert(
            "/test.txt", "vol1", "test.txt",
            10, time.time(), time.time(),
        )

        httpx_mock.add_exception(
            httpx.ConnectError("Connection refused"),
            url="http://test-server/sync/metadata",
        )

        await sync_client.upload_metadata()

        rec = metadata_store.lookup("/test.txt")
        assert rec is not None
        assert rec.sync_status == "pending"

    @pytest.mark.asyncio
    async def test_upload_consecutive_failures_logged(
        self, sync_client, metadata_store, httpx_mock
    ):
        """3회 연속 실패 시 로그 기록 (에러 없이 계속)."""
        metadata_store.insert(
            "/test.txt", "vol1", "test.txt",
            10, time.time(), time.time(),
        )

        for _ in range(3):
            httpx_mock.add_response(
                url="http://test-server/sync/metadata",
                method="PUT",
                status_code=500,
            )
            await sync_client.upload_metadata()

        assert sync_client._consecutive_failures == 3


class TestConditionalWrites:
    """모든 blob PUT은 X-Base-Version 조건을 싣는다(헤더 없는 쓰기 없음)."""

    @pytest.mark.asyncio
    async def test_upload_sends_base_version(
        self, sync_client, metadata_store, httpx_mock
    ):
        metadata_store.insert(
            "/a.txt", "vol1", "a.txt", 10, time.time(), time.time(),
        )
        sync_client._last_synced_version = 4
        httpx_mock.add_response(
            url="http://test-server/sync/metadata", method="PUT",
            json={"version": 5},
        )
        await sync_client.upload_metadata()
        put = [r for r in httpx_mock.get_requests() if r.method == "PUT"][0]
        assert put.headers["X-Base-Version"] == "4"

    @pytest.mark.asyncio
    async def test_428_is_recorded_and_not_retried(
        self, sync_client, metadata_store, httpx_mock
    ):
        """428(조건 필요)은 재시도·병합 없이 상태 파일에 사유를 남긴다."""
        from stardustlib import client_state

        metadata_store.insert(
            "/a.txt", "vol1", "a.txt", 10, time.time(), time.time(),
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata", method="PUT",
            status_code=428, json={"detail": "x", "code": "precondition_required"},
        )
        await sync_client.upload_metadata()

        assert len(httpx_mock.get_requests()) == 1
        state = client_state.read_state(metadata_store._db_path)
        assert state["sync"] == "precondition_required"
        assert metadata_store.lookup("/a.txt").sync_status == "pending"

    @pytest.mark.asyncio
    async def test_mode_mismatch_is_recorded(
        self, sync_client, metadata_store, httpx_mock
    ):
        from stardustlib import client_state

        metadata_store.insert(
            "/a.txt", "vol1", "a.txt", 10, time.time(), time.time(),
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata", method="PUT",
            status_code=409, json={"detail": "x", "code": "mode_mismatch"},
        )
        await sync_client.upload_metadata()
        assert len(httpx_mock.get_requests()) == 1  # 병합 재시도 없음
        state = client_state.read_state(metadata_store._db_path)
        assert state["sync"] == "mode_mismatch"


class TestCreateUpload:
    """첫 업로드: X-Base-Version: 0 (생성 전용) + 409 시 병합 후 CAS 1회."""

    @pytest.mark.asyncio
    async def test_first_upload_sends_base_version_zero(
        self, sync_client, metadata_store, httpx_mock
    ):
        metadata_store.insert(
            "/a.txt", "vol1", "a.txt", 10, time.time(), time.time(),
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata", method="PUT",
            json={"version": 1},
        )
        await sync_client._create_upload()
        put = httpx_mock.get_requests()[0]
        assert put.headers["X-Base-Version"] == "0"
        assert sync_client._last_synced_version == 1
        assert metadata_store.lookup("/a.txt").sync_status == "synced"

    @pytest.mark.asyncio
    async def test_change_during_first_upload_is_sent_later(
        self, sync_client, metadata_store, httpx_mock
    ):
        """전송 중에 생긴 변경은 올라가지 않았으므로 synced가 되면 안 된다."""
        now = time.time()
        for name in ("a", "b"):
            metadata_store.insert(f"/{name}", "vol1", name, 10, now, now)

        def respond(_request):
            metadata_store.set_replication_status("/a", "replicated")
            metadata_store.insert("/new", "vol1", "new", 1, now, now)
            return httpx.Response(200, json={"version": 1})

        httpx_mock.add_callback(
            respond, url="http://test-server/sync/metadata", method="PUT")
        await sync_client._create_upload()
        pending = {f.virtual_path for f in metadata_store.get_pending_files()}
        assert pending == {"/a", "/new"}

    @pytest.mark.asyncio
    async def test_conflict_merges_then_uploads_once_with_cas(
        self, sync_client, metadata_store, httpx_mock, tmp_path
    ):
        """두 기기가 동시에 첫 업로드: 409를 받은 쪽은 병합 후 CAS 업로드 1회(강제)."""
        # 로컬 전용 레코드(서버에는 없음)
        metadata_store.insert(
            "/local.txt", "vol1", "local.txt", 10, time.time(), time.time(),
        )
        # 다른 기기가 먼저 올린 서버 DB
        server_db = str(tmp_path / "server.db")
        server_store = MetadataStore(server_db, b"\x00" * 32)
        server_store.initialize()
        server_store.insert(
            "/remote.txt", "vol2", "remote.txt", 5, time.time(), time.time(),
        )
        server_store.close()
        with open(server_db, "rb") as f:
            server_blob = f.read()

        url = "http://test-server/sync/metadata"
        httpx_mock.add_response(  # 1) 생성 전용 PUT → 409
            url=url, method="PUT", status_code=409,
            json={"detail": "exists", "code": "metadata_exists",
                  "current_version": 3, "mode": "blob"},
        )
        httpx_mock.add_response(  # 2) 상태 조회
            url=f"{url}/status", method="GET", json={"version": 3},
        )
        httpx_mock.add_response(  # 3) 서버 blob 다운로드
            url=url, method="GET", content=server_blob,
        )
        httpx_mock.add_response(  # 4) CAS 업로드
            url=url, method="PUT", json={"version": 4},
        )

        await sync_client._create_upload()

        puts = [r for r in httpx_mock.get_requests() if r.method == "PUT"]
        assert [r.headers["X-Base-Version"] for r in puts] == ["0", "3"]
        assert metadata_store.lookup("/remote.txt") is not None  # 병합됨
        # 두 번째 PUT 본문(= 서버에 남는 최종 DB)에 양쪽 파일이 모두 들어 있다
        uploaded = tmp_path / "uploaded.db"
        uploaded.write_bytes(puts[1].content)
        final = MetadataStore(str(uploaded), b"\x00" * 32)
        final.initialize()
        assert final.lookup("/local.txt") is not None
        assert final.lookup("/remote.txt") is not None
        final.close()
        assert sync_client._last_synced_version == 4
        assert metadata_store.lookup("/local.txt").sync_status == "synced"

    @pytest.mark.asyncio
    async def test_force_upload_even_without_pending(
        self, sync_client, metadata_store, httpx_mock
    ):
        """force=True는 pending이 없어도 CAS(blob) 업로드를 수행한다."""
        sync_client._last_synced_version = 3
        httpx_mock.add_response(
            url="http://test-server/sync/metadata", method="PUT",
            json={"version": 4},
        )
        await sync_client.upload_metadata(force=True)
        put = httpx_mock.get_requests()[0]
        assert put.headers["X-Base-Version"] == "3"
        assert sync_client._last_synced_version == 4

    @pytest.mark.asyncio
    async def test_no_headerless_put_anywhere(self):
        """소스에 헤더 없는 PUT /sync/metadata 경로(_force_upload)가 남아 있지 않다."""
        import inspect

        from stardustlib import sync_client as module

        source = inspect.getsource(module)
        assert "_force_upload" not in source
        assert not hasattr(module.SyncClient, "upload_key")
        assert not hasattr(module.SyncClient, "download_key")


class TestKeyMismatch:
    """KeyMismatchError는 AES-GCM 인증 실패(InvalidTag)일 때만. 그 외는 별도 오류."""

    @pytest.fixture
    def keyed_client(self, auth_client, metadata_store, conflict_resolver):
        sc = SyncClient(
            auth_client, "http://test-server", metadata_store,
            conflict_resolver, 1, encryption_key=os.urandom(32),
        )
        sc._record_mode = False
        return sc

    def test_invalid_tag_is_key_mismatch_and_flags_state(
        self, keyed_client, metadata_store
    ):
        from stardustlib import client_state
        from stardustlib.exceptions import KeyMismatchError

        other = SyncClient.__new__(SyncClient)
        other._encryption_key = os.urandom(32)
        blob = SyncClient._encrypt_blob(other, b"x" * 64)

        with pytest.raises(KeyMismatchError):
            keyed_client._decrypt_blob(blob)
        assert keyed_client.key_mismatch is True
        state = client_state.read_state(metadata_store._db_path)
        assert state["key"] == "mismatch"

    def test_short_blob_is_corrupt_not_key_mismatch(self, keyed_client):
        from stardustlib.exceptions import CorruptServerBlobError, KeyMismatchError

        with pytest.raises(CorruptServerBlobError) as exc:
            keyed_client._decrypt_blob(b"short")
        assert not isinstance(exc.value, KeyMismatchError)
        assert keyed_client.key_mismatch is False

    @pytest.mark.asyncio
    async def test_unreadable_db_is_metadata_sync_error(self, keyed_client):
        """복호화는 성공했지만 DB로 열 수 없으면 MetadataSyncError(키 불일치 아님)."""
        from stardustlib.exceptions import KeyMismatchError, MetadataSyncError

        blob = keyed_client._encrypt_blob(b"not a sqlite database" * 20)
        with pytest.raises(MetadataSyncError) as exc:
            await keyed_client._merge_server_metadata(blob)
        assert not isinstance(exc.value, KeyMismatchError)
        assert keyed_client.key_mismatch is False

    @pytest.mark.asyncio
    async def test_mismatch_stops_upload_and_keeps_pending(
        self, keyed_client, metadata_store, httpx_mock
    ):
        """불일치 상태에서는 업로드·병합을 하지 않는다(요청 없음)."""
        metadata_store.insert(
            "/a.txt", "vol1", "a.txt", 10, time.time(), time.time(),
        )
        keyed_client._key_mismatch = True
        await keyed_client.upload_metadata()
        await keyed_client._download_and_merge()
        await keyed_client.initial_sync()
        assert httpx_mock.get_requests() == []
        assert metadata_store.lookup("/a.txt").sync_status == "pending"

class TestPeriodicSync:
    """start_periodic_sync() / stop() 테스트."""

    @pytest.mark.asyncio
    @pytest.mark.httpx_mock(can_send_already_matched_responses=True, assert_all_responses_were_requested=False)
    async def test_periodic_sync_starts_and_stops(
        self, auth_client, metadata_store, conflict_resolver, httpx_mock
    ):
        """주기적 동기화 시작/중지."""
        sc = SyncClient(
            auth_client=auth_client,
            server_url="http://test-server",
            metadata_store=metadata_store,
            conflict_resolver=conflict_resolver,
            interval_seconds=1,
        )
        sc._record_mode = False  # 이 테스트는 blob 경로 검증
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/status",
            method="GET",
            json={"version": 0},
            status_code=200,
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="PUT",
            status_code=200,
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/wait?known_version=0",
            method="GET",
            json={"version": 0, "changed": False},
        )

        await sc.start_periodic_sync()
        assert sc._running is True
        assert sc._sync_task is not None

        # 잠시 대기 후 중지
        await asyncio.sleep(0.1)
        await sc.stop()
        assert sc._running is False

    @pytest.mark.asyncio
    @pytest.mark.httpx_mock(can_send_already_matched_responses=True, assert_all_responses_were_requested=False)
    async def test_periodic_sync_idempotent_start(
        self, auth_client, metadata_store, conflict_resolver, httpx_mock
    ):
        """이미 실행 중이면 중복 시작 안 함."""
        sc = SyncClient(
            auth_client=auth_client,
            server_url="http://test-server",
            metadata_store=metadata_store,
            conflict_resolver=conflict_resolver,
            interval_seconds=1,
        )
        sc._record_mode = False  # 이 테스트는 blob 경로 검증
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/status",
            method="GET",
            json={"version": 0},
            status_code=200,
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata",
            method="PUT",
            status_code=200,
        )
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/wait?known_version=0",
            method="GET",
            json={"version": 0, "changed": False},
        )

        await sc.start_periodic_sync()
        task1 = sc._sync_task
        await sc.start_periodic_sync()
        task2 = sc._sync_task
        assert task1 is task2
        await sc.stop()


class TestVersionWait:
    """버전 롱폴링(_wait_for_version) 테스트."""

    @pytest.mark.asyncio
    async def test_wait_changed_true(self, sync_client, httpx_mock):
        """changed=true 응답이면 True 반환."""
        sync_client._last_synced_version = 5
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/wait?known_version=5",
            method="GET",
            json={"version": 6, "changed": True},
        )
        async with httpx.AsyncClient() as client:
            result = await sync_client._wait_for_version(client)
        assert result is True

    @pytest.mark.asyncio
    async def test_wait_changed_false(self, sync_client, httpx_mock):
        """changed=false(타임아웃) 응답이면 False 반환."""
        sync_client._last_synced_version = 5
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/wait?known_version=5",
            method="GET",
            json={"version": 5, "changed": False},
        )
        async with httpx.AsyncClient() as client:
            result = await sync_client._wait_for_version(client)
        assert result is False

    @pytest.mark.asyncio
    async def test_wait_unsupported_404(self, sync_client, httpx_mock):
        """404면 _WaitUnsupported를 발생시킨다(구버전 서버)."""
        from stardustlib.sync_client import _WaitUnsupported

        sync_client._last_synced_version = 0
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/wait?known_version=0",
            method="GET",
            status_code=404,
        )
        async with httpx.AsyncClient() as client:
            with pytest.raises(_WaitUnsupported):
                await sync_client._wait_for_version(client)

    @pytest.mark.asyncio
    async def test_wait_server_error_returns_false(
        self, sync_client, httpx_mock
    ):
        """5xx면 False(다음 사이클 재시도)."""
        sync_client._last_synced_version = 2
        httpx_mock.add_response(
            url="http://test-server/sync/metadata/wait?known_version=2",
            method="GET",
            status_code=500,
        )
        async with httpx.AsyncClient() as client:
            result = await sync_client._wait_for_version(client)
        assert result is False
