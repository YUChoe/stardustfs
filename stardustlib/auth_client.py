"""중앙 서버 인증 클라이언트(기기 토큰).

기기는 웹에서 발급한 1회용 등록 코드로 등록(``enroll``)하고 Device_Token 쌍을 받는다.
계정 이메일/비밀번호는 입력받거나 저장하지 않는다. 구버전(v1) 자격증명 저장소는
``migrate_legacy`` 로 한 번 이행한다. JWT 토큰 라이프사이클을 관리하며 오프라인
모드 전환을 지원한다.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import uuid

import httpx

from stardustlib import client_state
from stardustlib.credential_store import (
    STORE_VERSION,
    CredentialStoreError,
    file_lock,
    is_legacy_store,
)
from stardustlib.exceptions import (
    AuthenticationError,
    EnrollmentError,
    EnrollmentRequiredError,
    ServerUpdateRequiredError,
)

logger = logging.getLogger(__name__)

_STORE_VERSION = STORE_VERSION
_REFRESH_LOCK_TIMEOUT = 10.0


def _decode_jwt_payload(token: str) -> dict:
    """JWT 토큰의 payload를 base64 디코딩하여 반환한다.

    서명 검증은 서버 측에서 수행하므로 여기서는 클레임 파싱만 한다.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid JWT format")
    payload_b64 = parts[1]
    # base64url 패딩 보정
    padding = 4 - len(payload_b64) % 4
    if padding != 4:
        payload_b64 += "=" * padding
    payload_bytes = base64.urlsafe_b64decode(payload_b64)
    return json.loads(payload_bytes)


def _error_code(response: httpx.Response) -> str:
    """서버 오류 본문의 ``code`` 필드(없으면 빈 문자열)."""
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("code") or "") if isinstance(body, dict) else ""


def revocation_hook(auth_client):
    """httpx 응답 훅: 403 ``device_revoked`` 를 감지하면 재등록 필요 상태로 전환한다.

    ``httpx.AsyncClient(event_hooks={"response": [revocation_hook(auth)]})`` 로 붙이면
    그 클라이언트의 모든 서버 호출에서 폐기를 즉시 알아챈다. 403이 아니면 본문을 읽지
    않으므로 비용이 없고, 어떤 오류도 요청 흐름을 막지 않는다.
    """

    async def _hook(response: httpx.Response) -> None:
        if response.status_code != 403:
            return
        try:
            await response.aread()
            auth_client.check_revoked(response)
        except Exception as e:  # noqa: BLE001 — 감지 실패가 요청을 깨뜨리면 안 된다
            logger.debug("폐기 감지 훅 오류: %s", e)

    return _hook


class AuthClient:
    """중앙 서버 인증 클라이언트(기기 토큰)."""

    def __init__(
        self, server_url: str, timeout: float = 10.0, credential_store=None
    ) -> None:
        self._server_url = server_url.rstrip("/")
        self._timeout = timeout
        self._access_token: str | None = None
        self._refresh_token_value: str | None = None
        self._token_expires_at: float = 0.0
        self._offline: bool = False
        self._user_id: str | None = None
        self._device_id: str | None = None
        self._device_name: str | None = None
        # 재등록 필요 상태(기기 폐기/refresh 거부). 온라인 기능을 멈춘다.
        self._enrollment_required: bool = False
        # v1 저장소 이행용(메모리 전용). 이행 1회에만 쓰고 discard_legacy()로 버린다.
        self._legacy_refresh_token: str | None = None
        self._legacy_key_password: str | None = None
        # 등록 재시도(응답 유실) 대비: 같은 코드에는 같은 client_nonce를 쓴다.
        self._nonces: dict[str, str] = {}
        # 자격증명 저장소(선택). None이면 메모리 전용(하위호환).
        self._credential_store = credential_store
        self._client = httpx.AsyncClient(timeout=timeout)

    # --- 등록 / 이행 ---

    async def enroll(
        self,
        code: str,
        *,
        os_info: str,
        connection_address: str,
        client_version: str = "",
        client_nonce: str | None = None,
    ) -> dict:
        """등록 코드를 교환해 기기 토큰과 device_id를 받는다(``POST /enroll``).

        ``device_public_key`` 는 보내지 않는다(Q5: 예약 필드). 성공 시 토큰·device_id를
        v2 저장소에 기록하고 서버 응답(key_backup, metadata 포함)을 반환한다.
        ``client_nonce`` 를 주면 그 값을 쓴다(응답 유실 후 같은 코드 재시도 때 호출자가
        이전 nonce를 다시 넘긴다). 없으면 이 인스턴스 안에서 코드별로 재사용한다.

        Raises:
            EnrollmentError: 코드 무효/만료(400 invalid_code), 속도 제한(429).
            ServerUpdateRequiredError: 서버에 /enroll 이 없음(404).
            AuthenticationError: 네트워크 오류, 5xx.
        """
        normalised = _normalise_code(code)
        nonce = client_nonce or self._nonces.setdefault(normalised, str(uuid.uuid4()))
        body = {
            "code": code.strip(),
            "client_nonce": nonce,
            "os": os_info,
            "connection_address": connection_address,
            "client_version": client_version,
        }
        data = await self._post_token_exchange("/enroll", body, "Enroll")
        self._apply_device_grant(data)
        self._nonces.pop(normalised, None)
        logger.info("기기 등록 성공: device_id=%s", self._device_id)
        return data

    @property
    def has_legacy_credentials(self) -> bool:
        """v1 저장소에서 읽은 Legacy refresh 토큰이 있는지(이행 대상)."""
        return self._legacy_refresh_token is not None

    @property
    def legacy_key_password(self) -> str | None:
        """v1 저장소에서 읽은 키 백업 암호(이행 1회 승격용). 없으면 None."""
        return self._legacy_key_password

    def discard_legacy(self) -> None:
        """이행에 쓴 구버전 비밀(Legacy refresh, key_password)을 메모리에서 버린다."""
        self._legacy_refresh_token = None
        self._legacy_key_password = None

    async def migrate_legacy(
        self, *, name: str, os_info: str, connection_address: str
    ) -> dict:
        """v1 저장소의 Legacy refresh 토큰을 Device_Token으로 바꾼다.

        ``POST /auth/device-migrate`` (access 토큰은 받지 않는다). 성공하면 v2 저장소로
        다시 쓰고(email/key_password 삭제) 응답을 반환한다.

        Raises:
            ServerUpdateRequiredError: 404(미배포 또는 device_migrate_enabled=false).
            EnrollmentRequiredError: 401 등 이행 거부 → 등록 코드 입력이 필요하다.
        """
        if self._legacy_refresh_token is None:
            raise EnrollmentRequiredError("이행할 구버전 자격증명이 없습니다")
        body = {
            "refresh_token": self._legacy_refresh_token,
            "name": name,
            "os": os_info,
            "connection_address": connection_address,
        }
        try:
            data = await self._post_token_exchange(
                "/auth/device-migrate", body, "Migrate"
            )
        except EnrollmentError as e:
            raise EnrollmentRequiredError(f"자동 이행 실패: {e}") from e
        data.setdefault("device_name", name)
        self._apply_device_grant(data)
        self._legacy_refresh_token = None  # 서버가 폐기함. key_password는 승격용으로 유지
        logger.info("구버전 자격증명 이행 성공: device_id=%s", self._device_id)
        return data

    async def _post_token_exchange(
        self, path: str, body: dict, label: str
    ) -> dict:
        """토큰을 교환하는 인증 없는 POST. 상태 코드를 도메인 예외로 변환한다."""
        try:
            response = await self._client.post(
                f"{self._server_url}{path}", json=body
            )
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            logger.warning("%s failed due to network error: %s", label, e)
            self._offline = True
            raise AuthenticationError(f"Cannot connect to server: {e}") from e

        status = response.status_code
        if status == 404:
            raise ServerUpdateRequiredError(
                f"서버가 {path} 를 지원하지 않습니다. 서버 업데이트가 필요합니다."
            )
        if status >= 500:
            self._offline = True
            raise AuthenticationError(f"Server error: {status}")
        if status in (400, 401, 403, 429):
            code = _error_code(response) or {400: "invalid_code"}.get(status, "")
            raise EnrollmentError(
                f"{label} rejected (HTTP {status} {code})".strip(), code=code
            )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or "access_token" not in data:
            raise AuthenticationError(f"{label}: unexpected server response")
        return data

    def _apply_device_grant(self, data: dict) -> None:
        """등록/이행 응답의 토큰·기기 정보를 메모리에 반영하고 v2로 저장한다."""
        self._device_id = data.get("device_id") or self._claim(
            data["access_token"], "device_id"
        )
        self._device_name = data.get("device_name") or self._device_name
        if data.get("user_id"):
            self._user_id = data["user_id"]
        self._enrollment_required = False
        self._set_client_state(None)
        self._store_tokens(data["access_token"], data["refresh_token"])
        self._offline = False

    @staticmethod
    def _claim(token: str, name: str) -> str | None:
        try:
            value = _decode_jwt_payload(token).get(name)
        except (ValueError, KeyError, json.JSONDecodeError):
            return None
        return str(value) if value else None

    # --- 토큰 갱신 ---

    async def refresh_token(self) -> None:
        """access_token 갱신. 401 이면 재등록 필요 상태, 네트워크/5xx 시 기존 토큰 유지."""
        if self._refresh_token_value is None:
            raise AuthenticationError("No refresh token available")

        try:
            response = await self._client.post(
                f"{self._server_url}/auth/refresh",
                json={"refresh_token": self._refresh_token_value},
            )
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            # 네트워크 오류 시 기존 토큰 유지
            logger.warning(
                "Token refresh failed due to network error: %s. "
                "Keeping existing tokens.",
                e,
            )
            self._offline = True
            return

        if response.status_code in (401, 403):
            # 기기 refresh 거부(폐기/만료/legacy 퇴역) → 토큰 삭제, 재등록 필요
            reason = _error_code(response) or f"http_{response.status_code}"
            logger.warning(
                "Refresh token rejected (%d %s). Clearing tokens. "
                "Re-enrolment required.",
                response.status_code, reason,
            )
            self.mark_enrollment_required(reason)
            raise EnrollmentRequiredError("Refresh token expired or invalid")

        if response.status_code >= 500:
            # 5xx 시 기존 토큰 유지
            logger.warning(
                "Token refresh failed with server error: %d. "
                "Keeping existing tokens.",
                response.status_code,
            )
            return

        response.raise_for_status()

        data = response.json()
        self._store_tokens(data["access_token"], data["refresh_token"])
        self._offline = False
        logger.info("Token refreshed successfully")

    async def get_valid_token(self) -> str:
        """유효한 access_token 반환. 만료 1분 전 자동 갱신.

        Raises:
            AuthenticationError: 인증되지 않은 상태 (재등록 필요 포함)
        """
        if self._enrollment_required:
            raise EnrollmentRequiredError("Enrollment required")
        if self._access_token is None:
            raise AuthenticationError("Not authenticated")

        # 만료 1분 전이면 갱신 시도 (저장소가 있으면 락으로 직렬화)
        if time.time() >= self._token_expires_at - 60:
            await self._refresh_with_lock()

        if self._access_token is None:
            raise AuthenticationError("Not authenticated after refresh")

        return self._access_token

    async def _refresh_with_lock(self) -> None:
        """저장소 락으로 갱신을 직렬화한다 (daemon/CLI 동시 갱신 대비).

        락 획득 후 저장소를 재로딩하여, 다른 프로세스가 이미 갱신했으면 재갱신하지
        않는다(refresh 회전 유실 방지). 저장소가 없으면 단순 갱신.
        """
        if self._credential_store is None:
            await self.refresh_token()
            return
        try:
            with file_lock(
                self._credential_store.lock_path, timeout=_REFRESH_LOCK_TIMEOUT
            ):
                self._reload_tokens_from_store()
                # 다른 프로세스가 이미 갱신해 유효하면 재갱신 불필요
                if (
                    self._access_token is not None
                    and time.time() < self._token_expires_at - 60
                ):
                    return
                await self.refresh_token()
        except TimeoutError:
            logger.warning("토큰 갱신 락 타임아웃, 기존 토큰 사용")

    # --- 재등록 필요 상태 ---

    def mark_enrollment_required(self, reason: str) -> None:
        """기기가 폐기/거부되어 재등록이 필요한 상태로 전환한다.

        토큰은 지우되 device_id는 남긴다(재등록 코드가 같은 device_id에 묶임).
        상태 파일에도 기록해 GUI가 안내한다.
        """
        self._enrollment_required = True
        self._clear_tokens()
        self._persist()
        self._set_client_state(reason or "revoked")

    def check_revoked(self, response: httpx.Response) -> bool:
        """응답이 403 ``device_revoked`` 이면 재등록 필요 상태로 만들고 True를 반환한다."""
        if response.status_code == 403 and _error_code(response) == "device_revoked":
            logger.warning("서버가 이 기기를 폐기했습니다(device_revoked). 재등록 필요")
            self.mark_enrollment_required("device_revoked")
            return True
        return False

    def _set_client_state(self, reason: str | None) -> None:
        store = self._credential_store
        if store is None:
            return
        client_state.set_state(
            store.metadata_db_path, client_state.ENROLLMENT,
            None if reason is None else "required", reason or "",
        )

    @property
    def enrollment_required(self) -> bool:
        """재등록이 필요한 상태인지 여부."""
        return self._enrollment_required

    @property
    def is_authenticated(self) -> bool:
        """토큰이 저장되어 있는지 여부."""
        return self._access_token is not None

    @property
    def is_offline(self) -> bool:
        """오프라인 모드 여부."""
        return self._offline

    @property
    def user_id(self) -> str | None:
        """현재 인증된 사용자 ID."""
        return self._user_id

    @property
    def device_id(self) -> str | None:
        """등록된 기기 ID(미등록이면 None)."""
        return self._device_id

    @property
    def device_name(self) -> str | None:
        """등록된 기기 이름(미등록이면 None)."""
        return self._device_name

    @property
    def server_url(self) -> str:
        return self._server_url

    def _store_tokens(
        self, access_token: str, refresh_token: str
    ) -> None:
        """토큰을 메모리에 저장하고 만료 시각/user_id를 파싱한다."""
        self._access_token = access_token
        self._refresh_token_value = refresh_token

        try:
            payload = _decode_jwt_payload(access_token)
            self._token_expires_at = float(payload.get("exp", 0))
            self._user_id = payload.get("sub") or self._user_id
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            logger.warning("Failed to parse JWT payload: %s", e)
            self._token_expires_at = 0.0
        self._persist()

    def _clear_tokens(self) -> None:
        """저장된 토큰을 모두 삭제한다."""
        self._access_token = None
        self._refresh_token_value = None
        self._token_expires_at = 0.0

    async def logout(self) -> None:
        """서버에 refresh 토큰 취소를 요청한다 (best-effort).

        서버 엔드포인트 미배포(404)나 네트워크 오류여도 예외를 전파하지 않는다.
        로컬 자격증명 삭제는 호출자(logout 명령)가 수행한다.
        """
        if self._refresh_token_value is None:
            return
        try:
            headers = {}
            if self._access_token is not None:
                headers["Authorization"] = f"Bearer {self._access_token}"
            response = await self._client.post(
                f"{self._server_url}/auth/logout",
                headers=headers,
                json={"refresh_token": self._refresh_token_value},
            )
            if response.status_code == 404:
                logger.info(
                    "서버 logout 엔드포인트 미배포(404), 로컬 정리만 수행"
                )
            elif response.status_code >= 400:
                logger.warning(
                    "서버 logout 실패: HTTP %d", response.status_code
                )
        except Exception as e:  # noqa: BLE001 — best-effort
            logger.warning("서버 logout 호출 실패: %s", e)

    # --- 자격증명 저장소 연동 ---

    def load_from_store(self) -> bool:
        """저장소에서 기기 토큰/device_id를 메모리로 로딩한다.

        v1(구버전) 저장소면 이행용 값(Legacy refresh, key_password)만 메모리에 두고
        False를 반환한다(``has_legacy_credentials`` 로 확인). 토큰 없이 device_id만 남은
        v2 저장소는 재등록 필요 상태다.

        Returns:
            유효한 기기 access_token을 로딩했으면 True.
        """
        if self._credential_store is None:
            return False
        try:
            data = self._credential_store.load()
        except CredentialStoreError as e:
            logger.warning("자격증명 저장소 로딩 실패: %s", e)
            return False
        if not data:
            return False
        if is_legacy_store(data):
            self._legacy_refresh_token = data.get("refresh_token")
            self._legacy_key_password = data.get("key_password")
            self._user_id = data.get("user_id")
            return False
        self._apply_store_data(data)
        # 토큰 없이 device_id만 남은 저장소 = 재등록 필요. 다른 프로세스가 재등록해
        # 토큰이 생겼다면 상태를 푼다.
        self._enrollment_required = (
            self._access_token is None and bool(self._device_id)
        )
        return self._access_token is not None

    def _apply_store_data(self, data: dict) -> None:
        self._access_token = data.get("access_token")
        self._refresh_token_value = data.get("refresh_token")
        self._token_expires_at = float(data.get("access_expires_at") or 0.0)
        self._user_id = data.get("user_id")
        self._device_id = data.get("device_id")
        self._device_name = data.get("device_name")

    def _reload_tokens_from_store(self) -> None:
        """락 보유 중 저장소의 최신 토큰을 메모리로 다시 읽는다."""
        if self._credential_store is None:
            return
        try:
            data = self._credential_store.load()
        except CredentialStoreError:
            return
        if not data or is_legacy_store(data):
            return
        self._apply_store_data(data)

    def _persist(self) -> None:
        """현재 기기 토큰을 v2 저장소에 기록한다(저장소가 있고 등록된 기기일 때만).

        email/key_password는 기록하지 않는다(저장소 ``save`` 도 방어적으로 제거).
        """
        if self._credential_store is None or self._device_id is None:
            return
        self._credential_store.save({
            "version": _STORE_VERSION,
            "server_url": self._server_url,
            "user_id": self._user_id,
            "device_id": self._device_id,
            "device_name": self._device_name,
            "audience": "device",
            "access_token": self._access_token,
            "refresh_token": self._refresh_token_value,
            "access_expires_at": self._token_expires_at,
        })

    async def close(self) -> None:
        """HTTP 클라이언트를 닫는다."""
        await self._client.aclose()


def _normalise_code(code: str) -> str:
    """등록 코드 비교용 정규화(대소문자·하이픈·공백 무시)."""
    return "".join(ch for ch in code.upper() if ch.isalnum())
