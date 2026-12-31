"""대화창 위치 — 메인 창 가운데에 연다.

위치를 지정하지 않으면 Windows가 화면 왼쪽 위부터 차례로 배치해 메인 창과 떨어진다.
"""

from __future__ import annotations

import tkinter as tk


def centre_on(win: tk.Toplevel, parent: tk.Misc) -> None:
    """win을 parent 가운데(위쪽으로 조금 치우치게)에 두고 표시한다.

    parent가 숨어 있으면 화면 기준. 표시된 창을 옮기면 가끔 (0,0)에 남으므로,
    호출자는 창을 만든 직후 withdraw()하고 여기서 위치를 정한 뒤 표시한다.
    """
    try:
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        if parent.winfo_viewable():
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        else:
            px = py = 0
            pw, ph = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"+{px + (pw - w) // 2}+{py + max(0, (ph - h) // 3)}")
        win.deiconify()
    except tk.TclError:  # 창이 이미 닫힘
        pass
