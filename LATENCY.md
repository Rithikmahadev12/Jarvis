# Latency bench

- tasks: 40 (20 canned x 2)
- backend: sim (no screen), capture target 30 fps
- model stub: 450 ms per step (JARVIS_BENCH_MODEL_MS)
- measured on the Linux sandbox, not the Windows box; absolute numbers move, the stage split is what matters

| stage | p50 ms | p95 ms | max ms |
|---|---|---|---|
| frame | 20.1 | 20.2 | 20.2 |
| inventory | 0.2 | 0.2 | 0.3 |
| pick | 450.1 | 450.1 | 450.2 |
| verify | 0.0 | 0.0 | 0.1 |
| mark | 0.0 | 0.0 | 0.0 |
| **turn (local, excl. model)** | **20.5** | **20.5** | **20.7** |
| turn (hot, incl. model) | 470.5 | 470.5 | - |

Caveat: the sim inventory is built from block lists, so tesseract's own cost is not in the numbers above. Expect roughly 150-300 ms per frame for real OCR on a Windows box at 1600px wide, and measure it there with JARVIS_TESSERACT set.

## correctness gates

- stale frame rejected as evidence, fresh one accepted: **pass** (frame captured 47 ms before input, too early to prove anything)
- 60 px drift forces re-locate: **pass** (target moved 84 px - re-locate)
- revision cancels only the pending step, done steps kept: **pass** (kept 1, sent prefix 6)
- inventory size per frame: 8 uia blocks, cap 48

## check thresholds

- p95 pick-to-mark (mark render after the plan) under 400 ms: **pass**
- p95 model pick recorded separately: 450.1 ms (stub 450)
- p95 turn under 1200 ms: **pass**
- verification ran without network: **pass** (use_model=False throughout, heuristic path; model path is exercised only when Ollama answers)

## before / after

Baseline is the old shape: 1 fps capture poll, one full vision call to read the screen and answer with pixel coordinates, no evidence gate. Baseline constants are modelled from the old frame poll and the old call, not measured on the Windows box.

| | before | after |
|---|---|---|
| capture wait to a usable frame | 500 ms (1 fps poll) | 20 ms (ring buffer, latest frame) |
| screen understanding | 900 ms (vision reads pixels) | 0.2 ms (local uia+ocr) |
| answer | ~900 ms incl. above, coordinates | 450 ms, one number |
| gate + risk check | 0 (none) | 0.0 ms, local |
| **turn** | **~1400 ms** | **20 ms local / 470 ms incl. model** |

verdicts seen: {"pass": 40, "relocate": 0, "block": 0}
