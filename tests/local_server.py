"""구현된 서버를 임시 DB와 127.0.0.1 로컬 포트로 띄우는 통합 테스트 지원 모듈.

격리 방식
- 서버 저장소 경로는 환경변수 ``STARDUST_SERVER_REPO`` 로만 받는다(없으면 통합 테스트는 skip).
- 서버 설정은 모두 ``STARDUST_*`` 환경변수로 덮어쓴다: DB(``STARDUST_DATABASE_URL``)와 로그
  디렉터리는 임시 폴더, JWT 비밀키는 테스트 전용 값, 바인드는 ``127.0.0.1`` + 빈 포트,
  UDP 랑데부와 OAuth는 끈다. 서버 저장소의 ``.env``/``data/`` 는 쓰지 않는다.
- 접속 대상은 ``assert_loopback`` 을 통과한 URL만 허용한다. 외부 URL 기본값은 없다.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

JWT_SECRET = "local-integration-secret-" + "k" * 32


def assert_loopback(url: str) -> str:
    """URL 호스트가 루프백이 아니면 즉시 실패한다(운영/외부 접속 방지)."""
    host = urlparse(url).hostname
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise AssertionError(f"로컬 서버가 아닌 URL은 쓸 수 없습니다: {url}")
    return url


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class LocalServer:
    url: str
    db_path: str
    process: subprocess.Popen
    log_path: str

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()


def server_python(repo: str) -> str:
    scripts = "Scripts" if os.name == "nt" else "bin"
    exe = "python.exe" if os.name == "nt" else "python"
    path = os.path.join(repo, ".venv", scripts, exe)
    return path if os.path.exists(path) else sys.executable


def start_server(repo: str, workdir: str) -> LocalServer:
    port = free_port()
    db_path = os.path.join(workdir, "server.db")
    log_dir = os.path.join(workdir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith("STARDUST_")  # 호스트 환경의 서버/클라이언트 설정을 끌어오지 않는다
    }
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONPATH": repo,
        "STARDUST_JWT_SECRET_KEY": JWT_SECRET,
        "STARDUST_DATABASE_URL": db_path,
        "STARDUST_LOG_DIR": log_dir,
        "STARDUST_HOST": "127.0.0.1",
        "STARDUST_PORT": str(port),
        "STARDUST_RENDEZVOUS_ENABLED": "false",
        "STARDUST_RENDEZVOUS_HOST": "127.0.0.1",
        "STARDUST_DEBUG": "false",
    })
    stdout_path = os.path.join(workdir, "server.stdout.log")
    out = open(stdout_path, "wb")
    process = subprocess.Popen(
        [server_python(repo), "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=repo, env=env, stdout=out, stderr=subprocess.STDOUT,
    )
    url = assert_loopback(f"http://127.0.0.1:{port}")
    deadline = time.time() + 40
    while time.time() < deadline:
        if process.poll() is not None:
            break
        try:
            if httpx.get(f"{url}/robots.txt", timeout=1.0).status_code < 500:
                return LocalServer(url, db_path, process, stdout_path)
        except httpx.HTTPError:
            time.sleep(0.2)
    process.kill()
    with open(stdout_path, encoding="utf-8", errors="replace") as f:
        tail = f.read()[-2000:]
    raise RuntimeError(f"로컬 서버 기동 실패:\n{tail}")


# --- 테스트용 토큰 위조(서버의 테스트 전용 비밀키로만 서명) ---


def _b64(obj) -> str:
    raw = json.dumps(obj, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def sign_jwt(payload: dict) -> str:
    head = _b64({"alg": "HS256", "typ": "JWT"})
    body = _b64(payload)
    sig = hmac.new(JWT_SECRET.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}." + base64.urlsafe_b64encode(sig).rstrip(b"=").decode()


def insert_legacy_refresh(server: LocalServer, user_id: str) -> str:
    """컷오버 이전 형태(aud 없음)의 refresh 토큰을 임시 DB에 직접 심는다."""
    token = sign_jwt({
        "sub": user_id, "type": "refresh", "jti": uuid.uuid4().hex,
        "exp": int(time.time()) + 86400,
    })
    conn = sqlite3.connect(server.db_path, timeout=10)
    try:
        conn.execute(
            "INSERT INTO refresh_tokens (user_id, token_hash, expires_at, audience) "
            "VALUES (?, ?, ?, 'legacy')",
            (user_id, hashlib.sha256(token.encode()).hexdigest(), "2099-01-01T00:00:00"),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def new_email() -> str:
    return f"it-{uuid.uuid4().hex[:10]}@example.com"


def tempdir() -> str:
    return tempfile.mkdtemp(prefix="stardust-it-")
