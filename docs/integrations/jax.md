# JAX acceptance work — checklist entry 077

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for JAX CPU float64 autodiff and independent
analytic readback only.** The supported operation is a run of the pinned
JAX 0.12.1 isolated install in which the real upstream
`jax.value_and_grad`, `jax.jacfwd`, `jax.vmap` and `jax.jit` evaluate
the fixed analytic field `f(x) = sum(a_i x_i^2) + b sin(c . x)` with
`a=(1.5,0.75,2.25)`, `b=0.6`, `c=(0.4,-1.1,0.9)` at `x=(0.7,-1.2,2.0)`
and the residual map `r(x) = (x0^2-x1, sin(x1)+x2^2, x0 x2-1)`, with
`jax_enable_x64` on CPU; the repository's own stdlib reader reads the
17 retained values back and compares every one against the closed-form
derivatives recomputed with `math` only. No GPU/TPU, sharding,
higher-order/custom derivatives, ODE/PDE solve, layout optimization,
or full-toolkit claim is covered. This item plugs differentiable
geometry-parameter evaluation into the repository's interchange flow:
gradient-based tuning of layout parameters needs exactly this
value/gradient/Jacobian surface, verified against first principles.

## Pinned source and scope

Upstream is `jax-ml/jax` — JAX, composable function transformations
(autodiff, JIT compilation, vectorization) for numerical computing. It
is a PyPI package installed with pip from the pinned wheel; the install
pins the release, not `main`.

- Canonical upstream: `https://github.com/jax-ml/jax`
- Default branch: `main`; pinned release `0.12.1` (published
  2026-11-18), tag `jax-v0.12.1`, tag commit
  `f89b64d60e936e8612f15d8d5dd0c0003d5007fb` (verified 2026-12-12 via
  GitHub API). `main` HEAD at review time is
  `907b63dcc5171b2d2c88ea857a337794878d137a`, so there is a
  pin-vs-latest gap; the install pins the release, not `main`.
- Version: `0.12.1` (latest release at review time). The pinned
  install artifact is the PyPI wheel `jax-0.12.1-py3-none-any.whl`
  (3,660,228 bytes, sha256
  `617d896256e0e3781f5e6b0e5bcdbe49b038d63f69d37dd8de1edf0f1c9f0573`,
  downloaded and hash-verified against the PyPI record before
  install). The PyPI distribution and importable module are both
  `jax`. `requires_python` is `>=3.12`; the install recipe selects
  Python 3.12 explicitly and validates it before creating the venv.
  The native backend is `jaxlib` 0.12.1 (cp312 manylinux_2_27 x86_64
  CPU wheel, 83,359,059 bytes).
- License: **Apache-2.0** (GitHub license field and PyPI `license`
  field). No upstream code is vendored; repository code never imports
  `jax` (the adapter's `_driver_source` string is the only place the
  import appears, and it runs under the isolated venv python); nothing
  is redistributed; attributed here, in `external_tools/registry.toml`
  (and the generated `THIRD_PARTY_NOTICES.md`), and in
  `docs/integrations/plugins/077-jax.json`. Copyright holder recorded
  in the registry: JAX team (package metadata author).
- Resolved by pip for the pinned install: jaxlib 0.12.1, numpy 2.5.5,
  scipy 1.18.1, ml_dtypes 0.7.0, opt_einsum 3.4.0 (plus `jax` 0.12.1
  itself; pip 26.3.1). The install is the isolated pip install per
  `docs/integrations/plugins/077-jax.json` (venv
  `$HOME/.cache/textlayout-jax`; `jax-smoke` probe launcher; first
  attempt succeeded; disk-backed TMPDIR/PIP_CACHE_DIR because `/tmp`
  is a 512 MB tmpfs).

## Relation to the repository's existing surfaces

- `src/textlayout/integrations/inventory.py`: probe spec id 77 was
  module-only (`modules=("jax",)`). It is corrected here:
  `executables=("jax-smoke",)`, `env_var="TEXTLAYOUT_JAX"`, plus a note
  recording the pinned release and Apache-2.0 license.
- The analytic truth in the adapter is new, stdlib-only code written
  for this probe (closed-form gradient/Jacobian); it is not a second
  copy of any existing optimizer. No prior item provides autodiff.

## Probe

Measured on Linux (Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3), return
code 0, driver runtime 14.327 s
(including JAX import and XLA compilation of the jitted field):
`f(x) = 10.661675338783901`, gradient
`(1.867968433780929, -1.1619131928975555, 8.47792897600709)`, residual
Jacobian row 2 `(2.0, 0.0, 0.7)`.
Max abs error over all 17 retained values vs the closed form is 0.0
(float64, identical operation order; 1e-12 gate). The
shifted-point control at `x=(-0.4,0.9,1.1)` gives
`f = 3.474409076031453`, matches its own analytic truth to
4.4e-16, and differs from the probe by 7.187266262752448, so it is
detected. Two identical probe runs reproduce the retained values
exactly (JSON-identical; the run record differs only in runtime).
Evidence in `docs/progress/evidence/2026-12-12-033126/` (run + control records,
retained values, repeat run, independent stdlib re-read
`jax-verify.py`, install + platform-run records). macOS/Windows not
run.

## Upstream facts found while building the case

1. JAX defaults to float32 truncation; without
   `jax.config.update("jax_enable_x64", True)` the gradient would only
   agree with the closed form to ~1e-7, so the driver enables x64
   before building any array and passes `dtype=jnp.float64`
   explicitly.
2. `jax.jit` compiles on first call; the measured driver runtime is
   dominated by import + XLA compilation, not the arithmetic.
3. JAX ships no console script, so the probe launcher (`jax-smoke`)
   is created by the install recipe (BEMPP/Mitiq precedent).

## Remaining scope

- GPU/TPU backends and sharding (`pmap`/`shard_map`).
- Higher-order derivatives (hessian), `custom_jvp`/`custom_vjp`, and
  implicit differentiation.
- ODE/PDE solves and differentiable EM/layout optimization loops.
- float32/bfloat16 precision paths.
- macOS and Windows adapter execution.
