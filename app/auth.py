"""Optional shared-token access protection for remote deployments."""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from fastapi import Request, WebSocket
from starlette.responses import Response

ACCESS_TOKEN = os.environ.get("SIMUL_ACCESS_TOKEN", "").strip()
COOKIE_NAME = "simul_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
LOGIN_WINDOW_SECONDS = int(os.environ.get("SIMUL_LOGIN_WINDOW_SECONDS", "60") or 60)
LOGIN_MAX_FAILURES = int(os.environ.get("SIMUL_LOGIN_MAX_FAILURES", "5") or 5)
LOGIN_GLOBAL_MAX_FAILURES = int(
    os.environ.get("SIMUL_LOGIN_GLOBAL_MAX_FAILURES", "30") or 30
)
ALLOWED_ORIGINS = {
    item.strip().rstrip("/")
    for item in os.environ.get("SIMUL_ALLOWED_ORIGINS", "").split(",")
    if item.strip()
}


def enabled() -> bool:
    return bool(ACCESS_TOKEN)


def _signature(expires: int) -> str:
    message = f"simul-session-v1:{expires}".encode()
    return hmac.new(ACCESS_TOKEN.encode(), message, hashlib.sha256).hexdigest()


def issue_session() -> str:
    expires = int(time.time()) + SESSION_TTL_SECONDS
    return f"{expires}.{_signature(expires)}"


def verify_session(value: str | None) -> bool:
    if not value:
        return False
    try:
        expires_text, signature = value.split(".", 1)
        expires = int(expires_text)
    except (TypeError, ValueError):
        return False
    if expires < int(time.time()):
        return False
    try:
        return hmac.compare_digest(
            signature.encode("utf-8"), _signature(expires).encode("utf-8")
        )
    except (UnicodeEncodeError, TypeError):
        return False


def verify_token(token: str | None) -> bool:
    if not ACCESS_TOKEN or not token:
        return False
    try:
        return hmac.compare_digest(
            token.encode("utf-8"), ACCESS_TOKEN.encode("utf-8")
        )
    except (UnicodeEncodeError, TypeError):
        return False


def _bearer(headers: object) -> str | None:
    value = getattr(headers, "get", lambda *_: None)("authorization") or ""
    if not value.lower().startswith("bearer "):
        return None
    return value[7:].strip() or None


def request_authenticated(request: Request) -> bool:
    if not enabled():
        return True
    if verify_session(request.cookies.get(COOKIE_NAME)):
        return True
    token = request.headers.get("x-access-token") or _bearer(request.headers)
    return verify_token(token)


def websocket_authenticated(websocket: WebSocket) -> bool:
    if not enabled():
        return True
    if verify_session(websocket.cookies.get(COOKIE_NAME)):
        return True
    return verify_token(
        websocket.headers.get("x-access-token") or _bearer(websocket.headers)
    )


def origin_allowed(headers: object) -> bool:
    """Validate the browser Origin header for WebSocket handshakes.

    Browsers always send Origin for cross-origin WebSocket attempts.  Explicit
    allow-list entries take precedence; otherwise the Origin's host must match
    the request Host (same-origin).  Missing Origin is allowed for native/CLI
    clients, which are not subject to browser CSRF.
    """
    origin = (getattr(headers, "get", lambda *_: None)("origin") or "").strip()
    if not origin:
        return True
    normalized = origin.rstrip("/")
    if ALLOWED_ORIGINS:
        return normalized in ALLOWED_ORIGINS
    host = (getattr(headers, "get", lambda *_: None)("host") or "").strip().lower()
    if not host:
        return False
    try:
        parsed = urlparse(normalized)
    except Exception:  # noqa: BLE001
        return False
    return parsed.scheme in {"http", "https"} and parsed.netloc.lower() == host


class LoginLimiter:
    """Small in-memory failed-login limiter (per client IP + global)."""

    def __init__(
        self,
        *,
        window_seconds: int = LOGIN_WINDOW_SECONDS,
        max_failures: int = LOGIN_MAX_FAILURES,
        global_max_failures: int = LOGIN_GLOBAL_MAX_FAILURES,
    ) -> None:
        self.window = max(1, int(window_seconds))
        self.max_failures = max(1, int(max_failures))
        self.global_max_failures = max(1, int(global_max_failures))
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._global: deque[float] = deque()
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window
        for key in list(self._failures):
            queue = self._failures[key]
            while queue and queue[0] < cutoff:
                queue.popleft()
            if not queue:
                del self._failures[key]
        while self._global and self._global[0] < cutoff:
            self._global.popleft()

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            queue = self._failures.get(key)
            per_ip_blocked = queue is not None and len(queue) >= self.max_failures
            global_blocked = len(self._global) >= self.global_max_failures
            if not per_ip_blocked and not global_blocked:
                return True, 0
            ages: list[float] = []
            if per_ip_blocked and queue:
                ages.append(now - queue[0])
            if global_blocked and self._global:
                ages.append(now - self._global[0])
            retry = max(1, int(self.window - min(ages) + 0.999))
            return False, retry

    def fail(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._failures[key].append(now)
            self._global.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
            self._global.clear()


LOGIN_LIMITER = LoginLimiter()


def client_key(request: Request) -> str:
    """Client IP for login rate limiting.

    ``X-Forwarded-For`` is only trusted when the direct peer is loopback (the
    documented Caddy reverse-proxy setup) or when ``SIMUL_TRUST_PROXY=1`` is
    explicitly set.  A direct non-loopback connection cannot spoof the per-IP
    limit by sending XFF itself.
    """
    direct = getattr(request.client, "host", None) or "unknown"
    trust_env = os.environ.get("SIMUL_TRUST_PROXY", "").strip().lower()
    trust = (
        trust_env in {"1", "true", "yes", "on"}
        if trust_env
        else direct in {"127.0.0.1", "::1", "localhost"}
    )
    if trust:
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return direct


def _secure(request: Request) -> bool:
    override = os.environ.get("SIMUL_COOKIE_SECURE", "").strip().lower()
    if override:
        return override not in {"0", "false", "no", "off"}
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return proto.split(",")[0].strip().lower() == "https"


def set_session_cookie(response: Response, request: Request) -> None:
    response.set_cookie(
        COOKIE_NAME,
        issue_session(),
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        secure=_secure(request),
        samesite="strict",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")


def login_page() -> str:
    return """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>本地同声传译 · 登录</title>
  <style>
    :root { color-scheme: dark; }
    body {
      margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: radial-gradient(circle at 70% 20%, #1f2937, #080d16 65%);
      color: #f8fafc; font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
    }
    .card {
      width: min(420px, calc(100vw - 32px)); padding: 32px;
      border: 1px solid rgba(148, 163, 184, .24); border-radius: 20px;
      background: rgba(15, 23, 42, .88); box-shadow: 0 24px 70px rgba(0,0,0,.35);
    }
    .mark {
      width: 44px; height: 44px; border-radius: 13px; display: grid;
      place-items: center; color: #0b1220; background: #fb923c;
      font-size: 24px; font-weight: 800; margin-bottom: 18px;
    }
    h1 { margin: 0 0 8px; font-size: 25px; letter-spacing: .01em; }
    p { margin: 0 0 22px; color: #94a3b8; line-height: 1.6; font-size: 14px; }
    label { display: block; margin-bottom: 8px; color: #cbd5e1; font-size: 13px; }
    input {
      width: 100%; box-sizing: border-box; padding: 13px 14px;
      border: 1px solid #334155; border-radius: 10px; background: #0b1220;
      color: #f8fafc; font-size: 15px; outline: none;
    }
    input:focus { border-color: #2dd4bf; box-shadow: 0 0 0 3px rgba(45,212,191,.15); }
    button {
      width: 100%; margin-top: 16px; padding: 13px 16px; border: 0;
      border-radius: 10px; background: #2dd4bf; color: #06201e;
      font-weight: 700; font-size: 15px; cursor: pointer;
    }
    button:disabled { opacity: .6; cursor: wait; }
    .error { min-height: 20px; margin-top: 10px; color: #fb7185; font-size: 13px; }
  </style>
</head>
<body>
  <form class="card" id="login-form">
    <div class="mark">◉</div>
    <h1>访问令牌</h1>
    <p>该同传服务已开启访问保护。请输入管理员配置的访问令牌。</p>
    <label for="token">访问令牌</label>
    <input id="token" name="token" type="password" autocomplete="current-password"
           autofocus required>
    <button id="submit" type="submit">进入</button>
    <div class="error" id="error" role="alert"></div>
  </form>
  <script>
    document.getElementById("login-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const token = document.getElementById("token").value;
      const error = document.getElementById("error");
      const button = document.getElementById("submit");
      error.textContent = "";
      button.disabled = true;
      try {
        const response = await fetch("/api/login", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({token})
        });
        if (response.ok) {
          window.location.reload();
          return;
        }
        error.textContent = "访问令牌不正确，请重试。";
      } catch (exc) {
        error.textContent = "无法连接服务，请稍后重试。";
      } finally {
        button.disabled = false;
      }
    });
  </script>
</body>
</html>"""
