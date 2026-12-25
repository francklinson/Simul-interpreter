import json
import os
import socket
import tempfile
import unittest
from pathlib import Path

from app.multi_gpu.runtime import ProcessBundleBackend, _port_free
from app.multi_gpu.specs import build_bundle_specs, build_infra_spec


class RuntimeHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.specs = build_bundle_specs({})

    def test_clean_base_env_strips_inherited_simul_config_and_sets_gpu(self) -> None:
        previous = os.environ.get("SIMUL_ACCESS_TOKEN")
        os.environ["SIMUL_ACCESS_TOKEN"] = "secret"
        try:
            env = ProcessBundleBackend._base_env(2)
            self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "2")
            self.assertNotIn("SIMUL_ACCESS_TOKEN", env)
            self.assertEqual(env["HF_HUB_OFFLINE"], "1")
            cpu_env = ProcessBundleBackend._base_env(None)
            self.assertEqual(cpu_env["CUDA_VISIBLE_DEVICES"], "")
        finally:
            if previous is None:
                os.environ.pop("SIMUL_ACCESS_TOKEN", None)
            else:
                os.environ["SIMUL_ACCESS_TOKEN"] = previous

    def test_audiocpp_config_uses_absolute_model_path_and_bundle_port(self) -> None:
        tts_model = (
            Path(__file__).resolve().parents[1]
            / "models"
            / "Qwen3-TTS-12Hz-0.6B-CustomVoice"
        )
        if not tts_model.exists():
            self.skipTest("local TTS model weights are not installed (CI)")
        with tempfile.TemporaryDirectory() as tmp:
            backend = ProcessBundleBackend(self.specs, log_dir=Path(tmp))
            config = backend._audiocpp_config(self.specs["stream"])
            data = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(data["port"], self.specs["stream"].port("audiocpp"))
            self.assertEqual(data["host"], "127.0.0.1")
            self.assertTrue(os.path.isabs(data["models"][0]["path"]))
            self.assertTrue(Path(data["models"][0]["path"]).exists())

    def test_stream_asr_config_uses_cascade_research_weights(self) -> None:
        weights = (
            Path.home()
            / "Audio"
            / "cascade-research"
            / "weights"
            / "Confucius4-R2T2"
        )
        if not weights.exists():
            self.skipTest("Confucius4-R2T2 weights are not installed (CI)")
        with tempfile.TemporaryDirectory() as tmp:
            backend = ProcessBundleBackend(self.specs, log_dir=Path(tmp))
            config = backend._stream_asr_config(self.specs["stream"])
            data = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(data["port"], self.specs["stream"].port("stream_asr"))
            self.assertTrue(os.path.isabs(data["models"][0]["path"]))
            self.assertTrue(Path(data["models"][0]["path"]).exists())


    def test_shared_infra_gateway_env_points_to_shared_services(self) -> None:
        specs = build_bundle_specs({"SIMUL_SHARED_INFRA": "1"})
        infra = build_infra_spec({"SIMUL_SHARED_INFRA": "1"})
        assert infra is not None
        with tempfile.TemporaryDirectory() as tmp:
            backend = ProcessBundleBackend(
                specs,
                log_dir=Path(tmp),
                shared_infra=True,
                infra_gpu=2,
                infra_spec=infra,
            )
            self.assertTrue(backend.shared_infra)
            self.assertEqual(backend.infra_info()["gpu"], 2)
            self.assertEqual(backend.infra_info()["memory_mb"], 7500)
            cascade = backend._gateway_env(specs["cascade"], 2)
            self.assertEqual(
                cascade["SIMUL_MT_URL"],
                f"http://127.0.0.1:{infra.port('mt')}",
            )
            self.assertEqual(
                cascade["SIMUL_AUDIOCPP_URL"],
                f"http://127.0.0.1:{infra.port('audiocpp')}",
            )
            self.assertEqual(cascade["SIMUL_PROFILE"], "cascade")
            self.assertEqual(cascade["CUDA_VISIBLE_DEVICES"], "2")
            stream = backend._gateway_env(specs["stream"], 3)
            self.assertEqual(
                stream["SIMUL_AUDIOCPP_URL"],
                f"http://127.0.0.1:{infra.port('audiocpp')}",
            )
            self.assertEqual(
                stream["SIMUL_STREAM_ASR_URL"],
                f"http://127.0.0.1:{specs['stream'].port('stream_asr')}",
            )
            self.assertEqual(stream["CUDA_VISIBLE_DEVICES"], "")
            cosy = backend._gateway_env(specs["cosy"], 1)
            self.assertEqual(
                cosy["SIMUL_MT_URL"],
                f"http://127.0.0.1:{infra.port('mt')}",
            )
            self.assertEqual(
                cosy["SIMUL_COSYVOICE_URL"],
                f"http://127.0.0.1:{specs['cosy'].port('cosyvoice')}",
            )
            self.assertNotIn("SIMUL_AUDIOCPP_URL", cosy)
            simul = backend._gateway_env(specs["simul"], 0)
            self.assertNotIn("SIMUL_MT_URL", simul)

    def test_gateway_env_for_each_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backend = ProcessBundleBackend(self.specs, log_dir=Path(tmp))
            cascade = backend._gateway_env(self.specs["cascade"], 3)
            self.assertEqual(cascade["CUDA_VISIBLE_DEVICES"], "3")
            self.assertEqual(cascade["SIMUL_PROFILE"], "cascade")
            self.assertEqual(
                cascade["SIMUL_AUDIOCPP_URL"],
                f"http://127.0.0.1:{self.specs['cascade'].port('audiocpp')}",
            )
            self.assertEqual(cascade["SIMUL_ACCESS_TOKEN"], "")
            stream = backend._gateway_env(self.specs["stream"], 2)
            self.assertEqual(stream["SIMUL_PROFILE"], "cascade-stream")
            self.assertEqual(stream["CUDA_VISIBLE_DEVICES"], "")
            self.assertEqual(stream["SIMUL_SKIP_CASCADE"], "1")
            cosy = backend._gateway_env(self.specs["cosy"], 1)
            self.assertEqual(cosy["SIMUL_PROFILE"], "cosyvoice")
            self.assertEqual(cosy["SIMUL_TTS_BACKEND"], "cosyvoice")
            self.assertEqual(cosy["CUDA_VISIBLE_DEVICES"], "1")
            simul = backend._gateway_env(self.specs["simul"], 0)
            self.assertEqual(simul["SIMUL_PROFILE"], "simul")
            self.assertEqual(simul["CUDA_VISIBLE_DEVICES"], "")
            self.assertTrue(simul["SIMUL_SIMUL_URL"].startswith("ws://127.0.0.1:"))

    def test_ollama_and_mt_env_pin_correct_gpu_and_port(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backend = ProcessBundleBackend(self.specs, log_dir=Path(tmp))
            ollama = backend._ollama_env(self.specs["stream"], 4)
            self.assertEqual(ollama["CUDA_VISIBLE_DEVICES"], "4")
            self.assertEqual(ollama["OLLAMA_MODELS"], str(backend._ollama_models))
            self.assertEqual(
                ollama["OLLAMA_HOST"],
                f"127.0.0.1:{self.specs['stream'].port('ollama')}",
            )
            mt = backend._mt_env(self.specs["stream"])
            self.assertEqual(mt["CUDA_VISIBLE_DEVICES"], "")
            self.assertEqual(
                mt["SIMUL_MT_OLLAMA_URL"],
                f"http://127.0.0.1:{self.specs['stream'].port('ollama')}",
            )

    def test_port_free_detects_listening_socket(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        try:
            self.assertFalse(_port_free(port))
        finally:
            sock.close()
        self.assertTrue(_port_free(port))


if __name__ == "__main__":
    unittest.main()
