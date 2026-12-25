import os
import tempfile
import unittest
from pathlib import Path

from app.multi_gpu.specs import (
    ALL_MODES,
    BUNDLE_ORDER,
    DEFAULT_GPU_RESERVE_MB,
    DEFAULT_GPU_TOTAL_MB,
    INFRA_NAME,
    LEGACY_PORTS,
    MODE_TO_BUNDLE,
    PORTAL_PORT,
    build_bundle_specs,
    build_infra_spec,
    bundle_for_mode,
    parse_gpu_memory,
    parse_gpu_pool,
    read_gpu_pool,
    resolve_gpu_pool,
    shared_infra_enabled,
    validate_bundle_specs,
)


class BundleSpecTests(unittest.TestCase):
    def test_modes_cover_every_translation_mode(self) -> None:
        specs = build_bundle_specs({})
        validate_bundle_specs(specs)
        self.assertEqual(tuple(specs), BUNDLE_ORDER)
        covered = {mode for spec in specs.values() for mode in spec.modes}
        self.assertEqual(covered, set(ALL_MODES))
        self.assertEqual(set(MODE_TO_BUNDLE), set(ALL_MODES))
        for mode in ALL_MODES:
            self.assertIn(bundle_for_mode(mode, specs).name, specs)

    def test_ports_are_unique_and_do_not_collide_with_legacy_or_portal(self) -> None:
        specs = build_bundle_specs({})
        ports: list[int] = []
        for spec in specs.values():
            ports.extend(port for _service, port in spec.ports.items())
        self.assertEqual(len(ports), len(set(ports)))
        self.assertFalse(set(ports) & LEGACY_PORTS)
        self.assertNotIn(PORTAL_PORT, ports)
        for spec in specs.values():
            for service in spec.services:
                self.assertEqual(spec.port(service), spec.ports.port(service))

    def test_service_list_matches_ports(self) -> None:
        specs = build_bundle_specs({})
        self.assertEqual(
            specs["cascade"].services,
            ("ollama", "mt", "audiocpp", "seamless", "gateway"),
        )
        self.assertEqual(
            specs["stream"].services,
            ("ollama", "mt", "audiocpp", "stream_asr", "gateway"),
        )
        self.assertEqual(
            specs["cosy"].services,
            ("ollama", "mt", "cosyvoice", "gateway"),
        )
        self.assertEqual(specs["simul"].services, ("simul", "gateway"))
        self.assertIsNone(specs["simul"].ports.port("ollama"))
        self.assertTrue(specs["cascade"].gpu_gateway)
        self.assertTrue(specs["cosy"].gpu_gateway)
        self.assertFalse(specs["stream"].gpu_gateway)
        self.assertFalse(specs["simul"].gpu_gateway)

    def test_memory_budgets_fit_a_24gb_card(self) -> None:
        specs = build_bundle_specs({})
        for spec in specs.values():
            self.assertGreater(spec.memory_mb, 0)
            self.assertLessEqual(
                spec.memory_mb + DEFAULT_GPU_RESERVE_MB, DEFAULT_GPU_TOTAL_MB
            )
        self.assertGreater(
            specs["cascade"].memory_mb, specs["stream"].memory_mb
        )

    def test_env_overrides_memory_and_ttl(self) -> None:
        specs = build_bundle_specs(
            {
                "SIMUL_IDLE_TTL_SECONDS": "120",
                "SIMUL_CASCADE_MEMORY_MB": "21000",
                "SIMUL_CASCADE_TTL_SECONDS": "30",
            }
        )
        self.assertEqual(specs["cascade"].memory_mb, 21000)
        self.assertEqual(specs["cascade"].ttl_seconds, 30.0)
        self.assertEqual(specs["stream"].ttl_seconds, 120.0)

    def test_invalid_override_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_bundle_specs({"SIMUL_STREAM_MEMORY_MB": "nope"})
        with self.assertRaises(ValueError):
            build_bundle_specs({"SIMUL_IDLE_TTL_SECONDS": "-1"})

    def test_validate_rejects_duplicate_or_legacy_ports(self) -> None:
        specs = build_bundle_specs({})
        broken = dict(specs)
        broken["simul"] = specs["simul"].__class__(
            name="simul",
            modes=specs["simul"].modes,
            ports=specs["simul"].ports.__class__(gateway=8861),
            services=("gateway",),
            memory_mb=specs["simul"].memory_mb,
            ttl_seconds=specs["simul"].ttl_seconds,
            gateway_profile="simul",
            gpu_gateway=False,
        )
        with self.assertRaises(ValueError):
            validate_bundle_specs(broken)


class GpuPoolTests(unittest.TestCase):
    def test_parse_gpu_pool(self) -> None:
        self.assertIsNone(parse_gpu_pool(""))
        self.assertIsNone(parse_gpu_pool("auto"))
        self.assertEqual(parse_gpu_pool("2,0,2"), [0, 2])
        self.assertEqual(parse_gpu_pool(" 5 "), [5])
        self.assertEqual(parse_gpu_pool("0,1,2"), [0, 1, 2])
        with self.assertRaises(ValueError):
            parse_gpu_pool("0,-1")
        with self.assertRaises(ValueError):
            parse_gpu_pool("gpu0")
        with self.assertRaises(ValueError):
            parse_gpu_pool("0,,1")

    def test_env_pool_and_auto_discovery(self) -> None:
        self.assertEqual(
            resolve_gpu_pool({"SIMUL_GPU_POOL": "3,1"}, discover=lambda: [0, 1, 2]),
            [1, 3],
        )
        self.assertEqual(resolve_gpu_pool({}, discover=lambda: [0, 1, 2]), [0, 1, 2])
        self.assertEqual(
            resolve_gpu_pool({"SIMUL_GPU_POOL": "auto"}, discover=lambda: [4, 6]),
            [4, 6],
        )

    def test_pool_file_takes_precedence_and_supports_dynamic_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gpus.txt"
            path.write_text("0,2\n", encoding="utf-8")
            env = {"SIMUL_GPU_POOL_FILE": str(path), "SIMUL_GPU_POOL": "7"}
            self.assertEqual(read_gpu_pool(env), [0, 2])
            path.write_text("1\n", encoding="utf-8")
            self.assertEqual(read_gpu_pool(env), [1])
            path.write_text("", encoding="utf-8")
            self.assertEqual(read_gpu_pool(env), [])

    def test_missing_pool_file_falls_back_to_env_then_fails(self) -> None:
        env = {"SIMUL_GPU_POOL_FILE": "/nonexistent/simul-gpus", "SIMUL_GPU_POOL": "3"}
        self.assertEqual(read_gpu_pool(env), [3])
        with self.assertRaises(FileNotFoundError):
            read_gpu_pool({"SIMUL_GPU_POOL_FILE": "/nonexistent/simul-gpus"})

    def test_parse_gpu_memory(self) -> None:
        raw = "0, 24576\n2, 24576\nbad,line\n3, 0\n"
        self.assertEqual(parse_gpu_memory(raw), {0: 24576, 2: 24576})

    def test_env_file_dynamic_pool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gpus.txt"
            path.write_text("0,1,2\n", encoding="utf-8")
            previous = os.environ.get("SIMUL_GPU_POOL_FILE")
            os.environ["SIMUL_GPU_POOL_FILE"] = str(path)
            try:
                self.assertEqual(resolve_gpu_pool(discover=lambda: [7]), [0, 1, 2])
            finally:
                if previous is None:
                    os.environ.pop("SIMUL_GPU_POOL_FILE", None)
                else:
                    os.environ["SIMUL_GPU_POOL_FILE"] = previous


class SharedInfraSpecTests(unittest.TestCase):
    def test_shared_layout_removes_per_bundle_infra_services(self) -> None:
        specs = build_bundle_specs({"SIMUL_SHARED_INFRA": "1"})
        infra = build_infra_spec({"SIMUL_SHARED_INFRA": "1"})
        assert infra is not None
        validate_bundle_specs(specs, infra=infra)
        self.assertEqual(infra.name, INFRA_NAME)
        self.assertEqual(infra.services, ("ollama", "mt", "audiocpp"))
        self.assertEqual(infra.memory_mb, 7500)
        self.assertEqual(specs["cascade"].services, ("seamless", "gateway"))
        self.assertEqual(specs["stream"].services, ("stream_asr", "gateway"))
        self.assertEqual(specs["cosy"].services, ("cosyvoice", "gateway"))
        self.assertEqual(specs["simul"].services, ("simul", "gateway"))
        self.assertTrue(specs["cascade"].uses_infra)
        self.assertTrue(specs["stream"].uses_infra)
        self.assertTrue(specs["cosy"].uses_infra)
        self.assertFalse(specs["simul"].uses_infra)
        self.assertIsNone(specs["cascade"].ports.port("mt"))
        self.assertIsNone(specs["cascade"].ports.port("ollama"))
        self.assertIsNone(specs["cascade"].ports.port("audiocpp"))
        self.assertEqual(specs["cascade"].ports.port("seamless"), 8898)
        self.assertEqual(specs["stream"].ports.port("stream_asr"), 8894)
        self.assertEqual(specs["cosy"].ports.port("cosyvoice"), 8895)
        self.assertEqual(specs["simul"].ports.port("simul"), 8896)
        self.assertEqual(infra.ports.port("ollama"), 8852)
        self.assertEqual(infra.ports.port("mt"), 8851)
        self.assertEqual(infra.ports.port("audiocpp"), 8853)

    def test_shared_layout_ports_stay_unique(self) -> None:
        specs = build_bundle_specs({"SIMUL_SHARED_INFRA": "1"})
        infra = build_infra_spec({"SIMUL_SHARED_INFRA": "1"})
        assert infra is not None
        ports: list[int] = []
        for spec in specs.values():
            ports.extend(port for _service, port in spec.ports.items())
        ports.extend(port for _service, port in infra.ports.items())
        self.assertEqual(len(ports), len(set(ports)))
        self.assertFalse(set(ports) & LEGACY_PORTS)

    def test_shared_budgets_allow_four_modes_on_three_gpus(self) -> None:
        specs = build_bundle_specs({"SIMUL_SHARED_INFRA": "1"})
        infra = build_infra_spec({"SIMUL_SHARED_INFRA": "1"})
        assert infra is not None
        usable = DEFAULT_GPU_TOTAL_MB - DEFAULT_GPU_RESERVE_MB
        self.assertLessEqual(
            infra.memory_mb
            + specs["stream"].memory_mb
            + specs["cosy"].memory_mb,
            usable,
        )
        self.assertLessEqual(specs["cascade"].memory_mb, usable)
        self.assertLessEqual(specs["simul"].memory_mb, usable)

    def test_shared_env_overrides_and_disable(self) -> None:
        self.assertTrue(shared_infra_enabled({"SIMUL_SHARED_INFRA": "yes"}))
        self.assertFalse(shared_infra_enabled({"SIMUL_SHARED_INFRA": "0"}))
        self.assertIsNone(build_infra_spec({}))
        specs = build_bundle_specs(
            {
                "SIMUL_SHARED_INFRA": "1",
                "SIMUL_STREAM_MEMORY_MB": "6000",
                "SIMUL_INFRA_MEMORY_MB": "7000",
                "SIMUL_INFRA_TTL_SECONDS": "120",
            }
        )
        infra = build_infra_spec(
            {"SIMUL_SHARED_INFRA": "1", "SIMUL_INFRA_MEMORY_MB": "7000", "SIMUL_INFRA_TTL_SECONDS": "120"}
        )
        assert infra is not None
        self.assertEqual(specs["stream"].memory_mb, 6000)
        self.assertEqual(infra.memory_mb, 7000)
        self.assertEqual(infra.ttl_seconds, 120.0)


if __name__ == "__main__":
    unittest.main()
