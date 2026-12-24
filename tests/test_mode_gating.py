import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app.main as main

_MISSING = object()


@contextmanager
def state_attrs(**attrs):
    state = main.app.state
    old = {key: state._state.get(key, _MISSING) for key in attrs}
    state._state.update(attrs)
    try:
        yield
    finally:
        for key, value in old.items():
            if value is _MISSING:
                state._state.pop(key, None)
            else:
                state._state[key] = value


class ModeGatingTests(unittest.IsolatedAsyncioTestCase):
    async def test_cosyvoice_subtitles_only_does_not_require_tts(self) -> None:
        with (
            patch.object(main, "PROFILE", "cosyvoice"),
            state_attrs(engine=SimpleNamespace(ready=True), mt_client=None),
            patch.object(main, "mt_health", AsyncMock(return_value={"ready": True})),
            patch.object(main, "cosyvoice_available", AsyncMock(return_value=False)),
        ):
            self.assertFalse(await main.mode_available("cosyvoice"))
            self.assertTrue(
                await main.mode_available("cosyvoice", tts_required=False)
            )

    async def test_stream_subtitles_only_does_not_require_audiocpp(self) -> None:
        with (
            patch.object(main, "PROFILE", "cascade-stream"),
            state_attrs(audiocpp_client=None, mt_client=None),
            patch.object(main, "mt_health", AsyncMock(return_value={"ready": True})),
            patch.object(
                main, "stream_asr_health", AsyncMock(return_value={"ready": True})
            ),
            patch.object(main, "audiocpp_health", AsyncMock(return_value={"ready": False})),
        ):
            self.assertFalse(await main.mode_available("cascade-stream"))
            self.assertTrue(
                await main.mode_available("cascade-stream", tts_required=False)
            )

    async def test_cosyvoice_still_requires_mt(self) -> None:
        with (
            patch.object(main, "PROFILE", "cosyvoice"),
            state_attrs(engine=SimpleNamespace(ready=True), mt_client=None),
            patch.object(main, "mt_health", AsyncMock(return_value={"ready": False})),
            patch.object(main, "cosyvoice_available", AsyncMock(return_value=True)),
        ):
            self.assertFalse(
                await main.mode_available("cosyvoice", tts_required=False)
            )


if __name__ == "__main__":
    unittest.main()
