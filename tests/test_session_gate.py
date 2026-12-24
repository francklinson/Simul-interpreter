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

    def test_stuck_switching_state_expires(self) -> None:
        now = [100.0]
        gate = SessionGate(switch_timeout_seconds=30.0, clock=lambda: now[0])
        self.assertTrue(gate.begin_switch())
        self.assertTrue(gate.switching)
        now[0] = 129.0
        self.assertTrue(gate.switching)
        self.assertFalse(gate.try_acquire())
        now[0] = 130.0
        self.assertFalse(gate.switching)
        self.assertTrue(gate.try_acquire())


if __name__ == "__main__":
    unittest.main()


class SessionQueueTests(unittest.TestCase):
    def test_fifo_queue_and_promotion(self) -> None:
        gate = SessionGate(max_waiters=4)
        self.assertEqual(gate.request_turn()[0], "active")
        outcome, first = gate.request_turn()
        self.assertEqual(outcome, "queued")
        self.assertIsNotNone(first)
        assert first is not None
        _, second = gate.request_turn()
        assert second is not None
        self.assertEqual((first.position, second.position), (1, 2))
        self.assertEqual(gate.queue_length, 2)

        promoted = gate.release()
        self.assertIs(promoted, first)
        self.assertTrue(first.event.is_set())
        self.assertTrue(gate.locked)
        self.assertEqual(second.position, 1)
        self.assertTrue(gate.has_waiters)

        promoted2 = gate.release()
        self.assertIs(promoted2, second)
        self.assertTrue(second.event.is_set())
        self.assertTrue(gate.locked)  # second ticket now owns the active slot
        self.assertEqual(gate.queue_length, 0)
        self.assertIsNone(gate.release())
        self.assertFalse(gate.locked)

    def test_cancel_updates_positions(self) -> None:
        gate = SessionGate(max_waiters=3)
        gate.request_turn()  # active
        _, first = gate.request_turn()
        _, second = gate.request_turn()
        assert first is not None and second is not None
        self.assertTrue(gate.cancel_waiter(first))
        self.assertFalse(gate.cancel_waiter(first))
        self.assertEqual(second.position, 1)
        self.assertEqual(gate.queue_length, 1)
        self.assertIs(gate.release(), second)

    def test_queue_capacity_and_switch_block(self) -> None:
        gate = SessionGate(max_waiters=1)
        self.assertEqual(gate.request_turn()[0], "active")
        self.assertEqual(gate.request_turn()[0], "queued")
        self.assertEqual(gate.request_turn()[0], "full")
        self.assertFalse(gate.begin_switch())
        self.assertFalse(gate.try_acquire())
        gate.release()
        self.assertFalse(gate.begin_switch())  # still one waiter active now

    def test_switch_blocks_new_queue_entries(self) -> None:
        gate = SessionGate()
        self.assertTrue(gate.begin_switch())
        self.assertEqual(gate.request_turn()[0], "switching")
        gate.end_switch()
        self.assertEqual(gate.request_turn()[0], "active")
