# Palace reduced solve vs full solve

**Status:** record-only. This page states what the repository actually
records about Palace reduced solves, and marks everything else
**not recorded**. It does not define new solver settings. See issue #12.

## What "reduced solve" means in the record

The record never gives a written definition of the reduced solve's scope.
The only scope statement on file is negative: the 2026-11-14 progress note
records that a Palace smoke-only outcome "establishes repeatable official
cavity2d smoke execution, **not** reduced CPW execution, mode identity,
convergence, reference agreement or EPR validity"
(`docs/progress/2026-11-14-030152.md`).

The reduced solve is therefore, as recorded: a Palace run that is *less*
than a full benchmark (smoke passes, the reduced solve itself is still
pending or failed) — with the exact reduction **not recorded**.

## Platform matrix

| Platform | Reduced solve | Full solve |
| --- | --- | --- |
| macOS arm64 (local) | Status: **active, not complete**. HEAD commit `5d62171e` (2026-11-19) is titled "retain current Palace smoke repeat and active reduced solve". All five external solvers — FasterCap, FastHenry, openEMS, Palace, JoSIM — are `UNTESTED` / `NOT_INSTALLED` in `docs/platforms/macos_arm64.md`. A local macOS Palace solve of any kind has not been recorded. | Conditions: **not recorded**. No full-solve run, mesh, or convergence criterion for local macOS is on file. |
| Ubuntu (GitHub-hosted runner) | Status: **last inspected run failed, not passing**. Run 43854759356 terminated by a runner shutdown (exit 143) with zero recorded OOM counters (`docs/progress/2026-11-18-010335.md`, `docs/progress/2026-11-19-010038.md`). The 2026-11-18 note states explicitly: "it is not a passing reduced benchmark." An earlier reduced CPW solve, run 42608792208, was cancelled after 3,366,845 elements; cause unproven (`docs/progress/2026-11-14-030152.md`). | Conditions: **not recorded**. Full reduced execution, convergence, reference comparison, and branch-merge acceptance all remain pending (`docs/progress/2026-11-19-010038.md`). Do not merge the Palace discovery branch (`codex/palace-native-discovery-20260915`) until those pass. |
| WSL2 Ubuntu (local) | **Not recorded.** `PROJECT_STATUS.md` lists WSL2 Ubuntu as `UNTESTED` (real execution: False). | **Not recorded.** |
| Linux native | **Not recorded.** No decision on Linux-native platform coverage is on file (issue #12). | **Not recorded.** |

Notes on the matrix:

- The GitHub-hosted `macos-15` runner in `ci.yml` is **not** a substitute
  for local macOS solver capacity. The 2026-11-19 progress note records
  that both macOS CI jobs in run 44133086040 were cancelled before
  acquiring hosted runners, with retained annotations explicitly reporting
  "runner acquisition failure and macOS arm64 capacity constraints". Those
  jobs are unavailable evidence, not passing tests.
- The Ubuntu nightly selection that *does* pass is the software-test
  selection (`tests/test_paper_benchmarks.py tests/test_em_solvers.py`),
  not a Palace solve. Nightly run 44293364721 (attempts 1 and 2) passed
  that selection; this is repeatability of the test selection, not a
  physical-accuracy claim (`docs/progress/2026-11-19-010038.md`).

## Reduced-solve parameters

| Parameter | Reduced solve | Full solve |
| --- | --- | --- |
| Mesh level / refinement | **not recorded** | **not recorded** |
| DOF cap | **not recorded** | **not recorded** |
| Expected error / tolerance | **not recorded** | **not recorded** |
| Element count observed | 3,366,845 elements at cancellation of run 42608792208 (`docs/progress/2026-11-14-030152.md`); this is a count at failure, not a cap or a target | **not recorded** |
| Convergence criterion | **not recorded** (convergence remains pending) | **not recorded** |
| Reference comparison | **not recorded** (reference comparison remains pending) | **not recorded** |

## macOS capacity blocker (2026-11-18)

Commit `0b04a58a` (2026-11-18) is titled "retain repeated Ubuntu nightly
success and macOS capacity blocker". The bottleneck itself is **not
quantified anywhere in the record**: no disk, memory, CPU, or solver-build
time figure is on file. Issue #12 requires at least one quantified
bottleneck before this can be called resolved; this page does not invent
one.

## Evidence rule (code change out of scope here)

Reduced-solve limits **must** be recorded in the per-run evidence
(`simulation.json` / `report.md`) whenever a reduced solve is run: mesh
or refinement level, DOF cap, and the expected error bound actually used.
Until that recording exists, any reduced-solve result must be labelled
reduced with its limits stated as "not recorded", and must not be cited
as a full-solve result. Implementing that recording in the Palace adapter
and evidence contract is a code change and is out of scope for this
documentation-only change (issue #12).
