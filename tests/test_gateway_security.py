import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth, main
from app.gate import SessionGate
from app.main import app


class GatewaySecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_token = auth.ACCESS_TOKEN
        self.previous_allow = auth.ALLOWED_ORIGINS
        self.previous_trust = os.environ.get("SIMUL_TRUST_PROXY")
        os.environ["SIMUL_TRUST_PROXY"] = "1"
        auth.ACCESS_TOKEN = "test-token-123"
        auth.ALLOWED_ORIGINS = set()
        auth.LOGIN_LIMITER.clear()
        self.client = TestClient(app, follow_redirects=False)

    def tearDown(self) -> None:
        auth.ACCESS_TOKEN = self.previous_token
        auth.ALLOWED_ORIGINS = self.previous_allow
        if self.previous_trust is None:
            os.environ.pop("SIMUL_TRUST_PROXY", None)
        else:
            os.environ["SIMUL_TRUST_PROXY"] = self.previous_trust
        auth.LOGIN_LIMITER.clear()

    def test_protected_api_requires_token(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 401)
        self.assertIn("unauthorized", response.text)

    def test_login_rejects_bad_token_and_sets_cookie(self) -> None:
        bad = self.client.post("/api/login", json={"token": "wrong"})
        self.assertEqual(bad.status_code, 401)
        good = self.client.post("/api/login", json={"token": "test-token-123"})
        self.assertEqual(good.status_code, 200)
        self.assertIn(auth.COOKIE_NAME, good.cookies)
        self.assertIn("httponly", good.headers.get("set-cookie", "").lower())

    def test_logout_is_post_only(self) -> None:
        self.assertEqual(self.client.get("/logout").status_code, 405)
        response = self.client.post("/logout")
        self.assertEqual(response.status_code, 303)

    def _login_cookie(self) -> str:
        response = self.client.post("/api/login", json={"token": "test-token-123"})
        self.assertEqual(response.status_code, 200)
        cookie = response.cookies.get(auth.COOKIE_NAME)
        self.assertTrue(cookie)
        return f"{auth.COOKIE_NAME}={cookie}"

    def test_ws_rejects_unauthenticated_and_bad_origin(self) -> None:
        # Unauthenticated handshake is rejected before accept.
        with self.assertRaises(WebSocketDisconnect) as context:
            with self.client.websocket_connect(
                "/ws/stream", headers={"Origin": "http://testserver"}
            ):
                pass
        self.assertEqual(context.exception.code, 1008)
        # Cross-site Origin with a valid session cookie is also rejected.
        cookie = self._login_cookie()
        with self.assertRaises(WebSocketDisconnect) as context:
            with self.client.websocket_connect(
                "/ws/stream",
                headers={
                    "Origin": "https://evil.example",
                    "Cookie": cookie,
                },
            ):
                pass
        self.assertEqual(context.exception.code, 1008)

    def test_mode_switch_blocked_during_session_or_switch(self) -> None:
        previous = getattr(app.state, "session_gate", None)
        gate = SessionGate()
        app.state.session_gate = gate
        headers = {"Authorization": "Bearer test-token-123"}
        # The gate checks run before mode availability, but /api/mode first
        # validates that the requested mode is installed.  CI has no model
        # weights/external workspaces, so make "cascade-stream" supported here.
        mode_patch = patch.object(main, "SUPPORTED_MODES", ["cascade-stream"])
        mode_patch.start()
        try:
            self.assertTrue(gate.try_acquire())
            response = self.client.post(
                "/api/mode", json={"mode": "cascade-stream"}, headers=headers
            )
            self.assertEqual(response.status_code, 409)
            self.assertIn("同传会话", response.json()["detail"])
            gate.release()

            self.assertTrue(gate.begin_switch())
            response = self.client.post(
                "/api/mode", json={"mode": "cascade-stream"}, headers=headers
            )
            self.assertEqual(response.status_code, 409)
            self.assertIn("切换中", response.json()["detail"])
            gate.end_switch()

            # A queued user also blocks profile switching.
            _outcome, waiter = gate.request_turn()  # active
            _outcome2, queued = gate.request_turn()
            self.assertIsNotNone(queued)
            response = self.client.post(
                "/api/mode", json={"mode": "cascade-stream"}, headers=headers
            )
            self.assertEqual(response.status_code, 409)
            self.assertIn("排队", response.json()["detail"])
            gate.cancel_waiter(queued)
            gate.release()
        finally:
            mode_patch.stop()
            if previous is None:
                delattr(app.state, "session_gate")
            else:
                app.state.session_gate = previous

    def test_login_rate_limit_per_ip(self) -> None:
        headers = {"X-Forwarded-For": "203.0.113.9"}
        for _ in range(auth.LOGIN_LIMITER.max_failures):
            response = self.client.post(
                "/api/login", json={"token": "wrong"}, headers=headers
            )
            self.assertEqual(response.status_code, 401)
        blocked = self.client.post(
            "/api/login", json={"token": "test-token-123"}, headers=headers
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        # Another client behind a different IP is still allowed.
        other = self.client.post(
            "/api/login",
            json={"token": "test-token-123"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        self.assertEqual(other.status_code, 200)


if __name__ == "__main__":
    unittest.main()
