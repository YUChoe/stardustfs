"""피어 위임 토큰(Peer_Token) 발급·캐시.

직접 TCP/UDP 전송에서는 계정(Device) 토큰 대신 holder·scope에 묶인 120초짜리 피어
토큰을 보낸다(``POST /auth/peer-token``). (holder, scope) 별로 만료 30초 전까지 재사용하고,
``replica_delete`` 는 파괴적이라 chunk 별로 따로 발급한다(Q9). 릴레이 경로는 서버가
요청자 신원을 주입하므로 토큰을 쓰지 않는다.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable

import httpx

from stardustlib.auth_client import _decode_jwt_payload
from stardustlib.exceptions import AuthenticationError

logger = logging.getLogger(__name__)

# 만료 이 시간(초) 전부터 새로 발급받는다.
RENEW_MARGIN_SECONDS = 30.0
_REQUEST_TIMEOUT = 10.0

SCOPE_REPLICA = ("replica_store", "replica_fetch")
SCOPE_DELETE = ("replica_delete",)
SCOPE_FILE = ("file",)


class PeerTokenError(Exception):
    """피어 토큰을 발급받지 못했다(홀더 없음/폐기, 서버 오류, 도달 불가)."""


class PeerTokenProvider:
    """(holder, scope[, chunk]) 별 Peer_Token 캐시.

    호출 이벤트 루프에 묶이지 않도록 요청마다 짧은 HTTP 클라이언트를 만든다
    (RemoteSource 전용 IO 루프와 데몬 루프가 같은 인스턴스를 쓸 수 있다).
    """

    def __init__(self, auth_client, server_url: str, clock=time.time) -> None:
        self._auth = auth_client
        self._server_url = server_url.rstrip("/")
        self._clock = clock
        self._cache: dict[tuple, tuple[str, float]] = {}

    @staticmethod
    def _key(holder: str, scope: tuple[str, ...], chunk_id: str | None) -> tuple:
        return (holder, scope, chunk_id if "replica_delete" in scope else None)

    async def get(
        self, holder_device_id: str, scope: Iterable[str],
        chunk_id: str | None = None,
    ) -> str:
        """유효한 피어 토큰을 반환한다(캐시 우선, 만료 30초 전 갱신).

        Raises:
            PeerTokenError: 발급 실패.
        """
        scope_t = tuple(scope)
        if "replica_delete" in scope_t and not chunk_id:
            raise PeerTokenError("replica_delete 는 chunk_id 가 필요합니다")
        key = self._key(holder_device_id, scope_t, chunk_id)
        cached = self._cache.get(key)
        if cached is not None and self._clock() < cached[1] - RENEW_MARGIN_SECONDS:
            return cached[0]
        token, exp = await self._issue(holder_device_id, scope_t, chunk_id)
        self._cache[key] = (token, exp)
        return token

    def invalidate(self, holder_device_id: str | None = None) -> None:
        """캐시를 비운다(holder 지정 시 그 holder 항목만). 홀더가 401/403을 줬을 때 쓴다."""
        if holder_device_id is None:
            self._cache.clear()
            return
        for key in [k for k in self._cache if k[0] == holder_device_id]:
            del self._cache[key]

    async def _issue(
        self, holder: str, scope: tuple[str, ...], chunk_id: str | None
    ) -> tuple[str, float]:
        body: dict = {"holder_device_id": holder, "scope": list(scope)}
        if "replica_delete" in scope:
            body["chunk_id"] = chunk_id
        try:
            token = await self._auth.get_valid_token()
            async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
                resp = await client.post(
                    f"{self._server_url}/auth/peer-token", json=body,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except AuthenticationError as e:
            raise PeerTokenError(f"인증 실패: {e}") from e
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise PeerTokenError(f"서버에 연결할 수 없습니다: {e}") from e
        if resp.status_code != 200:
            raise PeerTokenError(f"피어 토큰 발급 실패: HTTP {resp.status_code}")
        try:
            data = resp.json()
            peer_token = str(data["token"])
        except (ValueError, KeyError, TypeError) as e:
            raise PeerTokenError("피어 토큰 응답 형식이 올바르지 않습니다") from e
        return peer_token, self._expiry(peer_token, data)

    def _expiry(self, token: str, data: dict) -> float:
        """만료 시각(epoch). 토큰 ``exp`` 클레임 우선, 없으면 ``expires_in``."""
        try:
            return float(_decode_jwt_payload(token)["exp"])
        except (ValueError, KeyError, TypeError):
            return self._clock() + float(data.get("expires_in") or 0)
