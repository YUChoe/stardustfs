"""PeerTokenProvider 단위 테스트.

(holder, scope) 캐시, 만료 30초 전 갱신, replica_delete 의 chunk 단위 발급,
발급 실패 처리를 검증한다. HTTP는 pytest-httpx로 모킹한다(운영 서버 접속 없음).
"""

from __future__ import annotations

import base64
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from pytest_httpx import HTTPXMock

from stardustlib.exceptions import AuthenticationError
from stardustlib.peer_token import (
    SCOPE_DELETE,
    SCOPE_FILE,
    SCOPE_REPLICA,
    PeerTokenError,
    PeerTokenProvider,
)

SERVER = "https://api.stardustfs.io"
URL = f"{SERVER}/auth/peer-token"


def _jwt(exp: float, tag: str = "x") -> str:
    def b64(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    return f"{b64({'alg': 'HS256'})}.{b64({'exp': exp, 'tag': tag})}.sig"


class _Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return _Clock()


@pytest.fixture
def provider(clock):
    auth = AsyncMock()
    auth.get_valid_token = AsyncMock(return_value="device-access")
    return PeerTokenProvider(auth, SERVER, clock=clock)


def _issue(httpx_mock: HTTPXMock, exp: float, tag: str = "x", **extra) -> str:
    token = _jwt(exp, tag)
    httpx_mock.add_response(
        url=URL, method="POST",
        json={"token": token, "expires_in": 120, **extra},
    )
    return token


@pytest.mark.asyncio
async def test_request_body_and_device_authorisation(provider, httpx_mock, clock):
    _issue(httpx_mock, exp=clock.now + 120)
    await provider.get("holder-1", SCOPE_REPLICA)
    req = httpx_mock.get_requests()[0]
    assert req.headers["Authorization"] == "Bearer device-access"
    assert json.loads(req.content) == {
        "holder_device_id": "holder-1",
        "scope": ["replica_store", "replica_fetch"],
    }


@pytest.mark.asyncio
async def test_token_is_reused_until_30_seconds_before_expiry(
    provider, httpx_mock, clock
):
    first = _issue(httpx_mock, exp=clock.now + 120, tag="a")
    assert await provider.get("h", SCOPE_FILE) == first
    clock.now += 80  # 만료 40초 전: 아직 재사용
    assert await provider.get("h", SCOPE_FILE) == first
    assert len(httpx_mock.get_requests()) == 1

    second = _issue(httpx_mock, exp=clock.now + 120, tag="b")
    clock.now += 15  # 만료 25초 전 → 갱신
    assert await provider.get("h", SCOPE_FILE) == second
    assert len(httpx_mock.get_requests()) == 2


@pytest.mark.asyncio
async def test_cache_is_per_holder_and_scope(provider, httpx_mock, clock):
    _issue(httpx_mock, exp=clock.now + 120, tag="h1-file")
    _issue(httpx_mock, exp=clock.now + 120, tag="h1-replica")
    _issue(httpx_mock, exp=clock.now + 120, tag="h2-file")
    await provider.get("h1", SCOPE_FILE)
    await provider.get("h1", SCOPE_REPLICA)
    await provider.get("h2", SCOPE_FILE)
    await provider.get("h1", SCOPE_FILE)  # 캐시 적중
    assert len(httpx_mock.get_requests()) == 3


@pytest.mark.asyncio
async def test_replica_delete_is_issued_per_chunk(provider, httpx_mock, clock):
    """replica_delete 는 chunk 별로 발급하고 chunk_id 를 요청에 싣는다."""
    _issue(httpx_mock, exp=clock.now + 120, tag="c1")
    _issue(httpx_mock, exp=clock.now + 120, tag="c2")
    t1 = await provider.get("h", SCOPE_DELETE, chunk_id="c" * 64)
    assert await provider.get("h", SCOPE_DELETE, chunk_id="c" * 64) == t1  # 같은 chunk
    t2 = await provider.get("h", SCOPE_DELETE, chunk_id="d" * 64)
    assert t1 != t2
    bodies = [json.loads(r.content) for r in httpx_mock.get_requests()]
    assert [b["chunk_id"] for b in bodies] == ["c" * 64, "d" * 64]
    assert all(b["scope"] == ["replica_delete"] for b in bodies)


@pytest.mark.asyncio
async def test_replica_delete_requires_chunk_id(provider, httpx_mock):
    with pytest.raises(PeerTokenError):
        await provider.get("h", SCOPE_DELETE)
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_non_delete_scope_does_not_send_chunk_id(provider, httpx_mock, clock):
    _issue(httpx_mock, exp=clock.now + 120)
    await provider.get("h", SCOPE_REPLICA, chunk_id="e" * 64)
    assert "chunk_id" not in json.loads(httpx_mock.get_requests()[0].content)


@pytest.mark.asyncio
async def test_invalidate_forces_reissue(provider, httpx_mock, clock):
    _issue(httpx_mock, exp=clock.now + 120, tag="a")
    _issue(httpx_mock, exp=clock.now + 120, tag="b")
    await provider.get("h", SCOPE_FILE)
    provider.invalidate("h")
    await provider.get("h", SCOPE_FILE)
    assert len(httpx_mock.get_requests()) == 2


@pytest.mark.asyncio
async def test_expires_in_used_when_token_has_no_exp(provider, httpx_mock, clock):
    httpx_mock.add_response(
        url=URL, method="POST", json={"token": "opaque", "expires_in": 120}
    )
    assert await provider.get("h", SCOPE_FILE) == "opaque"
    clock.now += 60
    assert await provider.get("h", SCOPE_FILE) == "opaque"  # 아직 유효
    assert len(httpx_mock.get_requests()) == 1


@pytest.mark.asyncio
async def test_holder_not_found_raises(provider, httpx_mock):
    httpx_mock.add_response(url=URL, method="POST", status_code=404)
    with pytest.raises(PeerTokenError, match="404"):
        await provider.get("gone", SCOPE_FILE)


@pytest.mark.asyncio
async def test_network_error_raises(provider, httpx_mock):
    httpx_mock.add_exception(httpx.ConnectError("refused"), url=URL)
    with pytest.raises(PeerTokenError):
        await provider.get("h", SCOPE_FILE)


@pytest.mark.asyncio
async def test_auth_failure_raises_peer_token_error(clock):
    auth = AsyncMock()
    auth.get_valid_token = AsyncMock(side_effect=AuthenticationError("revoked"))
    provider = PeerTokenProvider(auth, SERVER, clock=clock)
    with pytest.raises(PeerTokenError, match="인증 실패"):
        await provider.get("h", SCOPE_FILE)


@pytest.mark.asyncio
async def test_malformed_response_raises(provider, httpx_mock):
    httpx_mock.add_response(url=URL, method="POST", json={"nope": 1})
    with pytest.raises(PeerTokenError):
        await provider.get("h", SCOPE_FILE)
