"""외부 URL 기본값 회귀 방지: 통합/E2E 테스트는 로컬(루프백) 서버만 대상으로 한다."""

from __future__ import annotations

import os
import re

import pytest

from tests import local_server as ls


@pytest.mark.parametrize("url", ["http://127.0.0.1:8123", "http://localhost:9"])
def test_loopback_urls_are_allowed(url):
    assert ls.assert_loopback(url) == url


@pytest.mark.parametrize(
    "url", ["https://stardustfs.noizze.net", "https://api.example.test", "http://10.0.0.5:8000"]
)
def test_non_loopback_urls_are_rejected(url):
    with pytest.raises(AssertionError):
        ls.assert_loopback(url)


def test_no_test_defaults_to_an_external_server():
    """STARDUST_TEST_SERVER_URL 의 기본값(두 번째 인자)이 http(s) URL 인 테스트가 없어야 한다."""
    here = os.path.dirname(os.path.abspath(__file__))
    pattern = re.compile(r"STARDUST_TEST_SERVER_URL[\"']\s*,\s*[\"']https?://")
    offenders = []
    for name in sorted(os.listdir(here)):
        if name.endswith(".py"):
            with open(os.path.join(here, name), encoding="utf-8") as f:
                if pattern.search(f.read()):
                    offenders.append(name)
    assert offenders == [], f"외부 URL 기본값이 있는 테스트: {offenders}"


def test_realserver_e2e_modules_skip_without_explicit_url():
    """실서버 E2E 4개는 URL 이 비면 모듈 전체를 skip 한다(기본값이 비어 있다)."""
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ("test_device_transfer_e2e", "test_multidevice_sync_e2e",
                 "test_relay_e2e", "test_sync_longpoll_e2e"):
        with open(os.path.join(here, name + ".py"), encoding="utf-8") as f:
            source = f.read()
        assert 'os.environ.get("STARDUST_TEST_SERVER_URL", "")' in source, name
        assert "allow_module_level=True" in source, name
