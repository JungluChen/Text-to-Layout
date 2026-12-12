# DSPy acceptance work — checklist entry 080

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the DSPy signature/evaluation
machinery only — no language model is run and no API key is used.**
The supported operation is a run of the pinned DSPy 3.5.0 isolated
install in which a typed `dspy.Signature` (input `description`;
outputs `component` and `frequency_ghz: float`) is driven through
`dspy.Predict` over DSPy's own canned-answer `DummyLM`, and
`dspy.Evaluate` scores four predeclared layout-DSL examples with an
exact-match metric. The repository independently re-judges the
retained predictions against the hand-predeclared table, recomputes
the Evaluate score, and recomputes the exact mean parsed frequency.
This plugs the programmatic LLM-pipeline surface (typed signatures
plus metric-driven evaluation, the substrate DSPy optimizers compile
against) into the repository's interchange flow: a future LLM-facing
front end could express layout extraction as a DSPy signature and
optimize it against a metric, but nothing here calls a model, and
the repository's deterministic product path stays LLM-free.

## Pinned source and scope

Upstream is `stanfordnlp/dspy` — DSPy, a framework for programming
language-model pipelines as typed signatures/modules and optimizing
them against metrics. It is a PyPI package installed with pip from
the pinned wheel; the install pins the release, not `main`.

- Canonical upstream: `https://github.com/stanfordnlp/dspy`
- Default branch: `main`; pinned release `3.5.0`, tag `3.5.0`
  (annotated tag object `c1c498fae08a331fd2057c1d68869d7ca2f94056`
  dereferencing to commit
  `4e9db7a83e71e4c36315a2402ae7ffd0c6493404`, verified 2026-12-12
  via GitHub API). `main` HEAD at review time is
  `3e030d7e2f8d385a94226b0b34db4ffbf2e1cef6`, so there is a
  pin-vs-latest gap; the install pins the release, not `main`.
  3.5.0 is the latest PyPI release at review time.
- Version: `3.5.0`. The pinned install artifact is the PyPI wheel
  `dspy-3.5.0-py3-none-any.whl` (1,188,661 bytes, sha256
  `4e7b7eb62058b614f8debcbd907aa4252b539fccd555b077068b050141ab6fdd`,
  downloaded and hash-verified against the PyPI record before
  install). The sdist `dspy-3.5.0.tar.gz` (1,070,847 bytes, sha256
  `1ffb057e45ea5e0e16217680fd48794164c7eac6119bb9b1bc9a122c1d658036`)
  is the registry/lock source archive. The distribution and module
  are both `dspy`. The wheel is pure Python (`py3-none-any`); the
  install recipe selects Python 3.12 when present and validates the
  interpreter against `requires_python` (>=3.10,<3.16) before
  creating the venv.
- License: **MIT** (GitHub license field `MIT`, PyPI `license`
  field carrying the MIT text with copyright Stanford Future Data
  Systems, and the `LICENSE` file at the repo root). No DSPy code
  is vendored; repository code never imports `dspy` (a test
  enforces this); the tool is invoked only as an external process
  with file exchange and is attributed in
  `external_tools/registry.toml`, the generated
  `THIRD_PARTY_NOTICES.md`,
  `docs/integrations/plugins/080-dspy.json`, and this file.
- Install: isolated venv under `$HOME/.cache/textlayout-dspy`
  (manifest `docs/integrations/plugins/080-dspy.json`), with
  `TMPDIR`/`PIP_CACHE_DIR` on disk inside the prefix. Resolved core
  dependencies at install time include pydantic 2.14.4, gepa 0.1.4,
  jsonschema 4.26.0, cloudpickle 3.1.3, diskcache 5.6.3 and
  requests 2.34.2 (full freeze in the evidence install record).
  First install attempt succeeded.
- Probe registration: catalog id 80 probes module `dspy` plus the
  `dspy-smoke` launcher (env var `TEXTLAYOUT_DSPY`); doctor reports
  `MISSING` before install and `FOUND` after. No dspy console
  script is used as a probe; the launcher prints the installed
  version and never runs a workload.

## Probe case and independent anchors

Signature (fixed): input `description: str`; outputs
`component: str` and `frequency_ghz: float`. Four predeclared
examples — resonator/5.25 GHz, qubit/4.75 GHz, resonator/6.5 GHz,
qubit/5.0 GHz — each a one-sentence layout description. The
`DummyLM` canned answers carry the exact expected fields as
strings, so DSPy's prompt formatting and typed parsing (string to
`float`) are both exercised; `Evaluate` runs single-threaded so the
canned answers line up with the examples in order. Three
independent judgements must agree, with **0 mismatches**:

1. upstream `Evaluate` exact-match score from the driver run:
   exactly **100.0**;
2. the score recomputed in the adapter (and again in the evidence
   `dspy-verify.py`) from the retained predictions as
   `100 * exact_matches / 4`: exactly **100.0**;
3. the hand-predeclared case table in the adapter, against which
   every retained prediction is re-judged on both fields.

Numeric anchor: the parsed frequencies are 5.25, 4.75, 6.5, 5.0
GHz (exact binary fractions), so the mean is exactly **5.375
GHz**; measured mean 5.375 GHz, absolute error **0.0** (gate
1e-12 GHz). The mean is recomputed from the retained predictions,
never trusted from the run record. Every parsed frequency must
also have arrived as a Python `float` (typed-parse gate), and the
retained signature field lists must be exactly
`["description"]` / `["component", "frequency_ghz"]`.

Negative control: the same pipeline fed canned `antenna` / 9.0 GHz
answers for every example must score exactly **0.0** with **4
mismatches** (retained and recomputed), proving the metric and
parser do not rubber-stamp whatever the LM returns. The control
run must itself succeed (`return_code == 0`, `solver_success`) for
the control gate to pass. A repeat probe run reproduces the
retained prediction values byte-identically. Driver runtime
1.373 s (Evaluate 0.050 s), adapter runtime 1.601 s, peak child
RSS 62.85 MB.

One honest scope property is recorded rather than hidden: the
`DummyLM` answers are fixtures, so what is verified is DSPy's
signature formatting/parsing and evaluation machinery around
canned completions — not extraction quality, prompt quality, or
any model behaviour.

## Evidence

Retained under `docs/progress/evidence/2026-12-12-124302/`:
`dspy_run.json`, `dspy_predictions.json`, `dspy_control_run.json`,
`dspy_control_predictions.json`, `repeat-dspy_run.json`,
`repeat-dspy_predictions.json`, `dspy_smoke_input.json`,
`run_dspy_probe.py`, `dspy.stdout.txt` / `dspy.stderr.txt` (and
control logs), `dspy-install.json`, `dspy-platform-run.json`,
`dspy-reference-comparison.json`, and the stdlib-only
`dspy-verify.py` that regenerates the comparison. Platform:
Linux (Ubuntu 24.04, x86_64, Python 3.12.3) only; macOS/Windows
live execution is not claimed (CI runs the deterministic tests
there and the live test skips without the pinned install).

## Remaining scope (not exercised, not claimed)

- Any real language-model backend (OpenAI, Anthropic, Gemini,
  vLLM, SGLang, Ollama, ...) and any API-key use.
- Prompt/program optimization (BootstrapFewShot,
  BootstrapFewShotWithRandomSearch, MIPROv2, GEPA, COPRO, SIMBA)
  and compiled-program persistence.
- Retrieval (`dspy.Retrieve` / RM modules), agents and tools
  (ReAct, CodeAct), assertions/suggestions, and streaming.
- Signatures beyond the one fixed layout-extraction signature
  (multi-hop, chain-of-thought rationale fields, pydantic-typed
  outputs, images/audio).
- Metrics and devsets beyond the four predeclared examples with
  the exact-match metric; Evaluate threading, display, and
  CSV/JSON export.
- macOS/Windows live-probe execution and a CI job that installs
  DSPy from the manifest.
