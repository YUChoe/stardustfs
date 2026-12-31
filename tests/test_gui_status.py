"""자동 시작 등록, 오류 문구, 서버 주소, 기기 상태 표시, 연결 해제 확인."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import httpx
import pytest

from stardustlib import autostart
from stardustlib.enrollment import normalise_server_url
from stardustlib.exceptions import (
    AuthenticationError,
    EnrollmentError,
    HolderUnavailableError,
    InvalidServerUrlError,
    KeyBackupError,
)
from stardustlib.gui import act_inventory, actions, errors
from stardustlib.gui.account_ops import AccountOpsMixin
from stardustlib.gui.act_storage import ConfigExistsError
from stardustlib.gui.i18n import get_text

# --- 자동 시작 ---


class _Registry:
    """winreg 대역 — 값은 {키 경로: 값}으로 보관한다."""

    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = "HKCU", 2, 1

    def __init__(self):
        self.values: dict[str, object] = {}

    def _open(self, root, path, *_a):
        assert root == "HKCU"  # 관리자 권한이 필요한 영역은 쓰지 않는다

        class _Key(str):
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        return _Key(path)

    OpenKey = CreateKeyEx = _open

    def QueryValueEx(self, key, _name):
        if key not in self.values:
            raise FileNotFoundError
        return self.values[key], 1

    def SetValueEx(self, key, _name, _r, _type, value):
        self.values[key] = value

    def DeleteValue(self, key, _name):
        if key not in self.values:
            raise FileNotFoundError
        del self.values[key]


@pytest.fixture()
def registry(monkeypatch):
    reg = _Registry()
    monkeypatch.setattr(autostart, "winreg", reg)
    monkeypatch.setattr(autostart, "supported", lambda: True)
    monkeypatch.setattr(sys, "executable", r"C:\앱\StardustFS.exe")
    return reg


def test_autostart_is_off_by_default_and_leaves_nothing_when_disabled(registry):
    assert autostart.is_enabled() is False
    autostart.refresh()
    assert registry.values == {}  # 앱을 열었다고 켜지지 않는다
    autostart.set_enabled(True)
    assert autostart.is_enabled() is True
    assert registry.values == {
        autostart.RUN_KEY: r'"C:\앱\StardustFS.exe" gui --background'}
    autostart.set_enabled(False)
    assert registry.values == {}


def test_autostart_follows_a_moved_exe(registry, monkeypatch):
    autostart.set_enabled(True)
    monkeypatch.setattr(sys, "executable", r"D:\새 위치\StardustFS.exe")
    autostart.refresh()
    assert registry.values[autostart.RUN_KEY].startswith(r'"D:\새 위치\StardustFS.exe"')


def test_autostart_respects_task_manager(registry):
    autostart.set_enabled(True)
    registry.values[autostart.APPROVED_KEY] = b"\x03" + b"\0" * 11
    assert autostart.is_enabled() is False
    autostart.refresh()
    assert autostart.is_enabled() is False
    autostart.set_enabled(True)  # 앱에서 다시 켜면 그 표시를 지운다
    assert autostart.is_enabled() is True


# --- 오류 문구 ---


def _auth_network_error():
    error = AuthenticationError("Cannot connect to server")
    error.__cause__ = httpx.ConnectError("All connection attempts failed")
    return error


@pytest.mark.parametrize("error, key", [
    (EnrollmentError("HTTP 400", code="invalid_code"), "err_code"),
    (EnrollmentError("HTTP 429", code="rate_limited"), "err_rate"),
    (KeyBackupError("bad", code="wrong_password"), "err_password"),
    (_auth_network_error(), "err_network"),
    (httpx.ConnectError("All connection attempts failed"), "err_network"),
])
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_known_errors_are_explained_without_raw_text(error, key, lang):
    t = get_text(lang)
    text = errors.describe(error, t)
    assert text == t[key]
    assert "HTTP" not in text and "attempts failed" not in text


def test_offline_holder_is_shown_by_device_name(monkeypatch):
    monkeypatch.setattr(errors, "device_names", {"dev-b": "거실 PC"})
    t = get_text("ko")
    text = errors.describe(HolderUnavailableError("x", "dev-b"), t)
    assert "거실 PC" in text and "dev-b" not in text


@pytest.mark.parametrize("raw, expected", [
    ("example.com", "https://example.com"),
    (" https://example.com/ ", "https://example.com"),
    ("https://localhost:8443", "https://localhost:8443"),
])
def test_server_address_is_normalised(raw, expected):
    assert normalise_server_url(raw) == expected


@pytest.mark.parametrize("raw", ["http://example.com", "https://", "https://a b"])
def test_bad_server_address_is_rejected_before_connecting(raw):
    with pytest.raises(InvalidServerUrlError):
        normalise_server_url(raw)


def test_creating_a_config_never_overwrites_an_existing_one(tmp_path):
    path = actions.create_config(str(tmp_path / "d"), "https://a.example", "pc")
    with open(path, encoding="utf-8") as f:
        before = f.read()
    with pytest.raises(ConfigExistsError):
        actions.create_config(str(tmp_path / "d"), "https://b.example", "pc")
    with open(path, encoding="utf-8") as f:
        assert f.read() == before


# --- 기기 상태 ---


class _InventoryClient:
    """서버 인벤토리 응답 대역. 서버는 두 기기 모두 오프라인으로 기록하고 있다."""

    def __init__(self, **_kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def get(self, _url, **_kw):
        source = {"source_id": "local-1", "type": "directory",
                  "capacity_bytes": 10, "used_bytes": 1}
        return SimpleNamespace(status_code=200, json=lambda: {"devices": [
            {"id": "dev-b", "name": "같은 이름", "is_online": False,
             "sources": [source]},
            {"id": "dev-a", "name": "같은 이름", "is_online": False,
             "sources": [source]},
        ]})


@pytest.fixture()
def inventory(monkeypatch, tmp_path):
    path = actions.create_config(str(tmp_path / "d"), "https://a.example", "pc")

    async def token(_config, _url):
        async def close():
            pass
        return SimpleNamespace(close=close), "token"

    monkeypatch.setattr(act_inventory, "_registry_token", token)
    monkeypatch.setattr(act_inventory, "_self_device_id", lambda _c: "dev-a")
    monkeypatch.setattr(act_inventory, "_daemon_live_sources", lambda _db: {
        "local-1": {"total": 10, "used": 5, "state": "ready"}})
    monkeypatch.setattr(act_inventory, "_local_live_sources", lambda _p: [])
    monkeypatch.setattr(httpx, "AsyncClient", _InventoryClient)
    return path


def test_this_pc_is_found_by_id_and_is_on_while_its_daemon_answers(inventory):
    result = act_inventory.storage_and_devices(inventory)
    assert result["server"] == "connected"
    mine, other = result["devices"]
    assert (mine["id"], mine["self"], mine["online"]) == ("dev-a", True, True)
    assert mine["sources"][0]["online"] is True
    assert (other["self"], other["online"]) == (False, False)


def test_unreachable_server_is_reported_as_such(inventory, monkeypatch):
    async def fail(*_a, **_k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(_InventoryClient, "get", fail)
    result = act_inventory.storage_and_devices(inventory)
    assert (result["online"], result["server"]) == (False, "unreachable")


# --- 연결 해제 ---


def test_disconnect_asks_first_and_stops_the_daemon(monkeypatch):
    calls = []
    app = SimpleNamespace(
        config_path="c", t=get_text("ko"), root=None,
        _submit=lambda work, done, busy: work())
    monkeypatch.setattr(actions, "daemon_signal_stop",
                        lambda cfg: calls.append("stop"))
    monkeypatch.setattr(actions, "logout", lambda cfg: calls.append("logout"))
    asked = []

    def ask(answer):
        def _ask(_title, _message, **kw):
            asked.append(kw["default"])
            return answer
        return _ask

    box = "stardustlib.gui.account_ops.messagebox.askyesno"
    monkeypatch.setattr(box, ask(False))
    AccountOpsMixin._logout(app)
    assert calls == [] and asked == ["no"]
    monkeypatch.setattr(box, ask(True))
    AccountOpsMixin._logout(app)
    assert calls == ["stop", "logout"]
