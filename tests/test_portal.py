import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from app.gate import SessionGate
from app.multi_gpu.specs import ALL_MODES, BUNDLE_ORDER
from app.portal import Support, _gpu_pool_provider, build_config, build_health


def _support(value: bool = True) -> Support:
    return Support(
        bundles={name: value for name in BUNDLE_ORDER},
        modes={mode: value for mode in ALL_MODES},
    )


def _snapshot() -> dict[str, Any]:
    bundles: dict[str, Any] = {}
    for index, name in enumerate(BUNDLE_ORDER):
        bundles[name] = {
            "state": "ready" if name in {"cascade", "stream"} else "stopped",
            "gpu": index if name in {"cascade", "stream"} else None,
            "refcount": 1 if name == "cascade" else 0,
            "demand": 0,
            "idle_seconds": None,
            "error": None,
            "modes": [],
            "ttl_seconds": 600.0,
            "memory_mb": 10000,
        }
    return {
        "allowed_gpus": [0, 1, 2],
        "gpu_memory_mb": {0: 24576, 1: 24576, 2: 24576},
        "gpu_reserve_mb": 2048,
        "waiting": 1,
        "bundles": bundles,
    }


class PortalConfigTests(unittest.TestCase):
    def test_config_exposes_all_modes_as_cold_startable(self) -> None:
        cfg = build_config(_snapshot(), _support())
        self.assertEqual(cfg["profile"], "multi-gpu")
        self.assertEqual(cfg["supported_modes"], list(ALL_MODES))
        for mode in ALL_MODES:
            entry = cfg["modes"][mode]
            self.assertTrue(entry["supported"])
            self.assertTrue(entry["available"])
            self.assertTrue(entry["available_without_tts"])
        self.assertEqual(cfg["modes"]["cascade"]["state"], "ready")
        self.assertEqual(cfg["modes"]["cascade"]["gpu"], 0)
        self.assertEqual(cfg["modes"]["cascade-stream"]["state"], "ready")
        self.assertEqual(cfg["modes"]["simul"]["state"], "stopped")
        self.assertTrue(cfg["engine"]["ready"])
        self.assertTrue(cfg["mt"]["ready"])
        self.assertEqual(cfg["e2e"]["target_languages"][0]["code"], "eng")
        self.assertIn("e2e", cfg["modes"])
        self.assertEqual(cfg["multi_gpu"]["allowed_gpus"], [0, 1, 2])

    def test_unsupported_modes_are_marked_unavailable(self) -> None:
        support = Support(
            bundles={
                "cascade": True,
                "stream": False,
                "cosy": False,
                "simul": False,
            },
            modes={
                "cascade": True,
                "e2e": True,
                "cascade-stream": False,
                "cosyvoice": False,
                "simul": False,
            },
        )
        cfg = build_config(_snapshot(), support)
        self.assertEqual(cfg["supported_modes"], ["cascade", "e2e"])
        self.assertTrue(cfg["modes"]["cascade"]["available"])
        self.assertFalse(cfg["modes"]["cascade-stream"]["available"])
        self.assertTrue(cfg["e2e"]["available"])
        self.assertFalse(cfg["cascade_stream"]["available"])
        self.assertFalse(cfg["cosyvoice"]["available"])
        self.assertFalse(cfg["simul"]["available"])

    def test_health_reports_gpu_pool_bundles_and_queues(self) -> None:
        gates = {
            name: SessionGate(max_waiters=8, switch_timeout_seconds=0.0)
            for name in BUNDLE_ORDER
        }
        self.assertTrue(gates["cascade"].try_acquire())
        gates["cascade"].release()
        self.assertTrue(gates["stream"].try_acquire())
        gates["stream"].request_turn()
        self.assertTrue(gates["cosy"].try_acquire())
        gates["cosy"].request_turn()
        health = build_health(_snapshot(), _support(), gates)
        self.assertTrue(health["ready"])
        self.assertEqual(health["mode"], "multi-gpu")
        self.assertTrue(health["cascade_ready"])
        self.assertTrue(health["cascade_stream_ready"])
        self.assertFalse(health["simul"])
        self.assertEqual(health["gpus"]["allowed"], [0, 1, 2])
        self.assertEqual(health["queue"]["waiting"], 2)
        self.assertEqual(health["queues"]["stream"]["waiting"], 1)
        self.assertEqual(health["queues"]["cosy"]["waiting"], 1)
        self.assertEqual(health["queues"]["cascade"]["waiting"], 0)
        self.assertEqual(health["modes"]["cascade"]["state"], "ready")
        self.assertEqual(health["bundles"]["simul"]["state"], "stopped")

    def test_health_not_ready_without_allowed_gpu(self) -> None:
        snapshot = _snapshot()
        snapshot["allowed_gpus"] = []
        snapshot["waiting"] = 0
        gates = {
            name: SessionGate(max_waiters=8, switch_timeout_seconds=0.0)
            for name in BUNDLE_ORDER
        }
        health = build_health(snapshot, _support(), gates)
        self.assertFalse(health["ready"])

    def test_health_not_ready_without_supported_modes(self) -> None:
        gates = {
            name: SessionGate(max_waiters=8, switch_timeout_seconds=0.0)
            for name in BUNDLE_ORDER
        }
        health = build_health(_snapshot(), _support(False), gates)
        self.assertFalse(health["ready"])

    def test_gpu_pool_provider_rereads_dynamic_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gpus.txt"
            path.write_text("0,2\n", encoding="utf-8")
            previous_file = os.environ.get("SIMUL_GPU_POOL_FILE")
            previous_pool = os.environ.get("SIMUL_GPU_POOL")
            os.environ["SIMUL_GPU_POOL_FILE"] = str(path)
            os.environ.pop("SIMUL_GPU_POOL", None)
            try:
                provider = _gpu_pool_provider()
                self.assertEqual(provider(), [0, 2])
                path.write_text("1\n", encoding="utf-8")
                self.assertEqual(provider(), [1])
                path.unlink()
                os.environ["SIMUL_GPU_POOL"] = "5"
                self.assertEqual(provider(), [5])
            finally:
                os.environ.pop("SIMUL_GPU_POOL_FILE", None)
                os.environ.pop("SIMUL_GPU_POOL", None)
                if previous_file is not None:
                    os.environ["SIMUL_GPU_POOL_FILE"] = previous_file
                if previous_pool is not None:
                    os.environ["SIMUL_GPU_POOL"] = previous_pool


if __name__ == "__main__":
    unittest.main()
