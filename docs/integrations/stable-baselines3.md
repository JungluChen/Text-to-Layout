# Stable Baselines3 acceptance work — checklist entry 078

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for seeded PPO training/evaluation on a
deterministic 1-D placement task and optimal-policy readback only.**
The supported operation is a run of the pinned Stable Baselines3
2.9.2 isolated install in which the real upstream `PPO`
(MlpPolicy [32,32], seed 0, n_steps 64, batch 32, 6000 timesteps,
CPU, one torch thread) trains on a deterministic placement env
(positions -3..3, target 2, actions move -1/0/+1 clamped, reward
-0.1/step plus 1.0 at the target, horizon 20, starts uniform
-3..1) and is evaluated deterministically from every start -3..1.
Returns/step counts are compared against the closed-form optimal
policy, and deterministic-predict plus save/load action agreement
must both be exactly 1. No other algorithm, vectorized envs,
hyperparameter tuning, layout placement/routing, or full-toolkit
claim is covered.

## Pinned source and scope

Upstream is `DLR-RM/stable-baselines3` — reliable implementations of
RL algorithms in PyTorch. PyPI package, pinned release.

- Canonical upstream: `https://github.com/DLR-RM/stable-baselines3`
- Default branch: `master`; pinned release `2.9.2` (published
  2026-10-26), tag `v2.9.2`, tag commit
  `0cdcd200deef06b9ad0af72f6ddfb07c06c6df39` (verified 2026-12-12 via
  GitHub API). `master` HEAD at review time is
  `928637704bac7a3334a82c5f01b5f022d514384c`; pin-vs-latest gap noted.
- Pinned artifact: PyPI wheel
  `stable_baselines3-2.9.2-py3-none-any.whl` (188,412 bytes, sha256
  `0b7db1789bea31d43b3e9be4f88abf639549b587f2bf2a2461ee9d3d77c68e96`,
  downloaded `--no-deps` and hash-verified). `requires_python
  >=3.10`; requires torch>=2.8,<3 — CPU-only torch 2.15.0+cpu is
  installed first from the PyTorch CPU index.
- License: **MIT** (GitHub + PyPI; author Antonin Raffin). No
  upstream code vendored; repository code never imports
  `stable_baselines3`; attributed here, in
  `external_tools/registry.toml` (and generated
  `THIRD_PARTY_NOTICES.md`), and
  `docs/integrations/plugins/078-stable-baselines3.json`.
- Resolved: torch 2.15.0+cpu, gymnasium 1.4.0, numpy 2.5.5 (plus
  stable-baselines3 2.9.2; pip 26.3.1). Isolated install per the
  manifest (venv `$HOME/.cache/textlayout-stable-baselines3`,
  `stable-baselines3-smoke` launcher, disk-backed TMPDIR).

## Relation to the repository's existing surfaces

- `inventory.py` probe spec id 78 was module-only
  (`modules=("stable_baselines3",)`); corrected here with
  `executables=("stable-baselines3-smoke",)`,
  `env_var="TEXTLAYOUT_STABLE_BASELINES3"`, and a pin/license note.
- The optimal-policy truth is new stdlib-only exact simulation of
  the declared dynamics; no prior item provides RL training.

## Probe

Measured on Linux (Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3),
return code 0, driver runtime 46.0 s
(6000 PPO timesteps under shared-CPU contention): returns from
starts -3..1 are 0.5/0.6/0.7/0.8/0.9 in 5/4/3/2/1 steps — exactly
the optimal policy (max abs error 0.0, 1e-6 gate);
deterministic-predict and save/load agreement both 1.0. The
reversed-action control returns -2.0 in 20 steps from every start,
matches the reversed-optimal simulation exactly, and differs from
the probe by 19.0 (step counts), so it is detected. A repeat seeded
training reproduces the values exactly. Evidence in
`docs/progress/evidence/2026-12-12-040741/`. macOS/Windows not run.

## Upstream facts found while building the case

1. `PPO.learn` on this tiny env needs only 6000 timesteps with a
   [32,32] MLP to reach the optimal deterministic policy from every
   start; the default [64,64]/n_steps=2048 configuration is far
   slower on a shared 1.5-CPU cell with no benefit here.
2. `model.save` appends `.zip`; the driver saves, reloads, compares
   actions on all positions, and deletes the archive so no binary
   model is retained as evidence.
3. Seeding PPO (seed=0) plus one torch thread makes the repeat
   training reproduce the retained values exactly on this machine;
   cross-machine bitwise reproducibility is not claimed.

## Remaining scope

- Other algorithms (SAC, DQN, A2C, TD3) and policy architectures.
- Vectorized/parallel environments and hyperparameter tuning.
- Continuous-control and image-observation tasks.
- A layout placement/routing environment built on the adapter.
- macOS and Windows adapter execution.
