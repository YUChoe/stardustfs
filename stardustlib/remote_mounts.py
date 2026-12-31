"""내 다른 기기의 스토리지를 원격 소스로 마운트한다.

daemon이 도는 중에 등록된 기기도 재시작 없이 쓸 수 있어야 한다. 기기 목록을 주기적으로
다시 읽어 새 기기를 마운트하고, 메타데이터가 모르는 기기를 가리키면 그 자리에서 마운트한다.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

# 기기 목록을 다시 읽는 주기(초).
REFRESH_INTERVAL = 30.0
# 도달하지 못한 모르는 기기를 다시 조회하기까지의 최소 간격(초).
_RESOLVE_RETRY_SECONDS = 15.0


class RemoteMounter:
    """RemoteSource를 만들어 스토리지 풀에 등록하고, 새 기기를 이어서 마운트한다."""

    def __init__(
        self, config: dict, storage_pool, auth_client, server_url: str,
        self_device_id: str | None = None,
    ) -> None:
        self._sources = config.get("sources", [])
        self.auto_mount = config.get("p2p", {}).get("auto_mount_devices", True)
        self._pool = storage_pool
        self._auth = auth_client
        self._server_url = server_url
        self._self_device_id = self_device_id
        self._udp_transport = None
        self._mounted: dict[str, object] = {}
        self._retry_at: dict[str, float] = {}
        # 주기 갱신과 읽기 스레드가 같은 기기를 동시에 마운트하지 않게 한다.
        self._lock = threading.Lock()

    def _mount(self, source_id: str, device_id: str, *, only_active=False):
        """기기 하나를 마운트해 RemoteSource를 돌려준다. 실패하면 None.

        initialize()가 routing으로 주소를 조회하며, 오프라인이면 비활성 상태로 남는다.
        only_active면 그런 기기는 등록하지 않는다(삭제된 기기일 수 있다).
        """
        from stardustlib.remote_source import RemoteSource

        try:
            source = RemoteSource(
                source_id, device_id, self._auth, self._server_url)
            source.initialize()
            if only_active and not source.is_active:
                return None
            if self._udp_transport is not None:
                source.set_udp_transport(self._udp_transport)
            self._pool.add_source(source)
            # device_id로도 등록 → read_file의 크로스 디바이스 라우팅에 사용
            self._pool.register_remote_device(device_id, source)
            self._mounted[device_id] = source
            logger.info(
                "RemoteSource 마운트: id=%s device=%s (%s)", source_id, device_id,
                "활성" if source.is_active else "비활성(오프라인)",
            )
            return source
        except Exception as e:  # noqa: BLE001 — 기기 하나의 실패가 전체를 막지 않는다
            logger.warning("RemoteSource 마운트 실패 id=%s: %s", source_id, e)
            return None

    def mount_configured(self) -> None:
        """설정에 명시된 remote 타입 소스를 마운트한다."""
        with self._lock:
            for cfg in self._sources:
                if cfg.get("type") == "remote":
                    self._mount(cfg["id"], cfg["device_id"])

    def mount_devices(self, devices: list | None) -> int:
        """마운트하지 않은 다른 기기를 마운트하고, 있는 기기는 주소를 맞춘다. 추가한 수."""
        if not self.auto_mount:
            return 0
        added = 0
        with self._lock:
            for device in devices or []:
                device_id = device.get("id")
                if not device_id or device_id == self._self_device_id:
                    continue
                if device_id in self._mounted:
                    if device.get("connection_address"):
                        self._mounted[device_id].update_address(
                            device["connection_address"])
                    continue
                if self._mount(f"remote-{device_id}", device_id) is not None:
                    added += 1
        return added

    def resolve(self, device_id: str):
        """메타데이터에 있지만 마운트하지 않은 기기를 지금 마운트한다(읽기 스레드에서 호출)."""
        if not self.auto_mount or device_id == self._self_device_id:
            return None
        with self._lock:
            if device_id in self._mounted:
                return self._mounted[device_id]
            now = time.monotonic()
            if now < self._retry_at.get(device_id, 0.0):
                return None
            self._retry_at[device_id] = now + _RESOLVE_RETRY_SECONDS
            return self._mount(f"remote-{device_id}", device_id, only_active=True)

    def set_udp_transport(self, fn) -> None:
        """홀펀칭 UDP 전송을 지금 있는 소스와 앞으로 마운트할 소스에 모두 연결한다."""
        with self._lock:
            self._udp_transport = fn
            for source in self._mounted.values():
                source.set_udp_transport(fn)

    async def run(
        self, list_devices: Callable[[], Awaitable[list]],
        interval: float = REFRESH_INTERVAL,
    ) -> None:
        """기기 목록을 주기적으로 읽어 새 기기를 마운트한다(취소될 때까지)."""
        while self.auto_mount:
            await asyncio.sleep(interval)
            try:
                devices = await list_devices()
                added = await asyncio.to_thread(self.mount_devices, devices)
                if added:
                    logger.info("새 기기 %d대를 마운트했습니다", added)
            except Exception as e:  # noqa: BLE001 — 다음 주기에 재시도
                logger.warning("기기 목록 갱신 실패: %s", e)
