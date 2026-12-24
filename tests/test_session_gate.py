import unittest

from app.gate import SessionGate


class SessionGateTests(unittest.TestCase):
    def test_try_acquire_is_exclusive(self) -> None:
        gate = SessionGate()
        self.assertTrue(gate.try_acquire())
        self.assertTrue(gate.locked)
        self.assertFalse(gate.try_acquire())
        gate.release()
        self.assertFalse(gate.locked)
        self.assertTrue(gate.try_acquire())

    def test_switch_blocks_sessions_and_is_exclusive(self) -> None:
        gate = SessionGate()
        self.assertTrue(gate.begin_switch())
        self.assertTrue(gate.switching)
        self.assertFalse(gate.begin_switch())
        self.assertFalse(gate.try_acquire())
        gate.end_switch()
        self.assertTrue(gate.try_acquire())

    def test_session_blocks_switch(self) -> None:
        gate = SessionGate()
        self.assertTrue(gate.try_acquire())
        self.assertFalse(gate.begin_switch())
        gate.release()
        self.assertTrue(gate.begin_switch())


if __name__ == "__main__":
    unittest.main()
