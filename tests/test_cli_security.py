"""보안 보완 CLI 테스트: enroll / key / metadata, login 제거, 암호 입력 규칙.

서버는 ``tests/key_mock.py`` 의 로컬 mock 이다(운영 서버 접속 없음).
"""

from __future__ import annotations

import argparse
import os

import pytest
import pytest_asyncio

from stardustlib.cli import commands_security
from stardustlib.cli.dispatcher import add_subcommands, is_cli_command
from stardustlib.credential_store import CredentialStore
from stardustlib.gui import actions
from stardustlib.key_backup_engine import KeyBackupEngine
from stardustlib.key_setup import KeyPrompts
from tests.key_mock import MockKeyServer

PASSWORD = "cli-backup-password"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(KeyBackupEngine, "PBKDF2_ITERATIONS", 1000)


@pytest_asyncio.fixture
async def server():
    s = MockKeyServer()
    await s.start()
    yield s
    await s.stop()


@pytest.fixture
def prompts(monkeypatch):
    """getpass 대신 고정 입력을 쓴다."""
    p = KeyPrompts(
        new_password=lambda: PASSWORD, password=lambda: PASSWORD,
        confirm_replace=lambda: True,
    )
    monkeypatch.setattr(commands_security, "make_prompts", lambda: p)
    return p


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", "-c", default=argparse.SUPPRESS)
    parser.add_argument("--config", "-c")
    sub = parser.add_subparsers(dest="command")
    add_subcommands(sub, common)
    return parser


def _args(cfg: str, **kw) -> argparse.Namespace:
    return argparse.Namespace(config=cfg, **kw)


def _config(tmp_path, server) -> str:
    return actions.create_config(str(tmp_path / "base"), server.url, "pc-1")


# --- 인자 파싱 ---


def test_login_command_is_removed():
    assert is_cli_command("login") is False
    with pytest.raises(SystemExit):
        _parser().parse_args(["login", "--config", "c.json"])


def test_new_commands_are_registered_and_parse():
    parser = _parser()
    ns = parser.parse_args(["enroll", "--code", "7KQ2-M9XD", "--server", "http://s", "-c", "c"])
    assert (ns.command, ns.code, ns.server, ns.config) == (
        "enroll", "7KQ2-M9XD", "http://s", "c"
    )
    ns = parser.parse_args(["key", "restore", "--replace", "--config", "c"])
    assert (ns.command, ns.key_command, ns.replace) == ("key", "restore", True)
    assert parser.parse_args(["key", "rewrap", "-c", "c"]).key_command == "rewrap"
    assert parser.parse_args(["key", "upgrade-backup", "-c", "c"]).key_command == "upgrade-backup"
    ns = parser.parse_args(["metadata", "versions", "--json", "-c", "c"])
    assert (ns.metadata_command, ns.json) == ("versions", True)
    ns = parser.parse_args(["metadata", "restore", "--version", "7", "-c", "c"])
    assert (ns.metadata_command, ns.version) == ("restore", 7)
    for command in ("enroll", "key", "metadata", "logout"):
        assert is_cli_command(command)


def test_enroll_has_no_password_or_email_options():
    """계정 비밀번호/이메일/키 암호를 인자로 받는 옵션이 없다(셸 이력·프로세스 목록 노출 방지)."""
    parser = _parser()
    for forbidden in ("--password", "--email", "--key-password"):
        with pytest.raises(SystemExit):
            parser.parse_args(["enroll", forbidden, "x", "-c", "c"])


# --- enroll ---


@pytest.mark.asyncio
async def test_cmd_enroll_registers_and_creates_key(tmp_path, server, prompts, capsysbinary):
    cfg = _config(tmp_path, server)
    server.codes["7KQ2M9XD"] = "dev-cli"

    rc = await commands_security.cmd_enroll(_args(cfg, code="7KQ2-M9XD", server=None))

    assert rc == 0
    out = capsysbinary.readouterr().out.decode("utf-8")
    assert "등록 완료" in out and "dev-cli" in out
    base = tmp_path / "base"
    assert (base / "master.key").stat().st_size == 32
    stored = CredentialStore(str(base / "metadata.db")).load()
    assert stored["version"] == 2 and stored["device_id"] == "dev-cli"
    assert "key_password" not in stored and "email" not in stored


@pytest.mark.asyncio
async def test_cmd_enroll_updates_server_url_from_flag(tmp_path, server, prompts):
    cfg = actions.create_config(str(tmp_path / "base"), None, "pc-1")
    server.codes["ABCD1234"] = "dev-x"
    rc = await commands_security.cmd_enroll(
        _args(cfg, code="ABCD-1234", server=server.url)
    )
    assert rc == 0
    import json

    with open(cfg, encoding="utf-8") as f:
        assert json.load(f)["server"]["url"] == server.url


@pytest.mark.asyncio
async def test_cmd_enroll_invalid_code_exit_code(tmp_path, server, prompts, capsys):
    cfg = _config(tmp_path, server)
    rc = await commands_security.cmd_enroll(_args(cfg, code="ZZZZ-0000", server=None))
    assert rc == 1
    assert "등록 실패" in capsys.readouterr().err
    assert not (tmp_path / "base" / "master.key").exists()


@pytest.mark.asyncio
async def test_cmd_enroll_key_failure_exits_3_but_stays_registered(
    tmp_path, server, prompts, monkeypatch, capsys
):
    server.seed(KeyBackupEngine().encrypt_for_backup(os.urandom(32), PASSWORD))
    server.codes["EEEE6666"] = "dev-k"
    cfg = _config(tmp_path, server)
    wrong = KeyPrompts(new_password=lambda: "x" * 9, password=lambda: "wrong-pass-123")
    monkeypatch.setattr(commands_security, "make_prompts", lambda: wrong)

    rc = await commands_security.cmd_enroll(_args(cfg, code="EEEE-6666", server=None))
    assert rc == 3
    assert "key restore" in capsys.readouterr().err
    assert CredentialStore(str(tmp_path / "base" / "metadata.db")).load()["device_id"] == "dev-k"


# --- key ---


async def _enrolled(tmp_path, server, prompts) -> str:
    cfg = _config(tmp_path, server)
    server.codes["FFFF7777"] = "dev-key"
    assert await commands_security.cmd_enroll(_args(cfg, code="FFFF-7777", server=None)) == 0
    return cfg


@pytest.mark.asyncio
async def test_cmd_key_restore_replace_flow(tmp_path, server, prompts, capsysbinary):
    cfg = await _enrolled(tmp_path, server, prompts)
    key_file = tmp_path / "base" / "master.key"
    server_key = key_file.read_bytes()
    key_file.write_bytes(os.urandom(32))  # 로컬 키가 어긋난 상황

    # --replace 없이는 중단하고 로컬을 건드리지 않는다
    local = key_file.read_bytes()
    rc = await commands_security.cmd_key(_args(cfg, key_command="restore", replace=False))
    assert rc == 1 and key_file.read_bytes() == local

    rc = await commands_security.cmd_key(_args(cfg, key_command="restore", replace=True))
    assert rc == 0
    assert key_file.read_bytes() == server_key
    backups = [p for p in os.listdir(key_file.parent) if p.startswith("master.key.bak-")]
    assert len(backups) == 1 and (key_file.parent / backups[0]).read_bytes() == local


@pytest.mark.asyncio
async def test_cmd_key_rewrap_and_upgrade(tmp_path, server, prompts, monkeypatch):
    cfg = await _enrolled(tmp_path, server, prompts)
    master = (tmp_path / "base" / "master.key").read_bytes()

    changed = KeyPrompts(new_password=lambda: "another-pass-999", password=lambda: PASSWORD)
    monkeypatch.setattr(commands_security, "make_prompts", lambda: changed)
    assert await commands_security.cmd_key(_args(cfg, key_command="rewrap")) == 0
    assert KeyBackupEngine().decrypt_from_backup(server.blob, "another-pass-999") == master

    # 이미 v2 → upgrade-backup 은 아무것도 쓰지 않는다
    puts = len(server.put_log)
    new_pw = KeyPrompts(new_password=lambda: "x" * 9, password=lambda: "another-pass-999")
    monkeypatch.setattr(commands_security, "make_prompts", lambda: new_pw)
    assert await commands_security.cmd_key(_args(cfg, key_command="upgrade-backup")) == 0
    assert len(server.put_log) == puts


@pytest.mark.asyncio
async def test_cmd_key_requires_enrolled_device(tmp_path, server, prompts, capsys):
    cfg = _config(tmp_path, server)
    rc = await commands_security.cmd_key(_args(cfg, key_command="restore", replace=False))
    assert rc == 1
    assert "등록" in capsys.readouterr().err


# --- 암호 입력 규칙 ---


def test_new_password_requires_length_and_confirmation(monkeypatch, capsys):
    answers = iter(["short", "long-enough-pw", "mismatch-pw", "long-enough-pw", "long-enough-pw"])
    monkeypatch.setattr(commands_security.getpass, "getpass", lambda _p: next(answers))
    assert commands_security._ask_new_password() == "long-enough-pw"
    err = capsys.readouterr().err
    assert "8자 이상" in err and "일치하지 않습니다" in err


def test_new_password_gives_up_after_three_attempts(monkeypatch):
    monkeypatch.setattr(commands_security.getpass, "getpass", lambda _p: "short")
    with pytest.raises(commands_security.PromptCancelled):
        commands_security._ask_new_password()


def test_key_password_is_not_read_from_environment(monkeypatch):
    """STARDUST_KEY_PASSWORD 환경변수는 더 이상 쓰지 않는다(매번 대화형 입력)."""
    monkeypatch.setenv("STARDUST_KEY_PASSWORD", "from-environment")
    asked = []
    monkeypatch.setattr(
        commands_security.getpass, "getpass", lambda p: asked.append(p) or "typed-by-user"
    )
    assert commands_security.make_prompts().password() == "typed-by-user"
    assert asked  # 반드시 사용자에게 물었다
    import inspect

    source = inspect.getsource(commands_security) + inspect.getsource(
        __import__("stardustlib.key_setup", fromlist=["x"])
    )
    assert "STARDUST_KEY_PASSWORD" not in source
