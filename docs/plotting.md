# Plotting and figure export

Deterministic, evidence-honest figures for Text-to-Layout:
`textlayout plot` renders a figure from explicit data and always writes
the plotted numbers (CSV/JSON/NPZ) plus a reproducibility manifest next
to the image, so a figure can be regenerated exactly from its own
sidecar files.

## What a plot is — and is not

A plot is a *display* of data, never a validation. Nothing in
`src/textlayout/plotting/` claims agreement with experiment unless the
source data is measured data imported with that provenance stated.
Computed curves (TWPA gain sweep, ringdown envelope) state on the
`PlotData.provenance` — and in the manifest — that they are computed,
not measured. This follows the honesty states in `Design.md` (Draft /
Prepared / Running / Executed / Failed): a figure is evidence only
through its manifest, never by itself.

## Evidence contract

Every `textlayout plot` export writes, beside the image:

- `<base>.csv`, `<base>.json`, `<base>.npz` — the exact numbers plotted
  (same in-memory arrays as the figure; the CSV/JSON round-trip is
  covered by `tests/textlayout_suite/test_plotting.py`).
- `<base>.manifest.json` — schema `textlayout.plot-manifest.v1` with the
  SHA-256 of the canonical plotted data, the provenance string, every
  plot parameter (kind, style, labels, limits, scales, figsize, dpi),
  the matplotlib version, and the output list. Re-running the same
  command with the same inputs reproduces identical CSV/JSON/PNG bytes
  (the manifest differs only in the output paths it records).

Verify a manifest against reloaded data with
`textlayout.plotting.render.verify_manifest`, or re-plot from the
sidecar: `textlayout plot xy <base>.json --out <base>-replot`.

## Commands

```bash
# TWPA gain (dB) vs signal frequency, computed with theory.twpa_gain
textlayout plot gain --r 6.0 --flux-ratio 0.45 --i-ua 1.0 \
  --cgnd-ff 50 --cjs-ff 50 --f-pump-ghz 6.5 \
  --f-start-ghz 3.0 --f-stop-ghz 4.0 --n-points 101 \
  --n-cells 600 --alpha-p-per-cell -0.00643 \
  --out out/twpa-gain --format png --format svg --style paper

# Re-plot S-parameters from a Touchstone file (existing interchange reader)
textlayout plot sparam amp.s2p --param S21 --param S11 --out out/s21

# Analytic ringdown envelope exp(-pi*f0*t/Q) — computed, not measured
textlayout plot ringdown --f0-ghz 6.0 --q 1000000 --t-max-ns 1000 \
  --out out/ringdown

# Generic x-y from imported CSV / JSON / Touchstone data
textlayout plot xy data.csv --y-col amp --out out/xy
# Touchstone via xy: --y-col names S-parameters (default: all the file has)
textlayout plot xy amp.s1p --y-col S11 --out out/s11
```

Common options (all subcommands): `--style {paper,journal,dark,
presentation,minimal}`, `--format {png,svg,pdf,eps}` (repeatable),
`--data-out {csv,json,npz}` (repeatable; default all three),
`--title`, `--xlabel`, `--ylabel`, `--xlim LO HI`, `--ylim LO HI`,
`--xscale/--yscale {linear,log}`, `--no-grid`, `--no-legend`,
`--figsize W H`, `--dpi`.

Exit codes follow the existing CLI conventions: `0` success, `1`
runtime failure (e.g. a sweep with fewer than two valid points), `2`
usage/validation error (bad range, missing file, unknown column).
Invalid sweep points (e.g. above the plasma edge, or signal at
`2*f_pump`) are skipped and counted in the provenance — never
extrapolated.

## Import formats

- CSV: header row, first column is x, remaining columns are series
  (`--x-col` / `--y-col` select columns).
- JSON: `{"x": [...], "series": [{"label": ..., "values": [...]}]}` or
  `{"x": [...], "y": [...]}` with optional `label` / `x_label` /
  `y_label`.
- Touchstone `.s1p` / `.s2p`: read by
  `textlayout.interchange.touchstone` (RI/MA/DB, Hz–GHz); each
  requested parameter becomes one series in dB (`20*log10|S|`) or
  linear magnitude (`--magnitude linear`).

## Styles

| preset | use |
| --- | --- |
| `paper` / `journal` | journal figure: serif, 10 pt, 3.5×2.6 in, 300 dpi |
| `dark` | dark background for slides/terminals |
| `presentation` | large fonts, thick lines, 8×5 in |
| `minimal` | no grid, no top/right spines |

## Attribution

Plots are rendered with Matplotlib (PSF-2.0; see
`THIRD_PARTY_NOTICES.md`, registry entry `matplotlib`). S-parameter
re-plots read Touchstone files with the project's own interchange
reader; optional `scikit-rf` post-processing (BSD-3-Clause) is a
separate registry entry.

KLayout (GPL-3.0) is an **external tool, not vendored**: it is invoked
as a separate executable for DRC/LVS runsets and report file exchange
only (registry entry `klayout`, adapter
`textlayout.verification.klayout`). No KLayout source or binary is
committed to this repository, and plotting does not link to it.
