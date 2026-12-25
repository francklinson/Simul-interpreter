"""Process runtime for self-contained multi-GPU bundles.

Each bundle gets its own loopback ports, user-level Ollama store and gateway
process.  All processes of a bundle are pinned to one GPU with
``CUDA_VISIBLE_DEVICES``; the only shared artifact is the read-only Ollama
model store on disk (each bundle serves its own copy in VRAM).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from .scheduler import BundleStartError
from .specs import BundleSpec, build_infra_spec

log = logging.getLogger("simul.multi_gpu.runtime")

ROOT = Path(__file__).resolve().parents[2]
HOME = Path.home()
DEFAULT_LOGS = ROOT / "logs" / "multi-gpu"

OLLAMA_MODEL = "simul-hy-mt2-7b-q4"
OLLAMA_PREP_PORT = 8899


def _user_path(value: str | None, default: Path) -> Path:
    if not value:
        return default
    return Path(os.path.expanduser(value)).resolve()


def _read_tail(path: Path, lines: int = 25) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def _port_listening(port: int) -> bool:
    """Return True when a local TCP socket is listening on ``port``."""
    ss = shutil.which("ss")
    if ss:
        try:
            result = subprocess_run(
                [ss, "-H", "-ltn"], timeout=2.0
            )
            if result.returncode == 0:
                return any(f":{port}" in line for line in result.stdout.splitlines())
        except Exception:  # noqa: BLE001
            pass
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def subprocess_run(
    command: list[str], *, timeout: float = 5.0
) -> subprocess.CompletedProcess[str]:
    """Run a short synchronous helper command (nvidia-smi/ss/ollama create)."""
    return subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _port_free(port: int) -> bool:
    if _port_listening(port):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


class _Process:
    def __init__(
        self,
        *,
        service: str,
        proc: asyncio.subprocess.Process,
        log_handle: Any,
        log_path: Path,
    ) -> None:
        self.service = service
        self.proc = proc
        self.log_handle = log_handle
        self.log_path = log_path


class ProcessBundleBackend:
    """Start/stop one self-contained bundle on a GPU.

    This backend is intentionally explicit: every command, port and env var is
    visible here, and every process is a direct child of the portal so stopping
    a bundle really releases its GPU memory (including the per-bundle Ollama).
    """

    def __init__(
        self,
        specs: Mapping[str, BundleSpec],
        *,
        log_dir: Path | None = None,
        root: Path = ROOT,
        shared_infra: bool = False,
        infra_gpu: int = 0,
        infra_spec: BundleSpec | None = None,
    ) -> None:
        self._specs = dict(specs)
        self._shared_infra = bool(shared_infra)
        self._infra_gpu = int(infra_gpu)
        self._infra_spec = infra_spec
        if self._shared_infra and self._infra_spec is None:
            self._infra_spec = build_infra_spec(shared_infra=True)
        self._infra_ready = False
        self._infra_last_used = 0.0
        self._root = root
        self._logs = (log_dir or DEFAULT_LOGS).resolve()
        self._configs = self._logs / "configs"
        self._logs.mkdir(parents=True, exist_ok=True)
        self._configs.mkdir(parents=True, exist_ok=True)
        self._procs: dict[str, dict[str, _Process]] = {}
        self._locks: dict[str, asyncio.Lock] = {
            name: asyncio.Lock() for name in self._specs
        }
        if self._infra_spec is not None:
            self._locks["infra"] = asyncio.Lock()
        self._prep_lock = asyncio.Lock()
        self._ollama_models = _user_path(
            os.environ.get("SIMUL_MULTI_GPU_OLLAMA_MODELS"),
            Path.home() / ".local" / "share" / "simul-multi-gpu" / "ollama",
        )
        self._ollama_bin = os.environ.get("SIMUL_OLLAMA_BIN") or (
            shutil.which("ollama") or "ollama"
        )
        self._mt_python = _user_path(
            os.environ.get("SIMUL_MT_PYTHON"),
            self._root / ".venv-mt" / "bin" / "python",
        )
        if not self._mt_python.exists():
            self._mt_python = self._root / ".venv" / "bin" / "python"
        self._python = self._root / ".venv" / "bin" / "python"
        self._audio_bin = _user_path(
            os.environ.get("SIMUL_AUDIOCPP_BIN"),
            HOME / "Audio" / "audio.cpp" / "build" / "cuda-rel" / "bin" / "audiocpp_server",
        )
        self._audio_home = HOME / "Audio" / "audio.cpp"
        self._stream_weights = _user_path(
            os.environ.get("SIMUL_STREAM_ASR_MODEL_PATH"),
            HOME / "Audio" / "cascade-research" / "weights" / "Confucius4-R2T2",
        )
        self._cosy_home = _user_path(
            os.environ.get("SIMUL_COSYVOICE_HOME"),
            HOME / "Audio" / "cascade-research",
        )
        self._seamless_home = _user_path(
            os.environ.get("SIMUL_SEAMLESS_HOME"),
            HOME / "Audio" / "e2e-repro" / "seamless_streaming",
        )
        self._simul_home = _user_path(
            os.environ.get("SIMUL_SIMUL_HOME"),
            HOME / "Audio" / "e2e-repro" / "simuls2st",
        )
        self._hf_offline = "1"

    @property
    def root(self) -> Path:
        return self._root

    @property
    def shared_infra(self) -> bool:
        return self._shared_infra

    @property
    def infra_ready(self) -> bool:
        return self._infra_ready

    @property
    def infra_gpu(self) -> int:
        return self._infra_gpu

    @property
    def infra_spec(self) -> BundleSpec | None:
        return self._infra_spec

    def set_infra_gpu(self, gpu: int) -> None:
        self._infra_gpu = int(gpu)

    def infra_info(self) -> dict[str, object]:
        spec = self._infra_spec
        return {
            "enabled": self._shared_infra,
            "ready": self._infra_ready,
            "gpu": self._infra_gpu,
            "memory_mb": spec.memory_mb if spec is not None else 0,
            "services": list(spec.services) if spec is not None else [],
            "ttl_seconds": spec.ttl_seconds if spec is not None else 0.0,
            "last_used": self._infra_last_used,
        }

    @property
    def ollama_bin(self) -> str:
        return self._ollama_bin

    @property
    def audio_bin(self) -> Path:
        return self._audio_bin

    @property
    def stream_weights(self) -> Path:
        return self._stream_weights

    @property
    def cosy_home(self) -> Path:
        return self._cosy_home

    @property
    def seamless_home(self) -> Path:
        return self._seamless_home

    @property
    def simul_home(self) -> Path:
        return self._simul_home

    # ------------------------------------------------------------------
    # Environment / config helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _base_env(gpu: int | None) -> dict[str, str]:
        """Build a clean env: keep host basics, drop inherited SIMUL_* config."""
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("SIMUL_")
            and key
            not in {
                "CUDA_VISIBLE_DEVICES",
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "ALL_PROXY",
                "http_proxy",
                "https_proxy",
                "all_proxy",
            }
        }
        env["PYTHONUNBUFFERED"] = "1"
        env["HF_HUB_OFFLINE"] = "1"
        env["TRANSFORMERS_VERBOSITY"] = "error"
        if gpu is None:
            env["CUDA_VISIBLE_DEVICES"] = ""
        else:
            env["CUDA_VISIBLE_DEVICES"] = str(gpu)
        return env

    def _write_json(self, path: Path, payload: Mapping[str, Any]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def _audiocpp_config(self, bundle: BundleSpec) -> Path:
        template = json.loads(
            (self._root / "config" / "audiocpp-server.json").read_text(encoding="utf-8")
        )
        template["port"] = bundle.port("audiocpp")
        template["host"] = "127.0.0.1"
        template["backend"] = "cuda"
        template["device"] = 0
        template["ui"] = False
        for model in template.get("models", []):
            raw_path = str(model.get("path") or "")
            if raw_path and not os.path.isabs(raw_path):
                model["path"] = str((self._root / "config" / raw_path).resolve())
        path = self._configs / f"{bundle.name}-audiocpp.json"
        return self._write_json(path, template)

    def _stream_asr_config(self, bundle: BundleSpec) -> Path:
        template = json.loads(
            (self._root / "config" / "audiocpp-stream-asr.json").read_text(encoding="utf-8")
        )
        template["port"] = bundle.port("stream_asr")
        template["host"] = "127.0.0.1"
        template["backend"] = "cuda"
        template["device"] = 0
        template["ui"] = False
        for model in template.get("models", []):
            model["path"] = str(self._stream_weights)
        path = self._configs / f"{bundle.name}-stream-asr.json"
        return self._write_json(path, template)

    def _gateway_env(self, bundle: BundleSpec, gpu: int) -> dict[str, str]:
        ports = bundle.ports
        env = self._base_env(gpu if bundle.gpu_gateway else None)
        env.update(
            {
                "SIMUL_HOST": "127.0.0.1",
                "SIMUL_PORT": str(ports.gateway),
                "SIMUL_PROFILE": bundle.gateway_profile,
                "SIMUL_ACCESS_TOKEN": "",
                "SIMUL_ALLOWED_ORIGINS": "",
                "SIMUL_COOKIE_SECURE": "0",
                "SIMUL_AUDIOCPP_BIN": str(self._audio_bin),
                "SIMUL_STREAM_ASR_MODEL": "confucius-r2t2",
            }
        )
        if self._shared_infra and bundle.uses_infra and self._infra_spec is not None:
            infra_ports = self._infra_spec.ports
            infra_mt = infra_ports.port("mt")
            infra_audio = infra_ports.port("audiocpp")
            if infra_mt is not None:
                env["SIMUL_MT_URL"] = f"http://127.0.0.1:{infra_mt}"
            if infra_audio is not None and bundle.name in {"cascade", "stream"}:
                env["SIMUL_AUDIOCPP_URL"] = f"http://127.0.0.1:{infra_audio}"
                env["SIMUL_AUDIOCPP_MODEL"] = "qwen3-tts-stream"
        if ports.mt is not None:
            env["SIMUL_MT_URL"] = f"http://127.0.0.1:{ports.mt}"
        if ports.audiocpp is not None:
            env["SIMUL_AUDIOCPP_URL"] = f"http://127.0.0.1:{ports.audiocpp}"
            env["SIMUL_AUDIOCPP_MODEL"] = "qwen3-tts-stream"
        if ports.seamless is not None:
            env["SIMUL_E2E_URL"] = f"http://127.0.0.1:{ports.seamless}"
        if ports.stream_asr is not None:
            env["SIMUL_STREAM_ASR_URL"] = f"http://127.0.0.1:{ports.stream_asr}"
        if ports.cosyvoice is not None:
            env["SIMUL_COSYVOICE_URL"] = f"http://127.0.0.1:{ports.cosyvoice}"
        if ports.simul is not None:
            env["SIMUL_SIMUL_URL"] = f"ws://127.0.0.1:{ports.simul}"
        if bundle.name == "cascade":
            env["SIMUL_TTS_BACKEND"] = "audiocpp"
            env["SIMUL_ASR_MODEL"] = str(
                self._root / "models" / "Qwen3-ASR-1.7B"
            )
        elif bundle.name == "stream":
            env["SIMUL_SKIP_CASCADE"] = "1"
            env["SIMUL_TTS_BACKEND"] = "audiocpp"
        elif bundle.name == "cosy":
            env["SIMUL_TTS_BACKEND"] = "cosyvoice"
        elif bundle.name == "simul":
            env["SIMUL_SKIP_CASCADE"] = "1"
            env["SIMUL_TTS_BACKEND"] = "python"
        for key in (
            "SIMUL_QUEUE_MAX",
            "SIMUL_QUEUE_TIMEOUT_SECONDS",
            "SIMUL_MAX_SESSION_SECONDS",
            "SIMUL_VAD_PROFILE",
            "SIMUL_MT_CONTEXT_TURNS",
            "SIMUL_SWITCH_TIMEOUT_SECONDS",
        ):
            value = os.environ.get(key)
            if value is not None:
                env[key] = value
        return env

    def _ollama_env(self, bundle: BundleSpec, gpu: int) -> dict[str, str]:
        env = self._base_env(gpu)
        port = bundle.port("ollama")
        env.update(
            {
                "OLLAMA_MODELS": str(self._ollama_models),
                "OLLAMA_HOST": f"127.0.0.1:{port}",
                "OLLAMA_KEEP_ALIVE": "-1",
                "OLLAMA_MAX_LOADED_MODELS": "1",
                "OLLAMA_NUM_PARALLEL": "1",
            }
        )
        return env

    def _mt_env(self, bundle: BundleSpec) -> dict[str, str]:
        env = self._base_env(None)
        env.update(
            {
                "SIMUL_MT_HOST": "127.0.0.1",
                "SIMUL_MT_PORT": str(bundle.port("mt")),
                "SIMUL_MT_BACKEND": "ollama",
                "SIMUL_MT_OLLAMA_URL": f"http://127.0.0.1:{bundle.port('ollama')}",
                "SIMUL_MT_OLLAMA_MODEL": OLLAMA_MODEL,
            }
        )
        return env

    # ------------------------------------------------------------------
    # Spawn / stop
    # ------------------------------------------------------------------
    async def _spawn(
        self,
        bundle: BundleSpec,
        service: str,
        command: list[str],
        *,
        env: Mapping[str, str],
        cwd: Path,
    ) -> _Process:
        log_path = self._logs / f"{bundle.name}-{service}.log"
        log_handle = open(log_path, "wb")
        try:
            proc = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(cwd),
                env=dict(env),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=log_handle,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        except Exception:
            log_handle.close()
            raise
        record = _Process(
            service=service, proc=proc, log_handle=log_handle, log_path=log_path
        )
        self._procs.setdefault(bundle.name, {})[service] = record
        log.info(
            "bundle=%s service=%s started pid=%s log=%s",
            bundle.name,
            service,
            proc.pid,
            log_path,
        )
        return record

    def _record(self, bundle: BundleSpec, service: str) -> _Process | None:
        return self._procs.get(bundle.name, {}).get(service)

    @staticmethod
    async def _terminate(record: _Process, timeout: float) -> None:
        proc = record.proc
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                log.warning(
                    "service %s pid=%s did not exit in %.0fs; killing",
                    record.service,
                    proc.pid,
                    timeout,
                )
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
        try:
            record.log_handle.close()
        except Exception:  # noqa: BLE001
            pass

    async def _stop_processes(self, bundle: BundleSpec, *, timeout: float = 12.0) -> None:
        records = self._procs.pop(bundle.name, {})
        if not records:
            return
        for service in reversed(list(records)):
            record = records[service]
            wait_timeout = 20.0 if service == "gateway" else timeout
            await self._terminate(record, wait_timeout)
            log.info("bundle=%s service=%s stopped", bundle.name, service)

    # ------------------------------------------------------------------
    # Readiness helpers
    # ------------------------------------------------------------------
    async def _wait_http(
        self,
        url: str,
        *,
        timeout: float,
        predicate: Any,
        label: str,
        process: _Process | None = None,
    ) -> None:
        deadline = time.monotonic() + timeout
        last_error = ""
        async with httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
            while True:
                if process is not None and process.proc.returncode is not None:
                    raise BundleStartError(
                        f"{label} exited with code {process.proc.returncode}; "
                        f"log {process.log_path}:\n{_read_tail(process.log_path)}"
                    )
                try:
                    response = await client.get(url)
                    if response.status_code == 200:
                        data = response.json() if "json" in response.headers.get(
                            "content-type", ""
                        ) else None
                        if predicate(data, response):
                            return
                        last_error = f"not ready: {str(data)[:200]}"
                    else:
                        last_error = f"HTTP {response.status_code}"
                except Exception as exc:  # noqa: BLE001
                    last_error = str(exc)
                if time.monotonic() >= deadline:
                    tail = (
                        f"\nlog {process.log_path}:\n{_read_tail(process.log_path)}"
                        if process is not None
                        else ""
                    )
                    raise BundleStartError(
                        f"{label} not ready within {timeout:.0f}s ({last_error}){tail}"
                    )
                await asyncio.sleep(0.4)

    async def _wait_port(
        self,
        port: int,
        *,
        timeout: float,
        label: str,
        process: _Process | None = None,
    ) -> None:
        deadline = time.monotonic() + timeout
        while True:
            if process is not None and process.proc.returncode is not None:
                raise BundleStartError(
                    f"{label} exited with code {process.proc.returncode}; "
                    f"log {process.log_path}:\n{_read_tail(process.log_path)}"
                )
            if _port_listening(port):
                return
            if time.monotonic() >= deadline:
                tail = (
                    f"\nlog {process.log_path}:\n{_read_tail(process.log_path)}"
                    if process is not None
                    else ""
                )
                raise BundleStartError(
                    f"{label} did not listen on 127.0.0.1:{port} within {timeout:.0f}s{tail}"
                )
            await asyncio.sleep(0.4)

    # ------------------------------------------------------------------
    # Ollama model preparation
    # ------------------------------------------------------------------
    def _ollama_model_present(self) -> bool:
        manifest = (
            self._ollama_models
            / "manifests"
            / "registry.ollama.ai"
            / "library"
            / OLLAMA_MODEL
            / "latest"
        )
        return manifest.exists()

    async def _ensure_ollama_model(self) -> None:
        """Import the official Hy-MT2 GGUF into the portal's Ollama store once."""
        if self._ollama_model_present():
            return
        async with self._prep_lock:
            if self._ollama_model_present():
                return
            gguf = self._root / "models" / "Hy-MT2-7B-GGUF" / "Hy-MT2-7B-Q4_K_M.gguf"
            if not gguf.exists():
                raise BundleStartError(f"Hy-MT2 GGUF not found: {gguf}")
            if not _port_free(OLLAMA_PREP_PORT):
                raise BundleStartError(
                    f"Ollama preparation port {OLLAMA_PREP_PORT} is already in use"
                )
            modelfile = self._configs / "ollama-hymt2.Modelfile"
            modelfile.write_text(
                f"FROM {gguf}\n\n"
                'TEMPLATE """<|startoftext|>{{ .Prompt }}<|extra_0|>"""\n\n'
                'PARAMETER stop "<|eos|>"\n'
                'PARAMETER stop "<|extra_5|>"\n'
                'PARAMETER stop "<|endoftext|>"\n'
                "PARAMETER temperature 0.7\n"
                "PARAMETER top_p 0.6\n"
                "PARAMETER top_k 20\n"
                "PARAMETER repeat_penalty 1.05\n"
                "PARAMETER num_predict 1024\n",
                encoding="utf-8",
            )
            env = self._base_env(None)
            env.update(
                {
                    "OLLAMA_MODELS": str(self._ollama_models),
                    "OLLAMA_HOST": f"127.0.0.1:{OLLAMA_PREP_PORT}",
                    "OLLAMA_KEEP_ALIVE": "0",
                }
            )
            log_path = self._logs / "ollama-prep.log"
            with open(log_path, "wb") as handle:
                proc = await asyncio.create_subprocess_exec(
                    self._ollama_bin,
                    "serve",
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=handle,
                    stderr=asyncio.subprocess.STDOUT,
                    start_new_session=True,
                )
            record = _Process(
                service="ollama-prep",
                proc=proc,
                log_handle=open(log_path, "ab"),
                log_path=log_path,
            )
            try:
                await self._wait_http(
                    f"http://127.0.0.1:{OLLAMA_PREP_PORT}/api/tags",
                    timeout=30.0,
                    predicate=lambda data, _resp: isinstance(data, dict),
                    label="Ollama model preparation server",
                    process=record,
                )
                create = await asyncio.create_subprocess_exec(
                    self._ollama_bin,
                    "create",
                    OLLAMA_MODEL,
                    "-f",
                    str(modelfile),
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                output, _ = await asyncio.wait_for(create.communicate(), timeout=300.0)
                if create.returncode != 0:
                    raise BundleStartError(
                        "Ollama model import failed: "
                        + output.decode("utf-8", errors="replace")[-500:]
                    )
            finally:
                await self._terminate(record, 10.0)
            log.info("Ollama model prepared at %s", self._ollama_models)

    # ------------------------------------------------------------------
    # Bundle start / stop
    # ------------------------------------------------------------------
    async def ensure_infra(self) -> None:
        """Start the shared inference layer (Ollama+MT+TTS) if needed."""
        if not self._shared_infra or self._infra_spec is None:
            return
        if self._infra_ready:
            self._infra_last_used = time.monotonic()
            return
        await self.start_infra(self._infra_gpu)

    async def start_infra(self, gpu: int) -> None:
        """Start the shared infra group on ``gpu`` (idempotent, serialized)."""
        if not self._shared_infra or self._infra_spec is None:
            return
        spec = self._infra_spec
        async with self._locks["infra"]:
            if self._infra_ready:
                self._infra_last_used = time.monotonic()
                return
            if self._procs.get("infra"):
                await self._stop_processes(spec)
            busy = [
                f"{service}:{port}"
                for service, port in spec.ports.items()
                if not _port_free(port)
            ]
            if busy:
                raise BundleStartError(
                    f"shared infra ports already in use: {', '.join(busy)}"
                )
            started = time.monotonic()
            try:
                for service in spec.services:
                    await self._start_service(spec, service, gpu)
                self._infra_ready = True
                self._infra_gpu = gpu
                self._infra_last_used = time.monotonic()
            except BaseException as exc:
                log.exception("shared infra start failed on GPU %s", gpu)
                await self._stop_processes(spec)
                if isinstance(exc, BundleStartError):
                    raise
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise BundleStartError(
                    f"shared infra failed to start: {exc}"
                ) from exc
            log.info(
                "shared infra ready on GPU=%s in %.1fs",
                gpu,
                time.monotonic() - started,
            )

    async def stop_infra(self) -> None:
        """Stop the shared inference layer; dependent bundles are not touched."""
        if not self._shared_infra or self._infra_spec is None:
            return
        async with self._locks["infra"]:
            await self._stop_processes(self._infra_spec)
            self._infra_ready = False
            log.info("shared infra stopped")

    async def start(self, bundle: BundleSpec, gpu: int) -> None:
        """Start all services of ``bundle`` on ``gpu``, in dependency order."""
        lock = self._locks[bundle.name]
        async with lock:
            if self._procs.get(bundle.name):
                await self._stop_processes(bundle)
            busy = [
                f"{service}:{port}"
                for service, port in bundle.ports.items()
                if not _port_free(port)
            ]
            if busy:
                raise BundleStartError(
                    f"bundle {bundle.name} ports already in use: {', '.join(busy)}"
                )
            started = time.monotonic()
            try:
                if bundle.uses_infra:
                    await self.ensure_infra()
                for service in bundle.services:
                    await self._start_service(bundle, service, gpu)
            except BaseException as exc:
                log.exception("bundle %s start failed on GPU %s", bundle.name, gpu)
                await self._stop_processes(bundle)
                if isinstance(exc, BundleStartError):
                    raise
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise BundleStartError(
                    f"bundle {bundle.name} failed to start: {exc}"
                ) from exc
            log.info(
                "bundle=%s ready on GPU=%s in %.1fs",
                bundle.name,
                gpu,
                time.monotonic() - started,
            )

    async def _start_service(self, bundle: BundleSpec, service: str, gpu: int) -> None:
        ports = bundle.ports
        if service == "ollama":
            await self._ensure_ollama_model()
            record = await self._spawn(
                bundle,
                "ollama",
                [self._ollama_bin, "serve"],
                env=self._ollama_env(bundle, gpu),
                cwd=self._root,
            )
            await self._wait_http(
                f"http://127.0.0.1:{ports.port('ollama')}/api/tags",
                timeout=45.0,
                predicate=lambda data, _resp: isinstance(data, dict)
                and any(
                    str(model.get("name", "")).startswith(OLLAMA_MODEL)
                    for model in data.get("models", [])
                ),
                label=f"{bundle.name} Ollama",
                process=record,
            )
            return
        if service == "mt":
            record = await self._spawn(
                bundle,
                "mt",
                [str(self._mt_python), "-m", "app.mt_server"],
                env=self._mt_env(bundle),
                cwd=self._root,
            )
            await self._wait_http(
                f"http://127.0.0.1:{ports.port('mt')}/health",
                timeout=90.0,
                predicate=lambda data, _resp: isinstance(data, dict)
                and bool(data.get("ready")),
                label=f"{bundle.name} MT",
                process=record,
            )
            # Warm the Ollama model so the first user utterance does not pay
            # the 7B load cost.
            try:
                async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
                    warm = await client.post(
                        f"http://127.0.0.1:{ports.port('mt')}/translate",
                        json={"text": "你好。", "source_lang": "zh", "target_lang": "en"},
                    )
                if warm.status_code >= 400:
                    raise BundleStartError(
                        f"{bundle.name} MT warmup failed HTTP {warm.status_code}: "
                        f"{warm.text[:300]}"
                    )
            except BundleStartError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise BundleStartError(f"{bundle.name} MT warmup failed: {exc}") from exc
            return
        if service == "audiocpp":
            config = self._audiocpp_config(bundle)
            env = self._base_env(gpu)
            record = await self._spawn(
                bundle,
                "audiocpp",
                [str(self._audio_bin), "--config", str(config), "--no-ui"],
                env=env,
                cwd=self._audio_home,
            )
            await self._wait_http(
                f"http://127.0.0.1:{ports.port('audiocpp')}/health",
                timeout=120.0,
                predicate=lambda data, _resp: isinstance(data, dict)
                and data.get("status") == "ok",
                label=f"{bundle.name} audio.cpp TTS",
                process=record,
            )
            return
        if service == "stream_asr":
            config = self._stream_asr_config(bundle)
            env = self._base_env(gpu)
            record = await self._spawn(
                bundle,
                "stream_asr",
                [str(self._audio_bin), "--config", str(config), "--no-ui"],
                env=env,
                cwd=self._audio_home,
            )
            await self._wait_http(
                f"http://127.0.0.1:{ports.port('stream_asr')}/health",
                timeout=180.0,
                predicate=lambda data, _resp: isinstance(data, dict)
                and (data.get("status") == "ok" or bool(data.get("ready"))),
                label=f"{bundle.name} stream ASR",
                process=record,
            )
            return
        if service == "cosyvoice":
            env = self._base_env(gpu)
            env.update(
                {
                    "COSYVOICE_HOST": "127.0.0.1",
                    "COSYVOICE_PORT": str(ports.port("cosyvoice")),
                    "COSYVOICE_DISABLE_WETEXT": "1",
                    "SIMUL_COSYVOICE_HOME": str(self._cosy_home),
                }
            )
            record = await self._spawn(
                bundle,
                "cosyvoice",
                [str(self._root / "scripts" / "run_cosyvoice_server.sh")],
                env=env,
                cwd=self._root,
            )
            await self._wait_http(
                f"http://127.0.0.1:{ports.port('cosyvoice')}/health",
                timeout=240.0,
                predicate=lambda data, _resp: isinstance(data, dict)
                and bool(data.get("ready")),
                label=f"{bundle.name} CosyVoice",
                process=record,
            )
            return
        if service == "seamless":
            env = self._base_env(gpu)
            record = await self._spawn(
                bundle,
                "seamless",
                [
                    str(self._seamless_home / ".venv" / "bin" / "uvicorn"),
                    "app_pubsub:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(ports.port("seamless")),
                ],
                env=env,
                cwd=self._seamless_home / "space" / "seamless_server",
            )
            await self._wait_http(
                f"http://127.0.0.1:{ports.port('seamless')}/",
                timeout=240.0,
                predicate=lambda _data, resp: resp.status_code == 200,
                label=f"{bundle.name} SeamlessStreaming",
                process=record,
            )
            return
        if service == "simul":
            env = self._base_env(gpu)
            simul_root = self._simul_home / "repo"
            simul_port = ports.port("simul")
            if simul_port is None:
                raise BundleStartError(f"bundle {bundle.name} has no simul port")
            env.update(
                {
                    "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
                    "SIMULS2ST_MODEL_ROOT": str(self._simul_home / "cache" / "weights"),
                    "PYTHONPATH": str(simul_root),
                }
            )
            record = await self._spawn(
                bundle,
                "simul",
                [
                    str(self._simul_home / "envs" / "inference" / "bin" / "python"),
                    "-m",
                    "demo.server",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(simul_port),
                    "--device",
                    "cuda:0",
                    "--default-direction",
                    "zh2en",
                    "--default-latency",
                    "2",
                    "--thinker-num-beams",
                    "4",
                ],
                env=env,
                cwd=simul_root,
            )
            await self._wait_port(
                simul_port,
                timeout=240.0,
                label=f"{bundle.name} SimulS2ST",
                process=record,
            )
            return
        if service == "gateway":
            record = await self._spawn(
                bundle,
                "gateway",
                [str(self._python), "-m", "app.main"],
                env=self._gateway_env(bundle, gpu),
                cwd=self._root,
            )
            await self._wait_http(
                f"http://127.0.0.1:{ports.port('gateway')}/api/ready",
                timeout=180.0,
                predicate=lambda data, _resp: isinstance(data, dict)
                and bool(data.get("ready")),
                label=f"{bundle.name} gateway",
                process=record,
            )
            return
        raise BundleStartError(f"unknown service in bundle {bundle.name}: {service}")

    async def stop(self, bundle: BundleSpec) -> None:
        """Stop all services of ``bundle`` and make sure their processes exit."""
        lock = self._locks[bundle.name]
        async with lock:
            await self._stop_processes(bundle)
