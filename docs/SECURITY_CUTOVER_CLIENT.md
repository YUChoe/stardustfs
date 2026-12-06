# 보안 보완 컷오버: 클라이언트 배포 준비·점검

서버와 클라이언트는 한 릴리스로 함께 배포한다(결정 Q2). 유예 기간, 이행 단계, 구버전
호환 코드는 없다. 이 문서는 클라이언트 쪽 준비물과 점검 항목만 다룬다. 서버 쪽 마이그레이션
리허설(tasks 20.1), 가동 순서, `device_migrate_enabled` 전환(20.4)은 서버 저장소의 절차를
따른다. 이 문서의 어떤 항목도 운영 서버에 대해 자동으로 실행되지 않는다. 운영 배포·컷오버·
운영 서버 접속 점검은 운영자가 별도로 수행한다.

기준: 클라이언트 `mvp16-gui-ux-cleanup`, spec `security-hardening` (requirements 1~18, design 17장).

## 1. 클라이언트가 바뀐 것 (릴리스 노트 초안)

릴리스 노트에 그대로 쓸 수 있는 본문이다.

> 이 버전은 서버의 새 인증 방식과 함께 배포됩니다. 서버 컷오버 시점부터 이전 버전
> 클라이언트는 서버에 접속할 수 없으므로 즉시 업데이트가 필요합니다.
>
> - 업데이트 후 첫 실행에서 기존 로그인 정보가 자동으로 이 기기 전용 토큰으로 이행됩니다.
>   같은 기기로 유지되어 복제본 정보가 보존됩니다.
> - 자동 이행이 실패하면(로그인 만료, 서버가 이행을 종료한 경우) 웹 대시보드에서
>   기기 등록 코드를 받아 `기기 등록`(CLI: `stardustfs enroll --code XXXX-XXXX`)을 하세요.
> - 웹 대시보드는 새 방식으로 다시 로그인해야 합니다. 디바이스 추가는 로그인 후 10분 이내만
>   가능합니다.
> - 이메일/비밀번호는 기기에 입력하거나 저장하지 않습니다. 마스터키 백업 암호도 저장하지 않고
>   필요할 때마다 입력합니다(`STARDUST_KEY_PASSWORD`, `login`, `--key-password` 는 없어졌습니다).
> - 웹의 "모든 기기에서 로그아웃"은 모든 기기를 폐기합니다. 각 기기는 재등록 코드로 다시
>   연결해야 합니다.
> - 서버 업데이트 전에 새 클라이언트를 실행하면 "서버 업데이트가 필요합니다"가 표시됩니다.

## 2. 클라이언트 동작 요약 (점검 기준)

| 영역 | 기대 동작 | 구현 위치 |
|---|---|---|
| 자격증명 | v2 파일에 `device_id`, 토큰만 있고 `email`/`key_password` 없음 | `credential_store.py`, `auth_client.py` |
| 등록 | `POST /enroll {code, client_nonce, os, connection_address, client_version}`. `device_public_key` 는 보내지 않음 | `auth_client.enroll`, `enrollment.py` |
| 응답 유실 재시도 | 같은 코드는 같은 `client_nonce` 로 재전송(코드 해시만 `.enroll-nonce.json` 에 15분 보관) | `enrollment._load_nonce` |
| 구버전 이행 | v1 저장소 → `POST /auth/device-migrate {refresh_token, name, os, connection_address}` → v2 재기록. 실패 시 등록 코드 요구 | `enrollment.migrate_if_needed` |
| 기기 등록 상태 | refresh 401/403, 403 `device_revoked` → 토큰 삭제, `clientstate` 에 `enrollment=required`, 온라인 기능 중지 | `auth_client.mark_enrollment_required` |
| 자기 등록 | 기동 때 `POST /devices` 를 보내지 않음. device_id 는 저장소에서 읽음 | `device_manager.register` |
| 키 결정 | 등록 시 1회: 백업 없음 → 생성(v2, `If-None-Match: *`, 412면 복원), 있음 → 복원. 기동 때 자동 생성·업로드·복원 없음 | `key_setup.py`, `stardustfs.py` |
| 키 파일 쓰기 | 임시 파일 → fsync → `os.replace`, 소유자 전용. 교체는 `.bak-<시각>` 보존 | `key_setup.write_key_file_atomic` |
| 키 불일치 | InvalidTag 일 때만 `KeyMismatchError`. 동기화 중단, 로컬 키 불변, 상태 `key=mismatch` | `sync_client._decrypt_blob` |
| 키 백업 형식 | v2: `SDKB`+0x02+KDF 0x01(PBKDF2-SHA256 600,000회)+salt16+iv12+tag16+ct32, 앞 6바이트가 GCM AAD. v1·v2 복호화, 쓰기는 v2만 | `key_backup_engine.py` |
| 메타데이터 쓰기 | 모든 blob PUT에 `X-Base-Version`. 첫 업로드는 `0`(생성 전용), 409면 병합 후 CAS 1회. 428/`mode_mismatch` 는 오류 상태로 기록 | `sync_client._create_upload` |
| 직접 TCP/UDP | 계정 토큰이 아니라 Peer_Token(holder·scope, 120초) 전송. (holder, scope)별 캐시, 만료 30초 전 갱신, `replica_delete` 는 chunk별 | `peer_token.py`, `replication_manager.py`, `remote_source.py` |
| 호스트 검증 | `/auth/verify` kind=peer, holder==내 device_id, scope, delete chunk 일치, 파일 op user 일치. 결과를 `exp`까지 캐시 | `peer_auth.py`, `p2p_server.py` |
| 릴레이 | payload에 토큰 없음. 폴링 응답의 `requester_user_id` 를 사용, 없으면 401 | `relay_worker.py`, `p2p_server.dispatch_async` |
| 버전 복원 | `metadata versions`, `metadata restore --version N` (정방향 쓰기, 누락 청크 목록 출력) | `metadata_history.py` |

## 3. 서버와 맞춰야 하는 계약 (클라이언트가 가정한 값)

spec이 응답 필드를 모두 정하지 않은 곳이다. 서버 구현과 다르면 클라이언트 쪽이 바뀐다.

1. `POST /enroll` 응답: `device_id`, `user_id`, `device_name`, `access_token`, `refresh_token`,
   `key_backup{exists, version, sha256, format}`, `metadata{mode, version}`. `device_name` 이
   없어도 동작한다. `device_id` 가 없으면 access 토큰의 `device_id` 클레임을 쓴다.
2. `POST /auth/device-migrate` 응답: 토큰 쌍과 `device_id`(또는 access 토큰의 `device_id`
   클레임). 404는 "미배포 또는 `device_migrate_enabled=false`" 로, 401은 "Legacy refresh 무효"
   로 해석한다. 요청 본문은 refresh 토큰만 보낸다.
3. 오류 본문 `code`: `invalid_code`(400), `device_revoked`(403), 그 외 401/403 의 refresh는 모두
   재등록 필요로 본다. `legacy_token_retired` 도 refresh 401 경로에서 재등록 필요가 된다.
4. `GET /sync/key`: `ETag: "<sha256>"`, `X-Key-Version`, `X-Key-Format`. 클라이언트는 본문 SHA-256이
   ETag와 다르면 중단한다. `PUT` 응답 본문 `{version, sha256, format}`.
5. `POST /auth/peer-token` 요청 `{holder_device_id, scope[], chunk_id?}`, 응답 `{token, expires_in}`.
   클라이언트는 토큰의 `exp` 클레임을 우선 쓰고 없으면 `expires_in` 을 쓴다.
   복제 요청은 항상 scope `["replica_store","replica_fetch"]` 한 토큰을 쓴다.
6. `POST /auth/verify` 응답: `valid`, `kind=="peer"`, `user_id`, `holder_device_id`, `scope[]`,
   `chunk_id`, `exp`(epoch 초). `jti` 는 없어도 된다(토큰 해시로 캐시).
7. `GET /relay/poll` 응답: `requester_user_id`, `requester_device_id` 포함.
8. `GET /sync/metadata/versions`, `?version=N`(410 정리됨), `GET /sync/metadata/records/snapshot?version=V`
   (records 모드, 410) 형식은 design 10장·11장과 같다.
9. 첫 업로드 409의 `code`(`metadata_exists`, `version_conflict`)는 구분하지 않고 병합 후 CAS를
   수행한다. `mode_mismatch`(409)와 428만 구조적 거부로 기록한다.

## 4. 배포 전 점검 (로컬·스테이징만)

운영 서버에 접속하지 않는다.

- [ ] 클라이언트 테스트 통과: `PYTHONPATH=. .venv/Scripts/python -m pytest -q`.
      실서버 E2E 4개 파일(`test_device_transfer_e2e`, `test_multidevice_sync_e2e`, `test_relay_e2e`,
      `test_sync_longpoll_e2e`)은 `STARDUST_TEST_SERVER_URL` 이 비어 있으면 skip 한다. 로컬 서버를 지정하는
      경우에도 새 인증 모델(등록 코드)에 맞춘 fixture가 필요하다(후속 작업).
- [ ] 서버 로컬 인스턴스(서버 worker 빌드)로 통합 시나리오를 한 번 수행한다(5절).
- [ ] 릴리스 노트 초안(1절)을 서버 컷오버 안내와 함께 확정한다.
- [ ] 윈도우 빌드: 태그 `v*` 푸시 시 `.github/workflows/build-windows.yml` 이 `--collect-submodules stardustlib` 로
      새 모듈(`key_setup`, `peer_token`, `peer_auth`, `enrollment`, `metadata_history`, `client_state`)을 포함한다.
      산출물에서 `stardustfs.exe --help` 에 `enroll`, `key`, `metadata` 가 보이고 `login` 이 없는지 확인한다.
- [ ] 서버 가동과 클라이언트 배포물 공개는 같은 작업에서, 서버를 먼저 올린다(서버 절차).

## 5. 통합 시나리오 (로컬/스테이징 서버 + 새 클라이언트)

로컬 자동화: `tests/test_local_server_integration.py` 가 서버 저장소(`STARDUST_SERVER_REPO`)를 임시 DB·127.0.0.1 빈 포트로 띄워 아래 시나리오 대부분(1~3, 7~9, 10~11, 13)을 실제 HTTP로 검증한다.
```
STARDUST_SERVER_REPO=<서버 저장소> PYTHONPATH=. .venv/Scripts/python -m pytest tests/test_local_server_integration.py -q
```

| # | 시나리오 | 기대 |
|---|---|---|
| 1 | 웹에서 디바이스 생성 → 코드 → 새 기기 `enroll` (키 백업 없음) | 등록 성공, `master.key` 생성, 서버에 v2 백업(`format=2`) |
| 2 | 두 번째 기기 `enroll` (키 백업 있음) | 암호 입력으로 복원, 같은 키, 서버에 쓰기 없음 |
| 3 | 두 기기가 동시에 첫 등록 | 한쪽 412 → 생성한 키 폐기 후 복원 |
| 4 | v1 저장소가 있는 기존 기기를 업데이트해 기동 | 자동 이행, device_id 유지, v1 백업이면 v2 승격, 파일에서 `key_password`/`email` 삭제 |
| 5 | 이행 거부(Legacy refresh 폐기) | 오프라인 강등, 등록 코드 안내, GUI 배너 |
| 6 | 구버전 서버에 새 클라이언트 | `enroll` 404 → "서버 업데이트 필요" |
| 7 | 웹에서 기기 폐기 | heartbeat 403 `device_revoked` → 재등록 필요 상태(GUI 배너), 재등록 코드로 같은 device_id 복구, 복제본 보존 |
| 8 | 웹 전체 로그아웃 | 모든 기기가 재등록 필요, 각자 재등록 코드로 복구 |
| 9 | 같은 사용자 두 기기 간 직접 TCP/UDP 전송 | Peer_Token 으로 성공, 다른 holder용 토큰·scope 밖 op·다른 chunk의 delete 는 403 |
| 10 | 직접 연결 불가 → 릴레이 | payload에 토큰 없이 성공, 폴링 응답에 `requester_user_id` |
| 11 | 두 기기가 동시에 첫 메타데이터 업로드 | 한쪽 성공, 다른 쪽 409 → 병합 → CAS 업로드 1회, 양쪽 파일이 모두 보임 |
| 12 | 다른 키를 가진 기기 | 동기화 중단, `master.key` 바이트 불변, GUI 배너 |
| 13 | `metadata versions` / `restore --version N` | 목록 조회, 복원 후 새 버전 생성, 누락 청크 출력 |
| 14 | `key restore --replace` | 기존 키가 `.bak-*` 로 보존되고 교체 |

## 6. 배포 직후 점검 (운영자 수행)

클라이언트 쪽에서 볼 항목이다. 서버 쪽 거부 건수 집계는 서버 INFO 로그를 본다(tasks 14.2).

- [ ] 구버전 클라이언트 요청이 401 `legacy_token_retired` 또는 428 로 거부된다(서버 로그).
- [ ] 새 클라이언트: 등록, 자동 이행, 피어 토큰 전송, 키 복원, 메타데이터 동기화가 새 서버에서 동작한다.
- [ ] 사용자 문의 대응: GUI 배너 문구와 `NEW_DEVICE_SETUP.md` 트러블슈팅 표.
- [ ] 이행 요청이 사라지면 운영자가 서버에서 `device_migrate_enabled=false`(필수 아님). 이후 남은
      구버전 기기는 등록 코드로만 복구된다.

## 7. 롤백과 한계

- 서버를 구버전 코드로 롤백하면 새 클라이언트의 토큰(`aud` 있음)을 거부한다. 롤백은 클라이언트도
  함께 되돌린다는 전제다. 서버 DB 변경은 추가 전용이라 롤백해도 열린다.
- 이행된 v2 저장소는 구버전 클라이언트가 읽지 못한다. 클라이언트를 되돌리려면 저장소 삭제 후 구버전
  방식으로 다시 로그인해야 한다.
- 업데이트하지 않은 기기는 컷오버 시점부터 오프라인이다. 그 기기가 호스트인 복제본은 업데이트 전까지
  접근할 수 없다(복제 정책 동작은 바뀌지 않음).
- 피어 간 전송은 평문이다(TLS는 후속 과제). 토큰 노출 피해는 Peer_Token 의 holder·scope·exp 로 제한된다.
- 웹 토큰의 localStorage 저장(W2)은 이 릴리스 범위 밖이다.
