"""AuthClient 단위 테스트(기기 토큰).

pytest-httpx를 사용하여 HTTP 요청을 모킹한다. 계정 로그인은 없다 — 기기는 등록 코드
(``enroll``)로 토큰을 받고, 구버전 refresh 토큰은 ``migrate_legacy`` 로 이행한다.
"""

from __future__ import annotations

import base64
import json
import time

import pytest
import httpx
from pytest_httpx import HTTPXMock

from stardustlib.auth_client import AuthClient, _decode_jwt_payload
from stardustlib.exceptions import (
    AuthenticationError,
    EnrollmentError,
    EnrollmentRequiredError,
    ServerUpdateRequiredError,
)


def _make_jwt(payload: dict) -> str:
    """테스트용 JWT 토큰 생성 (서명 없음)."""
    header = base64.urlsafe_b64encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}).encode()
    ).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(
        json.dumps(payload).encode()
    ).rstrip(b"=").decode()
    signature = base64.urlsafe_b64encode(b"fake_sig").rstrip(b"=").decode()
    return f"{header}.{body}.{signature}"


def _make_token_pair(
    user_id: str = "user-123",
    expires_in: float = 3600,
    device_id: str = "dev-1",
) -> dict:
    """/enroll 응답 데이터(토큰 쌍 + 기기 정보) 생성."""
    exp = time.time() + expires_in
    access_token = _make_jwt(
        {"sub": user_id, "aud": "device", "device_id": device_id, "exp": exp}
    )
    refresh_token = _make_jwt({"sub": user_id, "exp": exp + 86400})
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "device_id": device_id,
        "user_id": user_id,
        "device_name": "pc-1",
        "key_backup": {"exists": False},
        "metadata": {"mode": "none", "version": 0},
    }


SERVER_URL = "https://api.stardustfs.io"
CODE = "7KQ2-M9XD"


@pytest.fixture
def auth_client():
    """AuthClient 인스턴스 생성."""
    return AuthClient(SERVER_URL)


async def _enroll(auth_client: AuthClient, httpx_mock: HTTPXMock, **kw) -> dict:
    """/enroll 응답을 모킹하고 등록한다."""
    data = _make_token_pair(**kw)
    httpx_mock.add_response(
        url=f"{SERVER_URL}/enroll", method="POST", json=data, status_code=200
    )
    return await auth_client.enroll(
        CODE, os_info="Linux", connection_address="10.0.0.1:9090"
    )


class TestEnroll:
    """등록 코드 교환."""

    @pytest.mark.asyncio
    async def test_enroll_success(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """유효한 코드로 등록하면 토큰·device_id가 저장된다."""
        info = await _enroll(auth_client, httpx_mock)

        assert auth_client.is_authenticated is True
        assert auth_client.user_id == "user-123"
        assert auth_client.device_id == "dev-1"
        assert auth_client.device_name == "pc-1"
        assert auth_client.is_offline is False
        assert info["key_backup"] == {"exists": False}

    @pytest.mark.asyncio
    async def test_enroll_request_body(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """요청에 device_public_key를 보내지 않고, 계정 자격증명도 없다."""
        await _enroll(auth_client, httpx_mock)
        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["code"] == CODE
        assert body["os"] == "Linux"
        assert body["client_nonce"]
        assert "device_public_key" not in body
        assert "password" not in body and "email" not in body

    @pytest.mark.asyncio
    async def test_enroll_retry_reuses_client_nonce(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """응답 유실 후 같은 코드를 다시 보내면 같은 client_nonce를 쓴다."""
        httpx_mock.add_exception(
            httpx.ReadTimeout("lost"), url=f"{SERVER_URL}/enroll"
        )
        with pytest.raises(AuthenticationError):
            await auth_client.enroll(
                CODE, os_info="Linux", connection_address="a:1"
            )
        await _enroll(auth_client, httpx_mock)
        first, second = [
            json.loads(r.content)["client_nonce"]
            for r in httpx_mock.get_requests()
        ]
        assert first == second

    @pytest.mark.asyncio
    async def test_enroll_invalid_code(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """400 invalid_code는 EnrollmentError(사유 비공개)."""
        httpx_mock.add_response(
            url=f"{SERVER_URL}/enroll", method="POST", status_code=400,
            json={"detail": "x", "code": "invalid_code"},
        )
        with pytest.raises(EnrollmentError) as exc:
            await auth_client.enroll(
                CODE, os_info="Linux", connection_address="a:1"
            )
        assert exc.value.code == "invalid_code"
        assert auth_client.is_authenticated is False

    @pytest.mark.asyncio
    async def test_enroll_404_means_server_update_required(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """구서버(404)면 '서버 업데이트 필요'로 구분한다."""
        httpx_mock.add_response(
            url=f"{SERVER_URL}/enroll", method="POST", status_code=404
        )
        with pytest.raises(ServerUpdateRequiredError):
            await auth_client.enroll(
                CODE, os_info="Linux", connection_address="a:1"
            )

    @pytest.mark.asyncio
    async def test_enroll_server_error_goes_offline(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        httpx_mock.add_response(
            url=f"{SERVER_URL}/enroll", method="POST", status_code=500
        )
        with pytest.raises(AuthenticationError, match="Server error"):
            await auth_client.enroll(
                CODE, os_info="Linux", connection_address="a:1"
            )
        assert auth_client.is_offline is True

    @pytest.mark.asyncio
    async def test_enroll_timeout_goes_offline(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        httpx_mock.add_exception(
            httpx.ConnectTimeout("Connection timed out"),
            url=f"{SERVER_URL}/enroll",
        )
        with pytest.raises(AuthenticationError, match="Cannot connect"):
            await auth_client.enroll(
                CODE, os_info="Linux", connection_address="a:1"
            )
        assert auth_client.is_offline is True

    @pytest.mark.asyncio
    async def test_offline_cleared_on_successful_enroll(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        auth_client._offline = True
        await _enroll(auth_client, httpx_mock)
        assert auth_client.is_offline is False


class TestRefreshToken:
    """토큰 갱신."""

    @pytest.mark.asyncio
    async def test_refresh_success(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """refresh_token으로 새 토큰 쌍을 수신한다."""
        await _enroll(auth_client, httpx_mock)
        httpx_mock.add_response(
            url=f"{SERVER_URL}/auth/refresh", method="POST",
            json=_make_token_pair(expires_in=7200), status_code=200,
        )
        await auth_client.refresh_token()
        assert auth_client.is_authenticated is True

    @pytest.mark.asyncio
    async def test_refresh_401_requires_reenrollment(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """기기 refresh 거부(401)면 토큰을 지우고 재등록 필요 상태가 된다."""
        await _enroll(auth_client, httpx_mock)
        httpx_mock.add_response(
            url=f"{SERVER_URL}/auth/refresh", method="POST", status_code=401
        )
        with pytest.raises(EnrollmentRequiredError):
            await auth_client.refresh_token()

        assert auth_client.is_authenticated is False
        assert auth_client.enrollment_required is True
        # device_id는 남는다(재등록 코드가 같은 device_id에 묶임)
        assert auth_client.device_id == "dev-1"
        with pytest.raises(EnrollmentRequiredError):
            await auth_client.get_valid_token()

    @pytest.mark.asyncio
    async def test_refresh_network_error_keeps_tokens(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """네트워크 오류 시 기존 토큰을 유지한다."""
        await _enroll(auth_client, httpx_mock)
        httpx_mock.add_exception(
            httpx.ConnectTimeout("timeout"),
            url=f"{SERVER_URL}/auth/refresh",
        )
        await auth_client.refresh_token()
        assert auth_client.is_authenticated is True
        assert auth_client.is_offline is True

    @pytest.mark.asyncio
    async def test_refresh_5xx_keeps_tokens(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """5xx 응답 시 기존 토큰을 유지한다."""
        await _enroll(auth_client, httpx_mock)
        httpx_mock.add_response(
            url=f"{SERVER_URL}/auth/refresh", method="POST", status_code=503
        )
        await auth_client.refresh_token()
        assert auth_client.is_authenticated is True

    @pytest.mark.asyncio
    async def test_refresh_without_token_raises(
        self, auth_client: AuthClient
    ):
        """refresh_token이 없는 상태에서 호출 시 에러."""
        with pytest.raises(AuthenticationError, match="No refresh token"):
            await auth_client.refresh_token()


class TestGetValidToken:
    """만료 1분 전 자동 갱신."""

    @pytest.mark.asyncio
    async def test_returns_token_when_valid(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        data = await _enroll(auth_client, httpx_mock, expires_in=3600)
        token = await auth_client.get_valid_token()
        assert token == data["access_token"]

    @pytest.mark.asyncio
    async def test_auto_refresh_when_expiring_soon(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        """만료 1분 이내이면 자동 갱신한다."""
        await _enroll(auth_client, httpx_mock, expires_in=30)
        new_token_data = _make_token_pair(expires_in=3600)
        httpx_mock.add_response(
            url=f"{SERVER_URL}/auth/refresh", method="POST",
            json=new_token_data, status_code=200,
        )
        token = await auth_client.get_valid_token()
        assert token == new_token_data["access_token"]

    @pytest.mark.asyncio
    async def test_raises_when_not_authenticated(
        self, auth_client: AuthClient
    ):
        with pytest.raises(AuthenticationError, match="Not authenticated"):
            await auth_client.get_valid_token()


class TestDeviceRevoked:
    """403 device_revoked → 재등록 필요."""

    @pytest.mark.asyncio
    async def test_check_revoked_marks_enrollment_required(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        await _enroll(auth_client, httpx_mock)
        resp = httpx.Response(
            403, json={"detail": "revoked", "code": "device_revoked"}
        )
        assert auth_client.check_revoked(resp) is True
        assert auth_client.enrollment_required is True
        assert auth_client.is_authenticated is False

    @pytest.mark.asyncio
    async def test_other_403_is_not_revocation(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        await _enroll(auth_client, httpx_mock)
        resp = httpx.Response(
            403, json={"detail": "no", "code": "audience_not_allowed"}
        )
        assert auth_client.check_revoked(resp) is False
        assert auth_client.is_authenticated is True


class TestRevocationHook:
    """httpx 응답 훅: 어느 호출에서든 403 device_revoked 를 즉시 감지한다."""

    @pytest.mark.asyncio
    async def test_hook_marks_enrollment_required(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        from stardustlib.auth_client import revocation_hook

        await _enroll(auth_client, httpx_mock)
        httpx_mock.add_response(
            url=f"{SERVER_URL}/devices", status_code=403,
            json={"detail": "revoked", "code": "device_revoked"},
        )
        async with httpx.AsyncClient(
            event_hooks={"response": [revocation_hook(auth_client)]}
        ) as client:
            resp = await client.get(f"{SERVER_URL}/devices")
        assert resp.status_code == 403
        assert auth_client.enrollment_required is True
        assert auth_client.is_authenticated is False

    @pytest.mark.asyncio
    async def test_hook_ignores_other_responses(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock
    ):
        from stardustlib.auth_client import revocation_hook

        await _enroll(auth_client, httpx_mock)
        httpx_mock.add_response(url=f"{SERVER_URL}/a", status_code=200, json={})
        httpx_mock.add_response(
            url=f"{SERVER_URL}/b", status_code=403, json={"error": "scope"}
        )
        async with httpx.AsyncClient(
            event_hooks={"response": [revocation_hook(auth_client)]}
        ) as client:
            await client.get(f"{SERVER_URL}/a")
            await client.get(f"{SERVER_URL}/b")  # 홀더의 일반 403 은 폐기가 아니다
        assert auth_client.enrollment_required is False
        assert auth_client.is_authenticated is True

    @pytest.mark.asyncio
    async def test_sync_client_requests_detect_revocation(
        self, auth_client: AuthClient, httpx_mock: HTTPXMock, tmp_path
    ):
        """SyncClient 의 서버 호출이 폐기를 감지하면 이후 토큰 요청이 재등록 필요로 실패한다."""
        from stardustlib.conflict_resolver import ConflictResolver
        from stardustlib.metadata_store import MetadataStore
        from stardustlib.sync_client import SyncClient

        await _enroll(auth_client, httpx_mock)
        store = MetadataStore(str(tmp_path / "m.db"), b"\x00" * 32)
        store.initialize()
        sync = SyncClient(
            auth_client, SERVER_URL, store, ConflictResolver(store, "d"), 1
        )
        sync._record_mode = False
        httpx_mock.add_response(
            url=f"{SERVER_URL}/sync/metadata", method="GET", status_code=403,
            json={"detail": "revoked", "code": "device_revoked"},
        )
        await sync.initial_sync()
        assert auth_client.enrollment_required is True
        with pytest.raises(EnrollmentRequiredError):
            await auth_client.get_valid_token()
        await sync.stop()
        store.close()

class TestMigrateLegacy:
    """v1 저장소의 Legacy refresh 토큰 이행."""

    def _legacy_store(self, tmp_path):
        from stardustlib.credential_store import CredentialStore

        store = CredentialStore(str(tmp_path / "meta.db"))
        store.save({
            "version": 1, "server_url": SERVER_URL,
            "access_token": "old-access", "refresh_token": "old-refresh",
            "access_expires_at": 0, "user_id": "user-123",
            "email": "u@example.com", "key_password": "kp-old",
        })
        return store

    @pytest.mark.asyncio
    async def test_v1_store_is_detected_not_loaded(self, tmp_path):
        store = self._legacy_store(tmp_path)
        client = AuthClient(SERVER_URL, credential_store=store)
        assert client.load_from_store() is False
        assert client.has_legacy_credentials is True
        assert client.legacy_key_password == "kp-old"
        await client.close()

    @pytest.mark.asyncio
    async def test_migrate_success_rewrites_store_as_v2(
        self, tmp_path, httpx_mock: HTTPXMock
    ):
        store = self._legacy_store(tmp_path)
        client = AuthClient(SERVER_URL, credential_store=store)
        client.load_from_store()
        httpx_mock.add_response(
            url=f"{SERVER_URL}/auth/device-migrate", method="POST",
            json=_make_token_pair(), status_code=200,
        )
        await client.migrate_legacy(
            name="pc-1", os_info="Linux", connection_address="a:1"
        )

        sent = json.loads(httpx_mock.get_requests()[0].content)
        assert sent["refresh_token"] == "old-refresh"
        assert set(sent) == {"refresh_token", "name", "os", "connection_address"}
        saved = store.load()
        assert saved["version"] == 2
        assert saved["device_id"] == "dev-1"
        assert saved["audience"] == "device"
        assert "key_password" not in saved and "email" not in saved
        assert client.has_legacy_credentials is False
        # 이행 직후에는 승격에 쓸 암호만 메모리에 남는다
        assert client.legacy_key_password == "kp-old"
        client.discard_legacy()
        assert client.legacy_key_password is None
        await client.close()

    @pytest.mark.asyncio
    async def test_migrate_401_requires_enrollment_code(
        self, tmp_path, httpx_mock: HTTPXMock
    ):
        store = self._legacy_store(tmp_path)
        client = AuthClient(SERVER_URL, credential_store=store)
        client.load_from_store()
        httpx_mock.add_response(
            url=f"{SERVER_URL}/auth/device-migrate", method="POST",
            status_code=401,
        )
        with pytest.raises(EnrollmentRequiredError):
            await client.migrate_legacy(
                name="pc-1", os_info="Linux", connection_address="a:1"
            )
        await client.close()

    @pytest.mark.asyncio
    async def test_migrate_404_means_server_update_required(
        self, tmp_path, httpx_mock: HTTPXMock
    ):
        store = self._legacy_store(tmp_path)
        client = AuthClient(SERVER_URL, credential_store=store)
        client.load_from_store()
        httpx_mock.add_response(
            url=f"{SERVER_URL}/auth/device-migrate", method="POST",
            status_code=404,
        )
        with pytest.raises(ServerUpdateRequiredError):
            await client.migrate_legacy(
                name="pc-1", os_info="Linux", connection_address="a:1"
            )
        await client.close()

class TestJwtDecode:
    """JWT 디코딩 유틸리티 테스트."""

    def test_decode_valid_jwt(self):
        """유효한 JWT payload를 디코딩한다."""
        payload = {"sub": "user-456", "exp": 1700000000}
        token = _make_jwt(payload)
        decoded = _decode_jwt_payload(token)
        assert decoded["sub"] == "user-456"
        assert decoded["exp"] == 1700000000

    def test_decode_invalid_format(self):
        """잘못된 형식의 JWT는 ValueError를 발생시킨다."""
        with pytest.raises(ValueError, match="Invalid JWT format"):
            _decode_jwt_payload("not.a.valid.jwt.token")

    def test_decode_missing_parts(self):
        """파트가 부족한 JWT는 ValueError를 발생시킨다."""
        with pytest.raises(ValueError, match="Invalid JWT format"):
            _decode_jwt_payload("only_one_part")
