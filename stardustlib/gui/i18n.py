"""GUI 국제화(i18n) — 한국어/영어.

get_text(lang)으로 현재 언어의 문자열 dict를 얻는다. 동적 값은 {name} 형식의
str.format 자리표시자를 사용한다. 사용자 대상 영어는 영국 영어 철자를 따른다.
"""

from __future__ import annotations

_KO: dict[str, str] = {
    "app_title": "StardustFS",
    "ready": "준비됨",
    "err": "오류",
    "need_config": "먼저 설정 파일을 선택하세요.",
    "select_config_hint": "설정 파일을 선택하세요 (새 설정... 또는 설정...).",
    "login_required": "기기를 등록하면 파일을 볼 수 있습니다.",
    "empty_folder": "이 폴더는 비어 있습니다.",
    # 상단
    "new_config": "새 설정...",
    "choose_config": "설정...",
    "logout": "로그아웃",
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
    "daemon_unknown": "daemon: ?",
    "daemon_running_short": "daemon: 실행 중",
    "daemon_running": "daemon: 실행 중 (pid={pid})",
    "daemon_stale": "daemon: stale(비정상 종료?)",
    "daemon_stopped": "daemon: 미실행",
    "daemon_start": "daemon 시작",
    "daemon_stop": "daemon 정지",
    "daemon_starting": "daemon 자동 시작 중...",
    "daemon_restart": "소스 변경 반영 — daemon 리로드 중...",
    "daemon_started": "daemon 시작(pid={pid})",
    "daemon_stop_req": "daemon 정지 요청",
    "daemon_start_busy": "daemon 시작 중...",
    "daemon_stop_busy": "daemon 정지 중...",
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
    "tip_backup_now": "선택 파일의 청크를 다른 기기에 복제해 둡니다.",
    "tip_heal_now": "복제본 수가 모자란 청크를 채웁니다.",
    "tip_restore_now": "다른 기기의 복제본에서 파일을 되살립니다.",
    "tip_ctx_announce": "데몬에 지금 백업하라고 알립니다(주기를 기다리지 않음).",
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
    "storage_status": "스토리지: 소스 {sources} · {used}/{total}",
    "device_status": "디바이스: {online}/{total} 온라인",
    "backup_busy": "백업 중...",
    "heal_busy": "복제 점검 중...",
    "restore_busy": "복원 중...",
    "backup_done": "백업 완료: {ok}개 / 미완료(pending) {pending}개",
    "backup_delegated": " · 다른 기기에 위임 {count}건",
    "backup_progress": "백업 중: {name} {done}/{total} 청크",
    "backup_progress_reading": "백업 준비 중: {name} {done}/{total} 청크 읽는 중",
    "backup_delegate_offline": " · 위임 실패(오프라인): {devices}",
    "restore_done": "복원 완료: {ok}개 / 실패 {failed}개",
    # 즉시 백업 요청(announce)
    "ctx_announce": "지금 백업 요청",
    "announce_busy": "백업 요청 중...",
    "announce_done": "백업 요청 완료: {count}개 (데몬이 곧 처리)",
    "announce_no_daemon": "데몬이 실행 중이 아닙니다. 백업 요청을 보낼 수 없습니다.",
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
    "devices_title": "내 디바이스",
    "devices_busy": "디바이스 조회 중...",
    "online": "온라인",
    "offline": "오프라인",
    "this_device": "현재",
    # 스토리지 창
    "sources_title": "스토리지 소스",
    "src_add_dir": "디렉토리 추가",
    "src_add_loop": "루프백 추가",
    "src_remove": "제거",
    "close": "닫기",
    "src_pick_dir": "디렉토리 소스로 추가할 폴더",
    "src_loop_path": "루프백 이미지 경로",
    "src_loop_size_prompt": "크기(MB):",
    "src_remove_confirm": (
        "소스 '{id}'를 설정에서 제거할까요?\n물리 데이터는 삭제되지 않으나 해당 "
        "소스의 파일은 접근 불가가 되며, 실행 중인 daemon은 재시작해야 반영됩니다."
    ),
    "src_detach_confirm": (
        "소스 '{id}'를 분리할까요?\n그 소스의 파일을 남은 로컬 소스로 모두 이동한 "
        "뒤에야 분리됩니다(.img는 삭제되지 않음). daemon은 정지 상태를 권장합니다."
    ),
    "src_detach_busy": "분리 준비(파일 이동) 중...",
    "src_detach_done": "분리 완료: {moved}개 파일 이동",
    "src_detach_blocked": (
        "분리 보류: {unmoved}개 파일을 옮길 곳이 없습니다(로컬 용량 부족). "
        "용량 확보 후 다시 시도하세요."
    ),
    "src_remote_no_detach": (
        "리모트(다른 디바이스) 스토리지는 여기서 분리할 수 없습니다. "
        "해당 디바이스에서 관리하세요."
    ),
    "col_scope": "위치",
    "col_device": "디바이스",
    "mgmt_panel_title": "스토리지 · 디바이스",
    "col_src_name": "이름",
    "col_status": "상태",
    "col_capacity": "용량",
    "col_path": "경로",
    "scope_local": "로컬",
    "scope_remote": "리모트",
    "status_online": "온라인",
    "status_offline": "오프라인",
    "src_ready": "준비됨",
    "src_initializing": "초기화 중",
    "src_kind_loopback": "루프백",
    "src_kind_directory": "디렉토리",
    "src_init_busy": "스토리지 초기화 중...",
    "transfer_init_block": "스토리지 초기화 중입니다. 잠시 후 다시 시도하세요.",
    # 기기 등록 / 키 복원 (계정 비밀번호는 입력하지 않는다)
    "enroll": "기기 등록",
    "enroll_title": "기기 등록",
    "enroll_server": "서버 URL:",
    "enroll_code": "등록 코드 (웹 대시보드에서 발급, 예: 7KQ2-M9XD):",
    "enroll_keypw": "키 백업 암호 (기존 계정이면 기존 암호, 처음이면 새 암호 8자 이상):",
    "enroll_keypw2": "키 백업 암호 확인 (처음 등록할 때만 입력):",
    "enroll_busy": "기기 등록 중...",
    "enroll_ok": "기기 등록 완료: {device}",
    "enroll_key_failed": (
        "기기 등록은 완료됐지만 키 설정에 실패했습니다: {reason}. "
        "키 복원 창에서 키 백업 암호로 복원하세요."
    ),
    "enroll_server_update": (
        "서버 업데이트가 필요합니다(서버가 기기 등록을 지원하지 않습니다)."
    ),
    "restore_key": "키 복원...",
    "restore_key_title": "키 복원",
    "restore_key_pw": "키 백업 암호:",
    "restore_key_busy": "키 복원 중...",
    "restore_key_ok": "키 복원 완료({result}). 동기화를 다시 시작합니다.",
    "restore_key_replace": "로컬 키가 서버 백업과 다르면 교체 (기존 키는 .bak 파일로 보존)",
    "restore_key_replace_confirm": (
        "로컬 키 파일을 서버 백업의 키로 교체합니다. 기존 키는 같은 폴더에 "
        ".bak 파일로 보존됩니다. 계속할까요?"
    ),
    "state_enrollment_required": (
        "이 기기는 폐기되었거나 인증이 만료되어 온라인 기능을 멈췄습니다. "
        "웹 대시보드에서 재등록 코드를 받아 '기기 등록'을 다시 하세요."
    ),
    "state_key_missing": (
        "키 파일이 없어 동기화하지 않습니다. '파일 > 키 복원...' 으로 복원하세요."
    ),
    "state_key_mismatch": (
        "서버 데이터와 로컬 키가 맞지 않아 동기화를 중단했습니다(로컬 키는 그대로). "
        "복구: '파일 > 키 복원...' 에서 '로컬 키가 서버 백업과 다르면 교체'를 선택하세요."
    ),
    "state_sync_rejected": (
        "서버가 동기화 쓰기를 거부했습니다. 클라이언트와 서버 버전을 확인하세요."
    ),
    "logout_busy": "로그아웃 중...",
    "logout_ok": "로그아웃 완료",
    # 새 설정
    "nc_pick_dir": "설정/저장 폴더 선택 (비어 있는 폴더 권장)",
    "nc_server": "서버 URL (비우면 오프라인 전용):",
    "nc_device": "디바이스 이름:",
    "nc_busy": "설정 생성 중...",
    "nc_done": (
        "설정을 생성했습니다. '기기 등록'에서 웹에서 받은 등록 코드를 입력하세요."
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
    "tray_quit": "종료",
    "tray_minimised": "트레이로 최소화되었습니다.",
    "tray_hint": "창을 닫아도 종료되지 않고 트레이에서 계속 실행됩니다. "
                 "완전히 끄려면 트레이 아이콘에서 '종료'를 고르세요.",
    "tray_disabled_hint": "트레이 비활성(pystray 미설치): 창 닫기 = 종료. "
                          "설치: pip install -r requirements.txt",
}

_EN: dict[str, str] = {
    "app_title": "StardustFS",
    "ready": "Ready",
    "err": "Error",
    "need_config": "Select a config file first.",
    "select_config_hint": "Select a config file (New Config... or Open Config...).",
    "login_required": "Register this device to view your files.",
    "empty_folder": "This folder is empty.",
    "new_config": "New Config...",
    "choose_config": "Open Config...",
    "logout": "Sign Out",
    "form_ok": "OK",
    "form_cancel": "Cancel",
    "form_browse": "Browse",
    "form_required": "Please enter '{label}'.",
    "form_int": "'{label}' must be a number.",
    "form_min": "'{label}' must be at least {minimum}.",
    "pick_folder": "Choose Folder",
    "pick_here": "Choose",
    "banner_repeat": " ({count}×)",
    "daemon_unknown": "daemon: ?",
    "daemon_running_short": "daemon: running",
    "daemon_running": "daemon: running (pid={pid})",
    "daemon_stale": "daemon: stale (crashed?)",
    "daemon_stopped": "daemon: stopped",
    "daemon_start": "Start daemon",
    "daemon_stop": "Stop daemon",
    "daemon_starting": "Auto-starting daemon...",
    "daemon_restart": "Applying source change — reloading daemon...",
    "daemon_started": "daemon started (pid={pid})",
    "daemon_stop_req": "daemon stop requested",
    "daemon_start_busy": "Starting daemon...",
    "daemon_stop_busy": "Stopping daemon...",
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
    "tip_backup_now": "Replicate the selected files' chunks to other devices.",
    "tip_heal_now": "Top up chunks that have too few copies.",
    "tip_restore_now": "Rebuild the file from copies held by other devices.",
    "tip_ctx_announce": "Tell the daemon to back up now, without waiting for its "
                        "next cycle.",
    "tip_upload_cancel": "Cancel uploads that have not started yet.",
    "need_any": "Select at least one item.",
    "need_one": "Select exactly one item.",
    "need_one_file": "Select exactly one file.",
    "need_files": "Select at least one file.",
    "busy_browse": "Loading...",
    "cap": "Storage: {used} used / {total} total ({avail} free) · pending {pending}",
    "backup_summary": "Backup: done {replicated} · pending {pending} · none {none}",
    "storage_status": "Storage: {sources} sources · {used}/{total}",
    "device_status": "Devices: {online}/{total} online",
    "backup_busy": "Backing up...",
    "heal_busy": "Checking copies...",
    "restore_busy": "Restoring...",
    "backup_done": "Backed up: {ok} done / {pending} pending",
    "backup_delegated": " · delegated to {count} device(s)",
    "backup_progress": "Backing up: {name} {done}/{total} chunks",
    "backup_progress_reading": "Preparing backup: {name} reading {done}/{total} chunks",
    "backup_delegate_offline": " · delegation failed (offline): {devices}",
    "restore_done": "Restored: {ok} done / {failed} failed",
    # Immediate backup request (announce)
    "ctx_announce": "Back up now",
    "announce_busy": "Requesting backup...",
    "announce_done": "Backup requested: {count} file(s), the daemon will handle it shortly",
    "announce_no_daemon": "The daemon is not running, so the backup request could not be sent.",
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
    "devices_title": "My Devices",
    "devices_busy": "Loading devices...",
    "online": "online",
    "offline": "offline",
    "this_device": "this",
    "sources_title": "Storage Sources",
    "src_add_dir": "Add Directory",
    "src_add_loop": "Add Loopback",
    "src_remove": "Remove",
    "close": "Close",
    "src_pick_dir": "Folder to add as a directory source",
    "src_loop_path": "Loopback image path",
    "src_loop_size_prompt": "Size (MB):",
    "src_remove_confirm": (
        "Remove source '{id}' from the config?\nThe physical data is not deleted, "
        "but its files become inaccessible, and a running daemon must be restarted."
    ),
    "src_detach_confirm": (
        "Detach source '{id}'?\nAll its files are first moved to remaining local "
        "sources, then the source is detached (the .img is not deleted). Stopping "
        "the daemon first is recommended."
    ),
    "src_detach_busy": "Preparing detach (moving files)...",
    "src_detach_done": "Detached: {moved} files moved",
    "src_detach_blocked": (
        "Detach blocked: {unmoved} files have nowhere to move (insufficient local "
        "capacity). Free space and retry."
    ),
    "src_remote_no_detach": (
        "Remote (other device) storage cannot be detached here. "
        "Manage it on that device."
    ),
    "col_scope": "Location",
    "col_device": "Device",
    "mgmt_panel_title": "Storage · Devices",
    "col_src_name": "Name",
    "col_status": "Status",
    "col_capacity": "Capacity",
    "col_path": "Path",
    "scope_local": "Local",
    "scope_remote": "Remote",
    "status_online": "Online",
    "status_offline": "Offline",
    "src_ready": "Ready",
    "src_initializing": "Initialising",
    "src_kind_loopback": "Loopback",
    "src_kind_directory": "Directory",
    "src_init_busy": "Initialising storage...",
    "transfer_init_block": "Storage is initialising. Please try again shortly.",
    "enroll": "Register Device",
    "enroll_title": "Register Device",
    "enroll_server": "Server URL:",
    "enroll_code": "Enrolment code (from the web dashboard, e.g. 7KQ2-M9XD):",
    "enroll_keypw": (
        "Key backup password (existing account: your current one; "
        "first device: a new one, 8+ characters):"
    ),
    "enroll_keypw2": "Confirm key backup password (first registration only):",
    "enroll_busy": "Registering device...",
    "enroll_ok": "Device registered: {device}",
    "enroll_key_failed": (
        "The device is registered but key setup failed: {reason}. "
        "Restore the key with your key backup password."
    ),
    "enroll_server_update": (
        "The server needs updating (it does not support device registration)."
    ),
    "restore_key": "Restore Key...",
    "restore_key_title": "Restore Key",
    "restore_key_pw": "Key backup password:",
    "restore_key_busy": "Restoring key...",
    "restore_key_ok": "Key restored ({result}). Restarting sync.",
    "restore_key_replace": (
        "Replace the local key if it differs from the server backup "
        "(the old key is kept as a .bak file)"
    ),
    "restore_key_replace_confirm": (
        "This replaces the local key file with the key from the server backup. "
        "The old key is kept as a .bak file in the same folder. Continue?"
    ),
    "state_enrollment_required": (
        "This device was revoked or its sign-in expired, so online features are "
        "paused. Get a re-enrolment code from the web dashboard and register "
        "the device again."
    ),
    "state_key_missing": (
        "The key file is missing, so syncing is paused. "
        "Use File > Restore Key... to restore it."
    ),
    "state_key_mismatch": (
        "The server data does not match the local key, so syncing has stopped "
        "(the local key is unchanged). To recover, use File > Restore Key... "
        "and tick the option to replace the local key."
    ),
    "state_sync_rejected": (
        "The server rejected a sync write. Check the client and server versions."
    ),
    "logout_busy": "Signing out...",
    "logout_ok": "Signed out",
    "nc_pick_dir": "Choose a config/storage folder (an empty folder is recommended)",
    "nc_server": "Server URL (leave blank for offline-only):",
    "nc_device": "Device name:",
    "nc_busy": "Creating config...",
    "nc_done": (
        "Config created. Use Register Device and enter the enrolment code "
        "from the web dashboard."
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
    "tray_quit": "Quit",
    "tray_minimised": "Minimised to tray.",
    "tray_hint": "Closing the window does not quit — StardustFS keeps running in "
                 "the tray. Choose 'Quit' on the tray icon to stop it.",
    "tray_disabled_hint": "Tray disabled (pystray not installed): closing the window "
                          "quits. Install: pip install -r requirements.txt",
}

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
