# Setup and dependency provisioning

When Text-to-Layout runs, it checks the machine has the related programs
and can install the missing ones — with the user's confirmation, never
silently.

## `textlayout doctor` (extended)

`textlayout doctor` already reported optional external solvers honestly
(a missing solver is never a failure; execution is skipped and
verification is not claimed). It now also reports **provisioning**: for
every missing probed tool, the install route for the current platform.

Text output gains a `[Provisioning]` section; JSON output gains a
`"provisioning"` array with one entry per missing tool:

```json
{
  "tool": "gmsh",
  "check": "Gmsh",
  "status": "MISSING",
  "method": "pip",
  "install_command": "/path/to/python -m pip install \"gmsh==4.15.2\"",
  "runnable": true,
  "note": "Pinned to the audited runtime 4.15.2 (textlayout.mesh.runtime)."
}
```

Tools with no one-command installer carry an empty `install_command`,
`runnable: false`, and a note that says so plainly (e.g. openEMS,
FasterCap, WRspice) instead of inventing a command.

## Install routes (`src/textlayout/provisioning.py`)

Platform-appropriate routes per tool (selected by
`platform.system()`):

| Tool | Linux | macOS | Windows | Note |
| --- | --- | --- | --- | --- |
| gmsh | `pip install "gmsh==4.15.2"` | same | same | Pinned runtime 4.15.2 |
| klayout | `pip install klayout` | same | same | GPL-3.0, external tool only |
| scqubits | `pip install scqubits` | same | same | |
| meshio | `pip install meshio` | same | same | |
| PySide6 (desktop extra) | `pip install "PySide6-Essentials>=6.6"` | same | same | Base install stays Qt-free |
| Octave | `sudo apt-get install octave` | `brew install octave` | `winget install GNU.Octave` | |
| Palace | source build | source build | source build | `python scripts/external/install_palace.py` (Spack, long build) |
| openEMS / CSXCAD | — | — | — | No verified one-command installer; AppImage or source from openems.de |
| FasterCap | — | — | — | Source build from the pinned archive (see AGENTS.md) |
| FastHenry2 | — | — | — | Source build; no one-command installer |
| JoSIM | — | — | — | Binary from JoSIM GitHub releases, on PATH |
| WRspice | — | — | — | Source build (XicTools) |

Routes reuse the registry's pinned refs where possible
(`external_tools/registry.toml`); source-archive downloads go through
`scripts/external/install.py` into the git-ignored `.tools` tree and are
never vendored into the MIT package.

## `textlayout setup`

```bash
textlayout setup list                  # routes for every known tool
textlayout setup list --json
textlayout setup install gmsh          # shows the plan only; installs nothing
textlayout setup install gmsh --confirm   # runs the command, then re-probes
textlayout setup install gmsh --confirm --log out/setup/install-log.json
```

Rules:

- **Never silently install.** Without `--confirm`, `setup install`
  reports `planned` and exits 1; nothing runs.
- **Re-probe after install.** An install is only reported as
  `installed` when `textlayout doctor` subsequently finds the tool.
  A command that exits 0 but leaves the probe missing is reported as
  `still_missing`, never as installed.
- **Manual tools are never executed.** Source/manual routes return
  `manual` with the note telling the user what to do.
- **Offline / missing-installer cases say so plainly** — in the
  route note, in `setup list`, and in the doctor provisioning section.

Exit codes: 0 only when the tool ends up installed and probed; 1 for
`planned`, `manual`, `still_missing`, `failed`, or unknown tool.

## Desktop setup / environment panel

The desktop app surfaces the same information in a Setup panel
(docs/design/macos-app.md, CAD increment): each doctor check with its
status, the install command for missing tools, and a per-item install
button that asks for confirmation before running anything. The panel
**refuses to claim a solver is available when it is not installed** —
availability shown is always the last doctor probe, labelled with when
it ran. The implementation is `src/textlayout/app/setup_panel.py`;
doctor checks and installs run in a worker thread so the workbench
stays responsive.
