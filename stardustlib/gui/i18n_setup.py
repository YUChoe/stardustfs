"""GUI 문구 — 기기 연결, 암호화 암호, 자동 시작, 오류 안내(i18n.py가 합친다).

사용자에게 daemon·config·CLI 명령 같은 내부 용어를 쓰지 않고, 오류에는 다음 행동을 적는다.
"""

from __future__ import annotations

KO: dict[str, str] = {
    # 기기 연결(등록 코드)
    "enroll": "이 PC 연결",
    "enroll_title": "이 PC를 StardustFS에 연결",
    "enroll_intro": (
        "웹 대시보드에서 '디바이스 추가'를 누르고, 표시된 등록 코드를 입력하세요. "
        "코드는 10분 동안 한 번만 쓸 수 있습니다."
    ),
    "enroll_code": "등록 코드 (예: 7KQ2-M9XD)",
    "enroll_server": "서버 주소",
    "enroll_base": "StardustFS 데이터 폴더",
    "enroll_note_base": (
        "데이터 폴더에는 암호화된 조각과 이 PC의 설정이 저장됩니다. 파일을 넣어 두는 "
        "동기화 폴더가 아니며, 파일은 앱의 업로드로 추가합니다."
    ),
    "enroll_busy": "등록 코드 확인 중...",
    "enroll_server_update": (
        "서버 업데이트가 필요합니다(서버가 기기 등록을 지원하지 않습니다)."
    ),
    "form_advanced": "고급",
    # 암호화 암호
    "key_checking": "암호화 키 상태 확인 중...",
    "key_create_title": "암호화 암호 만들기",
    "key_create_intro": (
        "{device}이(가) 등록되었습니다. 파일을 암호화할 암호를 만드세요. 다른 기기를 "
        "추가할 때 필요합니다. 이 암호는 서버에 저장되지 않으므로 잃어버리면 찾아 드릴 수 "
        "없습니다. 웹 로그인 암호와 다르게 정하세요."
    ),
    "key_new": "새 암호화 암호 (8자 이상)",
    "key_new2": "새 암호화 암호 확인",
    "key_too_short": "암호는 8자 이상이어야 합니다.",
    "key_differ": "두 암호가 다릅니다. 다시 확인하세요.",
    "key_restore_title": "암호화 암호 입력",
    "key_restore_intro": (
        "{device}이(가) 등록되었습니다. 첫 기기에서 만든 암호화 암호를 입력하세요. "
        "웹 로그인 암호가 아닙니다."
    ),
    "this_pc": "이 PC",
    "key_save": "암호 만들기",
    "key_busy": "암호화 키 설정 중...",
    "key_already_exists": (
        "이 계정에는 이미 암호화 암호가 있습니다. 첫 기기에서 만든 암호를 입력하세요."
    ),
    "key_first_pc_title": "기존 PC에서 먼저 암호를 정하세요",
    "key_first_pc_intro": (
        "이 계정에는 이미 파일이 있지만 암호화 암호가 아직 없습니다. 파일이 열리는 기존 "
        "PC에서 '파일 > 암호화 암호 변경...'을 열어 현재 암호는 비워 두고 새 암호를 "
        "정하세요. 그다음 이 PC에서 다시 확인을 누르고 그 암호를 입력하세요."
    ),
    "key_first_pc_retry": "다시 확인",
    "key_firewall_note": (
        "다음 단계에서 Windows가 네트워크 접근 허용을 물을 수 있습니다. 같은 네트워크의 "
        "기기끼리 바로 주고받을 때 쓰이며, 허용하지 않으면 다른 경로로 전송하므로 "
        "느려질 수 있습니다."
    ),
    "setup_done_first": "연결되었습니다. 업로드를 눌러 첫 파일을 추가하세요.",
    "setup_done_next": (
        "연결되었습니다. 다른 기기의 파일이 잠시 뒤 목록에 나타납니다."
    ),
    "setup_key_hint": (
        "이 PC는 등록되었지만 암호화 암호를 아직 입력하지 않았습니다.\n"
        "'파일 > 암호화 키 설정...'에서 이어서 진행하세요."
    ),
    # 키 복원 / 암호 변경
    "restore_key": "암호화 키 설정...",
    "restore_key_title": "암호화 키 복원",
    "restore_key_pw": "암호화 암호",
    "restore_key_ok_btn": "복원",
    "restore_key_busy": "암호화 키 복원 중...",
    "restore_key_ok": "암호화 키를 설정했습니다. 동기화를 다시 시작합니다.",
    "restore_key_replace": "이 PC의 키가 다르면 교체 (기존 키는 .bak 파일로 보존)",
    "restore_key_replace_confirm": (
        "이 PC의 키를 서버에 백업된 키로 교체합니다. 기존 키는 같은 폴더에 .bak 파일로 "
        "보존되며, 기존 키로 암호화한 이 PC의 파일은 그 파일이 있어야 열 수 있습니다. "
        "계속할까요?"
    ),
    "change_pw": "암호화 암호 변경...",
    "change_pw_title": "암호화 암호 변경",
    "change_pw_intro": (
        "다른 기기를 추가할 때 입력하는 암호를 바꿉니다. 파일과 이미 연결된 기기에는 "
        "영향이 없습니다."
    ),
    "change_pw_old": "현재 암호 (잊었으면 비워 두세요)",
    "change_pw_forgot_confirm": (
        "현재 암호 없이 새 암호로 바꿀까요? 이 PC에 남아 있는 키로 백업을 다시 만들며, "
        "이전 암호는 더 이상 쓸 수 없습니다."
    ),
    "change_pw_busy": "암호 변경 중...",
    "change_pw_ok": "암호화 암호를 바꿨습니다. 다음 기기부터 새 암호를 입력하세요.",
    # 자동 시작 / 로그아웃
    "autostart": "Windows 시작 시 실행",
    "autostart_on": "자동 시작을 켰습니다.",
    "autostart_off": "자동 시작을 껐습니다.",
    "logout": "연결 해제",
    "logout_confirm": (
        "이 PC의 등록을 해제할까요? 동기화가 멈추고, 다시 쓰려면 웹에서 새 등록 코드를 "
        "받아야 합니다. 이 PC에 저장된 데이터와 키는 지우지 않습니다."
    ),
    "logout_busy": "연결 해제 중...",
    "logout_ok": "이 PC의 연결을 해제했습니다.",
    # 상태 배너
    "state_enrollment_required": (
        "이 PC의 연결이 해제되었거나 만료되어 동기화를 멈췄습니다. 웹 대시보드에서 이 "
        "디바이스의 재등록 코드를 받아 '이 PC 연결'을 다시 하세요."
    ),
    "state_key_missing": (
        "암호화 키가 없어 동기화하지 않습니다. '파일 > 암호화 키 설정...'에서 암호를 "
        "입력하세요."
    ),
    "state_key_mismatch": (
        "서버의 데이터와 이 PC의 키가 맞지 않아 동기화를 멈췄습니다(이 PC의 키는 그대로"
        "입니다). '파일 > 암호화 키 설정...'에서 '이 PC의 키가 다르면 교체'를 선택하세요."
    ),
    "state_sync_rejected": (
        "서버가 변경 내용을 받지 않았습니다. 앱을 최신 버전으로 바꾼 뒤에도 계속되면 "
        "서버 관리자에게 알리세요."
    ),
    # 오류
    "err_code": "코드가 맞지 않거나 만료되었습니다. 웹에서 새 코드를 받으세요.",
    "err_rate": "시도가 너무 많습니다. 1분 뒤 다시 시도하세요.",
    "err_network": (
        "서버에 연결할 수 없습니다. 인터넷 연결과 서버 주소를 확인하세요."
    ),
    "err_server": "서버가 요청을 처리하지 못했습니다. 잠시 뒤 다시 시도하세요. ({msg})",
    "err_server_url": (
        "서버 주소가 올바르지 않습니다. https://example.com 형식으로 입력하세요."
    ),
    "err_password": "암호가 맞지 않습니다. 등록은 유지되니 다시 입력하세요.",
    "err_no_backup": (
        "이 계정에는 아직 암호화 암호가 없습니다. '파일 > 암호화 키 설정...'에서 새로 "
        "만드세요."
    ),
    "err_key_conflict": (
        "이 PC에 이 계정과 맞지 않는 키가 있습니다. 키는 바꾸지 않았습니다. 계정의 키를 "
        "쓰려면 '이 PC의 키가 다르면 교체'를 선택하고 다시 시도하세요."
    ),
    "err_key_mismatch": (
        "이 PC의 키가 서버의 데이터와 맞지 않아 암호를 바꾸지 않았습니다. 파일이 정상으로 "
        "보이는 다른 기기에서 시도하세요."
    ),
    "err_key_unverified": (
        "서버에 비교할 파일이 아직 없어 이 PC의 키가 맞는지 확인할 수 없습니다. 암호는 "
        "바꾸지 않았습니다. 현재 암호를 입력해 다시 시도하세요."
    ),
    "err_config_exists": (
        "이 폴더에는 이미 StardustFS 설정이 있어 덮어쓰지 않았습니다. '파일 > 기존 설정 "
        "열기...'로 열거나 다른 폴더를 고르세요."
    ),
    "err_core": (
        "이 PC의 저장 공간을 열지 못했습니다. 데이터 폴더가 있는지 확인하세요. ({msg})"
    ),
    "err_no_space": (
        "저장할 공간이 부족합니다. 이 PC의 공간을 비우거나 저장 공간을 추가하세요."
    ),
    "err_holder_offline": (
        "이 파일은 {device}에 있습니다. {device}을(를) 켠 뒤 다시 시도하세요."
    ),
    "unknown_device": "다른 기기",
}

EN: dict[str, str] = {
    "enroll": "Connect This PC",
    "enroll_title": "Connect this PC to StardustFS",
    "enroll_intro": (
        "On the web dashboard, choose Add Device and enter the code shown there. "
        "Each code works once, within 10 minutes."
    ),
    "enroll_code": "Enrolment code (e.g. 7KQ2-M9XD)",
    "enroll_server": "Server address",
    "enroll_base": "StardustFS data folder",
    "enroll_note_base": (
        "The data folder holds encrypted pieces and this PC's settings. It is not a "
        "sync folder; add files with Upload in the app."
    ),
    "enroll_busy": "Checking the code...",
    "enroll_server_update": (
        "The server needs updating (it does not support device enrolment)."
    ),
    "form_advanced": "Advanced",
    "key_checking": "Checking the encryption key...",
    "key_create_title": "Create an encryption password",
    "key_create_intro": (
        "{device} is registered. Create a password to encrypt your files. You will need "
        "it to add another device. It is not stored on the server, so it cannot be "
        "recovered if you lose it. Use a different password from your web sign-in."
    ),
    "key_new": "New encryption password (8+ characters)",
    "key_new2": "Confirm new encryption password",
    "key_too_short": "The password must be at least 8 characters.",
    "key_differ": "The two passwords do not match. Please check them.",
    "key_restore_title": "Enter your encryption password",
    "key_restore_intro": (
        "{device} is registered. Enter the encryption password you created on your "
        "first device. This is not your web sign-in password."
    ),
    "this_pc": "This PC",
    "key_save": "Create Password",
    "key_busy": "Setting up the encryption key...",
    "key_already_exists": (
        "This account already has an encryption password. Enter the one you created on "
        "your first device."
    ),
    "key_first_pc_title": "Set a password on your existing PC first",
    "key_first_pc_intro": (
        "This account already has files but no encryption password yet. On the PC where "
        "your files open, choose File > Change Encryption Password..., leave the current "
        "password blank and set a new one. Then choose Check Again here and enter that "
        "password."
    ),
    "key_first_pc_retry": "Check Again",
    "key_firewall_note": (
        "Next, Windows may ask whether to allow network access. It is used for direct "
        "transfers between devices on the same network. If you do not allow it, files "
        "take another route and transfers may be slower."
    ),
    "setup_done_first": "Connected. Choose Upload to add your first file.",
    "setup_done_next": (
        "Connected. Files from your other devices will appear in the list shortly."
    ),
    "setup_key_hint": (
        "This PC is registered, but the encryption password has not been entered yet.\n"
        "Continue from File > Set Up Encryption Key..."
    ),
    "restore_key": "Set Up Encryption Key...",
    "restore_key_title": "Restore encryption key",
    "restore_key_pw": "Encryption password",
    "restore_key_ok_btn": "Restore",
    "restore_key_busy": "Restoring the encryption key...",
    "restore_key_ok": "The encryption key is set. Restarting sync.",
    "restore_key_replace": (
        "Replace this PC's key if it differs (the old key is kept as a .bak file)"
    ),
    "restore_key_replace_confirm": (
        "This replaces this PC's key with the one backed up on the server. The old key "
        "is kept as a .bak file in the same folder, and files on this PC encrypted with "
        "it can only be opened with that file. Continue?"
    ),
    "change_pw": "Change Encryption Password...",
    "change_pw_title": "Change encryption password",
    "change_pw_intro": (
        "Changes the password you enter when adding a device. Your files and connected "
        "devices are not affected."
    ),
    "change_pw_old": "Current password (leave blank if you have forgotten it)",
    "change_pw_forgot_confirm": (
        "Set a new password without the current one? The backup is recreated from the "
        "key on this PC, and the old password will stop working."
    ),
    "change_pw_busy": "Changing the password...",
    "change_pw_ok": (
        "The encryption password has been changed. Use the new one for your next device."
    ),
    "autostart": "Run when Windows starts",
    "autostart_on": "Automatic start is on.",
    "autostart_off": "Automatic start is off.",
    "logout": "Disconnect",
    "logout_confirm": (
        "Disconnect this PC? Syncing stops, and you will need a new enrolment code from "
        "the web to use it again. Data and keys stored on this PC are not deleted."
    ),
    "logout_busy": "Disconnecting...",
    "logout_ok": "This PC has been disconnected.",
    "state_enrollment_required": (
        "This PC was disconnected or its registration expired, so syncing has stopped. "
        "Get a re-enrolment code for this device from the web dashboard, then choose "
        "Connect This PC again."
    ),
    "state_key_missing": (
        "There is no encryption key, so syncing is paused. Choose File > Set Up "
        "Encryption Key... and enter your password."
    ),
    "state_key_mismatch": (
        "The server's data does not match this PC's key, so syncing has stopped (this "
        "PC's key is unchanged). In File > Set Up Encryption Key..., tick 'Replace this "
        "PC's key if it differs'."
    ),
    "state_sync_rejected": (
        "The server did not accept the changes. If this continues after updating the "
        "app, contact the server administrator."
    ),
    "err_code": "The code is wrong or has expired. Get a new code from the web.",
    "err_rate": "Too many attempts. Try again in a minute.",
    "err_network": (
        "Cannot reach the server. Check your internet connection and the server address."
    ),
    "err_server": "The server could not handle the request. Try again shortly. ({msg})",
    "err_server_url": (
        "The server address is not valid. Use the form https://example.com."
    ),
    "err_password": (
        "The password is not correct. This PC stays registered, so please try again."
    ),
    "err_no_backup": (
        "This account has no encryption password yet. Create one from File > Set Up "
        "Encryption Key..."
    ),
    "err_key_conflict": (
        "This PC has a key that does not match this account. It has not been changed. To "
        "use the account's key, tick 'Replace this PC's key if it differs' and try again."
    ),
    "err_key_mismatch": (
        "This PC's key does not match the server's data, so the password was not "
        "changed. Try from another device where your files open normally."
    ),
    "err_key_unverified": (
        "The server has no files to compare yet, so this PC's key could not be checked. "
        "The password was not changed. Enter the current password and try again."
    ),
    "err_config_exists": (
        "This folder already has StardustFS settings, so nothing was overwritten. Open "
        "them with File > Open Existing Settings... or choose another folder."
    ),
    "err_core": (
        "Could not open the storage on this PC. Check that the data folder exists. ({msg})"
    ),
    "err_no_space": (
        "There is not enough space. Free up space on this PC or add storage."
    ),
    "err_holder_offline": (
        "This file is on {device}. Turn on {device} and try again."
    ),
    "unknown_device": "another device",
}
