"""Windows 로그인 시 자동 시작 — 현재 사용자 Run 키(관리자 권한 불필요).

배포본은 설치 과정이 없는 단일 exe라 사용자가 파일을 옮길 수 있다. 등록 값에는 현재 exe
경로를 쓰고, 앱을 열 때 refresh()로 경로를 맞춘다. 기본은 꺼짐이며 끄면 값을 지운다.
작업 관리자에서 끈 상태(StartupApproved)는 존중한다 — 앱을 열었다고 다시 켜지 않는다.
"""

from __future__ import annotations

import logging
import os
import sys

try:
    import winreg
except ImportError:  # Windows가 아님
    winreg = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

VALUE_NAME = "StardustFS"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
)


def supported() -> bool:
    """배포본 exe(Windows)에서만 쓴다. 소스 실행은 대상 exe가 없다."""
    return winreg is not None and os.name == "nt" and bool(
        getattr(sys, "frozen", False))


def command() -> str:
    """등록할 명령 — 창 없이 트레이에서 시작한다."""
    return f'"{sys.executable}" gui --background'


def _read(key_path: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            return winreg.QueryValueEx(key, VALUE_NAME)[0]
    except OSError:
        return None


def _delete(key_path: str) -> None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, VALUE_NAME)
    except FileNotFoundError:
        pass  # 이미 없음


def _write_run() -> None:
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command())


def is_enabled() -> bool:
    """등록돼 있고 작업 관리자에서 끄지 않았는지."""
    if not supported() or not _read(RUN_KEY):
        return False
    approved = _read(APPROVED_KEY)
    # 첫 바이트가 홀수면 사용자가 작업 관리자/설정에서 끈 상태다.
    return not (isinstance(approved, bytes) and approved and approved[0] & 1)


def set_enabled(on: bool) -> None:
    """자동 시작을 켜거나 끈다. 끄면 등록 값을 모두 지운다.

    Raises:
        OSError: 레지스트리 접근이 거부됨(회사 정책 등).
    """
    if on:
        _write_run()
    else:
        _delete(RUN_KEY)
    _delete(APPROVED_KEY)
    logger.info("자동 시작 %s", "켜짐" if on else "꺼짐")


def refresh() -> None:
    """등록된 경로가 지금 exe와 다르면 고친다(꺼져 있으면 아무것도 하지 않는다)."""
    if not supported():
        return
    current = _read(RUN_KEY)
    if not current or current == command():
        return
    try:
        _write_run()
        logger.info("자동 시작 경로를 현재 실행 파일로 갱신했습니다")
    except OSError as e:
        logger.warning("자동 시작 경로 갱신 실패: %s", e)
