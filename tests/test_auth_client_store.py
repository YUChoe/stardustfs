"""AuthClient + CredentialStore 연동 테스트.

기기 토큰 영속화(v2)/로딩/회전 기록/동시 갱신 직렬화(reload-skip).
v2 저장소는 email·key_password를 절대 기록하지 않는다(Q6).
"""

from __future__ import annotations

import base64
import json
import time

import pytest
from pytest_httpx import HTTPXMock

from stardustlib.auth_client import AuthClient
from stardustlib.credential_store import CredentialStore

SERVER_URL = "https://api.stardustfs.io"


def _make_jwt(payload: dict) -> str:
    header = base64.urlsafe_b64encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}).encode()
    ).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(
        json.dumps(payload).encode()
    ).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(b"sig").rstrip(b"=").decode()
    return f"{header}.{body}.{sig}"


def _token_pair(user_id: str = "user-123", expires_in: float = 3600) -> dict:
    exp = time.time() + expires_in
    return {
        "access_token": _make_jwt(
            {"sub": user_id, "aud": "device", "device_id": "dev-1", "exp": exp}
        ),
        "refresh_token": _make_jwt({"sub": user_id, "exp": exp + 86400}),
        "device_id": "dev-1",
        "user_id": user_id,
        "device_name": "pc-1",
    }


def _store(tmp_path) -> CredentialStore:
    return CredentialStore(str(tmp_path / "meta.db"))


def _v2(pair: dict, **extra) -> dict:
    data = {
        "version": 2, "server_url": SERVER_URL, "user_id": "user-123",
        "device_id": "dev-1", "device_name": "pc-1", "audience": "device",
        "access_token": pair["access_token"],
        "refresh_token": pair["refresh_token"],
        "access_expires_at": time.time() + 3600,
    }
    data.update(extra)
    return data


async def _enroll(client, httpx_mock, pair=None):
    httpx_mock.add_response(
        url=f"{SERVER_URL}/enroll", method="POST",
        json=pair or _token_pair(), status_code=200,
    )
    await client.enroll("7KQ2-M9XD", os_info="Linux", connection_address="a:1")


@pytest.mark.asyncio
async def test_enroll_persists_v2_store(tmp_path, httpx_mock: HTTPXMock):
    store = _store(tmp_path)
    client = AuthClient(SERVER_URL, credential_store=store)
    await _enroll(client, httpx_mock)
    data = store.load()
    assert data["version"] == 2
    assert data["audience"] == "device"
    assert data["device_id"] == "dev-1"
    assert data["device_name"] == "pc-1"
    assert data["access_token"] and data["refresh_token"]
    # Q6: email / key_password 는 v2 파일에 존재하지 않는다
    assert "email" not in data and "key_password" not in data
    await client.close()


def test_v2_save_strips_forbidden_fields(tmp_path):
    """v2로 저장할 때 email/key_password가 섞여 와도 파일에는 쓰지 않는다."""
    store = _store(tmp_path)
    store.save(_v2(_token_pair(), email="u@e", key_password="kp"))
    raw = open(store.path, encoding="utf-8").read()
    assert "key_password" not in raw and "u@e" not in raw


@pytest.mark.asyncio
async def test_load_from_store(tmp_path):
    store = _store(tmp_path)
    store.save(_v2(_token_pair()))
    client = AuthClient(SERVER_URL, credential_store=store)
    assert client.load_from_store() is True
    assert client.is_authenticated is True
    assert client.device_id == "dev-1"
    assert client.enrollment_required is False
    assert client.has_legacy_credentials is False
    await client.close()


@pytest.mark.asyncio
async def test_store_without_tokens_means_enrollment_required(tmp_path):
    """토큰 없이 device_id만 남은 v2 저장소 = 재등록 필요."""
    store = _store(tmp_path)
    store.save(_v2(_token_pair(), access_token=None, refresh_token=None))
    client = AuthClient(SERVER_URL, credential_store=store)
    assert client.load_from_store() is False
    assert client.enrollment_required is True
    assert client.device_id == "dev-1"
    await client.close()


@pytest.mark.asyncio
async def test_reload_clears_enrollment_required_after_reenroll(tmp_path):
    """다른 프로세스가 재등록해 토큰이 생기면 상태가 풀린다."""
    store = _store(tmp_path)
    store.save(_v2(_token_pair(), access_token=None, refresh_token=None))
    client = AuthClient(SERVER_URL, credential_store=store)
    assert client.load_from_store() is False
    store.save(_v2(_token_pair()))
    assert client.load_from_store() is True
    assert client.enrollment_required is False
    await client.close()


@pytest.mark.asyncio
async def test_revocation_writes_client_state(tmp_path):
    """기기 폐기 감지 시 상태 파일에 '재등록 필요'가 기록되고 토큰은 지워진다."""
    from stardustlib import client_state

    store = _store(tmp_path)
    store.save(_v2(_token_pair()))
    client = AuthClient(SERVER_URL, credential_store=store)
    client.load_from_store()
    client.mark_enrollment_required("device_revoked")
    state = client_state.read_state(store.metadata_db_path)
    assert state["enrollment"] == "required"
    assert state["enrollment_reason"] == "device_revoked"
    saved = store.load()
    assert saved["device_id"] == "dev-1" and saved["access_token"] is None
    await client.close()


@pytest.mark.asyncio
async def test_refresh_persists_rotated_token(
    tmp_path, httpx_mock: HTTPXMock
):
    store = _store(tmp_path)
    client = AuthClient(SERVER_URL, credential_store=store)
    await _enroll(client, httpx_mock, _token_pair(expires_in=10))

    new_pair = _token_pair(expires_in=7200)
    httpx_mock.add_response(
        url=f"{SERVER_URL}/auth/refresh", method="POST",
        json=new_pair, status_code=200,
    )
    # 만료 임박 상태로 강제 → get_valid_token이 갱신
    client._token_expires_at = time.time()
    token = await client.get_valid_token()

    assert token == new_pair["access_token"]
    saved = store.load()
    assert saved["access_token"] == new_pair["access_token"]
    assert saved["device_id"] == "dev-1"
    await client.close()


@pytest.mark.asyncio
async def test_refresh_skips_when_store_has_fresh_token(
    tmp_path, httpx_mock: HTTPXMock
):
    """다른 프로세스가 이미 갱신했으면(저장소가 신선) HTTP 갱신을 생략한다.

    httpx_mock에 refresh 응답을 추가하지 않으므로, 갱신 시도 시 테스트가 실패한다.
    """
    store = _store(tmp_path)
    client = AuthClient(SERVER_URL, credential_store=store)
    # 메모리 토큰은 만료
    client._access_token = "stale"
    client._refresh_token_value = "r"
    client._token_expires_at = time.time()
    # 저장소에는 신선한 토큰 (다른 프로세스가 갱신해 둠)
    fresh = _make_jwt({"sub": "user-123", "exp": time.time() + 7200})
    store.save(_v2(
        _token_pair(), access_token=fresh, refresh_token="r2",
        access_expires_at=time.time() + 7200,
    ))

    token = await client.get_valid_token()
    assert token == fresh
    await client.close()


@pytest.mark.asyncio
async def test_no_store_is_memory_only(httpx_mock: HTTPXMock):
    """credential_store=None이면 메모리 전용(저장하지 않음)."""
    client = AuthClient(SERVER_URL)
    await _enroll(client, httpx_mock)
    assert client.is_authenticated is True
    assert client.device_id == "dev-1"
    await client.close()
