"""보안 보완 CLI 명령: enroll, key (restore/backup/rewrap/upgrade-backup), metadata (versions/restore).

- 키 백업 암호는 매번 getpass 로 입력받아 메모리에서만 쓴다. 인자·환경변수·로그에 남기지 않는다.
- 계정 이메일/비밀번호는 다루지 않는다(기기는 웹에서 받은 등록 코드로 등록한다).
"""

from __future__ import annotations

import getpass

from stardustlib import client_state, key_setup
from stardustlib.cli.commands import _err
from stardustlib.cli.format import echo, print_json, print_table
from stardustlib.config_loader import ConfigLoader
from stardustlib.credential_store import CredentialStore
from stardustlib.exceptions import (
    AuthenticationError,
    EnrollmentError,
    KeyBackupError,
    KeyBackupPreconditionError,
    ServerUpdateRequiredError,
    SyncError,
)
from stardustlib.key_rebackup import rebackup_local_key

_MIN_PASSWORD_LEN = key_setup.MIN_PASSWORD_LEN
_NEW_PASSWORD_ATTEMPTS = 3


_BACKUP_FIRST = (
    "기기 등록은 완료되었습니다. 파일이 열리는 기존 PC에서 먼저 키를 백업하세요:\n"
    "  앱: '파일 > 암호화 암호 변경...' 에서 현재 암호를 비우고 새 암호를 정합니다.\n"
    "  CLI: stardustfs key backup\n"
    "그다음 이 기기에서 'stardustfs key restore' 를 실행하세요."
)


class PromptCancelled(KeyBackupError):
    """사용자가 입력을 취소하거나 입력 규칙을 만족하지 못했다."""


def _ask_password(label: str) -> str:
    try:
        return getpass.getpass(label)
    except (EOFError, KeyboardInterrupt) as e:
        raise PromptCancelled("입력이 취소되었습니다") from e


def _ask_new_password() -> str:
    """새 키 백업 암호를 두 번 입력받는다(최소 8자, 일치해야 함)."""
    for _ in range(_NEW_PASSWORD_ATTEMPTS):
        first = _ask_password("새 키 백업 암호(8자 이상): ")
        if len(first) < _MIN_PASSWORD_LEN:
            _err(f"오류: 암호는 {_MIN_PASSWORD_LEN}자 이상이어야 합니다.")
            continue
        if first != _ask_password("새 키 백업 암호 확인: "):
            _err("오류: 두 암호가 일치하지 않습니다.")
            continue
        return first
    raise PromptCancelled("새 암호 입력에 실패했습니다")


def _confirm_replace() -> bool:
    echo(
        "경고: 로컬 키를 서버 백업의 키로 교체합니다. 이전 키는 master.key.bak-* 로 "
        "보존되며, 이전 키로 암호화된 로컬 청크는 그 백업 파일로만 복구할 수 있습니다."
    )
    try:
        return input("계속하려면 'yes' 를 입력하세요: ").strip().lower() == "yes"
    except (EOFError, KeyboardInterrupt):
        return False


def make_prompts() -> key_setup.KeyPrompts:
    """CLI 입력 콜백 묶음(테스트에서 교체 가능)."""
    return key_setup.KeyPrompts(
        new_password=_ask_new_password,
        password=lambda: _ask_password("키 백업 암호: "),
        confirm_replace=_confirm_replace,
    )


def _load_config(args) -> dict:
    return ConfigLoader(args.config).load()


async def cmd_enroll(args) -> int:
    """웹에서 받은 등록 코드로 이 기기를 등록하고 키를 생성/복원한다."""
    from stardustlib.enrollment import enroll_device, set_server_url

    if getattr(args, "server", None):
        set_server_url(args.config, args.server)
    config = _load_config(args)
    code = args.code or input("등록 코드(XXXX-XXXX): ").strip()
    try:
        result = await enroll_device(config, code, make_prompts())
    except ServerUpdateRequiredError:
        _err("오류: 서버 업데이트가 필요합니다(서버가 /enroll 을 지원하지 않습니다).")
        return 4
    except EnrollmentError as e:
        _err(f"오류: 등록 실패: {e}")
        return 1
    except AuthenticationError as e:
        _err(f"오류: 서버에 연결할 수 없거나 응답이 올바르지 않습니다: {e}")
        return 4
    echo(f"등록 완료: device_id={result.device_id}")
    if result.key_error_code == "data_without_backup":
        _err(f"오류: {result.key_error}\n{_BACKUP_FIRST}")
        return 3
    if result.key_error:
        _err(
            f"오류: 키 설정 실패: {result.key_error}\n"
            "기기 등록은 완료되었습니다. 'stardustfs key restore' 로 키를 복원하세요."
        )
        return 3
    if result.key_status:
        echo(f"키 상태: {result.key_status}")
    return 0


async def _authed_client(config: dict):
    """등록된 기기 토큰으로 AuthClient를 연다. 실패 시 (None, 메시지)."""
    from stardustlib.auth_client import AuthClient
    from stardustlib.enrollment import server_url_of

    url = server_url_of(config)
    if not url:
        return None, "server.url 이 설정되어 있지 않습니다"
    auth = AuthClient(url, credential_store=CredentialStore(config["metadata_db"]))
    if not auth.load_from_store():
        await auth.close()
        return None, "등록된 기기가 아닙니다. 'stardustfs enroll --code ...' 를 먼저 실행하세요"
    try:
        await auth.get_valid_token()
    except AuthenticationError as e:
        await auth.close()
        return None, f"인증 실패(재등록 필요할 수 있음): {e}"
    return auth, ""


async def cmd_key(args) -> int:
    """key restore [--replace] | backup | rewrap | upgrade-backup."""
    config = _load_config(args)
    key_file = config.get("key_file")
    if not key_file:
        _err("오류: config 에 key_file 이 없습니다.")
        return 2
    auth, message = await _authed_client(config)
    if auth is None:
        _err(f"오류: {message}")
        return 1
    prompts = make_prompts()
    try:
        if args.key_command == "restore":
            result = await key_setup.restore_key(
                auth, key_file, prompts, replace=args.replace
            )
            client_state.set_state(config["metadata_db"], client_state.KEY, None)
            echo(f"키 복원: {result}. daemon을 다시 시작하세요.")
        elif args.key_command == "backup":
            info = await rebackup_local_key(auth, key_file, _ask_new_password())
            echo(f"이 기기의 키를 백업했습니다 (version={info.version}).")
        elif args.key_command == "rewrap":
            info = await key_setup.rewrap_key(auth, prompts)
            echo(f"키 백업 암호를 변경했습니다 (version={info.version}).")
        elif args.key_command == "upgrade-backup":
            result = await key_setup.upgrade_backup(auth, key_file, prompts)
            echo("이미 v2 형식입니다." if result == "already_v2"
                 else "키 백업을 v2 형식으로 승격했습니다.")
        else:
            _err(f"오류: 알 수 없는 key 명령: {args.key_command}")
            return 2
    except KeyBackupPreconditionError as e:
        _err(f"오류: {e}. 서버 상태를 확인한 뒤 다시 시도하세요.")
        return 1
    except (KeyBackupError, AuthenticationError) as e:
        _err(f"오류: {e}")
        return 1
    finally:
        await auth.close()
    return 0


async def cmd_metadata(session, args) -> int:
    """metadata versions | restore --version N (온라인 세션 필요)."""
    from stardustlib import metadata_history

    if not session.online or session.sync_client is None:
        _err("오류: 온라인 세션이 필요합니다(기기 등록 후 사용).")
        return 1
    try:
        if args.metadata_command == "versions":
            info = await metadata_history.fetch_versions(session.auth)
            if args.json:
                print_json(info)
            elif info.get("mode") == "records":
                echo(
                    f"mode=records current_version={info.get('current_version')} "
                    f"restorable_from_version={info.get('restorable_from_version')}"
                )
            else:
                rows = [
                    [v.get("version"), v.get("uploaded_at"), v.get("size"),
                     v.get("uploaded_by_device_id") or "-"]
                    for v in info.get("versions", [])
                ]
                print_table(rows, ["version", "uploaded_at", "size", "device"])
            return 0
        report = await metadata_history.restore_version(
            session.sync_client, args.version
        )
    except metadata_history.VersionNotRetainedError as e:
        _err(f"오류: {e}")
        return 3
    except SyncError as e:
        _err(f"오류: {e}")
        return 1

    echo(f"복원: {len(report.restored)}개 되살림, {len(report.tombstoned)}개 삭제 표시")
    for path in report.missing:
        echo(f"  누락(로컬 청크 없음): {path}")
    if not report.uploaded:
        _err("경고: 서버로 전파하지 못했습니다. 다시 실행하거나 daemon 동기화를 기다리세요.")
        return 1
    return 0
