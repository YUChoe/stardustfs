"""GUI 첫 실행·일상 실행 흐름: 설정 기억, 첫 실행 안내, 등록 후 동기화 재시작, 키 교체.

백엔드는 ``tests/key_mock.py`` 의 로컬 mock 서버만 쓴다(운영 서버 접속 없음).
"""

from __future__ import annotations

import asyncio
import logging
import os

import pytest
import pytest_asyncio

from stardustlib.gui import actions, prefs
from stardustlib.key_backup_engine import KeyBackupEngine
from tests.key_mock import MockKeyServer
from tests.test_gui_enroll import _entries, _run, _walk  # noqa: F401

PASSWORD = "first-run-backup-pw"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


@pytest_asyncio.fixture
async def server():
    s = MockKeyServer()
    await s.start()
    yield s
    await s.stop()


# --- 설정 기억(prefs) ---


def test_last_config_roundtrip_and_missing_file(tmp_path):
    assert prefs.last_config() is None  # 첫 실행
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    prefs.save(config_path=str(cfg))
    assert prefs.last_config() == str(cfg)
    cfg.unlink()
    assert prefs.last_config() is None  # 파일이 사라지면 첫 실행 안내로 돌아간다


# --- 키 교체(백엔드) ---


@pytest.mark.asyncio
async def test_restore_key_replace_keeps_backup_and_default_refuses(tmp_path, server):
    server_key = os.urandom(32)
    server.seed(KeyBackupEngine().encrypt_for_backup(server_key, PASSWORD))
    server.codes["RRRR1234"] = "dev-r"
    cfg = actions.create_config(str(tmp_path / "base"), server.url, "gui-pc")
    key_file = tmp_path / "base" / "master.key"
    local_key = os.urandom(32)
    key_file.write_bytes(local_key)  # 서버 백업과 다른 로컬 키
    result = await asyncio.to_thread(actions.enroll_code, cfg, "RRRR-1234", None)
    assert result["local_key"] is True  # 화면이 '교체' 선택을 보여 주는 근거
    assert key_file.read_bytes() == local_key

    from stardustlib.exceptions import KeyBackupError

    with pytest.raises(KeyBackupError) as e:  # 다르면 기본은 중단
        await asyncio.to_thread(actions.restore_key, cfg, PASSWORD)
    assert e.value.code == "conflict"
    assert key_file.read_bytes() == local_key

    out = await asyncio.to_thread(actions.restore_key, cfg, PASSWORD, True)
    assert out == "replaced"
    assert key_file.read_bytes() == server_key
    backups = [p for p in os.listdir(tmp_path / "base") if ".bak" in p]
    assert backups and (tmp_path / "base" / backups[0]).read_bytes() == local_key


@pytest.mark.asyncio
async def test_backup_password_is_never_persisted_or_logged(tmp_path, server, caplog):
    caplog.set_level(logging.DEBUG)
    server.codes["PPPP5555"] = "dev-p"
    cfg = actions.create_config(str(tmp_path / "base"), server.url, "gui-pc")
    secret = "very-secret-backup-pw"
    await asyncio.to_thread(actions.enroll_code, cfg, "PPPP-5555", None)
    await asyncio.to_thread(actions.create_key, cfg, secret)
    needle = secret.encode()
    for root, _dirs, files in os.walk(tmp_path):
        for name in files:
            with open(os.path.join(root, name), "rb") as f:
                assert needle not in f.read(), f"암호가 디스크에 남음: {name}"
    assert secret not in caplog.text


# --- GUI 흐름 ---

tk = pytest.importorskip("tkinter")


@pytest.fixture()
def app(gui_app, tmp_path, monkeypatch):
    cfg = actions.create_config(str(tmp_path / "gui"), "http://127.0.0.1:1", "gui-pc")
    gui_app.config_path = cfg
    monkeypatch.setattr(gui_app.worker, "submit", lambda fn, cb: cb(*_run(fn)))
    monkeypatch.setattr(gui_app, "refresh", lambda *a, **k: None)
    monkeypatch.setattr(gui_app, "_refresh_daemon", lambda: None)
    yield gui_app
    for child in list(gui_app.root.winfo_children()):
        if isinstance(child, tk.Toplevel):
            child.destroy()
    gui_app._clear_banner()
    gui_app.config_path = None
    gui_app._shown_problems = ()


@pytest.fixture()
def dialogs(monkeypatch):
    from stardustlib.gui import session
    from stardustlib.gui.widgets import form_dialog

    made: list = []

    def factory(*a, **k):
        dlg = form_dialog.FormDialog(*a, **k)
        made.append(dlg)
        return dlg

    monkeypatch.setattr(session, "FormDialog", factory)
    return made


def test_adopt_config_is_remembered_for_next_launch(app, tmp_path):
    cfg = app.config_path
    app._adopt_config(cfg)
    assert prefs.last_config() == cfg


def test_first_run_opens_connect_dialog_only_when_not_ready(app, dialogs):
    app.config_path = actions.create_config(
        str(app.config_path) + "-local", None, "pc")
    app.resume_setup()
    assert dialogs == []  # 이미 쓸 수 있으면 아무것도 열지 않는다
    app.config_path = None
    app.resume_setup()
    assert len(dialogs) == 1
    assert dialogs[0].win.title() == app.t["enroll_title"]
    assert dialogs[0]._vars["base"].get() == actions.default_base_dir()


def test_new_config_with_server_continues_to_enrol_dialog(app, dialogs, tmp_path):
    app.config_path = None
    app._new_config()
    dlg = dialogs[-1]
    dlg._vars["base"].set(str(tmp_path / "fresh"))
    dlg._vars["server"].set("http://127.0.0.1:1")
    dlg._vars["device"].set("fresh-pc")
    dlg._on_ok()
    assert len(dialogs) == 2 and dialogs[1].win.title() == app.t["enroll_title"]
    assert prefs.last_config() == app.config_path


def test_new_config_offline_only_does_not_open_enrol_dialog(app, dialogs, tmp_path):
    app.config_path = None
    app._new_config()
    dlg = dialogs[-1]
    dlg._vars["base"].set(str(tmp_path / "offline"))
    dlg._vars["server"].set("")
    dlg._vars["device"].set("offline-pc")
    dlg._on_ok()
    assert len(dialogs) == 1


def test_enrol_success_restarts_daemon_so_sync_starts(app, dialogs, monkeypatch):
    stopped = []
    monkeypatch.setattr(actions, "daemon_signal_stop", lambda cfg: stopped.append(cfg) or {})
    monkeypatch.setattr(actions, "create_key", lambda *a: "created")
    app._daemon_restart_until = 9e18  # 쿨다운 중이어도
    app._key_step({"backup_exists": False, "local_key": False}, "pc")
    dlg = dialogs[-1]
    dlg._vars["key_pw"].set("pw-for-backup")
    dlg._vars["key_pw2"].set("pw-for-backup")
    dlg._on_ok()
    assert stopped == [app.config_path]
    assert app._daemon_restart_until == 0.0  # 감독 루프가 곧바로 다시 띄운다


def test_enrol_dialog_wipes_password_fields_on_close(app, dialogs):
    app._key_step({"backup_exists": False, "local_key": False}, "pc")
    dlg = dialogs[-1]
    dlg._vars["key_pw"].set("pw-for-backup")
    dlg._vars["key_pw2"].set("pw-for-backup")
    dlg.close()
    assert dlg._vars["key_pw"].get() == "" and dlg._vars["key_pw2"].get() == ""


def test_restore_dialog_has_labelled_replace_checkbox_and_confirms(app, dialogs, monkeypatch):
    from stardustlib.gui import session

    calls, stopped = [], []
    monkeypatch.setattr(actions, "restore_key", lambda cfg, pw, rep=False: calls.append(rep) or "replaced")
    monkeypatch.setattr(actions, "daemon_signal_stop", lambda cfg: stopped.append(1) or {})
    app._restore_key()
    dlg = dialogs[-1]
    boxes = [w for w in _walk(dlg.win) if w.winfo_class() == "TCheckbutton"]
    assert [b.cget("text") for b in boxes] == [app.t["restore_key_replace"]]

    dlg._vars["key_pw"].set("my-backup-pw")
    dlg._vars["replace"].set(True)
    monkeypatch.setattr(session.messagebox, "askyesno", lambda *a, **k: False)
    dlg._on_ok()  # 교체 확인을 거절 → 아무것도 하지 않고 창은 유지
    assert calls == [] and dlg.win.winfo_exists()
    assert "disabled" not in dlg.ok_btn.state()

    monkeypatch.setattr(session.messagebox, "askyesno", lambda *a, **k: True)
    dlg._on_ok()
    assert calls == [True] and stopped == [1]
    assert not dlg.win.winfo_exists()


def test_new_texts_in_both_languages_without_cli_only_instructions():
    from stardustlib.gui.i18n import TRANSLATIONS

    for lang in ("ko", "en"):
        for key in ("restore_key_replace", "restore_key_replace_confirm"):
            assert TRANSLATIONS[lang].get(key), f"{lang}.{key}"
        # GUI 사용자에게 터미널 명령을 안내하지 않는다
        assert "stardustfs key restore" not in TRANSLATIONS[lang]["state_key_mismatch"]
    assert "Restart the daemon" not in TRANSLATIONS["en"]["restore_key_ok"]