"""데몬 로컬 제어 채널 (전송 위임).

GUI/CLI가 전송(put/get)을 항상-온라인 데몬에 위임한다. 데몬은 홀펀칭 + 릴레이 정책을
보유하므로, 로컬 만석 시 리모트 스필오버나 리모트 파일 get을 직접 UDP로 수행할 수 있다.

서버: 데몬이 127.0.0.1의 임의 포트에 aiohttp 제어 서버를 띄우고 {port, token}을 소유자
전용 제어 파일({metadata_db}.daemon.ctl.json)에 기록한다. 라우트 POST /ctl/put,
/ctl/get은 X-Ctl-Token 헤더로 인증한다(127.0.0.1 바인딩이 1차 신뢰 경계, 토큰은 방어
심화).

클라이언트: 제어 파일을 읽어 데몬에 위임한다. 파일/연결이 없으면 None을 반환해 호출자가
직접 수행으로 fallback하게 한다. 같은 머신이므로 데이터가 아니라 경로를 전달한다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets

import httpx
from aiohttp import web

from stardustlib.exceptions import HolderUnavailableError, InsufficientStorageError

logger = logging.getLogger(__name__)

_CTL_TIMEOUT = 600.0  # 초 — 대용량 전송 허용
# 진행 조회는 GUI 폴링 경로라 짧게 잡는다(실패 시 표시를 생략한다).
_PROGRESS_TIMEOUT = 2.0


def _ctl_path(metadata_db: str) -> str:
    return metadata_db + ".daemon.ctl.json"


def read_ctl(metadata_db: str) -> dict | None:
    """제어 파일을 읽어 {port, token}을 반환한다(없거나 손상 시 None)."""
    try:
        with open(_ctl_path(metadata_db), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "port" in data and "token" in data:
            return data
    except (OSError, ValueError):
        pass
    return None


def transfer_via_daemon(
    metadata_db: str, op: str, virtual_path: str, local_path: str
) -> dict | None:
    """데몬 제어 채널로 put/get을 위임한다. 데몬 미실행/실패 시 None(직접 수행 fallback).

    op는 "put" 또는 "get". 같은 머신이므로 경로만 전달한다.
    """
    ctl = read_ctl(metadata_db)
    if ctl is None:
        return None
    url = f"http://127.0.0.1:{ctl['port']}/ctl/{op}"
    try:
        resp = httpx.post(
            url,
            json={"virtual_path": virtual_path, "local_path": local_path},
            headers={"X-Ctl-Token": ctl["token"]},
            timeout=_CTL_TIMEOUT,
        )
    except httpx.HTTPError as e:
        logger.info("데몬 위임 실패(직접 수행으로 fallback): %s", e)
        return None
    if resp.status_code == 200:
        return resp.json()
    # 데몬이 응답했으나 처리 실패(용량 부족 등) — 직접 수행해도 동일하므로 오류 전파.
    is_json = resp.headers.get("content-type", "").startswith("application/json")
    body = resp.json() if is_json else {}
    message = f"데몬 전송 실패 ({op}): HTTP {resp.status_code} {body.get('error', '')}"
    if body.get("code") == "holder_unavailable":
        raise HolderUnavailableError(message, body.get("holder", ""))
    if body.get("code") == "no_space":
        raise InsufficientStorageError(message)
    raise OSError(message)


def _error_body(e: Exception) -> dict:
    """위임자가 같은 예외로 되돌릴 수 있게 종류를 함께 담은 오류 응답."""
    body = {"error": str(e)}
    if isinstance(e, HolderUnavailableError):
        body.update(code="holder_unavailable", holder=e.holder)
    elif isinstance(e, InsufficientStorageError):
        body["code"] = "no_space"
    return body


def announce_via_daemon(metadata_db: str, virtual_paths: list[str]) -> int | None:
    """데몬에 수동 백업(announce)을 요청한다.

    Returns:
        등록된 경로 수. 데몬 미실행/연결 실패 시 None(호출자가 안내).

    Raises:
        OSError: 데몬이 응답했으나 처리 실패(예: 리플리케이션 비활성 503).
    """
    ctl = read_ctl(metadata_db)
    if ctl is None:
        return None
    url = f"http://127.0.0.1:{ctl['port']}/ctl/announce"
    try:
        resp = httpx.post(
            url,
            json={"virtual_paths": virtual_paths},
            headers={"X-Ctl-Token": ctl["token"]},
            timeout=30.0,
        )
    except httpx.HTTPError as e:
        logger.info("데몬 announce 실패: %s", e)
        return None
    if resp.status_code == 200:
        return int(resp.json().get("announced", 0))
    raise OSError(
        f"데몬 백업 요청 실패: HTTP {resp.status_code}"
    )


def progress_via_daemon(metadata_db: str) -> dict | None:
    """데몬의 복제 진행 상태를 조회한다(GUI 폴링).

    Returns:
        {"active": bool, ...} 또는 데몬 미실행·조회 실패 시 None. 폴링 경로라
        실패는 조용히 넘긴다(호출자는 진행 표시를 생략한다).
    """
    ctl = read_ctl(metadata_db)
    if ctl is None:
        return None
    try:
        resp = httpx.post(
            f"http://127.0.0.1:{ctl['port']}/ctl/progress",
            json={},
            headers={"X-Ctl-Token": ctl["token"]},
            timeout=_PROGRESS_TIMEOUT,
        )
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    try:
        return resp.json()
    except ValueError:
        return None


def storage_via_daemon(metadata_db: str) -> list[dict] | None:
    """데몬이 마운트한 로컬 소스의 실시간 용량을 조회한다.

    서버 레지스트리의 용량은 소스 인벤토리 재신고 주기(기본 60초)만큼 뒤처지므로
    백업이 도는 동안 화면이 멈춘 것처럼 보인다. 데몬은 자기 StoragePool을 들고
    있으니 그 값을 직접 물어본다.

    Returns:
        [{"source_id", "total", "used", "state"}] 또는 데몬 미실행·조회 실패 시
        None(호출자는 서버 레지스트리 값을 그대로 쓴다).
    """
    ctl = read_ctl(metadata_db)
    if ctl is None:
        return None
    try:
        resp = httpx.post(
            f"http://127.0.0.1:{ctl['port']}/ctl/storage",
            json={},
            headers={"X-Ctl-Token": ctl["token"]},
            timeout=_PROGRESS_TIMEOUT,
        )
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    try:
        return list(resp.json().get("sources", []))
    except ValueError:
        return None


class DaemonControlServer:
    """데몬의 로컬 전송 위임 서버(127.0.0.1)."""

    def __init__(
        self,
        storage_pool,
        sync_client,
        metadata_db: str,
        repl_scheduler=None,
        repl_progress=None,
    ) -> None:
        self._storage_pool = storage_pool
        self._sync = sync_client
        self._db = metadata_db
        # 리플리케이션 스케줄러(선택). 쓰기 직후 announce로 즉시 백업을 트리거한다.
        self._repl_scheduler = repl_scheduler
        # 복제 진행 추적기(선택). GUI가 /ctl/progress로 폴링한다.
        self._repl_progress = repl_progress
        self._token = secrets.token_hex(16)
        self._runner: web.AppRunner | None = None

    async def start(self) -> None:
        app = web.Application()
        app.add_routes([
            web.post("/ctl/put", self._handle_put),
            web.post("/ctl/get", self._handle_get),
            web.post("/ctl/announce", self._handle_announce),
            web.post("/ctl/progress", self._handle_progress),
            web.post("/ctl/storage", self._handle_storage),
        ])
        # 접근 로그를 끈다. GUI가 /ctl/progress를 3초마다 폴링하므로 요청당 한 줄이
        # 쌓이면 하루 약 3만 줄이 되어 실제 이벤트가 묻힌다. 각 핸들러가 필요한 것만
        # 직접 남긴다(put/get/announce는 자체 logger.info 보유).
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        self._write_ctl(port)
        logger.info("데몬 제어 채널 시작: 127.0.0.1:%d", port)

    def _write_ctl(self, port: int) -> None:
        path = _ctl_path(self._db)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"port": port, "token": self._token}, f)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)  # 소유자 전용
        except OSError:
            pass

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        try:
            os.remove(_ctl_path(self._db))
        except OSError:
            pass

    def _authorised(self, request: web.Request) -> bool:
        return request.headers.get("X-Ctl-Token") == self._token

    async def _handle_put(self, request: web.Request) -> web.Response:
        if not self._authorised(request):
            return web.json_response({"error": "unauthorised"}, status=403)
        body = await request.json()
        vpath = body.get("virtual_path", "")
        local = body.get("local_path", "")
        try:
            with open(local, "rb") as f:
                data = f.read()
            logger.info("데몬 put 시작: %s (%d bytes)", vpath, len(data))
            # 로컬 우선, 만석 시 홀펀칭 UDP로 리모트 스필오버(데몬 storage_pool에 주입됨).
            await asyncio.to_thread(self._storage_pool.write_file, vpath, data)
            if self._sync is not None:
                await self._sync.upload_metadata()
        except Exception as e:  # noqa: BLE001 — 결과를 위임자에게 전달
            logger.warning("데몬 put 실패 %s: %s", vpath, e)
            return web.json_response(_error_body(e), status=500)
        # 주기(기본 300초)를 기다리지 않고 즉시 백업하도록 알린다.
        self._announce(vpath)
        logger.info("데몬 put 완료: %s (%d bytes)", vpath, len(data))
        return web.json_response({"ok": True, "bytes": len(data)})

    def _announce(self, virtual_path: str) -> None:
        """리플리케이션 스케줄러에 즉시 백업을 알린다(스케줄러 없으면 무시)."""
        scheduler = self._repl_scheduler
        if scheduler is None:
            return
        try:
            scheduler.announce(virtual_path)
        except Exception as e:  # noqa: BLE001 — 전송 결과에 영향 주지 않음
            logger.warning("백업 announce 실패 %s: %s", virtual_path, e)

    async def _handle_announce(self, request: web.Request) -> web.Response:
        """수동 백업 요청(GUI 컨텍스트 메뉴). 경로들을 즉시 백업 대상으로 등록한다."""
        if not self._authorised(request):
            return web.json_response({"error": "unauthorised"}, status=403)
        body = await request.json()
        vpaths = body.get("virtual_paths") or []
        if not isinstance(vpaths, list):
            return web.json_response(
                {"error": "virtual_paths must be a list"}, status=422
            )
        if self._repl_scheduler is None:
            return web.json_response(
                {"error": "replication is not enabled"}, status=503
            )
        for vpath in vpaths:
            self._announce(str(vpath))
        logger.info("수동 백업 announce: %d개", len(vpaths))
        return web.json_response({"ok": True, "announced": len(vpaths)})

    async def _handle_progress(self, request: web.Request) -> web.Response:
        """현재 복제 진행 상태를 반환한다(GUI 폴링).

        진행 중이 아니면 {"active": false}. 응답에는 가상 경로와 수치만 담는다.
        """
        if not self._authorised(request):
            return web.json_response({"error": "unauthorised"}, status=403)
        snapshot = (
            self._repl_progress.snapshot()
            if self._repl_progress is not None else None
        )
        if snapshot is None:
            return web.json_response({"active": False})
        return web.json_response(snapshot.as_dict())

    async def _handle_storage(self, request: web.Request) -> web.Response:
        """마운트된 로컬 소스의 실시간 용량을 반환한다(GUI 폴링).

        원격 소스는 제외한다 — 그 용량은 보관 기기가 신고한다.
        """
        if not self._authorised(request):
            return web.json_response({"error": "unauthorised"}, status=403)
        sources = []
        for source in getattr(self._storage_pool, "sources", []):
            if getattr(source, "is_remote", False):
                continue
            try:
                total = source.get_total_space()
                used = max(0, total - source.get_available_space())
            except Exception:  # noqa: BLE001 — 조회 실패 소스는 미상으로 둔다
                total = used = None
            sources.append({
                "source_id": source.source_id,
                "total": total,
                "used": used,
                "state": (
                    "ready" if getattr(source, "is_active", False)
                    else "initializing"
                ),
            })
        return web.json_response({"sources": sources})

    async def _handle_get(self, request: web.Request) -> web.Response:
        if not self._authorised(request):
            return web.json_response({"error": "unauthorised"}, status=403)
        body = await request.json()
        vpath = body.get("virtual_path", "")
        local = body.get("local_path", "")
        try:
            logger.info("데몬 get 시작: %s", vpath)
            data = await asyncio.to_thread(self._storage_pool.read_file, vpath)
            with open(local, "wb") as f:
                f.write(data)
        except Exception as e:  # noqa: BLE001
            logger.warning("데몬 get 실패 %s: %s", vpath, e)
            return web.json_response(_error_body(e), status=500)
        logger.info("데몬 get 완료: %s (%d bytes)", vpath, len(data))
        return web.json_response({"ok": True, "bytes": len(data)})
