"""Static specifications for the multi-GPU bundles and the GPU pool.

The portal treats each translation mode family as a *bundle*: a self-contained
set of processes bound to one GPU.  A bundle owns its Ollama, MT adapter, TTS /
ASR service and gateway so that it can be started, stopped and evicted without
touching another bundle.  That costs some duplicate model memory compared with
the single-GPU shared services, but makes dynamic placement and idle-TTL unload
predictable for P1.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass

ALL_MODES: tuple[str, ...] = (
    "cascade",
    "e2e",
    "simul",
    "cosyvoice",
    "cascade-stream",
)

MODE_TO_BUNDLE: dict[str, str] = {
    "cascade": "cascade",
    "e2e": "cascade",
    "simul": "simul",
    "cosyvoice": "cosy",
    "cascade-stream": "stream",
}

BUNDLE_ORDER: tuple[str, ...] = ("cascade", "stream", "cosy", "simul")

# Ports used by the legacy single-GPU stack and by the portal.  Bundle ports
# deliberately live in a separate range so both paths never collide.
PORTAL_PORT = 8765
LEGACY_PORTS: frozenset[int] = frozenset(
    {8765, 8002, 11434, 8093, 8094, 8095, 8000, 8766}
)

DEFAULT_GPU_TOTAL_MB = 24576
DEFAULT_IDLE_TTL_SECONDS = 600.0
DEFAULT_GPU_REFRESH_SECONDS = 10.0
DEFAULT_REAPER_INTERVAL_SECONDS = 5.0
DEFAULT_GPU_RESERVE_MB = 2048
INFRA_NAME = "infra"
INFRA_DEFAULT_MEMORY_MB = 7500
DEFAULT_INFRA_TTL_SECONDS = 600.0


@dataclass(frozen=True)
class Ports:
    """Loopback ports owned by one bundle (unused services are ``None``)."""

    gateway: int
    mt: int | None = None
    ollama: int | None = None
    audiocpp: int | None = None
    stream_asr: int | None = None
    cosyvoice: int | None = None
    seamless: int | None = None
    simul: int | None = None

    def items(self) -> tuple[tuple[str, int], ...]:
        """Return the configured ``(service, port)`` pairs."""
        values: list[tuple[str, int]] = [("gateway", self.gateway)]
        for name in (
            "mt",
            "ollama",
            "audiocpp",
            "stream_asr",
            "cosyvoice",
            "seamless",
            "simul",
        ):
            value = getattr(self, name)
            if value is not None:
                values.append((name, value))
        return tuple(values)

    def port(self, service: str) -> int | None:
        """Return a service port by name, or ``None`` if the service is absent."""
        if service == "gateway":
            return self.gateway
        return getattr(self, service, None)


@dataclass(frozen=True)
class BundleSpec:
    """Everything needed to place and launch one self-contained bundle."""

    name: str
    modes: tuple[str, ...]
    ports: Ports
    services: tuple[str, ...]
    memory_mb: int
    ttl_seconds: float
    gateway_profile: str
    gpu_gateway: bool
    uses_infra: bool = False

    def port(self, service: str) -> int:
        """Return the configured port for ``service`` or raise ``KeyError``."""
        value = self.ports.port(service)
        if value is None:
            raise KeyError(service)
        return value


_DEFAULT_PORTS: dict[str, Ports] = {
    "cascade": Ports(
        gateway=8861,
        mt=8871,
        ollama=8881,
        audiocpp=8891,
        seamless=8898,
    ),
    "stream": Ports(
        gateway=8862,
        mt=8872,
        ollama=8882,
        audiocpp=8892,
        stream_asr=8894,
    ),
    "cosy": Ports(
        gateway=8863,
        mt=8873,
        ollama=8883,
        cosyvoice=8895,
    ),
    "simul": Ports(gateway=8864, simul=8896),
}

_DEFAULT_SERVICES: dict[str, tuple[str, ...]] = {
    "cascade": ("ollama", "mt", "audiocpp", "seamless", "gateway"),
    "stream": ("ollama", "mt", "audiocpp", "stream_asr", "gateway"),
    "cosy": ("ollama", "mt", "cosyvoice", "gateway"),
    "simul": ("simul", "gateway"),
}

_DEFAULT_MEMORY_MB: dict[str, int] = {
    # Measured profile footprints: cascade 19-21GB, stream ~13GB, cosy ~14.5GB,
    # simul ~15GB.  Budgets leave headroom on a 24GB card.
    "cascade": 21500,
    "stream": 14000,
    "cosy": 15500,
    "simul": 16500,
}

_DEFAULT_GATEWAY_PROFILE: dict[str, str] = {
    "cascade": "cascade",
    "stream": "cascade-stream",
    "cosy": "cosyvoice",
    "simul": "simul",
}

_BUNDLE_MODES: dict[str, tuple[str, ...]] = {
    "cascade": ("cascade", "e2e"),
    "stream": ("cascade-stream",),
    "cosy": ("cosyvoice",),
    "simul": ("simul",),
}

_GPU_GATEWAY: dict[str, bool] = {
    "cascade": True,
    "stream": False,
    "cosy": True,
    "simul": False,
}

# P2 shared-infra layout: one shared Ollama + MT adapter + audio.cpp TTS
# ("infra", 7.5GB budget) serves cascade/stream/cosy; bundles keep only their
# mode-specific services.  The smaller bundle budgets allow co-location:
# 3 GPUs can then host infra + all four modes (e.g. infra+stream+cosy on GPU0,
# cascade on GPU1, simul on GPU2), whereas the P1 self-contained bundles need
# one GPU each.
_SHARED_PORTS: dict[str, Ports] = {
    "cascade": Ports(gateway=8861, seamless=8898),
    "stream": Ports(gateway=8862, stream_asr=8894),
    "cosy": Ports(gateway=8863, cosyvoice=8895),
    "simul": Ports(gateway=8864, simul=8896),
}

_SHARED_SERVICES: dict[str, tuple[str, ...]] = {
    "cascade": ("seamless", "gateway"),
    "stream": ("stream_asr", "gateway"),
    "cosy": ("cosyvoice", "gateway"),
    "simul": ("simul", "gateway"),
}

_SHARED_MEMORY_MB: dict[str, int] = {
    "cascade": 14000,
    "stream": 5200,
    "cosy": 8800,
    "simul": 16000,
}

_SHARED_USES_INFRA: dict[str, bool] = {
    "cascade": True,
    "stream": True,
    "cosy": True,
    "simul": False,
}

_INFRA_PORTS = Ports(
    gateway=8850,
    mt=8851,
    ollama=8852,
    audiocpp=8853,
)
_INFRA_SERVICES = ("ollama", "mt", "audiocpp")


def _env_int(
    env: Mapping[str, str],
    key: str,
    default: int,
    *,
    minimum: int = 0,
) -> int:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {value}")
    return value


def _env_float(
    env: Mapping[str, str],
    key: str,
    default: float,
    *,
    minimum: float = 0.0,
) -> float:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be a number, got {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {value}")
    return value


def _env_flag(env: Mapping[str, str], key: str, default: bool = False) -> bool:
    raw = env.get(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def shared_infra_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether the P2 shared-infra layout (``SIMUL_SHARED_INFRA=1``) is enabled."""
    return _env_flag(os.environ if env is None else env, "SIMUL_SHARED_INFRA")


def build_bundle_specs(
    env: Mapping[str, str] | None = None,
    *,
    shared_infra: bool | None = None,
) -> dict[str, BundleSpec]:
    """Build bundle specs, applying memory/TTL and shared-infra overrides."""
    source = os.environ if env is None else env
    shared = shared_infra_enabled(source) if shared_infra is None else shared_infra
    default_ttl = _env_float(
        source, "SIMUL_IDLE_TTL_SECONDS", DEFAULT_IDLE_TTL_SECONDS, minimum=0.0
    )
    ports_map = _SHARED_PORTS if shared else _DEFAULT_PORTS
    services_map = _SHARED_SERVICES if shared else _DEFAULT_SERVICES
    memory_map = _SHARED_MEMORY_MB if shared else _DEFAULT_MEMORY_MB
    uses_infra_map = _SHARED_USES_INFRA if shared else {}
    specs: dict[str, BundleSpec] = {}
    for name in BUNDLE_ORDER:
        upper = name.upper()
        memory_mb = _env_int(
            source,
            f"SIMUL_{upper}_MEMORY_MB",
            memory_map[name],
            minimum=1,
        )
        ttl = _env_float(
            source,
            f"SIMUL_{upper}_TTL_SECONDS",
            default_ttl,
            minimum=0.0,
        )
        specs[name] = BundleSpec(
            name=name,
            modes=_BUNDLE_MODES[name],
            ports=ports_map[name],
            services=services_map[name],
            memory_mb=memory_mb,
            ttl_seconds=ttl,
            gateway_profile=_DEFAULT_GATEWAY_PROFILE[name],
            gpu_gateway=_GPU_GATEWAY[name],
            uses_infra=uses_infra_map.get(name, False),
        )
    return specs


def build_infra_spec(
    env: Mapping[str, str] | None = None,
    *,
    shared_infra: bool | None = None,
) -> BundleSpec | None:
    """Return the shared infra process group spec, or ``None`` when P1 layout."""
    source = os.environ if env is None else env
    shared = shared_infra_enabled(source) if shared_infra is None else shared_infra
    if not shared:
        return None
    memory_mb = _env_int(
        source, "SIMUL_INFRA_MEMORY_MB", INFRA_DEFAULT_MEMORY_MB, minimum=1
    )
    ttl = _env_float(
        source,
        "SIMUL_INFRA_TTL_SECONDS",
        _env_float(
            source,
            "SIMUL_IDLE_TTL_SECONDS",
            DEFAULT_INFRA_TTL_SECONDS,
            minimum=0.0,
        ),
        minimum=0.0,
    )
    return BundleSpec(
        name=INFRA_NAME,
        modes=(),
        ports=_INFRA_PORTS,
        services=_INFRA_SERVICES,
        memory_mb=memory_mb,
        ttl_seconds=ttl,
        gateway_profile="",
        gpu_gateway=False,
        uses_infra=False,
    )


def parse_gpu_pool(raw: str) -> list[int] | None:
    """Parse an explicit GPU allow-list.

    Returns ``None`` for empty/auto, a sorted unique list for explicit IDs and
    raises ``ValueError`` for malformed values.  An empty explicit list (e.g.
    an empty pool file) is represented by ``[]`` rather than ``None``.
    """
    text = raw.strip()
    if not text or text.lower() in {"auto", "all", "*"}:
        return None
    values: set[int] = set()
    for part in text.split(","):
        token = part.strip()
        if not token:
            raise ValueError(f"invalid GPU pool entry in {raw!r}")
        try:
            gpu = int(token)
        except ValueError as exc:
            raise ValueError(f"invalid GPU id {token!r}") from exc
        if gpu < 0:
            raise ValueError(f"GPU id must be >= 0, got {gpu}")
        values.add(gpu)
    return sorted(values)


def read_gpu_pool(env: Mapping[str, str] | None = None) -> list[int] | None:
    """Read the dynamic GPU allow-list from a file or environment variable.

    ``SIMUL_GPU_POOL_FILE`` takes precedence and is re-read by the scheduler so
    operators can grant/revoke cards without restarting the portal.  A missing
    file falls back to ``SIMUL_GPU_POOL``; an empty file means "no GPUs" and
    drains workloads intentionally.
    """
    source = os.environ if env is None else env
    pool_file = source.get("SIMUL_GPU_POOL_FILE", "").strip()
    if pool_file:
        path = os.path.expanduser(pool_file)
        if not os.path.exists(path):
            fallback = source.get("SIMUL_GPU_POOL", "")
            parsed = parse_gpu_pool(fallback)
            if parsed is not None:
                return parsed
            raise FileNotFoundError(f"SIMUL_GPU_POOL_FILE not found: {path}")
        with open(path, encoding="utf-8") as handle:
            return parse_gpu_pool(handle.read()) or []
    return parse_gpu_pool(source.get("SIMUL_GPU_POOL", ""))


def parse_gpu_memory(raw: str) -> dict[int, int]:
    """Parse ``nvidia-smi`` CSV output (``index, memory.total`` in MiB)."""
    memory: dict[int, int] = {}
    for line in raw.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            index = int(parts[0])
            total = int(parts[1])
        except ValueError:
            continue
        if index >= 0 and total > 0:
            memory[index] = total
    return memory


def discover_gpu_memory_mb() -> dict[int, int]:
    """Query GPU total memory through ``nvidia-smi``; empty when unavailable."""
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,memory.total",
                "--format=csv,noheader,nounits",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if result.returncode != 0:
        return {}
    return parse_gpu_memory(result.stdout)


def discover_gpu_ids() -> list[int]:
    """Return all GPU indices reported by ``nvidia-smi``."""
    return sorted(discover_gpu_memory_mb())


def resolve_gpu_pool(
    env: Mapping[str, str] | None = None,
    *,
    discover: Callable[[], list[int]] = discover_gpu_ids,
) -> list[int]:
    """Resolve the initial GPU pool, falling back to local discovery."""
    parsed = read_gpu_pool(env)
    if parsed is not None:
        return parsed
    return sorted(discover())


def validate_bundle_specs(
    specs: Mapping[str, BundleSpec],
    *,
    infra: BundleSpec | None = None,
) -> None:
    """Validate port uniqueness, mode coverage and per-GPU fit."""
    seen_modes: set[str] = set()
    seen_ports: dict[int, str] = {}
    for name, spec in specs.items():
        for mode in spec.modes:
            if mode in seen_modes:
                raise ValueError(f"mode {mode!r} is mapped to multiple bundles")
            seen_modes.add(mode)
        for service, port in spec.ports.items():
            if port in LEGACY_PORTS:
                raise ValueError(
                    f"{name}.{service} port {port} collides with the legacy stack"
                )
            if port in seen_ports:
                raise ValueError(
                    f"port {port} used by both {seen_ports[port]} and {name}.{service}"
                )
            seen_ports[port] = f"{name}.{service}"
        for service in spec.services:
            spec.port(service)
        if spec.memory_mb + DEFAULT_GPU_RESERVE_MB > DEFAULT_GPU_TOTAL_MB:
            raise ValueError(
                f"bundle {name} budget {spec.memory_mb}MB leaves less than "
                f"{DEFAULT_GPU_RESERVE_MB}MB reserve on a {DEFAULT_GPU_TOTAL_MB}MB GPU"
            )
    missing = set(ALL_MODES) - seen_modes
    if missing:
        raise ValueError(f"modes missing from bundle specs: {sorted(missing)}")
    if infra is not None:
        if infra.name != INFRA_NAME or infra.modes:
            raise ValueError("invalid infra spec name/modes")
        if infra.memory_mb + DEFAULT_GPU_RESERVE_MB > DEFAULT_GPU_TOTAL_MB:
            raise ValueError(
                f"infra budget {infra.memory_mb}MB leaves less than "
                f"{DEFAULT_GPU_RESERVE_MB}MB reserve on a {DEFAULT_GPU_TOTAL_MB}MB GPU"
            )
        for service, port in infra.ports.items():
            if port in LEGACY_PORTS:
                raise ValueError(
                    f"infra.{service} port {port} collides with the legacy stack"
                )
            if port in seen_ports:
                raise ValueError(
                    f"port {port} used by both {seen_ports[port]} and infra.{service}"
                )
            seen_ports[port] = f"infra.{service}"
        for service in infra.services:
            infra.port(service)


def bundle_for_mode(mode: str, specs: Mapping[str, BundleSpec]) -> BundleSpec:
    """Return the bundle spec serving ``mode``."""
    bundle_name = MODE_TO_BUNDLE.get(mode)
    if bundle_name is None or bundle_name not in specs:
        raise KeyError(mode)
    return specs[bundle_name]
