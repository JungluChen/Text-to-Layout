# Optuna acceptance work — checklist entry 074

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the fixed-seed TPE probe only.**
The supported operation is a run of the pinned Optuna 5.1.0
with a fixed-seed TPE study (20 trials, seed 42) tuning the
transmon Josephson energy `EJ` in [10, 30] GHz to minimize
`|f01 - 6.0 GHz|` under the repo's analytic transmon model
`f01 = sqrt(8*EJ*EC) - EC` with `EC = 0.25 GHz`
(`src/textlayout/quantum/theory.py`, `squid_flux_modulation`;
Koch et al., Phys. Rev. A 76, 042319 (2007)). The analytic
optimum is `EJ* = (6.0 + 0.25)^2 / (8 * 0.25) = 19.53125 GHz`
(`EJ/EC = 78.125 >> 1`, so the perturbative formula applies),
and the study's best trial is judged against it: every recorded
trial `f01` and objective is recomputed from its recorded `EJ`
with the analytic formula, and the best trial must be the argmin
of the recorded objectives. No other sampler, no pruner, no
multi-objective study, no RDB storage, no distributed
optimization, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `optuna/optuna` — the catalog
`source_hint` for this item is `optuna/optuna`, confirmed
against the upstream: Optuna is the hyperparameter-optimization
framework, an independent upstream project in its own right.
It is the optimizer for layout and device parameters in this
pipeline (pillar 8: AI Placement, Spatial Routing & Design
Automation): the adapter drives Optuna itself — a
`TPESampler(seed=42)` study minimizing `|f01 - 6.0 GHz|` over
`EJ`. Optuna's own documentation lists hyperparameter
optimization as its core capability; this probe exercises one
fixed-seed study, one independent re-read of the recorded
trials, and the comparison against the analytic optimum.

- Canonical upstream: `https://github.com/optuna/optuna`
- Version: `5.1.0` (GitHub tag `v5.1.0`, released 2026-11-16;
  the tag points directly at commit
  `aee308aaee8ef65e32143158d1acdddaa85ff950`). 5.1.0 is the
  latest release at review time (PyPI latest, 2026-12-07; the
  releases list shows no newer `optuna` release, so there is no
  pin-vs-latest gap). PyPI wheel
  `optuna-5.1.0-py3-none-any.whl` (442,816 bytes), SHA-256
  `aba6a73d32e4ccf58c00ea70a60bf5bcece6b34defb024474dddd0962dc070b1`
  — verified before install against the PyPI JSON API record.
  Optuna publishes a universal wheel, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `optuna-5.1.0.tar.gz` (512,428 bytes), SHA-256
  `6a4eed79680fdb4f0a70e9a9a59530ae8e9e976db1362e4660de1fdd89434e67`,
  is recorded for completeness. The installed package reports
  its version as `5.1.0` through its own `__version__`
  attribute, cross-checked against distribution metadata
  belonging to the same installation. The wheel install
  resolves NumPy 2.5.5, the latest release at install time;
  the full freeze is recorded in
  `docs/progress/evidence/2026-12-07-115923/optuna-install.json`.
  Optuna requires Python `>=3.10`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** — the repository's `LICENSE` file is the MIT
  License (Copyright (c) 2018 Preferred Networks, Inc.), verified
  against the `LICENSE` file itself on 2026-12-07 via the GitHub
  license API (`spdx_id: MIT`); the PyPI record carries no
  `license_expression`. MIT is a permissive license.
  Compatibility verdict for **this integration pattern only**:
  the repository ships no Optuna code; the adapter imports the
  user-installed isolated package lazily, and the manifest
  installs that package from the pinned PyPI wheel for local
  use only. No Optuna code is vendored anywhere.

## Isolated install

The pinned wheel, hash-verified, was installed into an
isolated Python 3.12 venv (`$HOME/.cache/textlayout-optuna`;
NumPy 2.5.5 resolved by pip). The install transcript is
`docs/progress/evidence/2026-12-07-115923/optuna-build.log`
and the freeze is
`docs/progress/evidence/2026-12-07-115923/optuna-install.json`.
`textlayout doctor` reports the probe `MISSING` before the
install and `FOUND` (optuna 5.1.0, with path and version)
after it; the probe spec is `src/textlayout/integrations
/inventory.py` `_spec(74, modules=("optuna",))`, already
present before this item and unchanged by it.

## Execution and comparison

The adapter (`src/textlayout/solvers/optuna_adapter.py`)
runs the fixed-seed TPE study twice (20 trials, seed 42) and
records the trials (`optuna_run.json`, 4,756 bytes, sha256
`0ce9c17a07552c0dd76eb084d116c934e1571e7f470106fbd2e4f3e6369eff54`):
best trial 14, `EJ = 19.41571749450545 GHz`,
`f01 = 5.981487381758138 GHz`, objective
`|f01 - 6.0| = 0.018512618241861567 GHz` — `|EJ - EJ*| =
0.1155325054945493 GHz` (gate 0.25 GHz) and `|f01 - 6.0| =
0.018512618241861567 GHz` (gate 0.05 GHz). All 7 gates pass.
The adapter supports exactly one smoke case: prepared inputs
that change EC, the target, the search range, the seed, the
trial count, or the sampler are rejected before execution, and
run records claiming other values are rejected by the strict
assessment, so the objective the study optimizes can never
diverge from the objective the record ranks trials by (Codex
P2 finding on PR #126, addressed in the follow-up commit).
The repeat study reproduces the trial payload byte-for-byte
(identical payload sha256
`bd6cdf9995977a21b8d77eea99d224686859207e514aab8b8706b6531e8217cf`),
and the repeat whole-adapter run reproduces `optuna_run.json`
byte-for-byte (identical file sha256). Runtime 4.956 s
canonical, peak RSS 120.25 MB. The reference comparison
(`docs/progress/evidence/2026-12-07-115923/
optuna-reference-comparison.json`) is regenerated by the
committed `optuna-verify.py`, which re-reads the retained run
record, recomputes every trial `f01` and objective from the
recorded `EJ` values, and re-judges the record against the
gates. Seven tampered-run negative controls (wrong schema,
wrong best EJ, wrong trial count, short repeat sha, wrong
repeat sha, missing field, truncated JSON) are all rejected by
the strict run-record assessment; the record's own
`all_gates_pass` flag is never trusted — the gates are
recomputed. Evidence:
`docs/progress/evidence/2026-12-07-115923/` (`optuna_run.json`,
`optuna_smoke_input.json`, `repeat-optuna_run.json`,
`optuna-install.json`, `optuna-platform-run.json`,
`optuna-reference-comparison.json`,
`optuna-negative-controls.json`, `optuna-verify.py`,
`optuna-probe.py`, `optuna-build.log`).

## Remaining scope

- Other samplers (random, grid, NSGA-II, QMCS) and pruners
  (median, Hyperband, successive halving).
- Multi-objective studies and constrained optimization.
- RDB storage, study persistence, and distributed optimization.
- Tuning layout parameters other than the one transmon `EJ`
  (spacing, coupling length, grid density).
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there -- the live tests skip in CI on
  every platform because the test job runs `uv sync --dev`
  with no optional extras, so the pinned optuna is absent;
  live execution evidence covers Linux only (isolated venv).
- A CI job that installs optuna from the manifest (the live
  tests skip in CI because the test job installs no extras).
