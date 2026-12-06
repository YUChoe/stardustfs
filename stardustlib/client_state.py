"""클라이언트 오류 상태 파일.

데몬/CLI가 GUI에 알려야 하는 "사용자 조치가 필요한 상태"를 ``{metadata_db}.clientstate.json``
에 기록한다. 토큰·키 같은 비밀은 절대 담지 않고 상태 코드와 사유만 둔다.

상태 항목
- ``enrollment``: ``"required"`` (기기 폐기/refresh 거부 → 재등록 필요). 정상이면 항목 없음.
- ``key``: ``"missing"`` (키 파일 없음 → 키 복원 필요) 또는 ``"mismatch"`` (서버 메타데이터와
  로컬 키 불일치 → 동기화 중단). 정상이면 항목 없음.
- ``sync``: 서버가 메타데이터 쓰기를 구조적으로 거부함(``precondition_required`` 428,
  ``mode_mismatch`` 409). 성공한 동기화가 지운다.
"""

from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger(__name__)

ENROLLMENT = "enrollment"
KEY = "key"
SYNC = "sync"


def _path(metadata_db: str) -> str:
    return metadata_db + ".clientstate.json"


def read_state(metadata_db: str) -> dict:
    """상태를 읽는다. 파일이 없거나 손상됐으면 빈 dict."""
    try:
        with open(_path(metadata_db), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def set_state(metadata_db: str, name: str, value: str | None, reason: str = "") -> None:
    """상태 항목을 설정한다. value가 None이면 해당 항목을 지운다(실패는 무시)."""
    data = read_state(metadata_db)
    if value is None:
        if name not in data:
            return
        data.pop(name, None)
        data.pop(name + "_reason", None)
    else:
        data[name] = value
        data[name + "_reason"] = reason
    path = _path(metadata_db)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as e:
        logger.warning("클라이언트 상태 기록 실패: %s", e)
