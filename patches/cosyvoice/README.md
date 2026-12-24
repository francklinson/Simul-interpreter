# CosyVoice local patches

Upstream: `https://github.com/FunAudioLLM/CosyVoice` at commit
`06becc8476ae40d1cb9afe8143e7311e650a301c` (2026-12-11).
Upstream code license: Apache-2.0 (`LICENSE` in the repo).
Local modifications (uncommitted in the research checkout) are captured in
`local.patch`:

- `cosyvoice/cli/frontend.py`: honor `COSYVOICE_DISABLE_WETEXT=1` to skip the
  slow optional wetext normalizer during startup (49s → 10s in local tests).
- `cosyvoice/llm/llm.py`: load the Qwen2 text encoder in float32 for the
  torch 2.7 runtime (avoids a dtype/device error).
- runtime pin: `transformers==4.51.3` in the CosyVoice environment; 5.x
  produced garbled speech in local tests.

Apply in a fresh checkout with `git apply patches/cosyvoice/local.patch` after
installing the pinned environment. The model weights are not in Git; see
[docs/model-manifest.md](../../docs/model-manifest.md).
