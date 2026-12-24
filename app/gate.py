"""Atomic single-session / mode-switch gate for the gateway."""

from __future__ import annotations


class SessionGate:
    """One active session at a time and no new sessions while switching.

    ``try_acquire`` and ``begin_switch`` are synchronous, so the check and the
    state transition are atomic on the event loop (no TOCTOU window between a
    ``locked()`` check and an ``await acquire()``).
    """

    def __init__(self) -> None:
        self._session = False
        self._switching = False

    @property
    def locked(self) -> bool:
        return self._session

    @property
    def switching(self) -> bool:
        return self._switching

    def try_acquire(self) -> bool:
        if self._session or self._switching:
            return False
        self._session = True
        return True

    def release(self) -> None:
        self._session = False

    def begin_switch(self) -> bool:
        if self._session or self._switching:
            return False
        self._switching = True
        return True

    def end_switch(self) -> None:
        self._switching = False
