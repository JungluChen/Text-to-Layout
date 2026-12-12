"""Typed SKiDL adapter: KiCad netlist generation + independent readback.

SKiDL (``github.com/devbisme/skidl``, MIT) describes electronic circuits
in Python and emits netlists for PCB layout tools. The bounded scope is
the one hardware-free numeric surface it exposes that can be executed on
this machine and checked against an exact first-principles reference:
its KiCad netlist writer plus an independent readback of the emitted
netlist. A driven series-RC low-pass (VSIN source, R = 1 kOhm,
C = 10 nF) is built with the real upstream SKiDL 3.0.0 in the isolated
venv, ERC-checked, written as a KiCad 9 ``.net`` s-expression file, read
back by the repository's own stdlib s-expression parser (no upstream
reader involved), and the corner frequency ``fc = 1/(2*pi*R*C)`` is
recomputed from the read-back component values and compared against the
exact value. SKiDL's own reverse converter (``netlist_to_skidl``) is run
on the same file as an upstream cross-check: it must regenerate SKiDL
code naming the same parts, values, footprints, and connections.

The circuit is the same series-RC low-pass the ngspice (#051), Xyce
(#052), xschem (#055), and PyCircuit (#058) probes use, so the SKiDL
readback value of fc can be compared directly against those items'
``15915.494309189533 Hz``: the Python-computed value here is
``15915.494309189537 Hz``, 1 ulp (2.3e-16 relative) higher, from the
float rounding of ``1e-8`` vs ``10e-9`` in the two spellings of C.
SKiDL itself does not simulate, so no AC sweep is claimed here; the
SPICE-export + ngspice cross-check is remaining scope (see
``docs/integrations/skidl.md``).

Three upstream facts a reader must not re-discover:

1. **No KiCad install is needed.** ``Part("Device", "R")`` defaults to
   ``tool=KICAD`` and fails without KiCad's symbol libraries
   (``FileNotFoundError: Can't open file: Device.``). SKiDL 3.0.0 ships
   Python-defined copies of the KiCad symbol libraries under
   ``skidl/tools/skidl/libs/`` (``Device_sklib.py``,
   ``Simulation_SPICE_sklib.py``, ...), selected with ``tool=SKIDL``.
   The probe therefore uses ``Part("Device", "R", tool=SKIDL)`` and
   friends, and the six ``KICAD*_SYMBOL_DIR`` import warnings plus the
   five ``fp-lib-table`` warnings are the expected signature of a
   KiCad-free install. Repository code never imports ``skidl`` at all;
   only the generated driver, running under the isolated venv python,
   touches the upstream package.
2. **Tags and timestamps are the only nondeterminism.** Parts without
   an explicit ``tag=`` get a random 10-character tag
   (``check_tag(create_if_missing=True)``) and the file carries a
   ``(date ...)`` line plus a random UUID ``(tstamps ...)`` per
   component. The probe sets explicit tags (``V1``/``R1``/``C1``), and
   the repeat check normalizes the date line and the UUID tstamps;
   after that normalization two runs are byte-identical. The
   ``(source ...)`` and ``SKiDL Line`` fields name the driver script,
   which is fixed, so they are deterministic too.
3. **ERC counts live on a separate logger, and the generation summary
   mixes counted and bare warnings.** ``Circuit.ERC()`` pushes
   ``erc_logger`` (its own counters, reset at ERC start), so ERC
   errors/warnings must be read from ``skidl.logger.erc_logger`` right
   after ``ERC()``. ``generate_netlist`` resets the counted
   ``active_logger`` warning/error counters at its start, but its
   summary prints ``warning.count + bare_warning.count`` — and the bare
   counter is never reset, so the summary also counts the five
   import-time ``fp-lib-table`` bare warnings plus the one bare
   ``Missing tag on ''`` phantom warning (an empty-named object created
   during import, not one of the probe parts). The driver therefore
   snapshots the bare counters before generation and reports deltas;
   the gates use the per-phase counted + bare-delta numbers (0 errors,
   0 counted warnings, 1 bare phantom warning), never the summary line.
   An unconnected pin is an ERC *warning*, not an error — the control
   run proves ERC detects it (warnings 0 -> 2).

The VSIN source carries the placeholder footprint
``Simulation_SPICE:VSIN``: the part is simulation-only and has no PCB
footprint, but the KiCad netlist generator reports a missing footprint
as an error, so the field must be non-empty. It is a label, not a real
footprint, and is recorded as such wherever it appears.

SKiDL ships the ``skidl`` console script but no headless probe, so --
like the BEMPP item -- the doctor probe looks for the ``skidl-smoke``
launcher the isolated install drops into ``$PREFIX/bin``.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

SKIDL_SOURCE = "https://github.com/devbisme/skidl"
SKIDL_VERSION = "3.0.0"
#: Release ``3.0.0`` (published 2026-10-16); the tag commit, verified
#: via the GitHub API (``GET /repos/devbisme/skidl/commits/3.0.0``).
SKIDL_TAG_COMMIT = "babab55d4d953357dd3cb8e1a2519a751f3dfcd1"
#: ``master`` HEAD at review time (2026-11-07, "skidl 3.0.0" follow-ups),
#: verified via the GitHub API.
SKIDL_MAIN_COMMIT = "efff5d71fe1297c48497266071b27043be476f06"
#: PyPI sdist ``skidl-3.0.0.tar.gz`` (3,985,768 bytes), downloaded and
#: hash-verified before install.
SKIDL_SDIST = "skidl-3.0.0.tar.gz"
SKIDL_SDIST_SHA256 = "265f2b188a87c4e7190a46e08ac76e8e010b00232aef5093f5d801e062885b0e"
SKIDL_LICENSE = "MIT"
#: Resolved by pip for the pinned install at install time.
SCHEMATIZER_VERSION = "0.3.0"
KINET2PCB_VERSION = "1.1.4"
INSPICE_VERSION = "1.7.0.7"
NUMPY_VERSION = "2.5.5"
SKIDL_ENV_VAR = "TEXTLAYOUT_SKIDL"
SKIDL_CACHE_DIRNAME = "textlayout-skidl"
SKIDL_SMOKE_LAUNCHER = "skidl-smoke"

#: Fixed smoke case (predeclared): driven series-RC low-pass, the same
#: circuit the ngspice (#051), Xyce (#052), xschem (#055), and PyCircuit
#: (#058) probes use. VSIN (AC 1 V) drives IN; R = 1 kOhm IN -> OUT;
#: C = 10 nF OUT -> GND. fc = 1 / (2*pi*R*C) = 15915.494309189537 Hz.
R_OHM = 1000.0
C_F = 10e-9
FC_HZ = 15915.494309189537
R_VALUE = "1k"
C_VALUE = "10n"
VSIN_VALUE = "AC 1"
R_FOOTPRINT = "Resistor_SMD:R_0603_1608Metric"
C_FOOTPRINT = "Capacitor_SMD:C_0603_1608Metric"
#: Placeholder label, not a real footprint: VSIN is simulation-only and
#: has no PCB footprint, but the KiCad netlist generator errors on an
#: empty footprint field.
VSIN_FOOTPRINT = "Simulation_SPICE:VSIN"

#: Acceptance gate (predeclared): fc recomputed from the read-back R/C
#: values must agree with the exact value within 1e-9 relative. The
#: observed error is exactly 0.0 (same float formula both sides), so the
#: gate sits far above the observed error while still rejecting a wrong
#: value, a wrong unit suffix, or a mis-parsed netlist.
GATE_MAX_REL_FC_ERROR = 1e-9

#: Expected netlist contents, keyed by reference designator:
#: (library part name, value, footprint).
EXPECTED_COMPONENTS: dict[str, tuple[str, str, str]] = {
    "V1": ("VSIN", VSIN_VALUE, VSIN_FOOTPRINT),
    "R1": ("R", R_VALUE, R_FOOTPRINT),
    "C1": ("C", C_VALUE, C_FOOTPRINT),
}
#: Expected nets: net name -> {(ref, pin)} (all pins PASSIVE).
EXPECTED_NETS: dict[str, frozenset[tuple[str, str]]] = {
    "IN": frozenset({("V1", "1"), ("R1", "1")}),
    "OUT": frozenset({("R1", "2"), ("C1", "1")}),
    "GND": frozenset({("V1", "2"), ("C1", "2")}),
}
#: The exact tool string the upstream writer emits.
EXPECTED_TOOL = "SKiDL (3.0.0)"
#: Lines the upstream reverse converter must regenerate from the .net.
EXPECTED_ROUNDTRIP_LINES: tuple[str, ...] = (
    "C1 = Part('NO_LIB', 'C', value='10n', footprint='Capacitor_SMD:C_0603_1608Metric', ref='C1')",
    "R1 = Part('NO_LIB', 'R', value='1k', footprint='Resistor_SMD:R_0603_1608Metric', ref='R1')",
    "V1 = Part('NO_LIB', 'VSIN', value='AC 1', footprint='Simulation_SPICE:VSIN', ref='V1')",
    "GND += C1['2'], V1['2']",
    "IN += R1['1'], V1['1']",
    "OUT += C1['1'], R1['2']",
)

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")

#: The driver script the adapter writes into the prepared output
#: directory. It runs under the isolated venv python (which has
#: ``skidl``; the repo interpreter does not), reads the typed input
#: record next to it, builds the driven series-RC low-pass with the
#: real upstream SKiDL, runs ERC, writes the KiCad 9 ``.net`` netlist,
#: reverse-converts it with upstream ``netlist_to_skidl`` as a
#: cross-check, and writes ``skidl_run.json``. It imports no repository
#: code.
DRIVER_SCRIPT = "run_skidl_probe.py"
INPUT_RECORD = "skidl_smoke_input.json"
RUN_RECORD = "skidl_run.json"
CONTROL_RUN_RECORD = "skidl_control_run.json"
NETLIST_FILE = "rc_lowpass.net"
ROUNDTRIP_FILE = "skidl_roundtrip.py"


def rc_corner_frequency(r_ohm: float, c_f: float) -> float:
    """Corner frequency of a series RC low-pass, ``1 / (2*pi*R*C)``."""

    return 1.0 / (2.0 * math.pi * r_ohm * c_f)


_SI_SUFFIXES = {
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "": 1.0,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
}
_SI_VALUE_RE = re.compile(r"^\s*([0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)\s*([pnumkKMGT]?)\s*$")


def parse_si_value(text: str) -> float:
    """Parse a SKiDL value string such as ``1k`` or ``10n`` to SI units.

    Accepts an optional decimal/exponent mantissa plus one SI suffix
    (``p``/``n``/``u``/``m``/``k``/``M``/``G``/``T``). Raises
    ``ValueError`` on anything else (``AC 1`` is a source value, not an
    SI value, and must not parse).
    """

    match = _SI_VALUE_RE.match(text)
    if match is None:
        raise ValueError(f"not an SI value: {text!r}")
    value = float(match.group(1)) * _SI_SUFFIXES[match.group(2)]
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"SI value is not positive finite: {text!r}")
    return value


# --- KiCad netlist s-expression parsing (stdlib only) -----------------------


def _tokenize_sexp(text: str) -> list[str]:
    """Tokenize a KiCad s-expression file into parens, strings, atoms."""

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
            while end < len(text):
                if text[end] == "\\" and end + 1 < len(text):
                    parts.append(text[end + 1])
                    end += 2
                elif text[end] == '"':
                    break
                else:
                    parts.append(text[end])
                    end += 1
            else:
                raise ValueError("unterminated string in s-expression")
            tokens.append('"' + "".join(parts) + '"')
            index = end + 1
        else:
            end = index
            while end < len(text) and not text[end].isspace() and text[end] not in '()"':
                end += 1
            tokens.append(text[index:end])
            index = end
    return tokens


def _parse_sexp_tokens(tokens: list[str]) -> list[Any]:
    """Parse s-expression tokens into nested lists (strings unquoted)."""

    stack: list[list[Any]] = []
    current: list[Any] = []
    for token in tokens:
        if token == "(":
            stack.append(current)
            current = []
        elif token == ")":
            if not stack:
                raise ValueError("unbalanced closing paren in s-expression")
            finished = current
            current = stack.pop()
            current.append(finished)
        elif token.startswith('"'):
            current.append(token[1:-1])
        else:
            current.append(token)
    if stack:
        raise ValueError("unbalanced opening paren in s-expression")
    return current


def parse_sexp(text: str) -> list[Any]:
    """Parse one s-expression document into nested lists."""

    parsed = _parse_sexp_tokens(_tokenize_sexp(text))
    if len(parsed) != 1 or not isinstance(parsed[0], list):
        raise ValueError("s-expression document must contain exactly one top-level list")
    return parsed[0]


@dataclass(frozen=True, slots=True)
class KicadComponent:
    """One ``(comp ...)`` entry of a KiCad netlist."""

    ref: str
    part: str
    value: str
    footprint: str
    tag: str | None
    line: str | None


@dataclass(frozen=True, slots=True)
class KicadNet:
    """One ``(net ...)`` entry of a KiCad netlist."""

    name: str
    code: str
    nodes: tuple[tuple[str, str, str], ...]  # (ref, pin, pintype)


@dataclass(frozen=True, slots=True)
class KicadNetlist:
    """A parsed KiCad ``(export ...)`` netlist."""

    version: str
    tool: str
    source: str
    date: str
    components: tuple[KicadComponent, ...]
    nets: tuple[KicadNet, ...]


def _children(node: list[Any], head: str) -> list[list[Any]]:
    return [child for child in node[1:] if isinstance(child, list) and child and child[0] == head]


def _first_text(node: list[Any], head: str) -> str | None:
    for child in node[1:]:
        if isinstance(child, list) and child and child[0] == head and len(child) == 2:
            value = child[1]
            return value if isinstance(value, str) else None
    return None


def parse_kicad_netlist(text: str) -> KicadNetlist:
    """Parse a KiCad ``(export ...)`` netlist with the stdlib parser.

    Raises ``ValueError`` on a malformed document, a non-``export``
    top level, or a component/net entry missing a required field.
    """

    root = parse_sexp(text)
    if not root or root[0] != "export":
        raise ValueError("KiCad netlist must start with (export ...)")
    version = _first_text(root, "version")
    if version is None:
        raise ValueError("KiCad netlist is missing (version ...)")
    design = _children(root, "design")
    if len(design) != 1:
        raise ValueError("KiCad netlist must contain exactly one (design ...)")
    tool = _first_text(design[0], "tool")
    source = _first_text(design[0], "source")
    date = _first_text(design[0], "date")
    if tool is None or source is None or date is None:
        raise ValueError("KiCad netlist design is missing tool/source/date")
    components_node = _children(root, "components")
    nets_node = _children(root, "nets")
    if len(components_node) != 1 or len(nets_node) != 1:
        raise ValueError(
            "KiCad netlist must contain exactly one (components ...) and one (nets ...)"
        )
    components: list[KicadComponent] = []
    for comp in _children(components_node[0], "comp"):
        ref = _first_text(comp, "ref")
        value = _first_text(comp, "value")
        footprint = _first_text(comp, "footprint")
        if ref is None or value is None or footprint is None:
            raise ValueError("KiCad netlist component is missing ref/value/footprint")
        libsource = _children(comp, "libsource")
        if len(libsource) != 1:
            raise ValueError(
                f"KiCad netlist component {ref} must contain exactly one (libsource ...)"
            )
        part = _first_text(libsource[0], "part")
        if part is None:
            raise ValueError(f"KiCad netlist component {ref} is missing (part ...)")
        fields: dict[str, str] = {}
        for fields_node in _children(comp, "fields"):
            for field in _children(fields_node, "field"):
                name = _first_text(field, "name")
                if name is not None and len(field) == 3 and isinstance(field[2], str):
                    fields[name] = field[2]
        components.append(
            KicadComponent(
                ref=ref,
                part=part,
                value=value,
                footprint=footprint,
                tag=fields.get("SKiDL Tag"),
                line=fields.get("SKiDL Line"),
            )
        )
    nets: list[KicadNet] = []
    for net in _children(nets_node[0], "net"):
        name = _first_text(net, "name")
        code = _first_text(net, "code")
        if name is None or code is None:
            raise ValueError("KiCad netlist net is missing name/code")
        nodes: list[tuple[str, str, str]] = []
        for node in _children(net, "node"):
            ref = _first_text(node, "ref")
            pin = _first_text(node, "pin")
            pintype = _first_text(node, "pintype")
            if ref is None or pin is None or pintype is None:
                raise ValueError(f"KiCad netlist net {name} has a node missing ref/pin/pintype")
            nodes.append((ref, pin, pintype))
        nets.append(KicadNet(name=name, code=code, nodes=tuple(nodes)))
    return KicadNetlist(
        version=version,
        tool=tool,
        source=source,
        date=date,
        components=tuple(components),
        nets=tuple(nets),
    )


@dataclass(frozen=True, slots=True)
class SkidlNetlistValidation:
    """Result of checking a parsed netlist against the smoke case."""

    version_ok: bool
    tool_ok: bool
    components_ok: bool
    nets_ok: bool
    tags_ok: bool

    @property
    def valid(self) -> bool:
        return (
            self.version_ok
            and self.tool_ok
            and self.components_ok
            and self.nets_ok
            and self.tags_ok
        )


def validate_skidl_netlist(netlist: KicadNetlist) -> SkidlNetlistValidation:
    """Check a parsed netlist against the predeclared smoke case.

    The version must be ``D``, the tool string exactly ``SKiDL
    (3.0.0)``, the components exactly V1/R1/C1 with the predeclared
    part/value/footprint/tag, and the nets exactly IN/OUT/GND with the
    predeclared pin membership (all PASSIVE). Anything else — an extra
    part, a changed value, a dropped node — fails.
    """

    components_ok = len(netlist.components) == len(EXPECTED_COMPONENTS)
    tags_ok = True
    if components_ok:
        by_ref = {component.ref: component for component in netlist.components}
        if set(by_ref) != set(EXPECTED_COMPONENTS):
            components_ok = False
        else:
            for ref, (part, value, footprint) in EXPECTED_COMPONENTS.items():
                component = by_ref[ref]
                if (
                    component.part != part
                    or component.value != value
                    or component.footprint != footprint
                ):
                    components_ok = False
                if component.tag != ref:
                    tags_ok = False
    else:
        tags_ok = False
    nets_ok = len(netlist.nets) == len(EXPECTED_NETS)
    if nets_ok:
        by_name = {net.name: net for net in netlist.nets}
        if set(by_name) != set(EXPECTED_NETS):
            nets_ok = False
        else:
            for name, expected_nodes in EXPECTED_NETS.items():
                observed = frozenset((ref, pin) for ref, pin, _pintype in by_name[name].nodes)
                pintypes_ok = all(
                    pintype == "PASSIVE" for _ref, _pin, pintype in by_name[name].nodes
                )
                if observed != expected_nodes or not pintypes_ok:
                    nets_ok = False
    return SkidlNetlistValidation(
        version_ok=netlist.version == "D",
        tool_ok=netlist.tool == EXPECTED_TOOL,
        components_ok=components_ok,
        nets_ok=nets_ok,
        tags_ok=tags_ok,
    )


def extract_rc_from_netlist(netlist: KicadNetlist) -> tuple[float, float]:
    """Resistance and capacitance read back from the netlist values.

    Raises ``ValueError`` when R1/C1 are absent or their values do not
    parse as SI values.
    """

    by_ref = {component.ref: component for component in netlist.components}
    if "R1" not in by_ref or "C1" not in by_ref:
        raise ValueError("netlist is missing R1 or C1")
    return parse_si_value(by_ref["R1"].value), parse_si_value(by_ref["C1"].value)


def normalize_netlist_text(text: str) -> str:
    """Normalize the run-varying fields of a SKiDL ``.net`` file.

    The ``(date ...)`` line and the per-component UUID ``(tstamps ...)``
    vary on every run; everything else (including the explicit SKiDL
    tags, the source script name, and the net codes) is deterministic.
    """

    normalized = re.sub(r'\(date "[^"]*"\)', '(date "X")', text)
    normalized = re.sub(
        r'\(tstamps "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"\)',
        '(tstamps "X")',
        normalized,
    )
    return normalized


def _driver_source() -> str:
    """Self-contained SKiDL probe driver (runs in the isolated venv)."""

    return '''"""SKiDL RC low-pass probe driver (generated by textlayout).

Runs under the isolated skidl venv python: builds the driven series-RC
low-pass from the typed input record (VSIN source, R = 1 kOhm,
C = 10 nF), runs ERC, writes the KiCad 9 .net netlist with the real
upstream SKiDL, reverse-converts it with upstream netlist_to_skidl as
a cross-check, and writes skidl_run.json next to them. No repository
code is imported.

Usage: run_skidl_probe.py <input.json> [probe|control-unconnected]
The control mode builds the same circuit with C1 pin 2 left
unconnected and records the ERC outcome (an unconnected pin is an ERC
warning, not an error); it writes skidl_control_run.json instead.
"""

import hashlib
import json
import math
import sys
import time


def _file_sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _build_circuit(inputs, connect_capacitor_ground):
    from skidl import SKIDL, Net, Part

    vin = Net("IN")
    vout = Net("OUT")
    gnd = Net("GND")
    v1 = Part(
        "Simulation_SPICE", "VSIN", tool=SKIDL, value=inputs["vsin_value"],
        footprint=inputs["vsin_footprint"], tag="V1",
    )
    r1 = Part(
        "Device", "R", tool=SKIDL, value=inputs["r_value"],
        footprint=inputs["r_footprint"], tag="R1",
    )
    c1 = Part(
        "Device", "C", tool=SKIDL, value=inputs["c_value"],
        footprint=inputs["c_footprint"], tag="C1",
    )
    v1[1] += vin
    v1[2] += gnd
    r1[1] += vin
    r1[2] += vout
    c1[1] += vout
    if connect_capacitor_ground:
        c1[2] += gnd
    return v1, r1, c1


def _erc_counts():
    from skidl.logger import erc_logger

    return {
        "errors": erc_logger.error.count,
        "warnings": erc_logger.warning.count,
        "bare_errors": erc_logger.bare_error.count,
        "bare_warnings": erc_logger.bare_warning.count,
    }


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-unconnected"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    r_ohm = float(inputs["r_ohm"])
    c_f = float(inputs["c_f"])
    fc_hz = float(inputs["fc_hz"])
    if abs(1.0 / (2.0 * math.pi * r_ohm * c_f) - fc_hz) > 1e-12 * fc_hz:
        raise ValueError("smoke-case fc is inconsistent with R/C")
    import importlib.metadata

    import skidl
    from skidl import ERC, generate_netlist, netlist_to_skidl
    from skidl.logger import active_logger

    # Counters snapshot right after import: the six KICAD*_SYMBOL_DIR
    # warnings and the five fp-lib-table warnings are the expected
    # signature of a KiCad-free install (the probe uses SKiDL's
    # built-in Python libraries only, via tool=SKIDL).
    import_counts = {
        "warnings": active_logger.warning.count,
        "bare_warnings": active_logger.bare_warning.count,
        "errors": active_logger.error.count,
        "bare_errors": active_logger.bare_error.count,
    }
    _build_circuit(inputs, connect_capacitor_ground=(mode == "probe"))
    ERC()
    erc = _erc_counts()
    record = {
        "schema": "textlayout.skidl-run.v1",
        "mode": mode,
        "engine": (
            "SKiDL generate_netlist(tool=KICAD9) + ERC + "
            "netlist_to_skidl cross-check (upstream)"
        ),
        "skidl_version": str(importlib.metadata.version("skidl")),
        "skidl_module": skidl.__file__,
        "truth": {
            "r_ohm": r_ohm,
            "c_f": c_f,
            "fc_hz": fc_hz,
            "r_value": inputs["r_value"],
            "c_value": inputs["c_value"],
            "vsin_value": inputs["vsin_value"],
        },
        "import_counts": import_counts,
        "erc": erc,
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
        },
        "gates": {"max_rel_fc_error": float(inputs["gate_max_rel_fc_error"])},
    }
    if mode == "control-unconnected":
        with open("skidl_control_run.json", "w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2)
            handle.write("\\n")
        print(
            f"skidl control (unconnected C1 pin 2): ERC errors "
            f"{erc['errors']}, warnings {erc['warnings']}"
        )
        return 0
    bare_before = {
        "warnings": active_logger.bare_warning.count,
        "errors": active_logger.bare_error.count,
    }
    netlist = generate_netlist(tool=skidl.KICAD9, file="rc_lowpass.net", do_backup=False)
    generation = {
        "errors": active_logger.error.count,
        "warnings": active_logger.warning.count,
        "bare_errors": active_logger.bare_error.count - bare_before["errors"],
        "bare_warnings": active_logger.bare_warning.count - bare_before["warnings"],
    }
    record["generation"] = generation
    with open("rc_lowpass.net", "w", encoding="utf-8") as handle:
        handle.write(str(netlist))
    code = netlist_to_skidl("rc_lowpass.net")
    with open("skidl_roundtrip.py", "w", encoding="utf-8") as handle:
        handle.write(str(code))
    expected_lines = inputs["expected_roundtrip_lines"]
    cross_check = {
        "lines_found": {
            line: line in str(code) for line in expected_lines
        },
        "all_lines_found": all(
            line in str(code) for line in expected_lines
        ),
    }
    record["cross_check"] = cross_check
    record["results"].update(
        {
            "netlist_file": "rc_lowpass.net",
            "roundtrip_file": "skidl_roundtrip.py",
            "netlist_bytes": len(str(netlist).encode("utf-8")),
            "netlist_sha256": _file_sha256("rc_lowpass.net"),
            "roundtrip_bytes": len(str(code).encode("utf-8")),
            "roundtrip_sha256": _file_sha256("skidl_roundtrip.py"),
            "runtime_seconds": time.perf_counter() - started,
        }
    )
    with open("skidl_run.json", "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    print(
        f"skidl probe: R = {r_ohm} ohm, C = {c_f} F, "
        f"fc = {fc_hz} Hz, ERC errors {erc['errors']}, "
        f"warnings {erc['warnings']}, netlist "
        f"{record['results']['netlist_bytes']} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


class SkidlInput(BaseModel):
    """Explicit inputs for the fixed driven RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    skidl_version: str = Field(default=SKIDL_VERSION, pattern=r"^3\.0\.0$")
    skidl_main_commit: str = Field(default=SKIDL_MAIN_COMMIT, min_length=40, max_length=40)
    skidl_tag_commit: str = Field(default=SKIDL_TAG_COMMIT, min_length=40, max_length=40)
    sdist_sha256: str = Field(default=SKIDL_SDIST_SHA256, min_length=64, max_length=64)
    input_record: str = Field(default=INPUT_RECORD)
    driver_script: str = Field(default=DRIVER_SCRIPT)
    run_record: str = Field(default=RUN_RECORD)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD)
    netlist_file: str = Field(default=NETLIST_FILE)
    roundtrip_file: str = Field(default=ROUNDTRIP_FILE)
    r_ohm: float = Field(default=R_OHM, gt=0)
    c_f: float = Field(default=C_F, gt=0)
    fc_hz: float = Field(default=FC_HZ, gt=0)
    r_value: str = Field(default=R_VALUE, min_length=1)
    c_value: str = Field(default=C_VALUE, min_length=1)
    vsin_value: str = Field(default=VSIN_VALUE, min_length=1)
    r_footprint: str = Field(default=R_FOOTPRINT, min_length=1)
    c_footprint: str = Field(default=C_FOOTPRINT, min_length=1)
    vsin_footprint: str = Field(default=VSIN_FOOTPRINT, min_length=1)
    gate_max_rel_fc_error: float = Field(default=GATE_MAX_REL_FC_ERROR, gt=0)
    expected_roundtrip_lines: tuple[str, ...] = Field(default=EXPECTED_ROUNDTRIP_LINES)

    @model_validator(mode="after")
    def _model_consistent(self) -> "SkidlInput":
        if abs(rc_corner_frequency(self.r_ohm, self.c_f) - self.fc_hz) > 1e-12 * self.fc_hz:
            raise ValueError("fc_hz is inconsistent with r_ohm/c_f")
        if abs(parse_si_value(self.r_value) - self.r_ohm) > 1e-12 * self.r_ohm:
            raise ValueError("r_value is inconsistent with r_ohm")
        if abs(parse_si_value(self.c_value) - self.c_f) > 1e-12 * self.c_f:
            raise ValueError("c_value is inconsistent with c_f")
        return self


class SkidlRunAssessment(BaseModel):
    """Strict reading of a ``skidl_run.json`` plus its .net/roundtrip."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.skidl-run\.v1$")
    fc_hz: float = Field(gt=0)
    fc_rel_error: float = Field(ge=0)
    r_ohm: float = Field(gt=0)
    c_f: float = Field(gt=0)
    erc_errors: int = Field(ge=0)
    erc_warnings: int = Field(ge=0)
    gen_errors: int = Field(ge=0)
    netlist_valid: bool
    cross_check_ok: bool
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class SkidlControlAssessment(BaseModel):
    """Strict reading of a ``skidl_control_run.json`` (ERC control)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.skidl-run\.v1$")
    mode: str = Field(pattern=r"^control-unconnected$")
    erc_errors: int = Field(ge=0)
    erc_warnings: int = Field(ge=0)
    control_detected: bool


def default_input() -> SkidlInput:
    """The one predeclared smoke case, from the module-level truth."""

    return SkidlInput()


def assess_skidl_run(
    run: dict[str, Any], netlist_path: str | Path, roundtrip_path: str | Path
) -> SkidlRunAssessment:
    """Validate a run record and its .net/roundtrip, judging the gates.

    fc is recomputed here from the netlist file itself (read through
    the repository s-expression parser, validated against the smoke
    case, R/C values parsed back out), never trusted from the record's
    own flags: a record whose truth was altered, or a netlist whose R
    value was tampered with, must fail. Raises ``ValueError`` on a
    malformed record or an unparseable file.
    """

    try:
        results = run["results"]
        truth = run["truth"]
        recorded_version = str(run["skidl_version"])
        solver_success = bool(results["solver_success"])
        return_code = int(results["return_code"])
        truth_r = float(truth["r_ohm"])
        truth_c = float(truth["c_f"])
        truth_fc = float(truth["fc_hz"])
        erc = run["erc"]
        erc_errors = int(erc["errors"]) + int(erc["bare_errors"])
        erc_warnings = int(erc["warnings"]) + int(erc["bare_warnings"])
        generation = run["generation"]
        gen_errors = int(generation["errors"]) + int(generation["bare_errors"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"SKiDL run record is missing required fields: {exc}") from exc
    if not math.isfinite(truth_r) or truth_r <= 0:
        raise ValueError("SKiDL run record R is not positive finite")
    if not math.isfinite(truth_c) or truth_c <= 0:
        raise ValueError("SKiDL run record C is not positive finite")
    if not math.isfinite(truth_fc) or truth_fc <= 0:
        raise ValueError("SKiDL run record fc is not positive finite")
    canonical = default_input()
    truth_matches = (
        recorded_version == SKIDL_VERSION
        and truth_r == canonical.r_ohm
        and truth_c == canonical.c_f
        and truth_fc == canonical.fc_hz
    )
    try:
        netlist_text = Path(netlist_path).read_text(encoding="utf-8")
        netlist = parse_kicad_netlist(netlist_text)
        roundtrip_text = Path(roundtrip_path).read_text(encoding="utf-8")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"SKiDL netlist files are missing or invalid: {exc}") from exc
    validation = validate_skidl_netlist(netlist)
    read_r, read_c = extract_rc_from_netlist(netlist)
    fc_hz = rc_corner_frequency(read_r, read_c)
    fc_rel_error = abs(fc_hz - truth_fc) / truth_fc
    cross_check_ok = all(line in roundtrip_text for line in EXPECTED_ROUNDTRIP_LINES)
    all_pass = (
        solver_success
        and return_code == 0
        and truth_matches
        and validation.valid
        and read_r == truth_r
        and read_c == truth_c
        and fc_rel_error <= GATE_MAX_REL_FC_ERROR
        and erc_errors == 0
        and erc_warnings == 0
        and gen_errors == 0
        and cross_check_ok
    )
    return SkidlRunAssessment(
        record_schema=run["schema"],
        fc_hz=fc_hz,
        fc_rel_error=fc_rel_error,
        r_ohm=read_r,
        c_f=read_c,
        erc_errors=erc_errors,
        erc_warnings=erc_warnings,
        gen_errors=gen_errors,
        netlist_valid=validation.valid,
        cross_check_ok=cross_check_ok,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_skidl_control_run(run: dict[str, Any]) -> SkidlControlAssessment:
    """Validate an ERC control run: the fault must be detected.

    The control circuit leaves C1 pin 2 unconnected. SKiDL ERC reports
    an unconnected pin as a *warning*, not an error, so the control
    passes when ERC warnings are >= 1 (observed: 2 — the unconnected
    pin plus the single-pin GND net) and errors stay 0.
    """

    try:
        mode = str(run["mode"])
        erc = run["erc"]
        erc_errors = int(erc["errors"]) + int(erc["bare_errors"])
        erc_warnings = int(erc["warnings"]) + int(erc["bare_warnings"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"SKiDL control run record is missing required fields: {exc}") from exc
    return SkidlControlAssessment(
        record_schema=run["schema"],
        mode=mode,
        erc_errors=erc_errors,
        erc_warnings=erc_warnings,
        control_detected=(mode == "control-unconnected" and erc_errors == 0 and erc_warnings >= 1),
    )


def _prefix_from_skidl_smoke(launcher: Path) -> Path | None:
    """Map a ``skidl-smoke`` path to the install prefix, or None.

    Layout is ``$PREFIX/bin/skidl-smoke`` (the install script's
    launcher); anything else is not our install.
    """

    absolute = launcher.absolute()
    if len(absolute.parts) >= 2 and absolute.parts[-2] == "bin":
        return Path(*absolute.parts[:-2])
    return None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Resolve one explicit/env-var value to an install prefix."""

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        if (candidate / "venv" / "bin" / "python").is_file() and (
            candidate / "bin" / SKIDL_SMOKE_LAUNCHER
        ).is_file():
            return candidate.absolute()
        return None
    if candidate.is_file():
        if candidate.name == SKIDL_SMOKE_LAUNCHER:
            return _prefix_from_skidl_smoke(candidate)
        if candidate.name == "python":
            venv_bin = candidate.parent
            if venv_bin.name == "bin" and venv_bin.parent.name == "venv":
                return venv_bin.parent.parent.absolute()
        return None
    resolved = shutil.which(value)
    if resolved:
        return _prefix_from_skidl_smoke(Path(resolved))
    return None


def _locate_skidl(explicit: str | None = None) -> Path | None:
    """Locate the isolated SKiDL prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_SKIDL`` (a prefix directory, the
    ``skidl-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``skidl-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path is made
    absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(SKIDL_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(SKIDL_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_skidl_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{SKIDL_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_skidl_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_skidl(explicit: str | None = None) -> str | None:
    """Return the discovered isolated SKiDL install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_skidl(explicit)
    except (OSError, ValueError):
        return None
    return str(prefix) if prefix is not None else None


def _venv_python(prefix: Path) -> Path | None:
    """The isolated venv interpreter for one prefix, or None."""

    candidate = prefix / "venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def _venv_package_version(python: Path, package: str) -> str | None:
    """Version of ``package`` in the venv, via importlib.metadata, or None."""

    try:
        completed = subprocess.run(
            [
                str(python),
                "-c",
                f"import importlib.metadata; print(importlib.metadata.version({package!r}))",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = (completed.stdout or "").strip()
    return version or None


def _current_interpreter_has_skidl() -> bool:
    """True when ``skidl`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally. ``find_spec`` never executes the package
    ``__init__`` (which would warn about the missing KiCad libraries),
    so this is safe.
    """

    return importlib.util.find_spec("skidl") is not None


def skidl_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``skidl`` is importable there (a developer install).
    """

    prefix = _locate_skidl(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_skidl():
        return sys.executable
    return None


def skidl_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered SKiDL install, or None."""

    prefix = _locate_skidl(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "skidl")
    if _current_interpreter_has_skidl():
        try:
            import importlib.metadata

            return importlib.metadata.version("skidl")
        except Exception:
            return None
    return None


def skidl_available(explicit: str | None = None) -> bool:
    """True only when the pinned SKiDL 3.0.0 install is discoverable."""

    if skidl_python(explicit) is None:
        return False
    return skidl_version(explicit) == SKIDL_VERSION


@dataclass(frozen=True, slots=True)
class SkidlAdapter:
    """Fixed-probe SKiDL adapter satisfying ``SolverAdapter``."""

    name: str = "skidl"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_skidl(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return skidl_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed RC low-pass smoke-case inputs; no solve is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="skidl",
                readiness_level=0,
                reason=f"SKiDL probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="skidl",
                readiness_level=0,
                reason=f"SKiDL probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        driver = out / inputs.driver_script
        driver.write_text(_driver_source(), encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="skidl",
            readiness_level=2,
            reason="SKiDL RC low-pass probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "driver": str(driver),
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
        """Run the pinned upstream SKiDL probe and read back its netlist."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="skidl",
                readiness_level=prepared.readiness_level,
                reason="Prepared SKiDL run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = SkidlInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="skidl",
                readiness_level=prepared.readiness_level,
                reason=f"SKiDL probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="skidl",
                readiness_level=prepared.readiness_level,
                reason=("SKiDL 3.0.0 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = skidl_python(executable)
            if python is None:
                raise ValueError("SKiDL 3.0.0 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="skidl",
            )
            if execution.returncode != 0:
                raise ValueError(f"SKiDL probe run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            netlist_path = out / inputs.netlist_file
            roundtrip_path = out / inputs.roundtrip_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_skidl_run(record, netlist_path, roundtrip_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "SKiDL run record")
            require_artifact(netlist_path, "SKiDL KiCad netlist")
            require_artifact(roundtrip_path, "SKiDL roundtrip code")
            require_artifact(execution.stdout_path, "SKiDL stdout")
            require_artifact(execution.stderr_path, "SKiDL stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="skidl",
                readiness_level=prepared.readiness_level,
                reason=f"SKiDL probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The fc-only comparison is the truthful record of the read-back
        # corner frequency, and it stays in extracted_quantities. The
        # result-level comparison is a different thing: the shared
        # ``SimulationResult.physics_verified`` property treats a passing
        # top-level comparison as a physics-verified claim, so a run
        # rejected by any other gate (ERC, netlist, cross-check) must not
        # carry one -- otherwise ``result.to_dict()`` would report
        # ``physics_verified: true`` for a run ``verify()`` rejects.
        fc_comparison = target_comparison(
            assessment.fc_hz,
            FC_HZ,
            GATE_MAX_REL_FC_ERROR * 100.0,
            "series-RC low-pass corner frequency fc",
        )
        quantities: dict[str, Any] = {
            "fc_hz": assessment.fc_hz,
            "fc_rel_error": assessment.fc_rel_error,
            "r_ohm": assessment.r_ohm,
            "c_f": assessment.c_f,
            "erc_errors": assessment.erc_errors,
            "erc_warnings": assessment.erc_warnings,
            "gen_errors": assessment.gen_errors,
            "netlist_valid": assessment.netlist_valid,
            "cross_check_ok": assessment.cross_check_ok,
            "fc_comparison": fc_comparison,
            "all_gates_pass": all_pass,
            "skidl_version": record["skidl_version"],
            "skidl_tag_commit": SKIDL_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "netlist": str(netlist_path),
                "roundtrip": str(roundtrip_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        for sidecar, key in (
            ("run_skidl_probe.log", "skidl_log"),
            ("run_skidl_probe.erc", "skidl_erc"),
        ):
            sidecar_path = out / sidecar
            if sidecar_path.is_file() and sidecar_path.stat().st_size > 0:
                artifacts[key] = str(sidecar_path)
        return SimulationResult(
            status="executed",
            solver="skidl",
            readiness_level=4 if all_pass else 3,
            reason=(
                "SKiDL 3.0.0 generated a KiCad netlist for the driven "
                "series-RC low-pass whose read-back R/C values recover "
                "fc within the gate, with clean ERC and a matching "
                "netlist_to_skidl cross-check."
                if all_pass
                else "SKiDL 3.0.0 probe executed; the fc/ERC/netlist gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: see the note above. A passing
            # fc comparison must not mint physics_verified when another
            # gate failed.
            target_comparison=(
                target_comparison(
                    assessment.fc_hz,
                    FC_HZ,
                    GATE_MAX_REL_FC_ERROR * 100.0,
                    "series-RC low-pass corner frequency",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed driven series-RC low-pass probe only; not a "
                "simulation, schematic, PCB-layout, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"SKiDL {record['skidl_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> SkidlRunAssessment:
        """Read a ``skidl_run.json`` and its .net/roundtrip, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"SKiDL run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("SKiDL run record is not a JSON object")
        return assess_skidl_run(record, directory / NETLIST_FILE, directory / ROUNDTRIP_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the extracted fc.

        The error is recomputed from the extracted and model fc values,
        never copied from a caller-supplied pass flag, and the contract
        itself rejects a PHYSICS_VERIFIED claim that lacks a solver, a
        parser, an extracted value, or existing non-empty solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("fc_hz")
        target = FC_HZ
        if isinstance(extracted, (int, float)) and math.isfinite(extracted) and target != 0:
            error_pct: float | None = abs(float(extracted) - float(target)) / float(target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=("series-RC low-pass corner frequency fc vs 1/(2*pi*R*C)"),
            target_value=float(target),
            target_unit="Hz",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="Hz",
            analytical_value=float(target),
            analytical_model="series RC low-pass, fc = 1/(2*pi*R*C) (R = 1 kOhm, C = 10 nF)",
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_REL_FC_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "SKiDL 3.0.0",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts[key] for key in ("input", "driver") if key in result.artifacts]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "netlist", "roundtrip", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.skidl_adapter.SkidlAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted fc, no in-tolerance target comparisons, or no
        retained solver outputs must not verify: the shared evidence
        contract is the only place the PHYSICS_VERIFIED claim can be
        minted. The fc gate is recomputed here from the extracted
        ``fc_hz`` against ``FC_HZ`` — a supplied ``fc_comparison`` flag
        saying ``within_tolerance`` is never trusted on its own.
        """

        if result.solver != "skidl" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        fc_value = result.extracted_quantities.get("fc_hz")
        if (
            not isinstance(fc_value, (int, float))
            or not math.isfinite(fc_value)
            or abs(float(fc_value) - FC_HZ) / FC_HZ > GATE_MAX_REL_FC_ERROR
        ):
            return False
        fc_comparison = result.extracted_quantities.get("fc_comparison")
        if not isinstance(fc_comparison, dict) or fc_comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the fc recomputed from the R/C values
        read back out of the upstream SKiDL 3.0.0 KiCad netlist of the
        driven series-RC low-pass agrees with the exact
        ``1/(2*pi*R*C)`` value within the stated gate, with clean ERC
        and a matching ``netlist_to_skidl`` cross-check. No simulation,
        schematic, PCB-layout, or full-toolkit claim is implied.
        """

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
            "schema": "textlayout.skidl-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "skidl",
            "required_skidl_version": SKIDL_VERSION,
            "source_pin": SKIDL_TAG_COMMIT,
            "source_main_commit": SKIDL_MAIN_COMMIT,
            "sdist_sha256": SKIDL_SDIST_SHA256,
            "quantity": "series-RC low-pass corner frequency fc vs 1/(2*pi*R*C)",
            "gates": {
                "max_rel_fc_error": GATE_MAX_REL_FC_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.skidl_adapter.SkidlAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "C_F",
    "C_FOOTPRINT",
    "C_VALUE",
    "EXPECTED_COMPONENTS",
    "EXPECTED_NETS",
    "EXPECTED_ROUNDTRIP_LINES",
    "EXPECTED_TOOL",
    "FC_HZ",
    "GATE_MAX_REL_FC_ERROR",
    "KINET2PCB_VERSION",
    "INSPICE_VERSION",
    "NUMPY_VERSION",
    "R_FOOTPRINT",
    "R_OHM",
    "R_VALUE",
    "SCHEMATIZER_VERSION",
    "SKIDL_CACHE_DIRNAME",
    "SKIDL_ENV_VAR",
    "SKIDL_LICENSE",
    "SKIDL_MAIN_COMMIT",
    "SKIDL_SDIST",
    "SKIDL_SDIST_SHA256",
    "SKIDL_SMOKE_LAUNCHER",
    "SKIDL_SOURCE",
    "SKIDL_TAG_COMMIT",
    "SKIDL_VERSION",
    "VSIN_FOOTPRINT",
    "VSIN_VALUE",
    "KicadComponent",
    "KicadNet",
    "KicadNetlist",
    "SkidlAdapter",
    "SkidlControlAssessment",
    "SkidlInput",
    "SkidlNetlistValidation",
    "SkidlRunAssessment",
    "assess_skidl_control_run",
    "assess_skidl_run",
    "default_input",
    "discover_skidl",
    "extract_rc_from_netlist",
    "normalize_netlist_text",
    "parse_kicad_netlist",
    "parse_sexp",
    "parse_si_value",
    "rc_corner_frequency",
    "skidl_available",
    "skidl_python",
    "skidl_version",
    "validate_skidl_netlist",
]
