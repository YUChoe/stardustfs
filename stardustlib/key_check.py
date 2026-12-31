"""이 기기의 키가 서버 데이터를 만든 키인지 확인한다.

키 백업을 새로 만들거나 이전 암호 없이 덮어쓰기 전에 부른다. 데이터와 다른 키가 계정의
키 백업이 되면, 새로 등록하는 기기는 기존 파일을 열 수 없다.
"""

from __future__ import annotations

import base64

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from stardustlib.exceptions import KeyBackupError

_TIMEOUT = 30.0
_IV, _TAG = 12, 16  # 서버 메타데이터 blob/레코드: iv + tag + ciphertext


def derive_metadata_key(master_key: bytes) -> bytes:
    """마스터키에서 메타데이터 암호화 키를 유도한다(로컬 DB와 서버 blob 공용)."""
    return HKDF(
        algorithm=hashes.SHA256(), length=32,
        salt=b"stardustfs-metadata-db", info=b"db-encryption-key",
    ).derive(master_key)


async def server_sample(auth_client) -> bytes | None:
    """서버에 있는 암호화 메타데이터 하나. 아직 데이터가 없으면 None.

    Raises:
        KeyBackupError: 있는지 없는지 확인하지 못함(네트워크 오류는 code="network").
    """
    base = auth_client.server_url
    headers = {"Authorization": f"Bearer {await auth_client.get_valid_token()}"}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(
                f"{base}/sync/metadata/records", params={"since": 0}, headers=headers)
            records = resp.json().get("records") if resp.status_code == 200 else None
            if records:
                return base64.b64decode(records[0]["encrypted_record"])
            if resp.status_code in (200, 404):  # 레코드가 없으면 전체 blob 을 본다
                resp = await client.get(f"{base}/sync/metadata", headers=headers)
                if resp.status_code == 404:
                    return None
                if resp.status_code == 200:
                    return resp.content
    except (httpx.TimeoutException, httpx.NetworkError) as e:
        raise KeyBackupError(f"서버에 연결할 수 없습니다: {e}", code="network") from e
    raise KeyBackupError(f"서버 데이터 확인 실패: HTTP {resp.status_code}")


def require_match(key: bytes, sample: bytes) -> None:
    """키가 서버 데이터를 복호화하지 못하면 KeyBackupError(code="mismatch")를 낸다."""
    try:
        AESGCM(derive_metadata_key(key)).decrypt(
            sample[:_IV], sample[_IV + _TAG:] + sample[_IV:_IV + _TAG], None)
    except (InvalidTag, ValueError) as e:
        raise KeyBackupError(
            "이 기기의 키가 서버 데이터와 맞지 않아 키 백업을 바꾸지 않았습니다",
            code="mismatch",
        ) from e
