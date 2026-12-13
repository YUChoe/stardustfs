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
from stardustlib.exceptions import KeyBackupError, ServerUpdateRequiredError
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


# --- 백엔드(act_auth) ---


@pytest.mark.asyncio
async def test_enroll_first_device_needs_confirmed_new_password(tmp_path, server):
    cfg = _cfg(tmp_path, server)
    server.codes["GGGG8888"] = "dev-g"
    result = await asyncio.to_thread(
        actions.enroll, cfg, "GGGG-8888", None, PASSWORD, PASSWORD
    )
    assert result["device_id"] == "dev-g" and result["key_status"] == "created"
    assert result["key_error"] is None
    assert (tmp_path / "base" / "master.key").stat().st_size == 32
    assert actions.is_logged_in(cfg) is True
    assert actions.account_label(cfg) == "pc-1"  # 서버가 돌려준 기기 이름


@pytest.mark.asyncio
async def test_enroll_password_mismatch_keeps_registration_and_reports_key_error(
    tmp_path, server
):
    cfg = _cfg(tmp_path, server)
    server.codes["HHHH9999"] = "dev-h"
    result = await asyncio.to_thread(
        actions.enroll, cfg, "HHHH-9999", None, PASSWORD, "different-confirm"
    )
    assert result["device_id"] == "dev-h"
    assert "일치하지" in result["key_error"]
    assert not (tmp_path / "base" / "master.key").exists()
    assert server.blob is None  # 확인 입력이 다르면 서버에 아무것도 올리지 않는다
    assert actions.is_logged_in(cfg) is True


@pytest.mark.asyncio
async def test_enroll_short_new_password_rejected(tmp_path, server):
    cfg = _cfg(tmp_path, server)
    server.codes["JJJJ1111"] = "dev-j"
    result = await asyncio.to_thread(
        actions.enroll, cfg, "JJJJ-1111", None, "short", "short"
    )
    assert "8자 이상" in result["key_error"] and server.blob is None


@pytest.mark.asyncio
async def test_enroll_existing_account_restores_with_existing_password(tmp_path, server):
    key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(key, PASSWORD))
    server.codes["KKKK2222"] = "dev-k"
    cfg = _cfg(tmp_path, server)
    result = await asyncio.to_thread(actions.enroll, cfg, "KKKK-2222", None, PASSWORD, "")
    assert result["key_status"] == "restored"
    assert (tmp_path / "base" / "master.key").read_bytes() == key


@pytest.mark.asyncio
async def test_enroll_wrong_password_then_restore_key_action(tmp_path, server):
    """암호가 틀리면 키만 실패하고, 이어서 '키 복원'으로 복구할 수 있다."""
    key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(key, PASSWORD))
    server.codes["LLLL3333"] = "dev-l"
    cfg = _cfg(tmp_path, server)
    db = str(tmp_path / "base" / "metadata.db")

    result = await asyncio.to_thread(actions.enroll, cfg, "LLLL-3333", None, "bad-password!", "")
    assert result["key_error"]
    client_state.set_state(db, client_state.KEY, "missing", "key_file not found")
    assert "key_missing" in actions.client_problems(cfg)

    with pytest.raises(KeyBackupError):
        await asyncio.to_thread(actions.restore_key, cfg, "still-wrong-1")
    assert not (tmp_path / "base" / "master.key").exists()

    out = await asyncio.to_thread(actions.restore_key, cfg, PASSWORD)
    assert out == "restored"
    assert (tmp_path / "base" / "master.key").read_bytes() == key
    assert "key_missing" not in actions.client_problems(cfg)  # 상태 해제


@pytest.mark.asyncio
async def test_restore_key_requires_enrolled_device(tmp_path, server):
    cfg = _cfg(tmp_path, server)
    with pytest.raises(RuntimeError, match="등록"):
        await asyncio.to_thread(actions.restore_key, cfg, PASSWORD)


@pytest.mark.asyncio
async def test_enroll_invalid_code_raises_and_registers_nothing(tmp_path, server):
    from stardustlib.exceptions import EnrollmentError

    cfg = _cfg(tmp_path, server)
    with pytest.raises(EnrollmentError):
        await asyncio.to_thread(actions.enroll, cfg, "NOPE-0000", None, PASSWORD, PASSWORD)
    assert not CredentialStore(str(tmp_path / "base" / "metadata.db")).exists()


@pytest.mark.asyncio
async def test_enroll_server_url_override_is_saved_to_config(tmp_path, server):
    import json

    cfg = actions.create_config(str(tmp_path / "off"), None, "gui-pc")
    server.codes["MMMM4444"] = "dev-m"
    await asyncio.to_thread(actions.enroll, cfg, "MMMM-4444", server.url, PASSWORD, PASSWORD)
    with open(cfg, encoding="utf-8") as f:
        assert json.load(f)["server"]["url"] == server.url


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


def test_enroll_dialog_labels_masking_and_keyboard(app, capture_dialog):
    app._enroll()
    dlg = capture_dialog[-1]
    labels = [w.cget("text") for w in _walk(dlg.win) if w.winfo_class() == "TLabel"]
    t = app.t
    for key in ("enroll_server", "enroll_code", "enroll_keypw", "enroll_keypw2"):
        assert t[key] in labels, f"라벨 누락: {key}"  # 모든 입력에 텍스트 라벨

    entries = _entries(dlg)
    assert len(entries) == 4
    assert [e.cget("show") for e in entries] == ["", "", "*", "*"]  # 암호는 가림
    # 키보드: Enter 제출 / Escape 닫기가 바인딩되어 있다
    assert dlg.win.bind("<Return>") and dlg.win.bind("<Escape>")
    # 확인/취소 버튼에 텍스트가 있다(아이콘 전용 아님)
    assert dlg.ok_btn.cget("text") == t["enroll"]
    assert dlg.cancel_btn.cget("text") == t["form_cancel"]


def test_enroll_dialog_requires_code_and_password(app, capture_dialog, monkeypatch):
    called = []
    monkeypatch.setattr(actions, "enroll", lambda *a: called.append(a) or {})
    app._enroll()
    dlg = capture_dialog[-1]
    dlg._on_ok()  # 코드·암호 비어 있음
    assert called == []
    assert app.t["enroll_code"] in dlg.error_label.cget("text")
    assert dlg.win.winfo_exists()  # 오류 때문에 창이 닫히지 않는다


def test_enroll_success_closes_dialog_and_reports_device(app, capture_dialog, monkeypatch):
    seen = {}

    def fake_enroll(cfg, code, server, key_pw, key_pw2):
        seen.update(code=code, server=server, key_pw=key_pw, key_pw2=key_pw2)
        return {"device_id": "dev-ui", "key_status": "created", "key_error": None}

    statuses = []
    monkeypatch.setattr(app, "_set_status", statuses.append)
    monkeypatch.setattr(actions, "enroll", fake_enroll)
    app._enroll()
    dlg = capture_dialog[-1]
    dlg._vars["code"].set("7KQ2-M9XD")
    dlg._vars["key_pw"].set("pw-for-backup")
    dlg._vars["key_pw2"].set("pw-for-backup")
    dlg._on_ok()
    assert seen["code"] == "7KQ2-M9XD" and seen["key_pw"] == "pw-for-backup"
    assert not dlg.win.winfo_exists()
    assert any("dev-ui" in s for s in statuses)


def test_enroll_server_too_old_shows_update_message_and_keeps_input(
    app, capture_dialog, monkeypatch
):
    def old_server(*_a):
        raise ServerUpdateRequiredError("404")

    monkeypatch.setattr(actions, "enroll", old_server)
    app._enroll()
    dlg = capture_dialog[-1]
    dlg._vars["code"].set("7KQ2-M9XD")
    dlg._vars["key_pw"].set("pw-for-backup")
    dlg._on_ok()
    assert dlg.error_label.cget("text") == app.t["enroll_server_update"]
    assert dlg._vars["code"].get() == "7KQ2-M9XD"  # 입력 보존
    assert "disabled" not in dlg.ok_btn.state()  # 다시 시도 가능


def test_key_failure_after_enroll_opens_restore_dialog_with_banner(
    app, capture_dialog, monkeypatch
):
    monkeypatch.setattr(
        actions, "enroll",
        lambda *a: {"device_id": "d", "key_status": None, "key_error": "암호 오류"},
    )
    app._enroll()
    dlg = capture_dialog[0]
    dlg._vars["code"].set("7KQ2-M9XD")
    dlg._vars["key_pw"].set("pw-for-backup")
    dlg._on_ok()
    assert len(capture_dialog) == 2  # 키 복원 창이 이어서 열린다
    restore = capture_dialog[1]
    assert [e.cget("show") for e in _entries(restore)] == ["*"]
    assert "암호 오류" in app._banner_label.cget("text") or app._banner_message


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
        "enroll", "enroll_title", "enroll_server", "enroll_code", "enroll_keypw",
        "enroll_keypw2", "enroll_busy", "enroll_ok", "enroll_key_failed",
        "enroll_server_update", "restore_key", "restore_key_title", "restore_key_pw",
        "restore_key_busy", "restore_key_ok", "state_enrollment_required",
        "state_key_missing", "state_key_mismatch", "state_sync_rejected", "nc_done",
    ]
    for lang in ("ko", "en"):
        for key in keys:
            assert TRANSLATIONS[lang].get(key), f"{lang}.{key}"
    en = " ".join(TRANSLATIONS["en"][k] for k in keys)
    assert "Enrolment" in en and "re-enrolment" in en  # -ment 영국식 철자
    for american in ("Enrollment", "enrollment", "color", "synchroniz"):
        assert american not in en
