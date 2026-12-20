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


if __name__ == "__main__":
    unittest.main()
