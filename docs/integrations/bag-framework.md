# BAG Framework — source / license / version review (#067)

- Catalog: id 67, pillar 7, name `BAG Framework`,
  `source_hint` `ucb-art/BAG_framework` — **verified correct**.
- Upstream: `https://github.com/ucb-art/BAG_framework`
  ("Berkeley Analog Generator (BAG) version 2.0 and later"), default
  branch `master`, not archived, created 2019-06-25.
- License: **BSD-3-Clause**. The `LICENSE` file at the pinned tree is
  the BSD 3-Clause text ("Copyright (c) 2018, Regents of the University
  of California"); the GitHub repository license field reports
  `BSD-3-Clause`; every subpackage `LICENSE` file checked
  (`bag/`, `bag/layout/`, `bag/interface/`, `bag/concurrent/`,
  `bag/data/`, `bag/design/`) carries the same BSD 3-Clause text.
  OSI-approved; no license flag.
- Pinned commit: **`daf4b0aaa72f056c7b3c90a402812a07dba9b4d7`**
  ("Merge pull request #26 from ucb-art/cell_cache_fix", 2022-12-04).
  Master head at check time (2026-12-04) is the same commit — the pin
  IS the latest master head (the repository has not moved since
  2022-12-04; no releases exist). No release lag, no stale pin.
- Distribution: no PyPI release and no release tags; the install uses
  the pinned commit tarball from codeload
  (`https://codeload.github.com/ucb-art/BAG_framework/tar.gz/<commit>`),
  824,847 bytes, sha256
  `752228274e193dada586be05f1ebf6bf03dd69e66ca3be373025d34853cbe588`.
  `setup.py` declares the package `bag` version `2.0`,
  `python_requires>=3.5`, with `install_requires` PyYAML, Jinja2,
  numpy, networkx, pexpect, pyzmq, scipy, matplotlib, rtree, h5py,
  Shapely.
- Resolved install (isolated venv `$HOME/.cache/textlayout-bag-framework/venv`,
  Python 3.12.3): bag 2.0, gdspy 1.6.13 (GDS export + independent
  re-read), setuptools **80.9.0** (pinned: BAG 2.0 imports
  `pkg_resources`, removed from setuptools >= 81), numpy 2.5.5, scipy
  1.18.1, networkx 3.7, PyYAML 6.0.4, Jinja2 3.1.6, pyzmq 27.3.0,
  pexpect 4.9.0, matplotlib 3.11.2, rtree 1.4.1, h5py 3.16.0, Shapely
  2.2.0, pytest 9.2.0 (test-only). `import bag` succeeds on Python
  3.12; BAG's own upstream test suite
  (`tests/layout/routing/test_fill.py`) passes 3/3 on this install.
- What BAG is: the Berkeley Analog Generator, a Python framework for
  template-driven analog design — a designer writes a parameterised
  layout template (`TemplateBase` subclass) and BAG instantiates it
  into layout (and, with a CAD database, schematic + simulation).
  This item's scope is the template -> layout -> GDS path only.
- Install surface actually used (verified by reading the pinned tree,
  not assumed): `TemplateDB` supports a pure-Python GDS export mode
  (`gds_lay_file` + `gdspy`, `bag/layout/template.py::_create_gds`)
  that needs no Cadence tool, no OpenAccess database and no commercial
  PDK. The smoke case uses BAG's own `DummyTechInfo` placeholder
  technology (`bag/layout/core.py`, resolution 0.001 um, layout unit
  1e-6 m), so no PDK is fetched at all. The full PDK-backed flow
  (MOS primitives from `cds_ff_mpt`, schematic generation, simulation)
  needs Cadence Virtuoso and is out of scope.
- Submodule note: the tree's `.gitmodules` declares `cybag_oa`
  (`ucb-art/cybag_oa`, the OpenAccess C++ bridge, last push
  2020-01-13, commit `7ca4d802a347b7bd2cd4b05931cfecfe2253e863`).
  Its GitHub license field is empty — **no license file** — and the
  codeload tarball does not fetch submodules. The GDS export path
  does not import `cybag_oa` (`bag/layout/core.py` and
  `bag/layout/template.py` both `try: import cybagoa except
  ImportError: cybagoa = None`), so the unlicensed submodule is NOT
  fetched, NOT installed, and NOT needed. Recorded here so a future
  OA-backed scope re-checks it first.
- Compatibility shims (in the adapter's driver, not in BAG): BAG 2.0
  predates its current dependencies in two places. (1)
  `bag/layout/template.py:351` calls bare `yaml.load(f)`, which
  PyYAML >= 6 rejects (`load() missing 1 required positional
  argument: 'Loader'`); the driver patches `yaml.load` to
  `functools.partial(yaml.load, Loader=yaml.FullLoader)` for its own
  process only — FullLoader also accepts the `!!python/tuple`
  layer-map keys the GDS layer file needs (plain flow-style sequence
  keys are unhashable and fail on every loader; verified empirically).
  Every other BAG YAML call site already passes `Loader=yaml.Loader`
  (`bag/io/file.py:read_yaml_env`, `Yaml.load`). (2) BAG reads
  `GdsLibrary.cell_dict`, renamed to `.cells` in gdspy >= 1.6.13;
  the driver aliases `cell_dict` to `cells` (same dict object).
  Both shims are process-local and documented in the adapter.
- BAG3 note: the maintained successor (BAG3 workspaces such as
  `ucb-art/bag3_skywater130_workspace`, BSD-3-Clause) still requires
  launching Virtuoso (`Launch virtuoso`, `start_bag.il`) — a licensed
  commercial tool this VM does not have — so BAG3 is not a
  substitute for the open GDS path used here. The `cds_ff_mpt` fake
  PDK (`ucb-art/cds_ff_mpt`, BSD-3-Clause) was examined and is not
  needed either: its primitives ship as OpenAccess libraries, and the
  smoke case's abstract layers already exercise the template engine.
- Scope (this item only): BAG's own template-driven generation — one
  parameterised CMOS inverter template (`InvTemplate`, parameters
  `w_n`, `w_p`, `lch`, `nf`) instantiated twice (`inv_x1` nf=2,
  `inv_x2` nf=4) through `BagProject.make_template_db` +
  `TemplateDB.batch_layout` into one GDS library
  (`bag_smoke_lib.gds`, 3,868 bytes), re-read independently with
  gdspy and compared rect-by-rect against integer-nm hand
  computation: `inv_x1` 20 rects, bbox 1.8 x 3.6 um, area 6.48 um^2;
  `inv_x2` 30 rects, bbox 3.0 x 3.8 um, area 11.4 um^2; pin labels
  IN/OUT/VDD/VSS on both cells; width scales +1200 nm and rects +10
  from nf=2 to nf=4; all 13 gates pass; the evidence pack's
  independent reference comparison passes 13/13 checks (a fresh
  gdspy re-read of both GDS files, separate from the driver record,
  reproduces the driver record's cells exactly and matches the
  integer-nm hand computation); repeat run reproduces every
  number (GDS geometry byte-identical after zeroing the BGNLIB/BGNSTR
  timestamp records); peak RSS ~110 MB. This is template-driven
  generation, not the hand layout of #063 Magic, not the
  netlist-driven placement of #065 ALIGN (blocked), and not the
  RTL-to-GDS digital flow of #066 SiliconCompiler.
- Remaining scope: schematic generation, simulation, LVS/DRC,
  PDK-backed MOS primitives (cds_ff_mpt / SkyWater), BAG3 / Virtuoso
  flows, other templates, Windows/macOS adapter execution, and any
  full-toolkit claim. A CI job that installs BAG from the manifest so
  the live test executes in CI is also remaining (the live test skips
  in CI, which installs from the lockfile).
