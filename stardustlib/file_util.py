"""파일 헬퍼 — 프로세스 수명에 묶인 배타 락, 원자적 JSON 저장."""

from __future__ import annotations

import json
import logging
import os
import time

logger = logging.getLogger(__name__)

_REPLACE_ATTEMPTS = 5
_REPLACE_WAIT = 0.1


def try_lock(path: str) -> int | None:
    """락 파일을 잡고 fd를 반환한다. 다른 프로세스가 쥐고 있으면 None.

    fd를 연 채로 두는 것이 '살아 있음'의 증거다. 프로세스가 어떻게 끝나든 OS가 fd를
    닫으므로, 남은 파일은 다음 호출이 회수하고 살아 있는 락은 회수되지 않는다. 시각이나
    pid로 추정하지 않는다.
    """
    if os.name == "nt":
        # 열려 있는 파일은 지울 수 없다. 지워졌다면 주인이 없는 락이다. 이전 버전도
        # 잡는 동안 fd를 열어 두므로 함께 실행돼도 서로의 락을 빼앗지 않는다.
        for _ in range(2):
            try:
                return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    os.remove(path)
                    logger.info("주인 없는 락 파일을 회수했습니다: %s", path)
                except OSError:
                    return None
            except PermissionError:  # 다른 프로세스가 지우는 중
                return None
        return None

    import fcntl

    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.path.samestat(os.fstat(fd), os.stat(path)):
            return fd
    except OSError:  # 다른 프로세스가 쥐고 있거나, 여는 사이 이전 주인이 지웠다
        pass
    os.close(fd)
    return None


def unlock(path: str, fd: int) -> None:
    """try_lock이 준 락을 놓고 파일을 지운다."""
    if os.name != "nt":  # 놓기 전에 지워야 다음 주인의 파일을 지우지 않는다
        _remove_quietly(path)
        os.close(fd)
        return
    os.close(fd)
    _remove_quietly(path)  # 그 사이 다른 프로세스가 잡았으면 지워지지 않는다


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def write_json_atomic(path: str, data: dict) -> None:
    """임시 파일에 다 쓴 뒤 교체한다. 중간에 끝나도 기존 파일이 잘리지 않는다."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(_REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: 다른 프로세스가 읽는 중
                if attempt == _REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(_REPLACE_WAIT)
    except BaseException:
        _remove_quietly(tmp)
        raise
