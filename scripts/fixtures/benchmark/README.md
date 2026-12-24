# Benchmark cases (recreated 2026-12-25)

The original `/tmp/bench/cases.json` and generated audio from 2026-12-21 were not
kept in the repo.  This fixture recreates the 5-case set for the current-default
re-test (`docs/benchmarks/audiocpp-fast-ctx2-2026-12-25.json`):

| Case | Audio source | Notes |
|---|---|---|
| `zh_human_to_en` | `~/Audio/samples/zh_test.mp3` | Same source as the historical human case; 0.8s trailing silence |
| `zh_tts_to_en` | `~/Audio/cascade-research/outputs/cosyvoice/lang_zh.wav` | Research TTS output; 0.8s silence |
| `en_tts_to_zh` | `~/Audio/cascade-research/outputs/cosyvoice/lang_en.wav` | Research TTS output; 0.8s silence |
| `fr_tts_to_zh` | `~/Audio/cascade-research/outputs/cosyvoice/lang_fr.wav` | Research TTS output; 0.8s silence |
| `ja_tts_to_en` | `~/Audio/cascade-research/outputs/cosyvoice/lang_ja.wav` | Trimmed to 3.2s so speech stays under the 5.5s serving cap; 0.8s silence |

All WAVs are 16 kHz mono s16le and contain a single speech segment (verified by
`benchmark_pipeline.py`'s VAD).  Only `zh_human_to_en` is directly comparable to
the historical numbers; the other four are similar-duration re-creations, so the
cross-case mean/P50/P90 are indicative rather than a strict A/B.

Run from the repo root (cascade profile, no token):

```bash
.venv/bin/python scripts/benchmark_pipeline.py \
  --cases scripts/fixtures/benchmark/cases.json \
  --rounds 3 --warmup 1 \
  --output docs/benchmarks/audiocpp-fast-ctx2-2026-12-25.json
```

Note: the benchmark sends one utterance per case, so MT context=2 only affects
the first segment without history; the VAD `fast` effect is visible in source /
first-audio latency.
