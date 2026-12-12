# Outlines acceptance work — checklist entry 079

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the Outlines JSON-schema constraint
machinery only — no language model is run and no API key is used.**
The supported operation is a run of the pinned Outlines 1.3.3
isolated install in which the real upstream
`outlines.types.JsonSchema` constraint and the `outlines_core`
finite-state guide judge a fixed layout-DSL fragment schema
(`component` ∈ {`resonator`, `qubit`}, `frequency_ghz` a JSON
number, no extra fields) against ten predeclared candidate strings,
and the repository independently recomputes every verdict (stdlib
`re` over the retained schema-compiled regex, a hand-written schema
check, and the exact mean accepted frequency). This plugs the
structured-generation constraint surface into the repository's
interchange flow: a future LLM-facing front end could constrain
model output to legal layout-DSL JSON, but nothing here calls a
model, and the repository's deterministic product path stays
LLM-free.

## Pinned source and scope

Upstream is `dottxt-ai/outlines` — Outlines, a library for
structured text generation (JSON schema, regex, grammar, and choice
constraints over many model backends). It is a PyPI package
installed with pip from the pinned wheel; the install pins the
release, not `main`.

- Canonical upstream: `https://github.com/dottxt-ai/outlines`
- Default branch: `main`; pinned release `1.3.3`, tag `1.3.3`, tag
  commit `3d251f8d758a01cfee4ddc99646886845dbd8c6d` (verified
  2026-12-12 via GitHub API). `main` HEAD at review time is
  `38a453c85ec108ab2e4e90c0323b94bebc386f06`, so there is a
  pin-vs-latest gap; the install pins the release, not `main`.
  1.3.3 is the latest PyPI release at review time.
- Version: `1.3.3`. The pinned install artifact is the PyPI wheel
  `outlines-1.3.3-py3-none-any.whl` (114,733 bytes, sha256
  `0e185dd5a0cfeb62e0268018972d3c22bb9b7d43db3dc1f39f3b754175a82c54`,
  downloaded and hash-verified against the PyPI record before
  install). The sdist `outlines-1.3.3.tar.gz` (2,898,295 bytes,
  sha256
  `5dcd1b9d261ced1337042d6b1fd2bb4e706a09a0121957bcd9eb331d1ea6940c`)
  is the registry/lock source archive. The distribution and module
  are both `outlines`. The wheel is pure Python (`py3-none-any`);
  the install recipe selects Python 3.12 when present and validates
  the interpreter against `requires_python` (>=3.10,<3.14) before
  creating the venv.
- License: **Apache-2.0** (GitHub license field `Apache-2.0`, PyPI
  `license` field `Apache-2.0`, and the `LICENSE` file at the repo
  root). No Outlines code is vendored; repository code never
  imports `outlines` (a test enforces this); the tool is invoked
  only as an external process with file exchange and is attributed
  in `external_tools/registry.toml`, the generated
  `THIRD_PARTY_NOTICES.md`,
  `docs/integrations/plugins/079-outlines.json`, and this file.
- Install: isolated venv under `$HOME/.cache/textlayout-outlines`
  (manifest `docs/integrations/plugins/079-outlines.json`), with
  `TMPDIR`/`PIP_CACHE_DIR` on disk inside the prefix. Resolved core
  dependencies at install time: outlines_core 0.2.14, pydantic
  2.14.4, jsonschema 4.26.0, genson 1.4.0, cloudpickle 3.1.3,
  diskcache 5.6.3, pillow 13.0.0, jinja2 3.1.6 (full freeze in the
  evidence install record). First install attempt succeeded.
- Probe registration: catalog id 79 probes module `outlines` plus
  the `outlines-smoke` launcher (env var `TEXTLAYOUT_OUTLINES`);
  doctor reports `MISSING` before install and `FOUND` after. No
  outlines console script is used as a probe; the launcher prints
  the installed version and never runs a workload.

## Probe case and independent anchors

Schema (fixed): object with required `component` (enum
`resonator`/`qubit`) and `frequency_ghz` (number),
`additionalProperties: false`.

Ten predeclared candidates — four accepted
(`{"component": "resonator", "frequency_ghz": 5.5}`, a compact
qubit/4.25 form, a spaced resonator/6.0 form, and an exponent
qubit/`5e+0` form) and six rejected (wrong enum `antenna`, missing
field, extra field, string frequency, trailing comma, and
reordered keys). Three independent judgements must agree with the
hand-predeclared table, with **0 mismatches** each:

1. upstream `JsonSchema.matches()` verdicts from the driver run;
2. stdlib `re.fullmatch` over the retained regex that
   `outlines_core.json_schema.build_regex_from_schema` compiled;
3. a hand-written stdlib JSON/schema validation in the adapter
   (and again in the evidence `outlines-verify.py`).

Numeric anchor: the accepted frequencies are 5.5, 4.25, 6.0, 5.0
GHz (exact binary fractions), so the mean is exactly **5.1875
GHz**; measured mean 5.1875 GHz, absolute error **0.0** (gate
1e-12 GHz). The mean is recomputed from the retained candidate
texts, never trusted from the run record.

FSM anchor: the `outlines_core` `Index`/`Guide` pair (64
transitions) over a single-character printable-ASCII vocabulary
(EOS id 0) is walked token by token. The valid string finishes in
a final state with no allowed continuation characters. The
`antenna` control is blocked at **index 15** — hand-derived: the
enum value starts there and only `q` (qubit) or `r` (resonator)
may follow — with allowed set exactly {`q`, `r`}, and never
finishes. The control run must itself succeed
(`return_code == 0`, `solver_success`) for the control gate to
pass. A repeat probe run reproduces the retained constraint values
byte-identically.

Two constraint properties are recorded honestly rather than
hidden: the schema-compiled regex enforces the schema's property
order, so the reordered-keys candidate is schema-valid JSON yet
regex-rejected (constrained decoding emits fields in schema
order); and the number pattern requires an explicit exponent sign
(`5e+0` accepted, `5e0` rejected). Neither is claimed to be full
JSON-Schema equivalence.

## Evidence

Retained under `docs/progress/evidence/2026-12-12-041134/`:
`outlines_run.json`, `outlines_constraint.json`,
`outlines_control_run.json`, `outlines_control_constraint.json`,
`repeat-outlines_run.json`, `repeat-outlines_constraint.json`,
`outlines_smoke_input.json`, `run_outlines_probe.py`,
`outlines.stdout.txt` / `outlines.stderr.txt` (and control logs),
`outlines-install.json`, `outlines-platform-run.json`,
`outlines-reference-comparison.json`, and the stdlib-only
`outlines-verify.py` that regenerates the comparison. Platform:
Linux (Ubuntu 24.04, x86_64, Python 3.12.3) only; macOS/Windows
live execution is not claimed (CI runs the deterministic tests
there and the live test skips without the pinned install).

## Remaining scope (not exercised, not claimed)

- Any language-model backend (OpenAI, Anthropic, Gemini, Mistral,
  vLLM, SGLang, TGI, Transformers, llama.cpp, MLX, Ollama, LM
  Studio, Dottxt) and any API-key use.
- Actual constrained generation from a model, token healing, and
  generation quality.
- CFG/grammar constraints, `Choice` and `Regex` output types,
  multimodal inputs, and the Application API.
- Schemas beyond the one fixed fragment (nested objects, arrays,
  `$ref`, `anyOf`/`oneOf`, string formats).
- Real tokenizer vocabularies (the probe vocabulary is
  single-character printable ASCII).
- Response caching behaviour.
- macOS/Windows live-probe execution and a CI job that installs
  Outlines from the manifest.
