# macOS workbench — first design increment

Document class: MANUAL_DOCUMENTATION. 2026-09-28. Design preview, not an
installed application or scientific acceptance certificate.

## Technology decision

Use PySide6 for the native implementation. QMainWindow, QMenuBar, QAction and
QFileDialog provide native window/menu/file conventions; QKeySequence standard
keys preserve Command on macOS and Ctrl elsewhere. Use the system palette for
native chrome and the six Design.md content tokens for scientific content.
The browser preview is a separate static reference, not the native runtime.
No legacy server/workbench code is ported. The optional stack preview will
consume existing trimesh geometry; no physics belongs in Qt or JavaScript.

## Implemented design reference

`web/app.html` opens Layout, with Intent and Runs reachable in the sidebar.
It loads a byte-identical snapshot of benchmark `02_cpw_50ohm`, identified by
input SHA, with a source manifest. It intentionally does not use the separate
showcase evidence, whose geometry/input revision and execution history differ.
Ribbon statuses come from the benchmark's actual verification fields (`pass`,
`input_files_prepared`, `pending`), not from invented canonical classifications.
Reference comparison is Unknown because that record is absent.

Editing prompt or positive numeric fields marks original results From an
earlier revision. Restoring originals clears the draft marker. Drafts live only
in tab memory and are discarded on reload. Selection synchronizes polygon and
semantic object table; original vertices remain inspectable. Runs exposes the
single retained preparation record and raw artifacts. No simulated elapsed time,
process exit, reference agreement, retry, resume or execution is fabricated.

## Native handoff

| Area | Native component / boundary | Next acceptance |
| --- | --- | --- |
| Intent | QPlainTextEdit, unit-labelled QDoubleSpinBox, public workflow API | Validate full typed DSL; preserve invalid drafts and undo |
| Layout | QGraphicsView + QAbstractTableModel sharing stable object IDs | Dimensions, ports, scale, fit/reset, keyboard selection |
| Runs | QTableView plus retained artifact reader | Sort revision/solver/stage/time/outcome; missing values explicit |
| Ribbon | Four accessible buttons and detail area | Render EvidenceStatus and acceptance outcomes without promotion |
| Revision | Immutable input digest per run | Editing never mutates old evidence; new runs reference prior IDs |
| Commands | QAction reused by menu and toolbar | Review/generate/prepare/run/export invoke CLI's public services |
| Recovery | Separate retry original and edit-new actions | Offer resume only with actual checkpoint capability |

At >=1200px the browser reference uses three panes. At 800–1199px selection
moves below content into a disclosure; below800 navigation uses a button.
Native implementation should collapse the inspector initially at the middle
breakpoint. Browser baseline uses real HTML controls, system fonts, opaque
surfaces, system light/dark, 4px spacing and no decorative animation.

## Source-informed design choices

Pinned Apple skill da2da6dd03aacf06da3fecf205347601d38bb141 and its accessibility,
layout, typography, color, designing-for-macos, sidebars, windows and entering-data
references were read. Applied principles: accessibility/Vision supports larger
text; layout/Adaptability prioritizes scientific content; windows/Best practices
avoids imitation native chrome; sidebars/Best practices keeps hierarchy shallow;
entering-data/Best practices labels units and validates drafts. The evidence
ribbon and responsive dimensions are project judgments from Design.md.

## Update prompts and privacy

The desktop app checks GitHub Releases in the background after startup, at
most once per 24 hours, and shows a non-modal banner only when a newer
version is available. The banner links to the release notes and, when the
release contains a matching desktop asset, that asset's download page/file.
Nothing is downloaded or installed silently; signed update metadata,
verification and rollback remain pending, and current macOS builds are
unsigned. **Help → Check for Updates…** runs an explicit check and reports
up-to-date, no-release and unavailable outcomes as well. **Help →
Automatically Check for Updates** is the persistent opt-out; setting
`TEXTLAYOUT_DISABLE_UPDATE_CHECK=1` or `TEXTLAYOUT_UPDATE_CHECK=0` also
disables automatic checks. The equivalent CLI is `textlayout update check`
(exit 10 when an update is available, 1 when GitHub cannot be reached, 0
otherwise).

Privacy boundary: the only network request is one unauthenticated HTTPS GET
to `api.github.com/repos/JungluChen/Text-to-Layout/releases/latest`. No
telemetry, account data, project data or custom identifier is sent; urllib's
default User-Agent is unchanged. Last-check time, the automatic-check
preference, a dismissed version and the last seen release metadata are kept
in the user's platform config directory (`update-check.json`).

## Open acceptance items

Actual PySide6 implementation, installed workflow with a real solver, screen-reader
walkthrough, complete accessibility matrix, signing/notarisation, signed update
metadata, update verification/rollback, and installed-app screenshots remain
pending. Windows and Linux desktop are not delivered. PyPI publication remains
blocked on owner configuration, independently of this authorized design work.

### First native increment (2026-12-05)

The first PySide6 increment ships the scaffold, not the full workbench: a
`QMainWindow` with sidebar (Project / Runs / Compare / Artifacts / Functions /
Guidebook), header, evidence ribbon, Intent view (editable prompt plus
unit-labelled numeric fields), Layout view (`QGraphicsView` polygons plus a
semantic object table sharing stable object IDs, fit/reset/zoom, keyboard
selection via the table), and a Runs view over the retained preparation
record. It loads the same byte-identical `02_cpw_50ohm` snapshot as the
browser reference (SHA-verified against the manifest) and derives ribbon
statuses from the same verification fields; Reference comparison stays
Unknown. Commands invoke the CLI's public services (the deterministic CPW
generator for Generate Layout); no physics lives in Qt. Run Simulation is
disabled with the reason shown: no solver is connected in this build.
PySide6 is an optional `desktop` extra (`PySide6-Essentials`); the base
install stays Qt-free. Packaging (PyInstaller `.app`/`.dmg`/`.exe`/AppImage)
and per-OS release artifacts are the next increment, not this one.

Browser increment: Three.js now renders the retained polygons in an orbitable
planar 3D scene. Physical stack dimensions remain absent. The earlier statement
that the optional stack preview is unconnected applies to native Qt only.

### Second native increment (2026-12-07)

CAD, Mesh and Setup tabs join the Project tab set (PR #116, stacked on the
CAD/mesh/provisioning core PR #115):

- **CAD**: a `QGraphicsView` canvas over the `CadDocument` (Select / Rect /
  Polygon / Circle / CPW / Transmon tools, snap-to-grid, drag-to-move,
  object table, undo/redo, measure) with a DRC profile selector and Run
  DRC. The document is the source of truth — every canvas edit goes
  through it and the scene is rebuilt from it — and the state pill shows
  Draft / Verified(profile), exactly as the CLI reports it. Save writes
  the CAD document JSON; Export GDS uses the same `GdsExporter` +
  `GENERIC_2METAL` path as the CLI.
- **Mesh**: preset/custom cell sizes, per-axis cells, live coarse/medium/
  fine classification with reasons and warnings, editable thresholds
  (re-classifies live), GCI inputs, mesh ladder, and Gmsh mesh generation
  from the CAD document's geometry. The openEMS FDTD grid is labelled
  planned in the generate output, not faked.
- **Setup**: the `textlayout doctor` checks with honest statuses plus the
  provisioning routes; each runnable install has an Install button that
  asks for confirmation with the exact command, runs it in a worker
  thread, and re-probes afterwards. Availability shown is always the
  last doctor probe, labelled with when it ran. Closing the workbench
  waits for a running doctor/install worker (up to 6 s, then defers
  the close and retries) instead of tearing the thread down
  mid-install.

No physics lives in Qt: classification, DRC and mesh generation all run
in the core modules the CLI uses. Run Simulation stays disabled with its
reason; no solver is connected in this build.
