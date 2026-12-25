import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import auth
from app.portal import app


class PortalAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_token = auth.ACCESS_TOKEN
        self.previous_users = auth.USER_TOKENS
        self.previous_secret = auth.SESSION_SECRET
        self.previous_allow = auth.ALLOWED_ORIGINS
        self.previous_trust = os.environ.get("SIMUL_TRUST_PROXY")
        os.environ["SIMUL_TRUST_PROXY"] = "1"
        auth.ACCESS_TOKEN = "portal-test-token"
        auth.ALLOWED_ORIGINS = set()
        auth.LOGIN_LIMITER.clear()

    def tearDown(self) -> None:
        auth.ACCESS_TOKEN = self.previous_token
        auth.USER_TOKENS = self.previous_users
        auth.SESSION_SECRET = self.previous_secret
        auth.ALLOWED_ORIGINS = self.previous_allow
        if self.previous_trust is None:
            os.environ.pop("SIMUL_TRUST_PROXY", None)
        else:
            os.environ["SIMUL_TRUST_PROXY"] = self.previous_trust
        auth.LOGIN_LIMITER.clear()

    def test_named_user_login_reports_identity_and_status(self) -> None:
        auth.ACCESS_TOKEN = ""
        auth.USER_TOKENS = {"alice-token": "alice", "bob-token": "bob"}
        auth.SESSION_SECRET = "portal-secret"
        with patch("app.portal._gpu_pool_provider", return_value=lambda: []):
            with TestClient(app, follow_redirects=False) as client:
                self.assertEqual(client.get("/api/health").status_code, 401)
                login = client.post("/api/login", json={"token": "alice-token"})
                self.assertEqual(login.status_code, 200)
                self.assertEqual(login.json()["user"], "alice")
                config = client.get("/api/config")
                self.assertEqual(config.status_code, 200)
                self.assertEqual(config.json()["user"], "alice")
                status = client.get("/api/multi-gpu/status")
                self.assertEqual(status.status_code, 200)
                payload = status.json()
                self.assertEqual(payload["user"], "alice")
                self.assertTrue(payload["quota"]["enabled"])
                self.assertEqual(payload["quota"]["max_sessions"], 1)
                self.assertIn("alice", payload["users"])
                self.assertIn("bob", payload["users"])
                self.assertIn("events", payload)
                self.assertIn("stats", payload)
                self.assertIn("gpus", payload)
                self.assertEqual(client.get("/api/multi-gpu/status").status_code, 200)

    def test_login_cookie_protects_health_but_ready_stays_anonymous(self) -> None:
        # Keep the entrypoint alive without touching real GPUs/processes.
        with patch("app.portal._gpu_pool_provider", return_value=lambda: []):
            with TestClient(app, follow_redirects=False) as client:
                unauth = client.get("/api/health")
                self.assertEqual(unauth.status_code, 401)
                self.assertIn("unauthorized", unauth.text)
                ready = client.get("/api/ready")
                self.assertEqual(ready.status_code, 503)
                self.assertEqual(ready.json()["mode"], "multi-gpu")
                self.assertNotIn("bundles", ready.json())
                self.assertNotIn("error", ready.text)
                bad = client.post("/api/login", json={"token": "wrong"})
                self.assertEqual(bad.status_code, 401)
                good = client.post("/api/login", json={"token": "portal-test-token"})
                self.assertEqual(good.status_code, 200)
                self.assertIn("simul_session", good.cookies)
                authed = client.get("/api/health")
                self.assertEqual(authed.status_code, 200)
                self.assertEqual(authed.json()["mode"], "multi-gpu")
                logout = client.post("/api/logout")
                self.assertEqual(logout.status_code, 200)
                self.assertEqual(client.get("/api/health").status_code, 401)


if __name__ == "__main__":
    unittest.main()
