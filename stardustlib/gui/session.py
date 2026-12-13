"""설정 파일 선택·생성과 기기 등록/해제·키 복원.

설정이 없을 때 새로 만드는 경로(닭-달걀 해소)와, 등록 상태에 따른 계정 버튼
표시를 다룬다. 기기는 웹에서 받은 1회용 등록 코드로 등록한다(계정 비밀번호 없음). 입력은 공용 폼 다이얼로그로 한 창에서 받는다 — 입력 창을 연달아
띄우면 중간에 취소했을 때 처음부터 다시 해야 하고, 실패 사유를 입력값과 함께 보여줄
자리가 없다. StardustApp에 믹스인으로 결합한다.
"""

from __future__ import annotations

import logging
import socket
from tkinter import filedialog, messagebox

from stardustlib.gui import actions, prefs
from stardustlib.gui.widgets.form_dialog import (
    BOOL,
    DIR,
    PASSWORD,
    Field,
    FormDialog,
)

logger = logging.getLogger(__name__)


class SessionMixin:
    """설정 진입 + 인증."""

    # --- 설정 ---

    def _new_config(self) -> None:
        """폴더·서버·디바이스 이름을 한 창에서 받아 설정을 만든다.

        키는 여기서 정하지 않는다. 서버가 있으면 기기 등록 때 서버 응답으로 결정한다.
        """
        t = self.t
        fields = (
            Field("base", t["nc_pick_dir"], DIR, required=True,
                  pick_title=t["nc_pick_dir"]),
            Field("server", t["nc_server"],
                  initial="https://stardustfs.noizze.net"),
            Field("device", t["nc_device"], initial=socket.gethostname(),
                  required=True),
        )

        def submit(values, dlg) -> None:
            def make():
                return actions.create_config(
                    values["base"], values["server"] or None, values["device"],
                )

            def done(ok, payload):
                if not ok:
                    dlg.error(str(payload))
                    return
                dlg.close()
                self._adopt_config(payload)
                self._set_status(t["nc_done"])
                # 첫 설정 직후 곧바로 등록 창을 이어서 연다(서버가 있고 미등록일 때).
                if values["server"] and not self._logged_in():
                    self._enroll()

            self._set_status(t["nc_busy"])
            self.worker.submit(make, done)

        FormDialog(self, t["new_config"], fields, submit)

    def _choose_config(self) -> None:
        path = filedialog.askopenfilename(
            title=self.t["choose_config"],
            filetypes=[("JSON", "*.json"), ("*", "*.*")],
        )
        if path:
            self._adopt_config(path)

    def _adopt_config(self, path: str) -> None:
        """설정 파일을 현재 설정으로 채택하고 화면을 처음부터 다시 읽는다."""
        self.config_path = path
        prefs.save(config_path=path)  # 다음 더블클릭 실행에서 바로 이어 쓴다
        self._update_title()
        self._set_vpath("/")
        self._daemon_restart_until = 0.0  # 새 설정 → 즉시 감독 시작
        self.worker.submit(lambda: actions.invalidate(None), lambda *_a: None)
        self.refresh()
        self._refresh_daemon()
        self._refresh_login_state()

    def first_run_guide(self) -> None:
        """설정이 없는 첫 실행: 새 설정 창을 바로 열어 등록까지 이어지게 한다."""
        if not self.config_path:
            self._new_config()

    # --- 인증 ---

    def _logged_in(self) -> bool:
        if not self.config_path:
            return False
        try:
            return actions.is_logged_in(self.config_path)
        except Exception:  # noqa: BLE001
            return False

    def _refresh_login_state(self) -> None:
        """등록 여부에 따라 계정 버튼의 라벨·동작을 바꾼다.

        미등록이면 '기기 등록', 등록 상태면 기기 이름과 '로그아웃'을 보여준다.
        상시 비활성 버튼을 두지 않는다.
        """
        btn = getattr(self, "account_btn", None)
        if btn is None:
            return
        logged = self._logged_in()
        self._enable(btn, bool(self.config_path))
        btn.config(text=self.t["logout"] if logged else self.t["enroll"],
                   command=self._logout if logged else self._enroll)
        label = actions.account_label(self.config_path) if logged else ""
        self.account_label.config(text=label or "")
        self._show_client_problems()

    def _show_client_problems(self) -> None:
        """사용자 조치가 필요한 상태(재등록/키 없음/키 불일치/쓰기 거부)를 배너로 알린다.

        색에만 기대지 않도록 문구에 조치를 직접 적는다(접근성).
        """
        codes = tuple(actions.client_problems(self.config_path))
        if codes == getattr(self, "_shown_problems", ()):
            return  # 같은 상태를 주기마다 다시 쌓지 않는다
        self._shown_problems = codes
        for code in codes:
            self._show_banner(self.t["state_" + code], level="warning")

    def _enroll(self) -> None:
        """등록 코드·서버 URL·키 백업 암호를 한 창에서 받아 기기를 등록한다."""
        t = self.t
        if not self.config_path:
            self._show_banner(t["need_config"], level="warning")
            return
        fields = (
            Field("server", t["enroll_server"],
                  initial=self._current_server_url()),
            Field("code", t["enroll_code"], required=True),
            Field("key_pw", t["enroll_keypw"], PASSWORD, required=True),
            Field("key_pw2", t["enroll_keypw2"], PASSWORD),
        )

        def submit(values, dlg) -> None:
            cfg = self.config_path

            def done(ok, payload):
                if not ok:
                    dlg.error(self._enroll_error_text(payload))
                    return
                dlg.close()
                self._after_enroll(payload)

            self._set_status(t["enroll_busy"])
            self.worker.submit(
                lambda: actions.enroll(
                    cfg, values["code"], values["server"] or None,
                    values["key_pw"], values["key_pw2"],
                ),
                done,
            )

        FormDialog(self, t["enroll_title"], fields, submit, ok_label=t["enroll"])

    def _current_server_url(self) -> str:
        """설정의 server.url(없으면 빈 문자열) — 등록 폼 초기값."""
        from stardustlib.config_loader import ConfigLoader

        try:
            server = ConfigLoader(self.config_path).load().get("server") or {}
            return str(server.get("url") or "")
        except Exception:  # noqa: BLE001 — 초기값 조회 실패는 빈 값
            return ""

    def _enroll_error_text(self, error) -> str:
        from stardustlib.exceptions import ServerUpdateRequiredError

        if isinstance(error, ServerUpdateRequiredError):
            return self.t["enroll_server_update"]
        return str(error)

    def _after_enroll(self, result: dict) -> None:
        """등록 직후: daemon을 온라인으로 다시 띄우고, 키 단계 실패면 '키 복원'을 잇는다."""
        self._restart_daemon()
        if result.get("key_error"):
            self._show_banner(
                self.t["enroll_key_failed"].format(reason=result["key_error"]),
                level="warning",
            )
            self._after_login("")
            self._restore_key()
            return
        self._after_login(
            self.t["enroll_ok"].format(device=result.get("device_id", ""))
        )

    def _restore_key(self) -> None:
        """서버 키 백업에서 키를 복원한다(키 백업 암호만 입력, 저장하지 않음)."""
        t = self.t
        if not self.config_path:
            self._show_banner(t["need_config"], level="warning")
            return
        fields = (
            Field("key_pw", t["restore_key_pw"], PASSWORD, required=True),
            Field("replace", t["restore_key_replace"], BOOL),
        )

        def submit(values, dlg) -> None:
            cfg = self.config_path
            replace = bool(values["replace"])
            if replace and not messagebox.askyesno(
                t["restore_key_title"], t["restore_key_replace_confirm"],
                parent=dlg.win,
            ):
                dlg.busy(False)
                return

            def done(ok, payload):
                if not ok:
                    dlg.error(str(payload))
                    return
                dlg.close()
                self._set_status(t["restore_key_ok"].format(result=payload))
                self._refresh_login_state()
                self._restart_daemon()

            self._set_status(t["restore_key_busy"])
            self.worker.submit(
                lambda: actions.restore_key(cfg, values["key_pw"], replace), done
            )

        FormDialog(self, t["restore_key_title"], fields, submit,
                   ok_label=t["restore_key"])

    def _restart_daemon(self) -> None:
        """등록·키 복원 뒤 daemon을 새 자격증명/키로 다시 시작시킨다.

        daemon은 기동 때 한 번만 토큰과 키를 읽으므로 등록 전에 뜬 오프라인 daemon은
        그대로면 동기화를 시작하지 않는다. 정지 신호만 보내면 감독 루프(5초 폴링)가
        쿨다운 없이 즉시 새로 띄운다. 꺼져 있던 경우에도 쿨다운만 풀어 곧 시작된다.
        """
        cfg = self.config_path
        if not cfg:
            return
        self._daemon_restart_until = 0.0
        self.worker.submit(
            lambda: actions.daemon_signal_stop(cfg), lambda *_a: None
        )

    def _after_login(self, msg: str) -> None:
        self._set_status(msg)
        self._refresh_login_state()
        self.refresh()  # 로그인 후 파일 목록 표시

    def _logout(self) -> None:
        cfg = self.config_path

        def done(_r):
            self._set_status(self.t["logout_ok"])
            self._refresh_login_state()
            self.refresh()  # 로그아웃 후 목록 숨김

        self._submit(lambda: actions.logout(cfg), done, self.t["logout_busy"])
