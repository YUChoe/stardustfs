"""피어 토큰을 흉내 내는 mock 중앙 서버 공용 헬퍼(운영 서버 접속 없음).

실제 서버(``POST /auth/peer-token``, ``POST /auth/verify``)와 같은 계약을 따르는 가짜다.
토큰은 ``peer|<user>|<holder>|<scope,scope>|<chunk>`` 문자열로 만들어 verify 가 되풀이 해석한다.
"""

from __future__ import annotations

import time

from aiohttp import web


def make_peer_token(user_id: str, holder: str, scope: list[str], chunk_id: str = "") -> str:
    return "|".join(["peer", user_id, holder, ",".join(scope), chunk_id or ""])


def verify_result(token: str, account_tokens: dict[str, str]) -> dict:
    """/auth/verify 응답. 피어 토큰만 kind=peer 로 valid, 계정 토큰은 kind=device(거부 대상)."""
    if token.startswith("peer|"):
        _p, user_id, holder, scope, chunk = token.split("|")
        return {
            "valid": True, "kind": "peer", "user_id": user_id,
            "device_id": "requester-dev", "holder_device_id": holder,
            "scope": scope.split(","), "chunk_id": chunk or None,
            "exp": time.time() + 120,
        }
    if token in account_tokens:
        return {"valid": True, "kind": "device", "user_id": account_tokens[token]}
    return {"valid": False}


async def issue_peer_token(request: web.Request, account_tokens: dict[str, str]) -> web.Response:
    """POST /auth/peer-token: Device 토큰(Bearer)으로 인증하고 holder·scope 토큰을 발급한다."""
    bearer = request.headers.get("Authorization", "").removeprefix("Bearer ")
    user_id = account_tokens.get(bearer)
    if user_id is None:
        return web.json_response({"detail": "unauthorised"}, status=401)
    body = await request.json()
    token = make_peer_token(
        user_id, body["holder_device_id"], body["scope"], body.get("chunk_id") or ""
    )
    return web.json_response({
        "token": token, "expires_in": 120,
        "holder_device_id": body["holder_device_id"], "scope": body["scope"],
    })
