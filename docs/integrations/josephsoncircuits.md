# JosephsonCircuits.jl acceptance work — checklist entry 046

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for harmonic-balance JPA/JTWPA probes only.**
The supported operation is a run of the pinned JosephsonCircuits.jl
0.5.4 harmonic-balance solver (`hbsolve`) on a typed circuit spec
(C/L/M/JJ components, pump, ports, harmonics), with S-parameters and
the nonlinear solver's convergence evidence parsed back through the
shared evidence contract: hbsolve returns without throwing, no
non-convergence warning appears on the solver stderr, and the
linearized commutation relation CM stays ~1. (The package exposes no
residual or solver-info object on its result — verified against the
v0.5.4 source; see the adapter notes below.) No full-toolkit claim,
no noise/quantum-efficiency claim beyond what a probe explicitly
records, no transient claim.

## Pinned source and scope

Upstream is JosephsonCircuits.jl (`github.com/kpobrien/JosephsonCircuits.jl`),
the catalog `source_hint` (`kpobrien/JosephsonCircuits.jl`), confirmed,
pillar 5 (Superconducting Electronics & RSFQ SPICE Engines).
JosephsonCircuits.jl is the frequency-domain, multi-tone
harmonic-balance simulator for nonlinear circuits containing Josephson
junctions: it solves the modified nodal analysis in the flux basis with
an analytic Jacobian, computes linearized S-parameters about the
nonlinear operating point (parametric amplification and frequency
conversion in the undepleted-pump limit), and reports quantum
efficiency via an adjoint method. The authors report excellent
agreement with Keysight ADS and Fourier analysis of WRSPICE time-domain
simulation. It is therefore the harmonic-balance counterpart to the
transient JJ simulators already integrated (JoSIM #041, PSCAN2 #042,
WRspice #043): same junctions, independent method — the multi-method
cross-check the project requires.

- Canonical upstream: `https://github.com/kpobrien/JosephsonCircuits.jl`.
- Version: **JosephsonCircuits.jl 0.5.4** (GitHub release v0.5.4,
  tag `v0.5.4`, tag commit
  `a88bafb8f57ad5b43ef302ae893288f0b75c11e3`), the upstream latest at
  review time (GitHub releases list), so there is no pin-vs-latest gap.
- License: **MIT** (repo `LICENSE`, SPDX `MIT` via GitHub API).
- Julia compat: **1.10** (upstream `Project.toml`); the pinned install
  uses Julia **1.10.10** (official generic Linux x86-64 tarball, sha256
  `6a78a03a71c7ab792e8673dc5cedb918e037f081ceb58b50971dfb7c64c5bf81`).
- **Canonical-repo note:** the evaluation flagged a possible move to
  `gunsuer/JosephsonCircuits.jl`. Re-verified 2026-12-07 via GitHub API:
  `gunsuer/` is a fork last pushed 2026-03-31, while `kpobrien/` was
  pushed 2026-10-29 and carries the v0.5.4 release. `kpobrien/` is
  canonical; the fork is stale and is not used.

## What the adapter does

`src/textlayout/solvers/josephsoncircuits.py` implements the typed
harmonic-balance path (`textlayout.josephsoncircuits-hb.v1`):

- `validate_hb_spec` — typed C/L/M/JJ/pump/port spec; no defaults are
  invented (frequencies, pump, sources, harmonics, circuit all required
  and finite; component names must carry a known prefix `P`/`R`/`C`/`L`/
  `Lj`/`K`).
- `prepare_harmonic_balance` — writes the spec JSON and a Julia driver
  that runs `hbsolve` (ftol=1e-12, 1000 iterations, matching upstream's
  own JPA test) and records the commutation-relation self-consistency
  error. The driver never writes a gain number without a solve.
- `execute_josephsoncircuits` — runs the driver in the isolated Julia
  project (`$HOME/.cache/textlayout-josephsoncircuits/project`,
  depot `$HOME/.cache/textlayout-josephsoncircuits/depot`); a result
  document without `SOLVER_EXECUTED` + `solver_executed=true` is
  rejected, exactly as the prepared-marker guard requires; a run whose
  solver stderr carries the package's non-convergence warning is
  rejected as not converged.
- `parse_hb_result` — gates: pinned solver version 0.5.4, hbsolve
  completed with the pinned ftol / max-iterations, finite
  commutation-relation error, finite S-parameters at every requested
  frequency. Convergence itself is established in
  `execute_josephsoncircuits` (stderr warning check) plus this gate;
  `JosephsonCircuitsAdapter.run` attaches `converged: True` only after
  both pass. The package exposes no residual or solver-info object:
  `src/hbsolve.jl` returns `HB(nonlinear::NonlinearHB,
  linearized::LinearizedHB)` and `src/nlsolve.jl` only `@warn`s on a
  non-converged Newton solve, so an earlier draft's `SolverInfo`
  assumption was wrong and was removed after the first GitHub probe
  run failed on it (run 47833225320).
- `JosephsonCircuitsAdapter.run` — execute + parse, attaching
  `extracted_quantities`; `physics_verified` additionally requires a
  `target_comparison` with `within_tolerance`, as for every solver.

The older prepare-only path (`prepare_jpa_netlist`, schema
`textlayout.josephsoncircuits-netlist.v1`) is unchanged: it writes an
`INPUT_FILES_PREPARED` driver and the execution guard refuses to
promote that marker. The two paths are not mixed.

## Install (isolated, reproducible from the manifest)

See `docs/integrations/plugins/046-josephsoncircuits.json`
(`install.command`, `install.kind: foreign-runtime`). Julia 1.10.10 is
installed from the official tarball into the isolated prefix (never a
system path, never a global install); the package is pinned with
`Pkg.add(name="JosephsonCircuits", version="0.5.4")` +
`Pkg.pin(version="0.5.4")` in the isolated depot. JSON3 (v1) is
installed in the same isolated project: the adapter's Julia driver
uses it to read the typed spec and write the result document, so a
project without JSON3 fails at `using JSON3` before any solve.
Precompilation note:
the full `Pkg.add` precompile includes the Symbolics weak-dependency
stack and takes tens of minutes on a small shared VM; the manifest
records `JULIA_PKG_PRECOMPILE_AUTO=0` so later loads only precompile
what the harmonic-balance path needs.

## Probe

`textlayout doctor` reports JosephsonCircuits.jl `FOUND` when a `julia`
executable is located (isolated prefix first, then `PATH`) and
`MISSING` otherwise; the probe never executes a solver workload. The
probe cannot confirm the package itself is installed — the adapter
fails honestly at execution time if `using JosephsonCircuits` fails.
The live test is stricter than the doctor probe: it runs only where
the pinned isolated install exists (julia + isolated project +
JosephsonCircuits.jl in its Manifest); a bare Julia on PATH — e.g. the
one preinstalled on GitHub's Windows runner image — does not qualify,
so the test skips there instead of failing on a missing package.

## Remaining scope

- TWPA chain through the adapter (upstream README JTWPA example,
  Macklin et al. Science 2015 device; Bell 2025 JTWPA A/B comparison).
- Quantum efficiency / noise through the adapter.
- Frequency conversion (multi-tone) cases.
- macOS and Windows adapter execution.
- A CI job that installs Julia + JosephsonCircuits.jl from the manifest
  so the live test executes in CI (it currently skips where Julia is
  absent).
