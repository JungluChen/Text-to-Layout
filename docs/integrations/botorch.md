# BoTorch acceptance work — checklist entry 075

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for BoTorch fixed-hyperparameter GP
posterior + ExpectedImprovement evaluation and independent
closed-form readback only.** The supported operation is a run of the
pinned BoTorch 0.18.1 isolated install in which a real upstream
`SingleTaskGP` (constant mean 0.1, RBF lengthscale 0.35, outputscale
1.3, Gaussian noise 1e-4, float64, no input/outcome transforms) on
`y = sin(2 pi x)` sampled at `x = (0, 0.2, 0.4, 0.6, 0.8)` is
evaluated through `model.posterior` and `ExpectedImprovement` at
`x = (0.1, 0.3, 0.5, 0.7, 0.9)`; the repository's own stdlib reader
compares every retained mean/variance/EI value against the
closed-form GP regression equations. Hyperparameters are fixed, not
fitted, so the closed form is exact. No marginal-likelihood fitting,
acquisition optimization, batch/multi-objective/constrained
acquisition, or full-toolkit claim is covered. This plugs
surrogate-based search over expensive simulations (the EM-sweep
use case) into the repository's interchange flow with a
first-principles anchor.

## Pinned source and scope

Upstream is `meta-pytorch/botorch` — BoTorch, Bayesian optimization
in PyTorch. PyPI package, pinned release (not `main`).

- Canonical upstream: `https://github.com/meta-pytorch/botorch`
- Default branch: `main`; pinned release `0.18.1` (published
  2026-06-08), tag `v0.18.1`, tag commit
  `cd0249c60b2a81af0d91b5e7d462ef6f574fceec` (verified 2026-12-12 via
  GitHub API). `main` HEAD at review time is
  `4e860b7adf9ec60a4a996b6c045c60b5379872f1`; pin-vs-latest gap noted.
- Pinned artifact: PyPI wheel `botorch-0.18.1-py3-none-any.whl`
  (5,960,420 bytes, sha256
  `fa1cd4483fbc21087dcc40088b6031661e46ce5fe9d0b47a56ebcd578c260f33`,
  downloaded `--no-deps` and hash-verified before install).
  `requires_python >=3.11`. CPU-only torch 2.15.0+cpu is installed
  first from the PyTorch CPU index; the default PyPI torch wheel
  would pull CUDA dependencies, and a plain `pip download botorch`
  would too — hence `--no-deps` for the pinned wheel.
- License: **MIT** (GitHub license field; copyright Meta Platforms,
  Inc. per package metadata). No upstream code vendored; repository
  code never imports `botorch`; attributed here, in
  `external_tools/registry.toml` (and generated
  `THIRD_PARTY_NOTICES.md`), and
  `docs/integrations/plugins/075-botorch.json`.
- Resolved: torch 2.15.0+cpu, gpytorch 1.15.2, linear_operator
  0.6.1, numpy 2.5.5, scipy 1.18.1, scikit-learn 1.10.0 (plus
  botorch 0.18.1; pip 26.3.1). Isolated install per the manifest
  (venv `$HOME/.cache/textlayout-botorch`, `botorch-smoke` launcher,
  disk-backed TMPDIR/PIP_CACHE_DIR).

## Relation to the repository's existing surfaces

- `inventory.py` probe spec id 75 was module-only
  (`modules=("botorch",)`); corrected here with
  `executables=("botorch-smoke",)`, `env_var="TEXTLAYOUT_BOTORCH"`,
  and a pin/license note.
- The closed-form GP truth is new stdlib-only code for this probe;
  no prior item provides Bayesian optimization.

## Probe

Measured on Linux (Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3),
return code 0, driver runtime 38.195 s:
posterior mean at x=0.3 is 0.9571922852268194, variance
0.0001462177977060719, EI 0.008499964329573107 (best_f 0.9510565162951535).
Max abs error over all 16 retained values vs closed-form GP
regression is 1.4762496780562628e-14 (1e-9 gate). The
offset-target control (+0.5 on every training target) matches its
analytic truth to 1.53e-14 and differs from the probe by
0.5014230076508018, so it is detected. Repeat run reproduces the
values exactly. Evidence in `docs/progress/evidence/2026-12-12-040509/`.
macOS/Windows not run.

## Upstream facts found while building the case

1. `SingleTaskGP` standardizes outcomes and normalizes inputs by
   default; both transforms must be disabled
   (`input_transform=None, outcome_transform=None`) for the raw
   closed-form GP equations to be the exact anchor.
2. Fixed hyperparameters need constraint-free kernel/likelihood
   construction (`lengthscale_constraint=None`,
   `noise_constraint=None`) before assigning exact values.
3. BoTorch's posterior variance is the latent-function variance
   (no likelihood-noise term), matching
   `k(x,x) - k^T (K + noise I)^-1 k`.
4. Importing torch emits a `torch.jit.script` FutureWarning on
   stderr in this version; it is not an error.

## Remaining scope

- Hyperparameter fitting by marginal likelihood (`fit_gpytorch_mll`).
- Acquisition optimization (`optimize_acqf`) and batch/qEI.
- Multi-objective, constrained, and fully-Bayesian (SAASBO) models.
- Multi-dimensional and mixed input spaces.
- macOS and Windows adapter execution.
