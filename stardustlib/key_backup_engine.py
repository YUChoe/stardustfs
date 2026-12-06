"""Key 백업/복원 엔진.

master_key를 사용자 비밀번호로 2차 암호화하여 백업 blob을 생성/복원한다.
PBKDF2-SHA256으로 비밀번호에서 파생 키를 생성하고, AES-256-GCM으로 암호화한다.

blob 형식
- v1(구버전, 헤더 없음, 76B): salt(16B) + iv(12B) + tag(16B) + ciphertext(32B). 읽기 전용.
- v2(신규 쓰기는 이 형식만): magic ``SDKB``(4B) + 형식 버전 ``0x02``(1B) + KDF 식별자
  ``0x01``(1B) + salt(16B) + iv(12B) + tag(16B) + ciphertext(32B) = 82B.
  앞의 6바이트 헤더는 AES-GCM AAD로 인증되어 변조가 복호화 단계에서 검출된다.
  KDF 식별자 ``0x01`` = PBKDF2-HMAC-SHA256, 600,000회, 32바이트 파생키(고정).
  서버(design 9.1)도 같은 정의로 형식을 검증한다. 파라미터를 바꾸려면 새 식별자를 쓴다.
"""

import os

from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

from stardustlib.exceptions import IntegrityError

MAGIC = b"SDKB"
FORMAT_V2 = 2
KDF_PBKDF2_SHA256_600K = 0x01
HEADER_V2 = MAGIC + bytes([FORMAT_V2, KDF_PBKDF2_SHA256_600K])


def blob_format(blob: bytes) -> int:
    """백업 blob의 형식 버전(1 또는 2). v2 매직으로 시작하지 않으면 v1이다."""
    return FORMAT_V2 if blob[:4] == MAGIC else 1


class KeyBackupEngine:
    """Key 백업/복원 엔진.

    master_key를 사용자 비밀번호 기반 파생 키로 암호화하여
    서버에 안전하게 백업할 수 있는 blob을 생성한다.
    """

    PBKDF2_ITERATIONS: int = 600_000
    SALT_SIZE: int = 16
    IV_SIZE: int = 12
    TAG_SIZE: int = 16

    def encrypt_for_backup(self, master_key: bytes, password: str) -> bytes:
        """master_key를 비밀번호로 암호화하여 백업 blob 생성.

        1. PBKDF2-SHA256으로 비밀번호에서 32바이트 파생 키 생성
        2. AES-256-GCM으로 master_key 암호화
        3. v2 형식(header + salt + iv + tag + ciphertext)의 blob 반환

        Args:
            master_key: 암호화할 32바이트 마스터 키.
            password: 파생 키 생성에 사용할 비밀번호 (최소 8자 권장).

        Returns:
            v2 형식 blob(82B): SDKB + 0x02 + 0x01 + salt + iv + tag + ciphertext.
        """
        # 랜덤 salt 생성
        salt = os.urandom(self.SALT_SIZE)

        # PBKDF2-SHA256으로 파생 키 생성
        derived_key = self._derive_key(password, salt)

        # 랜덤 IV 생성
        iv = os.urandom(self.IV_SIZE)

        # AES-256-GCM 암호화. 헤더 6바이트를 AAD로 인증한다.
        aesgcm = AESGCM(derived_key)
        # AESGCM.encrypt()는 ciphertext + tag(16B)를 반환
        ct_with_tag = aesgcm.encrypt(iv, master_key, HEADER_V2)

        # ciphertext와 tag 분리
        ciphertext = ct_with_tag[:-self.TAG_SIZE]
        tag = ct_with_tag[-self.TAG_SIZE:]

        # blob 조립: header + salt + iv + tag + ciphertext
        return HEADER_V2 + salt + iv + tag + ciphertext

    def decrypt_from_backup(self, blob: bytes, password: str) -> bytes:
        """백업 blob을 비밀번호로 복호화하여 master_key 복원.

        1. blob 형식(v1/v2)을 판별해 salt, iv, tag, ciphertext 파싱
        2. PBKDF2-SHA256으로 파생 키 재생성
        3. AES-256-GCM으로 복호화 (v2는 헤더를 AAD로 검증)

        Args:
            blob: encrypt_for_backup()으로 생성된 백업 blob(v1·v2).
            password: 암호화 시 사용한 비밀번호.

        Returns:
            복호화된 원본 master_key.

        Raises:
            IntegrityError: 비밀번호 불일치 또는 blob 변조 시.
        """
        aad: bytes | None = None
        if blob[:4] == MAGIC:
            # v2: 헤더(매직·형식·KDF)를 검증하고 AAD로 쓴다.
            if len(blob) < len(HEADER_V2) + self.SALT_SIZE + self.IV_SIZE + self.TAG_SIZE:
                raise IntegrityError("백업 blob 크기가 최소 크기 미만입니다")
            if blob[4] != FORMAT_V2 or blob[5] != KDF_PBKDF2_SHA256_600K:
                raise IntegrityError(
                    f"지원하지 않는 키 백업 형식입니다 (version={blob[4]}, kdf={blob[5]})"
                )
            aad = bytes(blob[:len(HEADER_V2)])
            body = blob[len(HEADER_V2):]
        else:
            # v1(헤더 없음, AAD 없음): 읽기 호환
            body = blob
            if len(body) < self.SALT_SIZE + self.IV_SIZE + self.TAG_SIZE:
                raise IntegrityError("백업 blob 크기가 최소 크기 미만입니다")

        salt = body[:self.SALT_SIZE]
        offset = self.SALT_SIZE
        iv = body[offset:offset + self.IV_SIZE]
        offset += self.IV_SIZE
        tag = body[offset:offset + self.TAG_SIZE]
        offset += self.TAG_SIZE
        ciphertext = body[offset:]

        derived_key = self._derive_key(password, salt)
        ct_with_tag = ciphertext + tag

        try:
            master_key = AESGCM(derived_key).decrypt(iv, ct_with_tag, aad)
        except InvalidTag:
            raise IntegrityError(
                "복호화 실패: 비밀번호 불일치 또는 백업 데이터 변조"
            )

        return master_key

    def _derive_key(self, password: str, salt: bytes) -> bytes:
        """PBKDF2-SHA256으로 비밀번호에서 32바이트 파생 키 생성.

        Args:
            password: 사용자 비밀번호.
            salt: 16바이트 솔트.

        Returns:
            32바이트 파생 키.
        """
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=self.PBKDF2_ITERATIONS,
        )
        return kdf.derive(password.encode("utf-8"))
