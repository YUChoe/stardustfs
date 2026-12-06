"""구현된 서버(별도 저장소)와 클라이언트의 실제 HTTP 통합 시나리오.

서버를 임시 DB·127.0.0.1 빈 포트로 직접 띄운다(``tests/local_server.py``). 운영 서버와 외부
네트워크에는 접속하지 않는다. 서버 저장소 경로를 ``STARDUST_SERVER_REPO`` 로 줄 때만 실행한다.

    STARDUST_SERVER_REPO=C:/path/to/stardustfs-server-security-hardening \
    PYTHONPATH=. .venv/Scripts/python -m pytest tests/test_local_server_integration.py -q

KDF 반복 횟수는 줄이지 않는다(PBKDF2-SHA256 600,000회 그대로 서버가 받는 v2 blob 호환 확인).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time

import httpx
import pytest
import pytest_asyncio

from stardustlib import client_state, key_setup, metadata_history
from stardustlib.auth_client import AuthClient
from stardustlib.conflict_resolver import ConflictResolver
from stardustlib.credential_store import CredentialStore
from stardustlib.device_manager import DeviceManager
from stardustlib.enrollment import enroll_device, migrate_if_needed
from stardustlib.exceptions import (
    EnrollmentError,
    EnrollmentRequiredError,
    IntegrityError,
)
from stardustlib.key_backup_engine import KeyBackupEngine, blob_format
from stardustlib.key_setup import KeyBackupClient, KeyPrompts
from stardustlib.metadata_store import MetadataStore
from stardustlib.peer_auth import PeerAuthorizer
from stardustlib.peer_token import (
    SCOPE_DELETE,
    SCOPE_FILE,
    SCOPE_REPLICA,
    PeerTokenError,
    PeerTokenProvider,
)
from stardustlib.sync_client import SyncClient
from tests import local_server as ls

REPO = os.environ.get("STARDUST_SERVER_REPO", "")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not REPO or not os.path.isdir(REPO),
        reason="STARDUST_SERVER_REPO(서버 저장소 경로) 미설정 — 로컬 통합 테스트 생략",
    ),
]

PASSWORD = "integration-backup-pw"
USER_PW = "web-password-12345"
CHUNK_A = "a" * 64
CHUNK_B = "b" * 64


# --- fixtures / helpers ---


@pytest.fixture(scope="module")
def server():
    workdir = ls.tempdir()
    srv = ls.start_server(REPO, workdir)
    yield srv
    srv.stop()
    shutil.rmtree(workdir, ignore_errors=True)


class Web:
    """웹 대시보드 세션(웹 토큰)."""

    def __init__(self, server) -> None:
        self.url = ls.assert_loopback(server.url)
        self.server = server
        self.email = ls.new_email()
        self.user_id = ""
        self.token = ""

    async def start(self) -> "Web":
        async with httpx.AsyncClient(base_url=self.url) as c:
            r = await c.post("/auth/register",
                             json={"email": self.email, "password": USER_PW})
            assert r.status_code == 201, r.text
            self.user_id = r.json()["id"]
        await self.login()
        return self

    async def login(self) -> None:
        async with httpx.AsyncClient(base_url=self.url) as c:
            r = await c.post("/auth/login",
                             json={"email": self.email, "password": USER_PW})
            assert r.status_code == 200, r.text
            self.token = r.json()["access_token"]

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    async def call(self, method: str, path: str, **kw) -> httpx.Response:
        extra = kw.pop("headers", None) or {}
        async with httpx.AsyncClient(base_url=self.url) as c:
            return await c.request(method, path, headers={**self.headers, **extra}, **kw)

    async def new_device(self, name: str) -> tuple[str, str]:
        r = await self.call("POST", "/devices", json={"name": name})
        assert r.status_code == 201, r.text
        body = r.json()
        return body["device_id"], body["code"]

    async def recode(self, device_id: str) -> str:
        r = await self.call("POST", f"/devices/{device_id}/enrollment-code")
        assert r.status_code == 200, r.text
        return r.json()["code"]


class Dev:
    """클라이언트 기기 한 대(설정 + 자격증명 저장소 + 키 파일)."""

    def __init__(self, server, base: str, name: str) -> None:
        os.makedirs(base, exist_ok=True)
        self.url = server.url
        self.config = {
            "version": 2,
            "server": {"url": server.url, "device_name": name},
            "metadata_db": os.path.join(base, "metadata.db"),
            "key_file": os.path.join(base, "master.key"),
            "p2p": {"port": 9090},
        }
        self.device_id = ""
        self._auth: AuthClient | None = None

    def prompts(self, password: str = PASSWORD) -> KeyPrompts:
        return KeyPrompts(lambda: password, lambda: password, lambda: True)

    async def enroll(self, code: str, password: str = PASSWORD):
        result = await enroll_device(self.config, code, self.prompts(password))
        self.device_id = result.device_id
        self._auth = None
        return result

    @property
    def store(self) -> CredentialStore:
        return CredentialStore(self.config["metadata_db"])

    def auth(self) -> AuthClient:
        if self._auth is None:
            client = AuthClient(self.url, credential_store=self.store)
            assert client.load_from_store(), "기기 토큰이 저장소에 없다"
            self._auth = client
        return self._auth

    async def token(self) -> str:
        return await self.auth().get_valid_token()

    async def headers(self) -> dict:
        return {"Authorization": f"Bearer {await self.token()}"}

    async def call(self, method: str, path: str, **kw) -> httpx.Response:
        extra = kw.pop("headers", None) or {}
        async with httpx.AsyncClient(base_url=self.url) as c:
            return await c.request(
                method, path, headers={**await self.headers(), **extra}, **kw)

    def master_key(self) -> bytes:
        with open(self.config["key_file"], "rb") as f:
            return f.read()

    def sync_client(self, record_mode: bool = False) -> SyncClient:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        db_key = HKDF(
            algorithm=hashes.SHA256(), length=32,
            salt=b"stardustfs-metadata-db", info=b"db-encryption-key",
        ).derive(self.master_key())
        store = MetadataStore(self.config["metadata_db"], db_key)
        store.initialize()
        client = SyncClient(
            self.auth(), self.url, store, ConflictResolver(store, self.config["server"]["device_name"]),
            interval_seconds=30, encryption_key=db_key,
        )
        client._record_mode = record_mode
        return client


async def make_dev(server, web: Web, tmp, name: str, password: str = PASSWORD) -> Dev:
    device_id, code = await web.new_device(name)
    dev = Dev(server, str(tmp / name), name)
    result = await dev.enroll(code, password)
    assert result.device_id == device_id and result.key_error is None, result
    return dev


@pytest_asyncio.fixture
async def web(server):
    return await Web(server).start()


def add_file(client: SyncClient, path: str, size: int = 10) -> None:
    now = time.time()
    client._metadata_store.insert(path, "vol1", path.lstrip("/"), size, now, now)


def paths(client: SyncClient) -> set[str]:
    conn = client._metadata_store._get_conn()
    return {r["virtual_path"] for r in conn.execute(
        "SELECT virtual_path FROM files WHERE deleted = 0")}


# --- 1. 웹 로그인 → 디바이스 생성/등록 코드 → /enroll → 키 v2 ---


async def test_web_device_code_enroll_and_key_v2_roundtrip(server, web, tmp_path):
    r = await web.call("GET", "/devices")
    assert r.status_code == 200 and r.json() == []

    device_id, code = await web.new_device("pc-1")
    assert re.fullmatch(r"[0-9A-Z]{4}-[0-9A-Z]{4}", code)
    pending = (await web.call("GET", "/devices")).json()
    assert [d["id"] for d in pending] == [device_id]

    # 클라이언트: 등록 응답(키 백업/메타데이터 상태) 확인
    dev = Dev(server, str(tmp_path / "pc-1"), "pc-1")
    auth = AuthClient(server.url, credential_store=dev.store)
    info = await auth.enroll(code, os_info="TestOS", connection_address="127.0.0.1:9090",
                             client_version="it")
    assert info["device_id"] == device_id and info["user_id"] == web.user_id
    assert info["device_name"] == "pc-1"
    assert info["key_backup"]["exists"] is False
    assert info["metadata"] == {"mode": "none", "version": 0}
    assert auth.device_id == device_id and auth.is_authenticated
    saved = dev.store.load()
    assert saved["version"] == 2 and saved["audience"] == "device"
    assert "key_password" not in saved and "email" not in saved

    # 등록 직후 디바이스는 활성이고 os/주소가 채워진다
    listed = {d["id"]: d for d in (await web.call("GET", "/devices")).json()}
    assert listed[device_id]["os"] == "TestOS"

    # 첫 기기: 키 생성(v2, 생성 전용)
    assert await key_setup.provision_key(
        auth, dev.config["key_file"], info["key_backup"], dev.prompts()
    ) == "created"
    master = dev.master_key()
    assert len(master) == 32

    raw = await KeyBackupClient(auth).fetch()
    blob, key_info = raw
    assert (key_info.version, key_info.format) == (1, 2)
    # KDF 0x01 = PBKDF2-SHA256 600000: 서버가 받은 헤더·길이 그대로, 실제 반복 횟수로 복호화된다
    assert blob[:6] == b"SDKB\x02\x01" and len(blob) == 82
    assert KeyBackupEngine.PBKDF2_ITERATIONS == 600_000
    assert KeyBackupEngine().decrypt_from_backup(blob, PASSWORD) == master

    # 같은 코드는 다시 쓸 수 없다(사유 비공개)
    again = AuthClient(server.url)
    with pytest.raises(EnrollmentError) as exc:
        await again.enroll(code, os_info="x", connection_address="y")
    assert exc.value.code == "invalid_code"
    for bad in ("ZZZZ-ZZZZ", "not a code"):
        with pytest.raises(EnrollmentError) as exc:
            await again.enroll(bad, os_info="x", connection_address="y")
        assert exc.value.code == "invalid_code"
    await auth.close()
    await again.close()

    # 두 번째 기기: 등록 응답이 key_backup(exists, version, sha256, format 2)을 알려 주고 복원된다
    device2, code2 = await web.new_device("pc-2")
    dev2 = Dev(server, str(tmp_path / "pc-2"), "pc-2")
    auth2 = AuthClient(server.url, credential_store=dev2.store)
    info2 = await auth2.enroll(code2, os_info="TestOS", connection_address="127.0.0.1:9091")
    assert info2["key_backup"] == {
        "exists": True, "version": 1, "sha256": key_info.sha256, "format": 2,
    }
    assert await key_setup.provision_key(
        auth2, dev2.config["key_file"], info2["key_backup"], dev2.prompts()
    ) == "restored"
    assert dev2.master_key() == master
    await auth2.close()


async def test_enroll_device_end_to_end_helper(server, web, tmp_path):
    """CLI/GUI 가 쓰는 enroll_device 로 한 번에: 첫 기기 생성 → 둘째 기기 복원."""
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    assert a.master_key() == b.master_key()
    # 틀린 암호로는 기기 등록만 되고 키는 만들지 않는다
    device_id, code = await web.new_device("c")
    c = Dev(server, str(tmp_path / "c"), "c")
    result = await c.enroll(code, "wrong-backup-password")
    assert result.device_id == device_id and result.key_error
    assert not os.path.exists(c.config["key_file"])


# --- 2. 키 백업 조건부 쓰기 / 교체 / 이력 ---


async def test_key_conditional_writes_replace_and_history(server, web, tmp_path):
    dev = await make_dev(server, web, tmp_path, "a")
    auth = dev.auth()
    blob, info = await KeyBackupClient(auth).fetch()
    master = dev.master_key()
    new_blob = KeyBackupEngine().encrypt_for_backup(master, "second-password-1")

    # 조건 없는 PUT 428, 이미 있는데 생성 전용 412, 해시 불일치 412
    assert (await dev.call("PUT", "/sync/key", content=new_blob)).status_code == 428
    r = await dev.call("PUT", "/sync/key", content=new_blob, headers={"If-None-Match": "*"})
    assert r.status_code == 412
    r = await dev.call("PUT", "/sync/key", content=new_blob,
                       headers={"If-Match": '"' + "0" * 64 + '"'})
    assert r.status_code == 412
    # 서버는 변하지 않았다
    assert (await KeyBackupClient(auth).fetch())[0] == blob

    # 형식 위반은 422(조건이 맞아도): v1(76바이트), 알 수 없는 KDF 식별자
    cond = {"If-Match": f'"{info.sha256}"'}
    v1 = os.urandom(76)
    assert (await dev.call("PUT", "/sync/key", content=v1, headers=cond)).status_code == 422
    bad_kdf = bytearray(new_blob)
    bad_kdf[5] = 0x7F
    r = await dev.call("PUT", "/sync/key", content=bytes(bad_kdf), headers=cond)
    assert r.status_code == 422
    assert (await KeyBackupClient(auth).fetch())[0] == blob  # P4: 키 비파괴

    # If-Match 교체(클라이언트 rewrap): 이전 암호로 복호화 → 새 암호로 v2
    prompts = KeyPrompts(lambda: "second-password-1", lambda: PASSWORD)
    new_info = await key_setup.rewrap_key(auth, prompts)
    assert new_info.version == 2 and new_info.format == 2
    cur, cur_info = await KeyBackupClient(auth).fetch()
    assert cur_info.sha256 != info.sha256
    assert KeyBackupEngine().decrypt_from_backup(cur, "second-password-1") == master
    with pytest.raises(IntegrityError):
        KeyBackupEngine().decrypt_from_backup(cur, PASSWORD)

    # 이력: 교체된 v1 번째 blob 이 조회된다
    versions = (await dev.call("GET", "/sync/key/versions")).json()
    assert [v["version"] for v in versions][:2] == [2, 1]
    old = await dev.call("GET", "/sync/key", params={"version": 1})
    assert old.status_code == 200 and old.content == blob
    assert old.headers["x-key-format"] == "2" and old.headers["etag"] == f'"{info.sha256}"'

    # 이전 해시(412)로 다시 교체하면 서버 변화 없음
    r = await dev.call("PUT", "/sync/key", content=new_blob, headers=cond)
    assert r.status_code == 412


async def test_concurrent_first_key_creation_only_one_wins(server, web, tmp_path):
    """두 기기가 동시에 첫 키를 만들면 한쪽만 생성하고 다른 쪽은 412 → 복원으로 전환한다."""
    id_a, code_a = await web.new_device("a")
    id_b, code_b = await web.new_device("b")
    a = Dev(server, str(tmp_path / "a"), "a")
    b = Dev(server, str(tmp_path / "b"), "b")
    ra, rb = await asyncio.gather(a.enroll(code_a), b.enroll(code_b))
    assert ra.key_error is None and rb.key_error is None
    assert {ra.key_status, rb.key_status} <= {"created", "restored"}
    assert a.master_key() == b.master_key()


# --- 3. 메타데이터: 첫 업로드 X-Base-Version 0, CAS, 버전 조회/복원 ---


async def test_metadata_create_cas_versions_and_restore(server, web, tmp_path):
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    ca, cb = a.sync_client(), b.sync_client()

    # 헤더 없는 쓰기는 428, 생성 전용 0 은 데이터가 생기면 409 metadata_exists
    r = await a.call("PUT", "/sync/metadata", content=b"x" * 40)
    assert r.status_code == 428 and r.json()["code"] == "precondition_required"

    add_file(ca, "/one.txt")
    await ca._create_upload()
    assert ca._last_synced_version == 1
    r = await a.call("PUT", "/sync/metadata", content=b"x" * 40, headers={"X-Base-Version": "0"})
    assert r.status_code == 409 and r.json()["code"] == "metadata_exists"
    st = (await a.call("GET", "/sync/metadata/status")).json()
    assert st["mode"] == "blob" and st["version"] == 1

    # B: 초기 동기화로 받고, CAS 업로드(base 1)
    await cb.initial_sync()
    assert "/one.txt" in paths(cb)
    add_file(cb, "/two.txt")
    await cb.upload_metadata()
    assert cb._last_synced_version == 2

    # A 는 낡은 base(1): 서버 409 → 병합 후 재시도로 결국 version 3
    add_file(ca, "/three.txt")
    r = await a.call("PUT", "/sync/metadata", content=b"x" * 40, headers={"X-Base-Version": "1"})
    assert r.status_code == 409 and r.json()["code"] == "version_conflict"
    await ca.upload_metadata()
    assert ca._last_synced_version == 3
    assert {"/one.txt", "/two.txt", "/three.txt"} <= paths(ca)

    # 버전 목록/개별 조회(최근 20개 보관)
    info = await metadata_history.fetch_versions(a.auth())
    assert info["mode"] == "blob" and info["current_version"] == 3
    assert [v["version"] for v in info["versions"]][:3] == [3, 2, 1] or \
        sorted(v["version"] for v in info["versions"]) == [1, 2, 3]
    assert all("uploaded_by_device_id" in v for v in info["versions"])
    old = await a.call("GET", "/sync/metadata", params={"version": 1})
    assert old.status_code == 200 and old.headers["x-metadata-version"] == "1"
    assert (await a.call("GET", "/sync/metadata", params={"version": 99})).status_code == 404

    # 정방향 복원: 버전 1 로 되돌리면 새 버전 4 가 생기고 two/three 는 tombstone
    report = await metadata_history.restore_version(ca, 1)
    assert report.uploaded is True and sorted(report.tombstoned) == ["/three.txt", "/two.txt"]
    st = (await a.call("GET", "/sync/metadata/status")).json()
    assert st["version"] == 4
    assert paths(ca) == {"/one.txt"}
    # 다른 기기도 복원 결과를 최신으로 받아들인다
    await cb._download_and_merge()
    assert paths(cb) == {"/one.txt"}
    for c in (ca, cb):
        await c.stop()
        c._metadata_store.close()


async def test_concurrent_first_metadata_upload_keeps_both_files(server, web, tmp_path):
    """두 기기가 동시에 서버 비어 있음을 보고 첫 업로드: 하나만 생성, 양쪽 파일이 모두 남는다."""
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    c = await make_dev(server, web, tmp_path, "c")
    ca, cb, cc = a.sync_client(), b.sync_client(), c.sync_client()
    add_file(ca, "/from-a.txt")
    add_file(cb, "/from-b.txt")
    await asyncio.gather(ca._create_upload(), cb._create_upload())

    await cc.initial_sync()
    assert {"/from-a.txt", "/from-b.txt"} <= paths(cc)
    st = (await a.call("GET", "/sync/metadata/status")).json()
    assert st["mode"] == "blob" and st["version"] >= 2
    for client in (ca, cb, cc):
        await client.stop()
        client._metadata_store.close()


async def test_records_mode_and_mode_mismatch(server, web, tmp_path):
    a = await make_dev(server, web, tmp_path, "a")
    ca = a.sync_client(record_mode=True)
    add_file(ca, "/r1.txt")
    await ca.upload_metadata()
    assert ca._record_mode is True and ca._last_synced_version == 1
    st = (await a.call("GET", "/sync/metadata/status")).json()
    assert st["mode"] == "records" and st["version"] == 1

    add_file(ca, "/r2.txt")
    await ca.upload_metadata()
    assert ca._last_synced_version == 2

    # records 사용자의 blob PUT 은 409 mode_mismatch → 클라이언트는 구조적 거부로 기록
    r = await a.call("PUT", "/sync/metadata", content=b"x" * 40, headers={"X-Base-Version": "2"})
    assert r.status_code == 409 and r.json()["code"] == "mode_mismatch"
    blob_client = a.sync_client(record_mode=False)
    blob_client._last_synced_version = 2
    add_file(blob_client, "/b1.txt")
    await blob_client.upload_metadata()
    assert client_state.read_state(a.config["metadata_db"])["sync"] == "mode_mismatch"

    info = await metadata_history.fetch_versions(a.auth())
    assert info["mode"] == "records" and "restorable_from_version" in info
    report = await metadata_history.restore_version(ca, 1)
    assert report.uploaded is True and "/r2.txt" in report.tombstoned
    assert (await a.call("GET", "/sync/metadata/status")).json()["version"] == 3
    for c in (ca, blob_client):
        await c.stop()
        c._metadata_store.close()


async def test_records_client_against_blob_user_falls_back(server, web, tmp_path):
    """blob 모드 사용자의 records PUT 은 404 → 클라이언트가 blob 경로로 폴백(모드 전환 없음)."""
    a = await make_dev(server, web, tmp_path, "a")
    ca = a.sync_client(record_mode=False)
    add_file(ca, "/b.txt")
    await ca._create_upload()

    b = await make_dev(server, web, tmp_path, "b")
    cb = b.sync_client(record_mode=True)
    await cb.initial_sync()
    assert cb._record_mode is False
    add_file(cb, "/c.txt")
    await cb.upload_metadata()
    st = (await b.call("GET", "/sync/metadata/status")).json()
    assert st["mode"] == "blob" and st["version"] == 2
    for c in (ca, cb):
        await c.stop()
        c._metadata_store.close()


# --- 4. 피어 토큰 ---


async def test_peer_token_issue_verify_and_limits(server, web, tmp_path):
    other = await Web(server).start()
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    c = await make_dev(server, other, tmp_path, "c", password="other-user-pw-1")
    provider = PeerTokenProvider(a.auth(), server.url)

    def authorizer(dev: Dev, user_id: str) -> PeerAuthorizer:
        return PeerAuthorizer(server.url, lambda: dev.device_id, lambda: user_id)

    # 발급: 수명 ≈ peer_token_ttl_seconds(120), file/replica 모두 같은 사용자 기기 B 로
    file_token = await provider.get(b.device_id, SCOPE_FILE)
    replica_token = await provider.get(b.device_id, SCOPE_REPLICA)
    assert file_token != replica_token
    exp = json.loads(__import__("base64").urlsafe_b64decode(
        file_token.split(".")[1] + "==="))["exp"]
    assert 90 <= exp - time.time() <= 130

    host_b = authorizer(b, web.user_id)
    status, data = await host_b.authorize(file_token, "read")
    assert status == 200 and data["kind"] == "peer"
    assert data["holder_device_id"] == b.device_id and data["device_id"] == a.device_id
    assert data["user_id"] == web.user_id and data["scope"] == ["file"]
    # 같은 토큰 반복 사용 허용(exp 안), 결과는 캐시된다
    assert (await host_b.authorize(file_token, "write"))[0] == 200

    # holder 제한: A 가 호스트인 것처럼 검증하면 거부
    assert (await authorizer(a, web.user_id).authorize(file_token, "read"))[0] == 403
    # scope 제한: file 토큰으로 replica op, replica 토큰으로 file op
    assert (await host_b.authorize(file_token, "replica_store", same_user=False))[0] == 403
    assert (await host_b.authorize(replica_token, "read"))[0] == 403
    assert (await host_b.authorize(replica_token, "replica_fetch", same_user=False))[0] == 200
    # 다른 사용자 홀더(C)에 file scope 는 서버가 발급 거부(403 → PeerTokenError)
    with pytest.raises(PeerTokenError):
        await provider.get(c.device_id, SCOPE_FILE)
    # replica 는 타 사용자 홀더도 허용. C 호스트는 요청자 user 가 달라도 replica op 는 통과
    cross = await provider.get(c.device_id, SCOPE_REPLICA)
    status, data = await authorizer(c, other.user_id).authorize(
        cross, "replica_store", same_user=False)
    assert status == 200 and data["user_id"] == web.user_id
    assert (await authorizer(c, other.user_id).authorize(cross, "read"))[0] == 403

    # replica_delete 는 chunk 에 묶인다(chunk 없이 발급 불가, 다른 chunk 로는 거부)
    with pytest.raises(PeerTokenError):
        await provider.get(b.device_id, SCOPE_DELETE)
    del_token = await provider.get(b.device_id, SCOPE_DELETE, chunk_id=CHUNK_A)
    assert (await host_b.authorize(del_token, "replica_delete", CHUNK_A, same_user=False))[0] == 200
    assert (await host_b.authorize(del_token, "replica_delete", CHUNK_B, same_user=False))[0] == 403
    assert (await host_b.authorize(del_token, "replica_store", same_user=False))[0] == 403
    other_chunk = await provider.get(b.device_id, SCOPE_DELETE, chunk_id=CHUNK_B)
    assert other_chunk != del_token

    # 서버 계약: scope 조합/audience
    r = await a.call("POST", "/auth/peer-token",
                     json={"holder_device_id": b.device_id, "scope": ["file", "replica_store"]})
    assert r.status_code == 422
    r = await web.call("POST", "/auth/peer-token",
                       json={"holder_device_id": b.device_id, "scope": ["file"]})
    assert r.status_code == 403 and r.json()["code"] == "audience_not_allowed"
    r = await a.call("POST", "/auth/peer-token",
                     json={"holder_device_id": "no-such-device", "scope": ["file"]})
    assert r.status_code == 404

    # 계정 토큰(기기/웹)과 쓰레기는 verify 에서 valid=false → 호스트는 401
    for token in (await a.token(), web.token, "garbage.token.value"):
        assert (await host_b.authorize(token, "read"))[0] == 401
    async with httpx.AsyncClient(base_url=server.url) as http:
        body = (await http.post("/auth/verify", json={"token": await a.token()})).json()
        assert body["valid"] is False
    # 피어 토큰은 일반 API 에서 거부(401)
    r = await httpx.AsyncClient(base_url=server.url).get(
        "/devices", headers={"Authorization": f"Bearer {file_token}"})
    assert r.status_code == 401

    # 요청자 기기를 폐기하면 이미 받은 피어 토큰도 즉시 거부
    assert (await web.call("POST", f"/devices/{a.device_id}/revoke")).status_code == 200
    fresh_host = authorizer(b, web.user_id)
    assert (await fresh_host.authorize(file_token, "read"))[0] == 401
    with pytest.raises(Exception):
        await PeerTokenProvider(a.auth(), server.url).get(b.device_id, SCOPE_FILE)
    # 폐기된 기기를 holder 로 하는 토큰은 발급되지 않는다(404)
    with pytest.raises(PeerTokenError):
        await PeerTokenProvider(b.auth(), server.url).get(a.device_id, SCOPE_FILE)


# --- 5. 릴레이 요청자 신원 ---


async def test_relay_requester_identity_is_injected_by_server(server, web, tmp_path):
    other = await Web(server).start()
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    c = await make_dev(server, other, tmp_path, "c", password="other-user-pw-2")

    # 본문의 requester_device_id 위조는 403, 일치하면 통과
    body = {"target_device_id": b.device_id, "op": "exists", "payload": {}}
    r = await a.call("POST", "/relay/request", json={**body, "requester_device_id": c.device_id})
    assert r.status_code == 403 and r.json()["code"] == "device_mismatch"
    r = await a.call("POST", "/relay/request", json={**body, "requester_device_id": a.device_id})
    assert r.status_code == 200
    # 파일 op 는 다른 사용자 기기로 보낼 수 없다(복제본 op 만 허용)
    r = await c.call("POST", "/relay/request", json={**body, "target_device_id": b.device_id})
    assert r.status_code == 403
    r = await c.call("POST", "/relay/request",
                     json={"target_device_id": b.device_id, "op": "replica_fetch",
                           "payload": {"chunk_id": CHUNK_A}})
    assert r.status_code == 200

    # B 의 poll: 서버가 채운 요청자 신원(본문이 아님). 다른 device_id 로는 poll 불가(403)
    r = await b.call("GET", "/relay/poll", params={"device_id": a.device_id})
    assert r.status_code == 403
    seen = []
    for _ in range(2):
        r = await b.call("GET", "/relay/poll", params={"device_id": b.device_id})
        assert r.status_code == 200
        seen.append(r.json())
    by_op = {m["op"]: m for m in seen}
    assert by_op["exists"]["requester_user_id"] == web.user_id
    assert by_op["exists"]["requester_device_id"] == a.device_id
    assert by_op["replica_fetch"]["requester_user_id"] == other.user_id
    assert by_op["replica_fetch"]["requester_device_id"] == c.device_id
    assert "auth_token" not in json.dumps(by_op)


async def test_relay_end_to_end_with_worker_and_parity_owner(server, web, tmp_path):
    """RelayWorker + P2PServer: 서버가 주입한 requester_user_id 로 소유자 인가가 집행된다."""
    from stardustlib.metadata_store import MetadataStore as MS
    from stardustlib.p2p_server import P2PServer
    from stardustlib.parity_store import ParityStore
    from stardustlib.relay_client import RelayClient
    from stardustlib.relay_worker import RelayWorker
    from stardustlib.storage_pool import StoragePool
    from stardustlib.storage_source import DirectorySource

    other = await Web(server).start()
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    c = await make_dev(server, other, tmp_path, "c", password="other-user-pw-3")

    src_dir = tmp_path / "host-src"
    src_dir.mkdir()
    source = DirectorySource("vol1", str(src_dir))
    source.initialize()
    meta = MS(str(tmp_path / "host-meta.db"), b"k" * 32)
    meta.initialize()
    pool = StoragePool(sources=[source], metadata_store=meta)
    p2p = P2PServer(pool, b.auth(), 0, server.url,
                    parity_store=ParityStore(pool, meta), device_id=b.device_id)
    worker = RelayWorker(p2p, b.auth(), server.url, b.device_id)

    async def relay(dev: Dev, op: str, payload: dict):
        client = RelayClient(dev.auth(), server.url, b.device_id, io=None)
        return await asyncio.gather(client.request_async(op, payload), worker._poll_once())

    # 같은 사용자(A→B) 파일 op: 토큰 없이 성공
    (result, _), = [await relay(a, "exists", {"physical_path": "nope", "source_id": "vol1"})]
    assert result == {"exists": False}

    # 다른 사용자(C)가 B 에 복제본 보관 → 소유자는 서버가 알려 준 C 의 user_id
    import base64
    data = base64.b64encode(b"cipher").decode()
    await relay(c, "replica_store", {"chunk_id": CHUNK_A, "data": data})
    # 소유자 C 는 가져올 수 있고, 같은 서버의 다른 사용자(A=web user)는 거부된다
    fetched, _ = await relay(c, "replica_fetch", {"chunk_id": CHUNK_A})
    assert base64.b64decode(fetched["data"]) == b"cipher"
    with pytest.raises(OSError, match="403"):
        await relay(a, "replica_fetch", {"chunk_id": CHUNK_A})
    meta.close()


# --- 6. 폐기 · logout-all · 재등록 ---


async def test_revoke_denies_access_and_reenroll_restores_same_device(server, web, tmp_path):
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    old_refresh = a.store.load()["refresh_token"]
    old_access = await a.token()

    r = await web.call("POST", f"/devices/{a.device_id}/revoke")
    assert r.status_code == 200
    # 즉시 거부: 이미 받은 access 는 403 device_revoked, refresh 는 401
    async with httpx.AsyncClient(base_url=server.url) as http:
        r = await http.get("/devices", headers={"Authorization": f"Bearer {old_access}"})
        assert r.status_code == 403 and r.json()["code"] == "device_revoked"
        r = await http.post("/auth/refresh", json={"refresh_token": old_refresh})
        assert r.status_code == 401
    status = {d["id"]: d for d in (await web.call("GET", "/devices")).json()}
    assert status[a.device_id]["status"] == "revoked"

    # 클라이언트: heartbeat 가 폐기를 감지 → 재등록 필요 상태, 온라인 기능 정지
    manager = DeviceManager(a.auth(), server.url, "a", 9090)
    manager.device_id = a.device_id
    await manager._send_heartbeat()
    assert a.auth().enrollment_required is True
    assert client_state.read_state(a.config["metadata_db"])["enrollment"] == "required"
    with pytest.raises(EnrollmentRequiredError):
        await a.auth().get_valid_token()
    await manager.stop()
    # 폐기되지 않은 B 는 영향 없음
    assert (await b.call("GET", "/devices")).status_code == 200

    # 재등록 코드로 같은 device_id 복구(키는 이미 로컬에 있으므로 unchanged)
    code = await web.recode(a.device_id)
    result = await a.enroll(code)
    assert result.device_id == a.device_id and result.key_error is None
    assert result.key_status == "unchanged"
    assert client_state.read_state(a.config["metadata_db"]).get("enrollment") is None
    assert (await a.call("GET", "/devices")).status_code == 200
    # 재등록 때 이전 refresh 는 모두 폐기된다
    async with httpx.AsyncClient(base_url=server.url) as http:
        assert (await http.post("/auth/refresh", json={"refresh_token": old_refresh})).status_code == 401


async def test_logout_all_revokes_everything_and_devices_recover_with_new_codes(
    server, web, tmp_path
):
    a = await make_dev(server, web, tmp_path, "a")
    b = await make_dev(server, web, tmp_path, "b")
    ids = {a.device_id, b.device_id}
    access_b = await b.token()
    refresh_b = b.store.load()["refresh_token"]

    r = await web.call("POST", "/auth/logout-all")
    assert r.status_code == 200
    async with httpx.AsyncClient(base_url=server.url) as http:
        assert (await http.get("/devices", headers=web.headers)).status_code == 401  # tv 불일치
        r = await http.get("/devices", headers={"Authorization": f"Bearer {access_b}"})
        assert r.status_code == 401
        assert (await http.post("/auth/refresh", json={"refresh_token": refresh_b})).status_code == 401
    # 클라이언트는 refresh 401 → 재등록 필요
    stale = b.store.load()
    stale["access_expires_at"] = 0  # access 만료 시점을 흉내 내 refresh 를 유도
    b.store.save(stale)
    b._auth = None
    with pytest.raises(EnrollmentRequiredError):
        await b.auth().get_valid_token()
    assert b.auth().enrollment_required is True

    # 웹에서 다시 로그인 → 모든 디바이스가 폐기 상태로 남아 있고, 재등록 코드로 같은 id 복구
    await web.login()
    listed = {d["id"]: d["status"] for d in (await web.call("GET", "/devices")).json()}
    assert set(listed) == ids and set(listed.values()) == {"revoked"}
    for dev in (a, b):
        result = await dev.enroll(await web.recode(dev.device_id))
        assert result.key_error is None and result.device_id in ids
        assert (await dev.call("GET", "/devices")).status_code == 200
    listed = {d["id"]: d["status"] for d in (await web.call("GET", "/devices")).json()}
    assert set(listed.values()) == {"active"}


async def test_audience_matrix_stepup_and_legacy_rejection(server, web, tmp_path):
    a = await make_dev(server, web, tmp_path, "a")
    # 웹 토큰은 기기 전용 API 불가, 기기 토큰은 계정 관리 불가
    r = await web.call("GET", "/sync/key")
    assert r.status_code == 403 and r.json()["code"] == "audience_not_allowed"
    r = await a.call("POST", "/devices", json={"name": "x"})
    assert r.status_code == 403
    r = await a.call("POST", "/auth/logout-all")
    assert r.status_code == 403
    # 다른 기기 heartbeat 불가(본인 기기만)
    other_id, _ = await web.new_device("pending")
    r = await a.call("PUT", f"/devices/{other_id}/heartbeat", json={"connection_address": "1.2.3.4:5"})
    assert r.status_code == 403 and r.json()["code"] == "device_mismatch"

    # step-up: 로그인 후 10분 넘은 웹 토큰은 디바이스 생성 거부
    old = ls.sign_jwt({
        "sub": web.user_id, "aud": "web", "type": "access", "tv": 0,
        "auth_time": int(time.time()) - 3600, "exp": int(time.time()) + 600,
        "iat": int(time.time()),
    })
    async with httpx.AsyncClient(base_url=server.url) as http:
        r = await http.post("/devices", json={"name": "late"},
                            headers={"Authorization": f"Bearer {old}"})
        assert r.status_code == 401 and r.json()["code"] == "reauth_required"
        # aud 없는 Legacy access 는 모든 API 에서 401 legacy_token_retired
        legacy = ls.sign_jwt({"sub": web.user_id, "type": "access",
                              "exp": int(time.time()) + 600})
        for path in ("/devices", "/sync/key", "/sync/metadata/status"):
            r = await http.get(path, headers={"Authorization": f"Bearer {legacy}"})
            assert r.status_code == 401 and r.json()["code"] == "legacy_token_retired", path


# --- 7. 구버전(v1) 저장소 자동 이행 ---


async def test_v1_store_migrates_to_device_token(server, web, tmp_path):
    legacy_refresh = ls.insert_legacy_refresh(server, web.user_id)
    dev = Dev(server, str(tmp_path / "old"), "old-pc")
    dev.store.save({
        "version": 1, "server_url": server.url, "access_token": "stale-access",
        "refresh_token": legacy_refresh, "access_expires_at": 0,
        "user_id": web.user_id, "email": web.email, "key_password": "legacy-kp",
    })
    auth = AuthClient(server.url, credential_store=dev.store)
    assert auth.load_from_store() is False and auth.has_legacy_credentials

    # Legacy access 토큰으로는 이행 불가(refresh 만)
    async with httpx.AsyncClient(base_url=server.url) as http:
        r = await http.post("/auth/device-migrate", json={
            "refresh_token": ls.sign_jwt({"sub": web.user_id, "type": "access",
                                          "exp": int(time.time()) + 600}),
            "name": "old-pc", "os": "x", "connection_address": "1.1.1.1:1"})
        assert r.status_code == 401

    assert await migrate_if_needed(auth, dev.config, dev.config["key_file"]) is True
    saved = dev.store.load()
    assert saved["version"] == 2 and saved["device_id"] and saved["audience"] == "device"
    assert "key_password" not in saved and "email" not in saved
    assert auth.legacy_key_password is None
    r = await (await _device_call(dev, auth)).get("/devices")
    assert r.status_code == 200

    # 제시한 Legacy refresh 는 폐기됨: 재사용은 거부(재사용 탐지)
    again = AuthClient(server.url)
    again._legacy_refresh_token = legacy_refresh
    with pytest.raises(EnrollmentRequiredError):
        await again.migrate_legacy(name="old-pc", os_info="x", connection_address="1.1.1.1:1")
    await auth.close()
    await again.close()


async def _device_call(dev: Dev, auth: AuthClient):
    token = await auth.get_valid_token()
    return httpx.AsyncClient(base_url=dev.url, headers={"Authorization": f"Bearer {token}"})
