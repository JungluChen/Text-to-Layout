"""Retained KiCad #059 probe: ERC + netlist export + independent re-read.

Run from the repository root with the repo interpreter:

    PYTHONPATH=src python docs/progress/evidence/2026-12-12-133112/run_kicad_probe.py

It drives the real pinned KiCad 10.0.8 ``kicad-cli`` through
``textlayout.solvers.kicad_adapter.KicadAdapter`` (probe run, a repeat
run for the determinism check, and the unconnected-pin ERC control),
copies the retained artifacts next to this script, and then re-reads
the retained netlist and ERC report with a stdlib-only s-expression
parser defined in this file (no adapter import) to write
``kicad-reference-comparison.json``. ``kicad-install.json`` and
``kicad-platform-run.json`` record the measured binary identity and
platform; the .deb pins in the install record were hash-verified at
install time (2026-12-12) and are recorded, not re-measured, here.
"""

from __future__ import annotations

import hashlib
import json
import math
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

EVIDENCE_DIR = Path(__file__).resolve().parent
ROOT = EVIDENCE_DIR.parents[3]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.models import Geometry, Technology  # noqa: E402
from textlayout.schemas.dsl import LayoutSpec  # noqa: E402
from textlayout.solvers.kicad_adapter import (  # noqa: E402
    KICAD_CLI_SHA256,
    KICAD_DEB,
    KICAD_DEB_BYTES,
    KICAD_DEB_SHA256,
    KICAD_DEB_URL,
    KICAD_PACKAGE_VERSION,
    KICAD_TAG_COMMIT,
    KICAD_VERSION,
    KicadAdapter,
    discover_kicad,
    kicad_symbol_dir,
    normalize_netlist_text,
    run_kicad_control,
)

RETAINED_PROBE_FILES = (
    "kicad_smoke_input.json",
    "rc_lowpass.kicad_sch",
    "rc_lowpass.kicad_pro",
    "sym-lib-table",
    "fp-lib-table",
    "rc_lowpass-erc.json",
    "rc_lowpass.net",
    "kicad_run.json",
    "kicad-erc.stdout.txt",
    "kicad-erc.stderr.txt",
    "kicad-netlist.stdout.txt",
    "kicad-netlist.stderr.txt",
)
RETAINED_CONTROL_FILES = (
    "rc_lowpass_control.kicad_sch",
    "rc_lowpass_control.kicad_pro",
    "rc_lowpass_control-erc.json",
    "kicad_control_run.json",
    "kicad-control-erc.stdout.txt",
    "kicad-control-erc.stderr.txt",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="KicadProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _run_probe(work: Path, name: str) -> Any:
    adapter = KicadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=work / name)
    result = adapter.execute(prepared)
    if result.status != "executed" or not adapter.verify(result):
        raise SystemExit(f"probe run {name} did not verify: {result.status} {result.reason}")
    return result


# --- Independent re-read (stdlib only, no adapter parser) -------------------


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif char in "()":
            tokens.append(char)
            index += 1
        elif char == '"':
            end = index + 1
            parts: list[str] = []
            while end < len(text) and text[end] != '"':
                if text[end] == "\\" and end + 1 < len(text):
                    end += 1
                parts.append(text[end])
                end += 1
            tokens.append('"' + "".join(parts) + '"')
            index = end + 1
        else:
            end = index
            while end < len(text) and not text[end].isspace() and text[end] not in '()"':
                end += 1
            tokens.append(text[index:end])
            index = end
    return tokens


def _parse(text: str) -> list[Any]:
    stack: list[list[Any]] = []
    current: list[Any] = []
    for token in _tokenize(text):
        if token == "(":
            stack.append(current)
            current = []
        elif token == ")":
            finished = current
            current = stack.pop()
            current.append(finished)
        elif token.startswith('"'):
            current.append(token[1:-1])
        else:
            current.append(token)
    return current[0]


def _children(node: list[Any], head: str) -> list[list[Any]]:
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == head]


def _text(node: list[Any], head: str) -> str:
    for child in node[1:]:
        if isinstance(child, list) and child and child[0] == head and len(child) == 2:
            return str(child[1])
    raise KeyError(head)


def independent_reread() -> dict[str, Any]:
    netlist_path = EVIDENCE_DIR / "rc_lowpass.net"
    root = _parse(netlist_path.read_text(encoding="utf-8"))
    assert root[0] == "export"
    design = _children(root, "design")[0]
    components: dict[str, dict[str, str]] = {}
    for comp in _children(_children(root, "components")[0], "comp"):
        libsource = _children(comp, "libsource")[0]
        components[_text(comp, "ref")] = {
            "library": _text(libsource, "lib"),
            "part": _text(libsource, "part"),
            "value": _text(comp, "value"),
        }
    nets: dict[str, list[list[str]]] = {}
    for net in _children(_children(root, "nets")[0], "net"):
        nets[_text(net, "name")] = sorted(
            [_text(node, "ref"), _text(node, "pin")] for node in _children(net, "node")
        )
    suffix = {"k": 1e3, "n": 1e-9}
    r_ohm = float(components["R1"]["value"][:-1]) * suffix[components["R1"]["value"][-1]]
    c_f = float(components["C1"]["value"][:-1]) * suffix[components["C1"]["value"][-1]]
    fc_hz = 1.0 / (2.0 * math.pi * r_ohm * c_f)
    exact_fc = 15915.494309189537
    erc = json.loads((EVIDENCE_DIR / "rc_lowpass-erc.json").read_text(encoding="utf-8"))
    violations = [v for sheet in erc["sheets"] for v in sheet["violations"]]
    control_erc = json.loads(
        (EVIDENCE_DIR / "rc_lowpass_control-erc.json").read_text(encoding="utf-8")
    )
    control_violations = [v for sheet in control_erc["sheets"] for v in sheet["violations"]]
    return {
        "schema": "textlayout.kicad-reference-comparison.v1",
        "solver_output": "docs/progress/evidence/2026-12-12-133112/kicad_run.json",
        "independent_reread": {
            "method": (
                "stdlib-only s-expression re-read of the retained rc_lowpass.net "
                "(parser defined in run_kicad_probe.py, no adapter import): "
                "components, values, and net pin membership parsed from the "
                "file; R/C parsed back from the '1k'/'10n' value strings; "
                "fc = 1/(2*pi*R*C) recomputed from first principles; ERC "
                "violations counted from the retained ERC JSON reports"
            ),
            "netlist_bytes": netlist_path.stat().st_size,
            "netlist_sha256": _sha256(netlist_path),
            "netlist_version": _text(root, "version"),
            "netlist_tool": _text(design, "tool"),
            "components": components,
            "nets": nets,
            "r_ohm": r_ohm,
            "c_f": c_f,
            "fc_hz": fc_hz,
            "exact_fc_hz": exact_fc,
            "fc_rel_error": abs(fc_hz - exact_fc) / exact_fc,
            "gate_max_rel_fc_error": 1e-09,
            "erc_errors": sum(1 for v in violations if v["severity"] == "error"),
            "erc_warnings": sum(1 for v in violations if v["severity"] == "warning"),
            "control_erc_errors": sum(
                1 for v in control_violations if v["severity"] == "error"
            ),
            "control_erc_warnings": sum(
                1 for v in control_violations if v["severity"] == "warning"
            ),
            "control_violation_types": sorted(v["type"] for v in control_violations),
        },
    }


def main() -> int:
    cli = discover_kicad()
    symbol_dir = kicad_symbol_dir()
    if cli is None or symbol_dir is None:
        raise SystemExit("KiCad 10.0.8 not discovered; evidence run cannot execute")
    started = time.perf_counter()
    work = EVIDENCE_DIR / ".work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    try:
        result = _run_probe(work, "probe")
        repeat = _run_probe(work, "repeat")
        control_record = run_kicad_control(work / "control")
        for filename in RETAINED_PROBE_FILES:
            shutil.copyfile(work / "probe" / filename, EVIDENCE_DIR / filename)
        for filename in RETAINED_CONTROL_FILES:
            shutil.copyfile(work / "control" / filename, EVIDENCE_DIR / filename)
        probe_netlist = (work / "probe" / "rc_lowpass.net").read_text(encoding="utf-8")
        repeat_netlist = (work / "repeat" / "rc_lowpass.net").read_text(encoding="utf-8")
        probe_schematic = (work / "probe" / "rc_lowpass.kicad_sch").read_bytes()
        repeat_schematic = (work / "repeat" / "rc_lowpass.kicad_sch").read_bytes()
        probe_erc = json.loads((work / "probe" / "rc_lowpass-erc.json").read_text())
        repeat_erc = json.loads((work / "repeat" / "rc_lowpass-erc.json").read_text())
        for report in (probe_erc, repeat_erc):
            report.pop("date", None)
            report.pop("source", None)
        repeat_check = {
            "schema": "textlayout.kicad-repeat-check.v1",
            "schematic_byte_identical": probe_schematic == repeat_schematic,
            "schematic_sha256": hashlib.sha256(probe_schematic).hexdigest(),
            "netlist_identical_after_normalizing_date_source_tstamps": (
                normalize_netlist_text(probe_netlist) == normalize_netlist_text(repeat_netlist)
            ),
            "normalized_netlist_sha256": hashlib.sha256(
                normalize_netlist_text(probe_netlist).encode("utf-8")
            ).hexdigest(),
            "erc_identical_after_removing_date_source": probe_erc == repeat_erc,
            "repeat_fc_hz": repeat.extracted_quantities["fc_hz"],
            "repeat_all_gates_pass": repeat.extracted_quantities["all_gates_pass"],
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)
    runtime = time.perf_counter() - started
    (EVIDENCE_DIR / "kicad-repeat-check.json").write_text(
        json.dumps(repeat_check, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    comparison = independent_reread()
    (EVIDENCE_DIR / "kicad-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    version_output = subprocess.run(
        [cli, "--version"], capture_output=True, text=True, check=False
    ).stdout.strip()
    install = {
        "schema": "textlayout.kicad-install.v1",
        "kicad_version": KICAD_VERSION,
        "package_version": KICAD_PACKAGE_VERSION,
        "tag_commit": KICAD_TAG_COMMIT,
        "kicad_cli": cli,
        "kicad_cli_version_output": version_output,
        "kicad_cli_sha256_measured": _sha256(Path(cli)),
        "kicad_cli_sha256_pinned": KICAD_CLI_SHA256,
        "symbol_dir": str(symbol_dir),
        "packages": [
            "kicad",
            "kicad-libraries",
            "kicad-footprints",
            "kicad-symbols",
            "kicad-templates",
        ],
        "deb_pins_verified_at_install_2026_12_12": {
            KICAD_DEB: {"sha256": KICAD_DEB_SHA256, "bytes": KICAD_DEB_BYTES, "url": KICAD_DEB_URL},
            "kicad-footprints_10.0.8~ubuntu24.04.1_all.deb": {
                "sha256": "54e3b24353d5b1258e4682c022f642f3efbc8eee196a481d858673c980274b95",
                "bytes": 6933938,
            },
            "kicad-libraries_10.0.8~ubuntu24.04.1_all.deb": {
                "sha256": "2f941d563487d7857c55a43ba8311db07a1d399913d4d29d37b230a9239a0121",
                "bytes": 1180,
            },
            "kicad-symbols_10.0.8~ubuntu24.04.1_all.deb": {
                "sha256": "bd106920bb08713fbef148125f6eab6bf94736a7c368ee20a4904608d802f82d",
                "bytes": 2798876,
            },
            "kicad-templates_10.0.8~ubuntu24.04.1_all.deb": {
                "sha256": "e1708374d71c44f8ce21a0f2ed6df67a0ba58e3b6854f403d0e17d98152bb63b",
                "bytes": 2740360,
            },
        },
        "install_route": (
            "five .deb files downloaded directly from the KiCad team "
            "kicad-10.0-releases Launchpad PPA pool (no PPA added), "
            "SHA256-verified against the PPA Packages index, installed "
            "as system packages on Ubuntu 24.04"
        ),
        "packaging_wrinkle": (
            "this VM's libpoppler134 is platform-patched "
            "(24.02.0-1ubuntu9.11+hatch3), which blocked the stock "
            "libpoppler-glib8t64 exact-version pin; the real Ubuntu "
            "libpoppler-glib8t64 .deb was repackaged with only that pin "
            "relaxed (= to >=) and version bumped to "
            "24.02.0-1ubuntu9.11+repack1, installed alongside; no "
            "platform packages were downgraded and apt state is consistent"
        ),
    }
    (EVIDENCE_DIR / "kicad-install.json").write_text(
        json.dumps(install, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    quantities = result.extracted_quantities
    platform_run = {
        "schema": "textlayout.kicad-platform-run.v1",
        "platform": {
            "os": platform.system(),
            "os_release": "Ubuntu 24.04.5 LTS",
            "architecture": platform.machine(),
            "python": platform.python_version(),
            "machine": platform.machine(),
            "processor": platform.processor(),
        },
        "install": {
            "kicad_version": KICAD_VERSION,
            "package_version": KICAD_PACKAGE_VERSION,
            "tag_commit": KICAD_TAG_COMMIT,
            "kicad_cli": cli,
            "symbol_dir": str(symbol_dir),
        },
        "run": {
            "command": (
                "KicadAdapter prepare + execute (kicad-cli sch erc + "
                "kicad-cli sch export netlist), repeat run, and "
                "run_kicad_control, via run_kicad_probe.py"
            ),
            "return_code": result.return_code,
            "runtime_seconds_probe_repeat_control": runtime,
            "fc_hz": quantities["fc_hz"],
            "fc_rel_error": quantities["fc_rel_error"],
            "erc_errors": quantities["erc_errors"],
            "erc_warnings": quantities["erc_warnings"],
            "netlist_valid": quantities["netlist_valid"],
            "all_gates_pass": quantities["all_gates_pass"],
            "control_detected": control_record["control_detected"],
            "control_erc_errors": control_record["erc"]["errors"],
            "control_erc_warnings": control_record["erc"]["warnings"],
        },
        "platforms_not_run": ["macOS", "Windows"],
        "note": "Linux only; macOS and Windows are remaining scope and are not claimed.",
    }
    (EVIDENCE_DIR / "kicad-platform-run.json").write_text(
        json.dumps(platform_run, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({"quantities": quantities, "repeat": repeat_check}, indent=2, default=str))
    print(re.sub(r"\s+", " ", json.dumps(comparison["independent_reread"], default=str))[:400])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
