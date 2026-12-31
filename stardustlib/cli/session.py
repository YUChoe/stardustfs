"""CLI 세션: 설정으로 코어 컴포넌트를 조립하고 명령에 노출한다.

두 가지 진입을 제공한다.
- open(): 오프라인(로컬 코어)만 조립. df/ls/status 등 서버 불필요 명령용. 동기.
- open_online(): 기기 토큰 → device 조회 → remote 마운트 → (선택) 1회 메타데이터
  동기화까지 수행. devices 및 향후 get/put 등 서버 필요 명령용. 단일 asyncio.run
  안에서 setup→op→teardown 을 처리한다 (auth_client의 httpx 루프 바인딩 때문).

read_file/write_file의 원격 경로는 remote_source의 전용 이벤트 루프로 자가
브리지되므로, 명령 본체(동기 스토리지 풀 호출)는 이벤트 루프를 소유하지 않는다.
"""

from __future__ import annotations

import logging

from stardustlib.config_loader import ConfigLoader

logger = logging.getLogger(__name__)


async def _fetch_target_copies(auth, server_url: str) -> int | None:
    """서버 정책의 목표 카피 수. 조회 실패(구버전·오프라인)면 None."""
    from stardustlib.replication_hosting import fetch_policy

    try:
        policy = await fetch_policy(auth, server_url)
    except Exception as e:  # noqa: BLE001 — 정책 조회 실패는 비치명
        logger.debug("복제 정책 조회 실패, 기본값 사용: %s", e)
        return None
    return int(policy["target_copies"]) if policy else None


class CLISession:
    """단발 CLI 명령이 사용하는 코어 컴포넌트 묶음.

    online 속성이 True면 서버 연동(device 목록 등)이 가능하다.
    """

    def __init__(self, storage_pool, metadata_store) -> None:
        self.storage_pool = storage_pool
        self.metadata = metadata_store
        # 온라인 setup에서만 채워진다.
        self.online: bool = False
        self.auth = None
        self.device_mgr = None
        self.sync_client = None
        self.server_url: str | None = None
        self.my_devices: list[dict] | None = None
        self.self_device_id: str | None = None
        # 서버 /replication/policy의 목표 카피 수. 조회 실패 시 None(기본값 사용).
        self.target_copies: int | None = None

    def make_replication_manager(self):
        """리플리케이션 매니저를 생성한다(온라인 세션 전용).

        서버 정책의 목표 카피 수를 반영한다 — 기본값으로 고정하면 정책이
        target_copies=3이어도 다른 수를 목표로 삼는다.

        호출자가 close()로 정리한다.
        """
        if not self.online or self.auth is None or not self.server_url:
            raise RuntimeError("리플리케이션은 온라인 세션이 필요합니다")
        from stardustlib.replication_manager import (
            DEFAULT_TARGET_COPIES,
            ReplicationManager,
        )

        return ReplicationManager(
            self.auth, self.server_url, self.metadata, self.storage_pool,
            target_copies=self.target_copies or DEFAULT_TARGET_COPIES,
        )

    @classmethod
    def open(cls, config_path: str, *, read_only: bool = False) -> "CLISession":
        """설정을 로드하고 로컬 코어만 조립한다 (서버 접속 없음).

        read_only=True이면 루프백 FAT 이미지를 읽기 전용으로 연다(조회·용량 표시용).
        쓰기는 데몬 단독이므로, GUI/CLI 조회 세션은 read_only로 열어 같은 FAT 이미지를
        데몬과 동시에 rw로 여는 충돌을 피한다. 실패 시 CoreInitError가 올라간다.
        """
        # 순환 import 방지를 위해 함수 내부에서 import (stardustfs가 cli를 호출)
        from stardustfs import _build_core

        config = ConfigLoader(config_path).load()
        storage_pool, metadata_store, _enc, _db_key = _build_core(
            config, read_only=read_only
        )
        return cls(storage_pool, metadata_store)

    @classmethod
    async def open_online(
        cls, config_path: str, *, sync: bool = True
    ) -> "CLISession":
        """로그인·device 등록·remote 마운트(·동기화)까지 수행한다.

        server.url 미설정 또는 인증 실패 시 오프라인 세션으로 강등한다
        (online=False). sync=True면 1회 메타데이터 동기화를 수행한다.
        """
        from stardustfs import _build_core, _mount_remote_sources
        from stardustlib.auth_client import AuthClient
        from stardustlib.credential_store import CredentialStore
        from stardustlib.device_manager import DeviceManager
        from stardustlib.enrollment import migrate_if_needed
        from stardustlib.exceptions import AuthenticationError

        config = ConfigLoader(config_path).load()
        server = config.get("server")
        server_url = server.get("url") if isinstance(server, dict) else None

        if not server_url:
            logger.info("server.url 미설정, 오프라인 세션으로 시작")
            storage_pool, metadata, _enc, _db = _build_core(config)
            return cls(storage_pool, metadata)

        # 저장된 기기 토큰으로 인증 (계정 비밀번호 없음). v1 저장소는 한 번 자동 이행한다.
        # 토큰 없거나 무효면 오프라인 세션으로 강등 → 온라인 명령은 dispatcher에서
        # '등록 필요' 처리.
        store = CredentialStore(config["metadata_db"])
        auth = AuthClient(server_url, credential_store=store)
        loaded = auth.load_from_store()
        if not loaded and auth.has_legacy_credentials:
            loaded = await migrate_if_needed(auth, config, config.get("key_file"))
        if not loaded:
            logger.warning(
                "기기 등록이 필요합니다. 'stardustfs enroll --code XXXX-XXXX'을 먼저 실행하세요."
            )
            await auth.close()
            storage_pool, metadata, _enc, _db = _build_core(config)
            return cls(storage_pool, metadata)
        try:
            await auth.get_valid_token()
        except AuthenticationError as e:
            logger.warning(
                "토큰이 만료/무효합니다 (%s). 재등록이 필요할 수 있습니다: "
                "'stardustfs enroll --code XXXX-XXXX'",
                e,
            )
            await auth.close()
            storage_pool, metadata, _enc, _db = _build_core(config)
            return cls(storage_pool, metadata)

        # 키는 등록 때 한 번만 결정한다. 키 파일이 없으면 자동 복원하지 않고
        # CoreInitError 가 올라간다(CLI는 'stardustfs key restore' 로 복원).
        try:
            storage_pool, metadata, _enc, db_key = _build_core(config)
        except BaseException:
            await auth.close()
            raise

        device_name = server.get("device_name", "unknown")
        p2p = config.get("p2p", {})
        p2p_port = p2p.get("port", 9090)
        device_mgr = DeviceManager(auth, server_url, device_name, p2p_port)

        # device_id 는 등록(enroll) 때 자격증명에 저장된 값을 쓴다(이름/OS 매칭 없음).
        # 주소 보정은 daemon이 소유하므로 CLI는 heartbeat/주소 갱신을 하지 않는다.
        my_devices = await device_mgr.list_devices()
        self_device_id = auth.device_id
        storage_pool.device_id = self_device_id
        device_mgr._device_id = self_device_id
        _mount_remote_sources(
            config, storage_pool, auth, server_url,
            my_devices=my_devices, self_device_id=self_device_id,
        )

        sync_client = None
        if sync:
            sync_client = await cls._make_sync_client(
                auth, server_url, metadata, db_key, storage_pool, device_name, config
            )

        session = cls(storage_pool, metadata)
        session.online = True
        session.auth = auth
        session.device_mgr = device_mgr
        session.sync_client = sync_client
        session.server_url = server_url
        session.my_devices = my_devices
        session.self_device_id = self_device_id
        session.target_copies = await _fetch_target_copies(auth, server_url)
        return session

    @staticmethod
    async def _make_sync_client(
        auth, server_url, metadata, db_key, storage_pool, device_name, config
    ):
        """SyncClient를 만들고 1회 초기 동기화한다. 실패해도 클라이언트는 반환한다
        (이후 upload_metadata로 전파 시도 가능). 동기화 실패 시 로컬 DB로 진행."""
        from stardustlib.conflict_resolver import ConflictResolver
        from stardustlib.sync_client import SyncClient

        interval = config.get("sync", {}).get("interval_seconds", 30)
        resolver = ConflictResolver(metadata, device_name)
        sync_client = SyncClient(
            auth, server_url, metadata, resolver, interval,
            encryption_key=db_key, storage_pool=storage_pool,
        )
        try:
            await sync_client.initial_sync()
        except Exception as e:  # noqa: BLE001 — 로컬 DB 폴백
            logger.warning("초기 동기화 실패, 로컬 DB 사용: %s", e)
        return sync_client

    def close(self) -> None:
        """동기 리소스를 정리한다 (오프라인 세션용)."""
        self._close_metadata()

    async def upload_if_online(self) -> None:
        """온라인 세션이면 pending 변경을 서버로 전파한다 (없으면 no-op)."""
        if self.sync_client is not None:
            await self.sync_client.upload_metadata()

    async def aclose(self) -> None:
        """비동기 리소스까지 정리한다 (온라인 세션용)."""
        if self.sync_client is not None:
            try:
                await self.sync_client.stop()
            except Exception as e:  # noqa: BLE001
                logger.debug("sync_client 종료 중 예외: %s", e)
        if self.device_mgr is not None:
            try:
                await self.device_mgr.stop()
            except Exception as e:  # noqa: BLE001
                logger.debug("device_mgr 종료 중 예외: %s", e)
        if self.auth is not None:
            try:
                await self.auth.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("auth_client 종료 중 예외: %s", e)
        self._close_metadata()

    def _close_metadata(self) -> None:
        try:
            self.storage_pool.close_local_sources()
        except Exception as e:  # noqa: BLE001 — 종료 경로, 로깅만
            logger.debug("로컬 소스 종료 중 예외: %s", e)
        try:
            self.metadata.close()
        except Exception as e:  # noqa: BLE001 — 종료 경로, 로깅만
            logger.debug("metadata_store 종료 중 예외: %s", e)
