# Rich acceptance work — checklist entry 096

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the visualization probe only.**
The supported operation is a run of the pinned Rich 15.0.0
rendering one triangulated 60 x 50 x 10 um box (8 points, 12
triangles) as a terminal table and panel — a
`rich.table.Table` titled `RichProbe` with the five rows
Volume / Area / Bounds / Points / Cells and a
`rich.panel.Panel` carrying the summary line `Box (0, 0, 0)–(60,
50, 10) µm; 8 points, 12 triangles` — through a
`rich.console.Console` with `record=True`, width 80, no color
system, and a `StringIO` file, whose `export_text()` output is
written as `RichProbe.txt` and re-read with a stdlib-only text
parser (table title line, `Quantity`/`Value` header row, five
label-matched rows, panel summary line) — with volume, surface
area, bounds, point count, and cell count recomputed by the
divergence theorem and triangle cross products. The adapter
compares every number against the analytic first-principles value
(box 30000.0 um^3 / 8200.0 um^2). No other renderable, no
Markdown, no syntax highlighting, no progress bar, no live
display, no prompt, no logging handler, no `rich.print` global
console, no Jupyter integration, and no full-toolkit claim is
covered.

## Pinned source and scope

Upstream is the GitHub project `Textualize/rich` — the catalog
`source_hint` for this item is `null`, so the upstream was
established by research, not taken from the catalog: Rich is the
open-source Python library for rich text and beautiful formatting
in the terminal, and it is an independent upstream project in its
own right — not a wrapper around any other item in this catalog.
It is the terminal-rendering counterpart of the mesh-measure
probe (#091 PyVista), the mesh-I/O probe (#092 Meshio), and the
3D pipeline probes (#093 Mayavi, #095 Plotly); this adapter
drives Rich itself — `rich.console.Console` renders the table
and the panel, and `Console.export_text()` produces the text
that is independently re-read. Rich's own documentation lists
tables, panels, console recording, and export among its core
capabilities; this probe exercises one table, one panel, and
their text export plus the independent re-read.

- Canonical upstream: `https://github.com/Textualize/rich`
- Version: `15.0.0` (GitHub tag `v15.0.0`, released 2026-04-12;
  the tag points directly at commit
  `6ac483cbea39cab124dfd3483bba70ffafb71050`). 15.0.0 is the
  latest release at review time (PyPI latest, 2026-12-05; no
  tags newer than v15.0.0). PyPI wheel
  `rich-15.0.0-py3-none-any.whl` (310,654 bytes), SHA-256
  `33bd4ef74232fb73fe9279a257718407f169c09b78a87ad3d296f548e27de0bb`
  — verified before install against the PyPI JSON API record.
  Rich publishes a universal wheel, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `rich-15.0.0.tar.gz` (230,680 bytes), SHA-256
  `edd07a4824c6b40189fb7ac9bc4c52536e9780fbbfbddf6f1e2502c31b068c36`,
  and the codeload tarball of the pinned tag (15,088,001
  bytes), SHA-256
  `5e79a8738b4e4e552291253c69e32c695de38f24400b137b119d54385234526a`,
  are recorded for completeness. The installed package reports
  its version as `15.0.0` through distribution metadata (see
  below). The wheel install resolves markdown-it-py 4.3.0,
  mdurl 0.1.2, and pygments 2.21.0; the full freeze is recorded
  in `docs/progress/evidence/2026-12-05-060042/rich-install.json`.
  Rich requires Python `>=3.9`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** — the repository's `LICENSE` file is the MIT
  License (Copyright (c) 2020 Will McGugan; the PyPI record
  `license` is `MIT`), verified against the `LICENSE` file
  itself on 2026-12-05. MIT is a permissive license.
  Compatibility verdict for **this integration pattern only**:
  the repository ships no Rich code; the adapter imports the
  user-installed isolated package lazily, and the manifest
  installs that package from the pinned PyPI wheel for local
  use only, which the license permits. No Rich source, object,
  or binary is vendored into this repository.
- Distribution channels checked (2026-12-05): PyPI (`rich`,
  universal wheel plus the sdist, hashes above) is the pinned
  channel. There is no conda channel used, per the isolation
  contract (an isolated venv, not a conda environment).

## Relation to the repository's existing Rich surfaces

This item does not invent the Rich integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 96,
  `modules=("rich",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for Rich
  existed anywhere in the repository.
- `pyproject.toml` / `uv.lock`: Rich is declared in the **`viz`
  optional extra** (`rich>=13.0`) and **locked at 15.0.0 in
  `uv.lock`** (wheel and sdist hashes match the PyPI record
  exactly) — so the live test **runs in CI** from the lockfile
  (`uv sync --frozen --dev --all-extras` installs it), unlike
  the Plotly live test, which skips in CI because Plotly is in
  no extra and is not locked. This item deliberately does **not**
  change the extra or the lockfile: Rich was already there.
- `pyproject.toml` `[tool.mypy.overrides]`: no Rich entry is
  needed — the adapter imports Rich only through `importlib`
  (lazy), never statically, so mypy never resolves the optional
  package.
- The #092 Meshio isolated install already resolved Rich 15.0.0
  as a dependency (recorded in the #092 scope line); that is a
  dependency of Meshio's install, not a Rich integration — this
  item is the first adapter that drives Rich itself.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
wheel, a real headless execution with the source-backed geometric
comparison and the text re-read, and the `completed.json` entry.
The probe spec is unchanged: `inventory.py` is not touched by
this item. One probe subtlety is recorded, not hidden: Rich
ships no executable of its own that this probe uses, so the
probe is module-only and its `FOUND` status comes from the
importable `rich` module alone — and on this machine the system
python3 ships **no** Rich package, so the module probe reports
`MISSING` before the isolated install and `FOUND` after (the
clean baseline, unlike Plotly, whose Ubuntu dist-package
reported `FOUND` at 5.15.0 before its isolated install).

## Four facts found during this item

**Rich computes no mesh volume or area itself.** The "rich
reported" numbers are stdlib mesh math applied to the probe
box's own points and triangles; Rich is exercised as the
renderer whose text output is independently re-read. The
verification value is that Rich accepts the table and panel
and renders them to byte-deterministic plain text (1431 bytes,
13 lines, sha256
`0822a52260ed40093fb2d51c04a1b651e40b4b1183d7544a59b2b0bc6943361a`)
that re-parses to the identical scalars. This is stated in the
adapter docstring and in the evidence, not hidden behind a
"Rich measured" claim.

**Rich 15.0.0 defines no `__version__` attribute.** The
installed package's `__init__.py` contains no such name
(verified in the installed package itself), so the adapter
reads the version from distribution metadata
(`importlib.metadata.version("rich")`) and validates that the
distribution belongs to the installation discovery selected —
a metadata version from another installation is rejected. A
`__version__` attribute is still honoured when present
(older/newer releases, and the test fakes), because it is read
from the module discovery selected. The module must be
discoverable first: distribution metadata alone must not
report a version for a module that discovery has neutralised.

**The render is byte-deterministic and writes nothing to
stdout.** `Console(record=True, width=80, color_system=None,
file=io.StringIO())` plus `Table` + `Panel` plus
`export_text()` produces byte-identical text across runs
(verified by the repeat run: `RichProbe.txt` bytes identical,
sha256 `0822a52260ed40093fb2d51c04a1b651e40b4b1183d7544a59b2b0bc6943361a`).
Nothing is written to the real stdout. The adapter writes the
text (and the JSON run record and input) with explicit LF
bytes (`write_bytes`), not `write_text`: on Windows
`write_text` translates `\n` to `\r\n`, which would change
the artifact to 1444 bytes with a different SHA-256 and break
the live test's fixed hash assertions there. The render itself
is pinned platform-independent too: the adapter passes
`legacy_windows=False` to the Console, because on Windows
Rich's legacy mode substitutes ASCII box characters
(`┌─┬─┐`, `├─┼─┤`) for the heavy/rounded ones (`┏━┳━┓`,
`╭─╮`, `╰─╯`) — reproduced locally with
`legacy_windows=True`, which renders exactly the hash the
Windows CI leg reported (`eeaae57d…`) instead of the
canonical `0822a522…`. The table's header row
uses heavy `┃` separators while the data rows use light `│`
separators; the adapter's stdlib parser matches data rows on
`│` and the title/panel lines independently, and the
independent verifier normalises both separators when checking
the header row.

**The negative controls are recorded in the run evidence**
(`rich-negative-controls.json`): a truncated text file has no
panel summary line, a garbage text file has no RichProbe table
title line, a wrong-title text file has no RichProbe table
title line, and a missing-row text file is missing the Cells
row — the stdlib parser rejects all four with `ValueError`,
verified by a subprocess in the smoke harness and by the live
test.
