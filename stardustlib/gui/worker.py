"""GUI 워커 스레드 / 결과 큐 브리지.

Tkinter는 단일 스레드이고 위젯은 메인 스레드에서만 갱신해야 하므로, 블로킹/네트워크
작업은 단일 워커 스레드에서 순차 실행하고 결과를 큐로 메인 스레드에 전달한다.
모든 코어 작업이 같은 워커 스레드에서 실행되므로 sqlite 스레드 제약도 만족한다.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


class Worker:
    """단일 백그라운드 스레드에서 작업을 순차 실행한다."""

    def __init__(self) -> None:
        self._tasks: queue.Queue = queue.Queue()
        self._results: queue.Queue = queue.Queue()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="stardust-gui-worker"
        )
        self._thread.start()

    def submit(
        self, fn: Callable[[], Any], on_done: Callable[[bool, Any], None]
    ) -> None:
        """작업 fn을 큐잉한다. 완료 시 on_done(ok, result_or_exc)이 메인 스레드에서
        호출된다(poll을 통해)."""
        self._tasks.put((fn, on_done))

    def _run(self) -> None:
        while True:
            fn, on_done = self._tasks.get()
            try:
                result = fn()
                self._results.put((on_done, True, result))
            except BaseException as e:  # noqa: BLE001 — UI에 전달
                # SystemExit 등도 결과로 넘긴다. 여기서 빠져나가면 스레드가 조용히
                # 끝나 이후의 모든 작업(등록 포함)이 응답하지 않는다.
                if not isinstance(e, Exception):
                    logger.error("GUI 작업이 비정상 종료 신호를 냈습니다: %r", e)
                self._results.put((on_done, False, e))

    def poll(self) -> None:
        """메인 스레드(Tk)에서 주기 호출. 완료된 결과의 콜백을 실행한다.

        콜백 하나가 실패해도 나머지 결과와 다음 주기 호출은 계속한다.
        """
        while True:
            try:
                on_done, ok, payload = self._results.get_nowait()
            except queue.Empty:
                return
            try:
                on_done(ok, payload)
            except Exception as e:  # noqa: BLE001 — 폴링 루프를 지킨다
                logger.error("GUI 결과 처리 실패: %s", e, exc_info=True)
