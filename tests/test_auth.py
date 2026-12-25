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

    def test_client_key_trusts_xff_only_from_trusted_proxy(self) -> None:
        from types import SimpleNamespace

        from app import auth as auth_module

        class FakeRequest:
            def __init__(self, host: str, xff: str = "") -> None:
                self.client = SimpleNamespace(host=host)
                self.headers = {"x-forwarded-for": xff} if xff else {}

        previous = auth_module.os.environ.get("SIMUL_TRUST_PROXY")
        try:
            auth_module.os.environ.pop("SIMUL_TRUST_PROXY", None)
            self.assertEqual(auth_module.client_key(FakeRequest("127.0.0.1", "203.0.113.7, 10.0.0.1")), "203.0.113.7")
            self.assertEqual(auth_module.client_key(FakeRequest("203.0.113.7", "198.51.100.9")), "203.0.113.7")
            auth_module.os.environ["SIMUL_TRUST_PROXY"] = "1"
            self.assertEqual(auth_module.client_key(FakeRequest("203.0.113.7", "198.51.100.9")), "198.51.100.9")
        finally:
            if previous is None:
                auth_module.os.environ.pop("SIMUL_TRUST_PROXY", None)
            else:
                auth_module.os.environ["SIMUL_TRUST_PROXY"] = previous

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
        limiter.clear()
        self.assertEqual(limiter.allow("a"), (True, 0))


if __name__ == "__main__":
    unittest.main()


class UserTokenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_token = auth.ACCESS_TOKEN
        self.previous_users = auth.USER_TOKENS
        self.previous_secret = auth.SESSION_SECRET

    def tearDown(self) -> None:
        auth.ACCESS_TOKEN = self.previous_token
        auth.USER_TOKENS = self.previous_users
        auth.SESSION_SECRET = self.previous_secret

    def test_named_user_tokens_and_session_identity(self) -> None:
        auth.ACCESS_TOKEN = ""
        auth.USER_TOKENS = {"alice-token": "alice", "bob-token": "bob"}
        auth.SESSION_SECRET = "signing-secret"
        self.assertTrue(auth.enabled())
        self.assertEqual(auth.identity_for_token("alice-token"), "alice")
        self.assertEqual(auth.identity_for_token("bob-token"), "bob")
        self.assertIsNone(auth.identity_for_token("shared-token"))
        self.assertIsNone(auth.identity_for_token(None))
        self.assertTrue(auth.verify_token("alice-token"))
        cookie = auth.issue_session("alice")
        self.assertEqual(auth.session_identity(cookie), "alice")
        self.assertTrue(auth.verify_session(cookie))
        self.assertNotEqual(cookie, auth.issue_session("bob"))
        self.assertEqual(auth.session_identity(cookie + "x"), None)

    def test_shared_and_named_tokens_coexist(self) -> None:
        auth.ACCESS_TOKEN = "shared-secret"
        auth.USER_TOKENS = {"alice-token": "alice"}
        self.assertEqual(auth.identity_for_token("shared-secret"), "shared")
        self.assertEqual(auth.identity_for_token("alice-token"), "alice")
        shared_cookie = auth.issue_session()
        user_cookie = auth.issue_session("alice")
        self.assertEqual(auth.session_identity(shared_cookie), "shared")
        self.assertEqual(auth.session_identity(user_cookie), "alice")
        self.assertNotEqual(shared_cookie, user_cookie)

    def test_user_cookie_rejected_when_secret_changes(self) -> None:
        auth.ACCESS_TOKEN = ""
        auth.USER_TOKENS = {"alice-token": "alice"}
        auth.SESSION_SECRET = "first-secret"
        cookie = auth.issue_session("alice")
        auth.SESSION_SECRET = "second-secret"
        self.assertIsNone(auth.session_identity(cookie))

    def test_parse_user_tokens_handles_invalid_entries(self) -> None:
        parsed = auth._parse_user_tokens("alice:tok-a, broken, :empty, bob:tok-b, carol: ")
        self.assertEqual(parsed, {"tok-a": "alice", "tok-b": "bob"})
