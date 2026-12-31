"""창 표시, 단일 인스턴스, 시스템 트레이, 종료. StardustApp에 믹스인으로 결합한다."""

from __future__ import annotations

import logging
import threading
from tkinter import messagebox

from stardustlib.gui import actions, prefs, tray

logger = logging.getLogger(__name__)


class WindowOpsMixin:
    """창을 보이고 숨기고 끝내는 동작."""

    # --- 창 표시 / 단일 인스턴스 ---

    def _instance_poll(self) -> None:
        """단일 인스턴스 heartbeat 갱신 + 두 번째 실행의 포커스 요청 처리.

        갱신이 멈추면(창이 얼어붙으면) 락이 stale이 되어 새 인스턴스가 뜬다 —
        응답하지 않는 창을 붙들고 사용자를 막지 않기 위한 의도된 동작이다.
        """
        from stardustlib.single_instance import (
            BEAT_INTERVAL_SECONDS,
            consume_focus_request,
        )

        lock = self._instance_lock
        if lock is None:
            return
        lock.beat()
        if consume_focus_request(lock.path):
            logger.info("두 번째 실행 요청 — 기존 창을 앞으로 올립니다")
            self._show_window()
        self.root.after(int(BEAT_INTERVAL_SECONDS * 1000), self._instance_poll)

    def _show_window(self) -> None:
        """트레이로 숨었거나 최소화된 창을 다시 보여주고 앞으로 올린다."""
        try:
            self.root.deiconify()
        except Exception:  # noqa: BLE001 — 이미 표시 중이면 무시
            pass
        self._bring_to_front()

    def _bring_to_front(self) -> None:
        """시작 시 창을 화면 앞으로 올려 포커스한다(일시적 topmost 후 해제)."""
        try:
            self.root.deiconify()
            self.root.update_idletasks()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(300, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
            # 진단: 창이 안 보인다는 신고 시 위치/화면을 로그로 확인한다.
            logger.info(
                "GUI 창 표시: geometry=%s screen=%dx%d state=%s",
                self.root.winfo_geometry(),
                self.root.winfo_screenwidth(), self.root.winfo_screenheight(),
                self.root.state(),
            )
        except Exception as e:  # noqa: BLE001 — 플랫폼별 실패는 무시
            logger.warning("창 포그라운드 실패: %s", e)

    # --- 트레이 / 종료 ---

    def _setup_tray(self) -> None:
        self.tray_icon = tray.build_icon(
            self.t["app_title"],
            lambda: self.t["tray_open"],
            lambda: self.t["tray_quit"],
            lambda: self.root.after(0, self._show_window),
            lambda: self.root.after(0, self._quit),
        )
        if self.tray_icon is not None:
            threading.Thread(
                target=self.tray_icon.run, daemon=True, name="stardust-tray"
            ).start()
            # 창 닫기(X) → 트레이로 숨김(종료 아님)
            self.root.protocol("WM_DELETE_WINDOW", self._hide_window)
        else:
            # 트레이 미사용(pystray/Pillow 미설치 등): 창 닫기 = 종료. 사유를 노출.
            self.root.protocol("WM_DELETE_WINDOW", self._quit)
            why = tray.reason()
            logger.warning(
                "시스템 트레이 비활성(%s). 창 닫기=종료. 트레이를 쓰려면 "
                "pystray/Pillow 설치: pip install -r requirements.txt", why,
            )
            self.root.after(
                600, lambda: self._set_status(self.t["tray_disabled_hint"])
            )

    def _hide_window(self) -> None:
        """창 닫기(X) → 트레이로 숨김. 처음 한 번은 숨기기 전에 그 사실을 알린다.

        숨긴 뒤에 창 안에 띄우는 안내는 보이지 않으므로 확인 창으로 먼저 알린다.
        """
        if not prefs.flag("tray_hint_shown"):
            prefs.save(tray_hint_shown=True)
            messagebox.showinfo(
                self.t["app_title"], self.t["tray_hint"], parent=self.root)
        self.root.withdraw()

    def _quit(self) -> None:
        # 종료 시 daemon도 정지(센티넬만 즉시 생성, 대기 없음 — daemon이 ~1초 내 종료).
        if self.config_path:
            try:
                actions.daemon_signal_stop(self.config_path)
            except Exception:  # noqa: BLE001
                pass
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:  # noqa: BLE001
                pass
        self.root.destroy()
