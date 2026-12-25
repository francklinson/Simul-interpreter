import asyncio
import unittest

from app.multi_gpu.scheduler import (
    BundleBusyError,
    BundleScheduler,
    BundleStartError,
    BundleTimeoutError,
    Lease,
)
from app.multi_gpu.specs import BundleSpec, build_bundle_specs, build_infra_spec


class FakeBackend:
    """In-memory backend whose start/stop calls are observable."""

    def __init__(
        self,
        *,
        fail: set[str] | None = None,
        block: dict[str, asyncio.Event] | None = None,
    ) -> None:
        self.fail_once: set[str] = set(fail or set())
        self.fail_always: set[str] = set()
        self.block = block or {}
        self.starts: list[tuple[str, int]] = []
        self.stops: list[str] = []
        self._active: set[str] = set()
        self._started = asyncio.Event()

    async def start(self, bundle: BundleSpec, gpu: int) -> None:
        self.starts.append((bundle.name, gpu))
        if bundle.name in self.fail_once:
            self.fail_once.discard(bundle.name)
            raise RuntimeError(f"boom: {bundle.name}")
        if bundle.name in self.fail_always:
            raise RuntimeError(f"always boom: {bundle.name}")
        wait = self.block.get(bundle.name)
        if wait is not None:
            await wait.wait()
        self._active.add(bundle.name)
        self._started.set()

    async def stop(self, bundle: BundleSpec) -> None:
        self.stops.append(bundle.name)
        self._active.discard(bundle.name)


class SchedulerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.now = [100.0]
        self.specs = build_bundle_specs(
            {
                "SIMUL_IDLE_TTL_SECONDS": "600",
                "SIMUL_GPU_POOL": "0,1,2",
            }
        )
        self.allowed = [0, 1, 2]
        self.backend = FakeBackend()
        self.scheduler = BundleScheduler(
            self.specs,
            self.backend,
            allowed_provider=lambda: list(self.allowed),
            gpu_memory_mb={0: 24576, 1: 24576, 2: 24576},
            clock=lambda: self.now[0],
        )

    async def asyncTearDown(self) -> None:
        await self.scheduler.shutdown()

    async def test_acquire_starts_bundle_and_reuses_hot_bundle(self) -> None:
        lease = await self.scheduler.acquire("cascade", timeout=2)
        self.assertIsInstance(lease, Lease)
        self.assertEqual(self.backend.starts, [("cascade", 0)])
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cascade"]["state"], "ready")
        self.assertEqual(snap["bundles"]["cascade"]["gpu"], 0)
        self.assertEqual(snap["bundles"]["cascade"]["refcount"], 1)
        await self.scheduler.release(lease)
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cascade"]["state"], "ready")
        self.assertEqual(snap["bundles"]["cascade"]["refcount"], 0)
        self.assertIsNotNone(snap["bundles"]["cascade"]["idle_seconds"])
        await self.scheduler.acquire("cascade", timeout=2)
        self.assertEqual(self.backend.starts, [("cascade", 0)])

    async def test_lease_release_is_idempotent(self) -> None:
        lease = await self.scheduler.acquire("stream", timeout=2)
        await self.scheduler.release(lease)
        await self.scheduler.release(lease)
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["stream"]["refcount"], 0)

    async def test_idle_bundle_is_evicted_for_new_mode(self) -> None:
        cascade = await self.scheduler.acquire("cascade", timeout=2)
        stream = await self.scheduler.acquire("stream", timeout=2)
        cosy = await self.scheduler.acquire("cosy", timeout=2)
        await self.scheduler.release(cascade)
        self.now[0] += 10
        await self.scheduler.release(stream)
        self.now[0] += 10
        await self.scheduler.release(cosy)
        self.assertEqual(
            [gpu for _name, gpu in self.backend.starts], [0, 1, 2]
        )
        simul = await self.scheduler.acquire("simul", timeout=2)
        # cascade is the least recently used idle bundle and is evicted first.
        self.assertIn("cascade", self.backend.stops)
        self.assertEqual(self.backend.starts[-1], ("simul", 0))
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cascade"]["state"], "stopped")
        self.assertEqual(snap["bundles"]["simul"]["state"], "ready")
        await self.scheduler.release(simul)

    async def test_waiter_is_woken_when_an_active_bundle_is_released(self) -> None:
        leases = [
            await self.scheduler.acquire("cascade", timeout=2),
            await self.scheduler.acquire("stream", timeout=2),
            await self.scheduler.acquire("cosy", timeout=2),
        ]
        waiting = asyncio.create_task(self.scheduler.acquire("simul", timeout=3))
        await asyncio.sleep(0.05)
        self.assertFalse(waiting.done())
        await self.scheduler.release(leases[2])
        lease = await asyncio.wait_for(waiting, timeout=2)
        self.assertIsInstance(lease, Lease)
        self.assertIn("cosy", self.backend.stops)
        self.assertEqual(self.backend.starts[-1], ("simul", 2))
        await self.scheduler.release(lease)

    async def test_acquire_times_out_when_all_gpus_are_active(self) -> None:
        for name in ("cascade", "stream", "cosy"):
            await self.scheduler.acquire(name, timeout=2)
        with self.assertRaises(BundleTimeoutError):
            await self.scheduler.acquire("simul", timeout=0.05)

    async def test_ttl_unloads_idle_bundle(self) -> None:
        lease = await self.scheduler.acquire("cascade", timeout=2)
        await self.scheduler.release(lease)
        self.now[0] += 599
        actions = await self.scheduler.reap_once()
        self.assertEqual(actions, [])
        self.assertNotIn("cascade", self.backend.stops)
        self.now[0] += 2
        actions = await self.scheduler.reap_once()
        self.assertEqual(actions, ["cascade:ttl"])
        self.assertIn("cascade", self.backend.stops)
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cascade"]["state"], "stopped")

    async def test_active_bundle_is_not_unloaded_by_ttl(self) -> None:
        await self.scheduler.acquire("cascade", timeout=2)
        self.now[0] += 10000
        actions = await self.scheduler.reap_once()
        self.assertEqual(actions, [])
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cascade"]["state"], "ready")
        self.assertEqual(snap["bundles"]["cascade"]["refcount"], 1)

    async def test_demand_protects_idle_bundle_from_ttl_and_eviction(self) -> None:
        cascade = await self.scheduler.acquire("cascade", timeout=2)
        await self.scheduler.release(cascade)
        await self.scheduler.update_demand("cascade", 1)
        self.now[0] += 1000
        actions = await self.scheduler.reap_once()
        self.assertEqual(actions, [])
        await self.scheduler.acquire("stream", timeout=2)
        await self.scheduler.acquire("cosy", timeout=2)
        with self.assertRaises(BundleTimeoutError):
            await self.scheduler.acquire("simul", timeout=0.05)
        await self.scheduler.update_demand("cascade", 0)
        simul = await self.scheduler.acquire("simul", timeout=2)
        self.assertIn("cascade", self.backend.stops)
        await self.scheduler.release(simul)

    async def test_removing_gpu_stops_idle_bundle_and_drains_active_one(self) -> None:
        cascade = await self.scheduler.acquire("cascade", timeout=2)
        await self.scheduler.release(cascade)
        self.allowed.remove(0)
        actions = await self.scheduler.reap_once()
        self.assertEqual(actions, ["cascade:gpu_removed"])
        self.assertIn("cascade", self.backend.stops)
        cosy = await self.scheduler.acquire("cosy", timeout=2)
        self.assertEqual(self.backend.starts[-1], ("cosy", 1))
        self.allowed.remove(1)
        actions = await self.scheduler.reap_once()
        self.assertEqual(actions, [])
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cosy"]["state"], "ready")
        await self.scheduler.release(cosy)
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cosy"]["state"], "stopped")

    async def test_adding_gpu_is_picked_up_dynamically(self) -> None:
        self.allowed = [0]
        cascade = await self.scheduler.acquire("cascade", timeout=2)
        self.allowed = [0, 1]
        stream = await self.scheduler.acquire("stream", timeout=2)
        self.assertEqual(self.backend.starts[-1], ("stream", 1))
        await self.scheduler.release(cascade)
        await self.scheduler.release(stream)

    async def test_prewarm_loads_when_capacity_exists(self) -> None:
        result = await self.scheduler.prewarm("stream")
        self.assertEqual(result, "loading")
        for _ in range(100):
            snap = await self.scheduler.snapshot()
            if snap["bundles"]["stream"]["state"] == "ready":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(snap["bundles"]["stream"]["state"], "ready")
        self.assertEqual(await self.scheduler.prewarm("stream"), "ready")
        self.assertEqual(self.backend.starts, [("stream", 0)])

    async def test_prewarm_returns_busy_when_all_gpus_active(self) -> None:
        for name in ("cascade", "stream", "cosy"):
            await self.scheduler.acquire(name, timeout=2)
        self.assertEqual(await self.scheduler.prewarm("simul"), "busy")

    async def test_prewarm_evicts_idle_bundle_then_loads_requested_mode(self) -> None:
        scheduler = BundleScheduler(
            self.specs,
            self.backend,
            allowed_provider=lambda: [0],
            gpu_memory_mb={0: 24576},
            clock=lambda: self.now[0],
        )
        try:
            lease = await scheduler.acquire("cascade", timeout=2)
            await scheduler.release(lease)
            result = await scheduler.prewarm("stream")
            self.assertEqual(result, "loading")
            for _ in range(100):
                snap = await scheduler.snapshot()
                if snap["bundles"]["stream"]["state"] == "ready":
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(snap["bundles"]["stream"]["state"], "ready")
            self.assertIn("cascade", self.backend.stops)
            self.assertEqual(self.backend.starts[-1], ("stream", 0))
        finally:
            await scheduler.shutdown()

    async def test_failed_start_retries_once_then_reports_error(self) -> None:
        self.backend.fail_always.add("cascade")
        with self.assertRaises(BundleStartError):
            await self.scheduler.acquire("cascade", timeout=2)
        self.assertEqual(
            [name for name, _gpu in self.backend.starts], ["cascade", "cascade"]
        )
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cascade"]["state"], "failed")
        self.assertIn("always boom", snap["bundles"]["cascade"]["error"] or "")
        self.backend.fail_always.discard("cascade")
        lease = await self.scheduler.acquire("cascade", timeout=2)
        self.assertEqual(self.backend.starts[-1], ("cascade", 0))
        await self.scheduler.release(lease)

    async def test_no_available_gpu_times_out(self) -> None:
        self.allowed = []
        with self.assertRaises(BundleTimeoutError):
            await self.scheduler.acquire("stream", timeout=0.05)

    async def test_gpu_memory_budget_is_respected(self) -> None:
        scheduler = BundleScheduler(
            self.specs,
            self.backend,
            allowed_provider=lambda: [0, 1],
            gpu_memory_mb={0: 8000, 1: 24576},
            clock=lambda: self.now[0],
        )
        try:
            lease = await scheduler.acquire("cascade", timeout=2)
            self.assertEqual(lease.gpu, 1)
            await scheduler.release(lease)
        finally:
            await scheduler.shutdown()


    async def test_events_stats_ttl_remaining_and_gpu_allocation(self) -> None:
        lease = await self.scheduler.acquire("cascade", timeout=2)
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["gpu_allocated_mb"][0], 21500)
        self.assertEqual(snap["gpu_free_mb"][0], 24576 - 21500)
        self.assertIsNone(snap["bundles"]["cascade"]["ttl_remaining_seconds"])
        self.assertEqual(snap["stats"]["loads"], 1)
        self.assertTrue(any(e["type"] == "load_started" for e in snap["events"]))
        self.assertTrue(any(e["type"] == "bundle_ready" for e in snap["events"]))
        await self.scheduler.release(lease)
        self.now[0] += 100
        snap = await self.scheduler.snapshot()
        self.assertAlmostEqual(
            snap["bundles"]["cascade"]["ttl_remaining_seconds"], 500.0, delta=0.2
        )
        await self.scheduler.reap_once()
        self.now[0] += 501
        await self.scheduler.reap_once()
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["stats"]["ttl_unloads"], 1)
        self.assertEqual(snap["stats"]["stops"], 1)
        self.assertIn("bundle_stopped", [e["type"] for e in snap["events"]])

    async def test_event_callback_receives_events(self) -> None:
        seen: list[dict[str, object]] = []
        scheduler = BundleScheduler(
            self.specs,
            self.backend,
            allowed_provider=lambda: [0],
            gpu_memory_mb={0: 24576},
            clock=lambda: self.now[0],
            on_event=seen.append,
        )
        try:
            lease = await scheduler.acquire("stream", timeout=2)
            await scheduler.release(lease)
            await scheduler.update_demand("stream", 1)
            await scheduler.update_demand("stream", 0)
            self.now[0] += 601
            await scheduler.reap_once()
            types = [e["type"] for e in seen]
            self.assertIn("load_started", types)
            self.assertIn("bundle_ready", types)
            self.assertIn("unload_started", types)
            self.assertIn("bundle_stopped", types)
            self.assertTrue(all("ts" in e for e in seen))
        finally:
            await scheduler.shutdown()

    async def test_manual_unload_refuses_active_and_unloads_idle(self) -> None:
        lease = await self.scheduler.acquire("cosy", timeout=2)
        with self.assertRaises(BundleBusyError):
            await self.scheduler.unload("cosy")
        self.assertEqual((await self.scheduler.snapshot())["bundles"]["cosy"]["state"], "ready")
        await self.scheduler.release(lease)
        self.assertEqual(await self.scheduler.unload("cosy"), "stopped")
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["bundles"]["cosy"]["state"], "stopped")
        self.assertEqual(snap["bundles"]["cosy"]["last_stop_reason"], "manual")
        self.assertEqual(snap["stats"]["manual_unloads"], 1)
        self.assertEqual(await self.scheduler.unload("cosy"), "stopped")

    async def test_manual_unload_refuses_queued_demand(self) -> None:
        lease = await self.scheduler.acquire("stream", timeout=2)
        await self.scheduler.release(lease)
        await self.scheduler.update_demand("stream", 1)
        with self.assertRaises(BundleBusyError):
            await self.scheduler.unload("stream")
        await self.scheduler.update_demand("stream", 0)
        self.assertEqual(await self.scheduler.unload("stream"), "stopped")

    async def test_timeout_is_recorded_in_stats(self) -> None:
        for name in ("cascade", "stream", "cosy"):
            await self.scheduler.acquire(name, timeout=2)
        with self.assertRaises(BundleTimeoutError):
            await self.scheduler.acquire("simul", timeout=0.05)
        snap = await self.scheduler.snapshot()
        self.assertGreaterEqual(snap["stats"]["timeouts"], 1)
        self.assertTrue(any(e["type"] == "acquire_timeout" for e in snap["events"]))


    async def test_shared_infra_colocates_four_modes_on_three_gpus(self) -> None:
        specs = build_bundle_specs({"SIMUL_SHARED_INFRA": "1"})
        infra = build_infra_spec({"SIMUL_SHARED_INFRA": "1"})
        assert infra is not None
        backend = FakeBackend()
        scheduler = BundleScheduler(
            specs,
            backend,
            allowed_provider=lambda: [0, 1, 2],
            gpu_memory_mb={0: 24576, 1: 24576, 2: 24576},
            clock=lambda: self.now[0],
            reserved_mb={0: infra.memory_mb},
        )
        try:
            leases = {}
            for name in ("cascade", "stream", "cosy", "simul"):
                leases[name] = await scheduler.acquire(name, timeout=2)
            snap = await scheduler.snapshot()
            for name in leases:
                self.assertEqual(snap["bundles"][name]["state"], "ready")
            self.assertEqual(snap["gpu_reserved_mb"][0], 7500)
            self.assertEqual(snap["gpu_allocated_mb"][0], 14000)
            self.assertEqual(snap["gpu_allocated_mb"][1], 14000)
            self.assertEqual(snap["gpu_allocated_mb"][2], 16000)
            self.assertEqual(backend.stops, [])
            self.assertEqual(len(backend.starts), 4)
            for lease in leases.values():
                await scheduler.release(lease)
        finally:
            await scheduler.shutdown()

    async def test_shared_gpu_packs_stream_and_cosy_then_evicts_both(self) -> None:
        specs = build_bundle_specs({"SIMUL_SHARED_INFRA": "1"})
        infra = build_infra_spec({"SIMUL_SHARED_INFRA": "1"})
        assert infra is not None
        backend = FakeBackend()
        scheduler = BundleScheduler(
            specs,
            backend,
            allowed_provider=lambda: [0],
            gpu_memory_mb={0: 24576},
            clock=lambda: self.now[0],
            reserved_mb={0: infra.memory_mb},
        )
        try:
            stream = await scheduler.acquire("stream", timeout=2)
            cosy = await scheduler.acquire("cosy", timeout=2)
            snap = await scheduler.snapshot()
            self.assertEqual(snap["gpu_allocated_mb"][0], 14000)
            self.assertEqual(snap["gpu_reserved_mb"][0], 7500)
            self.assertEqual(snap["gpu_free_mb"][0], 3076)
            self.assertEqual(snap["gpu_available_mb"][0], 1028)
            with self.assertRaises(BundleTimeoutError):
                await scheduler.acquire("cascade", timeout=0.05)
            await scheduler.release(stream)
            await scheduler.release(cosy)
            cascade = await scheduler.acquire("cascade", timeout=2)
            self.assertEqual(cascade.gpu, 0)
            self.assertIn("stream", backend.stops)
            self.assertIn("cosy", backend.stops)
            await scheduler.release(cascade)
        finally:
            await scheduler.shutdown()

    async def test_set_reserved_mb_updates_capacity(self) -> None:
        scheduler = BundleScheduler(
            self.specs,
            self.backend,
            allowed_provider=lambda: [0],
            gpu_memory_mb={0: 24576},
            clock=lambda: self.now[0],
        )
        try:
            await scheduler.set_reserved_mb({0: 1000})
            snap = await scheduler.snapshot()
            self.assertEqual(snap["gpu_reserved_mb"][0], 1000)
            self.assertEqual(snap["gpu_free_mb"][0], 23576)
            await scheduler.set_reserved_mb({})
            snap = await scheduler.snapshot()
            self.assertEqual(snap["gpu_reserved_mb"][0], 0)
        finally:
            await scheduler.shutdown()

    async def test_snapshot_contains_gpu_pool_and_bundle_metadata(self) -> None:
        snap = await self.scheduler.snapshot()
        self.assertEqual(snap["allowed_gpus"], [0, 1, 2])
        self.assertEqual(snap["waiting"], 0)
        self.assertEqual(snap["bundles"]["cascade"]["ttl_seconds"], 600.0)
        self.assertEqual(snap["bundles"]["cascade"]["modes"], ["cascade", "e2e"])
        self.assertEqual(snap["bundles"]["cascade"]["memory_mb"], 21500)


if __name__ == "__main__":
    unittest.main()
