"""Runtime availability probes for the 100-target integration catalog.

:mod:`textlayout.integrations.catalog` is a pure data inventory. This module
adds the *probe* side used by ``textlayout doctor``: for every catalog target
it declares how presence can be detected deterministically (an importable
Python module, an executable on ``PATH``/``.tools``/``$HOME/.cache/textlayout-*``,
or both) and reports one of three statuses:

``FOUND``
    A module spec or executable was located (and, when ``import_modules`` is
    requested, the module imported without raising).
``MISSING``
    Nothing was located. Downstream adapters emit ``SKIPPED_SOLVER_ABSENT``.
``BROKEN``
    Something was located but failed its probe (import raised, or the
    executable path is not a regular file).

Targets with no deterministic probe (research code bases, commercial bridges
that need a licence) are reported as ``NOT_PROBED`` rather than guessed.
Probing never installs, downloads, or executes solver workloads.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import shutil
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from textlayout._paths import repository_root
from textlayout.integrations.catalog import IntegrationTarget, load_targets

FOUND = "FOUND"
MISSING = "MISSING"
BROKEN = "BROKEN"
NOT_PROBED = "NOT_PROBED"

INVENTORY_SCHEMA = "textlayout.integration-inventory.v1"

ProbeKind = Literal["python", "executable", "python+executable", "none"]


@dataclass(frozen=True, slots=True)
class ToolProbeSpec:
    """How one catalog target can be detected without executing it."""

    target_id: int
    modules: tuple[str, ...] = ()
    executables: tuple[str, ...] = ()
    env_var: str | None = None
    note: str | None = None

    @property
    def kind(self) -> ProbeKind:
        if self.modules and self.executables:
            return "python+executable"
        if self.modules:
            return "python"
        if self.executables:
            return "executable"
        return "none"


@dataclass(slots=True)
class ToolProbe:
    """Result of probing one catalog target."""

    target_id: int
    pillar: int
    name: str
    status: str
    kind: ProbeKind
    detail: str = ""
    path: str | None = None
    version: str | None = None
    modules: tuple[str, ...] = ()
    executables: tuple[str, ...] = ()
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.target_id,
            "pillar": self.pillar,
            "name": self.name,
            "status": self.status,
            "probe_kind": self.kind,
            "detail": self.detail,
            "path": self.path,
            "version": self.version,
            "modules": list(self.modules),
            "executables": list(self.executables),
            **self.extras,
        }


def _spec(
    target_id: int,
    *,
    modules: Iterable[str] = (),
    executables: Iterable[str] = (),
    env_var: str | None = None,
    note: str | None = None,
) -> ToolProbeSpec:
    return ToolProbeSpec(
        target_id=target_id,
        modules=tuple(modules),
        executables=tuple(executables),
        env_var=env_var,
        note=note,
    )


#: Deterministic probe definitions keyed by catalog id. Keep ids aligned with
#: ``targets.json``; :func:`load_probe_specs` validates the mapping.
PROBE_SPECS: tuple[ToolProbeSpec, ...] = (
    # Pillar 1 -- quantum chip layout & micro-primitives
    _spec(1, modules=("kqcircuits",)),
    _spec(2, modules=("qiskit_metal",)),
    _spec(3, modules=("pyEPR",)),
    _spec(4, modules=("circuitq",)),
    _spec(5, modules=("scqubits",)),
    _spec(6, modules=("SQcircuit",)),
    _spec(7, modules=("squadds",)),
    _spec(
        8,
        executables=("qeda",),
        env_var="TEXTLAYOUT_QEDA",
        note=(
            "Node.js qeda 0.4.1 CLI; installed isolated under "
            "$HOME/.cache/textlayout-qeda, see docs/integrations/plugins/008-qeda.json."
        ),
    ),
    _spec(9, modules=("pycqed",), env_var="TEXTLAYOUT_PYCQED"),
    _spec(10, modules=("qiskit_dynamics",), env_var="TEXTLAYOUT_QISKIT_DYNAMICS"),
    # Pillar 2 -- 2.5D/3D EM & multiphysics
    _spec(11, executables=("palace", "palace.exe"), env_var="TEXTLAYOUT_PALACE"),
    _spec(12, executables=("openEMS", "openEMS.exe"), env_var="TEXTLAYOUT_OPENEMS"),
    _spec(13, executables=("FasterCap", "fastercap", "FastCap"), env_var="TEXTLAYOUT_FASTERCAP"),
    _spec(14, executables=("fasthenry", "FastHenry2"), env_var="TEXTLAYOUT_FASTHENRY"),
    _spec(15, modules=("meep",), executables=("meep",), env_var="TEXTLAYOUT_MEEP"),
    _spec(16, modules=("gprMax",), executables=("gprmax",), env_var="TEXTLAYOUT_GPRMAX"),
    _spec(17, executables=("ElmerSolver", "ElmerGrid"), env_var="TEXTLAYOUT_ELMER"),
    _spec(18, executables=("ex1",), env_var="TEXTLAYOUT_MFEM"),
    _spec(
        19,
        modules=("bempp_cl",),
        executables=("bempp-smoke",),
        env_var="TEXTLAYOUT_BEMPP",
        note=(
            "BEMPP-cl 0.4.2 (MIT, pinned release v0.4.2, tag commit "
            "d4f23c4b77b4e86e0b2c9da42db39fea2995bb33); installed isolated "
            "under $HOME/.cache/textlayout-bempp, see "
            "docs/integrations/plugins/019-bempp.json; run through "
            "src/textlayout/solvers/bempp_adapter.py. The import name is "
            "bempp_cl, not bempp (the bare bempp name is the legacy 3.x "
            "line); the catalog spec originally said modules=('bempp',), "
            "corrected 2026-12-07. BEMPP ships no CLI, so the probe uses "
            "the bempp-smoke launcher created by the install."
        ),
    ),
    _spec(20, modules=("dolfinx", "dolfin"), executables=("fenicsx",), env_var="TEXTLAYOUT_FENICS"),
    # Pillar 3 -- RF network analysis
    _spec(21, modules=("skrf",), executables=("skrf",), env_var="TEXTLAYOUT_SCIKIT_RF"),
    _spec(22, executables=("qucs-s", "qucsator"), env_var="TEXTLAYOUT_QUCS"),
    _spec(23, modules=("qcodes",), env_var="TEXTLAYOUT_QCODES"),
    _spec(24, modules=("pyvisa",), env_var="TEXTLAYOUT_PYVISA"),
    _spec(25, modules=("pyvisa_py",), env_var="TEXTLAYOUT_PYVISA_PY"),
    _spec(
        26,
        modules=("NanoVNASaver",),
        executables=("NanoVNASaver", "nanovna-saver-smoke"),
        env_var="TEXTLAYOUT_NANOVNA_SAVER",
        note=(
            "NanoVNA-Saver 0.7.3 (GPL-3.0-or-later, pinned release v0.7.3, "
            "tag commit e2785672755e6b42e0a65ad61bd9994f8a3aa764); installed "
            "isolated under $HOME/.cache/textlayout-nanovna-saver, see "
            "docs/integrations/plugins/026-nanovna-saver.json; run through "
            "src/textlayout/solvers/nanovna_saver_adapter.py. The package "
            "__init__ imports the PySide6 Qt GUI app module, so the adapter "
            "never imports NanoVNASaver in repo code; the generated driver "
            "loads only the upstream Touchstone submodule (via find_spec) "
            "under the isolated venv python. The console script "
            "NanoVNASaver exists, but the probe also accepts the "
            "nanovna-saver-smoke launcher created by the install."
        ),
    ),
    _spec(27, modules=("pymeasure",), env_var="TEXTLAYOUT_PYMEASURE"),
    _spec(28, modules=("scipy",)),
    _spec(29, modules=("sympy",)),
    _spec(30, executables=("atlc",), env_var="TEXTLAYOUT_ATLC"),
    # Pillar 4 -- layout compilation & meshing
    _spec(31, modules=("gdsfactory",), env_var="TEXTLAYOUT_GDSFACTORY"),
    _spec(32, modules=("kfactory",)),
    _spec(33, modules=("klayout.db",), executables=("klayout", "klayout_app")),
    _spec(34, modules=("phidl",)),
    _spec(35, modules=("gdspy",)),
    _spec(36, modules=("shapely",)),
    _spec(37, modules=("pyclipper2",)),
    _spec(38, modules=("trimesh",)),
    _spec(39, modules=("gmsh",), executables=("gmsh", "gmsh.exe"), env_var="TEXTLAYOUT_GMSH"),
    _spec(40, modules=("OCC",), env_var="TEXTLAYOUT_OPENCASCADE"),
    # Pillar 5 -- superconducting / RSFQ SPICE
    _spec(41, executables=("josim-cli",), env_var="TEXTLAYOUT_JOSIM"),
    _spec(42, executables=("pscan2",), env_var="TEXTLAYOUT_PSCAN2"),
    _spec(43, executables=("wrspice", "wrspice.exe"), env_var="TEXTLAYOUT_WRSPICE"),
    _spec(44, executables=("xic", "xic.exe"), env_var="TEXTLAYOUT_XIC"),
    _spec(
        45,
        modules=("skidl",),
        executables=("skidl-smoke",),
        env_var="TEXTLAYOUT_SKIDL",
        note=(
            "SKiDL 3.0.0 (MIT, pinned release 3.0.0, tag commit "
            "babab55d4d953357dd3cb8e1a2519a751f3dfcd1); installed "
            "isolated under $HOME/.cache/textlayout-skidl, see "
            "docs/integrations/plugins/045-skidl.json; run through "
            "src/textlayout/solvers/skidl_adapter.py. The probe uses "
            "SKiDL's built-in Python symbol libraries (tool=SKIDL), "
            "so no KiCad install is needed; Part('Device', 'R') with "
            "the default tool=KICAD fails without KiCad's symbol "
            "files. The console script `skidl` exists, but the probe "
            "also accepts the skidl-smoke launcher created by the "
            "install."
        ),
    ),
    _spec(
        46,
        executables=("julia",),
        env_var="TEXTLAYOUT_JOSEPHSONCIRCUITS",
        note=(
            "JosephsonCircuits.jl 0.5.4 (MIT, pinned kpobrien/JosephsonCircuits.jl "
            "v0.5.4); Julia 1.10.10 installed isolated under "
            "$HOME/.cache/textlayout-josephsoncircuits, see "
            "docs/integrations/plugins/046-josephsoncircuits.json. The probe "
            "locates a julia executable only; package presence is verified at "
            "execution time by the adapter."
        ),
    ),
    _spec(
        47,
        modules=("openql",),
        executables=("openql-smoke",),
        env_var="TEXTLAYOUT_OPENQL",
        note=(
            "OpenQL 0.12.2 (Apache-2.0, pinned release 0.12.2, tag commit "
            "68d1516abd4345e934603b6e0ce13dd5aa7c0b3d); PyPI distribution "
            "qutechopenql, installed isolated under "
            "$HOME/.cache/textlayout-openql, see "
            "docs/integrations/plugins/047-openql.json; run through "
            "src/textlayout/solvers/openql_adapter.py. The probe compiles "
            "for the built-in cc_light platform architecture (the "
            "upstream getting_started.py example's config_cc_light.json "
            "is only the instruction table and the Platform constructor "
            "rejects it); the compiler emits cQASM 1.2 while the bundled "
            "cQasmReader accepts at most 1.1, so the round-trip "
            "normalizes the header and three gate names through the "
            "platform config's own name table. The console script "
            "`openql` does not exist, so the probe uses the openql-smoke "
            "launcher created by the install."
        ),
    ),
    _spec(
        48,
        modules=("qutip",),
        executables=("qutip-smoke",),
        env_var="TEXTLAYOUT_QUTIP",
        note=(
            "Pinned release 5.3.1 (qutip/qutip, BSD-3-Clause); probe runs "
            "the real mesolve+sesolve Rabi oscillation in the isolated venv. "
            "No qutip console script exists; the probe launcher prints the "
            "installed version."
        ),
    ),
    _spec(
        49,
        modules=("pygsti",),
        executables=("pygsti-smoke",),
        env_var="TEXTLAYOUT_PYGSTI",
        note=(
            "Pinned release 0.10.2 (sandialabs/pyGSTi, Apache-2.0); probe runs "
            "the real smq1Q_XY six-circuit ladder probabilities in the isolated venv. "
            "No pygsti console script exists; the probe launcher prints the "
            "installed version."
        ),
    ),
    _spec(
        50,
        modules=("mitiq",),
        executables=("mitiq-smoke",),
        env_var="TEXTLAYOUT_MITIQ",
        note=(
            "Pinned release 1.1.0 (unitaryfoundation/mitiq, GPL-3.0); probe runs "
            "the real ZNE <Z> for one X gate in the isolated venv. "
            "No mitiq console script exists; the probe launcher prints the "
            "installed version."
        ),
    ),
    # Pillar 6 -- analog / mixed-signal SPICE
    _spec(51, executables=("ngspice", "ngspice.exe"), env_var="TEXTLAYOUT_NGSPICE"),
    _spec(52, executables=("Xyce", "Xyce.exe"), env_var="TEXTLAYOUT_XYCE"),
    _spec(53, modules=("PySpice",)),
    _spec(
        54,
        executables=("openvaf-r", "openvaf-r.exe"),
        env_var="TEXTLAYOUT_OPENVAF",
        note=(
            "OpenVAF-reloaded v24.0.2mob CLI; installed isolated under "
            "$HOME/.cache/textlayout-openvaf, see docs/integrations/plugins/054-openvaf.json."
        ),
    ),
    _spec(
        55,
        executables=("xschem",),
        env_var="TEXTLAYOUT_XSCHEM",
        note=(
            "Xschem 3.4.7 schematic editor; installed isolated under "
            "$HOME/.cache/textlayout-xschem, see docs/integrations/plugins/055-xschem.json."
        ),
    ),
    _spec(
        56,
        executables=("spiceopus", "spiceopus.exe"),
        env_var="TEXTLAYOUT_SPICE_OPUS",
        note=(
            "SPICE OPUS 3.0 r407 console SPICE engine; installed isolated "
            "under $HOME/.cache/textlayout-spice-opus, see "
            "docs/integrations/plugins/056-spice-opus.json."
        ),
    ),
    _spec(
        57,
        modules=("ahkab",),
        note=(
            "Ahkab 0.18 pure-Python SPICE simulator; installed isolated under "
            "$HOME/.cache/textlayout-ahkab, see docs/integrations/plugins/057-ahkab.json."
        ),
    ),
    _spec(
        58,
        modules=("pycircuit",),
        note=(
            "PyCircuit circuit analysis environment (BSD-3-Clause, pinned master commit "
            "478ff7035ccd659ec60f9f97add9a68208c51c50); installed isolated under "
            "$HOME/.cache/textlayout-pycircuit-058, see docs/integrations/plugins/058-pycircuit.json."
        ),
    ),
    _spec(59, executables=("kicad-cli", "kicad"), env_var="TEXTLAYOUT_KICAD"),
    _spec(
        60,
        executables=("gnucap", "gnucap.exe"),
        env_var="TEXTLAYOUT_GNUCAP",
        note=(
            "GnuCAP pulse_evt 2026.12.03 (GNU Circuit Analysis Package, "
            "GPL-3.0-or-later, pinned commit "
            "dc8103a79e73a8f9507a100f24bd807b4cb5d77e); installed isolated "
            "under $HOME/.cache/textlayout-gnucap, see "
            "docs/integrations/plugins/060-gnucap.json."
        ),
    ),
    # Pillar 7 -- physical design & signoff
    _spec(
        61,
        executables=("openroad",),
        env_var="TEXTLAYOUT_OPENROAD",
        note=(
            "Isolated install via docs/integrations/plugins/061-openroad.json; "
            "run through src/textlayout/solvers/openroad_adapter.py"
        ),
    ),
    _spec(
        62,
        executables=("yosys",),
        env_var="TEXTLAYOUT_YOSYS",
        note=(
            "Yosys 0.71 (ISC, conda-forge build py312h51a3fdd_2, upstream "
            "v0.71 tag commit b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1); "
            "installed isolated under $HOME/.cache/textlayout-yosys, see "
            "docs/integrations/plugins/062-yosys.json; run through "
            "src/textlayout/solvers/yosys_adapter.py"
        ),
    ),
    _spec(
        63,
        executables=("magic",),
        env_var="TEXTLAYOUT_MAGIC",
        note=(
            "Magic VLSI 8.3.709 (UC Berkeley permissive licence, pinned commit "
            "6ca126a72484ac58d1a7116fe5a32ce162b9a15c); installed isolated "
            "under $HOME/.cache/textlayout-magic, see "
            "docs/integrations/plugins/063-magic.json; run through "
            "src/textlayout/solvers/magic_adapter.py"
        ),
    ),
    _spec(
        64,
        executables=("netgen",),
        env_var="TEXTLAYOUT_NETGEN",
        note=(
            "Netgen 1.5.334 (GPL-1.0-or-later, pinned commit "
            "676cca3747e60f730557f7037675ec7909770a9e); installed isolated "
            "under $HOME/.cache/textlayout-netgen, see "
            "docs/integrations/plugins/064-netgen.json; run through "
            "src/textlayout/solvers/netgen_adapter.py"
        ),
    ),
    _spec(
        65,
        executables=("verilator",),
        env_var="TEXTLAYOUT_VERILATOR",
        note=(
            "Verilator 5.054 (LGPL-3.0-only OR Artistic-2.0, conda-forge "
            "build py312pl5321h9d6c286_0, upstream v5.054 tag commit "
            "bbb60a403932a9f695cb6ff001ceb73de6ad9234); installed isolated "
            "under $HOME/.cache/textlayout-verilator, see "
            "docs/integrations/plugins/065-verilator.json; run through "
            "src/textlayout/solvers/verilator_adapter.py"
        ),
    ),
    _spec(
        66,
        modules=("siliconcompiler",),
        executables=("sc-show", "sc-install", "sc-config"),
        env_var="TEXTLAYOUT_SILICONCOMPILER",
        note=(
            "SiliconCompiler 0.39.1 (Apache-2.0, pinned release "
            "v0.39.1, tag commit "
            "8bab0064fc5f5790479b70b1ec8754f0bae6cdbd); installed isolated "
            "under $HOME/.cache/textlayout-siliconcompiler with Yosys "
            "0.71, OpenROAD 26Q4-3009-gd0bead1168, OpenSTA 3.2.0 and "
            "KLayout 0.30.14, see "
            "docs/integrations/plugins/066-siliconcompiler.json; run "
            "through src/textlayout/solvers/siliconcompiler_adapter.py; "
            "the old sc CLI does not exist in 0.39.1, so the probe "
            "uses the real console scripts sc-show / sc-install / "
            "sc-config"
        ),
    ),
    _spec(
        67,
        modules=("bag",),
        executables=("bag-smoke",),
        env_var="TEXTLAYOUT_BAG_FRAMEWORK",
        note=(
            "BAG Framework 2.0 (BSD-3-Clause, pinned master commit "
            "daf4b0aaa72f056c7b3c90a402812a07dba9b4d7, 2022-12-04, tarball "
            "sha256 "
            "752228274e193dada586be05f1ebf6bf03dd69e66ca3be373025d34853cbe588); "
            "installed isolated under "
            "$HOME/.cache/textlayout-bag-framework with gdspy 1.6.13 and "
            "setuptools 80.9.0 (pinned: BAG 2.0 imports pkg_resources), see "
            "docs/integrations/plugins/067-bag-framework.json; run through "
            "src/textlayout/solvers/bag_framework_adapter.py; BAG ships no "
            "CLI, so the probe uses the launcher bag-smoke created by the "
            "install script"
        ),
    ),
    _spec(
        68,
        executables=("LayoutAnalyzer",),
        env_var="TEXTLAYOUT_GDS2PARA",
        note=(
            "gds2Para 0.2 (GPL-2.0-only, pinned master commit "
            "974914e2e6349b9e18eef05642057a8b655efc59, 2026-11-28, tarball "
            "sha256 "
            "3afdd8f40413e9f4bc6473736bfee7d81919ab27a6ba9212f905b8b3a46fbb59); "
            "installed isolated under "
            "$HOME/.cache/textlayout-gds2parasitics with HYPRE 2.32.0, "
            "Limbo 3.3.0, Parser-SPEF master and Intel oneAPI MKL "
            "2026.2.2 (see docs/integrations/plugins/068-gds2parasitics.json); "
            "run through "
            "src/textlayout/solvers/gds2parasitics_adapter.py; gds2Para ships "
            "no Python module, so the probe uses the LayoutAnalyzer binary"
        ),
    ),
    _spec(
        69,
        executables=("skywater-pdk-smoke",),
        env_var="TEXTLAYOUT_SKYWATER_PDK",
        note=(
            "PDK data set, not an installable tool: SkyWater SKY130 "
            "(google/skywater-pdk main commit "
            "7198cf647113f56041e02abf3eb623692820c5e1, 2023-05-29, "
            "Apache-2.0) with the sky130_fd_sc_hd library at its "
            "recorded gitlink ac7fb61f06e6470b94e8afdf7c25268f62fbd7b1 "
            "(tarball sha256 "
            "c613384ff89ea065c0d91e31db223471d7d70e546f6972c3b96f2abb8e7a8faf); "
            "installed isolated under $HOME/.cache/textlayout-skywater-pdk, "
            "see docs/integrations/plugins/069-skywater-pdk.json; run "
            "through src/textlayout/solvers/skywater_pdk_adapter.py; the "
            "PDK ships no module or CLI, so the probe uses the "
            "skywater-pdk-smoke launcher created by the install script"
        ),
    ),
    _spec(
        70,
        executables=("gf180mcu-pdk-smoke",),
        env_var="TEXTLAYOUT_GF180MCU_PDK",
        note=(
            "PDK data set, not an installable tool: GlobalFoundries "
            "GF180MCU (google/gf180mcu-pdk main commit "
            "de3240d7529a6970437ac3344820aaae7839f215, 2023-05-31, "
            "Apache-2.0) with the gf180mcu_fd_sc_mcu7t5v0 library at "
            "its recorded gitlink 43beb45e4d323a76239de436db2df6732e9a689b "
            "(tarball sha256 "
            "0a758dfbc4d27537ac5b81ec7eda3de2e14f4b6a0154b47386412542caae3741); "
            "installed isolated under $HOME/.cache/textlayout-gf180mcu-pdk, "
            "see docs/integrations/plugins/070-gf180mcu-pdk.json; run "
            "through src/textlayout/solvers/gf180mcu_pdk_adapter.py; the "
            "PDK ships no module or CLI, so the probe uses the "
            "gf180mcu-pdk-smoke launcher created by the install script"
        ),
    ),
    # Pillar 8 -- AI placement & routing (research code bases)
    _spec(
        71,
        modules=("torch_geometric",),
        executables=("torch-geometric-smoke",),
        env_var="TEXTLAYOUT_TORCH_GEOMETRIC",
        note=(
            "PyTorch Geometric 2.8.1 (MIT, tag commit "
            "6bc98104b5a3472176a2bec4187a65f9fc429213, wheel sha256 "
            "b628de243c0893f3435b6eca9a7bbc07f3219293ed27c974b8929aaae42e65d0) "
            "on CPU torch 2.15.0+cpu; installed isolated under "
            "$HOME/.cache/textlayout-pytorch-geometric (see "
            "docs/integrations/plugins/071-pytorch-geometric.json); run "
            "through src/textlayout/solvers/torch_geometric_adapter.py"
        ),
    ),
    _spec(
        72,
        modules=("dgl",),
        executables=("dgl-smoke",),
        env_var="TEXTLAYOUT_DGL",
        note=(
            "DGL 2.3.0 (Apache-2.0, tag commit "
            "4aa02d855c2bc83a6e91034a737c90b7b87eff97, conda-forge build "
            "py312h0c974e3_0 sha256 "
            "3ff32d08675a31cfab8ba6e4398c78163cab4b786c55619fa252a2214ba6ece7; "
            "upstream 2.4.0 has no installable Linux wheel) on CPU pytorch "
            "2.3.1; installed isolated under $HOME/.cache/textlayout-dgl "
            "(see docs/integrations/plugins/072-dgl.json); run through "
            "src/textlayout/solvers/dgl_adapter.py"
        ),
    ),
    _spec(73, modules=("networkx",)),
    _spec(74, modules=("optuna",)),
    _spec(
        75,
        modules=("botorch",),
        executables=("botorch-smoke",),
        env_var="TEXTLAYOUT_BOTORCH",
        note=(
            "BoTorch 0.18.1 (MIT, pinned release v0.18.1, tag commit "
            "cd0249c60b2a81af0d91b5e7d462ef6f574fceec); installed isolated "
            "under $HOME/.cache/textlayout-botorch, see "
            "docs/integrations/plugins/075-botorch.json; run through "
            "src/textlayout/solvers/botorch_adapter.py. BoTorch ships no "
            "CLI, so the probe uses the botorch-smoke launcher."
        ),
    ),
    _spec(
        76,
        executables=("genai-pd-bench-smoke",),
        env_var="TEXTLAYOUT_GENAI_PD_BENCH",
        note=(
            "Benchmark data set, not an installable tool: pinned main commit "
            "01e3aa194ec190fddf838010cdce81313dc7b8fb (2024-10-05, Apache-2.0, "
            "tarball sha256 "
            "5bad185e2ec4f5ae385d7d7713bbddebffd19a52b8ef12c6ffb45027f8e51f84); "
            "installed isolated under "
            "$HOME/.cache/textlayout-generative-ai-physical-design-benchmark "
            "with gdspy 1.6.13, numpy 2.0.0 and PyYAML 6.0.1, see "
            "docs/integrations/plugins/076-generative-ai-physical-design-benchmark.json; "
            "run through "
            "src/textlayout/solvers/generative_ai_physical_design_benchmark_adapter.py; "
            "the benchmark ships no module or CLI, so the probe uses the "
            "genai-pd-bench-smoke launcher created by the install script"
        ),
    ),
    _spec(
        77,
        modules=("jax",),
        executables=("jax-smoke",),
        env_var="TEXTLAYOUT_JAX",
        note=(
            "JAX 0.12.1 (Apache-2.0, pinned release jax-v0.12.1, tag commit "
            "f89b64d60e936e8612f15d8d5dd0c0003d5007fb); installed isolated "
            "under $HOME/.cache/textlayout-jax, see "
            "docs/integrations/plugins/077-jax.json; run through "
            "src/textlayout/solvers/jax_adapter.py. JAX ships no CLI, so "
            "the probe uses the jax-smoke launcher created by the install."
        ),
    ),
    _spec(
        78,
        modules=("stable_baselines3",),
        executables=("stable-baselines3-smoke",),
        env_var="TEXTLAYOUT_STABLE_BASELINES3",
        note=(
            "Stable Baselines3 2.9.2 (MIT, pinned release v2.9.2, tag commit "
            "0cdcd200deef06b9ad0af72f6ddfb07c06c6df39); installed isolated "
            "under $HOME/.cache/textlayout-stable-baselines3, see "
            "docs/integrations/plugins/078-stable-baselines3.json; run "
            "through src/textlayout/solvers/stable_baselines3_adapter.py. "
            "SB3 ships no CLI, so the probe uses the "
            "stable-baselines3-smoke launcher."
        ),
    ),
    _spec(
        79,
        modules=("outlines",),
        executables=("outlines-smoke",),
        env_var="TEXTLAYOUT_OUTLINES",
        note=(
            "Pinned release 1.3.3 (dottxt-ai/outlines, Apache-2.0); probe runs "
            "the real JsonSchema constraint and outlines_core FSM guide over a "
            "layout-DSL fragment schema in the isolated venv, with no language "
            "model and no API key. No outlines console script is used; the "
            "probe launcher prints the installed version."
        ),
    ),
    _spec(80, modules=("dspy",)),
    # Pillar 9 -- interoperability, standards & tool bridges
    _spec(81, modules=("pyarrow",)),
    _spec(
        82,
        executables=("sta",),
        env_var="TEXTLAYOUT_OPENSTA",
        note=(
            "OpenSTA 3.2.0 (GPL-3.0, external process only, pinned commit "
            "e58fa374ef29a4abe9ac9f4f297631fa100abf5b); installed isolated "
            "under $HOME/.cache/textlayout-opensta, see "
            "docs/integrations/plugins/082-opensta.json; run through "
            "src/textlayout/solvers/opensta_adapter.py"
        ),
    ),
    _spec(83, modules=("pyverilog",)),
    _spec(
        84,
        executables=("surelog",),
        env_var="TEXTLAYOUT_SURELOG",
        note=(
            "Surelog 1.96 (Apache-2.0, conda-forge build py312he23b093_0, "
            "package sha256 "
            "a49caf35a3855dfbf248fc7186b64f26189cbf4acc504305719c5a83a44741e4, "
            "upstream tag v1.96 commit "
            "448c7fe960c56dc5293d9428a9b384e214f61bac); installed isolated under "
            "$HOME/.cache/textlayout-surelog (see "
            "docs/integrations/plugins/084-surelog.json); run through "
            "src/textlayout/solvers/surelog_adapter.py as an external process"
        ),
    ),
    _spec(
        85,
        executables=("uhdm-dump",),
        env_var="TEXTLAYOUT_UHDM",
        note=(
            "UHDM 1.96 (Apache-2.0, conda-forge build hacd6ef6_0, "
            "package sha256 "
            "9c15d4e7abb2b1cecbfa5b50b306e9912d016b822f39fa17ce7f1698908423d5, "
            "upstream tag v1.96 commit "
            "1712d24e31ba512b9ee27e5cb8316dd754f80778); installed isolated under "
            "$HOME/.cache/textlayout-uhdm (see "
            "docs/integrations/plugins/085-uhdm.json); run through "
            "src/textlayout/solvers/uhdm_adapter.py as external processes; "
            "the conda package provides no Python module, so the probe "
            "uses the uhdm-dump binary"
        ),
    ),
    _spec(86, modules=("ezdxf",)),
    _spec(87, modules=("stl",)),
    _spec(
        88,
        modules=("mcp",),
        executables=("mcp-python-sdk-smoke",),
        env_var="TEXTLAYOUT_MCP_PYTHON_SDK",
        note=(
            "MCP Python SDK 2.3.0 (MIT, pinned release v2.3.0, tag commit "
            "2118f14f8a19bc158d8a1cf90af58d85d187f849); installed "
            "isolated under $HOME/.cache/textlayout-mcp-python-sdk, see "
            "docs/integrations/plugins/088-mcp-python-sdk.json; run through "
            "src/textlayout/solvers/mcp_python_sdk_adapter.py. The core "
            "dependency is mcp 1.27.2 (v1 FastMCP API), so module presence "
            "alone does not prove the pinned v2 install; the adapter "
            "version-gates on 2.3.0 and the probe also accepts the "
            "mcp-python-sdk-smoke launcher created by the install."
        ),
    ),
    _spec(89, modules=("grpc",)),
    _spec(90, modules=("zmq",)),
    # Pillar 10 -- visualisation & diagnostics
    _spec(91, modules=("pyvista",)),
    _spec(92, modules=("meshio",)),
    _spec(93, modules=("mayavi",)),
    _spec(94, modules=("vispy",)),
    _spec(95, modules=("plotly",)),
    _spec(96, modules=("rich",)),
    _spec(97, modules=("langgraph",)),
    _spec(98, modules=("h5py",)),
    _spec(99, modules=("zarr",)),
    _spec(100, modules=("netron",)),
)


def load_probe_specs() -> dict[int, ToolProbeSpec]:
    """Return probe specs keyed by catalog id, validated against the catalog."""
    specs = {spec.target_id: spec for spec in PROBE_SPECS}
    if len(specs) != len(PROBE_SPECS):
        raise ValueError("duplicate probe spec ids")
    catalog_ids = {target.id for target in load_targets()}
    if set(specs) != catalog_ids:
        missing = sorted(catalog_ids - set(specs))
        extra = sorted(set(specs) - catalog_ids)
        raise ValueError(f"probe specs out of sync with catalog: missing={missing} extra={extra}")
    return specs


def tool_cache_roots(home: Path | None = None) -> list[Path]:
    """Directories where compiled tools may live outside the Python tree.

    Order: ``$TEXTLAYOUT_TOOLS_DIR`` or ``<repo>/.tools``, then every
    ``$HOME/.cache/textlayout-*`` directory (sorted for determinism).
    """
    roots: list[Path] = []
    override = os.environ.get("TEXTLAYOUT_TOOLS_DIR")
    roots.append(Path(override) if override else repository_root() / ".tools")
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or (home or Path.home()) / ".cache")
    try:
        roots.extend(sorted(p for p in cache_home.glob("textlayout-*") if p.is_dir()))
    except OSError:
        pass
    return roots


def _locate_executable(
    names: tuple[str, ...], env_var: str | None, roots: list[Path]
) -> tuple[str | None, str | None]:
    """Return ``(path, problem)``; ``problem`` is set when a located path is unusable."""
    if env_var:
        explicit = os.environ.get(env_var)
        if explicit:
            candidate = Path(explicit).expanduser()
            if candidate.is_file():
                return str(candidate.resolve()), None
            if candidate.is_dir():
                # Directory form: an install prefix, e.g.
                # $TEXTLAYOUT_JOSEPHSONCIRCUITS naming the isolated
                # JosephsonCircuits.jl prefix whose binary lives at
                # <prefix>/julia-*/bin/julia. Search the same layout the
                # adapter discovers, so diagnostics do not report a
                # working installation as broken (Codex P2, PR #135).
                for name in names:
                    for pattern in (f"*/bin/{name}", f"bin/{name}"):
                        for found in sorted(candidate.glob(pattern)):
                            try:
                                if found.is_file() and os.access(found, os.X_OK):
                                    return str(found.resolve()), None
                            except OSError:
                                continue
                return (
                    None,
                    f"{env_var}={explicit!r} names a directory with no "
                    f"executable {names[0]!r} under it",
                )
            resolved = shutil.which(explicit)
            if resolved:
                return resolved, None
            return None, f"{env_var}={explicit!r} does not resolve to an executable"
    for name in names:
        resolved = shutil.which(name)
        if resolved:
            return resolved, None
    for root in roots:
        if not root.is_dir():
            continue
        for name in names:
            patterns = (name, f"*/{name}", f"*/bin/{name}", f"*/*/{name}")
            for pattern in patterns:
                for candidate in sorted(root.glob(pattern)):
                    try:
                        if candidate.is_file() and os.access(candidate, os.X_OK):
                            return str(candidate), None
                    except OSError:
                        continue
    return None, None


def _module_version(name: str) -> str | None:
    try:
        module = importlib.import_module(name.split(".", 1)[0])
    except Exception:  # noqa: BLE001 - version is advisory only
        return None
    version = getattr(module, "__version__", None)
    return str(version) if version is not None else None


def _env_module_origin(name: str, env_var: str | None) -> Path | None:
    """Locate ``name`` under the ``env_var`` package-path override, or None.

    The override may name the package directory itself
    (``.../pyvisa_py``), an import root containing it
    (``.../site-packages`` or an isolated install directory), or an
    install prefix whose ``lib/python*/site-packages`` contains it.
    This mirrors the adapters' discovery so ``textlayout doctor``
    honors the same override the adapter does (Codex P2, PR #125):
    previously only the executable branch read ``spec.env_var``, so
    a module-only target installed outside ``sys.path`` reported
    MISSING even with the override set.
    """

    if not env_var:
        return None
    explicit = os.environ.get(env_var)
    if not explicit:
        return None
    candidate = Path(explicit).expanduser()
    top = name.split(".", 1)[0]
    direct = [
        candidate / "__init__.py" if candidate.name == top else None,
        candidate / top / "__init__.py",
    ]
    for origin in direct:
        if origin is not None and origin.is_file():
            return origin.resolve()
    if candidate.is_dir():
        for pattern in (
            f"lib/python*/site-packages/{top}/__init__.py",
            f"*/lib/python*/site-packages/{top}/__init__.py",
            f"*/{top}/__init__.py",
        ):
            for origin in sorted(candidate.glob(pattern)):
                if origin.is_file():
                    return origin.resolve()
    return None


def _probe_modules(
    modules: tuple[str, ...],
    *,
    import_modules: bool,
    env_var: str | None = None,
) -> ToolProbe | None:
    """Return a partial probe for the first locatable module, or ``None``."""
    for name in modules:
        env_origin = _env_module_origin(name, env_var)
        if env_origin is not None:
            origin_str = str(env_origin)
            if not import_modules:
                return ToolProbe(
                    0, 0, "", FOUND, "python",
                    f"module {name} located via {env_var}", origin_str,
                )
            root = str(env_origin.parent.parent)
            while root in sys.path:
                sys.path.remove(root)
            sys.path.insert(0, root)
            top = name.split(".", 1)[0]
            prefix = root + os.sep
            for cached in list(sys.modules):
                if cached != top and not cached.startswith(top + "."):
                    continue
                module = sys.modules.get(cached)
                cached_origin = getattr(module, "__file__", None)
                if cached_origin is None or not str(Path(cached_origin).resolve()).startswith(prefix):
                    del sys.modules[cached]
            try:
                importlib.import_module(name)
            except Exception as exc:  # noqa: BLE001 - report import failure honestly
                return ToolProbe(
                    0, 0, "", BROKEN, "python",
                    f"import {name}: {type(exc).__name__}: {exc}", origin_str,
                )
            return ToolProbe(
                0, 0, "", FOUND, "python",
                f"module {name} imported via {env_var}", origin_str,
                _module_version(name),
            )
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError:
            # Dotted name whose parent package is absent: plainly not installed.
            continue
        except (ImportError, ValueError, AttributeError) as exc:
            return ToolProbe(0, 0, "", BROKEN, "python", f"find_spec({name!r}) raised {exc}")
        if spec is None:
            continue
        origin = spec.origin if spec.origin not in (None, "namespace") else None
        if not import_modules:
            return ToolProbe(0, 0, "", FOUND, "python", f"module {name} located", origin)
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - report import failure honestly
            return ToolProbe(
                0, 0, "", BROKEN, "python", f"import {name}: {type(exc).__name__}: {exc}", origin
            )
        return ToolProbe(
            0, 0, "", FOUND, "python", f"module {name} imported", origin, _module_version(name)
        )
    return None


def probe_target(
    target: IntegrationTarget,
    spec: ToolProbeSpec,
    *,
    import_modules: bool = False,
    roots: list[Path] | None = None,
) -> ToolProbe:
    """Probe one target. Never raises; failures are reported as ``BROKEN``."""
    roots = tool_cache_roots() if roots is None else roots
    base = ToolProbe(
        target_id=target.id,
        pillar=target.pillar,
        name=target.name,
        status=NOT_PROBED,
        kind=spec.kind,
        detail=spec.note or "no deterministic probe defined",
        modules=spec.modules,
        executables=spec.executables,
    )
    if spec.kind == "none":
        return base

    module_result = (
        _probe_modules(spec.modules, import_modules=import_modules, env_var=spec.env_var)
        if spec.modules
        else None
    )
    if module_result is not None:
        base.status = module_result.status
        base.detail = module_result.detail
        base.path = module_result.path
        base.version = module_result.version
        if base.status == FOUND or not spec.executables:
            return base

    if spec.executables:
        path, problem = _locate_executable(spec.executables, spec.env_var, roots)
        if path is not None:
            base.status = FOUND
            base.detail = f"executable {path}"
            base.path = path
            return base
        if problem:
            base.status = BROKEN
            base.detail = problem
            return base

    if base.status == NOT_PROBED:
        base.status = MISSING
        base.detail = "not located on PATH, .tools, or $HOME/.cache/textlayout-*"
        if spec.modules:
            base.detail = f"module(s) {', '.join(spec.modules)} not importable; " + base.detail
    return base


def probe_inventory(
    *, import_modules: bool = False, roots: list[Path] | None = None
) -> list[ToolProbe]:
    """Probe every catalog target in id order."""
    specs = load_probe_specs()
    roots = tool_cache_roots() if roots is None else roots
    return [
        probe_target(target, specs[target.id], import_modules=import_modules, roots=roots)
        for target in load_targets()
    ]


def summarize_inventory(probes: Iterable[ToolProbe]) -> dict[str, Any]:
    """Aggregate counts per status and per pillar for reports."""
    items = list(probes)
    by_status: dict[str, int] = {FOUND: 0, MISSING: 0, BROKEN: 0, NOT_PROBED: 0}
    by_pillar: dict[int, dict[str, int]] = {}
    for probe in items:
        by_status[probe.status] = by_status.get(probe.status, 0) + 1
        pillar = by_pillar.setdefault(probe.pillar, dict.fromkeys(by_status, 0))
        pillar[probe.status] = pillar.get(probe.status, 0) + 1
    return {
        "schema": INVENTORY_SCHEMA,
        "total": len(items),
        "by_status": by_status,
        "by_pillar": {str(k): v for k, v in sorted(by_pillar.items())},
        "found": [probe.name for probe in items if probe.status == FOUND],
        "broken": [probe.name for probe in items if probe.status == BROKEN],
    }


__all__ = [
    "BROKEN",
    "FOUND",
    "INVENTORY_SCHEMA",
    "MISSING",
    "NOT_PROBED",
    "PROBE_SPECS",
    "ToolProbe",
    "ToolProbeSpec",
    "load_probe_specs",
    "probe_inventory",
    "probe_target",
    "summarize_inventory",
    "tool_cache_roots",
]
