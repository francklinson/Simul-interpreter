# Cascade upgrade research scripts (2026-12-24)

These scripts were used for the P0/P1 cascade research documented in
`docs/cascade-upgrade-results-2026-12-24.md`.  They are research helpers, not
production entrypoints.  Model weights, virtualenvs, and raw outputs lived under
`~/Audio/cascade-research/` during the experiments; the committed JSON summaries
are in `docs/benchmarks/cascade-2026-12-24/`.

Key environment notes:

- CosyVoice3 needs `transformers==4.51.3` (the 5.x release produced gibberish in
  our run) and the local Qwen2 encoder is loaded in float32 to avoid a bf16/float
  matmul mismatch with torch 2.7.
- Index-Translate-2B runs with transformers 5.6.2 (Qwen3.5 support); use the
  default prompt in `inference/llm/translate.py` for text translation.
- FireRedASR2-AED uses torch 2.7 and its own `fireredasr2` package; bf16 was used
  for the comparison.
- The streaming prototype needs audio.cpp built with the `confucius4_r2t2`
  family (`-DAUDIOCPP_MODELS=qwen3_asr,qwen3_tts,confucius4_r2t2`), Hy-MT2 on
  :8002, Qwen3-TTS on :8093, and Confucius4-R2T2 on :8094.  Use
  `./scripts/build_audiocpp.sh` (default includes `confucius4_r2t2`) instead of
  running cmake by hand.
- Paths in these scripts are now overridable: `SIMUL_PROJECT_ROOT` (default repo
  root), `SIMUL_RESEARCH_ROOT` (default `~/Audio/cascade-research`),
  `SIMUL_EVAL_DATA_ROOT` (default `<repo>/data/eval`).  Research weights/outputs
  are still external and not committed.  See [REPRODUCING.md](../../REPRODUCING.md)
  and [docs/deployment.md §9](../../docs/deployment.md).
