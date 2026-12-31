"""이 기기에 남은 마스터키를 새 암호로 다시 백업한다(암호 분실, 백업 없는 기존 계정).

이전 암호 없이 서버 백업을 덮어쓰므로, 올리기 전에 로컬 키가 서버 데이터를 실제로
복호화하는지 확인한다. 확인하지 못하면 기존 백업을 바꾸지 않는다 — 다른 키로 덮어쓰면
계정의 나머지 기기가 새로 등록할 때 데이터를 열 수 없게 된다.
"""

from __future__ import annotations

import logging

from stardustlib.exceptions import KeyBackupError
from stardustlib.key_backup_engine import KeyBackupEngine
from stardustlib.key_check import require_match, server_sample
from stardustlib.key_setup import KEY_SIZE, BackupInfo, KeyBackupClient, _read_local_key

logger = logging.getLogger(__name__)


async def rebackup_local_key(
    auth_client, key_file: str, new_password: str,
    engine: KeyBackupEngine | None = None,
) -> BackupInfo:
    """로컬 키가 서버 데이터와 맞을 때만 새 암호로 백업을 만들거나 교체한다(If-Match).

    Raises:
        KeyBackupError: 로컬 키 없음, 서버 데이터와 불일치(code="mismatch"), 기존 백업이
            있는데 비교할 서버 데이터가 없음(code="unverified"), 네트워크 오류.
    """
    engine = engine or KeyBackupEngine()
    key = _read_local_key(key_file)
    if key is None or len(key) != KEY_SIZE:
        raise KeyBackupError("이 기기에 사용할 수 있는 키가 없습니다")
    client = KeyBackupClient(auth_client)
    fetched = await client.fetch()
    sample = await server_sample(auth_client)
    if sample is not None:
        require_match(key, sample)
    elif fetched is not None:
        raise KeyBackupError(
            "서버에 비교할 데이터가 없어 이 기기의 키가 맞는지 확인할 수 없습니다. "
            "기존 키 백업을 바꾸지 않았습니다", code="unverified",
        )
    blob = engine.encrypt_for_backup(key, new_password)
    if fetched is None:
        return await client.create(blob)
    info = await client.replace(blob, fetched[1].sha256)
    logger.info("이 기기의 키로 키 백업을 다시 만들었습니다 (version=%d)", info.version)
    return info
