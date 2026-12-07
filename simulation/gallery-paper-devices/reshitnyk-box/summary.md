# Reshitnyk et al. 2016 — empty-box TE101 (Palace rerun)

- Geometry: 30.0 x 4.6 x 27.4 mm PEC vacuum box (chip removed).
- Closed-form TE101: **7.409022 GHz**.
- Paper measured (bare cavity, ~20 mK): **7.5905 GHz**.
- Paper simulated: none quoted (HFSS used for Q only).

| Level | h (mm) | Tets | TE101 (GHz) | vs closed form | vs measured |
|---|---|---|---|---|---|
| coarse | 5.00 | 180 | 7.419932 | +0.1473% | -2.247% |
| mid | 2.50 | 1584 | 7.409533 | +0.0069% | -2.384% |
| fine | 1.25 | 12672 | 7.409040 | +0.0002% | -2.391% |

- Convergence: monotonic (no extrapolation).

The ~2.4% gap to the measured value is the unmodelled Cu insert and coupling ports (insert size unpublished), not a solver error: the solver is validated by the closed form. Q is not comparable (the paper's HFSS Q used a fitted conductivity; a PEC eigenmode gives no Q).

Regenerate: `uv run python scripts/run_reshitnyk_box.py --out simulation/gallery-paper-devices/reshitnyk-box`.
