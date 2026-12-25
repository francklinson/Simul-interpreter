"""Per-user session quotas for the multi-GPU portal.

Named users (configured through ``SIMUL_USER_TOKENS``) may hold at most
``SIMUL_USER_MAX_SESSIONS`` active-or-queued sessions across all modes.  This
keeps one account from occupying every bundle queue and gives the FIFO queues
a simple fairness bound.  The shared token and anonymous local mode are
treated as operator/admin identities and are not limited here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

UNLIMITED_IDENTITIES = frozenset({"shared", "anonymous", ""})


@dataclass
class UserQuota:
    """Track active/queued sessions per named user."""

    max_sessions: int = 1
    enabled: bool = True
    active: dict[str, int] = field(default_factory=dict)
    queued: dict[str, int] = field(default_factory=dict)

    def is_limited(self, user: str | None) -> bool:
        return bool(self.enabled and user and user not in UNLIMITED_IDENTITIES)

    def check(self, user: str | None) -> str | None:
        """Return a user-facing error when ``user`` is at the quota, else None."""
        if not self.is_limited(user) or user is None:
            return None
        total = self.active.get(user, 0) + self.queued.get(user, 0)
        if total < max(1, self.max_sessions):
            return None
        return (
            f"您已有会话或排队中的请求（每人最多 {max(1, self.max_sessions)} 个）；"
            "请先停止/取消后再试。"
        )

    def reserve(self, user: str | None, outcome: str) -> bool:
        """Reserve a slot for a granted/queued request; False when over quota."""
        if not self.is_limited(user) or user is None:
            return True
        if outcome not in {"active", "queued"}:
            return False
        if self.check(user) is not None:
            return False
        if outcome == "active":
            self.active[user] = self.active.get(user, 0) + 1
        else:
            self.queued[user] = self.queued.get(user, 0) + 1
        return True

    def promote(self, user: str | None) -> None:
        """Move a queued waiter to active when its turn is granted."""
        if not self.is_limited(user) or user is None:
            return
        queued = self.queued.get(user, 0)
        if queued > 0:
            if queued == 1:
                self.queued.pop(user, None)
            else:
                self.queued[user] = queued - 1
            self.active[user] = self.active.get(user, 0) + 1

    def release_queued(self, user: str | None) -> None:
        if not self.is_limited(user) or user is None:
            return
        queued = self.queued.get(user, 0)
        if queued <= 1:
            self.queued.pop(user, None)
        else:
            self.queued[user] = queued - 1

    def release_active(self, user: str | None) -> None:
        if not self.is_limited(user) or user is None:
            return
        active = self.active.get(user, 0)
        if active <= 1:
            self.active.pop(user, None)
        else:
            self.active[user] = active - 1

    def snapshot(self, names: list[str] | None = None) -> dict[str, dict[str, int]]:
        """Return per-user active/queued counts, including configured zeros."""
        result: dict[str, dict[str, int]] = {}
        for user in names or []:
            result[user] = {"active": 0, "queued": 0}
        for user, count in self.active.items():
            result.setdefault(user, {"active": 0, "queued": 0})["active"] = count
        for user, count in self.queued.items():
            result.setdefault(user, {"active": 0, "queued": 0})["queued"] = count
        return result
