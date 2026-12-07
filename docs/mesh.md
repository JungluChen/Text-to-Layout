# Mesh control: presets, classification, ladder, GCI

Mesh control for Text-to-Layout (`src/textlayout/mesh/classification.py`)
implements the rules of theory chapter 19
(`theory-foundation/19-mesh-refinement-convergence.md`). The module is
pure Python — no solver runs — so classification and GCI are testable with
fixed reference numbers.

## MeshSpec

One explicit prescription shared by the UI, the CLI and the DSL:

```python
MeshSpec(
    preset="custom",
    cell_size_um=50.0,          # uniform (global) cell size, um
    cell_size_x_um=None,        # exact per-axis sizes, when set
    cell_size_y_um=None,
    cell_size_z_um=None,
    regions=(RegionRefinement(name="gap", cell_size_um=1.2, applies_to="feature"),),
    element_order=2,            # 1 or 2
    frequency_ghz=6.0,          # highest frequency of interest
    epsilon_eff=6.225,          # effective permittivity (SQDMetal Si CPW)
    smallest_feature_um=6.0,
    has_jj=False,
)
```

A region's `applies_to` must be `"feature"` for it to count toward
feature resolution or the near-metal size. Any other region
(`"vacuum"`, `"gap"`, `"jj"`, `"edge"`) is rejected by
`to_controls()`: the Gmsh pipeline takes scalar sizes only and
cannot apply a local refinement outside the feature region, so it
refuses rather than meshing without the requested resolution.

`MeshSpec.from_preset()` derives explicit cell sizes from a preset plus
device numbers — presets encode the theory rules, not magic sizes:

| Preset | Wavelength rule | Feature rule | Order |
| --- | --- | --- | --- |
| coarse | λ/10 | 1 element across the feature (existence only) | 1 |
| medium | λ/10 | 3 elements across the feature | 2 |
| fine | λ/20 | 5 elements across the feature | 2 |

The binding constraint is whichever of the wavelength rule and the
feature rule demands the smaller cell. λ is the **in-material**
wavelength at the highest frequency (`c / (f·√ε_eff)`), not the
free-space wavelength.

`MeshSpec.to_controls()` lowers a spec to the Gmsh pipeline's
`MeshControls` (global size = uniform cell; near-metal size = uniform
cell refined by local regions only). The feature/3 rule is a
*classification* threshold, not a mesh override: capping the
near-metal size at feature/3 pinned coarse ladder levels while their
global cells refined by the ladder ratio, breaking the
equal-refinement assumption GCI relies on. A spec that violates the
feature rule therefore meshes as specified — coarse — and `classify`
labels it so, instead of being silently repaired into a different
mesh. Per-axis cell sizes that differ from the uniform cell are
**rejected** (`ValueError`, CLI exit 2): the Gmsh pipeline takes
scalar sizes only, so silently discarding them would mesh something
other than what was requested. `textlayout
mesh generate` runs that pipeline (`mesh_geometry` in
`src/textlayout/mesh/`) and writes the `MeshManifest`; with gmsh
absent it reports `SKIPPED_SOLVER_ABSENT` and writes the `.geo` script
instead — never a fake mesh.

## Classification (coarse / medium / fine, with reasons)

`classify(spec, thresholds, gci=...)` judges a spec from:

- elements per wavelength (λ/10–λ/20 rule),
- elements across the smallest feature (3–5 rule, judged on the
  **worst axis spacing** — an anisotropic spec with a 100 µm x cell
  does not resolve a 6 µm feature even if its uniform cell is 1 µm),
- local refinement coverage (regions present, with sizes),
- GCI / convergence evidence, when available.

Thresholds are user-editable (`MeshThresholds`: fine/medium bands for
both rules plus GCI bands, defaults λ/20/λ/10, 5/3 elements, GCI
0.2%/1.0%). Changing a threshold re-runs the classification with new
reasons — thresholds are inputs, not hidden assumptions.

Hard caps (a rule violation caps the label at **coarse**):

- fewer than 3 elements across the smallest feature,
- **order-1 elements on a JJ device** — the S3 order-1 run (2026-12-07)
  found no qubit mode at all (|p_JJ| ~ 1e-3 vs 0.992 at order 2),
- fewer than 10 elements per wavelength.

Without GCI evidence the label caps at **medium**: a single mesh cannot
prove its own error, however fine its rules look. "Fine" additionally
requires GCI within the fine band *and* the asymptotic-range check to
pass. Every classification returns its reasons and warnings as text, so
the UI can show *why*, not just the label.

## Mesh ladder and GCI

`build_ladder(finest, steps=3, ratio=1.4)` returns a ladder ordered
coarse → fine; each step refines every cell size by `ratio` (≥ 1.3 per
Celik et al. — smaller ratios let solver noise swamp the differences).
Run the ladder in order and feed one monitored quantity (e.g.
eigenfrequency) to the GCI functions:

- `richardson_gci(fine, medium, coarse, ratio=r)` — three-point GCI:
  observed order, Richardson-extrapolated value, GCI bands, and the
  asymptotic-range check `GCI_23 / (r^p · GCI_12) ≈ 1`. A non-monotonic
  sequence or a ratio far from 1 means the three points are not on one
  power law — the extrapolation must not be cited.
- `two_point_gci(fine, coarse, ratio=r, assumed_order=p)` — two-point
  GCI with an *assumed* order and the conservative safety factor
  Fs = 3.0. Always reported as non-asymptotic; add a third mesh level
  when possible.

Reference check (theory ch. 19 §7.3): S3 p=2 qubit frequencies
6.015455 / 5.917179 GHz at r = 1.4 with assumed order 2 give a
two-point GCI of **5.11%** — reproduced exactly by
`tests/textlayout_suite/test_mesh_classification.py`.

## Solver wiring (honest status)

| Solver path | Custom mesh status |
| --- | --- |
| Gmsh / Palace (`mesh_geometry`, `simulation/backends/palace.py`, `quantum/pipeline.py`) | **Wired** — `MeshSpec.to_controls()` → `MeshControls` → `mesh_geometry` |
| openEMS FDTD | **Planned** — the Octave driver derives its grid from geometry + mesh-snapping rules (`simulation/open_source.py`), not yet from a `MeshSpec`. `mesh generate` records the requested cell sizes in the manifest and labels the openEMS grid planned rather than pretending it was applied. |

## Commands

```bash
# Classify a preset (6 GHz, 6 um smallest feature)
textlayout mesh classify --preset fine --frequency-ghz 6.0 --smallest-feature-um 6.0

# Custom sizes + JJ warning + GCI evidence
textlayout mesh classify --cell-size-um 1.2 --frequency-ghz 6.0 \
  --smallest-feature-um 6.0 --has-jj --gci 6.001,6.000,5.998 --gci-ratio 1.4

# Two-point GCI (S3 reference values)
textlayout mesh classify --cell-size-um 1.2 --frequency-ghz 6.0 \
  --smallest-feature-um 6.0 --gci-two 6.015455,5.917179 --gci-ratio 1.4 --assumed-order 2

# Live re-classification with edited thresholds
textlayout mesh classify --cell-size-um 2.0 --frequency-ghz 6.0 --smallest-feature-um 6.0 \
  --thresholds-json '{"elements_across_feature_medium": 4.0}'

# Convergence ladder (coarse -> fine)
textlayout mesh ladder --preset fine --frequency-ghz 6.0 --smallest-feature-um 6.0 --steps 3

# Generate a Gmsh mesh from a CAD document
textlayout mesh generate --cad doc.json --out out/mesh --cell-size-um 50
```

Exit codes: 0 on success, 2 on invalid input (e.g. ladder ratio < 1.3,
preset without frequency/feature); `mesh generate` exits 1 when no mesh
was produced (gmsh absent or pipeline failure) — the manifest still
records the honest status.

## Desktop panel

The workbench's **Mesh** tab (`src/textlayout/app/mesh_panel.py`) is
the same `MeshSpec` with live classification: preset/custom sizes,
per-axis cells, editable thresholds (re-classifies live), GCI inputs,
mesh ladder, and Gmsh generation from the CAD tab's geometry.
