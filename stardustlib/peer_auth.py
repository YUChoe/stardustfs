"""호스트 측 피어 토큰 인가(``_authorize_peer``).

직접 TCP/UDP 요청이 싣고 온 Peer_Token을 중앙 서버 ``POST /auth/verify`` 로 검증하고,
그 결과가 이 호스트에서 이 op를 허용하는지 판정한다.

1. verify 결과가 valid 이고 ``kind == "peer"`` 아니면 401(계정/기기/legacy 토큰 거부).
2. ``holder_device_id`` 가 이 기기의 device_id와 같아야 한다(다른 호스트용 토큰 재사용 거부).
3. op가 scope에 포함되어야 한다(replica_* 는 같은 이름, 파일 op는 ``file``).
4. ``replica_delete`` 는 토큰의 ``chunk_id`` 와 요청 chunk_id가 같아야 한다.
5. 파일 op는 추가로 ``user_id`` 가 로컬 사용자와 같아야 한다.

검증 결과는 토큰 해시를 키로 ``exp`` 까지 메모리에 캐시해 같은 토큰의 반복 ``/auth/verify``
호출을 없앤다. 서버는 jti를 저장하지 않고(Q9) 같은 토큰을 exp 안에서 재사용할 수 있다.
릴레이 요청은 서버가 주입한 요청자 신원을 쓰므로 이 경로를 거치지 않는다.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable

import httpx

logger = logging.getLogger(__name__)

AUTH_VERIFY_TIMEOUT = 5.0
_REPLICA_OPS = ("replica_store", "replica_fetch", "replica_delete")
_MAX_CACHE = 1024


def scope_for_op(op: str) -> str:
    """op에 필요한 피어 토큰 scope. 복제본 op는 자기 이름, 그 외는 ``file``."""
    return op if op in _REPLICA_OPS else "file"


class PeerAuthorizer:
    """Peer_Token 검증·인가와 검증 결과 캐시."""

    def __init__(
        self,
        server_url: str,
        get_device_id: Callable[[], str | None],
        get_local_user_id: Callable[[], str | None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._server_url = server_url.rstrip("/")
        self._get_device_id = get_device_id
        self._get_local_user_id = get_local_user_id
        self._clock = clock
        self._cache: dict[str, tuple[dict, float]] = {}

    async def authorize(
        self, token: str | None, op: str, chunk_id: str | None = None,
        *, same_user: bool = True,
    ) -> tuple[int, dict]:
        """(200, verify 결과) 또는 (401/403/503, {"error": ...}) 를 반환한다."""
        if not token:
            return 401, {"error": "Missing auth_token"}
        status, data = await self._verify(token)
        if status != 200:
            return status, data

        own_device = self._get_device_id()
        if not own_device or data.get("holder_device_id") != own_device:
            return 403, {"error": "Token holder mismatch"}
        scope = data.get("scope") or []
        if scope_for_op(op) not in scope:
            return 403, {"error": "Token scope does not allow this operation"}
        if op == "replica_delete" and (
            not chunk_id or data.get("chunk_id") != chunk_id
        ):
            return 403, {"error": "Token chunk mismatch"}
        if same_user and data.get("user_id") != self._get_local_user_id():
            return 403, {"error": "User ID mismatch"}
        return 200, data

    async def _verify(self, token: str) -> tuple[int, dict]:
        key = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = self._clock()
        cached = self._cache.get(key)
        if cached is not None:
            if now < cached[1]:
                return 200, cached[0]
            del self._cache[key]

        try:
            async with httpx.AsyncClient(timeout=AUTH_VERIFY_TIMEOUT) as client:
                resp = await client.post(
                    f"{self._server_url}/auth/verify", json={"token": token}
                )
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            logger.warning("Auth verification failed (server unreachable): %s", e)
            return 503, {"error": "Auth service unavailable"}
        invalid = (401, {"error": "Invalid or expired token"})
        if resp.status_code != 200:
            return invalid
        try:
            data = resp.json()
        except ValueError:
            return invalid
        if not isinstance(data, dict) or not data.get("valid") \
                or data.get("kind") != "peer":
            return invalid

        try:
            exp = float(data.get("exp") or 0)
        except (TypeError, ValueError):
            exp = 0.0
        if exp > now:
            if len(self._cache) >= _MAX_CACHE:
                self._cache = {
                    k: v for k, v in self._cache.items() if v[1] > now
                }
            if len(self._cache) < _MAX_CACHE:
                self._cache[key] = (data, exp)
        return 200, data
