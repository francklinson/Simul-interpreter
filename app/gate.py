"""Atomic single-session / mode-switch gate and FIFO turn queue for the gateway."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Literal

DEFAULT_SWITCH_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_WAITERS = 8


@dataclass
class TurnTicket:
    """A waiting user's place in the turn queue."""

    event: asyncio.Event = field(default_factory=asyncio.Event)
    position: int = 0
    cancelled: bool = False
    enqueued_at: float = 0.0


class SessionGate:
    """One active session at a time, a FIFO queue for the next users, and a
    mode-switch barrier.

    ``try_acquire`` / ``request_turn`` / ``begin_switch`` are synchronous, so
    checks and state transitions are atomic on the event loop (there is no
    TOCTOU window between a ``locked()`` check and an ``await``).

    ``request_turn`` returns:
      - ``("active", None)`` when the slot is immediately available;
      - ``("queued", ticket)`` when the caller should wait for ``ticket.event``;
      - ``("switching", None)`` during a profile switch;
      - ``("full", None)`` when the wait queue is at capacity.

    When the active session releases its turn (``release``), the first waiter
    is promoted: ``event`` is set and the active flag moves to that waiter, so
    no other caller can jump ahead of the queue.

    After a successful mode-switch request the old gateway stays in the
    "switching" state on purpose (the profile script is about to stop it).  If
    the script fails before stopping the old process, the state expires after
    ``switch_timeout_seconds`` so the gateway can recover instead of rejecting
    sessions forever.
    """

    def __init__(
        self,
        *,
        switch_timeout_seconds: float = DEFAULT_SWITCH_TIMEOUT_SECONDS,
        max_waiters: int = DEFAULT_MAX_WAITERS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = False
        self._switching = False
        self._switching_since: float | None = None
        self._waiters: deque[TurnTicket] = deque()
        self._switch_timeout = max(0.0, float(switch_timeout_seconds))
        self._clock = clock
        self.max_waiters = max(0, int(max_waiters))

    def _expire_switch(self) -> None:
        if (
            self._switching
            and self._switching_since is not None
            and self._clock() - self._switching_since >= self._switch_timeout
        ):
            self._switching = False
            self._switching_since = None

    def _refresh_positions(self) -> None:
        for index, ticket in enumerate(self._waiters, start=1):
            ticket.position = index

    @property
    def locked(self) -> bool:
        return self._session

    @property
    def switching(self) -> bool:
        self._expire_switch()
        return self._switching

    @property
    def queue_length(self) -> int:
        return len(self._waiters)

    @property
    def has_waiters(self) -> bool:
        return bool(self._waiters)

    @property
    def waiting(self) -> bool:
        return self._session or bool(self._waiters)

    def try_acquire(self) -> bool:
        """Immediate non-waiting acquire (used by tests/legacy callers)."""
        self._expire_switch()
        if self._session or self._switching or self._waiters:
            return False
        self._session = True
        return True

    def request_turn(self) -> tuple[Literal["active", "queued", "switching", "full"], TurnTicket | None]:
        """Atomically acquire the active slot or join the FIFO queue."""
        self._expire_switch()
        if self._switching:
            return "switching", None
        if not self._session and not self._waiters:
            self._session = True
            return "active", None
        if len(self._waiters) >= self.max_waiters:
            return "full", None
        ticket = TurnTicket(enqueued_at=self._clock())
        self._waiters.append(ticket)
        self._refresh_positions()
        return "queued", ticket

    def cancel_waiter(self, ticket: TurnTicket | None) -> bool:
        """Remove a still-waiting ticket; returns False if already granted/gone."""
        if ticket is None or ticket.cancelled:
            return False
        try:
            self._waiters.remove(ticket)
        except ValueError:
            return False
        ticket.cancelled = True
        self._refresh_positions()
        return True

    def release(self) -> TurnTicket | None:
        """End the active session and promote the next queued ticket, if any."""
        self._session = False
        while self._waiters:
            ticket = self._waiters.popleft()
            if ticket.cancelled:
                continue
            ticket.position = 0
            self._session = True
            ticket.event.set()
            self._refresh_positions()
            return ticket
        self._refresh_positions()
        return None

    def begin_switch(self) -> bool:
        self._expire_switch()
        if self._session or self._switching or self._waiters:
            return False
        self._switching = True
        self._switching_since = self._clock()
        return True

    def end_switch(self) -> None:
        self._switching = False
        self._switching_since = None
