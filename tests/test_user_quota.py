import unittest

from app.multi_gpu.quota import UserQuota


class UserQuotaTests(unittest.TestCase):
    def test_shared_and_anonymous_are_unlimited(self) -> None:
        quota = UserQuota(max_sessions=1)
        for user in ("shared", "anonymous", None):
            self.assertFalse(quota.is_limited(user))
            self.assertIsNone(quota.check(user))
            self.assertTrue(quota.reserve(user, "active"))
            self.assertTrue(quota.reserve(user, "queued"))
        self.assertEqual(quota.snapshot(), {})

    def test_named_user_gets_one_active_or_queued_slot(self) -> None:
        quota = UserQuota(max_sessions=1)
        self.assertIsNone(quota.check("alice"))
        self.assertTrue(quota.reserve("alice", "queued"))
        self.assertIn("每人最多 1 个", quota.check("alice") or "")
        self.assertFalse(quota.reserve("alice", "active"))
        self.assertEqual(quota.snapshot(["alice", "bob"]), {
            "alice": {"active": 0, "queued": 1},
            "bob": {"active": 0, "queued": 0},
        })
        quota.promote("alice")
        self.assertEqual(quota.snapshot(["alice"])["alice"], {"active": 1, "queued": 0})
        self.assertIsNotNone(quota.check("alice"))
        quota.release_active("alice")
        self.assertIsNone(quota.check("alice"))
        self.assertEqual(quota.snapshot(["alice"])["alice"], {"active": 0, "queued": 0})

    def test_release_queued_frees_slot_for_cancel(self) -> None:
        quota = UserQuota(max_sessions=1)
        self.assertTrue(quota.reserve("alice", "queued"))
        quota.release_queued("alice")
        self.assertIsNone(quota.check("alice"))
        self.assertTrue(quota.reserve("alice", "active"))

    def test_multiple_sessions_configuration(self) -> None:
        quota = UserQuota(max_sessions=2)
        self.assertTrue(quota.reserve("alice", "active"))
        self.assertTrue(quota.reserve("alice", "queued"))
        self.assertIsNotNone(quota.check("alice"))
        quota.promote("alice")
        self.assertEqual(quota.snapshot(["alice"])["alice"], {"active": 2, "queued": 0})
        quota.release_active("alice")
        quota.release_active("alice")
        self.assertIsNone(quota.check("alice"))

    def test_disabled_quota_allows_named_users(self) -> None:
        quota = UserQuota(max_sessions=1, enabled=False)
        self.assertFalse(quota.is_limited("alice"))
        self.assertTrue(quota.reserve("alice", "active"))
        self.assertTrue(quota.reserve("alice", "queued"))

    def test_release_is_idempotent(self) -> None:
        quota = UserQuota(max_sessions=1)
        quota.release_active("alice")
        quota.release_queued("alice")
        quota.promote("alice")
        self.assertEqual(quota.snapshot(["alice"])["alice"], {"active": 0, "queued": 0})


if __name__ == "__main__":
    unittest.main()
