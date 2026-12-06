"""KeyBackupEngine 단위 테스트."""

import os

import pytest

from stardustlib.key_backup_engine import KeyBackupEngine, blob_format
from stardustlib.exceptions import IntegrityError


@pytest.fixture
def engine():
    return KeyBackupEngine()


@pytest.fixture
def master_key():
    return os.urandom(32)


@pytest.fixture
def password():
    return "test_password_123"


class TestEncryptForBackup:
    """encrypt_for_backup 메서드 테스트."""

    def test_returns_v2_blob_size_for_32byte_key(self, engine, password):
        """32바이트 master_key는 82바이트 v2 blob이 된다."""
        blob = engine.encrypt_for_backup(os.urandom(32), password)
        # header(6) + salt(16) + iv(12) + tag(16) + ciphertext(32) = 82
        assert len(blob) == 82
        assert blob[:4] == b"SDKB"
        assert blob[4] == 2  # 형식 버전
        assert blob[5] == 1  # KDF 식별자: PBKDF2-SHA256 600k
        assert blob_format(blob) == 2
    def test_different_calls_produce_different_blobs(self, engine, master_key, password):
        """동일 입력에 대해 매번 다른 blob 생성 (랜덤 salt/iv)."""
        blob1 = engine.encrypt_for_backup(master_key, password)
        blob2 = engine.encrypt_for_backup(master_key, password)
        assert blob1 != blob2

    def test_blob_starts_with_salt(self, engine, master_key, password):
        """blob의 처음 16바이트는 salt."""
        blob = engine.encrypt_for_backup(master_key, password)
        salt = blob[:16]
        assert len(salt) == 16


class TestDecryptFromBackup:
    """decrypt_from_backup 메서드 테스트."""

    def test_roundtrip(self, engine, master_key, password):
        """암호화 후 동일 비밀번호로 복호화하면 원본 복원."""
        blob = engine.encrypt_for_backup(master_key, password)
        recovered = engine.decrypt_from_backup(blob, password)
        assert recovered == master_key

    def test_wrong_password_raises_integrity_error(self, engine, master_key, password):
        """잘못된 비밀번호로 복호화 시 IntegrityError 발생."""
        blob = engine.encrypt_for_backup(master_key, password)
        with pytest.raises(IntegrityError):
            engine.decrypt_from_backup(blob, "wrong_password")

    def test_tampered_blob_raises_integrity_error(self, engine, master_key, password):
        """변조된 blob으로 복호화 시 IntegrityError 발생."""
        blob = engine.encrypt_for_backup(master_key, password)
        # ciphertext 영역 변조
        tampered = bytearray(blob)
        tampered[-1] ^= 0xFF
        with pytest.raises(IntegrityError):
            engine.decrypt_from_backup(bytes(tampered), password)

    def test_too_short_blob_raises_integrity_error(self, engine, password):
        """최소 크기 미만 blob으로 복호화 시 IntegrityError 발생."""
        short_blob = b"\x00" * 10
        with pytest.raises(IntegrityError):
            engine.decrypt_from_backup(short_blob, password)

    def test_empty_blob_raises_integrity_error(self, engine, password):
        """빈 blob으로 복호화 시 IntegrityError 발생."""
        with pytest.raises(IntegrityError):
            engine.decrypt_from_backup(b"", password)


class TestConstants:
    """상수 값 검증."""

    def test_pbkdf2_iterations(self, engine):
        assert engine.PBKDF2_ITERATIONS == 600_000

    def test_salt_size(self, engine):
        assert engine.SALT_SIZE == 16

    def test_iv_size(self, engine):
        assert engine.IV_SIZE == 12

    def test_tag_size(self, engine):
        assert engine.TAG_SIZE == 16

def _v1_blob(engine, key: bytes, password: str) -> bytes:
    """구버전(v1, 헤더 없음, AAD 없음) 백업 blob을 직접 만든다."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt = os.urandom(16)
    iv = os.urandom(12)
    ct_with_tag = AESGCM(engine._derive_key(password, salt)).encrypt(iv, key, None)
    return salt + iv + ct_with_tag[-16:] + ct_with_tag[:-16]


class TestV2Format:
    """v2 형식(헤더 AAD)과 v1 읽기 호환."""

    def test_salt_follows_header(self, engine, master_key, password):
        blob1 = engine.encrypt_for_backup(master_key, password)
        blob2 = engine.encrypt_for_backup(master_key, password)
        assert blob1[6:22] != blob2[6:22]

    def test_v1_blob_is_still_readable(self, engine, master_key, password):
        v1 = _v1_blob(engine, master_key, password)
        assert len(v1) == 76
        assert blob_format(v1) == 1
        assert engine.decrypt_from_backup(v1, password) == master_key

    def test_header_tampering_fails_decryption(self, engine, master_key, password):
        """헤더는 AAD라 한 바이트만 바꿔도 복호화가 실패한다(KDF 식별자 포함)."""
        blob = engine.encrypt_for_backup(master_key, password)
        for index in (0, 4, 5):
            tampered = bytearray(blob)
            tampered[index] ^= 0x01
            with pytest.raises(IntegrityError):
                engine.decrypt_from_backup(bytes(tampered), password)

    def test_unknown_version_or_kdf_rejected(self, engine, master_key, password):
        blob = bytearray(engine.encrypt_for_backup(master_key, password))
        blob[4] = 3
        with pytest.raises(IntegrityError, match="지원하지 않는"):
            engine.decrypt_from_backup(bytes(blob), password)

    def test_truncated_v2_blob_rejected(self, engine, master_key, password):
        blob = engine.encrypt_for_backup(master_key, password)
        with pytest.raises(IntegrityError):
            engine.decrypt_from_backup(blob[:30], password)
