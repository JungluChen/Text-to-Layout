"""Typed UHDM adapter: design-tree construct/save/restore probe.

UHDM (``github.com/chipsalliance/UHDM``, Apache-2.0) is the
Universal Hardware Data Model: a complete modelling of the IEEE
SystemVerilog object model with a VPI interface, elaborator,
serialization, visitor and listener, used as the compiled
interchange format between SystemVerilog tools.  It is checklist
item #085 (pillar 9, interoperability/tool bridges) and pairs with
#084 Surelog, which writes UHDM databases.  UHDM is only ever used
through separate external processes with file exchange: a small
C++ probe program compiled against the installed headers/library
inside the probe output directory, plus the installed
``uhdm-hier``/``uhdm-dump`` tools.  Nothing is linked into,
vendored by, or redistributed with this repository; attribution is
recorded in ``THIRD_PARTY_NOTICES.md``.

Install: the pinned install is the conda-forge package
``uhdm 1.96 hacd6ef6_0`` (upstream tag ``v1.96``, commit
``1712d24e31ba512b9ee27e5cb8316dd754f80778``; ``.conda`` sha256
``9c15d4e7abb2b1cecbfa5b50b306e9912d016b822f39fa17ce7f1698908423d5``,
verified against the conda-forge package metadata) plus the
conda-forge C++ compiler, created by sha256-verified micromamba
into the isolated prefix ``$HOME/.cache/textlayout-uhdm`` -- no
apt, no sudo, no system paths; see ``docs/integrations/uhdm.md``
and ``docs/integrations/plugins/085-uhdm.json``.

The bounded scope is one deterministic design tree, mirroring the
#084 probe design: design ``work@top``, top module ``top`` with two
``leaf`` children (``u_add1``, ``u_add2``), each with ports
``a``/``b`` (input) and ``y`` (output).  Counting by hand: 1
design, 1 top module, 2 child instances, 3 instances in the
hierarchy tree, 6 ports (4 input, 2 output).  The adapter builds
the tree with the UHDM Serializer API, saves it, restores it in a
fresh process and traverses it through the VPI interface, and
independently re-reads the saved file with ``uhdm-hier``; every
count and name must match exactly (integer counts, zero
tolerance).  The gate is proved non-vacuous by a truncated-file
control (restore fails with ``RESTORE_FAILED`` and exit 3; see the
reference-comparison evidence) and by tampered-output tests.
Elaboration of restored designs, listeners/visitors, synthesis
subset, Surelog-produced databases beyond the paired design shape,
and any full-data-model claim are out of scope.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

UHDM_SOURCE = "https://github.com/chipsalliance/UHDM"
UHDM_LICENSE = "Apache-2.0"
UHDM_ENV_VAR = "TEXTLAYOUT_UHDM"
UHDM_CACHE_DIRNAME = "textlayout-uhdm"
#: Pinned conda-forge build of upstream tag v1.96.
UHDM_VERSION = "1.96"
UHDM_COMMIT = "1712d24e31ba512b9ee27e5cb8316dd754f80778"
UHDM_CONDA_BUILD = "hacd6ef6_0"
UHDM_PACKAGE_URL = "https://conda.anaconda.org/conda-forge/linux-64/uhdm-1.96-hacd6ef6_0.conda"
UHDM_PACKAGE_SHA256 = "9c15d4e7abb2b1cecbfa5b50b306e9912d016b822f39fa17ce7f1698908423d5"
UHDM_PACKAGE_BYTES = 1798815

EVIDENCE_SCHEMA = "textlayout.uhdm-evidence.v1"
RUN_SCHEMA = "textlayout.uhdm-run.v1"
INPUT_SCHEMA = "textlayout.uhdm-smoke-input.v1"

SOURCE_FILE = "uhdm_probe.cpp"
PROBE_BINARY = "uhdm_probe"
UHDM_FILE = "probe.uhdm"
RUN_RECORD_FILE = "uhdm_run.json"
INPUT_FILE = "uhdm_smoke_input.json"
BUILD_STDOUT_FILE = "uhdm-build.stdout.txt"
READ_STDOUT_FILE = "uhdm-read.stdout.txt"
HIER_STDOUT_FILE = "uhdm-hier.stdout.txt"
STDERR_FILE = "uhdm.stderr.txt"

#: Hand-counted probe truth: design work@top, top module ``top``,
#: leaf children u_add1/u_add2, each with ports a/b in and y out.
EXPECTED_DESIGN = "work@top"
EXPECTED_TOP = "top"
EXPECTED_CHILDREN = ("u_add1", "u_add2")
EXPECTED_CHILD_DEF = "leaf"
EXPECTED_PORTS = (
    ("u_add1", "a", 1),
    ("u_add1", "b", 1),
    ("u_add1", "y", 2),
    ("u_add2", "a", 1),
    ("u_add2", "b", 1),
    ("u_add2", "y", 2),
)
EXPECTED_INSTANCES = 3  # top + u_add1 + u_add2 in the hierarchy tree
EXPECTED_HIERARCHY = ("top", "top.u_add1", "top.u_add2")
#: Counts are exact integers; a 1% comparison band still rejects
#: any off-by-one count (33% error) while admitting the exact 3.
GATE_TOLERANCE_PCT = 1.0

CPP_SOURCE = r"""
// Fixed Text-to-Layout UHDM probe (#085): construct/save/restore.
// Design work@top: top module with leaf children u_add1/u_add2,
// each with ports a/b (input, dir=1) and y (output, dir=2).
#include <iostream>
#include <string>
#include <utility>
#include <vector>
#include "uhdm/uhdm.h"
using namespace UHDM;
static void print_designs(const std::vector<vpiHandle>& designs) {
  for (vpiHandle dh : designs) {
    std::cout << "DESIGN " << vpi_get_str(vpiName, dh) << "\n";
    vpiHandle itr = vpi_iterate(uhdmallModules, dh);
    if (itr) {
      while (vpiHandle top = vpi_scan(itr)) {
        std::cout << "TOP " << vpi_get_str(vpiDefName, top) << " "
                  << vpi_get_str(vpiFullName, top) << "\n";
        vpiHandle mitr = vpi_iterate(vpiModule, top);
        if (mitr) {
          while (vpiHandle child = vpi_scan(mitr)) {
            std::cout << "CHILD " << vpi_get_str(vpiName, child) << " "
                      << vpi_get_str(vpiDefName, child) << "\n";
            vpiHandle pitr = vpi_iterate(vpiPort, child);
            if (pitr) {
              while (vpiHandle port = vpi_scan(pitr)) {
                std::cout << "PORT " << vpi_get_str(vpiName, child) << "."
                          << vpi_get_str(vpiName, port)
                          << " dir=" << vpi_get(vpiDirection, port) << "\n";
              }
            }
          }
        }
      }
    }
  }
}
int main(int argc, char** argv) {
  if (argc != 3) {
    std::cerr << "usage: uhdm_probe build|read file.uhdm\n";
    return 2;
  }
  std::string mode = argv[1];
  std::string file = argv[2];
  Serializer serializer;
  if (mode == "build") {
    design* d = serializer.MakeDesign();
    d->VpiName("work@top");
    module_inst* top = serializer.MakeModule_inst();
    top->VpiTopModule(true);
    top->VpiDefName("top");
    top->VpiName("top");
    top->VpiFullName("work@top");
    top->VpiParent(d);
    auto* children = serializer.MakeModule_instVec();
    for (const char* name : {"u_add1", "u_add2"}) {
      module_inst* leaf = serializer.MakeModule_inst();
      leaf->VpiDefName("leaf");
      leaf->VpiName(name);
      leaf->VpiParent(top);
      leaf->VpiFullName(std::string("work@top.") + name);
      auto* ports = serializer.MakePortVec();
      for (auto [pname, dir] :
           {std::pair{"a", vpiInput}, {"b", vpiInput}, {"y", vpiOutput}}) {
        port* p = serializer.MakePort();
        p->VpiName(pname);
        p->VpiDirection(dir);
        p->VpiParent(leaf);
        ports->push_back(p);
      }
      leaf->Ports(ports);
      children->push_back(leaf);
    }
    top->Modules(children);
    auto* all = serializer.MakeModule_instVec();
    all->push_back(top);
    d->AllModules(all);
    auto* tops = serializer.MakeModule_instVec();
    tops->push_back(top);
    d->TopModules(tops);
    std::vector<vpiHandle> designs{serializer.MakeUhdmHandle(uhdmdesign, d)};
    print_designs(designs);
    serializer.Save(file);
    std::cout << "SAVED " << file << "\n";
    return 0;
  }
  if (mode == "read") {
    std::vector<vpiHandle> designs;
    try {
      designs = serializer.Restore(file);
    } catch (const std::exception& e) {
      std::cout << "RESTORE_FAILED " << e.what() << "\n";
      return 3;
    }
    print_designs(designs);
    std::cout << "RESTORED " << designs.size() << "\n";
    return designs.empty() ? 1 : 0;
  }
  return 2;
}
""".lstrip("\n")

_DESIGN_RE = re.compile(r"^DESIGN\s+(\S+)$", re.M)
_TOP_RE = re.compile(r"^TOP\s+(\S+)\s+(\S+)$", re.M)
_CHILD_RE = re.compile(r"^CHILD\s+(\S+)\s+(\S+)$", re.M)
_PORT_RE = re.compile(r"^PORT\s+(\S+)\.(\S+)\s+dir=(\d+)$", re.M)
_RESTORED_RE = re.compile(r"^RESTORED\s+(\d+)$", re.M)


def parse_probe_output(text: str) -> dict[str, Any]:
    """Extract design tree names/counts from probe build/read output."""

    designs = _DESIGN_RE.findall(text)
    tops = _TOP_RE.findall(text)
    children = _CHILD_RE.findall(text)
    ports = [(child, name, int(direction)) for child, name, direction in _PORT_RE.findall(text)]
    restored = _RESTORED_RE.search(text)
    return {
        "designs": designs,
        "tops": [name for name, _full in tops],
        "children": [name for name, _defn in children],
        "child_defs": [defn for _name, defn in children],
        "ports": ports,
        "restored": int(restored.group(1)) if restored else None,
        "restore_failed": "RESTORE_FAILED" in text,
    }


def parse_hier_output(text: str) -> dict[str, Any]:
    """Extract the instance tree from ``uhdm-hier`` output."""

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    design = None
    hierarchy: list[str] = []
    in_tree = False
    for line in lines:
        if line.startswith("Design name:"):
            design = line.split(":", 1)[1].strip()
        elif line == "Instance tree:":
            in_tree = True
        elif in_tree:
            hierarchy.append(line)
    return {"design": design, "hierarchy": hierarchy, "instances": len(hierarchy)}


class UhdmInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    design: str = EXPECTED_DESIGN
    top_module: str = EXPECTED_TOP
    children: tuple[str, ...] = EXPECTED_CHILDREN
    expected_instances: int = EXPECTED_INSTANCES
    expected_ports: int = len(EXPECTED_PORTS)
    source_file: str = SOURCE_FILE
    uhdm_file: str = UHDM_FILE
    run_record: str = RUN_RECORD_FILE


def default_input() -> UhdmInput:
    return UhdmInput()


class UhdmRunAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version_ok: bool
    designs: list[str]
    children: list[str]
    ports: int
    input_ports: int
    output_ports: int
    hierarchy: list[str]
    instances: int
    uhdm_bytes: int | None
    uhdm_sha256_ok: bool
    all_gates_pass: bool


def assess_uhdm_run(
    record: dict[str, Any],
    build_text: str,
    read_text: str,
    hier_text: str,
    uhdm_path: str | Path,
) -> UhdmRunAssessment:
    """Recompute every gate from retained outputs, never trusted."""

    version_ok = record.get("uhdm_version") == UHDM_VERSION and record.get("return_code") == 0
    built = parse_probe_output(build_text)
    restored = parse_probe_output(read_text)
    hier = parse_hier_output(hier_text)
    path = Path(uhdm_path)
    uhdm_bytes = path.stat().st_size if path.is_file() else None
    uhdm_sha256_ok = bool(
        uhdm_bytes
        and record.get("uhdm_bytes") == uhdm_bytes
        and record.get("uhdm_sha256") == _sha256(path)
    )
    expected_ports = list(EXPECTED_PORTS)
    tree_ok = (
        built["designs"] == [EXPECTED_DESIGN]
        and restored["designs"] == [EXPECTED_DESIGN]
        and restored["tops"] == [EXPECTED_TOP]
        and built["children"] == list(EXPECTED_CHILDREN)
        and restored["children"] == list(EXPECTED_CHILDREN)
        and restored["child_defs"] == [EXPECTED_CHILD_DEF, EXPECTED_CHILD_DEF]
        and built["ports"] == expected_ports
        and restored["ports"] == expected_ports
        and restored["restored"] == 1
        and not restored["restore_failed"]
    )
    hier_ok = hier["design"] == EXPECTED_DESIGN and hier["hierarchy"] == list(EXPECTED_HIERARCHY)
    all_pass = bool(version_ok and tree_ok and hier_ok and uhdm_sha256_ok)
    return UhdmRunAssessment(
        version_ok=version_ok,
        designs=restored["designs"],
        children=restored["children"],
        ports=len(restored["ports"]),
        input_ports=sum(1 for _c, _n, d in restored["ports"] if d == 1),
        output_ports=sum(1 for _c, _n, d in restored["ports"] if d == 2),
        hierarchy=hier["hierarchy"],
        instances=hier["instances"],
        uhdm_bytes=uhdm_bytes,
        uhdm_sha256_ok=uhdm_sha256_ok,
        all_gates_pass=all_pass,
    )


def _candidate_from_value(value: str | None) -> Path | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if candidate.is_dir():
        for relative in (Path("bin") / "uhdm-dump", Path("uhdm-dump")):
            exe = candidate / relative
            if exe.is_file():
                return exe.resolve()
    return None


def discover_uhdm(explicit: str | None = None) -> str | None:
    """Locate the uhdm-dump executable without executing it."""

    found = _candidate_from_value(explicit)
    if found is not None:
        return str(found)
    if explicit:
        return None
    found = _candidate_from_value(os.environ.get(UHDM_ENV_VAR))
    if found is not None:
        return str(found)
    for root in tool_cache_roots():
        # Only the dedicated prefix counts: other tools' prefixes
        # (e.g. textlayout-surelog) also contain uhdm-dump.
        if root.name != UHDM_CACHE_DIRNAME:
            continue
        for relative in (Path("bin") / "uhdm-dump", Path("uhdm-dump")):
            exe = root / relative
            if exe.is_file():
                return str(exe.resolve())
    on_path = shutil.which("uhdm-dump")
    return str(Path(on_path).resolve()) if on_path else None


def uhdm_version(explicit: str | None = None) -> str | None:
    exe = discover_uhdm(explicit)
    if exe is None:
        return None
    try:
        completed = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"(\d+\.\d+)", completed.stdout + completed.stderr)
    return match.group(1) if match else None


def uhdm_available(explicit: str | None = None) -> bool:
    return uhdm_version(explicit) == UHDM_VERSION


def _prefix_of(exe: str) -> Path:
    path = Path(exe)
    return path.parent.parent if path.parent.name == "bin" else path.parent


def _compiler(prefix: Path) -> str | None:
    for name in ("x86_64-conda-linux-gnu-g++", "g++", "c++"):
        candidate = prefix / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return shutil.which("g++") or shutil.which("c++")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class UhdmAdapter:
    """Fixed-probe UHDM adapter satisfying ``SolverAdapter``."""

    name: str = "uhdm"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_uhdm(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return uhdm_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except (FileExistsError, OSError) as exc:
            return SimulationResult(
                status="failed",
                solver="uhdm",
                readiness_level=0,
                reason=f"UHDM probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.source_file).write_text(CPP_SOURCE, encoding="utf-8")
        payload = out / INPUT_FILE
        payload.write_text(
            json.dumps(
                {"schema": INPUT_SCHEMA, **inputs.model_dump(mode="json")},
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        return SimulationResult(
            status="prepared",
            solver="uhdm",
            readiness_level=2,
            reason="UHDM design-tree probe inputs prepared; no run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "source": str(out / inputs.source_file),
            },
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="uhdm",
                readiness_level=prepared.readiness_level,
                reason="Prepared UHDM run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="uhdm",
                readiness_level=prepared.readiness_level,
                reason="UHDM 1.96 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            exe = discover_uhdm(executable)
            if exe is None:
                raise ValueError("UHDM executable disappeared after availability check")
            version = uhdm_version(executable)
            prefix = _prefix_of(exe)
            compiler = _compiler(prefix)
            if compiler is None:
                raise ValueError("no C++ compiler found in the UHDM prefix or on PATH")
            hier_exe = prefix / "bin" / "uhdm-hier"
            if not hier_exe.is_file():
                raise ValueError(f"uhdm-hier not found next to uhdm-dump: {hier_exe}")
            compile_cmd = [
                compiler,
                "-std=c++17",
                f"-I{prefix / 'include'}",
                SOURCE_FILE,
                f"-L{prefix / 'lib'}",
                "-luhdm",
                f"-Wl,-rpath,{prefix / 'lib'}",
                "-o",
                PROBE_BINARY,
            ]
            compiled = run_subprocess(
                compile_cmd, cwd=out, timeout_seconds=timeout_seconds, log_prefix="uhdm-compile"
            )
            if compiled.returncode != 0:
                raise ValueError(
                    f"UHDM probe compile failed with return code {compiled.returncode}"
                )
            # Resolve before launching with cwd=out: a relative
            # output directory would otherwise be applied twice.
            probe = str((out / PROBE_BINARY).resolve())
            built = run_subprocess(
                [probe, "build", UHDM_FILE],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="uhdm-build",
            )
            if built.returncode != 0:
                raise ValueError(f"UHDM probe build failed with return code {built.returncode}")
            require_artifact(out / UHDM_FILE, "UHDM database")
            read = run_subprocess(
                [probe, "read", UHDM_FILE],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="uhdm-read",
            )
            if read.returncode != 0:
                raise ValueError(f"UHDM probe read failed with return code {read.returncode}")
            hier = run_subprocess(
                [str(hier_exe), UHDM_FILE],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="uhdm-hier",
            )
            if hier.returncode != 0:
                raise ValueError(f"uhdm-hier failed with return code {hier.returncode}")
            # Retained flat stderr summary (compile/build/read/hier
            # each keep their own logs via run_subprocess).
            (out / STDERR_FILE).write_text(
                built.stderr + read.stderr + hier.stderr
                or "[textlayout] UHDM probe emitted no stderr output.\n",
                encoding="utf-8",
            )
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "uhdm_version": version,
                "uhdm_commit": UHDM_COMMIT,
                "executable": exe,
                "compiler": compiler,
                "command": [probe, "build", UHDM_FILE],
                "return_code": read.returncode,
                "runtime_seconds": time.perf_counter() - started,
                "source_file": SOURCE_FILE,
                "uhdm_file": UHDM_FILE,
                "uhdm_bytes": (out / UHDM_FILE).stat().st_size,
                "uhdm_sha256": _sha256(out / UHDM_FILE),
            }
            assessment = assess_uhdm_run(
                record, built.stdout, read.stdout, hier.stdout, out / UHDM_FILE
            )
            record["assessment"] = assessment.model_dump(mode="json")
            run_path = out / RUN_RECORD_FILE
            run_path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            require_artifact(run_path, "UHDM run record")
            require_artifact(built.stdout_path, "UHDM build stdout")
            require_artifact(read.stdout_path, "UHDM read stdout")
            require_artifact(hier.stdout_path, "uhdm-hier stdout")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="uhdm",
                readiness_level=prepared.readiness_level,
                reason=f"UHDM probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = assessment.all_gates_pass
        instances_comparison = target_comparison(
            float(assessment.instances),
            float(EXPECTED_INSTANCES),
            GATE_TOLERANCE_PCT,
            "hierarchy instance count",
        )
        quantities: dict[str, Any] = {
            "designs": assessment.designs,
            "children": assessment.children,
            "ports": assessment.ports,
            "input_ports": assessment.input_ports,
            "output_ports": assessment.output_ports,
            "hierarchy": assessment.hierarchy,
            "instances": assessment.instances,
            "expected_instances": EXPECTED_INSTANCES,
            "uhdm_bytes": assessment.uhdm_bytes,
            "uhdm_sha256": record["uhdm_sha256"],
            "version_ok": assessment.version_ok,
            "instances_comparison": instances_comparison,
            "all_gates_pass": all_pass,
            "uhdm_version": version,
            "uhdm_commit": UHDM_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / RUN_RECORD_FILE),
                "uhdm": str(out / UHDM_FILE),
                "build_stdout": str(built.stdout_path),
                "read_stdout": str(read.stdout_path),
                "hier_stdout": str(hier.stdout_path),
                "stderr": str(out / STDERR_FILE),
            }
        )
        return SimulationResult(
            status="executed",
            solver="uhdm",
            readiness_level=4 if all_pass else 3,
            reason=(
                "UHDM 1.96 saved and restored work@top with 3 hierarchy "
                "instances (u_add1, u_add2; 6 ports), matching the hand count."
                if all_pass
                else "UHDM 1.96 probe executed; the design-tree gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=instances_comparison if all_pass else None,
            warnings=(
                "Fixed design-tree construct/save/restore probe only; "
                "not elaboration of restored designs, listeners/"
                "visitors, synthesis subset, or a full-data-model "
                "claim. UHDM (Apache-2.0) ran as external processes "
                "only.",
            ),
            command=tuple(record["command"]),
            return_code=read.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"UHDM {version}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> UhdmRunAssessment:
        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD_FILE).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"UHDM run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("UHDM run record is not a JSON object")

        def _text(name: str) -> str:
            file = directory / name
            return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""

        return assess_uhdm_run(
            record,
            _text(BUILD_STDOUT_FILE),
            _text(READ_STDOUT_FILE),
            _text(HIER_STDOUT_FILE),
            directory / UHDM_FILE,
        )

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        extracted = result.extracted_quantities.get("instances")
        error_pct: float | None = None
        if isinstance(extracted, (int, float)) and math.isfinite(extracted):
            error_pct = abs(float(extracted) - EXPECTED_INSTANCES) / EXPECTED_INSTANCES * 100.0
        return QuantityEvidence(
            quantity="hierarchy instance count",
            target_value=float(EXPECTED_INSTANCES),
            target_unit="instances",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="instances",
            analytical_value=float(EXPECTED_INSTANCES),
            analytical_model=(
                "hand count: top module with leaf children u_add1 and "
                "u_add2 gives 3 hierarchy instances and 6 ports "
                "(4 input, 2 output)"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_TOLERANCE_PCT,
            status=status,
            solver=result.solver_version or "UHDM 1.96",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key] for key in ("input", "source") if key in result.artifacts
            ],
            output_files=[
                result.artifacts[key]
                for key in ("run", "uhdm", "build_stdout", "read_stdout", "hier_stdout", "stderr")
                if key in result.artifacts
            ],
            parser="textlayout.solvers.uhdm_adapter.UhdmAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        if result.solver != "uhdm" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        if result.extracted_quantities.get("instances") != EXPECTED_INSTANCES:
            return False
        if result.extracted_quantities.get("children") != list(EXPECTED_CHILDREN):
            return False
        if result.extracted_quantities.get("ports") != len(EXPECTED_PORTS):
            return False
        instances_comparison = result.extracted_quantities.get("instances_comparison")
        if not isinstance(instances_comparison, dict) or (
            instances_comparison.get("within_tolerance") is not True
        ):
            return False
        # Reassess the retained outputs: cached quantities alone
        # must not verify if files were replaced (Codex P2 pattern).
        run_artifact = result.artifacts.get("run")
        if not run_artifact:
            return False
        try:
            if not self.parse(Path(run_artifact)).all_gates_pass:
                return False
        except (OSError, ValueError):
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.PHYSICS_VERIFIED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": EVIDENCE_SCHEMA,
            "quantity_evidence": quantity_evidence,
            "solver": "uhdm",
            "required_uhdm_version": UHDM_VERSION,
            "uhdm_commit": UHDM_COMMIT,
            "package_sha256": UHDM_PACKAGE_SHA256,
            "license": UHDM_LICENSE,
            "integration_mode": "external processes only (Apache-2.0)",
            "quantity": "hierarchy instance count",
            "gates": {"expected_instances": EXPECTED_INSTANCES, "exact_counts": True},
            "status": status.value,
            "parser": "textlayout.solvers.uhdm_adapter.UhdmAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BUILD_STDOUT_FILE",
    "CPP_SOURCE",
    "EVIDENCE_SCHEMA",
    "EXPECTED_CHILDREN",
    "EXPECTED_CHILD_DEF",
    "EXPECTED_DESIGN",
    "EXPECTED_HIERARCHY",
    "EXPECTED_INSTANCES",
    "EXPECTED_PORTS",
    "EXPECTED_TOP",
    "GATE_TOLERANCE_PCT",
    "HIER_STDOUT_FILE",
    "INPUT_FILE",
    "PROBE_BINARY",
    "READ_STDOUT_FILE",
    "RUN_RECORD_FILE",
    "RUN_SCHEMA",
    "SOURCE_FILE",
    "UHDM_CACHE_DIRNAME",
    "UHDM_COMMIT",
    "UHDM_CONDA_BUILD",
    "UHDM_ENV_VAR",
    "UHDM_FILE",
    "UHDM_LICENSE",
    "UHDM_PACKAGE_BYTES",
    "UHDM_PACKAGE_SHA256",
    "UHDM_PACKAGE_URL",
    "UHDM_SOURCE",
    "UHDM_VERSION",
    "UhdmAdapter",
    "UhdmInput",
    "UhdmRunAssessment",
    "assess_uhdm_run",
    "default_input",
    "discover_uhdm",
    "parse_hier_output",
    "parse_probe_output",
    "uhdm_available",
    "uhdm_version",
]
