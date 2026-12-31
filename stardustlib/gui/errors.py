"""예외를 화면 문구로 바꾼다 — 원인과 다음 행동을 사용자 언어로 알린다.

라이브러리 예외의 원문(HTTP 상태, 영어 네트워크 오류)은 로그에만 남기고, 분류할 수 없는
오류만 원문을 보여 준다.
"""

from __future__ import annotations

import logging

import httpx

from stardustlib.exceptions import (
    AuthenticationError,
    CoreInitError,
    EnrollmentError,
    EnrollmentRequiredError,
    HolderUnavailableError,
    InsufficientStorageError,
    InvalidServerUrlError,
    KeyBackupError,
    ServerUpdateRequiredError,
)
from stardustlib.gui.act_storage import ConfigExistsError

logger = logging.getLogger(__name__)

# device_id → 이름. 관리 패널이 기기 목록을 받을 때 채운다.
device_names: dict[str, str] = {}

_ENROLL_KEYS = {"invalid_code": "err_code", "rate_limited": "err_rate"}
_KEY_BACKUP_KEYS = {
    "wrong_password": "err_password", "conflict": "err_key_conflict",
    "network": "err_network", "no_backup": "err_no_backup",
    "mismatch": "err_key_mismatch", "unverified": "err_key_unverified",
    "data_without_backup": "key_first_pc_intro",
}


def _key_of(error) -> str | None:
    """예외에 대응하는 i18n 키. 분류할 수 없으면 None."""
    if isinstance(error, ServerUpdateRequiredError):
        return "enroll_server_update"
    if isinstance(error, InvalidServerUrlError):
        return "err_server_url"
    if isinstance(error, EnrollmentError):
        return _ENROLL_KEYS.get(error.code)
    if isinstance(error, EnrollmentRequiredError):
        return "state_enrollment_required"
    if isinstance(error, KeyBackupError):
        return _KEY_BACKUP_KEYS.get(error.code)
    if isinstance(error, AuthenticationError):
        network = isinstance(error.__cause__, httpx.TransportError)
        return "err_network" if network else "err_server"
    if isinstance(error, httpx.TransportError):
        return "err_network"
    if isinstance(error, ConfigExistsError):
        return "err_config_exists"
    if isinstance(error, InsufficientStorageError):
        return "err_no_space"
    if isinstance(error, CoreInitError):
        return "err_core"
    return None


def describe(error, t: dict) -> str:
    """오류를 화면에 보일 한 문장으로 바꾼다(문자열은 그대로)."""
    if isinstance(error, str):
        return error
    logger.warning("GUI 작업 실패: %s: %s", type(error).__name__, error)
    key = _key_of(error)
    if key is not None:
        return t[key].format(msg=error)
    if isinstance(error, HolderUnavailableError):
        name = device_names.get(error.holder) or t["unknown_device"]
        return t["err_holder_offline"].format(device=name)
    return str(error) or type(error).__name__
