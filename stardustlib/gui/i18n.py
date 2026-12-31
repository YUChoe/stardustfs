"""GUI 국제화(i18n) — 한국어/영어.

get_text(lang)으로 현재 언어의 문자열 dict를 얻는다. 동적 값은 {name} 형식의
str.format 자리표시자를 사용한다. 사용자 대상 영어는 영국 영어 철자를 따른다.
"""

from __future__ import annotations

from stardustlib.gui import i18n_setup

_KO: dict[str, str] = {
    "app_title": "StardustFS",
    "ready": "준비됨",
    "err": "오류",
    "need_config": "먼저 '이 PC 연결'을 진행하세요.",
    "select_config_hint": "아직 연결되지 않았습니다. 오른쪽 위 '이 PC 연결'을 눌러 등록 코드를 입력하세요.",
    "login_required": "이 PC를 연결하면 파일을 볼 수 있습니다. 오른쪽 위 '이 PC 연결'을 누르세요.",
    "empty_folder": "이 폴더는 비어 있습니다. 업로드를 눌러 파일을 추가하세요.",
    # 상단
    "new_config": "새 설정 만들기...",
    "choose_config": "기존 설정 열기...",
    # 폼 다이얼로그
    "form_ok": "확인",
    "form_cancel": "취소",
    "form_browse": "찾기",
    "form_required": "'{label}'을(를) 입력하세요.",
    "form_int": "'{label}'은(는) 숫자여야 합니다.",
    "form_min": "'{label}'은(는) {minimum} 이상이어야 합니다.",
    # 폴더 선택
    "pick_folder": "폴더 선택",
    "pick_here": "여기로",
    # 배너
    "banner_repeat": " ({count}회)",
    # daemon
    "daemon_unknown": "동기화: 확인 중",
    "daemon_running_short": "동기화: 실행 중",
    "daemon_running": "동기화 프로그램 실행 중 (pid={pid})",
    "daemon_stale": "동기화: 응답 없음, 다시 시작 중",
    "daemon_stopped": "동기화: 멈춤",
    "daemon_starting": "동기화를 시작하는 중...",
    "daemon_restart": "저장 공간 변경을 반영하는 중...",
    "devices": "디바이스",
    "storage": "스토리지",
    # 경로
    "up": "↑ 상위",
    "go": "이동",
    "refresh": "새로고침",
    # 컬럼
    "col_type": "종류",
    "col_name": "이름",
    "col_size": "크기",
    "col_owner": "소유자",
    "col_backup": "백업",
    "bk_done": "완료",
    "bk_pending": "대기",
    "bk_none": "—",
    # 툴바
    "upload": "업로드",
    "download": "다운로드",
    "mkdir": "새 폴더",
    "delete": "삭제",
    "rename": "이름 변경",
    "move": "이동",
    "copy": "복사",
    "backup_now": "백업",
    "heal_now": "복제 점검",
    "restore_now": "복원",
    "upload_cancel": "업로드 취소",
    # 툴팁(동작 설명)
    "tip_upload": "파일을 골라 현재 폴더에 올립니다.",
    "tip_download": "선택한 파일을 이 기기에 내려받습니다.",
    "tip_mkdir": "현재 폴더 안에 새 폴더를 만듭니다.",
    "tip_rename": "현재 폴더에서 이름만 바꿉니다.",
    "tip_move": "선택 항목을 다른 폴더로 옮깁니다.",
    "tip_copy": "선택 파일을 다른 폴더로 복사합니다.",
    "tip_delete": "선택 항목을 삭제합니다(되돌릴 수 없습니다).",
    "tip_backup_now": "선택한 파일의 암호화된 사본을 다른 기기에 저장합니다.",
    "tip_heal_now": "사본 수가 모자란 파일을 채웁니다.",
    "tip_restore_now": "다른 기기의 사본에서 파일을 되살립니다.",
    "tip_ctx_announce": "다음 예약 시각을 기다리지 않고 지금 백업합니다.",
    "tip_upload_cancel": "아직 시작하지 않은 업로드를 취소합니다.",
    # 툴팁(비활성 사유)
    "need_any": "항목을 하나 이상 선택하세요.",
    "need_one": "항목을 하나만 선택하세요.",
    "need_one_file": "파일을 하나만 선택하세요.",
    "need_files": "파일을 하나 이상 선택하세요.",
    # 상태
    "busy_browse": "조회 중...",
    "cap": "용량: 사용 {used} / 총 {total} (가용 {avail}) · 보류 {pending}",
    "backup_summary": "백업: 완료 {replicated} · 대기 {pending} · 미백업 {none}",
    "storage_status": "저장 공간 {sources}곳",
    "storage_detail": "사용 {used} / 전체 {total}",
    "device_status": "서버 연결됨 · 기기 {total}대 중 {online}대 켜짐",
    "backup_busy": "백업 중...",
    "heal_busy": "복제 점검 중...",
    "restore_busy": "복원 중...",
    "backup_done": "백업 완료: {ok}개 / 아직 사본이 모자란 파일 {pending}개",
    "backup_delegated": " · 다른 기기에 위임 {count}건",
    "backup_progress": "백업 중: {name} {done}/{total}",
    "backup_progress_reading": "백업 준비 중: {name} {done}/{total}",
    "backup_delegate_offline": " · 위임 실패(오프라인): {devices}",
    "restore_done": "복원 완료: {ok}개 / 실패 {failed}개",
    # 즉시 백업 요청(announce)
    "ctx_announce": "지금 백업 요청",
    "announce_busy": "백업 요청 중...",
    "announce_done": "백업을 요청했습니다: {count}개",
    "announce_no_daemon": "동기화가 실행 중이 아니어서 백업을 요청하지 못했습니다. 잠시 뒤 다시 시도하세요.",
    "err_status": "오류: {msg}",
    # 업로드/다운로드
    "upload_pick": "업로드할 파일",
    "uploading": "업로드 중: {name}",
    "save_to": "저장 위치",
    "downloading": "다운로드 중: {name}",
    "download_done": "다운로드 완료: {path} ({size})",
    # 업로드 진행(파일 목록 행 + 상태바)
    "upload_status": "업로드 중 {i}/{n}: {name}",
    "upload_all_done": "업로드 완료: 성공 {ok} / 실패 {fail} / 건너뜀 {skip}",
    "upload_cancelled": "업로드 취소: 남은 {n}개 건너뜀",
    "upload_log_fail": "업로드 실패: {name} — {msg}",
    "up_state_queued": "대기 중",
    "up_state_running": "업로드 중",
    "up_state_failed": "실패",
    "up_state_exists": "이미 있음",
    # mkdir/delete/rename/move/copy
    "mkdir_prompt": "폴더 이름:",
    "mkdir_busy": "폴더 생성 중...",
    "delete_confirm": "'{name}'을(를) 삭제할까요?",
    "delete_confirm_many": "선택한 {count}개 항목을 삭제할까요?",
    "delete_busy": "삭제 중...",
    "rename_prompt": "새 이름:",
    "rename_busy": "이름 변경 중...",
    "move_busy": "이동 중...",
    "copy_busy": "복사 중...",
    "copy_prefix": "복사본-",
    # 디바이스 창
    "online": "온라인",
    "offline": "오프라인",
    "this_device": "현재",
    # 스토리지 창
    "src_add_loop": "저장 공간 추가",
    "src_remove": "제거",
    "close": "닫기",
    "src_loop_path": "저장 공간 파일 위치",
    "src_loop_size_prompt": "크기(MB):",
    "src_detach_confirm": "저장 공간 '{id}'을(를) 분리할까요?\n그 안의 파일을 이 PC의 다른 저장 공간으로 모두 옮긴 뒤에 분리합니다.",
    "src_detach_busy": "분리 준비(파일 이동) 중...",
    "src_detach_done": "분리 완료: {moved}개 파일 이동",
    "src_detach_blocked": "분리하지 못했습니다. 파일 {unmoved}개를 옮길 공간이 없습니다. 공간을 확보한 뒤 다시 시도하세요.",
    "src_remote_no_detach": "다른 기기의 저장 공간은 그 기기에서 분리할 수 있습니다.",
    "col_scope": "위치",
    "col_device": "디바이스",
    "mgmt_panel_title": "저장 공간 · 디바이스",
    "col_src_name": "이름",
    "col_status": "상태",
    "col_capacity": "용량",
    "col_path": "경로",
    "scope_local": "로컬",
    "scope_remote": "리모트",
    "status_online": "켜짐",
    "status_offline": "꺼짐",
    "src_ready": "준비됨",
    "src_initializing": "초기화 중",
    "src_kind_loopback": "파일형 저장 공간",
    "src_kind_directory": "폴더",
    "src_init_busy": "저장 공간을 준비하는 중...",
    "transfer_init_block": "저장 공간을 준비하는 중입니다. 잠시 후 다시 시도하세요.",
    # 기기 등록 / 키 복원 (계정 비밀번호는 입력하지 않는다)
    # 새 설정
    "nc_pick_dir": "StardustFS 데이터 폴더 (비어 있는 폴더 권장)",
    "nc_server": "서버 주소 (비우면 이 PC에서만 사용):",
    "nc_device": "디바이스 이름:",
    "nc_busy": "설정을 만드는 중...",
    # 연결 상태
    "server_unreachable": "서버 연결 안 됨 · 다시 연결하는 중",
    "server_signed_out": "연결되지 않음",
    "server_offline_mode": "이 PC에서만 사용 중",
    "daemon_waiting_server": "동기화: 서버 연결 대기 중",
    "status_no_server": "서버 연결 안 됨",
    "mgmt_failed": "저장 공간·디바이스 목록을 읽지 못했습니다. ({msg})",
    # 백업 상태 설명
    "tip_backup_state": (
        "완료: 암호화된 사본이 정한 수만큼 있습니다.\n"
        "대기: 사본이 정한 수보다 적습니다. 다른 기기를 켜거나 저장 공간을 추가하면\n"
        "이어서 백업합니다. 괄호는 지금 있는 사본 수/정한 수입니다.\n"
        "—: 아직 백업하지 않았습니다. 원본이 있는 기기를 켜야 받을 수 있습니다."
    ),
    # 메뉴 / 트레이
    "menu_language": "언어",
    "lang_ko": "한국어",
    "lang_en": "English",
    "menu_theme": "테마",
    "theme_light": "라이트",
    "theme_dark": "다크",
    "menu_manage": "관리",
    "menu_file": "파일",
    "tray_open": "열기",
    "tray_quit": "종료 (동기화도 멈춤)",
    "tray_hint": (
        "창을 닫아도 동기화는 계속됩니다. 완전히 끝내려면 작업 표시줄 오른쪽의 "
        "StardustFS 트레이 아이콘을 오른쪽 클릭하고 '종료'를 고르세요."
    ),
    "tray_disabled_hint": "트레이를 쓸 수 없어 창을 닫으면 동기화도 함께 멈춥니다.",
}

_EN: dict[str, str] = {
    "app_title": "StardustFS",
    "ready": "Ready",
    "err": "Error",
    "need_config": "Choose Connect This PC first.",
    "select_config_hint": (
        "Not connected yet. Choose Connect This PC at the top right and enter your "
        "enrolment code."
    ),
    "login_required": (
        "Connect this PC to see your files. Choose Connect This PC at the top "
        "right."
    ),
    "empty_folder": "This folder is empty. Choose Upload to add files.",
    "new_config": "Create New Settings...",
    "choose_config": "Open Existing Settings...",
    "form_ok": "OK",
    "form_cancel": "Cancel",
    "form_browse": "Browse",
    "form_required": "Please enter '{label}'.",
    "form_int": "'{label}' must be a number.",
    "form_min": "'{label}' must be at least {minimum}.",
    "pick_folder": "Choose Folder",
    "pick_here": "Choose",
    "banner_repeat": " ({count}×)",
    "daemon_unknown": "Sync: checking",
    "daemon_running_short": "Sync: running",
    "daemon_running": "Sync process running (pid={pid})",
    "daemon_stale": "Sync: not responding, restarting",
    "daemon_stopped": "Sync: stopped",
    "daemon_starting": "Starting sync...",
    "daemon_restart": "Applying the storage change...",
    "devices": "Devices",
    "storage": "Storage",
    "up": "↑ Up",
    "go": "Go",
    "refresh": "Refresh",
    "col_type": "Type",
    "col_name": "Name",
    "col_size": "Size",
    "col_owner": "Owner",
    "col_backup": "Backup",
    "bk_done": "backed up",
    "bk_pending": "pending",
    "bk_none": "—",
    "upload": "Upload",
    "download": "Download",
    "mkdir": "New Folder",
    "delete": "Delete",
    "rename": "Rename",
    "move": "Move",
    "copy": "Copy",
    "backup_now": "Back up",
    "heal_now": "Check copies",
    "restore_now": "Restore",
    "upload_cancel": "Cancel upload",
    "tip_upload": "Choose files to upload into the current folder.",
    "tip_download": "Download the selected file to this device.",
    "tip_mkdir": "Create a folder inside the current folder.",
    "tip_rename": "Rename within the current folder.",
    "tip_move": "Move the selection to another folder.",
    "tip_copy": "Copy the selected file to another folder.",
    "tip_delete": "Delete the selection (this cannot be undone).",
    "tip_backup_now": "Store encrypted copies of the selected files on other devices.",
    "tip_heal_now": "Top up files that have too few copies.",
    "tip_restore_now": "Rebuild the file from copies on other devices.",
    "tip_ctx_announce": "Back up now, without waiting for the next scheduled run.",
    "tip_upload_cancel": "Cancel uploads that have not started yet.",
    "need_any": "Select at least one item.",
    "need_one": "Select exactly one item.",
    "need_one_file": "Select exactly one file.",
    "need_files": "Select at least one file.",
    "busy_browse": "Loading...",
    "cap": "Storage: {used} used / {total} total ({avail} free) · pending {pending}",
    "backup_summary": "Backup: done {replicated} · pending {pending} · none {none}",
    "storage_status": "Storage: {sources}",
    "storage_detail": "{used} used of {total}",
    "device_status": "Server connected · {online} of {total} devices on",
    "backup_busy": "Backing up...",
    "heal_busy": "Checking copies...",
    "restore_busy": "Restoring...",
    "backup_done": "Backed up: {ok} / still short of copies: {pending}",
    "backup_delegated": " · delegated to {count} device(s)",
    "backup_progress": "Backing up: {name} {done}/{total}",
    "backup_progress_reading": "Preparing backup: {name} {done}/{total}",
    "backup_delegate_offline": " · delegation failed (offline): {devices}",
    "restore_done": "Restored: {ok} done / {failed} failed",
    # Immediate backup request (announce)
    "ctx_announce": "Back up now",
    "announce_busy": "Requesting backup...",
    "announce_done": "Backup requested: {count} file(s)",
    "announce_no_daemon": (
        "Sync is not running, so the backup request could not be sent. Try again "
        "shortly."
    ),
    "err_status": "Error: {msg}",
    "upload_pick": "File to upload",
    "uploading": "Uploading: {name}",
    "save_to": "Save as",
    "downloading": "Downloading: {name}",
    "download_done": "Downloaded: {path} ({size})",
    "upload_status": "Uploading {i}/{n}: {name}",
    "upload_all_done": "Upload finished: {ok} succeeded, {fail} failed, "
                       "{skip} skipped",
    "upload_cancelled": "Upload cancelled: {n} remaining skipped",
    "upload_log_fail": "Upload failed: {name} — {msg}",
    "up_state_queued": "queued",
    "up_state_running": "uploading",
    "up_state_failed": "failed",
    "up_state_exists": "already exists",
    "mkdir_prompt": "Folder name:",
    "mkdir_busy": "Creating folder...",
    "delete_confirm": "Delete '{name}'?",
    "delete_confirm_many": "Delete {count} selected items?",
    "delete_busy": "Deleting...",
    "rename_prompt": "New name:",
    "rename_busy": "Renaming...",
    "move_busy": "Moving...",
    "copy_busy": "Copying...",
    "copy_prefix": "copy-",
    "online": "online",
    "offline": "offline",
    "this_device": "this",
    "src_add_loop": "Add Storage",
    "src_remove": "Remove",
    "close": "Close",
    "src_loop_path": "Storage file location",
    "src_loop_size_prompt": "Size (MB):",
    "src_detach_confirm": (
        "Detach storage '{id}'?\nAll its files are first moved to other storage on "
        "this PC, then it is detached."
    ),
    "src_detach_busy": "Preparing detach (moving files)...",
    "src_detach_done": "Detached: {moved} files moved",
    "src_detach_blocked": (
        "Could not detach: there is no room to move {unmoved} files. Free up space "
        "and try again."
    ),
    "src_remote_no_detach": "Storage on another device can only be detached on that device.",
    "col_scope": "Location",
    "col_device": "Device",
    "mgmt_panel_title": "Storage · Devices",
    "col_src_name": "Name",
    "col_status": "Status",
    "col_capacity": "Capacity",
    "col_path": "Path",
    "scope_local": "Local",
    "scope_remote": "Remote",
    "status_online": "On",
    "status_offline": "Off",
    "src_ready": "Ready",
    "src_initializing": "Initialising",
    "src_kind_loopback": "Storage file",
    "src_kind_directory": "Folder",
    "src_init_busy": "Preparing storage...",
    "transfer_init_block": "Storage is being prepared. Please try again shortly.",
    "nc_pick_dir": "StardustFS data folder (an empty folder is recommended)",
    "nc_server": "Server address (leave blank to use this PC only):",
    "nc_device": "Device name:",
    "nc_busy": "Creating settings...",
    # Connection state
    "server_unreachable": "Not connected to the server · retrying",
    "server_signed_out": "Not connected",
    "server_offline_mode": "Using this PC only",
    "daemon_waiting_server": "Sync: waiting for the server",
    "status_no_server": "No server",
    "mgmt_failed": "Could not read the storage and device list. ({msg})",
    # Backup state
    "tip_backup_state": (
        "backed up: the required number of encrypted copies exists.\n"
        "pending: fewer copies than required. Turn on another device or add storage\n"
        "to continue. The brackets show copies now / copies required.\n"
        "—: not backed up yet. The device holding the original must be on."
    ),
    "menu_language": "Language",
    "lang_ko": "한국어",
    "lang_en": "English",
    "menu_theme": "Theme",
    "theme_light": "Light",
    "theme_dark": "Dark",
    "menu_manage": "Manage",
    "menu_file": "File",
    "tray_open": "Open",
    "tray_quit": "Quit (stops syncing)",
    "tray_hint": (
        "Syncing continues after you close the window. To stop completely, "
        "right-click the StardustFS icon in the taskbar tray and choose Quit."
    ),
    "tray_disabled_hint": "The tray is unavailable, so closing the window also stops syncing.",
}

_KO.update(i18n_setup.KO)
_EN.update(i18n_setup.EN)
TRANSLATIONS: dict[str, dict[str, str]] = {"ko": _KO, "en": _EN}
SUPPORTED_LANGS = set(TRANSLATIONS)
DEFAULT_LANG = "ko"


def detect_lang() -> str:
    """시스템 로케일에서 기본 언어를 추정한다(미지원이면 DEFAULT_LANG)."""
    try:
        import locale
        code = (locale.getdefaultlocale()[0] or "").lower()
    except Exception:  # noqa: BLE001
        return DEFAULT_LANG
    if code.startswith("ko"):
        return "ko"
    if code.startswith("en"):
        return "en"
    return DEFAULT_LANG


def get_text(lang: str) -> dict[str, str]:
    """지정 언어의 문자열 dict 반환(미지원이면 DEFAULT_LANG)."""
    return TRANSLATIONS.get(lang, TRANSLATIONS[DEFAULT_LANG])
