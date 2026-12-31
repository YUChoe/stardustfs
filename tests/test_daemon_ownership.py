"""daemon은 저장소마다 하나만 뜬다 — 온라인 복구 재시작과 heartbeat 중단 포함."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time

import pytest

import stardustfs
from stardustlib import auth_client, daemon, online_recovery
from stardustlib.config_loader import ConfigLoader
from stardustlib.credential_store import CredentialStore, file_lock
from stardustlib.exceptions import AuthenticationError
from stardustlib.gui.act_storage import create_config

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _python(code: str, *args: str) -> str:
    """다른 프로세스에서 실행하고 표준 출력을 돌려준다."""
    return subprocess.run(
        [sys.executable, "-c", code, *args], cwd=_ROOT, timeout=60, check=True,
        capture_output=True, text=True, encoding="utf-8",
    ).stdout.strip()


_CLAIM = "import sys; from stardustlib import daemon; print(daemon.claim(sys.argv[1]))"


@pytest.fixture
def offline_daemon(tmp_path, monkeypatch):
    """서버 없이 시작해 곧 복구되는 daemon. online(config)이 온라인 기동을 대신한다."""
    path = create_config(str(tmp_path / "pc"), "https://127.0.0.1:1", "pc",
                         generate_key=True, p2p_port=39217)
    config = ConfigLoader(path).load()
    db = config["metadata_db"]
    CredentialStore(db).save({
        "version": 2, "device_id": "d", "access_token": "x", "refresh_token": "y",
        "access_expires_at": 9e12, "user_id": "u"})
    monkeypatch.setattr(daemon, "_TICK_SECONDS", 0.05)

    class Recovery:
        """복구에 바로 성공하는 매니저."""

        def __init__(self, *_a, on_recovered=None, **_k):
            self._done = on_recovered

        async def start(self):
            asyncio.get_running_loop().call_later(0.1, self._done)

        async def stop(self):
            pass

    monkeypatch.setattr(online_recovery, "OnlineRecoveryManager", Recovery)
    calls: list[int] = []

    def run(online) -> int:
        async def token(_self):
            calls.append(1)
            if len(calls) > 1:
                online(db)
            raise AuthenticationError("offline")

        monkeypatch.setattr(auth_client.AuthClient, "get_valid_token", token)
        stardustfs._run_daemon(path)
        return len(calls)

    run.db = db
    run.monkeypatch = monkeypatch
    return run


def test_ownership_is_kept_while_restarting_online(offline_daemon):
    seen = []

    def online(db):
        seen.append((daemon.read_status(db)["running"], _python(_CLAIM, db)))
        daemon.signal_stop(db)  # 재시작 중에 온 정지 요청도 사라지지 않는다

    assert offline_daemon(online) == 2
    assert seen == [(True, "False")]
    assert not os.path.exists(daemon._control_path(offline_daemon.db))
    assert _python(_CLAIM, offline_daemon.db) == "True"  # 끝난 뒤에는 새로 뜰 수 있다


def test_stop_wins_over_recovery(offline_daemon):
    """복구와 정지가 겹치면 다시 시작하지 않는다."""
    original = stardustfs._build_core

    def build(config, **kw):
        pool, *rest = original(config, **kw)
        close = pool.close_local_sources

        def closing():  # 복구가 끝나 정리하는 동안 정지 요청이 온다
            daemon.signal_stop(offline_daemon.db)
            close()

        pool.close_local_sources = closing
        return (pool, *rest)

    offline_daemon.monkeypatch.setattr(stardustfs, "_build_core", build)
    assert offline_daemon(lambda _db: pytest.fail("다시 시작하면 안 된다")) == 1
    assert daemon.read_status(offline_daemon.db) == {"running": False, "stale": False}


def test_heartbeat_continues_during_a_long_cleanup(tmp_path, monkeypatch):
    db = str(tmp_path / "m.db")
    monkeypatch.setattr(daemon, "_TICK_SECONDS", 0.02)
    beats = []

    async def cleanup():
        for _ in range(2):
            beats.append(daemon.read_control(daemon._control_path(db))["heartbeat_age"])
            time.sleep(0.5)  # 저장소를 닫느라 이벤트 루프가 멈춘 상황

    async def main():
        done = asyncio.Event()
        done.set()
        return await daemon.serve(db, cleanup, finished=done)

    try:
        assert asyncio.run(main()) is True
        assert max(beats) < 0.4
    finally:
        daemon.release_claim(db)


def test_heartbeat_is_fresh_after_a_long_startup(tmp_path, monkeypatch):
    """기동이 길었어도 이어받은 직후 응답 없음으로 보이지 않는다(감시자의 중복 기동 방지)."""
    db = str(tmp_path / "m.db")
    monkeypatch.setattr(daemon, "_TICK_SECONDS", 0.05)
    seen = []

    async def cleanup():
        pass

    async def main():
        asyncio.get_running_loop().call_later(0.02, lambda: (
            seen.append(daemon.read_status(db)), daemon.signal_stop(db)))
        await daemon.serve(db, cleanup)

    try:
        assert daemon.claim(db)
        daemon._beacon.started = started = time.time() - 3600
        asyncio.run(main())
        assert seen[0]["running"] is True and seen[0]["started_at"] == started
    finally:
        daemon.release_claim(db)


def test_silent_but_alive_daemon_is_not_replaced(tmp_path):
    """절전 등으로 heartbeat가 끊겨도 살아 있는 daemon의 저장소는 열지 않는다."""
    db = str(tmp_path / "m.db")
    try:
        assert daemon.claim(db)
        daemon._beacon.release()
        daemon.write_control(daemon._control_path(db), 0.0, 0.0)
        assert daemon.read_status(db)["stale"] is True
        assert _python(_CLAIM, db) == "False"
    finally:
        daemon.release_claim(db)


def test_gui_does_not_start_a_second_daemon(tmp_path, monkeypatch):
    """밀려 있던 기동 작업은 그 사이 뜬 daemon을 보고 그만둔다."""
    from stardustlib.gui import act_daemon

    path = create_config(str(tmp_path / "pc"), None, "pc")
    db = ConfigLoader(path).load()["metadata_db"]
    monkeypatch.setattr(act_daemon.subprocess, "Popen",
                        lambda *_a, **_k: pytest.fail("daemon을 또 띄우면 안 된다"))
    try:
        assert daemon.claim(db)
        assert act_daemon.daemon_start(path) == os.getpid()
    finally:
        daemon.release_claim(db)


# --- 토큰 갱신 락 ---

_HOLD = """
import os, sys, time
from stardustlib.credential_store import file_lock
with file_lock(sys.argv[1]):
    print("held", flush=True)
    if sys.argv[2] == "crash": os._exit(1)
    time.sleep(60)
"""


def _holder(lock: str, mode: str) -> subprocess.Popen:
    proc = subprocess.Popen([sys.executable, "-c", _HOLD, lock, mode], cwd=_ROOT,
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc


def test_lock_left_by_a_crash_is_recovered(tmp_path):
    lock = str(tmp_path / "c.lock")
    _holder(lock, "crash").wait(timeout=30)
    assert os.path.exists(lock)
    started = time.monotonic()
    with file_lock(lock, timeout=5):
        pass
    assert time.monotonic() - started < 2 and not os.path.exists(lock)


def test_live_lock_is_never_stolen_even_if_old(tmp_path):
    lock = str(tmp_path / "c.lock")
    proc = _holder(lock, "hold")
    try:
        os.utime(lock, (1, 1))
        with pytest.raises(TimeoutError):
            with file_lock(lock, timeout=0.5):
                pass
    finally:
        proc.kill()
        proc.wait(timeout=30)
        proc.stdout.close()
    with file_lock(lock, timeout=5):  # 강제 종료 뒤에는 바로 회수된다
        pass


def test_interrupted_config_write_keeps_the_old_file(tmp_path, monkeypatch):
    from stardustlib import enrollment, file_util

    path = create_config(str(tmp_path / "pc"), None, "pc")
    before = open(path, encoding="utf-8").read()

    def crash(_fd):
        raise OSError("disk full")

    monkeypatch.setattr(file_util.os, "fsync", crash)
    with pytest.raises(OSError):
        enrollment.set_device_name(path, "new-name")
    assert open(path, encoding="utf-8").read() == before
    assert [n for n in os.listdir(tmp_path / "pc") if n.endswith(".tmp")] == []
