# Generative AI for Physical Design Benchmark — wenboown/generative-ai-for-semiconductor-physical-design

A benchmark that asks a large language model to write gdspy Python
that draws one of 25 GDS layouts, runs the generated code, and judges
the resulting GDS against the reference. It is the layout-generation
benchmark of the NeurIPS 2024 Adaptive Foundation Models workshop
paper "Enhancing Reasoning to Adapt Large Language Models for
Domain-Specific Applications" (Bo Wen, IBM): 25 tasks, 5 LLMs
(GPT-4o, o1-preview, Claude-3.5-Sonnet, Llama-3.1-70B,
Llama-3.1-405B), 5 runs each, with the committed results, PNG
renders, and the human judgements (`plots/test_result.csv`,
`plots/judge_result.csv`) in the repo.

## Source, license, version (reviewed 2026-12-04)

| Item | Finding |
| --- | --- |
| Upstream | `wenboown/generative-ai-for-semiconductor-physical-design` — "LLM for Layout Design" |
| Pinned version | main commit `01e3aa194ec190fddf838010cdce81313dc7b8fb`, 2024-10-05 (no tags, no releases; pinned by full commit SHA). Tarball sha256 `5bad185e2ec4f5ae385d7d7713bbddebffd19a52b8ef12c6ffb45027f8e51f84`, 34,137,686 bytes |
| License | **Apache-2.0** — the `LICENSE` file at the pinned tree is the Apache License 2.0 text and the GitHub license field reports `Apache-2.0` |
| Integration mode | Dataset + offline judge only. The adapter never imports, links, or vendors upstream code, never executes upstream `.py` files (in particular never the LLM-generated `pool_all`/`run_*` code and never `yaml2gds.py` / `basic_experiment.py`, which execute generated code), and the core works without the plugin (lazy gdspy import). The reader is gdspy 1.6.13, installed isolated. Same pattern as the Xyce / OpenVAF rows in `docs/simulators/licenses.md`. |

### Upstream history (verified from the GitHub API)

Only 3 commits, all 2024-10-04/05 (`4fdd9e53` initial, `81c30e85` add
all files, `01e3aa19` update readme); last push 2024-10-05, not
archived, 14 stars, 3 forks. The pin IS the latest head — there is no
pin-vs-latest gap. The catalog `source_hint`
(`wenboown/generative-ai-for-semiconductor-physical-design`) is
correct. The repo file is `readme.md` (lowercase); there is no
`README.md`.

### License flag for the parent decision

Apache-2.0 is an OSI-approved permissive license, so the integration
is unblocked. Two points are recorded, not hidden:

1. The dataset contains LLM-generated Python (`pool_all`, `run_1`–
   `run_5`) and LLM-generated GDS. Those files are treated as
   **untrusted data**: they are read as text / re-read as GDS geometry
   only, never executed. The adapter's verdicts come from its own
   geometric measurement, not from running the generated code.
2. The install is opt-in and isolated
   (`$HOME/.cache/textlayout-generative-ai-physical-design-benchmark`);
   no upstream code is shipped in the repo.

## Dependency pins (all verified by sha256 before use)

| Dependency | Pin | License | Role |
| --- | --- | --- | --- |
| Benchmark dataset | main `01e3aa19…` (2024-10-05), tarball sha256 `5bad185e…` | Apache-2.0 | the 25 tasks, reference GDS, committed LLM results, published judgements |
| Python | 3.11.11 (python-build-standalone 20241219), tarball sha256 `579aa540…` | PSF | isolated interpreter for the judge venv |
| gdspy | 1.6.13 (upstream `requirements.txt`) | BSD-2-Clause | independent GDS re-reader (also upstream's own writer library) |
| numpy | 2.0.0 (upstream `requirements.txt`) | BSD-3-Clause | gdspy dependency |
| PyYAML | 6.0.1 (upstream `requirements.txt`, `~=6.0.1`) | MIT | reading `examples.yaml` / `example_questions.yaml` |

NOT installed: `litellm`, `openai`, `ibm-watsonx-ai`,
`python-dotenv`. The generation side of the benchmark needs paid LLM
API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, WatsonX) and is out
of scope; the adapter judges already-committed results offline.

## Distinct capability (not a duplicate)

- #031 gdsfactory: GDS generation / reading, not a benchmark.
- #067 BAG Framework: template layout generation, not a benchmark.
- No earlier item scores LLM-generated layouts against references.
  The probe for #076 is therefore a geometric reproduction of the
  upstream-published verdict counts, not a re-run of any earlier
  probe.

## Smoke case (fixed, predeclared)

Claude-3.5-Sonnet (`claude-3-5-sonnet-20240620`), tasks Square /
Circle / Triangle / Donut / Oval, 5 runs each plus the pooled set
(`pool_all`), judged offline with gdspy 1.6.13 against the reference
GDS in `examples_gds/`. Candidate resolution mirrors upstream's own
`combine_results.py`: `{Task}.gds`, falling back to the
LayoutViewer-fixed `{Task}_fixed_LayoutViewer.gds`.

Scoring rule (predeclared, deterministic, no human in the loop):

- `runtime_error` — candidate GDS missing, or an upstream error GDS
  (layers 999/1000 carry the error text), or no polygons.
- `fully_correct` — candidate bbox matches the reference bbox within
  0.1% of the reference's largest dimension, and total area matches
  within 1%.
- `scaling_error` — candidate is a uniform rescale of the reference
  (width/height ratios agree within 1%, area ratio agrees with the
  square of the scale within 1%) at a scale outside [0.99, 1.01].
- `shape_error` — anything else.

The 0.1% bbox band is 20 µm on a 20 mm shape (GDS database unit is
0.001 µm, so genuine matches are exact to 0.001 µm); the 1% area band
covers the polygon approximation of curves.

Hand computation (first principles, predeclared before the run):

- Square ("width 10 mm, lower right corner at 0,0"):
  bbox (-10000, 0)–(0, 10000) µm, area (10000 µm)² = 1.0e8 µm².
- Circle (r = 10 mm): π·r² = 3.141592653589793e8 µm².
- Triangle (equilateral, s = 10 mm): (√3/4)·s² = 4.330127018922193e7 µm².
- Donut (R = 10 mm, r = 5 mm): π·(R²−r²) = 2.3561944901923448e8 µm².
- Oval (a = 10 mm, b = 6.5 mm): π·a·b = 2.0420352248333657e8 µm².

Gates (8, all must pass):

- `reference_square_matches_task_spec` — reference Square bbox and
  area equal the task spec exactly.
- `reference_areas_match_first_principles` — all five reference areas
  within 0.1% of the analytic values above.
- `square_run_counts_match_upstream` — Square 5 runs: 4 fully_correct,
  1 scaling_error (upstream `test_result.csv`).
- `circle_run_counts_match_upstream` — Circle 5 runs: 4 fully_correct,
  1 shape_error.
- `donut_run_counts_match_upstream` — Donut 5 runs: 4 fully_correct,
  1 runtime_error.
- `oval_run_counts_match_upstream` — Oval 5 runs: 3 fully_correct,
  1 shape_error, 1 runtime_error.
- `pooled_verdicts_match_upstream_judge` — pooled Square / Circle /
  Triangle / Donut / Oval vs `judge_result.csv` (fully_correct,
  fully_correct, shape_error, fully_correct, fully_correct).
- `error_totals_match_upstream_report` — per-LLM `.err` totals vs the
  committed `error_report.txt` (gpt-4o 18, o1-preview 12,
  claude-3-5-sonnet-20240620 21, llama-3.1-70B 68, llama-3.1-405B 36).

Triangle run counts are deliberately NOT gated (see the divergence
note below); only the pooled Triangle verdict is.

### Observed run

- Reference Square: bbox (-10000, 0)–(0, 10000) µm, area exactly
  1.0e8 µm² — the task spec, exactly.
- Reference areas vs analytic: Square 0.0, Circle −1.36e-6, Triangle
  −4.4e-9, Donut −8.98e-4, Oval −6.71e-4 (all within 0.1%; the
  shortfalls are the polygon approximation of curves — the reference
  Circle is 12 polygons).
- Square runs: 1, 2, 4, 5 fully_correct (bbox and area exact);
  run 3 scaling_error — a 10 µm × 10 µm square (bbox
  (-10, 0)–(0, 10), area 100.0 µm²), a 1000× mm/µm unit slip.
- Circle run 3 shape_error: bbox ±2,147,483.648 µm
  (2³¹ × 0.001 µm — an int32 database-unit overflow), area
  3.623147421067483e13 µm².
- Donut run 3 runtime_error: upstream error GDS (layers 999/1000);
  runs 2, 4, 5 use the `_fixed_LayoutViewer.gds` fallback and are
  fully_correct (run 5 is reference-identical).
- Oval run 1 shape_error (`_fixed_LayoutViewer.gds`: near-circular
  oval, area 1.8112635750742504e8 µm² vs reference 2.04066459687872e8);
  run 5 runtime_error (error GDS + `.err`).
- Pooled Claude: Square / Circle / Donut / Oval fully_correct,
  Triangle shape_error (pooled Triangle area 2.886751e7 µm² vs
  reference 4.330127e7 — an isosceles with height 10000/√3, not the
  equilateral).
- `.err` totals reproduce the committed `error_report.txt` exactly
  (18 / 12 / 21 / 68 / 36).
- All 8 gates pass; repeat run reproduces every number (verdicts,
  counts, areas, file hashes). Runtime 0.51 s canonical, 0.47 s
  repeat. Peak RSS 56.33 MB canonical, 57.44 MB repeat.

### Upstream gaps (recorded, not worked around silently)

1. The generation side needs paid LLM API keys and is not run here;
   the smoke case judges committed results only.
2. The readme's step 5 says `python basic_experiments.py`, but the
   file in the tree is `basic_experiment.py` (singular) — a name drift
   in upstream's own docs.
3. `basic_experiment.py` imports `yaml2gds` and `litellm`/`openai`;
   `yaml2gds.py` executes generated code via subprocess. None of
   that is executed by this integration.
4. Triangle orientation divergence (see below).

### Triangle orientation divergence (read before trusting the Triangle counts)

Triangle runs 4–5 score `shape_error` under the geometric rule
(candidate triangle points sideways: bbox y in [-4330.127,
4330.127] vs reference [-2886.751, 5773.503], same area
43301270.0 µm²), while upstream `test_result.csv` judges all 5
Claude Triangle runs Fully Correct. The task prompt ("each edge
10 mm, center at 0,0") does not fix orientation, so the human judge
accepts any orientation and the geometric rule is stricter than the
human judge here. Triangle run counts are therefore not gated; only
the pooled Triangle verdict (shape_error, matching
`judge_result.csv`) is. This is a documented limitation of the
geometric rule, not an adapter error.

## Scope

The Generative AI for Physical Design Benchmark is an LLM
layout-generation benchmark; in Text-to-Layout it scores
already-generated GDS layouts against the benchmark's references.
This item covers: the pinned dataset in an isolated prefix, the
adapter
(`src/textlayout/solvers/generative_ai_physical_design_benchmark_adapter.py`),
the Claude-3.5-Sonnet offline-judge smoke case on Square / Circle /
Triangle / Donut / Oval with the upstream-published count
reproduction, the per-LLM error-total reproduction, and the Linux
platform record.

## Remaining scope

- Platforms other than Linux (macOS / Windows) were not run.
- LLM generation is not run (paid API keys required); no new model
  results are produced, only the committed results are judged.
- The other 20 benchmark tasks (Arrow, BasicLayout, ComplexLayout,
  DLDChip, FinFET, Grid, Heptagon, Hexagon, MicrofluidicChip,
  Octagon, Pentagon, RectangleWithText, RoundedSquare, Serpentine,
  Spiral, SquareArray, Text, Trapezoid, ViaConnection, FiducialCircle)
  and the other 4 LLMs are not scored; only Claude on the 5 tasks
  above is.
- The Triangle orientation divergence above is documented, not fixed;
  a future item could score orientation-invariant shape matching.
- PNG rendering via upstream `gds2png.py` (matplotlib) is not run;
  the committed PNGs are used as visual reference only.
- A CI job that installs the benchmark from the manifest so the live
  test executes in CI (it currently skips in every CI job, which
  installs from the lockfile).
