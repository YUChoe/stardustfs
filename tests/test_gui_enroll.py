"""GUI 기기 등록/키 복원: 백엔드 동작(Tk 비의존)과 접근성(Tk 위젯) 테스트.

백엔드는 ``tests/key_mock.py`` 의 로컬 mock 서버를 쓴다(운영 서버 접속 없음).
"""

from __future__ import annotations

import asyncio
import os

import pytest
import pytest_asyncio

from stardustlib import client_state
from stardustlib.credential_store import CredentialStore
from stardustlib.exceptions import (
    EnrollmentRequiredError,
    KeyBackupError,
    ServerUpdateRequiredError,
)
from stardustlib.gui import actions
from stardustlib.key_backup_engine import KeyBackupEngine
from tests.key_mock import MockKeyServer

PASSWORD = "gui-backup-password"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


@pytest_asyncio.fixture
async def server():
    s = MockKeyServer()
    await s.start()
    yield s
    await s.stop()


def _cfg(tmp_path, server) -> str:
    return actions.create_config(str(tmp_path / "base"), server.url, "gui-pc")


def _enroll_with(cfg, code, server_url, password, confirm=None):
    """코드 교환 뒤 화면과 같은 규칙으로 키 단계를 진행한다(백업 있으면 복원)."""
    result = actions.enroll_code(cfg, code, server_url)
    if result["backup_exists"]:
        result["key_status"] = actions.restore_key(cfg, password)
    else:
        result["key_status"] = actions.create_key(cfg, password)
    return result


# --- 백엔드(act_setup) ---


@pytest.mark.asyncio
async def test_enroll_first_device_creates_key_backup(tmp_path, server):
    cfg = _cfg(tmp_path, server)
    assert actions.setup_state(cfg) == "enroll"
    server.codes["GGGG8888"] = "dev-g"
    result = await asyncio.to_thread(actions.enroll_code, cfg, "GGGG-8888", None)
    assert result["device_id"] == "dev-g" and result["backup_exists"] is False
    assert server.blob is None  # 코드만으로는 서버에 키를 올리지 않는다
    assert actions.setup_state(cfg) == "key"  # 여기서 앱을 닫아도 이어서 진행한다
    assert actions.is_logged_in(cfg) is True
    assert actions.account_label(cfg) == "pc-1"  # 서버가 돌려준 기기 이름

    assert await asyncio.to_thread(actions.create_key, cfg, PASSWORD) == "created"
    assert (tmp_path / "base" / "master.key").stat().st_size == 32
    assert server.blob is not None
    assert actions.setup_state(cfg) == "ready"


@pytest.mark.asyncio
async def test_short_new_password_rejected_and_can_be_retried(tmp_path, server):
    cfg = _cfg(tmp_path, server)
    server.codes["JJJJ1111"] = "dev-j"
    await asyncio.to_thread(actions.enroll_code, cfg, "JJJJ-1111", None)
    with pytest.raises(KeyBackupError):
        await asyncio.to_thread(actions.create_key, cfg, "short")
    assert server.blob is None and actions.setup_state(cfg) == "key"
    assert await asyncio.to_thread(actions.create_key, cfg, PASSWORD) == "created"


@pytest.mark.asyncio
async def test_create_key_refuses_when_another_device_already_did(tmp_path, server):
    """그 사이 다른 기기가 암호를 만들었으면 덮어쓰지 않고 기존 암호를 받게 한다."""
    cfg = _cfg(tmp_path, server)
    server.codes["JJJJ1112"] = "dev-j"
    await asyncio.to_thread(actions.enroll_code, cfg, "JJJJ-1112", None)
    server.seed(KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD))
    blob = server.blob
    with pytest.raises(KeyBackupError) as e:
        await asyncio.to_thread(actions.create_key, cfg, "another-password")
    assert e.value.code == "backup_exists" and server.blob == blob
    assert not (tmp_path / "base" / "master.key").exists()


@pytest.mark.asyncio
async def test_enroll_existing_account_restores_with_existing_password(tmp_path, server):
    key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(key, PASSWORD))
    server.codes["KKKK2222"] = "dev-k"
    cfg = _cfg(tmp_path, server)
    result = await asyncio.to_thread(actions.enroll_code, cfg, "KKKK-2222", None)
    assert result["backup_exists"] is True
    assert await asyncio.to_thread(actions.restore_key, cfg, PASSWORD) == "restored"
    assert (tmp_path / "base" / "master.key").read_bytes() == key


@pytest.mark.asyncio
async def test_enroll_wrong_password_then_restore_key_action(tmp_path, server):
    """암호가 틀려도 등록은 남고, 암호만 다시 넣어 복구할 수 있다."""
    key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(key, PASSWORD))
    server.codes["LLLL3333"] = "dev-l"
    cfg = _cfg(tmp_path, server)
    db = str(tmp_path / "base" / "metadata.db")

    await asyncio.to_thread(actions.enroll_code, cfg, "LLLL-3333", None)
    client_state.set_state(db, client_state.KEY, "missing", "key_file not found")
    assert "key_missing" in actions.client_problems(cfg)

    with pytest.raises(KeyBackupError) as e:
        await asyncio.to_thread(actions.restore_key, cfg, "still-wrong-1")
    assert e.value.code == "wrong_password"
    assert not (tmp_path / "base" / "master.key").exists()
    assert actions.setup_state(cfg) == "key"

    out = await asyncio.to_thread(actions.restore_key, cfg, PASSWORD)
    assert out == "restored"
    assert (tmp_path / "base" / "master.key").read_bytes() == key
    assert "key_missing" not in actions.client_problems(cfg)  # 상태 해제


@pytest.mark.asyncio
async def test_restore_key_requires_enrolled_device(tmp_path, server):
    cfg = _cfg(tmp_path, server)
    with pytest.raises(EnrollmentRequiredError, match="등록"):
        await asyncio.to_thread(actions.restore_key, cfg, PASSWORD)


@pytest.mark.asyncio
async def test_enroll_invalid_code_raises_and_registers_nothing(tmp_path, server):
    from stardustlib.exceptions import EnrollmentError

    cfg = _cfg(tmp_path, server)
    with pytest.raises(EnrollmentError):
        await asyncio.to_thread(actions.enroll_code, cfg, "NOPE-0000", None)
    assert not CredentialStore(str(tmp_path / "base" / "metadata.db")).exists()


@pytest.mark.asyncio
async def test_enroll_server_url_override_is_saved_to_config(tmp_path, server):
    import json

    cfg = actions.create_config(str(tmp_path / "off"), None, "gui-pc")
    server.codes["MMMM4444"] = "dev-m"
    await asyncio.to_thread(actions.enroll_code, cfg, "MMMM-4444", server.url)
    with open(cfg, encoding="utf-8") as f:
        assert json.load(f)["server"]["url"] == server.url


@pytest.mark.asyncio
async def test_connect_new_creates_config_and_cleans_up_on_failure(tmp_path, server):
    from stardustlib.exceptions import EnrollmentError

    base = tmp_path / "fresh"
    with pytest.raises(EnrollmentError):
        await asyncio.to_thread(
            actions.connect_new, str(base), server.url, "NOPE-0000", "pc")
    assert not (base / "config.json").exists()  # 같은 폴더로 다시 시도할 수 있다

    server.codes["NNNN5555"] = "dev-n"
    result = await asyncio.to_thread(
        actions.connect_new, str(base), server.url, "NNNN-5555", "pc")
    assert result["config_path"] == str(base / "config.json")
    assert actions.setup_state(result["config_path"]) == "key"


@pytest.mark.asyncio
async def test_change_password_with_the_current_one(tmp_path, server):
    """암호를 바꿔도 키는 그대로이고, 새 암호로만 복원된다."""
    cfg = _cfg(tmp_path, server)
    server.codes["CCCC7777"] = "dev-c"
    await asyncio.to_thread(_enroll_with, cfg, "CCCC-7777", None, PASSWORD)
    key = (tmp_path / "base" / "master.key").read_bytes()

    with pytest.raises(KeyBackupError) as e:
        await asyncio.to_thread(
            actions.change_password, cfg, "not-the-password", "second-password")
    assert e.value.code == "wrong_password"

    await asyncio.to_thread(actions.change_password, cfg, PASSWORD, "second-password")
    with pytest.raises(KeyBackupError):
        await asyncio.to_thread(actions.restore_key, cfg, PASSWORD)
    await asyncio.to_thread(actions.restore_key, cfg, "second-password")
    assert (tmp_path / "base" / "master.key").read_bytes() == key


# --- GUI 위젯(접근성) ---

tk = pytest.importorskip("tkinter")


@pytest.fixture()
def app(gui_app, tmp_path, monkeypatch):
    """세션 공용 창을 쓰되, 설정이 있는 상태로 만들고 워커를 동기화한다."""
    cfg = actions.create_config(str(tmp_path / "gui"), "http://127.0.0.1:1", "gui-pc")
    gui_app.config_path = cfg
    monkeypatch.setattr(
        gui_app.worker, "submit", lambda fn, cb: cb(*_run(fn))
    )
    yield gui_app
    for child in list(gui_app.root.winfo_children()):
        if isinstance(child, tk.Toplevel):
            child.destroy()
    gui_app._clear_banner()
    gui_app.config_path = None
    gui_app._shown_problems = ()


def _run(fn):
    try:
        return True, fn()
    except Exception as e:  # noqa: BLE001
        return False, e


@pytest.fixture()
def capture_dialog(monkeypatch):
    """session 모듈이 만드는 FormDialog 를 붙잡는다."""
    from stardustlib.gui import session
    from stardustlib.gui.widgets import form_dialog

    made: list = []

    def factory(*a, **k):
        dlg = form_dialog.FormDialog(*a, **k)
        made.append(dlg)
        return dlg

    monkeypatch.setattr(session, "FormDialog", factory)
    return made


def _entries(dlg):
    return [w for w in _walk(dlg.win) if w.winfo_class() == "TEntry"]


def _walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk(child)


def _labels(dlg):
    return [w.cget("text") for w in _walk(dlg.win) if w.winfo_class() == "TLabel"]


def _exchanged(app, backup_exists=False, local_key=False, has_data=False):
    return {"config_path": app.config_path, "device_id": "dev-ui",
            "device_name": "집-PC", "backup_exists": backup_exists,
            "has_data": has_data, "local_key": local_key}


def _submit_code(app, dlg, monkeypatch, **kw):
    monkeypatch.setattr(actions, "enroll_code", lambda *a: _exchanged(app, **kw))
    dlg._vars["code"].set("7KQ2-M9XD")
    dlg._on_ok()


def test_enroll_dialog_labels_masking_and_keyboard(app, capture_dialog):
    app._enroll()
    dlg = capture_dialog[-1]
    labels = _labels(dlg)
    t = app.t
    for key in ("enroll_server", "enroll_code", "enroll_intro"):
        assert t[key] in labels, f"라벨 누락: {key}"  # 모든 입력에 텍스트 라벨

    entries = _entries(dlg)
    assert [e.cget("show") for e in entries] == ["", ""]  # 이 단계에는 암호가 없다
    dlg.win.update()
    assert [e.winfo_ismapped() for e in entries] == [1, 0]  # 서버 주소는 '고급'에 접힘
    # 키보드: Enter 제출 / Escape 닫기가 바인딩되어 있다
    assert dlg.win.bind("<Return>") and dlg.win.bind("<Escape>")
    # 확인/취소 버튼에 텍스트가 있다(아이콘 전용 아님)
    assert dlg.ok_btn.cget("text") == t["enroll"]
    assert dlg.cancel_btn.cget("text") == t["form_cancel"]


def test_enroll_dialog_requires_code(app, capture_dialog, monkeypatch):
    called = []
    monkeypatch.setattr(actions, "enroll_code", lambda *a: called.append(a) or {})
    app._enroll()
    dlg = capture_dialog[-1]
    dlg._on_ok()  # 코드가 비어 있음
    assert called == []
    assert app.t["enroll_code"] in dlg.error_label.cget("text")
    assert dlg.win.winfo_exists()  # 오류 때문에 창이 닫히지 않는다


def test_first_device_is_asked_to_create_a_password(app, capture_dialog, monkeypatch):
    seen = []
    monkeypatch.setattr(actions, "create_key", lambda cfg, pw: seen.append(pw) or "created")
    app._enroll()
    first = capture_dialog[-1]
    _submit_code(app, first, monkeypatch)
    assert not first.win.winfo_exists() and len(capture_dialog) == 2
    dlg = capture_dialog[-1]
    assert dlg.win.title() == app.t["key_create_title"]
    assert any("집-PC" in x for x in _labels(dlg))  # 어떤 기기로 등록됐는지 알린다
    assert [e.cget("show") for e in _entries(dlg)] == ["*", "*"]

    dlg._vars["key_pw"].set("short")
    dlg._vars["key_pw2"].set("short")
    dlg._on_ok()
    assert dlg.error_label.cget("text") == app.t["key_too_short"]
    dlg._vars["key_pw"].set("pw-for-backup")
    dlg._vars["key_pw2"].set("pw-for-backuq")
    dlg._on_ok()
    assert dlg.error_label.cget("text") == app.t["key_differ"]
    assert seen == [] and dlg.win.winfo_exists()

    dlg._vars["key_pw2"].set("pw-for-backup")
    dlg._on_ok()
    assert seen == ["pw-for-backup"] and not dlg.win.winfo_exists()
    assert app._banner_message == app.t["setup_done_first"]


def test_second_device_is_asked_for_the_existing_password(app, capture_dialog, monkeypatch):
    app._enroll()
    _submit_code(app, capture_dialog[-1], monkeypatch, backup_exists=True)
    dlg = capture_dialog[-1]
    assert dlg.win.title() == app.t["key_restore_title"]
    assert len(_entries(dlg)) == 1  # 새 암호로 오해할 '확인' 칸이 없다


def test_wrong_password_stays_in_the_same_dialog(app, capture_dialog, monkeypatch):
    def restore(_cfg, pw, _rep=False):
        if pw != "right-password":
            raise KeyBackupError("bad", code="wrong_password")
        return "restored"

    monkeypatch.setattr(actions, "restore_key", restore)
    app._enroll()
    _submit_code(app, capture_dialog[-1], monkeypatch, backup_exists=True)
    dlg = capture_dialog[-1]
    dlg._vars["key_pw"].set("wrong-password")
    dlg._on_ok()
    assert dlg.error_label.cget("text") == app.t["err_password"]
    assert "disabled" not in dlg.ok_btn.state()
    dlg._vars["key_pw"].set("right-password")
    dlg._on_ok()
    assert not dlg.win.winfo_exists() and len(capture_dialog) == 2
    assert app._banner_message == app.t["setup_done_next"]


def test_enroll_server_too_old_shows_update_message_and_keeps_input(
    app, capture_dialog, monkeypatch
):
    def old_server(*_a):
        raise ServerUpdateRequiredError("404")

    monkeypatch.setattr(actions, "enroll_code", old_server)
    app._enroll()
    dlg = capture_dialog[-1]
    dlg._vars["code"].set("7KQ2-M9XD")
    dlg._on_ok()
    assert dlg.error_label.cget("text") == app.t["enroll_server_update"]
    assert dlg._vars["code"].get() == "7KQ2-M9XD"  # 입력 보존
    assert "disabled" not in dlg.ok_btn.state()  # 다시 시도 가능


def test_result_is_shown_when_the_dialog_was_closed(app, capture_dialog, monkeypatch):
    """처리 중 창을 닫아도 실패를 알 수 있어야 한다."""
    app._enroll()
    dlg = capture_dialog[-1]
    banners = []
    monkeypatch.setattr(app, "_show_banner", lambda m, **_k: banners.append(m))

    def fail_after_close(*_a):
        dlg.close()  # 요청을 처리하는 사이 사용자가 창을 닫는다
        raise KeyBackupError("x", code="network")

    monkeypatch.setattr(actions, "enroll_code", fail_after_close)
    dlg._vars["code"].set("7KQ2-M9XD")
    dlg._on_ok()
    assert banners == [app.t["err_network"]]


def test_account_with_files_but_no_backup_is_sent_to_the_first_pc(
        app, capture_dialog, monkeypatch):
    app._enroll()
    _submit_code(app, capture_dialog[-1], monkeypatch, has_data=True)
    assert app.t["key_first_pc_intro"] in _labels(capture_dialog[-1])
    # 기존 PC에서 암호를 정한 뒤 '다시 확인'을 누르면 암호 입력으로 이어진다
    monkeypatch.setattr(actions, "key_status", lambda _cfg: {
        "backup_exists": True, "has_data": True, "local_key": False})
    capture_dialog[-1]._on_ok()
    assert app.t["restore_key_pw"] in _labels(capture_dialog[-1])


def test_password_step_resumes_after_closing_the_app(app, capture_dialog, monkeypatch):
    """코드만 쓰고 앱을 닫았어도 다음 실행에서 암호 단계가 이어서 열린다."""
    monkeypatch.setattr(actions, "setup_state", lambda _cfg: "key")
    monkeypatch.setattr(
        actions, "key_status", lambda _cfg: {"backup_exists": True, "local_key": False})
    app.resume_setup()
    assert [d.win.title() for d in capture_dialog] == [app.t["key_restore_title"]]


def test_no_core_work_before_the_key_is_ready(app, monkeypatch):
    """등록·키 전에는 패널 갱신과 daemon 시작이 코어를 열지 않는다."""
    def forbidden(*_a, **_k):
        raise AssertionError("준비되기 전에 호출됨")

    for name in ("storage_and_devices", "daemon_start", "browse"):
        monkeypatch.setattr(actions, name, forbidden)
    app._refresh_mgmt()
    app._ensure_daemon()
    app.refresh()
    assert app._empty_label.cget("text") == app.t["login_required"]
    monkeypatch.setattr(actions, "setup_state", lambda _cfg: "key")
    app._refresh_mgmt()
    app._ensure_daemon()
    app.refresh()
    assert app._empty_label.cget("text") == app.t["setup_key_hint"]


def test_restore_key_dialog_calls_backend(app, capture_dialog, monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "restore_key", lambda cfg, pw, rep=False: calls.append(pw) or "restored")
    app._restore_key()
    dlg = capture_dialog[-1]
    dlg._vars["key_pw"].set("my-backup-pw")
    dlg._on_ok()
    assert calls == ["my-backup-pw"]
    assert not dlg.win.winfo_exists()


def test_problem_banners_state_actions_in_words_and_do_not_stack(app, tmp_path):
    """조치가 필요한 상태는 색이 아니라 문구로 안내하고, 같은 상태는 쌓지 않는다."""
    db = str(tmp_path / "gui" / "metadata.db")
    client_state.set_state(db, client_state.ENROLLMENT, "required", "device_revoked")
    app._show_client_problems()
    assert app._banner_message == app.t["state_enrollment_required"]
    assert app._banner_count == 1
    app._show_client_problems()  # 같은 상태 → 횟수가 늘지 않는다
    assert app._banner_count == 1

    client_state.set_state(db, client_state.KEY, "mismatch", "x")
    app._show_client_problems()
    assert app._banner_message == app.t["state_key_mismatch"]
    assert app.t["restore_key_replace"].split(" (")[0] in app.t["state_key_mismatch"]


def test_account_button_switches_between_enroll_and_logout(app, monkeypatch):
    monkeypatch.setattr(app, "_logged_in", lambda: False)
    app._refresh_login_state()
    assert app.account_btn.cget("text") == app.t["enroll"]
    monkeypatch.setattr(app, "_logged_in", lambda: True)
    app._refresh_login_state()
    assert app.account_btn.cget("text") == app.t["logout"]


def test_all_new_texts_exist_in_both_languages_and_use_british_spelling():
    from stardustlib.gui.i18n import TRANSLATIONS

    keys = [
        "enroll", "enroll_title", "enroll_server", "enroll_code", "enroll_intro",
        "enroll_busy", "key_create_title", "key_create_intro", "key_restore_title",
        "key_restore_intro", "key_too_short", "key_differ", "setup_done_first",
        "setup_done_next", "setup_key_hint", "change_pw", "autostart", "err_code",
        "enroll_server_update", "restore_key", "restore_key_title", "restore_key_pw",
        "restore_key_busy", "restore_key_ok", "state_enrollment_required",
        "state_key_missing", "state_key_mismatch", "state_sync_rejected",
    ]
    for lang in ("ko", "en"):
        for key in keys:
            assert TRANSLATIONS[lang].get(key), f"{lang}.{key}"
    en = " ".join(TRANSLATIONS["en"][k] for k in keys)
    assert "Enrolment" in en and "re-enrolment" in en  # -ment 영국식 철자
    for american in ("Enrollment", "enrollment", "color", "synchroniz"):
        assert american not in en
