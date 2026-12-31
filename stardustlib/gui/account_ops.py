"""연결 해제, 암호화 암호 변경, 자동 시작 설정. StardustApp에 믹스인으로 결합한다."""

from __future__ import annotations

import logging
from tkinter import messagebox

from stardustlib import autostart
from stardustlib.gui import actions, errors
from stardustlib.gui.widgets.form_dialog import PASSWORD, Field, FormDialog

logger = logging.getLogger(__name__)


class AccountOpsMixin:
    """연결된 뒤의 계정·키·시작 설정."""

    def _logout(self) -> None:
        """이 PC의 등록을 해제한다. 되돌리려면 웹에서 새 코드가 필요하므로 먼저 묻는다."""
        cfg = self.config_path
        if not messagebox.askyesno(
            self.t["logout"], self.t["logout_confirm"], icon="warning",
            default="no", parent=self.root,
        ):
            return

        def work():
            actions.daemon_signal_stop(cfg)  # 해제한 기기가 계속 동기화하지 않게
            actions.logout(cfg)

        def done(_r):
            self._refresh_login_state()
            self.refresh()  # 목록 숨김
            self._refresh_mgmt()
            self._set_result(self.t["logout_ok"])

        self._submit(work, done, self.t["logout_busy"])

    def _change_password(self) -> None:
        """암호화 암호를 바꾼다. 현재 암호를 비우면 이 PC의 키로 다시 백업한다."""
        t = self.t
        cfg = self.config_path
        if actions.setup_state(cfg) != "ready" or not self._logged_in():
            self.resume_setup()
            return
        fields = (
            Field("old_pw", t["change_pw_old"], PASSWORD),
            Field("key_pw", t["key_new"], PASSWORD, required=True),
            Field("key_pw2", t["key_new2"], PASSWORD, required=True),
        )

        def submit(values, dlg) -> None:
            if not values["old_pw"] and not messagebox.askyesno(
                t["change_pw_title"], t["change_pw_forgot_confirm"], parent=dlg.win,
            ):
                dlg.busy(False)
                return

            def done(ok, payload):
                self._set_status(t["ready"])
                if not ok:
                    dlg.error(errors.describe(payload, t))
                    return
                dlg.close()
                self._show_banner(t["change_pw_ok"], level="info")

            self._set_status(t["change_pw_busy"])
            self.worker.submit(
                lambda: actions.change_password(
                    cfg, values["old_pw"], values["key_pw"]), done)

        FormDialog(self, t["change_pw_title"], fields, submit,
                   intro=t["change_pw_intro"], validate=self._check_new_password)

    def _set_autostart(self, on: bool) -> None:
        """자동 시작을 켜거나 끄고 결과를 알린다."""
        try:
            autostart.set_enabled(on)
        except OSError as e:
            self._show_banner(errors.describe(e, self.t))
        else:
            self._set_result(self.t["autostart_on" if on else "autostart_off"])
        self._build_menu()  # 메뉴의 체크 표시를 실제 상태에 맞춘다
