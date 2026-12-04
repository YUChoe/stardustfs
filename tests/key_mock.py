"""서버 ``/sync/key`` 계약(design 9.2)을 따르는 경량 mock 서버(로컬 프로세스, 운영 서버 아님).

- ``If-None-Match: *`` → 없을 때만 201, 있으면 412
- ``If-Match: "<sha256>"`` → 일치할 때만 200 교체, 아니면 412
- 조건 없음 → 428
- 본문이 v2 형식(SDKB, 버전 2, 알려진 KDF, 82~4096바이트)이 아니면 422
- GET/PUT 응답에 ETag, X-Key-Version, X-Key-Format
교체되는 blob은 history 에 남긴다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import time

from aiohttp import web


def make_jwt(payload: dict) -> str:
    """서명 없는 테스트용 JWT(클라이언트는 클레임만 읽는다)."""

    def b64(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    header = b64({"alg": "HS256"})
    return f"{header}.{b64(payload)}.sig"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def valid_v2(blob: bytes) -> bool:
    return (
        blob[:4] == b"SDKB" and len(blob) >= 82 and len(blob) <= 4096
        and blob[4] == 2 and blob[5] == 1
    )


class MockKeyServer:
    def __init__(self) -> None:
        self.port = free_port()
        self._runner: web.AppRunner | None = None
        self.blob: bytes | None = None
        self.version = 0
        self.history: list[tuple[int, bytes]] = []
        self.put_log: list[dict] = []  # {"headers": {...}, "status": int}
        self.key_get_count = 0
        self.fail_next_put_with: int | None = None
        # 메타데이터(blob) 모의 — end-to-end 테스트용
        self.metadata_blob: bytes | None = None
        # 등록/이행 모의: 유효한 코드 → (device_id, user_id), 사용된 코드는 소모된다
        self.codes: dict[str, str] = {}
        self.enroll_log: list[dict] = []
        self.legacy_refresh: str | None = None
        self.migrate_enabled = True
        self.migrate_log: list[dict] = []
        self.user_id = "user-1"

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @staticmethod
    def sha(blob: bytes) -> str:
        return hashlib.sha256(blob).hexdigest()

    def seed(self, blob: bytes) -> None:
        """기존(예: v1) 백업을 직접 심는다."""
        self.blob = blob
        self.version += 1

    async def start(self) -> None:
        app = web.Application(client_max_size=50 * 1024 * 1024)
        app.router.add_put("/sync/key", self._put_key)
        app.router.add_get("/sync/key", self._get_key)
        app.router.add_put("/sync/metadata", self._put_metadata)
        app.router.add_get("/sync/metadata", self._get_metadata)
        app.router.add_post("/enroll", self._enroll)
        app.router.add_post("/auth/device-migrate", self._migrate)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", self.port).start()

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    def _meta_headers(self) -> dict:
        assert self.blob is not None
        fmt = 2 if self.blob[:4] == b"SDKB" else 1
        return {
            "ETag": f'"{self.sha(self.blob)}"', "X-Key-Version": str(self.version),
            "X-Key-Format": str(fmt),
        }

    async def _get_key(self, request: web.Request) -> web.Response:
        self.key_get_count += 1
        if self.blob is None:
            return web.json_response({"detail": "not found"}, status=404)
        return web.Response(
            body=self.blob, content_type="application/octet-stream",
            headers=self._meta_headers(),
        )

    async def _put_key(self, request: web.Request) -> web.Response:
        body = await request.read()
        if_none = request.headers.get("If-None-Match")
        if_match = request.headers.get("If-Match", "").strip('"')
        entry = {"headers": dict(request.headers), "status": 0}
        self.put_log.append(entry)

        def reply(status: int, payload: dict | None = None) -> web.Response:
            entry["status"] = status
            return web.json_response(payload or {"detail": status}, status=status)

        if self.fail_next_put_with is not None:
            status, self.fail_next_put_with = self.fail_next_put_with, None
            return reply(status)
        if if_none != "*" and not if_match:
            return reply(428, {"code": "precondition_required"})
        if if_none == "*" and self.blob is not None:
            return reply(412, {"code": "precondition_failed"})
        if if_match and (self.blob is None or if_match != self.sha(self.blob)):
            return reply(412, {"code": "precondition_failed"})
        if not valid_v2(body):
            return reply(422, {"code": "invalid_key_backup"})
        if self.blob is not None:
            self.history.append((self.version, self.blob))
        created = self.blob is None
        self.blob = body
        self.version += 1
        entry["status"] = 201 if created else 200
        return web.json_response(
            {"version": self.version, "sha256": self.sha(body), "format": 2},
            status=entry["status"], headers=self._meta_headers(),
        )

    async def _put_metadata(self, request: web.Request) -> web.Response:
        if "X-Base-Version" not in request.headers:
            return web.json_response({"code": "precondition_required"}, status=428)
        self.metadata_blob = await request.read()
        return web.json_response({"version": 1})

    async def _get_metadata(self, request: web.Request) -> web.Response:
        if self.metadata_blob is None:
            return web.json_response({"detail": "not found"}, status=404)
        return web.Response(body=self.metadata_blob,
                            content_type="application/octet-stream")

    # --- 등록 / 이행 (계약: design 4장, 7.1) ---

    def _grant(self, device_id: str, name: str) -> dict:
        exp = time.time() + 900
        return {
            "device_id": device_id, "user_id": self.user_id, "device_name": name,
            "access_token": make_jwt({
                "sub": self.user_id, "aud": "device", "device_id": device_id,
                "type": "access", "exp": exp,
            }),
            "refresh_token": make_jwt({
                "sub": self.user_id, "aud": "device", "device_id": device_id,
                "type": "refresh", "exp": exp + 90 * 86400,
            }),
            "expires_in": 900,
        }

    async def _enroll(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.enroll_log.append(body)
        code = "".join(c for c in body.get("code", "").upper() if c.isalnum())
        device_id = self.codes.pop(code, None)
        if device_id is None:
            return web.json_response(
                {"detail": "invalid", "code": "invalid_code"}, status=400
            )
        data = self._grant(device_id, "pc-1")
        data["key_backup"] = (
            {"exists": False} if self.blob is None else {
                "exists": True, "version": self.version,
                "sha256": self.sha(self.blob),
                "format": 2 if self.blob[:4] == b"SDKB" else 1,
            }
        )
        data["metadata"] = {"mode": "none", "version": 0}
        return web.json_response(data)

    async def _migrate(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.migrate_log.append(body)
        if not self.migrate_enabled:
            return web.json_response({"detail": "not found"}, status=404)
        if body.get("refresh_token") != self.legacy_refresh:
            return web.json_response(
                {"detail": "x", "code": "legacy_token_retired"}, status=401
            )
        self.legacy_refresh = None  # 서버가 Legacy refresh 를 폐기한다
        return web.json_response(self._grant("dev-existing", body["name"]))
