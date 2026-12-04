"""RemoteSource 단위 테스트.

pytest-httpx를 사용하여 Central Server 및 P2P Server 응답을 모킹한다.
"""

from __future__ import annotations

import base64
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio

from stardustlib.auth_client import AuthClient
from stardustlib.exceptions import AuthenticationError
from stardustlib.peer_token import PeerTokenError
from stardustlib.remote_source import RemoteSource, _EventLoopThread


# ------------------------------------------------------------------
# Fixtures
# ------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _same_lan_as_peer(monkeypatch):
    """테스트 피어(192.168.1.100)와 같은 LAN으로 고정한다.

    직접 TCP는 같은 /24 서브넷일 때만 시도되므로, 실행 머신의 실제 IP에 따라
    결과가 달라지지 않도록 로컬 IP를 고정한다. 도달 불가 케이스를 검증하는
    테스트는 이 값을 각자 덮어쓴다.
    """
    from stardustlib import remote_source as mod

    monkeypatch.setattr(mod, "_local_ip", lambda: "192.168.1.5")


PEER_TOKEN = "peer-token-xyz"


@pytest.fixture
def auth_client():
    """인증된 상태의 AuthClient mock."""
    client = AsyncMock(spec=AuthClient)
    client.get_valid_token = AsyncMock(return_value="test-token-123")
    client.refresh_token = AsyncMock()
    client.is_authenticated = True
    return client


@pytest.fixture
def remote_source(auth_client):
    """기본 RemoteSource 인스턴스 (비활성 상태).

    피어 토큰 발급은 스텁으로 대체한다(발급/캐시 자체는 test_peer_token.py).
    직접 TCP/UDP 요청에는 계정 토큰이 아니라 이 피어 토큰이 실린다.
    """
    source = RemoteSource(
        source_id="remote-vol1",
        device_id="550e8400-e29b-41d4-a716-446655440000",
        auth_client=auth_client,
        server_url="https://api.stardustfs.io",
        timeout=10.0,
    )
    source._peer_tokens = MagicMock()
    source._peer_tokens.get = AsyncMock(return_value=PEER_TOKEN)
    source._peer_tokens.invalidate = MagicMock()
    return source


# ------------------------------------------------------------------
# 초기화 테스트
# ------------------------------------------------------------------


class TestInitialize:
    """initialize() 메서드 테스트."""

    def test_initialize_success(self, remote_source, httpx_mock):
        """정상 초기화: routing 응답에서 address를 받아 활성화."""
        httpx_mock.add_response(
            url="https://api.stardustfs.io/routing/550e8400-e29b-41d4-a716-446655440000",
            json={"address": "192.168.1.100:9090", "status": "online"},
        )

        remote_source.initialize()

        assert remote_source.is_active is True
        assert remote_source.peer_address == "192.168.1.100:9090"

    def test_initialize_is_online_true_activates(self, remote_source, httpx_mock):
        """is_online=True면 활성화한다."""
        httpx_mock.add_response(
            url="https://api.stardustfs.io/routing/550e8400-e29b-41d4-a716-446655440000",
            json={"connection_address": "192.168.1.100:9090", "is_online": True},
        )

        remote_source.initialize()

        assert remote_source.is_active is True

    def test_initialize_is_online_false_deactivates(
        self, remote_source, httpx_mock
    ):
        """is_online=False면 주소를 받아도 비활성으로 마운트한다.

        오프라인 디바이스를 활성으로 두면 매 읽기마다 무의미한 P2P 타임아웃이
        반복되므로, 오프라인 placeholder로 즉시 응답하도록 비활성화한다.
        """
        httpx_mock.add_response(
            url="https://api.stardustfs.io/routing/550e8400-e29b-41d4-a716-446655440000",
            json={
                "connection_address": "10.100.9.213:9090",
                "is_online": False,
            },
        )

        remote_source.initialize()

        assert remote_source.is_active is False

    def test_initialize_device_offline(self, remote_source, httpx_mock):
        """대상 디바이스 오프라인 시 비활성 상태."""
        httpx_mock.add_response(
            url="https://api.stardustfs.io/routing/550e8400-e29b-41d4-a716-446655440000",
            status_code=404,
            json={"error": "device offline"},
        )

        remote_source.initialize()

        assert remote_source.is_active is False

    def test_initialize_timeout(self, remote_source, httpx_mock):
        """타임아웃 시 비활성 상태."""
        httpx_mock.add_exception(
            httpx.TimeoutException("Connection timed out"),
            url="https://api.stardustfs.io/routing/550e8400-e29b-41d4-a716-446655440000",
        )

        remote_source.initialize()

        assert remote_source.is_active is False

    def test_initialize_auth_failure(self, remote_source, auth_client):
        """인증 실패 시 비활성 상태."""
        auth_client.get_valid_token = AsyncMock(
            side_effect=AuthenticationError("Not authenticated")
        )

        remote_source.initialize()

        assert remote_source.is_active is False


class TestRefresh:
    """refresh() 재네고시에이션 테스트."""

    _URL = (
        "https://api.stardustfs.io/routing/"
        "550e8400-e29b-41d4-a716-446655440000"
    )

    def test_offline_then_online_reactivates(self, remote_source, httpx_mock):
        """오프라인으로 비활성됐다가 디바이스 재온라인 시 refresh로 재활성화."""
        # 1차: 오프라인
        httpx_mock.add_response(
            url=self._URL,
            json={"connection_address": "10.0.0.5:9090", "is_online": False},
        )
        remote_source.initialize()
        assert remote_source.is_active is False

        # 2차: 온라인 (force로 throttle 우회)
        httpx_mock.add_response(
            url=self._URL,
            json={"connection_address": "10.0.0.5:9090", "is_online": True},
        )
        result = remote_source.refresh(force=True)
        assert result is True
        assert remote_source.is_active is True

    def test_online_then_offline_deactivates(self, remote_source, httpx_mock):
        """온라인이던 디바이스가 오프라인이 되면 refresh로 비활성화."""
        httpx_mock.add_response(
            url=self._URL,
            json={"connection_address": "10.0.0.5:9090", "is_online": True},
        )
        remote_source.initialize()
        assert remote_source.is_active is True

        httpx_mock.add_response(
            url=self._URL,
            json={"connection_address": "10.0.0.5:9090", "is_online": False},
        )
        result = remote_source.refresh(force=True)
        assert result is False
        assert remote_source.is_active is False

    def test_throttle_skips_frequent_calls(self, remote_source, httpx_mock):
        """최소 간격 내 연속 refresh 재호출은 routing 요청 없이 상태를 반환한다."""
        httpx_mock.add_response(
            url=self._URL,
            json={"connection_address": "10.0.0.5:9090", "is_online": False},
        )
        remote_source.initialize()
        assert remote_source.is_active is False

        # 첫 refresh: throttle 타임스탬프를 갱신 (응답 1건 등록)
        httpx_mock.add_response(
            url=self._URL,
            json={"connection_address": "10.0.0.5:9090", "is_online": False},
        )
        remote_source.refresh()

        # 두 번째 refresh: 최소 간격 내이므로 routing 요청 없이 건너뛴다.
        # 추가 응답을 등록하지 않았으므로, 요청이 나가면 httpx_mock이 실패한다.
        result = remote_source.refresh()
        assert result is False


# ------------------------------------------------------------------
# 비활성 상태 테스트
# ------------------------------------------------------------------


class TestInactiveState:
    """비활성 상태에서 메서드 호출 시 OSError 발생."""

    def test_read_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.read("some/file.enc")

    def test_write_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.write("some/file.enc", b"data")

    def test_delete_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.delete("some/file.enc")

    def test_exists_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.exists("some/file.enc")

    def test_mkdir_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.mkdir("some/dir")

    def test_rmdir_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.rmdir("some/dir")

    def test_list_dir_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.list_dir("some/dir")

    def test_get_available_space_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.get_available_space()

    def test_get_total_space_inactive(self, remote_source):
        with pytest.raises(OSError, match="not active"):
            remote_source.get_total_space()


# ------------------------------------------------------------------
# P2P 요청 테스트 (활성 상태)
# ------------------------------------------------------------------


def _activate(source: RemoteSource) -> None:
    """테스트용으로 소스를 활성 상태로 전환."""
    source._active = True
    source._peer_address = "192.168.1.100:9090"


class TestRead:
    """read() 메서드 테스트."""

    def test_read_success(self, remote_source, httpx_mock):
        _activate(remote_source)
        file_data = b"hello world"
        encoded = base64.b64encode(file_data).decode("ascii")

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/read",
            json={"data": encoded},
        )

        result = remote_source.read("dir/file.enc")
        assert result == file_data

    def test_read_timeout(self, remote_source, httpx_mock):
        _activate(remote_source)
        # 릴레이 비활성: 직접 연결 timeout이 곧바로 OSError가 되는지 검증
        remote_source._relay_enabled = False

        httpx_mock.add_exception(
            httpx.TimeoutException("timed out"),
            url="http://192.168.1.100:9090/p2p/read",
        )

        with pytest.raises(OSError, match="timed out"):
            remote_source.read("dir/file.enc")

    def test_read_server_error(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/read",
            status_code=500,
            json={"error": "internal error"},
        )

        with pytest.raises(OSError, match="HTTP 500"):
            remote_source.read("dir/file.enc")

    def test_read_not_found(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/read",
            status_code=404,
            json={"error": "not found"},
        )

        with pytest.raises(OSError, match="HTTP 404"):
            remote_source.read("dir/missing.enc")


class TestRelayFallback:
    """직접 연결 실패 시 릴레이 fallback 테스트."""

    _RELAY_REQ = "https://api.stardustfs.io/relay/request"

    def test_direct_timeout_falls_back_to_relay(
        self, remote_source, httpx_mock
    ):
        """직접 연결 timeout이면 릴레이로 전환해 read에 성공한다."""
        _activate(remote_source)
        file_data = b"relayed bytes"
        encoded = base64.b64encode(file_data).decode("ascii")

        # 직접 연결: timeout
        httpx_mock.add_exception(
            httpx.TimeoutException("timed out"),
            url="http://192.168.1.100:9090/p2p/read",
        )
        # 릴레이: 요청 적재 → request_id
        httpx_mock.add_response(
            url=self._RELAY_REQ,
            method="POST",
            json={"request_id": "req-1"},
        )
        # 릴레이: 응답 long-poll → 대상 처리 결과
        httpx_mock.add_response(
            url="https://api.stardustfs.io/relay/response/req-1",
            method="GET",
            json={"status": 200, "result": {"data": encoded}},
        )

        result = remote_source.read("dir/file.enc")
        assert result == file_data
        # 직접 요청에는 피어 토큰이, 릴레이 payload 에는 토큰이 없다.
        direct, relay = httpx_mock.get_requests()[0], httpx_mock.get_requests()[1]
        assert json.loads(relay.content)["payload"].get("auth_token") is None
        assert direct.url.path == "/p2p/read"

    def test_direct_connect_error_falls_back_to_relay(
        self, remote_source, httpx_mock
    ):
        """직접 연결 실패(ConnectError)도 릴레이로 전환한다."""
        _activate(remote_source)

        httpx_mock.add_exception(
            httpx.ConnectError("refused"),
            url="http://192.168.1.100:9090/p2p/exists",
        )
        httpx_mock.add_response(
            url=self._RELAY_REQ,
            method="POST",
            json={"request_id": "req-2"},
        )
        httpx_mock.add_response(
            url="https://api.stardustfs.io/relay/response/req-2",
            method="GET",
            json={"status": 200, "result": {"exists": True}},
        )

        assert remote_source.exists("dir/file.enc") is True

    def test_relay_op_error_raises(self, remote_source, httpx_mock):
        """릴레이로 갔으나 대상이 오류 상태를 반환하면 OSError."""
        _activate(remote_source)

        httpx_mock.add_exception(
            httpx.TimeoutException("timed out"),
            url="http://192.168.1.100:9090/p2p/read",
        )
        httpx_mock.add_response(
            url=self._RELAY_REQ,
            method="POST",
            json={"request_id": "req-3"},
        )
        httpx_mock.add_response(
            url="https://api.stardustfs.io/relay/response/req-3",
            method="GET",
            json={"status": 404, "result": {"error": "File not found"}},
        )

        with pytest.raises(OSError, match="status=404"):
            remote_source.read("dir/missing.enc")

    def test_relay_disabled_raises_direct_error(
        self, remote_source, httpx_mock
    ):
        """릴레이 비활성 시 직접 연결 실패가 곧바로 OSError."""
        _activate(remote_source)
        remote_source._relay_enabled = False

        httpx_mock.add_exception(
            httpx.ConnectError("refused"),
            url="http://192.168.1.100:9090/p2p/read",
        )

        with pytest.raises(OSError, match="connection failed|direct failed"):
            remote_source.read("dir/file.enc")


class TestWrite:
    """write() 메서드 테스트."""

    def test_write_success(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/write",
            json={"bytes_written": 11},
        )

        # write는 예외 없이 완료되어야 함
        remote_source.write("dir/file.enc", b"hello world")

        # 요청 본문 검증
        request = httpx_mock.get_request()
        body = json.loads(request.content)
        assert body["physical_path"] == "dir/file.enc"
        assert body["auth_token"] == PEER_TOKEN  # 계정 토큰이 아니라 피어 토큰
        assert base64.b64decode(body["data"]) == b"hello world"


class TestDelete:
    """delete() 메서드 테스트."""

    def test_delete_success(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/delete",
            json={"success": True},
        )

        remote_source.delete("dir/file.enc")


class TestExists:
    """exists() 메서드 테스트."""

    def test_exists_true(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/exists",
            json={"exists": True},
        )

        assert remote_source.exists("dir/file.enc") is True

    def test_exists_false(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/exists",
            json={"exists": False},
        )

        assert remote_source.exists("dir/missing.enc") is False


class TestMkdir:
    """mkdir() 메서드 테스트."""

    def test_mkdir_success(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/mkdir",
            json={"success": True},
        )

        remote_source.mkdir("new/dir")


class TestRmdir:
    """rmdir() 메서드 테스트."""

    def test_rmdir_success(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/rmdir",
            json={"success": True},
        )

        remote_source.rmdir("old/dir")


class TestListDir:
    """list_dir() 메서드 테스트."""

    def test_list_dir_success(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/list",
            json={"entries": ["file1.enc", "file2.enc", "subdir"]},
        )

        result = remote_source.list_dir("some/dir")
        assert result == ["file1.enc", "file2.enc", "subdir"]

    def test_list_dir_empty(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/list",
            json={"entries": []},
        )

        result = remote_source.list_dir("empty/dir")
        assert result == []


class TestSpace:
    """get_available_space() / get_total_space() 테스트."""

    def test_get_available_space(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/space",
            json={"available": 5368709120, "total": 10737418240},
        )

        assert remote_source.get_available_space() == 5368709120

    def test_get_total_space(self, remote_source, httpx_mock):
        _activate(remote_source)

        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/space",
            json={"available": 5368709120, "total": 10737418240},
        )

        assert remote_source.get_total_space() == 10737418240


# ------------------------------------------------------------------
# 토큰 갱신 재시도 테스트
# ------------------------------------------------------------------


class TestTokenRefreshRetry:
    """토큰 만료 시 갱신 후 1회 재시도."""

    def test_retry_on_401(self, remote_source, auth_client, httpx_mock):
        """홀더가 401이면 피어 토큰 캐시를 비우고 새 토큰으로 1회 재시도한다."""
        _activate(remote_source)
        file_data = b"retried data"
        encoded = base64.b64encode(file_data).decode("ascii")

        # 첫 번째 요청: 401
        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/read",
            status_code=401,
            json={"error": "token expired"},
        )
        # 두 번째 요청 (재시도): 200
        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/read",
            json={"data": encoded},
        )

        result = remote_source.read("dir/file.enc")
        assert result == file_data
        remote_source._peer_tokens.invalidate.assert_called_once_with(
            remote_source.device_id
        )
        assert remote_source._peer_tokens.get.await_count == 2
        auth_client.refresh_token.assert_not_called()  # 계정 토큰은 건드리지 않는다

    def test_peer_token_failure_uses_relay_without_token(
        self, remote_source, httpx_mock
    ):
        """피어 토큰을 못 받으면 직접 요청 없이 릴레이로(릴레이에는 토큰이 없다)."""
        _activate(remote_source)
        remote_source._peer_tokens.get = AsyncMock(
            side_effect=PeerTokenError("holder not found")
        )
        encoded = base64.b64encode(b"viaRelay").decode("ascii")
        httpx_mock.add_response(
            url="https://api.stardustfs.io/relay/request", method="POST",
            json={"request_id": "req-pt"},
        )
        httpx_mock.add_response(
            url="https://api.stardustfs.io/relay/response/req-pt", method="GET",
            json={"status": 200, "result": {"data": encoded}},
        )

        assert remote_source.read("dir/file.enc") == b"viaRelay"
        relay_req = json.loads(httpx_mock.get_requests()[0].content)
        assert "auth_token" not in relay_req["payload"]
    def test_no_retry_on_second_401(
        self, remote_source, auth_client, httpx_mock
    ):
        """재시도 후에도 401이면 OSError 발생 (무한 루프 방지)."""
        _activate(remote_source)

        # 첫 번째: 401
        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/read",
            status_code=401,
            json={"error": "token expired"},
        )
        # 재시도: 또 401
        httpx_mock.add_response(
            url="http://192.168.1.100:9090/p2p/read",
            status_code=401,
            json={"error": "still expired"},
        )

        with pytest.raises(OSError, match="HTTP 401"):
            remote_source.read("dir/file.enc")


# ------------------------------------------------------------------
# 전송 캐스케이드: 직접 TCP → 홀펀칭 UDP → 릴레이 (_fallback)
# ------------------------------------------------------------------


class TestUdpFallback:
    """직접 TCP 실패 시 홀펀칭 UDP를 릴레이보다 먼저 시도한다."""

    @pytest.mark.asyncio
    async def test_udp_success_returns_result(self, remote_source):
        _activate(remote_source)

        async def udp(device_id, op, payload):
            assert op == "read" and payload.get("auth_token")
            return (200, {"data": "QQ=="})

        remote_source.set_udp_transport(udp)
        out = await remote_source._fallback(
            "/p2p/read", {"physical_path": "x", "auth_token": "t"},
            OSError("direct failed"),
        )
        assert out == {"data": "QQ=="}

    @pytest.mark.asyncio
    async def test_udp_non200_raises_without_relay(self, remote_source):
        _activate(remote_source)

        async def udp(device_id, op, payload):
            return (403, {})

        remote_source.set_udp_transport(udp)
        remote_source._relay_fallback = AsyncMock()
        with pytest.raises(OSError):
            await remote_source._fallback(
                "/p2p/read", {"auth_token": "t"}, OSError("d")
            )
        remote_source._relay_fallback.assert_not_called()

    @pytest.mark.asyncio
    async def test_udp_exception_falls_to_relay(self, remote_source):
        _activate(remote_source)

        async def udp(device_id, op, payload):
            raise OSError("punch failed")

        remote_source.set_udp_transport(udp)
        remote_source._relay_fallback = AsyncMock(return_value={"data": "relayed"})
        out = await remote_source._fallback(
            "/p2p/read", {"auth_token": "t"}, OSError("d")
        )
        assert out == {"data": "relayed"}
        remote_source._relay_fallback.assert_called_once()


# ------------------------------------------------------------------
# 직접 TCP 도달 가능성 판단 (같은 LAN 전용)
# ------------------------------------------------------------------


class TestDirectTcpViable:
    """direct_tcp_viable: 도달 불가 주소는 직접 TCP를 건너뛴다."""

    def test_public_address_is_viable(self):
        """공인 주소는 시도할 가치가 있다(상시 홀더 등)."""
        from stardustlib.remote_source import direct_tcp_viable

        assert direct_tcp_viable("8.8.8.8:9090") is True

    def test_loopback_is_viable(self):
        """같은 머신(로컬/테스트)은 시도한다."""
        from stardustlib.remote_source import direct_tcp_viable

        assert direct_tcp_viable("127.0.0.1:9090") is True

    def test_hostname_is_viable(self):
        """IP로 파싱 불가(호스트명)면 판단할 수 없으므로 시도한다."""
        from stardustlib.remote_source import direct_tcp_viable

        assert direct_tcp_viable("peer.example.com:9090") is True

    def test_empty_address_not_viable(self):
        from stardustlib.remote_source import direct_tcp_viable

        assert direct_tcp_viable(None) is False
        assert direct_tcp_viable("") is False

    def test_private_address_in_other_subnet_not_viable(self, monkeypatch):
        """다른 네트워크의 사설 IP는 도달 불가 — 시도하지 않는다."""
        from stardustlib import remote_source

        monkeypatch.setattr(remote_source, "_local_ip", lambda: "192.168.1.10")
        assert remote_source.direct_tcp_viable("10.5.5.5:9090") is False
        assert remote_source.direct_tcp_viable("192.168.77.11:9090") is False

    def test_private_address_in_same_subnet_is_viable(self, monkeypatch):
        """같은 LAN(/24)이면 직접 TCP가 가장 빠른 경로 — 시도한다."""
        from stardustlib import remote_source

        monkeypatch.setattr(remote_source, "_local_ip", lambda: "192.168.1.10")
        assert remote_source.direct_tcp_viable("192.168.1.50:9090") is True

    def test_not_viable_when_local_ip_unknown(self, monkeypatch):
        """로컬 IP를 모르면 사설 주소는 보수적으로 건너뛴다."""
        from stardustlib import remote_source

        monkeypatch.setattr(remote_source, "_local_ip", lambda: None)
        assert remote_source.direct_tcp_viable("192.168.1.50:9090") is False

    def test_unreachable_peer_skips_direct_and_uses_udp(
        self, remote_source, monkeypatch
    ):
        """도달 불가 주소면 직접 TCP 없이 곧바로 홀펀칭 UDP로 간다."""
        from stardustlib import remote_source as mod

        _activate(remote_source)
        # 픽스처 주소(192.168.1.100)를 다른 서브넷으로 만들어 도달 불가로 판정
        monkeypatch.setattr(mod, "_local_ip", lambda: "10.0.0.5")

        calls = []

        async def udp(device_id, op, payload):
            calls.append(op)
            return (200, {"data": "QQ=="})

        remote_source.set_udp_transport(udp)
        # httpx 요청이 하나도 없어야 한다(httpx_mock 미등록이므로 호출 시 실패)
        data = remote_source.read("dir/file.enc")
        assert data == b"A"
        assert calls == ["read"]
