"""설정 진입과 기기 연결(등록 코드 → 암호화 암호).

연결은 두 단계다. 먼저 등록 코드 한 칸만 받고(서버 주소·저장 위치는 '고급'), 코드가
확인되면 서버의 키 백업 유무로 '새 암호 만들기'(첫 기기)와 '기존 암호 입력'(추가 기기)을
고른다. 코드는 1회용이지만 암호 단계는 몇 번이든 다시 할 수 있고, 앱을 닫아도 다음
실행에서 이어진다. 연결 해제·암호 변경은 account_ops가 맡는다. StardustApp에 믹스인으로
결합한다.
"""

from __future__ import annotations

import logging
import socket
from tkinter import filedialog, messagebox

from stardustlib import autostart
from stardustlib.gui import actions, errors, prefs
from stardustlib.gui.widgets.form_dialog import (
    BOOL,
    DIR,
    PASSWORD,
    Field,
    FormDialog,
)
from stardustlib.key_setup import MIN_PASSWORD_LEN

logger = logging.getLogger(__name__)

DEFAULT_SERVER_URL = "https://stardustfs.noizze.net"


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
            Field("server", t["nc_server"], initial=DEFAULT_SERVER_URL),
            Field("device", t["nc_device"], initial=socket.gethostname(),
                  required=True),
        )

        def submit(values, dlg) -> None:
            def make():
                from stardustlib.enrollment import normalise_server_url

                url = values["server"] and normalise_server_url(values["server"])
                return actions.create_config(
                    values["base"], url or None, values["device"])

            def done(ok, payload):
                self._set_status(t["ready"])
                if not ok:
                    dlg.error(errors.describe(payload, t))
                    return
                dlg.close()
                self._adopt_config(payload)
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
            self.resume_setup()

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

    def resume_setup(self) -> None:
        """연결이 끝나지 않았으면 남은 단계의 창을 연다(첫 실행, 중간에 닫은 경우)."""
        state = actions.setup_state(self.config_path)
        if state == "key":
            self._setup_key()
        elif state != "ready":
            self._enroll()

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

        미등록이면 '이 PC 연결', 등록 상태면 기기 이름과 '연결 해제'를 보여준다.
        상시 비활성 버튼을 두지 않는다.
        """
        btn = getattr(self, "account_btn", None)
        if btn is None:
            return
        logged = self._logged_in()
        self._enable(btn, True)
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

    # --- 1단계: 등록 코드 ---

    def _enroll(self) -> None:
        """등록 코드를 받아 이 PC를 등록한다. 설정이 없으면 기본 위치에 함께 만든다."""
        t = self.t
        cfg = self.config_path
        fields = [
            Field("code", t["enroll_code"], required=True),
            Field("server", t["enroll_server"], required=True, advanced=True,
                  initial=self._current_server_url() or DEFAULT_SERVER_URL),
        ]
        if not cfg:
            fields.append(Field(
                "base", t["enroll_base"], DIR, required=True, advanced=True,
                initial=actions.default_base_dir(), pick_title=t["enroll_base"]))

        def submit(values, dlg) -> None:
            def work():
                if cfg:
                    return actions.enroll_code(cfg, values["code"], values["server"])
                return actions.connect_new(
                    values["base"], values["server"], values["code"],
                    socket.gethostname())

            def done(ok, payload):
                self._set_status(t["ready"])
                if not ok:
                    dlg.error(errors.describe(payload, t))
                    return
                dlg.close()
                if cfg:
                    self._refresh_login_state()
                else:
                    self._adopt_config(payload["config_path"])
                self._key_step(payload, payload["device_name"])

            self._set_status(t["enroll_busy"])
            self.worker.submit(work, done)

        FormDialog(self, t["enroll_title"], fields, submit, ok_label=t["enroll"],
                   intro=t["enroll_intro"],
                   note="" if cfg else t["enroll_note_base"])

    def _current_server_url(self) -> str:
        """설정의 server.url(없으면 빈 문자열) — 등록 폼 초기값."""
        from stardustlib.config_loader import ConfigLoader

        try:
            server = ConfigLoader(self.config_path).load().get("server") or {}
            return str(server.get("url") or "")
        except Exception:  # noqa: BLE001 — 초기값 조회 실패는 빈 값
            return ""

    # --- 2단계: 암호화 암호 ---

    def _open_key_menu(self) -> None:
        """메뉴 '암호화 키 설정' — 지금 단계에 맞는 창을 연다."""
        state = actions.setup_state(self.config_path)
        if state in ("no_config", "enroll"):
            self._enroll()
        elif state == "key":
            self._setup_key()
        else:
            self._restore_key()

    def _setup_key(self) -> None:
        """등록은 됐지만 키가 없는 상태에서 암호 단계를 이어 간다(서버에서 백업 유무 확인)."""
        cfg = self.config_path

        def done(ok, payload):
            self._set_status(self.t["ready"])
            if not ok:
                self._show_banner(errors.describe(payload, self.t), level="warning")
                return
            self._key_step(payload)

        self._set_status(self.t["key_checking"])
        self.worker.submit(lambda: actions.key_status(cfg), done)

    def _key_step(self, status: dict, device: str = "") -> None:
        """서버의 키 백업과 데이터, 이 PC의 키 유무로 암호 단계의 창을 고른다."""
        device = device or self.t["this_pc"]
        if status["backup_exists"]:
            self._restore_key(
                self.t["key_restore_intro"].format(device=device),
                show_replace=status["local_key"], first_setup=True)
        elif status.get("has_data") and not status["local_key"]:
            self._ask_first_pc()
        else:
            self._create_key(device)

    def _ask_first_pc(self) -> None:
        """파일은 있는데 키 백업이 없는 계정: 기존 PC에서 먼저 암호를 정하도록 안내한다.

        여기서 새 키를 만들면 기존 파일을 열 수 없는 키가 계정의 백업이 된다.
        """
        def submit(_values, dlg) -> None:
            dlg.close()
            self._setup_key()

        FormDialog(self, self.t["key_first_pc_title"], (), submit,
                   ok_label=self.t["key_first_pc_retry"],
                   intro=self.t["key_first_pc_intro"])

    def _setup_extras(self) -> tuple[list[Field], str]:
        """마지막 단계에 함께 보여 줄 자동 시작 선택과 방화벽 안내(배포본에서만)."""
        if not autostart.supported():
            return [], ""
        return [Field("autostart", self.t["autostart"], BOOL,
                      initial="1" if autostart.is_enabled() else "")], (
            self.t["key_firewall_note"])

    def _create_key(self, device: str) -> None:
        """첫 기기: 새 암호를 만들어 키를 백업한다."""
        t = self.t
        cfg = self.config_path
        extra, note = self._setup_extras()
        fields = [
            Field("key_pw", t["key_new"], PASSWORD, required=True),
            Field("key_pw2", t["key_new2"], PASSWORD, required=True), *extra]

        def submit(values, dlg) -> None:
            def done(ok, payload):
                self._set_status(t["ready"])
                if not ok and getattr(payload, "code", "") == "backup_exists":
                    # 그 사이 다른 기기가 먼저 만들었다 → 기존 암호 입력으로 바꾼다.
                    dlg.close()
                    self._restore_key(t["key_already_exists"], show_replace=False,
                                      first_setup=True)
                    return
                if not ok and getattr(payload, "code", "") == "data_without_backup":
                    dlg.close()
                    self._ask_first_pc()
                    return
                if not ok:
                    dlg.error(errors.describe(payload, t))
                    return
                dlg.close()
                self._setup_finished(t["setup_done_first"], values)

            self._set_status(t["key_busy"])
            self.worker.submit(
                lambda: actions.create_key(cfg, values["key_pw"]), done)

        FormDialog(self, t["key_create_title"], fields, submit,
                   ok_label=t["key_save"], note=note, validate=self._check_new_password,
                   intro=t["key_create_intro"].format(device=device))

    def _check_new_password(self, values: dict) -> str | None:
        """새 암호 규칙을 제출 전에 확인한다(서버에 아무것도 보내지 않는다)."""
        if len(values["key_pw"]) < MIN_PASSWORD_LEN:
            return self.t["key_too_short"]
        if values["key_pw"] != values["key_pw2"]:
            return self.t["key_differ"]
        return None

    def _restore_key(self, intro: str = "", *, show_replace: bool = True,
                     first_setup: bool = False) -> None:
        """기존 암호로 서버 백업의 키를 가져온다. 틀리면 같은 창에서 다시 받는다."""
        t = self.t
        if not self.config_path:
            self._show_banner(t["need_config"], level="warning")
            return
        cfg = self.config_path
        extra, note = self._setup_extras() if first_setup else ([], "")
        fields = [Field("key_pw", t["restore_key_pw"], PASSWORD, required=True)]
        if show_replace:
            fields.append(Field("replace", t["restore_key_replace"], BOOL))
        fields += extra

        def submit(values, dlg) -> None:
            replace = bool(values.get("replace"))
            if replace and not messagebox.askyesno(
                t["restore_key_title"], t["restore_key_replace_confirm"],
                parent=dlg.win,
            ):
                dlg.busy(False)
                return

            def done(ok, payload):
                self._set_status(t["ready"])
                if not ok and getattr(payload, "code", "") == "no_backup":
                    dlg.close()
                    self._create_key(t["this_pc"])
                    return
                if not ok:
                    dlg.error(errors.describe(payload, t))
                    return
                dlg.close()
                self._setup_finished(
                    t["setup_done_next"] if first_setup else t["restore_key_ok"],
                    values)

            self._set_status(t["restore_key_busy"])
            self.worker.submit(
                lambda: actions.restore_key(cfg, values["key_pw"], replace), done)

        title = t["key_restore_title"] if first_setup else t["restore_key_title"]
        FormDialog(self, title, fields, submit, ok_label=t["restore_key_ok_btn"],
                   intro=intro, note=note)

    def _setup_finished(self, message: str, values: dict) -> None:
        """키까지 준비됨: 동기화를 새 자격증명으로 시작하고 다음 행동을 배너로 남긴다."""
        self._restart_daemon()
        self._refresh_login_state()
        self.refresh()
        self._refresh_mgmt()
        self._show_banner(message, level="info")
        if "autostart" in values and values["autostart"] != autostart.is_enabled():
            self._set_autostart(values["autostart"])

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
