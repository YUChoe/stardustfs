# StardustFS 아키텍처

## 개요

StardustFS는 여러 디바이스의 스토리지를 하나의 가상 파일서버로 묶는 암호화 분산
파일시스템이다. 사용자는 같은 계정의 여러 PC/Linux에 분산된 스토리지를 단일
네임스페이스로 업로드/다운로드한다.

접근 계층은 FTP 유사 CLI와 데스크톱 GUI(Tkinter 파일탐색기)다(MVP10 피벗). 과거의
WebDAV 실시간 마운트는 제거되었다.
파일은 클라이언트에서 AES-256-GCM으로 암호화되어 각 디바이스의 스토리지에
저장되고, 메타데이터는 중앙 서버를 통해 디바이스 간 동기화된다. 디바이스 간 파일
전송은 직접 TCP → 홀펀칭 UDP → 서버 릴레이의 캐스케이드로 이뤄진다(상세
[TRANSPORT.md](./TRANSPORT.md)).

핵심 보안 원칙(zero-knowledge): 서버는 파일 내용과 메타데이터 내용을 보지 못한다.
서버가 다루는 것은 암호화된 불투명 blob과 정수 version, 그리고 라우팅/인증에 필요한
최소 정보뿐이다.

## 프로세스 구조 (daemon + CLI/GUI)

같은 설정(config + metadata_db)을 공유하는 세 종류의 프로세스가 있다.

```
┌─────────────────────────┐  ┌────────────────────┐  ┌────────────────────┐
│  stardustfs daemon      │  │  stardustfs <cmd>  │  │  stardustfs gui    │
│  (상주, 온라인 피어)     │  │  (단발 CLI)         │  │  (데스크톱 GUI)     │
│  - device 등록/heartbeat│  │  - ls/df/status    │  │  - 파일탐색기       │
│  - P2P 서버 + 릴레이 워커│  │  - put/get/rm/...  │  │  - daemon 감독      │
│  - 주기/롱폴 메타 동기화 │  │  - devices         │  │  - 스토리지·디바이스 │
│  - 복제 스케줄러         │  │  - enroll/logout   │  │  - 트레이 상주      │
│  - 제어 채널 /ctl/*     │  └─────────┬──────────┘  └─────────┬──────────┘
└───────────┬─────────────┘            │ 전송 위임(/ctl/put·get) │
            │        메타데이터 SQLite (WAL, 동시 접근)          │
            └────────────────────┬──────────────────────────────┘
                                 ▼
        {metadata_db} (.credentials / .daemon / .daemon.ctl / .daemon.log)
```

- daemon(`stardustfs.py daemon`): 이 device를 온라인 피어로 유지한다. device 등록,
  P2P 서버, 릴레이 워커, 홀펀칭 서비스, heartbeat, 주기/version 롱폴 동기화, 복제
  스케줄러, 로컬 전송 위임 채널을 수행한다. 생존·종료는 제어 파일 기반
  라이프사이클(start/status/stop)로 관리한다(POSIX 시그널 비의존). 기동 즉시 제어
  파일을 선점해 중복 실행을 막는다.
- CLI(`stardustfs.py <cmd>`): 단발 명령. 로컬 명령(ls/df/status)은 서버 없이 동작하고,
  온라인 명령(devices/get/put 등)은 저장된 토큰으로 서버에 접근한다. CLI는 device를
  재등록하지 않고(daemon이 소유), 메타데이터 DB를 WAL로 daemon과 공유한다.
- GUI(`stardustfs.py gui`): Tkinter 파일탐색기. CLI와 같은 코어 API를 쓰고, 조회
  세션은 루프백 이미지를 읽기 전용으로 연다(쓰기는 daemon 단독). daemon 생존을 5초
  주기로 확인해 죽어 있으면 자동 재시작하며, 설정이 없으면 새 설정을 만들 수 있다
  (`act_storage.create_config`). 단일 인스턴스 락으로 중복 실행을 막고 창을 닫으면
  트레이로 숨는다.

전송(put/get)은 단발 프로세스가 홀펀칭 세션을 가질 수 없으므로 daemon 제어 채널에
위임한다(`/ctl/put`·`/ctl/get`, 상세 [TRANSPORT.md](./TRANSPORT.md)). daemon이 없으면
호출자가 직접 수행으로 폴백한다.

## 클라이언트 핵심 컴포넌트 (stardustlib/)

- `storage_pool.py`: 스토리지 풀 통합. 파일 읽기/쓰기 라우팅의 중심.
  `write_file`은 평문을 4 MiB 청크로 나눠 청크별로 암호화하고 청크마다 보관처를 정한다
  (로컬 우선, 부족하면 원격 스필오버). 모든 청크 기록이 성공한 뒤에만 매니페스트를
  커밋하므로 반쯤 저장된 상태가 남지 않는다. `read_file`은 청크 매니페스트를 보고
  청크별 device_id로 로컬/원격을 분기해(원격은 P2P/릴레이 fetch) 결합·복호화하며,
  `read_range`는 범위를 덮는 청크만 가져온다. 원격 소유 파일 수정은 소유권 이전
  (takeover) + orphan GC. 통짜 blob 레거시 파일은 기존 단일 경로로 계속 읽히고,
  수정하거나 `migrate_to_chunks`로 고르면 청크 표현으로 무손실 전환된다.
  스펙: `.kiro/specs/chunk-native-storage/`.
- `chunker.py`: 청크 분할/결합/해시 + 청크 경로 헬퍼. `chunk_range`(범위를 덮는 인덱스),
  `shard_prefix`(청크 암호문 해시 앞 2hex로 하위 디렉터리), `shard_depth_for`(소스
  용량에 맞는 샤딩 깊이). 샤딩은 FAT 디렉터리 엔트리 폭증을 피하기 위한 것으로 실측
  근거가 design.md에 있다.
- `metadata_store.py`: SQLite 메타데이터(SQLCipher 가능 시 암호화, 아니면 평문 폴백).
  WAL 모드. files 테이블에 device_id/version/sync_status/deleted(tombstone)/chunked,
  `file_chunks` 테이블에 파일별 청크 배치(chunk_index/chunk_ref/source_id/device_id/
  size/hash). 청크 파일의 위치 정본은 file_chunks이고 files의 source_id/physical_path는
  첫 청크를 가리키는 레거시 호환 컬럼이다.
- `storage_source.py`: `DirectorySource`/`LoopbackSource`(로컬) + `is_remote` 속성.
  LoopbackSource는 `<path>`를 고정 크기 FAT 이미지(pyfatfs)로 포맷해 파일을 이미지
  내부에 저장한다(`mount -o loop` 유사, 동반 디렉토리 폐지). size로 용량이 실제
  한정되고, 쓰기 시 FAT 공간 부족은 OSError(insufficient)로 집행한다. 쓰기는 데몬
  단독(작업 큐 직렬화), 조회 세션은 read_only로 열 수 있다. 비-FAT 기존 `.img`는
  마이그레이션 없이 재포맷(데이터 폐기 — 사용자가 사전에 비운다고 가정). 신규 소스
  추가(attach)는 loopback만 허용(디렉터리 타입 폐지, 기존 설정은 하위호환 로드).
  스펙: `.kiro/specs/loopback-fat-image/`.
- 스토리지 detach(분리)는 "evacuate 후 분리": `storage_pool.evacuate_source`가 그 소스의 활성
  파일을 남은 로컬 소스로 at-rest 암호문 그대로 이동(대상 기록 성공 후 원본 삭제=무손실)
  하고, 모든 파일이 이동된 경우에만 설정에서 소스를 제거한다(원자적). 로컬 용량 부족분은
  온라인 리모트 디바이스(같은 사용자)로 분산 이동한다(`_evacuate_to_remote`: 암호문
  블록을 /p2p/write로 push → 메타 device_id/source_id 갱신 → 원본 삭제). 도달 가능한
  대상이 없으면 미이동으로 남겨 detach 보류(타 사용자 리모트는 후속).
- 스토리지 스필오버(쓰기): 신규 파일이 로컬 소스 어디에도 안 들어가면(`select_source`가
  InsufficientStorageError) `_write_to_remote`로 온라인 리모트 디바이스(같은 계정)에
  암호문을 push하고 메타를 그 디바이스 소유로 등록한다(읽기는 기존 원격 라우팅). 도달
  가능한 리모트가 없으면 무손실 에러. 로컬 소스 간 분산은 select_source가 여유 최대를
  고른다(로컬 우선). 홀더(`_op_write`)는 source_id 없는 스필오버 쓰기를 받으면
  페이로드 크기 이상의 여유가 있는 소스를 select_source로 골라 저장하고(없으면 507)
  사용한 source_id를 응답해, 소유자가 그 id로 이후 get을 라우팅한다.
- 콜드 축출(티어링, 기본 비활성 `eviction.enabled`): 로컬 여유가 low_watermark 미만이면
  `storage_pool.evict_cold`가 replicated·로컬 소유 파일을 오래된 순으로, 삭제 직전
  **서로 다른 기기의 카피 수**를 실측(≥target_copies)한 것만 로컬 블록 삭제 + `evicted`
  표시(무손실). 총 카피 수로 판정하면 카피가 모두 로컬인 파일을 비워 0으로 만들 수 있어
  기기 수 기준으로 게이트한다. 메타는
  device-로컬 상태라 동기화로 전파되지 않는다. evicted 파일 읽기는 `_recover_fn`
  (ReplicationManager.recover)으로 복제 홀더에서 복구→로컬 재기록(evicted 해제) 후
  제공한다. (교차 디바이스 P2P 읽기의 축출 폴백은 후속 — 그래서 기본 비활성.)
- `remote_source.py`: 원격 디바이스 프록시. 전용 백그라운드 이벤트 루프에서 직접
  TCP → 홀펀칭 UDP(주입된 udp_transport) → 릴레이 캐스케이드로 P2P op를 전송한다.
  동기 메서드로 자가 브리지. 직접 TCP/UDP 요청에는 계정 토큰이 아니라 holder·scope에
  묶인 120초 Peer_Token(`peer_token.PeerTokenProvider`)을 싣고, 홀더가 `/auth/verify` 와
  `peer_auth.PeerAuthorizer` 로 검증한다. 릴레이 payload에는 토큰이 없다.
- `p2p_server.py` / `relay_client.py` / `relay_worker.py`: P2P 서버와 서버 경유 릴레이.
- 홀펀칭 전송(상세 [TRANSPORT.md](./TRANSPORT.md)): `rudp.py`(순수 파이썬 신뢰성 UDP,
  프래그먼트·ACK·재전송·송신 윈도우), `p2p_udp.py`(rudp 위 P2P op, dispatch_async
  재사용), `holepunch_service.py`(공유 UDP 소켓에서 랑데부 제어 + rudp 다중화,
  register/keepalive/connect/punch). `daemon_control.py`: GUI/CLI put/get을 상주
  데몬에 위임하는 127.0.0.1 제어 채널(데몬만 홀펀칭 세션 보유).
- `sync_client.py`: 메타데이터 동기화(주기 폴링 + version 롱폴 + CAS + orphan GC).
  replication_status(none|pending|replicated)는 소유자가 설정하는 전역 파일 속성으로
  동기화 전파된다 — 소유자가 값 변경 시 version+1·pending으로 업로드하고, 수신 측은
  머지에서 version과 함께 채택한다. 따라서 같은 사용자의 모든 디바이스가 동일한 백업
  상태를 본다. evicted는 디바이스-로컬 상태로 동기화하지 않는다.
- `device_manager.py`: device 등록/heartbeat. 광고 주소는 LAN 주소(포트포워딩·공인 IP
  보정 없음 — 다른 네트워크는 홀펀칭이 담당).
  NAT 뒤 직접 연결은 UDP 홀펀칭(holepunch)으로 연다(UPnP 폐지).
- `auth_client.py` + `credential_store.py`: 토큰 인증. 토큰을 자격증명 저장소
  (`{metadata_db}.credentials.json`, 소유자 전용)에 영속화하고 만료 전 자동 갱신.
- `daemon.py`: daemon 라이프사이클(제어 파일 + 정지/리로드 센티넬 + heartbeat + 기동
  즉시 선점 `claim`). `single_instance.py`는 GUI 단일 인스턴스 락.
- `online_recovery.py`: 오프라인으로 기동한 daemon이 주기(60초)마다 인증 → device 등록
  → pending 업로드 → 메타데이터 병합 → P2P → heartbeat 순으로 온라인 복구를 시도한다.
- `key_backup_engine.py`: 마스터키를 사용자 백업 암호로 2차 암호화(PBKDF2-SHA256
  600k + AES-256-GCM)해 서버에 보관/복원한다. 새 기기 셋업의 전제
  (상세 [NEW_DEVICE_SETUP.md](./NEW_DEVICE_SETUP.md)).
- `cli/`: 단발 명령 디스패처/세션/명령/출력 포매터.
- `gui/`: Tkinter 파일탐색기. 화면 영역별 모듈(`app`/`panel_files`/`panel_mgmt`/
  `statusbar`/`session`/`file_ops`/`widgets/`)과 Tk 비의존 백엔드 액션(`act_core`,
  `act_auth`, `act_setup`, `act_storage`, `act_files`, `act_daemon`, `act_replication`,
  `act_inventory`; `actions`가 공개 표면). 테마·트레이·다국어는 `theme`/`window_theme`/
  `tray`/`i18n`.
- 리플리케이션(MVP3): `chunker.py`(암호문 4MiB 청크 split/join), `parity_store.py`
  (호스트 역할 — 타 사용자 청크 암호문 보관·쿼터·소유자 인가), `replication_manager.py`
  (replicate/recover/ensure_replicas), `holepunch.py`(UDP 동시 오픈). P2P
  `/p2p/replica_{store,fetch,delete}`는 교차 사용자 토큰을 검증하되 소유자=요청자
  인가는 ParityStore가 청크 단위로 집행.

## 중앙 서버 (별도 저장소 ../stardustfs-server, FastAPI)

- 인증: 웹은 `/auth/login`(aud=web). 기기는 웹이 발급한 1회용 코드를 `/enroll` 로 교환해
  Device_Token(aud=device, access 15분 + refresh 90일 회전)을 받는다. `/auth/refresh`·
  `/auth/logout`·`/auth/peer-token`(holder·scope 제한 120초 토큰)·`/auth/verify`(Peer_Token만
  valid)·`/auth/device-migrate`(구버전 refresh → 기기 토큰, 1회성).
- device: 웹이 `POST /devices` 로 만들고 코드 발급·폐기·삭제한다. 기기는 자기 등록을 하지
  않는다(클라이언트는 `POST /devices` 를 호출하지 않는다).
- 메타데이터 백업/동기화: 암호화 blob + version(CAS 낙관적 잠금, version 롱폴).
- key 백업: 마스터키를 키 백업 암호로 암호화한 v2 blob 보관(zero-knowledge). 조건부 쓰기
  (`If-None-Match: *` 생성, `If-Match` 교체), 조건 없는 PUT은 428, 이력 10개 보관. 클라이언트는
  등록 시 한 번만 키를 결정하고 암호를 저장하지 않는다(`key_setup`).
- 라우팅/릴레이: 디바이스 접속 주소 조회, 직접 연결 불가 시 HTTP 롱폴 릴레이.
- 리플리케이션 제어 평면: `/replication/*`(청크 레지스트리·배치·카피 위치·건강성),
  chunks/replicas/hosting 테이블 + 호혜 회계(provided·hosted, 0.5 호혜 쿼터).
  위치/크기/회계 메타데이터만 저장(내용·키 미저장). UDP 랑데부(`rendezvous.py`,
  옵트인)로 홀펀칭 보조.

## 데이터 흐름

### 업로드 (put)
1. CLI가 로컬 파일을 읽는다.
2. `write_file` → 4 MiB 청크 분할 → 청크별 AES-256-GCM 암호화(청크마다 독립 IV·태그)
   → 청크별 보관처 선택(로컬 우선, 부족하면 원격 스필오버) → 소스에 기록 → 모든 청크가
   성공하면 청크 매니페스트 + 파일 레코드 커밋(pending).
3. `upload_metadata`로 암호화된 메타데이터를 서버에 업로드(CAS). 파일 레코드 페이로드에
   청크 매니페스트가 함께 실려 다른 기기로 전파된다.

### 다운로드 (get)
1. `read_file`이 청크 매니페스트를 조회한다(없으면 레거시 통짜 blob 경로).
2. 청크마다 그 청크의 device_id로 판정해 로컬 소스에서 읽거나 remote_source가
   P2P(실패 시 릴레이)로 fetch한다. 받은 청크는 저장 시점 해시와 대조한다.
3. 청크별로 복호화(같은 계정 = 같은 master_key)해 순서대로 결합한 뒤 로컬 파일 저장.
   범위만 필요하면 `read_range`가 그 범위를 덮는 청크만 가져온다.

### 동기화
- daemon이 version 롱폴로 변경을 즉시 감지해 다운로드·병합하고, 주기 폴링을
  안전망으로 둔다. 삭제는 tombstone으로 전파되고 만료 tombstone은 GC된다.

### 리플리케이션 (backup/restore/heal)
호스트(홀더)는 자기 디바이스뿐 아니라 다른 사용자의 디바이스도 포함하는 상호
(reciprocal) 피어 네트워크다. 각 기기는 서버가 정한 호스팅 상한
(`hosting_quota_bytes`, 프로비저닝)만큼 타인의 암호문을 보관해 주고, 그 대가로 자신의
암호문이 타인 기기에 보관된다. 호스트는 키가 없어 보관 중인 청크를 복호화할 수 없다.
보관 청크는 내 청크와 같은 스토리지 소스에 놓이고(경로 접두사 `p/…`) 인덱스는
`hosted_chunks` 테이블이라 용량 집계가 한 곳으로 모인다.

- 카피 모델: 청크 하나를 서로 다른 위치 `target_copies`(기본 3)곳에 둔다. 위치는
  `(device_id, source_id)`이고 카피 사이에 우열이 없다 — 처음 저장된 청크도 카피 하나로
  세고 서버 레지스트리에 위치로 등록한다("원본 + 복제본" 구분을 쓰지 않는다). 카피 수와
  **서로 다른 기기 수**를 따로 집계해, 카피 3벌이 한 기기에 몰린 상태(카피 3·기기 1)를
  분산된 상태와 구분한다.

- 소유 모델: 파일 소유는 사용자 단위이고 device는 보관 위치다. 그래서 백업 수행 주체는
  파일 레코드를 관리하는 기기(`files.device_id`)가 아니라 **물리 청크를 실제로 들고 있는
  기기**다. 각 device는 `file_chunks.device_id`가 자기이거나 NULL(로컬)인 청크만 올리고
  (`list_paths_with_local_chunks`, `read_chunks(local_only=True)`), 다른 기기 보관 청크는
  읽지 않는다. `chunk_id = SHA256(file_ref:idx)`가 결정적이고 서버 레지스트리도 청크
  단위라 파일 단위 락·리더 선출 없이 각자 자기 몫을 올리면 서버에서 파일 전체가 채워진다.
  올릴 로컬 청크가 없으면 `skipped`로 끝내고 복제 상태를 바꾸지 않는다.
- backup: 저장된 at-rest 청크를 재분할·재암호화 없이 그대로 복제 청크로 쓴다(저장 단위가
  이미 청크이므로 경계가 일치한다).
  → 청크 등록 + 서버 배치(placement: 용량·온라인·호혜 균형)
  → 각 청크를 홀더의 ParityStore에 push → 레지스트리 확정. 파일 상태는 이 기기의 전송
  결과가 아니라 **서버 레지스트리**로 판정한다(다른 기기가 올린 몫이 반영되어야 하므로).
  모든 청크가 목표 카피 수를 확보하면 replicated, 아니면 pending(경고).
  file_ref/chunk_id는 가상경로 SHA-256(서버에 경로 비노출). placement에는 부족분보다
  `PLACEMENT_SPARE`(2)개 많은 후보를 요청해 일부 위치가 실패해도 대체 위치로 넘어가고,
  부족분을 채우면 남은 후보는 쓰지 않는다.
- 위치 선택(`_target_locations`): **다른 기기가 우선**이다. 쓸 수 있는 다른 기기 후보가
  있으면 같은 기기에 카피를 더 두지 않고, 후보가 하나도 없을 때만 같은 기기의 미사용
  소스를 쓴다. 같은 소스에 두 벌을 두지 않고(디스크 하나로 함께 잃는다), 로컬 카피에는
  여유 공간 임계를 두지 않는다(로컬이 카피로 차는 것은 허용된 결과 — 3카피가 새 데이터
  수용보다 우선한다). 후보에서 빼는 대상은 이미 그 청크의 카피를 가진 기기(오프라인
  포함), 그 청크의 원본을 보관한 기기, 보관 한도 초과 기기다. 쓸 위치가 하나도 없으면
  조용히 성공 처리하지 않고 pending + 사유(카피 수·기기 수)를 경고로 남긴다.
  미달은 백업 사이클에서 즉시 재시도하지 않고 heal 주기에 맡긴다.
- 수동 백업 위임: GUI/CLI에서 백업을 요청한 파일의 청크가 다른 기기에 있으면, 그 데이터를
  릴레이로 당겨오지 않고 보관 기기에 위임한다(`POST /p2p/backup_announce`, 같은 사용자
  간만 허용). 받은 기기는 자기 백업 사이클에서 처리한다. 도달 불가면 상태바에 알리고
  로컬 전송을 강행하지 않는다.
- 재개: pending 재시도는 전체 파일을 다시 올리지 않는다. 등록된 카피 위치 수가 이미
  목표를 채웠으면 그 청크의 push를 생략한다(조회 1회로 4 MiB 전송을 대체). 등록된 청크
  해시가 다르면(파일 수정) 카피가 낡은 것이므로 기존 위치를 포함해 전부 다시 올리고,
  홀더가 오프라인이 되어 목표에 미달하면 새 위치를 채운다.
- 진행 가시성: 청크가 `PROGRESS_MIN_CHUNKS`(20) 이상인 파일은 읽기·전송 두 단계 모두
  `PROGRESS_REPORTS`(10)회로 나눠 진행 로그를 남기고, 한 청크 전송이
  `SLOW_HOLDER_SECONDS`(30s)를 넘기면 지연 홀더를 경고로 남긴다. daemon은
  `ProgressTracker`(메모리, 파일 기록 없음)에 단계·처리/전체 청크 수를 유지하고
  `POST /ctl/progress`로 노출한다. GUI는 상태바의 기존 3초 폴링에서 함께 읽어
  "백업 중: {파일} {처리}/{전체} 청크"를 표시하며, 조회 실패·데몬 미실행이면 표시를
  생략한다. 응답에는 가상 경로와 수치만 담는다. 하단 관리 패널은 유휴 시 15초,
  백업 진행 중에만 3초로 갱신해 요청 수를 줄인다(daemon 생존 확인은 5초).
- 홀더 보관 한도 초과(507) 처리: 서버 배치 회계(상한 − 사용량)가 홀더의 실제 소스 여유
  보다 낙관적으로 남을 수 있다(사용량 보고 노후화·구버전 홀더). 소스 공간 부족도 쿼터
  초과와 같은 507로 응답하므로 요청자 쪽 처리가 동일하다.
  507을 낸 홀더는 클라이언트가 `QUOTA_BLOCK_SECONDS`(30분) 동안 배치 후보에서
  제외해(직접·UDP·릴레이 어느 경로에서 관측되든) 매 청크·매 주기 재시도가 폭주하지
  않게 하고, WARNING으로 1회 알린다. 만료되면 다시 후보가 되어 공간 회수를 반영한다.
- 복제본 전송: 홀더로 직접 TCP push/fetch를 짧은 타임아웃(`DIRECT_HOLDER_TIMEOUT`,
  3s)으로 시도하고, 실패하면 홀펀칭 UDP, 그래도 실패하면 서버 릴레이로 내려가는
  캐스케이드다(RemoteSource와 동일 원리, 상세 [TRANSPORT.md](./TRANSPORT.md)). 직접
  비-200(쿼터 등)은 릴레이하지 않는다. 복제본
  op(replica_*)는 상호 호스팅이라 타 사용자 홀더로의 릴레이도 허용된다. 직접 TCP/UDP는
  Peer_Token(`hd`=홀더, scope `replica_store`/`replica_fetch`, 삭제는 chunk 바인딩)으로 요청자=
  소유자를 도출하고, 릴레이는 서버가 인증해 주입한 `requester_user_id` 를 쓴다(payload에 토큰
  없음). 어느 쪽이든 소유자 인가는 ParityStore가 청크 단위로 집행한다. 파일 데이터 op는 같은
  사용자 디바이스 간만 릴레이한다.
- restore: 서버에서 청크 목록 조회 → 청크별 온라인·도달 가능한 홀더에서 fetch(스웜,
  직접→릴레이) → 받은 조각이 청크 표현이면 청크별로 복호화 검증 후 그대로 되돌려 기록,
  레거시 blob이면 이어붙여 단일 블록으로 기록. 어느 경우든 재암호화하지 않으므로 at-rest
  바이트가 복제 시점과 같고 등록된 청크 해시가 계속 유효하다. 도달 불가 청크가 있으면
  누락 chunk_id 명시 에러.
- heal: 청크별 온라인 카피 수가 부족하면 카피를 받아 새 위치로 복사한다. 읽기는 **로컬
  카피 우선**이다(원본을 손에 들고도 원격 왕복을 하지 않는다). 카피 수는 채웠지만 서로
  다른 기기 수가 목표 미만이고 새 후보 기기가 있으면 같은 기기의 카피 하나를 그 기기로
  **이전**한다: 새 위치 저장 → 서버 등록 → 원래 카피 삭제 순서라 총 카피 수가 목표
  아래로 내려가는 시점이 없다(어느 단계든 실패하면 원래 카피를 남기고 다음 주기에
  재시도). 이전은 기기 간 전송을 유발하므로 heal 주기에만 수행한다.
- 운영 활성화(`replication.enabled`, 기본 활성): daemon이 시작 시 GET
  `/replication/policy`로 목표 카피 수와 이 기기의 호스팅 상한을 내려받아 적용한다
  (주기 갱신 `policy_interval_seconds`, 기본 1h). 상한은 서버가 정하므로 클라이언트는
  제공 용량을 신고하지 않고 **실제 사용량**(`hosted_bytes`/소스 총 용량)만 보고해 서버
  회계를 실측에 맞춘다(POST `/replication/hosting`). 상한을 한 번도 받지 못하면 0으로
  두어 타 사용자 청크를 받지 않는다(내 백업은 그대로 동작).
  `replication_scheduler`가 백그라운드로 미복제(none)·미달(pending) 로컬 파일을 자동
  backup하고(제한된 동시성 `backup_concurrency`로 병렬, 한 파일이 연결 타임아웃을
  기다리는 동안 다른 파일 진행), heal 주기가 (a) replicated가 degraded로 떨어진 채
  유예(`heal_grace_seconds`, 기본 24h) 이상 지속된 파일, (b) 목표에 미달한 pending 파일
  (유예 없음), (c) 카피가 한 기기에 몰린 파일의 이전을 처리한다. 파일 단위 실패 격리,
  로컬에 없는 파일(타 device 소유)은 건너뛰어 캐시. MetadataStore는 스레드별 sqlite
  연결 + WAL이라 병렬 백업이 안전하다. CLI `backup`/`restore`/`heal`은 수동 경로로 항상
  사용 가능.

## 설계 결정 (요약)

- zero-knowledge 유지: 서버는 암호문 + version 정수만, 호스트는 복호화 불가능한
  청크 암호문만.
- P2P/릴레이 전송과 메타데이터 접근은 같은 사용자 디바이스 간만 허용. 교차 사용자는
  암호화 복제 청크의 상호 호스팅만 허용(소유자=요청자 인가는 ParityStore가 청크
  단위 집행). 평문 사용자 간 공유는 폐기.
- 클라이언트 구동 중에만 파일 접근 가능(오프라인 device는 변경 불가) → 소유권 이전
  충돌 없음.
- 실패 시 graceful 건너뛰기 금지: 오프라인/용량부족 등은 규격 에러/종료 코드로 반환.

상세 현황·작업 규칙은 [HANDOVER.md](./HANDOVER.md), 제품 방향은 [ROADMAP.md](./ROADMAP.md)
참조.
