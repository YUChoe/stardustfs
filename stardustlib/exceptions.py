"""StardustFS 예외 클래스 정의."""


class StardustError(Exception):
    """StardustFS 모든 예외의 기본 클래스."""


class InsufficientStorageError(StardustError):
    """모든 활성 소스의 여유 공간이 부족할 때 발생."""


class DecryptionError(StardustError):
    """잘못된 키로 복호화 시도 시 발생."""


class IntegrityError(StardustError):
    """암호화된 파일의 인증 태그 검증 실패 시 발생 (변조/손상)."""


class KeyNotFoundError(StardustError):
    """키 파일과 환경변수 모두에서 키를 찾을 수 없을 때 발생."""


class InvalidKeyError(StardustError):
    """키 길이가 32바이트가 아닐 때 발생."""


class HolderUnavailableError(OSError):
    """청크를 보관한 기기에 닿지 못했다(꺼짐 또는 네트워크). holder는 그 기기의 id."""

    def __init__(self, message: str, holder: str) -> None:
        super().__init__(message)
        self.holder = holder


class CoreInitError(StardustError):
    """키·스토리지·메타데이터 초기화 실패로 로컬 코어를 조립할 수 없을 때 발생.

    라이브러리는 이 예외만 던지고, 프로세스 종료는 CLI/daemon 진입점이 결정한다.
    """


# MVP2 추가 예외

class AuthenticationError(StardustError):
    """인증 실패 (잘못된 자격 증명, 토큰 만료 등)."""


class SyncError(StardustError):
    """메타데이터 동기화 실패."""


class DeviceRegistrationError(StardustError):
    """디바이스 등록 실패."""


class P2PConnectionError(StardustError):
    """P2P 연결 실패."""


class ConfigMigrationError(StardustError):
    """설정 파일 마이그레이션 실패."""


class KeyMismatchError(StardustError):
    """로컬 key_file이 서버의 metadata를 복호화할 수 없을 때 발생.

    서버에서 올바른 key를 복원해야 함을 나타낸다.
    """


# security-hardening 추가 예외

class EnrollmentRequiredError(AuthenticationError):
    """기기 등록(재등록)이 필요한 상태.

    기기 refresh 토큰이 거부(401)됐거나 서버가 403 ``device_revoked`` 를 반환했을 때
    발생한다. 온라인 기능을 멈추고 등록 코드를 다시 입력받아야 한다.
    """


class EnrollmentError(StardustError):
    """등록 코드 교환 실패(코드 무효/만료/사용됨, 속도 제한 등)."""

    def __init__(self, message: str, *, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class InvalidServerUrlError(StardustError):
    """서버 주소 형식이 잘못됐거나 https가 아니다."""


class ServerUpdateRequiredError(StardustError):
    """서버가 새 인증 엔드포인트(/enroll, /auth/device-migrate)를 모른다(404).

    클라이언트만 업데이트되고 서버가 아직 배포되지 않은 상태를 뜻한다.
    """


class KeyBackupError(StardustError):
    """키 백업 서버 연동/복원 실패(암호 오류, 해시 불일치 등).

    code 는 화면이 다음 행동을 고르는 데 쓴다: ``wrong_password`` | ``no_backup`` |
    ``conflict``(로컬 키가 서버 백업과 다름) | ``mismatch``(로컬 키가 서버 데이터와 다름) |
    ``unverified``(비교할 서버 데이터 없음) | ``data_without_backup``(서버에 데이터만 있고
    키 백업이 없음) | ``backup_exists`` | ``network`` | ``""``(그 외).
    """

    def __init__(self, message: str = "", *, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class KeyBackupPreconditionError(KeyBackupError):
    """키 백업 조건부 쓰기가 412로 거부됨(다른 기기가 먼저 썼음)."""


class MetadataSyncError(SyncError):
    """메타데이터 병합 중 DB 초기화 실패 등 키 불일치가 아닌 동기화 오류."""


class CorruptServerBlobError(SyncError):
    """서버 메타데이터 blob이 너무 짧거나 손상됨(키 불일치와 구별)."""