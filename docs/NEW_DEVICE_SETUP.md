# 신규 디바이스 설치·설정·실행·동기화 절차

이미 StardustFS 계정을 쓰고 있는 사용자가 새 PC(또는 노트북)를 같은 계정의
디바이스로 추가하는 절차다. 순서는 다음 4단계이며, 순서를 바꾸면 실패한다.

```
웹에서 디바이스 추가(등록 코드 발급) → exe 내려받아 실행 → 코드 입력 → 암호화 암호 입력
```

GUI에서는 설정 파일 생성과 daemon 실행이 자동이다(1절 A와 3절 GUI만 따르면 된다). 2절,
4절의 CLI 항목은 설정 파일을 직접 다루거나 CLI로 쓸 때 필요하다.

기기는 계정 이메일·비밀번호를 입력하거나 저장하지 않는다. 웹 대시보드가 발급한
1회용 등록 코드(예: `7KQ2-M9XD`, 10분 유효)를 입력하면 이 기기 전용 토큰이
발급되고, 같은 단계에서 마스터키가 결정된다(계정에 키 백업이 없으면 새로 만들어
올리고, 있으면 키 백업 암호로 복원한다). 키 결정은 등록할 때 한 번만 하며, 이후
기동에서는 키를 생성·업로드·자동 복원하지 않는다.

> 업데이트 필수: 이 버전은 서버의 새 인증 방식(기기 토큰, 조건부 쓰기)과 함께
> 배포된다. 구버전 클라이언트는 서버 컷오버 즉시 동작을 멈추므로 먼저 업데이트한다.
> 업데이트한 기기는 첫 기동에서 기존 로그인 정보를 자동으로 이행한다(아래 "기존
> 기기 업데이트" 참고). 새 클라이언트가 구서버에 연결하면 "서버 업데이트가 필요합니다"
> 로 안내한다(`/enroll` 404).

## 0. 사전 준비 (체크리스트)

| 항목 | 값 예시 | 확인 방법 |
|------|---------|-----------|
| 서버 URL | `https://stardustfs.noizze.net` | 기존 기기의 `config.json` → `server.url` |
| 웹 대시보드 로그인 | `me@example.com` | 웹 로그인(컷오버 후에는 다시 로그인해야 한다) |
| 등록 코드 | `7KQ2-M9XD` | 웹 대시보드 → 디바이스 추가(아래 참고) |
| 마스터키 백업 암호 | (첫 기기에서 지정한 값) | 계정에 키 백업이 이미 있으면 필요. 처음이면 새로 정한다 |
| 저장 폴더 여유 공간 | 제공할 용량만큼 | 새 기기가 스토리지를 제공할 경우 |

계정이 없으면 먼저 서버 웹의 가입 페이지에서 계정을 만든다.

### 등록 코드 받기

1. 웹 대시보드에 로그인한다. 디바이스 추가는 로그인 후 10분 이내에만 할 수 있다
   (오래된 세션이면 `reauth_required` 로 거부되므로 다시 로그인한다).
2. `디바이스 추가`에 이름을 넣으면 등록 코드와 남은 시간이 표시된다. 코드는 1회용이고
   10분 뒤 만료된다. 사용자당 미사용 코드는 최대 5개다.
3. 이미 등록했던 기기를 다시 연결하는 경우(재설치, 폐기 후 복구, 전체 로그아웃 후)는
   그 디바이스의 `재등록 코드`를 받는다. 같은 device_id가 유지되어 복제본 정보가
   보존된다.

### 마스터키 백업 암호

- 계정의 첫 기기: 등록할 때 새 암호를 두 번 입력한다(8자 이상). 이 값이 이후 모든 신규
  기기의 복원 암호다. 서버는 이 암호도 키도 평문으로 갖고 있지 않다.
- 두 번째 이후 기기: 첫 기기에서 정한 암호를 입력한다. 틀리면 로컬 파일을 만들지 않고
  다시 입력받는다(3회).
- 키 백업 암호는 매번 입력받아 메모리에서만 쓰고, 디스크·설정·로그·환경변수에 저장하지
  않는다(`STARDUST_KEY_PASSWORD` 환경변수와 `--key-password` 옵션은 더 이상 없다).
- 암호를 분실하면 서버의 키 백업을 복호화할 수 없다. 키가 남은 기기가 있으면 GUI에서 새
  암호로 다시 백업할 수 있지만, 모든 기기를 잃으면 방법이 없으므로 암호를 별도로 보관한다.

## 1. 설치

### A. Windows 배포본 (권장)

1. [StardustFS.exe](https://github.com/YUChoe/stardustfs/releases/latest/download/StardustFS.exe)를
   받는다. 웹 대시보드의 다운로드 링크도 같은 파일이다.
2. 계속 둘 폴더로 옮긴 뒤 더블클릭한다. 설치 과정, 관리자 권한, Python 설치가 필요 없다.
   첫 실행은 압축을 푸느라 창이 뜨기까지 몇 초 걸릴 수 있다.
3. 터미널에서는 `StardustFS.exe --help`로 확인할 수 있다.

이후 예시의 `python stardustfs.py`는 `StardustFS.exe`로 바꿔 읽으면 된다.

SmartScreen: exe는 코드 서명되어 있지 않다. 인터넷에서 받은 파일을 처음 실행하면 Windows가
실행을 막고 경고할 수 있다. 위 주소에서 받은 파일이 맞는지 확인하고 실행을 허용한다. 화면의
문구와 허용하는 방법은 Windows 버전과 정책에 따라 다르다. 회사 정책으로 막힌 PC에서는
관리자의 허용이 필요하다.

옮기기와 지우기: 실행 중인 exe는 옮기거나 지울 수 없다. 트레이 아이콘의 `종료 (동기화도 멈춤)`로
끝낸 뒤 옮긴다. 옮긴 다음 한 번 실행하면 자동 시작 경로가 새 위치로 바뀐다. 지우기 전에는
`파일 > Windows 시작 시 실행`을 꺼서 자동 시작 등록을 없앤다. 설정·키·저장 데이터는 데이터
폴더(기본 `%USERPROFILE%\StardustFS`)에 있으며 exe와 함께 지워지지 않는다.

이전 배포본(v5-proto, `stardustfs-windows-x64.zip`)에서 옮기기: 기존 앱을 트레이에서 종료하고 새
exe를 실행한다. 직전에 쓰던 설정, 키, 등록 상태를 그대로 이어 쓰므로 새 등록 코드가 필요 없다.
시작 프로그램에 바로가기를 직접 넣었다면 지우고 8절의 메뉴로 다시 켠다.

### B. 소스 실행 (Windows/Linux/macOS)

Python 3.10 이상이 필요하다(개발·검증 환경 3.10, CI 빌드 3.13).

```
git clone <저장소 URL> stardustfs
cd stardustfs
python -m venv .venv
source .venv/Scripts/activate     # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python stardustfs.py --help
```

참고: Windows에서는 `pysqlcipher3`가 없어 표준 `sqlite3`로 폴백한다(정상 동작,
메타데이터 DB 파일 자체는 비암호화). 파일 데이터는 어느 환경에서나 청크 단위로
AES-256-GCM 암호화된다.

### 네트워크

라우터 포트포워딩은 필요 없다. 디바이스 간 전송은 직접 연결 → UDP 홀펀칭 →
릴레이 순으로 시도한다. 로컬 방화벽이 아웃바운드 HTTPS(443)와 P2P 포트(기본 TCP
9090, 랑데부 UDP 9091)를 막지 않으면 된다. Windows 방화벽이 첫 실행 때 묻는
`StardustFS.exe`/`python.exe` 인바운드 허용은 같은 LAN의 기기 간 직접 연결에만
쓰이므로, 거부해도 릴레이로 동작한다. 방화벽 규칙은 exe 경로마다 따로 생기므로 exe를 옮기면
다시 물을 수 있다.

## 2. 설정 파일 생성

새 기기의 설정은 새로 만든다. 기존 기기의 `config.json`을 그대로 복사하면
디바이스 이름과 스토리지 경로가 겹쳐 서버가 두 기기를 같은 디바이스로 취급한다.

### 2-A. GUI로 생성 (권장)

처음 실행하면 `이 PC를 StardustFS에 연결` 창이 열린다. 등록 코드를 입력하면 설정은 데이터
폴더(기본 `%USERPROFILE%\StardustFS`, 창의 `고급`에서 변경)에 함께 만들어지므로 이 절을
따로 진행하지 않아도 된다. 파일을 넣어 두는 동기화 폴더가 아니라 암호화된 조각과 설정을 두는
곳이며, 파일은 앱의 `업로드`로 추가한다.

폴더와 디바이스 이름을 먼저 정하려면 `파일 > 새 설정 만들기...`를 쓴다. 서버 주소를 비우면 이
PC에서만 쓰는 오프라인 설정이 되고 `master.key`를 바로 만든다. 폴더에 이미 `config.json`이
있으면 덮어쓰지 않고 알린다. 다음 파일이 생성된다.

```
<폴더>\config.json      설정
<폴더>\storage\         이 기기의 스토리지(디렉터리 소스)
<폴더>\metadata.db      메타데이터 DB (기기 등록 후 생성)
<폴더>\master.key       마스터 키 (3절 기기 등록에서 생성 또는 복원)
```

### 2-B. 설정 파일 직접 작성

`C:\Users\me\StardustFS\config.json` (경로는 절대 경로, 파일은 UTF-8/LF):

```json
{
  "version": 2,
  "server": {
    "url": "https://stardustfs.noizze.net",
    "device_name": "laptop-01"
  },
  "sources": [
    {
      "type": "directory",
      "id": "local-1",
      "path": "C:/Users/me/StardustFS/storage"
    }
  ],
  "metadata_db": "C:/Users/me/StardustFS/metadata.db",
  "key_file": "C:/Users/me/StardustFS/master.key",
  "sync": {
    "interval_seconds": 30,
    "conflict_strategy": "copy"
  },
  "p2p": {
    "port": 9090,
    "enabled": true
  }
}
```

- `sources[].path`의 디렉터리는 미리 만들어 둔다(없으면 기동이 실패한다).
- `key_file`은 아직 없는 경로를 가리킨다. `server.url`이 있으면 미존재가 검증
  오류가 아니며, 3절(기기 등록)이 서버 응답에 따라 이 경로에 키를 쓴다. daemon은
  기동 때 키를 만들거나 복원하지 않는다(없으면 "키 복원 필요" 상태로 알린다).
- `metadata_db`는 자동 생성된다. 같은 경로 옆에 `metadata.db.credentials.json`
  (기기 토큰·device_id, 비밀번호·키 백업 암호는 없음), `metadata.db.clientstate.json`
  (재등록/키 상태 안내), `metadata.db.daemon.json`(daemon 제어), `metadata.db.daemon.log`가
  함께 만들어진다.
- 한 호스트에서 여러 설정을 동시에 돌릴 때만 `p2p.port`를 서로 다르게 한다.

## 3. 기기 등록 — 등록 코드 입력과 키 결정

기기 등록은 키 없이도 실행되는 유일한 준비 단계다. 반드시 daemon 실행보다 먼저 한다.

### GUI

1. `이 PC를 StardustFS에 연결` 창에 등록 코드를 입력한다. 창을 닫았으면 오른쪽 위
   `이 PC 연결`로 다시 연다. 서버 주소는 `고급`에 있다.
2. 코드가 확인되면 다음 창이 계정 상태에 맞게 열린다.
   - 첫 기기: `암호화 암호 만들기` — 새 암호를 두 번 입력한다(8자 이상).
   - 기존 계정: `암호화 암호 입력` — 첫 기기에서 만든 암호를 한 번 입력한다.
3. 같은 창에서 Windows 시작 시 실행 여부를 고를 수 있다(배포본, 기본 꺼짐).

등록 코드는 1단계에서 쓰인다. 암호가 짧거나 틀리면 같은 창에서 다시 입력하며, 앱을 닫아도 다음
실행에서 암호 단계가 이어진다. `파일 > 암호화 키 설정...`으로도 열 수 있다. 등록과 암호 단계가
끝나기 전에는 동기화를 시작하지 않는다.

암호를 바꾸거나 잊었을 때는 키가 남아 있는 기기에서 `파일 > 암호화 암호 변경...`을 쓴다. 현재
암호를 비워 두면 그 기기의 키로 백업을 다시 만들고 이전 암호는 쓸 수 없게 된다.

`연결 해제`는 이 기기의 등록을 폐기한다. 다시 쓰려면 웹에서 재등록 코드를 받아야 하므로 확인을
받는다. 저장된 데이터와 키는 지우지 않는다.

### CLI

```
python stardustfs.py enroll --config C:/Users/me/StardustFS/config.json \
  --server https://stardustfs.noizze.net --code 7KQ2-M9XD
```

`--code`를 생략하면 대화형으로 입력받는다. `--server`를 주면 설정의 `server.url`을
갱신한다. 키 백업 암호는 항상 프롬프트로 입력받는다(옵션·환경변수 없음). 종료 코드:
`0` 성공, `1` 코드 무효/만료(원인은 구분해 알려주지 않는다), `3` 등록은 됐지만 키
설정 실패, `4` 서버 업데이트 필요 또는 연결 불가.

키 단계가 실패해 `3`으로 끝나면 기기 등록은 이미 끝난 상태이므로 코드를 다시 쓰지
말고 키만 복원한다.

```
python stardustfs.py key restore --config <cfg>
```

"이 계정에는 이미 파일이 있지만 키 백업이 없습니다"로 끝나면 파일이 열리는 기존 기기에서
먼저 `key backup`(GUI: `파일 > 암호화 암호 변경...`에서 현재 암호를 비움)을 실행한다. 새
기기는 기존 데이터와 다른 키를 만들지 않는다.

성공하면 `master.key`(32바이트, 소유자 전용 권한)가 생성되고 `metadata.db.credentials.json`
에는 기기 토큰만 저장된다.

### 키 관리 명령

| 명령 | 용도 |
|------|------|
| `key restore` | 서버 백업에서 키 복원. 로컬 키가 이미 있고 다르면 중단하고 로컬 키는 바꾸지 않는다 |
| `key restore --replace` | 로컬 키를 명시적으로 교체. 기존 파일을 `master.key.bak-YYYYmmddHHMMSS` 로 보존하고, 이전 키로 암호화된 로컬 청크는 그 백업 파일로만 복구할 수 있다는 확인을 받는다 |
| `key backup` | 이 기기의 키를 새 암호로 백업. 백업이 없는 기존 계정이나 암호를 잊었을 때 쓴다. 로컬 키로 서버 데이터를 열 수 있을 때만 기존 백업을 바꾼다 |
| `key rewrap` | 키 백업 암호 변경(이전 암호, 새 암호를 차례로 입력). 마스터키는 그대로 |
| `key upgrade-backup` | 구형(v1) 키 백업을 v2 형식으로 승격(암호 입력, 로컬 키와 같을 때만) |

### 기존 기기 업데이트(자동 이행)

기존 클라이언트를 업데이트한 뒤 첫 기동(daemon 또는 CLI 온라인 명령)에서 구형
자격증명 파일(v1)을 발견하면 `POST /auth/device-migrate` 로 기기 토큰으로 바꾸고
같은 device_id를 유지한다. 서버 키 백업이 구형이고 v1 파일에 백업 암호가 있었으면 이
한 번에 한해 그 암호로 백업을 v2로 승격한 뒤(로컬 키와 같을 때만) 이메일과 백업 암호를
파일에서 지운다. 이행이 거부되면(만료·폐기, 또는 서버가 이행을 끈 경우) 3절의 등록
코드로 다시 등록한다.
## 4. daemon 실행 — heartbeat·P2P·초기 동기화

daemon은 이 기기를 온라인 피어로 유지한다(device_id 확인, heartbeat, P2P 서버,
주기 메타데이터 동기화). 기기 등록과 키 결정은 3절에서 끝났으므로 daemon은 키를
만들거나 복원하지 않는다.

### GUI

GUI는 등록과 암호 단계가 끝난 상태에서 daemon 생존을 5초 주기로 확인하고, 죽어 있으면
자동으로 백그라운드에서 시작한다. 상태바 왼쪽 점이 녹색이면 실행 중이고, 주황색 `서버 연결
대기 중`이면 서버에 닿지 못하는 상태다. 별도 조작이 필요 없다. daemon 로그는 `metadata.db.daemon.log`에 쌓인다.

### CLI

```
python stardustfs.py daemon --config C:/Users/me/StardustFS/config.json
```

포그라운드 상주 프로세스다. 첫 기동 로그에서 다음 순서를 확인한다.

```
로컬 스토리지 초기화 완료
자격증명에서 device_id 확인: <device_id>
(복제 정책 조회 → 초기 동기화)
```

상태 확인·정지는 별도 셸에서:

```
python stardustfs.py daemon status --config C:/Users/me/StardustFS/config.json
python stardustfs.py daemon stop   --config C:/Users/me/StardustFS/config.json
```

`daemon 실행 중: pid=… (heartbeat …s 전)`이 나오면 정상이다.

주의: 3절(기기 등록)을 마치기 전에 `ls`/`df`/`status` 같은 명령이나 daemon을
실행하면 `Encryption_Key 로드 실패`로 종료된다. 키가 없는 상태에서는 daemon이 "키 복원
필요" 상태(`metadata.db.clientstate.json`)를 남기고 종료하며 GUI가 배너로 안내한다.

## 5. 동기화·연결 확인

```
python stardustfs.py devices --config C:/Users/me/StardustFS/config.json
python stardustfs.py status  --config C:/Users/me/StardustFS/config.json
python stardustfs.py df      --config C:/Users/me/StardustFS/config.json
python stardustfs.py ls      --config C:/Users/me/StardustFS/config.json
```

기대 결과:

- `devices` — 새 기기가 목록에 있고 online 표시. 기존 기기도 함께 보인다.
- `status` — 보류 변경 수 0(초기 동기화 완료).
- `ls` — 기존 기기에서 올린 파일·폴더가 그대로 보인다. 메타데이터는 서버를 통해
  증분 동기화되므로 새 기기의 스토리지가 비어 있어도 목록은 전부 보인다.
- `df` — 총/가용 용량. 새 기기가 제공하는 용량 + 원격 소스가 합산된다.

GUI에서는 파일 목록과 하단 관리 패널(스토리지/디바이스)에서 동일한 내용을
확인한다.

## 6. 파일 접근

```
python stardustfs.py get /docs/report.pdf ./report.pdf --config <cfg>
python stardustfs.py put ./photo.jpg /photos/photo.jpg --config <cfg>
```

- 다운로드는 청크를 보관한 디바이스에서 P2P로 받는다. 해당 기기가 모두
  오프라인이면 daemon이 복제본에서 읽는다(목록의 백업이 `완료`인 파일). 복제본도 없으면
  실패하며, 그 기기를 켜야 한다. 새로 등록한 기기는 daemon 재시작 없이 연결된다.
- 업로드는 이 기기의 로컬 스토리지에 암호문 청크로 저장되고, 메타데이터가 서버로
  전파된다. 다른 기기에서 보이려면 그 기기의 다음 동기화 주기(기본 30초)를
  기다린다.
- 가상 경로는 선행 슬래시 없이 상대 경로로 써도 된다(Git Bash 경로 변환 회피).

## 7. 이 기기의 스토리지 제공 (선택)

기본 설정의 디렉터리 소스만으로도 동작한다. 용량을 고정 컨테이너로 제공하려면
GUI 하단 관리 패널에서 스토리지를 추가한다(루프백 이미지 생성·포맷까지 수행).
설정 파일을 직접 편집하는 경우 `sources`에 다음을 추가하고 daemon을 재시작한다.

```json
{
  "type": "loopback",
  "id": "loopback-a1b2c3",
  "path": "C:/Users/me/StardustFS/storage_001.img",
  "size": 10737418240
}
```

`size`는 10 MB ~ 2 TB 범위의 바이트 값이다. 파일이 이미 있으면 덮어쓰지 않는다.

## 8. 부팅 시 자동 시작 (선택)

배포본 GUI에서 `파일 > Windows 시작 시 실행`을 켠다. 기본은 꺼짐이다. 켜면 현재 사용자의 Run
항목(`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, 이름 `StardustFS`)에 지금 exe 경로가
`gui --background` 인자로 등록되고, 로그인하면 창 없이 트레이에서 시작한다. 관리자 권한은 필요
없다. exe를 옮기면 다음에 앱을 열 때 경로를 고치고, 끄면 항목을 지운다. 작업 관리자에서 끈
상태는 앱이 다시 켜지 않는다.

창을 닫으면 트레이로 숨고 동기화는 계속된다. 완전히 끝내려면 트레이 메뉴의 `종료`를 쓴다.

daemon만 상주시키려면 작업 스케줄러에 "로그온 시" 트리거로 `StardustFS.exe daemon --config <cfg>`를
등록한다.

## 9. 완료 판정

- [ ] `daemon status` → 실행 중, heartbeat 60초 이내
- [ ] `master.key` 파일이 생성됨 (32바이트), `credentials.json` 에 `key_password`/`email` 이 없음
- [ ] `devices` 목록에 새 기기가 online으로 표시
- [ ] `ls`로 기존 파일 목록이 보임
- [ ] 기존 기기에서 올린 파일을 `get`으로 받아 내용이 정상
- [ ] 새 기기에서 `put`한 파일이 기존 기기의 `ls`에 나타남

## 10. 트러블슈팅

| 메시지 / 증상 | 원인 | 조치 |
|---------------|------|------|
| `등록 실패: Enroll rejected (HTTP 400 invalid_code)` | 코드 오입력, 만료(10분), 이미 사용됨(구분해 알려주지 않음) | 웹에서 새 코드를 받는다. 응답 유실이 의심되면 같은 코드를 다시 입력해도 된다(같은 요청이면 새 토큰을 받는다) |
| `rate_limited`(429) | 같은 IP에서 등록 실패가 분당 한도 초과 | 잠시 뒤 다시 시도 |
| `서버 업데이트가 필요합니다` / `/enroll` 404 | 서버가 아직 새 버전이 아님 | 서버 업데이트 후 재시도. 클라이언트를 되돌릴 필요는 없다 |
| 웹에서 `reauth_required` | 로그인 후 10분이 지나 디바이스 추가가 거부됨 | 웹에서 다시 로그인한 뒤 코드를 받는다 |
| GUI 배너 "연결이 해제되었거나 만료" / `device_revoked` / refresh 401 | 웹에서 기기 폐기, 전체 로그아웃, refresh 90일 만료 | 웹에서 그 디바이스의 재등록 코드를 받아 `이 PC 연결`을 다시 한다(같은 device_id 복구) |
| `키 백업 암호가 올바르지 않습니다` | 백업 암호 오입력 | 정확한 암호로 `key restore`. 분실 시 키가 남은 기기의 GUI `파일 > 암호화 암호 변경...`에서 현재 암호를 비우고 새로 정한다 |
| `서버에 키 백업이 없습니다` | 계정에 키 백업 없음 | 첫 기기에서 3절(등록)을 수행해 백업을 만든다 |
| `키 파일이 없습니다 — 키 복원 필요` | `master.key` 삭제/미생성 | `key restore` (GUI: 파일 > 암호화 키 설정...) |
| "서버 데이터와 로컬 키가 맞지 않아 동기화를 중단" / `key_mismatch` | 로컬 키가 서버 메타데이터를 만든 키와 다름 | 로컬 키는 바뀌지 않았다. 올바른 키라면 `key restore --replace` (이전 키는 `.bak-*` 로 보존됨) |
| 동기화 로그 `precondition_required`(428) / `mode_mismatch`(409) | 클라이언트·서버 버전 불일치 또는 동기화 모드 불일치 | 클라이언트와 서버를 같은 릴리스로 맞춘다 |
| `daemon이 이미 실행 중입니다 (pid=…)` | 중복 실행 | `daemon status`로 확인, 필요 시 `daemon stop` |
| 두 기기가 서버에서 한 대로 보임 | 서버가 (사용자, 이름, OS)로 이행 대상을 찾으므로 이름·OS가 같은 두 기기가 이행되면 겹칠 수 있음 | 새 기기는 항상 등록 코드로 추가하고 `server.device_name`을 구분한다 |
| 목록은 보이는데 `get` 실패 | 청크 보유 기기가 오프라인 | 해당 기기 기동, 또는 `restore <경로>` |
| `sources[N].path: 존재하는 디렉토리가 아닙니다` | 스토리지 폴더 미생성 | 폴더 생성 후 재시작 |
| 트레이 아이콘 없음 | `pystray`/`Pillow` 미설치 | `pip install -r requirements.txt` (없으면 창 닫기가 종료) |

메타데이터를 잘못 덮어쓴 경우 서버가 최근 20개 버전을 보관한다.

```
python stardustfs.py metadata versions --config <cfg>
python stardustfs.py metadata restore --version 12 --config <cfg>
```

복원은 서버를 되감지 않고 선택한 버전의 내용을 새 버전으로 쓰는 정방향 쓰기다.
이미 지워진 물리 청크는 복원해도 내용이 없을 수 있어 누락된 경로를 출력한다.
로그 확인 위치: GUI가 띄운 daemon은 `<metadata_db>.daemon.log`, CLI로 띄운 daemon은
해당 터미널 출력.

## 부록 A. 첫 디바이스 (계정 최초 설정)

계정을 만든 직후의 첫 기기는 복원할 키가 없다. 위 절차와 다른 부분만 적는다.

1. 설치와 설정 파일 생성은 같다(서버 URL을 입력한다).
2. 웹에서 디바이스를 추가해 등록 코드를 받는다.
3. 기기 등록 — 서버에 키 백업이 없으므로 새 키 백업 암호를 두 번 입력한다. 클라이언트가
   32바이트 마스터키를 메모리에서 만들어 v2 형식으로 암호화하고 생성 전용(`If-None-Match: *`)
   으로 올린다. 성공하면 `master.key` 를 원자적으로 기록한다. 그 사이 다른 기기가 먼저 만들었으면
   (412) 만든 키를 버리고 서버 백업을 복원한다.
4. daemon 실행.

로컬에 이미 `master.key` 가 있는 기기(오프라인 전용으로 쓰던 기기)는 새 키를 만들지 않고 그
키를 백업한다.

키 로드 우선순위는 `key_file` → 환경변수 `STARDUST_KEY`이며, 키는 정확히 32바이트여야
한다. `master.key`를 잃고 서버 백업도 없으면 저장된 파일을 복호화할 방법이 없다.
백업 암호와 키 파일은 별도 매체에 보관한다.
## 관련 문서

- [docs/CONFIGURATION.md](CONFIGURATION.md) — 설정 필드
- [docs/TRANSPORT.md](TRANSPORT.md) — 직접 연결·홀펀칭·릴레이
- [docs/ARCHITECTURE.md](ARCHITECTURE.md) — 전체 구조
- [README.md](../README.md) — CLI 명령 요약
- [docs/SECURITY_CUTOVER_CLIENT.md](SECURITY_CUTOVER_CLIENT.md) — 클라이언트 배포 준비·점검(컷오버)
