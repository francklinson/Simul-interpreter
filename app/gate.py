"""Atomic single-session / mode-switch gate for the gateway."""

from __future__ import annotations

import time
from typing import Callable

DEFAULT_SWITCH_TIMEOUT_SECONDS = 30.0


class SessionGate:
    """One active session at a time and no new sessions while switching.

    ``try_acquire`` and ``begin_switch`` are synchronous, so the check and the
    state transition are atomic on the event loop (no TOCTOU window between a
    ``locked()`` check and an ``await acquire()``).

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
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = False
        self._switching = False
        self._switching_since: float | None = None
        self._switch_timeout = max(0.0, float(switch_timeout_seconds))
        self._clock = clock

    def _expire_switch(self) -> None:
        if (
            self._switching
            and self._switching_since is not None
            and self._clock() - self._switching_since >= self._switch_timeout
        ):
            self._switching = False
            self._switching_since = None

    @property
    def locked(self) -> bool:
        return self._session

    @property
    def switching(self) -> bool:
        self._expire_switch()
        return self._switching

    def try_acquire(self) -> bool:
        self._expire_switch()
        if self._session or self._switching:
            return False
        self._session = True
        return True

    def release(self) -> None:
        self._session = False

    def begin_switch(self) -> bool:
        self._expire_switch()
        if self._session or self._switching:
            return False
        self._switching = True
        self._switching_since = self._clock()
        return True

    def end_switch(self) -> None:
        self._switching = False
        self._switching_since = None
