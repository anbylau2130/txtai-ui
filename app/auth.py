"""鉴权。

- 浏览器：登录后发放 HMAC 签名的 HttpOnly Cookie；修改类请求要求同源并带自定义头（防 CSRF）
- 脚本 / MCP 客户端：HTTP Basic（curl -u）或 Bearer（Authorization: Bearer <密码>）
- 未设置 KB_PASSWORD 时认证关闭（仅建议在可信内网使用）
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .config import Config

COOKIE = "kb_session"
MAX_FAILS, FAIL_WINDOW = 10, 300


class Auth:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.secret = self._load_secret(cfg.secret_path)
        self._lock = threading.Lock()
        self._fails: dict[str, deque] = defaultdict(deque)

    @staticmethod
    def _load_secret(path) -> bytes:
        if path.exists():
            data = path.read_bytes().strip()
            if len(data) >= 32:
                return data
        data = secrets.token_bytes(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return data

    # ------------------------------------------------------------------ 密码 / 令牌
    def check(self, username: str, password: str) -> bool:
        return hmac.compare_digest(username.encode(), self.cfg.username.encode()) and hmac.compare_digest(
            password.encode(), self.cfg.password.encode()
        )

    def _sign(self, payload: bytes) -> str:
        return hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    def make_token(self, username: str) -> str:
        exp = int(time.time()) + self.cfg.session_days * 86400
        return f"{exp}.{username}.{self._sign(f'{exp}.{username}'.encode())}"

    def verify_token(self, token: str | None) -> str | None:
        if not token:
            return None
        try:
            exp, username, sig = token.split(".")
            if not hmac.compare_digest(self._sign(f"{exp}.{username}".encode()), sig):
                return None
            if int(exp) < time.time() or username != self.cfg.username:
                return None
            return username
        except (ValueError, TypeError):
            return None

    # ------------------------------------------------------------------ 登录限流
    def _client(self, request: Request) -> str:
        fwd = request.headers.get("x-forwarded-for")
        return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?"))

    def _throttled(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._fails[key]
            while q and q[0] < now - FAIL_WINDOW:
                q.popleft()
            return len(q) >= MAX_FAILS

    def _record_fail(self, key: str) -> None:
        with self._lock:
            self._fails[key].append(time.time())

    def login(self, request: Request, username: str, password: str) -> str:
        if not self.cfg.auth_enabled:
            return self.make_token(self.cfg.username)
        key = self._client(request)
        if self._throttled(key):
            raise HTTPException(429, "登录失败次数过多，请 5 分钟后再试")
        if not self.check(username or "", password or ""):
            self._record_fail(key)
            raise HTTPException(401, "账号或密码错误")
        with self._lock:
            self._fails.pop(key, None)
        return self.make_token(self.cfg.username)

    @staticmethod
    def cookie_max_age(cfg: Config) -> int:
        return cfg.session_days * 86400

    def is_secure(self, request: Request) -> bool:
        proto = request.headers.get("x-forwarded-proto", "")
        return request.url.scheme == "https" or proto.split(",")[0].strip() == "https"

    # ------------------------------------------------------------------ FastAPI 依赖
    async def __call__(self, request: Request) -> str:
        """校验请求并返回用户名；失败抛 401。"""
        if not self.cfg.auth_enabled:
            return "anonymous"
        user = self.verify_token(request.cookies.get(COOKIE))
        if user:
            self._csrf_check(request)
            return user
        header = request.headers.get("authorization", "")
        scheme, _, cred = header.partition(" ")
        if scheme.lower() == "basic" and cred:
            try:
                raw = base64.b64decode(cred).decode("utf-8")
                username, _, password = raw.partition(":")
            except (binascii.Error, UnicodeDecodeError, ValueError):
                raise HTTPException(401, "认证头格式错误", headers={"WWW-Authenticate": "Basic"})
            if self.check(username, password):
                return username
        elif scheme.lower() == "bearer" and cred:
            if hmac.compare_digest(cred.strip().encode(), self.cfg.password.encode()):
                return self.cfg.username
        raise HTTPException(401, "需要登录", headers={"WWW-Authenticate": "Basic"})

    @staticmethod
    def _csrf_check(request: Request) -> None:
        """Cookie 鉴权的修改类请求：必须带自定义头 X-Requested-With（跨站表单无法设置），且 Origin 同源。"""
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return
        if request.headers.get("x-requested-with", "") != "kb":
            raise HTTPException(403, "缺少防跨站校验头")
        origin = request.headers.get("origin") or request.headers.get("referer")
        if origin:
            host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
            if not origin.startswith(("http://" + host, "https://" + host)):
                raise HTTPException(403, "跨站请求被拒绝")
