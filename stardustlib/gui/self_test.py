"""배포본 점검 — 실제 메인 창·테마·트레이를 띄워 보고 바로 끝낸다(`gui --self-test`).

화면 코드는 테마와 트레이가 없으면 기본 모양으로 폴백하므로, 빠진 exe도 겉으로는 정상
종료한다. 여기서는 폴백을 실패로 본다. 설정·서버·daemon은 건드리지 않는다.
"""

from __future__ import annotations

import sys
import time
import traceback

_TRAY_WAIT_SECONDS = 10.0


def _check() -> None:
    import tkinter as tk

    import pystray  # noqa: F401
    import sv_ttk
    from PIL import ImageTk  # noqa: F401

    from stardustlib.gui.app import StardustApp

    failures: list[str] = []
    root = tk.Tk()
    root.report_callback_exception = lambda *exc: failures.append(
        "".join(traceback.format_exception(*exc)))
    app = StardustApp(root, None)
    try:
        if app.tray_icon is None:
            raise RuntimeError("트레이 아이콘을 만들지 못했습니다")
        if sv_ttk.get_theme() != app.theme:
            raise RuntimeError("sv_ttk 테마가 적용되지 않았습니다")
        deadline = time.monotonic() + _TRAY_WAIT_SECONDS
        while not app.tray_icon.visible:
            if time.monotonic() > deadline:
                raise RuntimeError("트레이 아이콘이 나타나지 않았습니다")
            root.update()
            time.sleep(0.05)
        root.update()
        if not root.winfo_viewable():
            raise RuntimeError("메인 창이 나타나지 않았습니다")
        if failures:
            raise RuntimeError("화면 콜백 오류:\n" + failures[0])
    finally:
        if app.tray_icon is not None:
            app.tray_icon.stop()
        root.destroy()


def run_self_test() -> int:
    """점검 결과를 출력하고 종료 코드(0 정상, 1 실패)를 반환한다."""
    try:
        _check()
    except Exception:  # noqa: BLE001 — 창 없는 exe가 오류 대화상자에서 멈추지 않게 한다
        traceback.print_exc(file=sys.stdout)
        print("GUI self-test: FAILED", flush=True)
        return 1
    print("GUI self-test: OK", flush=True)
    return 0
