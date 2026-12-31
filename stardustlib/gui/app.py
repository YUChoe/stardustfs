"""StardustFS Tkinter GUI — 메인 윈도우 셸.

파일 탐색기 + 디바이스·스토리지 관리 + daemon 제어 + 로그인을 한 창에 모은다.
이 모듈은 창·테마·메뉴·트레이와 워커 브리지만 담고, 화면 영역별 동작은 믹스인으로
나눠 두었다:

- panel_files / file_ops: 파일 목록 위젯과 파일 동작
- panel_mgmt: 하단 스토리지·디바이스 패널
- statusbar: 하단 상태바, 진행 표시, 메타데이터 폴링
- daemon_control: daemon 감독
- session / account_ops: 기기 연결과 암호화 암호, 연결 해제, 자동 시작
- window_ops: 창 표시, 단일 인스턴스, 트레이, 종료

i18n(ko/en), 시스템 트레이 최소화(선택 의존 pystray) 지원. 창 닫기(X)는 트레이로
숨기고, 트레이 '종료'로만 실제 종료한다.

네트워크/파일 작업은 워커 스레드에서 수행하고 결과를 메인 스레드로 전달한다.
"""

from __future__ import annotations

import logging
import os
import tkinter as tk
from tkinter import ttk

from stardustlib import autostart
from stardustlib.gui import actions, errors, i18n, prefs, theme
from stardustlib.gui.account_ops import AccountOpsMixin
from stardustlib.gui.daemon_control import DaemonControlMixin
from stardustlib.gui.file_ops import FileOpsMixin
from stardustlib.gui.panel_files import FilesPanelMixin
from stardustlib.gui.panel_mgmt import MgmtPanelMixin
from stardustlib.gui.session import SessionMixin
from stardustlib.gui.statusbar import StatusBarMixin
from stardustlib.gui.window_ops import WindowOpsMixin
from stardustlib.gui.window_theme import WindowThemeMixin
from stardustlib.gui.worker import Worker

logger = logging.getLogger(__name__)

# 창 기본 크기·최소 크기(px).
_WIN_SIZE = (900, 620)
_WIN_MIN = (760, 480)

# 세로 분할에서 파일 목록 pane이 차지하는 초기 비율(나머지는 스토리지·디바이스
# 패널). 이 pane에는 액션 툴바가 함께 들어 있고 관리 패널에도 헤더·액션 바가
# 있으므로, 목록만 있던 때보다 아래쪽에 자리를 더 준다 — 그러지 않으면 관리 트리에
# 디바이스 행만 보이고 그 아래 소스가 스크롤 밖으로 밀린다. 사용자가 분할선을
# 옮기면 그 비율이 prefs에 저장되어 다음부터 그 위치로 열린다.
_FILE_PANE_RATIO = 0.58

# 분할선을 위로 끌 때 파일 목록에 남겨 두는 최소 높이(px, 헤딩 + 두어 행).
_MIN_LIST_HEIGHT = 60


class StardustApp(
    FilesPanelMixin,
    FileOpsMixin,
    MgmtPanelMixin,
    StatusBarMixin,
    DaemonControlMixin,
    SessionMixin,
    AccountOpsMixin,
    WindowOpsMixin,
    WindowThemeMixin,
):
    """메인 윈도우."""

    def __init__(
        self, root: tk.Tk, config_path: str | None, instance_lock=None,
        background: bool = False,
    ) -> None:
        self.root = root
        self.config_path = config_path
        # 단일 인스턴스 락(선택). 메인루프에서 heartbeat를 갱신하고, 두 번째 실행이
        # 남긴 포커스 요청을 소비해 창을 앞으로 올린다.
        self._instance_lock = instance_lock
        self.vpath = "/"
        self.worker = Worker()
        self._rows: dict[str, dict] = {}
        self._last_rows: list[dict] = []  # 마지막으로 받은 서버 목록(정렬 재적용용)
        # 업로드 큐. 별도 창 없이 파일 목록에 진행 행으로 그린다.
        self._uploads: list = []
        self._uploading = False
        self._upload_ok = self._upload_fail = self._upload_skip = 0
        self._upload_written = False
        # daemon은 항상 온라인으로 감독(supervise)한다. 다음 재시작 허용 시각(쿨다운).
        self._daemon_restart_until = 0.0
        # 직전 폴링에서 본 daemon 생존 여부. 정지→실행 전이를 감지해 조회 세션을
        # 다시 연다(daemon이 FAT 이미지를 만들기 전에 열린 세션은 소스가 비활성이다).
        self._daemon_was_running: bool | None = None
        # 상태바에 복제 진행을 표시 중인지(끝나면 기본 문구로 되돌리기 위함).
        self._showing_progress = False
        self._last_meta_mtime = 0.0
        self._result_shown = False  # 결과 문구를 백그라운드 갱신이 덮지 않게 한다
        self._server_state = ""  # 마지막으로 본 서버 연결 상태(actions 인벤토리)
        # 표시 설정은 사용자 단위로 저장한다. 없으면 언어는 로케일 추정,
        # 테마는 디자인 시스템 기본(Primer 다크).
        self.lang = prefs.lang(i18n.detect_lang())
        self.t = i18n.get_text(self.lang)
        self.theme = prefs.theme("dark")
        self._sort = prefs.sort()
        self._mgmt_collapsed = prefs.flag("mgmt_collapsed")
        self._sash_ratio = prefs.ratio("sash_ratio", _FILE_PANE_RATIO)
        self._icon_photo = None  # 브랜드 마크 아이콘 참조(GC 방지)

        root.title(self.t["app_title"])
        # 주 모니터 중앙에 배치(위치 미지정 시 터미널/커서 기준으로 화면 밖·보조
        # 모니터에 열려 "안 보임"으로 오인되는 것을 막는다).
        _w, _h = _WIN_SIZE
        _sw, _sh = root.winfo_screenwidth(), root.winfo_screenheight()
        _x, _y = max(0, (_sw - _w) // 2), max(0, (_sh - _h) // 2)
        root.geometry(f"{_w}x{_h}+{_x}+{_y}")
        root.minsize(*_WIN_MIN)
        self._icon_photo = theme.set_window_icon(root)
        self._apply_theme()
        self._build_menu()
        self.body = ttk.Frame(root)
        self.body.pack(fill="both", expand=True)
        self._build_body()
        self._setup_tray()

        self.root.after(80, self._tick)
        self.root.after(150, self._apply_titlebar)  # 매핑 후 제목표시줄 색 재적용
        # 터미널에서 실행 시 창이 터미널 뒤(비-포그라운드)에 열려 "안 보임"으로
        # 오인되는 것을 막는다. 매핑 후 한 번 앞으로 끌어올린다(항상 위는 아님).
        if background and self.tray_icon is not None and self._ready():
            self.root.withdraw()  # 자동 시작: 창 없이 트레이에서 시작
        else:
            self.root.after(180, self._bring_to_front)
        self.root.after(200, self._refresh_daemon)
        self.root.after(250, self._mgmt_poll)  # 하단 스토리지·디바이스 패널 갱신 루프
        self.root.after(3000, self._poll_meta)
        if self._instance_lock is not None:
            self.root.after(300, self._instance_poll)
        if self.config_path:
            self.refresh()
        else:
            self._set_status(self.t["select_config_hint"])

    # --- 메뉴 ---

    def _build_menu(self) -> None:
        """ttk Menubutton 기반 메뉴바를 만든다.

        네이티브 tk 메뉴바는 sv_ttk 테마를 받지 않고 Windows에서 strip 색을 제어할
        수 없어 다크 모드에서 밝게 보인다. ttk 바 + 다크색 드롭다운으로 대체한다.
        언어/테마 변경 시 다시 호출되므로 기존 바를 파괴하고 새로 만든다(body 위로 고정).
        """
        t = self.t
        dark = self.theme == "dark"
        old = getattr(self, "_menubar", None)
        if old is not None:
            old.destroy()
        bar = ttk.Frame(self.root)
        if getattr(self, "body", None) is not None:
            bar.pack(side="top", fill="x", before=self.body)
        else:
            bar.pack(side="top", fill="x")
        self._menubar = bar

        def _dropdown(items):
            m = tk.Menu(bar, tearoff=0)
            theme.style_menu(m, dark=dark)
            for label, cmd in items:
                m.add_command(label=label, command=cmd)
            return m

        file_menu = _dropdown([
            (t["new_config"], self._new_config),
            (t["choose_config"], self._choose_config),
            (t["restore_key"], self._open_key_menu),
            (t["change_pw"], self._change_password),
        ])
        if autostart.supported():
            file_menu.add_separator()
            self._autostart_var = tk.BooleanVar(
                self.root, value=autostart.is_enabled())
            file_menu.add_checkbutton(
                label=t["autostart"], variable=self._autostart_var,
                command=lambda: self._set_autostart(self._autostart_var.get()))
        lang_menu = _dropdown([
            (t["lang_ko"], lambda: self._set_language("ko")),
            (t["lang_en"], lambda: self._set_language("en")),
        ])
        theme_menu = _dropdown([
            (t["theme_light"], lambda: self._set_theme("light")),
            (t["theme_dark"], lambda: self._set_theme("dark")),
        ])
        # 스토리지·디바이스 관리는 메인 창 하단 패널로 이동(관리 메뉴 제거).
        for label, menu in (
            (t["menu_file"], file_menu),
            (t["menu_language"], lang_menu),
            (t["menu_theme"], theme_menu),
        ):
            ttk.Menubutton(
                bar, text=label, menu=menu, direction="below",
                style="Toolbutton",
            ).pack(side="left", padx=(2, 0), pady=2)

    # --- 제목 / 언어 ---

    def _update_title(self) -> None:
        """창 제목에 앱 이름 + 설정 파일명을 표시한다."""
        if self.config_path:
            name = os.path.basename(self.config_path)
            self.root.title(f"{self.t['app_title']} — {name}")
        else:
            self.root.title(self.t["app_title"])

    def _set_language(self, lang: str) -> None:
        if lang == self.lang:
            return
        self.lang = lang
        prefs.save(lang=lang)  # 다음 실행에도 유지
        self.t = i18n.get_text(lang)
        self.root.title(self.t["app_title"])
        self._build_menu()
        self._rebuild_body()

    # --- 위젯 구성 ---

    def _build_body(self) -> None:
        """경로 바 → 상태바 → 파일 목록·액션 툴바 / 관리 패널 분할.

        위에서 아래로 경로 바, 파일 목록, 액션 툴바, 스토리지·디바이스 패널,
        상태바가 놓인다. 액션 툴바는 파일 목록에 대한 동작이므로 목록과 같은 pane에
        넣어 분할선을 옮겨도 목록 바로 아래에 붙어 있게 한다.

        어느 컨테이너에서든 고정 바를 expand=True인 위젯보다 먼저 pack한다. pack은
        선언 순서로 공간을 떼어 가므로, 목록을 먼저 배치하면 창이 작거나 DPI 배율이
        높을 때 나중에 배치된 툴바가 화면 밖으로 밀린다(업로드 버튼이 사라지는 증상).
        목록이 줄어드는 쪽이 옳다.
        """
        self._build_path_bar(self.body)
        self._update_title()
        self._build_statusbar(self.body)

        # 파일 목록 + 하단 스토리지·디바이스 패널을 세로 분할(구분선 드래그로 조절).
        paned = ttk.PanedWindow(self.body, orient="vertical")
        paned.pack(fill="both", expand=True)
        self._paned = paned

        file_frame = ttk.Frame(paned)
        self._build_action_toolbar(file_frame)  # 목록보다 먼저 — 하단 공간 선점
        self._build_file_tree(file_frame)
        paned.add(file_frame, weight=3)

        mgmt_frame = ttk.Frame(paned)
        self._mgmt_frame = mgmt_frame
        self._build_mgmt_panel(mgmt_frame)
        paned.add(mgmt_frame, weight=1)
        self._place_sash(paned)
        # ttk.PanedWindow는 pane별 minsize가 없어 드래그로 위쪽 pane을 0까지 줄일 수
        # 있다. 드래그 중·놓을 때 하한으로 되민다.
        paned.bind("<B1-Motion>", self._clamp_sash, add="+")
        paned.bind("<ButtonRelease-1>", self._clamp_sash, add="+")

        self._refresh_login_state()

    def _clamp_sash(self, _e=None) -> None:
        """분할선이 액션 툴바를 덮지 않도록 최소 위치로 되민다."""
        paned = getattr(self, "_paned", None)
        if paned is None:
            return
        try:
            floor = self._toolbar.winfo_reqheight() + _MIN_LIST_HEIGHT
            if paned.sashpos(0) < floor:
                paned.sashpos(0, floor)
        except tk.TclError:  # 창이 이미 닫혔거나 아직 배치 전
            pass

    def _place_sash(self, paned: ttk.PanedWindow) -> None:
        """분할선 초기 위치를 파일 목록 쪽으로 둔다.

        weight는 창 크기가 바뀔 때의 분배 비율일 뿐 초기 위치가 아니다. 그대로 두면
        Tk가 자식의 요청 크기로 나누어, 비어 있는 관리 패널이 창 절반을 차지하고 파일
        목록에 서너 줄만 남는다.
        """
        def _apply() -> None:
            try:
                height = paned.winfo_height()
                if height < 100:  # 아직 배치 전 — 다음 프레임에 다시 시도
                    paned.after(50, _apply)
                    return
                paned.sashpos(0, int(height * self._sash_ratio))
            except tk.TclError:  # 창이 이미 닫혔으면 무시
                pass

        paned.after_idle(_apply)

    def _save_sash_ratio(self) -> None:
        """현재 분할선 위치를 비율로 기억한다(다음 실행·언어 전환에서 복원)."""
        paned = getattr(self, "_paned", None)
        if paned is None:
            return
        try:
            height = paned.winfo_height()
            if height < 100:
                return
            ratio = paned.sashpos(0) / height
        except (tk.TclError, ZeroDivisionError):
            return
        if 0.2 <= ratio <= 0.9 and abs(ratio - self._sash_ratio) > 0.01:
            self._sash_ratio = ratio
            prefs.save(sash_ratio=round(ratio, 3))

    def _rebuild_body(self) -> None:
        """본문 위젯을 전부 다시 만든다(언어 전환 등 라벨 일괄 변경 시).

        경로·정렬·분할선 비율·관리 패널 접힘은 인스턴스 상태이므로 재구성 후에도
        그대로 복원된다 — 언어를 바꿨다고 보고 있던 폴더가 루트로 돌아가지 않는다.
        """
        self._save_sash_ratio()
        self.body.destroy()
        self.body = ttk.Frame(self.root)
        self.body.pack(fill="both", expand=True)
        self._build_body()
        if self.config_path:
            self.refresh()
        else:
            self._set_status(self.t["select_config_hint"])

    # --- 워커 브리지 ---

    def _tick(self) -> None:
        self.worker.poll()
        self.root.after(80, self._tick)

    def _ready(self) -> bool:
        """등록과 키가 모두 준비됐는지. 아니면 코어를 여는 작업을 시작하지 않는다."""
        return actions.setup_state(self.config_path) == "ready"

    def _submit(self, fn, on_ok=None, busy: str | None = None,
                *, quiet: bool = False) -> None:
        """작업을 워커에 넘긴다. quiet은 사용자가 시작하지 않은 작업으로, 직전 결과
        문구를 덮지 않는다."""
        if not self.config_path:
            self._show_banner(self.t["need_config"], level="warning")
            return
        show = self._set_idle if quiet else self._set_status
        show(busy or self.t["busy_browse"])

        def done(ok, payload):
            if ok:
                show(self.t["ready"])
                if on_ok:
                    on_ok(payload)
            else:
                # 실패는 모달 대신 배너로 알린다 — 실패가 이어질 때 확인 버튼만
                # 반복해 누르게 만들지 않는다.
                self._set_status(self.t["ready"])
                self._show_banner(errors.describe(payload, self.t))

        self.worker.submit(fn, done)

    @staticmethod
    def _enable(btn, on: bool) -> None:
        btn.state(["!disabled"] if on else ["disabled"])

    @staticmethod
    def make_modal(win: tk.Toplevel, parent: tk.Misc) -> None:
        """창을 모달로 만든다 — 닫기 전까지 parent(메인 창) 입력을 차단한다.

        grab_set은 창이 아직 보이지 않으면 TclError(window not viewable)를 낼 수
        있으므로, 보일 때까지 지연 재시도한다. 창이 닫히면 grab은 자동 해제된다.
        """
        win.transient(parent)

        def _grab() -> None:
            try:
                win.grab_set()
            except tk.TclError:
                win.after(50, _grab)

        win.after(0, _grab)


def _hide_console_if_frozen() -> None:
    """프로즌(PyInstaller) Windows exe로 GUI를 띄울 때 콘솔 창을 숨긴다.

    콘솔 빌드라 CLI 출력은 유지하되, GUI 더블클릭 시 함께 뜨는 cmd 창만 감춘다.
    소스 실행(개발)에서는 사용자의 터미널을 숨기지 않도록 frozen일 때만 동작.
    """
    import sys

    if not getattr(sys, "frozen", False) or os.name != "nt":
        return
    try:
        import ctypes

        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:  # noqa: BLE001 — 콘솔 숨김 실패는 무시
        pass


def _initial_config(config_path: str | None) -> str | None:
    """열 설정: 인자 → 직전에 쓴 것 → 기본 폴더에 있는 것(설정 기억이 사라진 경우)."""
    if config_path or (config_path := prefs.last_config()):
        return config_path
    default = os.path.join(actions.default_base_dir(), "config.json")
    return default if os.path.isfile(default) else None


def run_gui(config_path: str | None, *, background: bool = False) -> int:
    """GUI를 실행한다 (블로킹). 이미 실행 중이면 그 창을 띄우고 1을 반환한다.

    GUI가 여러 개 뜨면 같은 스토리지를 다투고 각자 daemon을 감독하려 들어 서로의
    판단을 무너뜨린다. background(자동 시작)면 창을 띄우지 않고 트레이에서 시작한다.
    """
    from stardustlib.single_instance import InstanceLock, gui_lock_path, request_focus

    lock = InstanceLock(gui_lock_path())
    if not lock.acquire():
        pid = lock.holder().get("pid")
        logger.info("StardustFS GUI가 이미 실행 중입니다 (pid=%s)", pid)
        if not background:
            request_focus(lock.path)  # 먼저 뜬 창을 앞으로 끌어올린다
        return 1

    _hide_console_if_frozen()
    autostart.refresh()  # exe를 옮겼으면 자동 시작 경로를 맞춘다
    root = tk.Tk()
    try:
        app = StardustApp(root, _initial_config(config_path), instance_lock=lock,
                          background=background)
        root.after(400, app.resume_setup)  # 연결이 덜 끝났으면 이어서 진행
        root.mainloop()
    finally:
        lock.release()
    return 0
