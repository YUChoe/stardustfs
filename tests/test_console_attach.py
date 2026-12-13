"""windowed exe 콘솔 연결 헬퍼: Windows API와 스트림 대상을 주입해 결정적으로 검증한다.

전역 sys.stdout을 건드리지 않는다(pytest 캡처와 얽히지 않도록 별도 객체에 채운다).
"""

from __future__ import annotations

import io
import sys
from types import SimpleNamespace

import pytest

from stardustlib import console_attach as ca


class FakeK32:
    def __init__(self, console_window=0, attach_ok=True, handles=None):
        self.console_window = console_window
        self.attach_ok = attach_ok
        self.handles = handles if handles is not None else {-10: 0, -11: 0, -12: 0}
        self.attached = 0

    def GetConsoleWindow(self):
        return self.console_window

    def AttachConsole(self, pid):
        assert pid == ca.ATTACH_PARENT_PROCESS
        self.attached += 1
        return self.attach_ok

    def GetStdHandle(self, which):
        return self.handles.get(which, 0)

    def GetFileType(self, h):
        return 2 if h else 0  # FILE_TYPE_CHAR

    def GetConsoleMode(self, h, ref):
        return 1


def empty_streams():
    """windowed 환경: 표준 스트림이 모두 None."""
    return SimpleNamespace(stdin=None, stdout=None, stderr=None)


@pytest.fixture()
def frozen(monkeypatch):
    monkeypatch.setattr(ca, "is_frozen_windows", lambda: True)
    opened = []
    monkeypatch.setattr(
        ca, "_open_stream",
        lambda fd, h, k, console: opened.append((fd, h, console)) or io.StringIO(),
    )
    return opened


def test_noop_when_not_frozen_windows(monkeypatch):
    monkeypatch.setattr(ca, "is_frozen_windows", lambda: False)
    k, target = FakeK32(), empty_streams()
    assert ca.attach_parent_console(["x", "--help"], k, target) is False
    assert k.attached == 0 and target.stdout is None


def test_noop_when_streams_already_exist(frozen):
    k = FakeK32()
    target = SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(), stderr=io.StringIO())
    assert ca.attach_parent_console(["x", "ls"], k, target) is False
    assert k.attached == 0


def test_double_click_never_attaches_and_uses_devnull(frozen):
    k, target = FakeK32(), empty_streams()
    assert ca.attach_parent_console(["stardustfs.exe"], k, target) is True
    assert k.attached == 0  # 콘솔을 붙이지 않는다
    assert frozen == []  # 핸들이 없으니 상속 스트림도 없음
    target.stdout.write("로그는 버려진다")  # None이 아니라서 logging이 실패하지 않는다
    target.stderr.write("x")


def test_cli_attaches_parent_console_and_wraps_console_handles(frozen):
    k, target = FakeK32(handles={-10: 11, -11: 12, -12: 13}), empty_streams()
    assert ca.attach_parent_console(["stardustfs.exe", "--help"], k, target) is True
    assert k.attached == 1
    assert frozen == [(0, 11, True), (1, 12, True), (2, 13, True)]
    assert None not in (target.stdin, target.stdout, target.stderr)


def test_cli_without_parent_console_falls_back_to_devnull(frozen):
    k, target = FakeK32(attach_ok=False), empty_streams()  # 부모 콘솔·상속 핸들 없음
    assert ca.attach_parent_console(["stardustfs.exe", "ls"], k, target) is True
    assert k.attached == 1 and frozen == []
    target.stderr.write("no crash")


def test_does_not_attach_when_process_already_has_console(frozen):
    k = FakeK32(console_window=1234, handles={-10: 1, -11: 2, -12: 3})
    ca.attach_parent_console(["stardustfs.exe", "ls"], k, empty_streams())
    assert k.attached == 0


def test_api_failure_never_raises_and_leaves_usable_streams(frozen):
    class Broken(FakeK32):
        def GetConsoleWindow(self):
            raise OSError("boom")

    target = empty_streams()
    assert ca.attach_parent_console(["stardustfs.exe", "ls"], Broken(), target) is False
    assert target.stdout is not None and target.stderr is not None


def test_only_missing_streams_are_replaced(frozen):
    keep = io.StringIO()
    target = SimpleNamespace(stdin=None, stdout=keep, stderr=None)
    k = FakeK32(handles={-10: 11, -11: 12, -12: 13})
    ca.attach_parent_console(["stardustfs.exe", "ls"], k, target)
    assert target.stdout is keep
    assert {fd for fd, _h, _c in frozen} == {0, 2}


def test_real_sys_streams_untouched_outside_frozen_windows():
    before = (sys.stdout, sys.stderr)
    assert ca.attach_parent_console(["x", "ls"]) is False  # 개발 실행: 영향 없음
    assert (sys.stdout, sys.stderr) == before