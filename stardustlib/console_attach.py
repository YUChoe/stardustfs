"""windowed(--noconsole) PyInstaller exe에서 CLI가 부모 콘솔을 쓰도록 연결한다.

GUI 더블클릭은 콘솔 없이 떠야 하고, 터미널에서 인자와 함께 실행하면 기존 CLI의
stdout/stderr/stdin이 그대로 동작해야 한다. windowed exe는 콘솔이 없고 ``sys.stdout``
등이 None이므로, CLI 인자가 있을 때만 부모 콘솔에 붙고(``AttachConsole``) 표준 스트림을
채운다. frozen Windows에서만 동작한다(개발 중 python 실행·다른 OS는 건드리지 않는다).

한계: GUI 서브시스템 exe라 cmd/PowerShell은 종료를 기다리지 않는다(종료 코드는
``start /wait`` 또는 출력 파이프를 거칠 때 확인 가능).
"""

from __future__ import annotations

import io
import os
import sys

ATTACH_PARENT_PROCESS = -1
_STD_HANDLES = {0: -10, 1: -11, 2: -12}  # fd → STD_INPUT/OUTPUT/ERROR_HANDLE
_NAMES = {0: "stdin", 1: "stdout", 2: "stderr"}
_FILE_TYPE_UNKNOWN = 0
_INVALID = (None, 0, -1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF)


def is_frozen_windows() -> bool:
    return bool(getattr(sys, "frozen", False)) and os.name == "nt"


def _kernel32():
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetStdHandle.restype = ctypes.c_void_p
    k.GetFileType.argtypes = [ctypes.c_void_p]
    k.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    return k


def _open_stream(fd: int, handle, kernel32, console: bool):
    """std 핸들을 파이썬 텍스트 스트림으로 감싼다(실패하면 None)."""
    import msvcrt

    try:
        crt_fd = msvcrt.open_osfhandle(int(handle), os.O_RDONLY if fd == 0 else os.O_WRONLY)
    except OSError:
        return None
    mode = "r" if fd == 0 else "w"
    if console:
        raw = getattr(io, "_WindowsConsoleIO", None)
        if raw is not None:  # CPython 자신의 콘솔 스트림과 같은 방식(유니코드 안전)
            try:
                return io.TextIOWrapper(
                    io.BufferedWriter(raw(crt_fd, mode, closefd=False)) if fd
                    else io.BufferedReader(raw(crt_fd, mode, closefd=False)),
                    encoding="utf-8", errors="replace", line_buffering=True,
                )
            except (OSError, ValueError):
                pass
    return open(crt_fd, mode, encoding="utf-8", errors="replace",
                buffering=1 if fd else -1, closefd=False)


def attach_parent_console(argv=None, kernel32=None, target=None) -> bool:
    """CLI 인자가 있을 때만 부모 콘솔에 연결하고 None인 표준 스트림을 채운다.

    반환: 스트림을 하나라도 채웠으면 True. 비-frozen·비-Windows는 아무것도 하지 않는다.
    인자가 없으면(GUI 더블클릭) 콘솔에는 붙지 않고, 비어 있는 스트림만 상속 핸들/devnull로
    채워 logging 등이 None에 쓰다 실패하지 않게 한다. 부모 콘솔이 없으면(파일/파이프 리다이렉트 포함) 상속된 핸들을,
    그것도 없으면 devnull을 쓴다 — 어떤 경우에도 예외를 내지 않는다.
    """
    if not is_frozen_windows():
        return False
    target = sys if target is None else target  # 스트림을 채울 대상(테스트는 별도 객체)
    argv = sys.argv if argv is None else argv
    cli = len(argv) > 1  # 인자가 없으면 더블클릭 GUI: 콘솔을 만들거나 붙지 않는다
    if all(getattr(target, n) is not None for n in _NAMES.values()):
        return False
    try:
        k = kernel32 or _kernel32()
        if cli and not k.GetConsoleWindow():
            k.AttachConsole(ATTACH_PARENT_PROCESS)  # 실패(부모 콘솔 없음)는 무시
        filled = False
        for fd, name in _NAMES.items():
            if getattr(target, name) is not None:
                continue
            stream = None
            handle = k.GetStdHandle(_STD_HANDLES[fd])
            if handle not in _INVALID and k.GetFileType(handle) != _FILE_TYPE_UNKNOWN:
                import ctypes

                mode = ctypes.c_uint32()
                console = bool(k.GetConsoleMode(handle, ctypes.byref(mode)))
                stream = _open_stream(fd, handle, k, console)
            if stream is None:
                stream = open(os.devnull, "r" if fd == 0 else "w", encoding="utf-8")
            setattr(target, name, stream)
            if target is sys:
                setattr(sys, f"__{name}__", stream)
            filled = True
        return filled
    except Exception:  # noqa: BLE001 — 콘솔 연결 실패가 실행을 막으면 안 된다
        for fd, name in _NAMES.items():
            if getattr(target, name) is None:
                setattr(target, name, open(os.devnull, "r" if fd == 0 else "w",
                                        encoding="utf-8"))
        return False
