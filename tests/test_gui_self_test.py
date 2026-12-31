"""배포본 점검 명령(`gui --self-test`)이 빠진 구성 요소를 실제로 잡아내는지 확인한다."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# argv[1] 모듈이 없는 배포본을 흉내 낸다(빈 값이면 정상).
_RUN = """
import sys
if sys.argv[1]:
    sys.modules[sys.argv[1]] = None
from stardustlib.gui.self_test import run_self_test
sys.exit(run_self_test())
"""


@pytest.mark.skipif(os.name != "nt", reason="Windows 배포본 점검")
@pytest.mark.parametrize("missing", ["", "tkinter", "sv_ttk", "pystray", "PIL.ImageTk"])
def test_self_test_detects_missing_parts(tmp_path, missing):
    pytest.importorskip("tkinter")
    result = subprocess.run(
        [sys.executable, "-c", _RUN, missing], cwd=_ROOT, timeout=60,
        capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "LOCALAPPDATA": str(tmp_path), "PYTHONUTF8": "1"},
    )
    if missing:
        assert result.returncode == 1 and "GUI self-test: FAILED" in result.stdout
        assert missing in result.stdout
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "GUI self-test: OK" in result.stdout
