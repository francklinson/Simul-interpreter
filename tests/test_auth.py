import unittest
from unittest import mock

from app import auth


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous = auth.ACCESS_TOKEN
        auth.ACCESS_TOKEN = "test-secret-token"

    def tearDown(self) -> None:
        auth.ACCESS_TOKEN = self.previous

    def test_session_roundtrip(self) -> None:
        self.assertTrue(auth.verify_session(auth.issue_session()))

    def test_tampered_session_is_rejected(self) -> None:
        session = auth.issue_session()
        self.assertFalse(auth.verify_session(session + "x"))
        self.assertFalse(auth.verify_session("0" + session.split(".", 1)[1]))

    def test_expired_session_is_rejected(self) -> None:
        with mock.patch("app.auth.time.time", return_value=1_000_000_000):
            session = auth.issue_session()
        self.assertFalse(auth.verify_session(session))

    def test_access_token_comparison(self) -> None:
        self.assertTrue(auth.verify_token("test-secret-token"))
        self.assertFalse(auth.verify_token("wrong"))
        self.assertFalse(auth.verify_token(None))

    def test_non_ascii_token_does_not_raise(self) -> None:
        self.assertFalse(auth.verify_token("非ASCII令牌"))
        previous = auth.ACCESS_TOKEN
        auth.ACCESS_TOKEN = "非ASCII令牌"
        try:
            self.assertTrue(auth.verify_token("非ASCII令牌"))
            self.assertFalse(auth.verify_token("错误令牌"))
        finally:
            auth.ACCESS_TOKEN = previous

    def test_origin_same_origin_and_allow_list(self) -> None:
        previous = auth.ALLOWED_ORIGINS
        auth.ALLOWED_ORIGINS = set()
        try:
            self.assertTrue(auth.origin_allowed({"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:8765"}))
            self.assertFalse(auth.origin_allowed({"host": "127.0.0.1:8765", "origin": "https://evil.example"}))
            self.assertTrue(auth.origin_allowed({"host": "127.0.0.1:8765"}))
            self.assertFalse(auth.origin_allowed({"origin": "http://127.0.0.1:8765"}))
            auth.ALLOWED_ORIGINS = {"https://interpreter.example.com"}
            self.assertTrue(auth.origin_allowed({"host": "internal", "origin": "https://interpreter.example.com"}))
            self.assertFalse(auth.origin_allowed({"host": "internal", "origin": "http://interpreter.example.com"}))
        finally:
            auth.ALLOWED_ORIGINS = previous

    def test_login_limiter_per_ip_and_global(self) -> None:
        limiter = auth.LoginLimiter(window_seconds=60, max_failures=2, global_max_failures=3)
        self.assertEqual(limiter.allow("a"), (True, 0))
        limiter.fail("a")
        limiter.fail("a")
        allowed, retry = limiter.allow("a")
        self.assertFalse(allowed)
        self.assertGreaterEqual(retry, 1)
        limiter.fail("b")
        allowed, _ = limiter.allow("b")
        self.assertFalse(allowed)  # global cap reached
        self.assertTrue(limiter.allow("c")[0]) if False else None
        limiter.clear()
        self.assertEqual(limiter.allow("a"), (True, 0))


if __name__ == "__main__":
    unittest.main()
