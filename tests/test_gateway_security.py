import unittest

from fastapi.testclient import TestClient

from app import auth
from app.main import app


class GatewaySecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_token = auth.ACCESS_TOKEN
        self.previous_allow = auth.ALLOWED_ORIGINS
        auth.ACCESS_TOKEN = "test-token-123"
        auth.ALLOWED_ORIGINS = set()
        auth.LOGIN_LIMITER.clear()
        self.client = TestClient(app, follow_redirects=False)

    def tearDown(self) -> None:
        auth.ACCESS_TOKEN = self.previous_token
        auth.ALLOWED_ORIGINS = self.previous_allow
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
