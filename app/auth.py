"""Optional shared-token access protection for remote deployments."""

from __future__ import annotations

import base64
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
SESSION_SECRET = os.environ.get("SIMUL_SESSION_SECRET", "").strip()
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


def _parse_user_tokens(raw: str) -> dict[str, str]:
    """Parse ``alice:tokenA,bob:tokenB`` into token -> user."""
    mapping: dict[str, str] = {}
    for item in raw.split(","):
        entry = item.strip()
        if not entry:
            continue
        name, sep, token = entry.partition(":")
        name = name.strip()
        token = token.strip()
        if not sep or not name or not token:
            continue
        mapping[token] = name
    return mapping


USER_TOKENS: dict[str, str] = _parse_user_tokens(
    os.environ.get("SIMUL_USER_TOKENS", "")
)


def enabled() -> bool:
    return bool(ACCESS_TOKEN or USER_TOKENS)


def user_names() -> list[str]:
    """Configured named users (for quotas / management status)."""
    return sorted(set(USER_TOKENS.values()))


def _secret() -> bytes:
    if ACCESS_TOKEN:
        return ACCESS_TOKEN.encode("utf-8")
    if SESSION_SECRET:
        return SESSION_SECRET.encode("utf-8")
    if USER_TOKENS:
        # Stable fallback so sessions survive restarts when only user tokens
        # are configured.  Set SIMUL_SESSION_SECRET to rotate independently.
        material = "|".join(sorted(USER_TOKENS))
        return hashlib.sha256(material.encode("utf-8")).hexdigest().encode("utf-8")
    return b""


def _v1_signature(expires: int) -> str:
    message = f"simul-session-v1:{expires}".encode()
    return hmac.new(_secret(), message, hashlib.sha256).hexdigest()


def _v2_signature(expires: int, user_b64: str) -> str:
    message = f"simul-session-v2:{expires}:{user_b64}".encode()
    return hmac.new(_secret(), message, hashlib.sha256).hexdigest()


def _encode_user(user: str) -> str:
    return base64.urlsafe_b64encode(user.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_user(encoded: str) -> str | None:
    try:
        padding = "=" * (-len(encoded) % 4)
        return base64.urlsafe_b64decode(encoded + padding).decode("utf-8")
    except Exception:  # noqa: BLE001
        return None


def issue_session(user: str | None = None) -> str:
    """Issue a signed cookie value; named users get a v2 payload."""
    expires = int(time.time()) + SESSION_TTL_SECONDS
    secret = _secret()
    if user and user not in {"shared", "anonymous"} and secret:
        user_b64 = _encode_user(user)
        return f"{expires}.{user_b64}.{_v2_signature(expires, user_b64)}"
    return f"{expires}.{_v1_signature(expires)}"


def session_identity(value: str | None) -> str | None:
    """Return the user identity stored in a valid cookie, else ``None``."""
    if not value:
        return None
    secret = _secret()
    if not secret:
        return None
    parts = value.split(".")
    if len(parts) == 2:
        expires_text, signature = parts
        try:
            expires = int(expires_text)
        except ValueError:
            return None
        if expires < int(time.time()):
            return None
        try:
            ok = hmac.compare_digest(
                signature.encode("utf-8"), _v1_signature(expires).encode("utf-8")
            )
        except (UnicodeEncodeError, TypeError):
            return None
        return "shared" if ok else None
    if len(parts) == 3:
        expires_text, user_b64, signature = parts
        try:
            expires = int(expires_text)
        except ValueError:
            return None
        if expires < int(time.time()):
            return None
        try:
            ok = hmac.compare_digest(
                signature.encode("utf-8"),
                _v2_signature(expires, user_b64).encode("utf-8"),
            )
        except (UnicodeEncodeError, TypeError):
            return None
        if not ok:
            return None
        return _decode_user(user_b64)
    return None


def verify_session(value: str | None) -> bool:
    return session_identity(value) is not None


def identity_for_token(token: str | None) -> str | None:
    """Map a shared or per-user token to ``shared``/username, or ``None``."""
    if not token or not enabled():
        return None
    try:
        raw = token.encode("utf-8")
    except UnicodeEncodeError:
        return None
    if ACCESS_TOKEN:
        try:
            if hmac.compare_digest(raw, ACCESS_TOKEN.encode("utf-8")):
                return "shared"
        except (UnicodeEncodeError, TypeError):
            pass
    for candidate, name in USER_TOKENS.items():
        try:
            if hmac.compare_digest(raw, candidate.encode("utf-8")):
                return name
        except (UnicodeEncodeError, TypeError):
            continue
    return None


def verify_token(token: str | None) -> bool:
    return identity_for_token(token) is not None


def _token_from_headers(headers: object) -> str | None:
    value = getattr(headers, "get", lambda *_: None)
    token = value("x-access-token")
    if token:
        return str(token)
    return _bearer(headers)


def request_user(request: Request) -> str | None:
    """Authenticated identity for HTTP: ``shared``, a username, or ``anonymous``."""
    if not enabled():
        return "anonymous"
    identity = session_identity(request.cookies.get(COOKIE_NAME))
    if identity is not None:
        return identity
    return identity_for_token(_token_from_headers(request.headers))


def websocket_user(websocket: WebSocket) -> str | None:
    """Authenticated identity for WebSocket handshakes."""
    if not enabled():
        return "anonymous"
    identity = session_identity(websocket.cookies.get(COOKIE_NAME))
    if identity is not None:
        return identity
    return identity_for_token(_token_from_headers(websocket.headers))


def request_authenticated(request: Request) -> bool:
    return request_user(request) is not None


def websocket_authenticated(websocket: WebSocket) -> bool:
    return websocket_user(websocket) is not None


def _bearer(headers: object) -> str | None:
    value = getattr(headers, "get", lambda *_: None)("authorization") or ""
    if not value.lower().startswith("bearer "):
        return None
    return value[7:].strip() or None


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


def set_session_cookie(
    response: Response, request: Request, user: str | None = None
) -> None:
    response.set_cookie(
        COOKIE_NAME,
        issue_session(user),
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
