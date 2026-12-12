"""Typed KiCad adapter: schematic ERC + netlist export probe via kicad-cli.

KiCad (canonical upstream ``gitlab.com/kicad/code/kicad``, mirrored at
``github.com/KiCad/kicad-source-mirror``; GPL-3.0) is the open-source
EDA suite for schematic capture and PCB layout. This adapter drives the
pinned KiCad 10.0.8 ``kicad-cli`` binary as an external process only:
KiCad code is never imported, linked, or vendored -- the adapter writes
a schematic file, invokes the user-installed binary headless, and reads
back the ERC report and the exported netlist with stdlib only.

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with an
independent re-read: a driven series-RC low-pass (VSIN AC source,
``R = 1 kOhm``, ``C = 10 nF``, ``fc = 1/(2*pi*R*C) =
15915.494309189537 Hz``) authored as a KiCad schematic
(``rc_lowpass.kicad_sch``), checked by ``kicad-cli sch erc`` (JSON
report, all severities; the gate is 0 errors and 0 warnings), exported
with ``kicad-cli sch export netlist --format kicadsexpr``, and read
back by the repository's own stdlib s-expression parser. The read-back
components, values, and net pin membership must match the predeclared
circuit exactly, and ``fc`` recomputed from the read-back R/C values
must agree with the exact value within 1e-9 relative. A control
schematic with C1 pin 2 left unconnected must be caught by ERC, which
proves the ERC gate can fail. This is the same series-RC low-pass the
ngspice (#051), xschem (#055), and SKiDL (#045) probes use; SKiDL
writes a KiCad-format netlist without KiCad installed, while this item
covers KiCad itself -- its schematic data model, its ERC, and its
netlist writer. No GUI, PCB layout, footprint assignment, SPICE
simulation, or full-toolkit claim is covered.

Three upstream facts a reader must not re-discover:

1. **The schematic must embed its symbols, and the project files must
   sit next to it.** A ``.kicad_sch`` whose ``(lib_symbols ...)`` block
   is empty does not resolve pin geometry from the symbol libraries:
   ERC reports every pin unconnected and the netlist carries unnamed
   ``Net-(R1-Pad??)`` nets (measured on 10.0.8). The adapter therefore
   extracts the five symbol definitions it uses (``Device:R``,
   ``Device:C``, ``Simulation_SPICE:VSIN``, ``power:GND``,
   ``power:PWR_FLAG``) from the installed KiCad symbol libraries at
   run time and embeds them, exactly as the KiCad GUI does when it
   saves a schematic; no library content is vendored in this
   repository's source. Without a ``.kicad_pro`` project file and a
   project ``sym-lib-table`` naming the three libraries, ERC adds one
   ``lib_symbol_issues`` warning per placed symbol ("The current
   configuration does not include the symbol library ..."); with both
   files present the same schematic is ERC-clean (0 violations).
2. **Net names and pin types differ from SKiDL's writer.** KiCad's own
   exporter writes netlist ``(version "E")``, tool string
   ``Eeschema 10.0.8-10.0.8~ubuntu24.04.1``, sheet-local net names with
   a leading slash (``/IN``, ``/OUT``; the power net stays ``GND``),
   and lowercase pin types (``passive``). SKiDL (#045) writes version
   ``D``, bare net names, and ``PASSIVE``. The validator here pins the
   KiCad-native spellings.
3. **The only run-varying fields are dates, the source path, and
   timestamps.** The schematic is byte-deterministic (fixed UUIDv5
   identifiers, symbols extracted verbatim). The exported netlist
   varies only in its ``(date ...)`` line, the absolute ``(source
   ...)`` path, and the per-component ``(tstamps ...)`` UUIDs; the ERC
   JSON varies only in ``date`` and ``source``. Repeat runs are
   byte-identical after normalizing those fields.

The install is a system package install (Ubuntu 24.04, KiCad team's
``kicad-10.0-releases`` Launchpad PPA), not an isolated prefix: KiCad
ships no PyPI distribution and the probe needs the symbol libraries
that only the system packages lay out in the expected tree. See
``docs/integrations/kicad.md`` for the pinned .deb hashes and the one
packaging wrinkle on this VM (a locally repackaged
``libpoppler-glib8t64`` with a relaxed exact-version pin).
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
import uuid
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

KICAD_SOURCE = "https://github.com/KiCad/kicad-source-mirror"
KICAD_CANONICAL_SOURCE = "https://gitlab.com/kicad/code/kicad"
KICAD_HOMEPAGE = "https://www.kicad.org"
#: Pinned release: KiCad 10.0.8 (tag ``10.0.8``, tag commit below,
#: verified via the GitHub mirror API; the canonical upstream is
#: GitLab and the mirror is KiCad's own). The Ubuntu packages are
#: ``10.0.8~ubuntu24.04.1`` from the KiCad team's
#: ``kicad-10.0-releases`` Launchpad PPA; the main .deb is pinned by
#: sha256 and size below, the library .debs in the plugin manifest.
KICAD_VERSION = "10.0.8"
KICAD_PACKAGE_VERSION = "10.0.8~ubuntu24.04.1"
KICAD_TAG_COMMIT = "e432beac2668303194ba2040274f9e5efe773fc0"
KICAD_DEB = "kicad_10.0.8~ubuntu24.04.1_amd64.deb"
KICAD_DEB_SHA256 = "38721bf8c584e9191e4f2738a4a7204f0062e4cc2c47e17c7614384d55b87e48"
KICAD_DEB_BYTES = 48034236
KICAD_DEB_URL = (
    "https://ppa.launchpadcontent.net/kicad/kicad-10.0-releases/ubuntu/"
    "pool/main/k/kicad/kicad_10.0.8~ubuntu24.04.1_amd64.deb"
)
#: sha256 of the installed ``/usr/bin/kicad-cli`` (measured after the
#: system install; ``kicad-cli --version`` prints the version, so the
#: sha256 is a second identity check, not the only one).
KICAD_CLI_SHA256 = "a2625a7d5c3fc5be5e892927d0c0580ff1583f7afff32fc6e0f615bd316a7481"
KICAD_LICENSE = "GPL-3.0"
KICAD_ENV_VAR = "TEXTLAYOUT_KICAD"
KICAD_CLI_NAME = "kicad-cli"
#: A newer stable point release exists upstream (tag ``10.0.9``,
#: 2026-12-12, commit below); the pin stays at the installed and
#: verified 10.0.8, so there is an honest pin-vs-latest gap.
KICAD_LATEST_TAG = "10.0.9"
KICAD_LATEST_TAG_COMMIT = "dbb37d93a26b6d60541c95be4c5ef2bf992c1ab3"

#: Fixed smoke case (predeclared): driven series-RC low-pass, the same
#: circuit the ngspice (#051), xschem (#055), and SKiDL (#045) probes
#: use. VSIN (AC 1 V) drives IN; R = 1 kOhm IN -> OUT; C = 10 nF
#: OUT -> GND. fc = 1 / (2*pi*R*C) = 15915.494309189537 Hz.
R_OHM = 1000.0
C_F = 10e-9
FC_HZ = 15915.494309189537
R_VALUE = "1k"
C_VALUE = "10n"
VSIN_VALUE = "VSIN"
VSIN_SIM_PARAMS = "dc=0 ampl=1 f=1k ac=1"

#: Acceptance gate (predeclared): fc recomputed from the read-back R/C
#: values must agree with the exact value within 1e-9 relative. The
#: observed error is exactly 0.0 (same float formula both sides), so
#: the gate sits far above the observed error while still rejecting a
#: wrong value, a wrong unit suffix, or a mis-parsed netlist.
GATE_MAX_REL_FC_ERROR = 1e-9

#: Symbol libraries the probe schematic draws from, as
#: (library name, library file, symbol names). The definitions are
#: extracted from the installed libraries at run time and embedded in
#: the generated schematic; nothing is vendored.
SYMBOL_LIBRARIES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Device", "Device.kicad_sym", ("R", "C")),
    ("Simulation_SPICE", "Simulation_SPICE.kicad_sym", ("VSIN",)),
    ("power", "power.kicad_sym", ("GND", "PWR_FLAG")),
)

#: Expected netlist contents, keyed by reference designator:
#: (library, part, value).
EXPECTED_COMPONENTS: dict[str, tuple[str, str, str]] = {
    "V1": ("Simulation_SPICE", "VSIN", VSIN_VALUE),
    "R1": ("Device", "R", R_VALUE),
    "C1": ("Device", "C", C_VALUE),
}
#: Expected nets: net name -> {(ref, pin)} (all pins passive). KiCad
#: prefixes sheet-local label nets with ``/``; the power net is bare.
EXPECTED_NETS: dict[str, frozenset[tuple[str, str]]] = {
    "/IN": frozenset({("V1", "1"), ("R1", "1")}),
    "/OUT": frozenset({("R1", "2"), ("C1", "1")}),
    "GND": frozenset({("V1", "2"), ("C1", "2")}),
}
#: The netlist format version KiCad 10.0.8 writes, and the exact tool
#: string its exporter emits for the pinned Ubuntu package.
EXPECTED_NETLIST_VERSION = "E"
EXPECTED_TOOL = "Eeschema 10.0.8-10.0.8~ubuntu24.04.1"

INPUT_RECORD = "kicad_smoke_input.json"
RUN_RECORD = "kicad_run.json"
CONTROL_RUN_RECORD = "kicad_control_run.json"
SCHEMATIC_FILE = "rc_lowpass.kicad_sch"
PROJECT_FILE = "rc_lowpass.kicad_pro"
NETLIST_FILE = "rc_lowpass.net"
ERC_FILE = "rc_lowpass-erc.json"
CONTROL_SCHEMATIC_FILE = "rc_lowpass_control.kicad_sch"
CONTROL_PROJECT_FILE = "rc_lowpass_control.kicad_pro"
CONTROL_ERC_FILE = "rc_lowpass_control-erc.json"

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")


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
    """Parse a KiCad value string such as ``1k`` or ``10n`` to SI units.

    Accepts an optional decimal/exponent mantissa plus one SI suffix
    (``p``/``n``/``u``/``m``/``k``/``M``/``G``/``T``). Raises
    ``ValueError`` on anything else (``VSIN`` is a part name, not an
    SI value, and must not parse).
    """

    match = _SI_VALUE_RE.match(text)
    if match is None:
        raise ValueError(f"not an SI value: {text!r}")
    value = float(match.group(1)) * _SI_SUFFIXES[match.group(2)]
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"SI value is not positive finite: {text!r}")
    return value


# --- KiCad s-expression parsing (stdlib only) ------------------------------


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


def _children(node: list[Any], head: str) -> list[list[Any]]:
    return [child for child in node[1:] if isinstance(child, list) and child and child[0] == head]


def _first_text(node: list[Any], head: str) -> str | None:
    for child in node[1:]:
        if isinstance(child, list) and child and child[0] == head and len(child) == 2:
            value = child[1]
            return value if isinstance(value, str) else None
    return None


@dataclass(frozen=True, slots=True)
class KicadComponent:
    """One ``(comp ...)`` entry of a KiCad netlist."""

    ref: str
    library: str
    part: str
    value: str
    fields: tuple[tuple[str, str], ...]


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
        if ref is None or value is None:
            raise ValueError("KiCad netlist component is missing ref/value")
        libsource = _children(comp, "libsource")
        if len(libsource) != 1:
            raise ValueError(
                f"KiCad netlist component {ref} must contain exactly one (libsource ...)"
            )
        library = _first_text(libsource[0], "lib")
        part = _first_text(libsource[0], "part")
        if library is None or part is None:
            raise ValueError(f"KiCad netlist component {ref} is missing (lib ...)/(part ...)")
        fields: list[tuple[str, str]] = []
        for fields_node in _children(comp, "fields"):
            for field in _children(fields_node, "field"):
                name = _first_text(field, "name")
                if name is not None and len(field) == 3 and isinstance(field[2], str):
                    fields.append((name, field[2]))
        components.append(
            KicadComponent(
                ref=ref,
                library=library,
                part=part,
                value=value,
                fields=tuple(fields),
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
class KicadNetlistValidation:
    """Result of checking a parsed netlist against the smoke case."""

    version_ok: bool
    tool_ok: bool
    components_ok: bool
    nets_ok: bool
    sim_params_ok: bool

    @property
    def valid(self) -> bool:
        return (
            self.version_ok
            and self.tool_ok
            and self.components_ok
            and self.nets_ok
            and self.sim_params_ok
        )


def validate_kicad_netlist(netlist: KicadNetlist) -> KicadNetlistValidation:
    """Check a parsed netlist against the predeclared smoke case.

    The version must be ``E``, the tool string exactly the pinned
    exporter's, the components exactly V1/R1/C1 with the predeclared
    library/part/value (V1 also carrying the predeclared ``Sim.Params``
    field), and the nets exactly ``/IN``/``/OUT``/``GND`` with the
    predeclared pin membership (all passive). Anything else -- an
    extra part, a changed value, a dropped node -- fails.
    """

    components_ok = len(netlist.components) == len(EXPECTED_COMPONENTS)
    sim_params_ok = False
    if components_ok:
        by_ref = {component.ref: component for component in netlist.components}
        if set(by_ref) != set(EXPECTED_COMPONENTS):
            components_ok = False
        else:
            for ref, (library, part, value) in EXPECTED_COMPONENTS.items():
                component = by_ref[ref]
                if (
                    component.library != library
                    or component.part != part
                    or component.value != value
                ):
                    components_ok = False
            sim_params_ok = ("Sim.Params", VSIN_SIM_PARAMS) in by_ref["V1"].fields
    nets_ok = len(netlist.nets) == len(EXPECTED_NETS)
    if nets_ok:
        by_name = {net.name: net for net in netlist.nets}
        if set(by_name) != set(EXPECTED_NETS):
            nets_ok = False
        else:
            for name, expected_nodes in EXPECTED_NETS.items():
                observed = frozenset((ref, pin) for ref, pin, _pintype in by_name[name].nodes)
                pintypes_ok = all(
                    pintype == "passive" for _ref, _pin, pintype in by_name[name].nodes
                )
                if observed != expected_nodes or not pintypes_ok:
                    nets_ok = False
    return KicadNetlistValidation(
        version_ok=netlist.version == EXPECTED_NETLIST_VERSION,
        tool_ok=netlist.tool == EXPECTED_TOOL,
        components_ok=components_ok,
        nets_ok=nets_ok,
        sim_params_ok=sim_params_ok,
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
    """Normalize the run-varying fields of a KiCad ``.net`` file.

    The ``(date ...)`` line, the absolute ``(source ...)`` path, and
    the per-component UUID ``(tstamps ...)`` vary between runs and
    output directories; everything else (components, values, nets, net
    codes) is deterministic for the fixed schematic.
    """

    normalized = re.sub(r'\(date "[^"]*"\)', '(date "X")', text)
    normalized = re.sub(r'\(source "[^"]*\.kicad_sch"\)', '(source "X")', normalized)
    normalized = re.sub(
        r'\(tstamps "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"\)',
        '(tstamps "X")',
        normalized,
    )
    return normalized


@dataclass(frozen=True, slots=True)
class KicadErcReport:
    """Counts read back from a ``kicad-cli sch erc --format json`` report."""

    kicad_version: str
    errors: int
    warnings: int
    exclusions: int
    violation_types: tuple[str, ...]


def parse_erc_report(text: str) -> KicadErcReport:
    """Parse an ERC JSON report, counting violations by severity.

    Raises ``ValueError`` on malformed JSON or a report missing the
    ``kicad_version``/``sheets`` structure kicad-cli 10.0.8 writes.
    """

    try:
        report = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"ERC report is not valid JSON: {exc}") from exc
    if not isinstance(report, dict):
        raise ValueError("ERC report is not a JSON object")
    version = report.get("kicad_version")
    sheets = report.get("sheets")
    if not isinstance(version, str) or not isinstance(sheets, list):
        raise ValueError("ERC report is missing kicad_version/sheets")
    errors = warnings = exclusions = 0
    types: list[str] = []
    for sheet in sheets:
        if not isinstance(sheet, dict):
            raise ValueError("ERC report sheet is not a JSON object")
        violations = sheet.get("violations")
        if not isinstance(violations, list):
            raise ValueError("ERC report sheet is missing violations")
        for violation in violations:
            if not isinstance(violation, dict):
                raise ValueError("ERC violation is not a JSON object")
            severity = violation.get("severity")
            vtype = violation.get("type")
            if severity == "error":
                errors += 1
            elif severity == "warning":
                warnings += 1
            elif severity == "exclusion":
                exclusions += 1
            else:
                raise ValueError(f"ERC violation has unknown severity: {severity!r}")
            types.append(str(vtype))
    return KicadErcReport(
        kicad_version=version,
        errors=errors,
        warnings=warnings,
        exclusions=exclusions,
        violation_types=tuple(sorted(types)),
    )


# --- Schematic authoring ----------------------------------------------------


def _extract_symbol_definition(library_text: str, symbol_name: str) -> str:
    """Extract one ``(symbol "NAME" ...)`` block from a .kicad_sym file.

    The block is returned verbatim (balanced-paren scan, string-aware);
    the caller renames it to its ``Library:NAME`` form for embedding.
    Raises ``ValueError`` when the symbol is absent or unbalanced.
    """

    marker = f'(symbol "{symbol_name}"'
    start = library_text.find(marker)
    if start < 0:
        raise ValueError(f"symbol {symbol_name!r} not found in library")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(library_text)):
        char = library_text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return library_text[start : index + 1]
    raise ValueError(f"symbol {symbol_name!r} definition is unbalanced")


def embedded_symbol_definitions(symbol_dir: Path) -> tuple[str, ...]:
    """The five probe symbol definitions, extracted from installed libraries.

    Each definition is renamed from ``(symbol "R" ...)`` to the
    ``(symbol "Device:R" ...)`` form KiCad embeds in a schematic's
    ``(lib_symbols ...)`` block. Raises ``ValueError``/``OSError``
    when a library file or symbol is missing.
    """

    definitions: list[str] = []
    for library, filename, symbol_names in SYMBOL_LIBRARIES:
        text = (symbol_dir / filename).read_text(encoding="utf-8")
        for symbol_name in symbol_names:
            definition = _extract_symbol_definition(text, symbol_name)
            definition = definition.replace(
                f'(symbol "{symbol_name}"', f'(symbol "{library}:{symbol_name}"', 1
            )
            definitions.append(definition)
    return tuple(definitions)


def _uuid(tag: str) -> str:
    """Deterministic UUIDv5 for one schematic element."""

    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"textlayout-kicad-{tag}"))


_SHEET_UUID = _uuid("rc-lowpass-sheet")


def _wire(x1: float, y1: float, x2: float, y2: float, tag: str) -> str:
    return (
        f"(wire (pts (xy {x1} {y1}) (xy {x2} {y2})) "
        f'(stroke (width 0) (type default)) (uuid "{_uuid(tag)}"))'
    )


def _label(name: str, x: float, y: float, tag: str) -> str:
    return (
        f'(label "{name}" (at {x} {y} 0) '
        f'(effects (font (size 1.27 1.27)) (justify left bottom)) (uuid "{_uuid(tag)}"))'
    )


def _placed_symbol(
    lib_id: str,
    x: float,
    y: float,
    ref: str,
    value: str,
    pins: tuple[str, ...],
    tag: str,
    extra_properties: tuple[tuple[str, str], ...] = (),
) -> str:
    properties: list[str] = []
    for name, prop_value, px, py, hide in (
        ("Reference", ref, x + 2.54, y, False),
        ("Value", value, x + 2.54, y + 2.54, False),
        ("Footprint", "", x, y, True),
        ("Datasheet", "", x, y, True),
        ("Description", "", x, y, True),
    ):
        hide_text = " (hide yes)" if hide else ""
        properties.append(
            f'(property "{name}" "{prop_value}" (at {px} {py} 0){hide_text} '
            f"(effects (font (size 1.27 1.27))))"
        )
    for name, prop_value in extra_properties:
        properties.append(
            f'(property "{name}" "{prop_value}" (at {x} {y} 0) (hide yes) '
            f"(effects (font (size 1.27 1.27))))"
        )
    pin_text = " ".join(f'(pin "{pin}" (uuid "{_uuid(f"{tag}-pin{pin}")}"))' for pin in pins)
    return (
        f'(symbol (lib_id "{lib_id}") (at {x} {y} 0) (unit 1) '
        f"(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) "
        f'(uuid "{_uuid(tag)}") {" ".join(properties)} {pin_text} '
        f'(instances (project "" (path "/{_SHEET_UUID}" (reference "{ref}") '
        f'(unit 1) (value "{value}") (footprint "")))))'
    )


def build_schematic_text(
    symbol_dir: Path, *, connect_capacitor_ground: bool = True
) -> str:
    """Author the series-RC low-pass schematic as KiCad s-expression text.

    Layout (mm, schematic coordinates, pin world position is
    ``(x, y - pin_y)`` for an unrotated symbol): V1 (VSIN) at
    (50.8, 63.5) drives IN up and across to R1 (Device:R, 1k) at
    (76.2, 50.8); R1 pin 2 wires down the OUT node to C1 (Device:C,
    10n) at (76.2, 76.2); V1 pin 2 and C1 pin 2 wire to ``power:GND``
    symbols, with a ``power:PWR_FLAG`` on the GND net so ERC sees a
    power source. With ``connect_capacitor_ground=False`` the C1
    pin-2 wire and its GND symbol are omitted -- the ERC control,
    which ERC must catch as an unconnected pin. Identifiers are fixed
    UUIDv5 values, so the text is byte-deterministic for a given
    installed symbol library.
    """

    parts: list[str] = [
        _wire(50.8, 58.42, 50.8, 46.99, "wire-v1-up"),
        _wire(50.8, 46.99, 76.2, 46.99, "wire-in"),
        _wire(76.2, 54.61, 76.2, 72.39, "wire-out"),
        _wire(50.8, 68.58, 50.8, 73.66, "wire-v1-gnd"),
        _wire(45.72, 73.66, 50.8, 73.66, "wire-pwr-flag"),
        _label("IN", 63.5, 46.99, "label-in"),
        _label("OUT", 76.2, 63.5, "label-out"),
        _placed_symbol(
            "Simulation_SPICE:VSIN",
            50.8,
            63.5,
            "V1",
            VSIN_VALUE,
            ("1", "2"),
            "v1",
            extra_properties=(
                ("Sim.Device", "V"),
                ("Sim.Type", "SIN"),
                ("Sim.Pins", "1=+ 2=-"),
                ("Sim.Params", VSIN_SIM_PARAMS),
            ),
        ),
        _placed_symbol("Device:R", 76.2, 50.8, "R1", R_VALUE, ("1", "2"), "r1"),
        _placed_symbol("Device:C", 76.2, 76.2, "C1", C_VALUE, ("1", "2"), "c1"),
        _placed_symbol("power:GND", 50.8, 73.66, "#PWR01", "GND", ("1",), "gnd1"),
        _placed_symbol("power:PWR_FLAG", 45.72, 73.66, "#FLG01", "PWR_FLAG", ("1",), "flg1"),
    ]
    if connect_capacitor_ground:
        parts.insert(4, _wire(76.2, 80.01, 76.2, 85.09, "wire-c1-gnd"))
        parts.append(
            _placed_symbol("power:GND", 76.2, 85.09, "#PWR02", "GND", ("1",), "gnd2")
        )
    definitions = embedded_symbol_definitions(symbol_dir)
    lib_symbols = "\n".join(definitions)
    body = "\n".join(parts)
    return (
        "(kicad_sch\n"
        "\t(version 20231120)\n"
        '\t(generator "eeschema")\n'
        '\t(generator_version "8.0")\n'
        f'\t(uuid "{_SHEET_UUID}")\n'
        '\t(paper "A4")\n'
        '\t(title_block (title "KiCadProbe series RC low-pass") (rev "1") '
        '(comment 1 "R = 1 kOhm, C = 10 nF, fc = 15915.494309189537 Hz"))\n'
        f"\t(lib_symbols\n{lib_symbols}\n\t)\n"
        f"{body}\n"
        '\t(sheet_instances (path "/" (page "1")))\n'
        "\t(embedded_fonts no)\n"
        ")\n"
    )


def sym_lib_table_text(symbol_dir: Path) -> str:
    """Project ``sym-lib-table`` naming the three probe libraries.

    Without this table (and a ``.kicad_pro`` next to the schematic)
    ERC warns once per placed symbol that its library is not in the
    current configuration; with it the probe schematic is ERC-clean.
    URIs are absolute paths into the discovered symbol directory.
    """

    lines = ["(sym_lib_table", "\t(version 7)"]
    for library, filename, _symbols in SYMBOL_LIBRARIES:
        uri = (symbol_dir / filename).as_posix()
        lines.append(
            f'\t(lib (name "{library}") (type "KiCad") (uri "{uri}") '
            f'(options "") (descr ""))'
        )
    lines.append(")")
    return "\n".join(lines) + "\n"


FP_LIB_TABLE_TEXT = "(fp_lib_table\n\t(version 7)\n)\n"
PROJECT_TEXT = "{}\n"


# --- Discovery --------------------------------------------------------------


def _cli_from_value(value: str | None) -> Path | None:
    """Resolve one explicit/env-var value to a kicad-cli path, or None.

    Accepts the ``kicad-cli`` binary itself, the sibling ``kicad``
    binary, a directory containing ``kicad-cli`` (or ``bin/kicad-cli``),
    or a ``PATH`` name. The path is made absolute WITHOUT resolving
    symlinks, so a symlinked install keeps its own share tree.
    """

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        for relative in (KICAD_CLI_NAME, f"bin/{KICAD_CLI_NAME}"):
            cli = candidate / relative
            if cli.is_file() and os.access(cli, os.X_OK):
                return cli.absolute()
        return None
    if candidate.is_file():
        if candidate.name == KICAD_CLI_NAME:
            return candidate.absolute()
        if candidate.name == "kicad":
            sibling = candidate.parent / KICAD_CLI_NAME
            if sibling.is_file():
                return sibling.absolute()
        return None
    resolved = shutil.which(value)
    if resolved and Path(resolved).name == KICAD_CLI_NAME:
        return Path(resolved).absolute()
    return None


def _locate_kicad_cli(explicit: str | None = None) -> Path | None:
    """Locate kicad-cli without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_KICAD``, ``kicad-cli`` on ``PATH``,
    then the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory (``bin/kicad-cli``).
    """

    for value in (
        explicit,
        os.environ.get(KICAD_ENV_VAR) if explicit is None else None,
    ):
        cli = _cli_from_value(value)
        if cli is not None:
            return cli
        if value:
            return None
    resolved = shutil.which(KICAD_CLI_NAME)
    if resolved:
        return Path(resolved).absolute()
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{KICAD_CLI_NAME}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return candidate.absolute()
            except OSError:
                continue
    return None


def discover_kicad(explicit: str | None = None) -> str | None:
    """Return the discovered kicad-cli path, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        cli = _locate_kicad_cli(explicit)
    except (OSError, ValueError):
        return None
    return str(cli) if cli is not None else None


def kicad_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered kicad-cli, or None.

    Runs ``kicad-cli --version`` (a version probe, not a workload) and
    parses the first ``X.Y.Z`` in its output.
    """

    cli = _locate_kicad_cli(explicit)
    if cli is None:
        return None
    try:
        completed = subprocess.run(
            [str(cli), "--version"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout or "")
    return match.group(1) if match else None


def kicad_symbol_dir(explicit: str | None = None) -> Path | None:
    """Directory holding the installed KiCad symbol libraries, or None.

    Search order: ``KICAD10_SYMBOL_DIR``/``KICAD9_SYMBOL_DIR``/
    ``KICAD_SYMBOL_DIR`` environment variables, ``share/kicad/symbols``
    relative to the kicad-cli install prefix, then the standard Linux
    system locations. A directory qualifies only when all three probe
    library files exist in it. macOS/Windows layouts are remaining
    scope and are not guessed here.
    """

    candidates: list[Path] = []
    for env_var in ("KICAD10_SYMBOL_DIR", "KICAD9_SYMBOL_DIR", "KICAD_SYMBOL_DIR"):
        value = os.environ.get(env_var)
        if value:
            candidates.append(Path(value).expanduser())
    cli = _locate_kicad_cli(explicit)
    if cli is not None:
        candidates.append(cli.parent.parent / "share" / "kicad" / "symbols")
        candidates.append(cli.parent / "share" / "kicad" / "symbols")
    candidates.extend(
        (
            Path("/usr/share/kicad/symbols"),
            Path("/usr/local/share/kicad/symbols"),
        )
    )
    for candidate in candidates:
        if all((candidate / filename).is_file() for _lib, filename, _syms in SYMBOL_LIBRARIES):
            return candidate.absolute()
    return None


def kicad_available(explicit: str | None = None) -> bool:
    """True only when pinned KiCad 10.0.8 + symbol libraries are found."""

    return kicad_version(explicit) == KICAD_VERSION and kicad_symbol_dir(explicit) is not None


# --- Typed input and run assessment -----------------------------------------


class KicadInput(BaseModel):
    """Explicit inputs for the fixed driven RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kicad_version: str = Field(default=KICAD_VERSION, pattern=r"^10\.0\.8$")
    kicad_tag_commit: str = Field(default=KICAD_TAG_COMMIT, min_length=40, max_length=40)
    deb_sha256: str = Field(default=KICAD_DEB_SHA256, min_length=64, max_length=64)
    input_record: str = Field(default=INPUT_RECORD)
    run_record: str = Field(default=RUN_RECORD)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD)
    schematic_file: str = Field(default=SCHEMATIC_FILE)
    project_file: str = Field(default=PROJECT_FILE)
    netlist_file: str = Field(default=NETLIST_FILE)
    erc_file: str = Field(default=ERC_FILE)
    r_ohm: float = Field(default=R_OHM, gt=0)
    c_f: float = Field(default=C_F, gt=0)
    fc_hz: float = Field(default=FC_HZ, gt=0)
    r_value: str = Field(default=R_VALUE, min_length=1)
    c_value: str = Field(default=C_VALUE, min_length=1)
    gate_max_rel_fc_error: float = Field(default=GATE_MAX_REL_FC_ERROR, gt=0)

    @model_validator(mode="after")
    def _model_consistent(self) -> "KicadInput":
        if abs(rc_corner_frequency(self.r_ohm, self.c_f) - self.fc_hz) > 1e-12 * self.fc_hz:
            raise ValueError("fc_hz is inconsistent with r_ohm/c_f")
        if abs(parse_si_value(self.r_value) - self.r_ohm) > 1e-12 * self.r_ohm:
            raise ValueError("r_value is inconsistent with r_ohm")
        if abs(parse_si_value(self.c_value) - self.c_f) > 1e-12 * self.c_f:
            raise ValueError("c_value is inconsistent with c_f")
        return self


class KicadRunAssessment(BaseModel):
    """Strict reading of a ``kicad_run.json`` plus its netlist/ERC files."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.kicad-run\.v1$")
    fc_hz: float = Field(gt=0)
    fc_rel_error: float = Field(ge=0)
    r_ohm: float = Field(gt=0)
    c_f: float = Field(gt=0)
    erc_errors: int = Field(ge=0)
    erc_warnings: int = Field(ge=0)
    netlist_valid: bool
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class KicadControlAssessment(BaseModel):
    """Strict reading of a ``kicad_control_run.json`` (ERC control)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.kicad-run\.v1$")
    mode: str = Field(pattern=r"^control-unconnected$")
    erc_errors: int = Field(ge=0)
    erc_warnings: int = Field(ge=0)
    control_detected: bool


def default_input() -> KicadInput:
    """The one predeclared smoke case, from the module-level truth."""

    return KicadInput()


def assess_kicad_run(
    run: dict[str, Any], netlist_path: str | Path, erc_path: str | Path
) -> KicadRunAssessment:
    """Validate a run record and its netlist/ERC files, judging the gates.

    fc and the ERC counts are recomputed here from the files
    themselves (netlist through the repository s-expression parser,
    ERC through the JSON report parser), never trusted from the
    record's own flags: a record whose truth was altered, a netlist
    whose R value was tampered with, or an ERC report carrying a
    violation must fail. Raises ``ValueError`` on a malformed record
    or an unparseable file.
    """

    try:
        results = run["results"]
        truth = run["truth"]
        recorded_version = str(run["kicad_version"])
        solver_success = bool(results["solver_success"])
        return_code = int(results["return_code"])
        truth_r = float(truth["r_ohm"])
        truth_c = float(truth["c_f"])
        truth_fc = float(truth["fc_hz"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"KiCad run record is missing required fields: {exc}") from exc
    if not math.isfinite(truth_r) or truth_r <= 0:
        raise ValueError("KiCad run record R is not positive finite")
    if not math.isfinite(truth_c) or truth_c <= 0:
        raise ValueError("KiCad run record C is not positive finite")
    if not math.isfinite(truth_fc) or truth_fc <= 0:
        raise ValueError("KiCad run record fc is not positive finite")
    canonical = default_input()
    truth_matches = (
        recorded_version == KICAD_VERSION
        and truth_r == canonical.r_ohm
        and truth_c == canonical.c_f
        and truth_fc == canonical.fc_hz
    )
    try:
        netlist_text = Path(netlist_path).read_text(encoding="utf-8")
        netlist = parse_kicad_netlist(netlist_text)
        erc_text = Path(erc_path).read_text(encoding="utf-8")
        erc = parse_erc_report(erc_text)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"KiCad netlist/ERC files are missing or invalid: {exc}") from exc
    validation = validate_kicad_netlist(netlist)
    read_r, read_c = extract_rc_from_netlist(netlist)
    fc_hz = rc_corner_frequency(read_r, read_c)
    fc_rel_error = abs(fc_hz - truth_fc) / truth_fc
    all_pass = (
        solver_success
        and return_code == 0
        and truth_matches
        and erc.kicad_version == KICAD_VERSION
        and erc.errors == 0
        and erc.warnings == 0
        and validation.valid
        and read_r == truth_r
        and read_c == truth_c
        and fc_rel_error <= GATE_MAX_REL_FC_ERROR
    )
    return KicadRunAssessment(
        record_schema=run["schema"],
        fc_hz=fc_hz,
        fc_rel_error=fc_rel_error,
        r_ohm=read_r,
        c_f=read_c,
        erc_errors=erc.errors,
        erc_warnings=erc.warnings,
        netlist_valid=validation.valid,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_kicad_control_run(run: dict[str, Any], erc_path: str | Path) -> KicadControlAssessment:
    """Validate an ERC control run: the fault must be detected.

    The control schematic leaves C1 pin 2 unconnected. KiCad ERC
    reports an unconnected pin as an *error* (``pin_not_connected``),
    so the control passes when ERC errors are >= 1, recomputed from
    the ERC report file rather than trusted from the record.
    """

    try:
        mode = str(run["mode"])
        recorded_version = str(run["kicad_version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"KiCad control record is missing required fields: {exc}") from exc
    try:
        erc = parse_erc_report(Path(erc_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"KiCad control ERC file is missing or invalid: {exc}") from exc
    return KicadControlAssessment(
        record_schema=run["schema"],
        mode=mode,
        erc_errors=erc.errors,
        erc_warnings=erc.warnings,
        control_detected=(
            mode == "control-unconnected"
            and recorded_version == KICAD_VERSION
            and erc.kicad_version == KICAD_VERSION
            and erc.errors >= 1
            and "pin_not_connected" in erc.violation_types
        ),
    )


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_project_files(
    out: Path,
    *,
    schematic_file: str,
    project_file: str,
    symbol_dir: Path,
    connect_capacitor_ground: bool,
) -> Path:
    """Write schematic + project + library tables into ``out``."""

    schematic = out / schematic_file
    schematic.write_text(
        build_schematic_text(symbol_dir, connect_capacitor_ground=connect_capacitor_ground),
        encoding="utf-8",
    )
    (out / project_file).write_text(PROJECT_TEXT, encoding="utf-8")
    (out / "sym-lib-table").write_text(sym_lib_table_text(symbol_dir), encoding="utf-8")
    (out / "fp-lib-table").write_text(FP_LIB_TABLE_TEXT, encoding="utf-8")
    return schematic


def run_kicad_control(
    output_dir: str | Path,
    *,
    executable: str | None = None,
    timeout_seconds: int = 600,
) -> dict[str, Any]:
    """Run the ERC control: C1 pin 2 unconnected must be caught by ERC.

    Writes the control schematic/project/tables, the ERC JSON report,
    and ``kicad_control_run.json`` into ``output_dir`` (which must not
    exist yet) and returns the control record. Raises ``ValueError``
    when KiCad is absent or the ERC run itself fails to execute.
    """

    cli = _locate_kicad_cli(executable)
    symbol_dir = kicad_symbol_dir(executable)
    if cli is None or symbol_dir is None or kicad_version(executable) != KICAD_VERSION:
        raise ValueError("KiCad 10.0.8 is not installed; control run cannot execute")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=False)
    schematic = _write_project_files(
        out,
        schematic_file=CONTROL_SCHEMATIC_FILE,
        project_file=CONTROL_PROJECT_FILE,
        symbol_dir=symbol_dir,
        connect_capacitor_ground=False,
    )
    execution = run_subprocess(
        [
            str(cli),
            "sch",
            "erc",
            "--format",
            "json",
            "--severity-all",
            "-o",
            CONTROL_ERC_FILE,
            schematic.name,
        ],
        cwd=out,
        timeout_seconds=timeout_seconds,
        log_prefix="kicad-control-erc",
    )
    if execution.returncode != 0:
        raise ValueError(f"KiCad control ERC failed with return code {execution.returncode}")
    erc = parse_erc_report((out / CONTROL_ERC_FILE).read_text(encoding="utf-8"))
    record: dict[str, Any] = {
        "schema": "textlayout.kicad-run.v1",
        "mode": "control-unconnected",
        "kicad_version": KICAD_VERSION,
        "schematic_file": CONTROL_SCHEMATIC_FILE,
        "erc_file": CONTROL_ERC_FILE,
        "erc": {
            "errors": erc.errors,
            "warnings": erc.warnings,
            "exclusions": erc.exclusions,
            "violation_types": list(erc.violation_types),
        },
        "control_detected": erc.errors >= 1 and "pin_not_connected" in erc.violation_types,
    }
    (out / CONTROL_RUN_RECORD).write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return record


@dataclass(frozen=True, slots=True)
class KicadAdapter:
    """Fixed-probe KiCad adapter satisfying ``SolverAdapter``."""

    name: str = "kicad"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_kicad(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return kicad_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed RC low-pass smoke-case input; no run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they
        do not alter the prepared inputs. ``output_dir`` must not exist
        yet; the preparation contract never reuses an existing
        directory. The schematic itself is authored at execute time
        because its embedded symbols are extracted from the installed
        KiCad symbol libraries.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="kicad",
                readiness_level=0,
                reason=f"KiCad probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="kicad",
                readiness_level=0,
                reason=f"KiCad probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="kicad",
            readiness_level=2,
            reason="KiCad RC low-pass probe input prepared; no run yet.",
            output_dir=out,
            artifacts={"input": str(payload)},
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
        """Run kicad-cli ERC + netlist export and read back the netlist."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="kicad",
                readiness_level=prepared.readiness_level,
                reason="Prepared KiCad run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = KicadInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="kicad",
                readiness_level=prepared.readiness_level,
                reason=f"KiCad probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="kicad",
                readiness_level=prepared.readiness_level,
                reason="KiCad 10.0.8 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            cli = _locate_kicad_cli(executable)
            symbol_dir = kicad_symbol_dir(executable)
            if cli is None or symbol_dir is None:
                raise ValueError("KiCad 10.0.8 disappeared after availability check")
            schematic = _write_project_files(
                out,
                schematic_file=inputs.schematic_file,
                project_file=inputs.project_file,
                symbol_dir=symbol_dir,
                connect_capacitor_ground=True,
            )
            erc_execution = run_subprocess(
                [
                    str(cli),
                    "sch",
                    "erc",
                    "--format",
                    "json",
                    "--severity-all",
                    "-o",
                    inputs.erc_file,
                    schematic.name,
                ],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="kicad-erc",
            )
            if erc_execution.returncode != 0:
                raise ValueError(
                    f"KiCad ERC run failed with return code {erc_execution.returncode}"
                )
            netlist_execution = run_subprocess(
                [
                    str(cli),
                    "sch",
                    "export",
                    "netlist",
                    "--format",
                    "kicadsexpr",
                    "-o",
                    inputs.netlist_file,
                    schematic.name,
                ],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="kicad-netlist",
            )
            if netlist_execution.returncode != 0:
                raise ValueError(
                    f"KiCad netlist export failed with return code "
                    f"{netlist_execution.returncode}"
                )
            erc_path = out / inputs.erc_file
            netlist_path = out / inputs.netlist_file
            require_artifact(schematic, "KiCad schematic")
            require_artifact(erc_path, "KiCad ERC report")
            require_artifact(netlist_path, "KiCad netlist")
            require_artifact(erc_execution.stdout_path, "KiCad ERC stdout")
            require_artifact(erc_execution.stderr_path, "KiCad ERC stderr")
            require_artifact(netlist_execution.stdout_path, "KiCad netlist stdout")
            require_artifact(netlist_execution.stderr_path, "KiCad netlist stderr")
            erc = parse_erc_report(erc_path.read_text(encoding="utf-8"))
            netlist = parse_kicad_netlist(netlist_path.read_text(encoding="utf-8"))
            validation = validate_kicad_netlist(netlist)
            read_r, read_c = extract_rc_from_netlist(netlist)
            fc_hz = rc_corner_frequency(read_r, read_c)
            record: dict[str, Any] = {
                "schema": "textlayout.kicad-run.v1",
                "mode": "probe",
                "kicad_version": KICAD_VERSION,
                "kicad_tag_commit": KICAD_TAG_COMMIT,
                "kicad_cli": str(cli),
                "symbol_dir": str(symbol_dir),
                "schematic_file": inputs.schematic_file,
                "schematic_sha256": _file_sha256(schematic),
                "erc_file": inputs.erc_file,
                "netlist_file": inputs.netlist_file,
                "netlist_sha256": _file_sha256(netlist_path),
                "netlist_bytes": netlist_path.stat().st_size,
                "truth": {"r_ohm": inputs.r_ohm, "c_f": inputs.c_f, "fc_hz": inputs.fc_hz},
                "erc": {
                    "errors": erc.errors,
                    "warnings": erc.warnings,
                    "exclusions": erc.exclusions,
                    "violation_types": list(erc.violation_types),
                },
                "readback": {
                    "r_ohm": read_r,
                    "c_f": read_c,
                    "fc_hz": fc_hz,
                    "fc_rel_error": abs(fc_hz - inputs.fc_hz) / inputs.fc_hz,
                    "netlist_valid": validation.valid,
                },
                "results": {"solver_success": True, "return_code": 0},
            }
            run_path = out / inputs.run_record
            run_path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            assessment = assess_kicad_run(record, netlist_path, erc_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "KiCad run record")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="kicad",
                readiness_level=prepared.readiness_level,
                reason=f"KiCad probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The fc-only comparison is the truthful record of the read-back
        # corner frequency, and it stays in extracted_quantities. The
        # result-level comparison is a different thing: the shared
        # ``SimulationResult.physics_verified`` property treats a passing
        # top-level comparison as a physics-verified claim, so a run
        # rejected by any other gate (ERC, netlist) must not carry one
        # -- otherwise ``result.to_dict()`` would report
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
            "netlist_valid": assessment.netlist_valid,
            "fc_comparison": fc_comparison,
            "all_gates_pass": all_pass,
            "kicad_version": record["kicad_version"],
            "kicad_tag_commit": KICAD_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "schematic": str(out / inputs.schematic_file),
                "project": str(out / inputs.project_file),
                "sym_lib_table": str(out / "sym-lib-table"),
                "fp_lib_table": str(out / "fp-lib-table"),
                "erc": str(out / inputs.erc_file),
                "netlist": str(out / inputs.netlist_file),
                "erc_stdout": str(erc_execution.stdout_path),
                "erc_stderr": str(erc_execution.stderr_path),
                "netlist_stdout": str(netlist_execution.stdout_path),
                "netlist_stderr": str(netlist_execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="kicad",
            readiness_level=4 if all_pass else 3,
            reason=(
                "KiCad 10.0.8 ERC-checked the driven series-RC low-pass "
                "schematic (0 errors, 0 warnings) and exported a netlist "
                "whose read-back R/C values recover fc within the gate."
                if all_pass
                else "KiCad 10.0.8 probe executed; the fc/ERC/netlist gates failed."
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
                "Fixed driven series-RC low-pass probe only; not a GUI, "
                "PCB-layout, simulation, or full-toolkit claim.",
            ),
            command=tuple(netlist_execution.command),
            return_code=netlist_execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"KiCad {record['kicad_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> KicadRunAssessment:
        """Read a ``kicad_run.json`` and its netlist/ERC, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"KiCad run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("KiCad run record is not a JSON object")
        return assess_kicad_run(record, directory / NETLIST_FILE, directory / ERC_FILE)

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
            solver=result.solver_version or "KiCad 10.0.8",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [
                    result.artifacts[key]
                    for key in ("input", "schematic", "project", "sym_lib_table")
                    if key in result.artifacts
                ]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "erc", "netlist", "erc_stdout", "netlist_stdout")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.kicad_adapter.KicadAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted fc, no in-tolerance target comparisons, or no
        retained solver outputs must not verify: the shared evidence
        contract is the only place the PHYSICS_VERIFIED claim can be
        minted. The fc gate is recomputed here from the extracted
        ``fc_hz`` against ``FC_HZ`` -- a supplied ``fc_comparison`` flag
        saying ``within_tolerance`` is never trusted on its own.
        """

        if result.solver != "kicad" or result.status != "executed":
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
        read back out of the KiCad 10.0.8 netlist export of the driven
        series-RC low-pass schematic agrees with the exact
        ``1/(2*pi*R*C)`` value within the stated gate, with clean ERC.
        No GUI, PCB-layout, simulation, or full-toolkit claim is implied.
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
            "schema": "textlayout.kicad-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "kicad",
            "required_kicad_version": KICAD_VERSION,
            "source_pin": KICAD_TAG_COMMIT,
            "deb_sha256": KICAD_DEB_SHA256,
            "quantity": "series-RC low-pass corner frequency fc vs 1/(2*pi*R*C)",
            "gates": {
                "max_rel_fc_error": GATE_MAX_REL_FC_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.kicad_adapter.KicadAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "C_F",
    "C_VALUE",
    "CONTROL_ERC_FILE",
    "CONTROL_RUN_RECORD",
    "CONTROL_SCHEMATIC_FILE",
    "ERC_FILE",
    "EXPECTED_COMPONENTS",
    "EXPECTED_NETS",
    "EXPECTED_NETLIST_VERSION",
    "EXPECTED_TOOL",
    "FC_HZ",
    "GATE_MAX_REL_FC_ERROR",
    "INPUT_RECORD",
    "KICAD_CANONICAL_SOURCE",
    "KICAD_CLI_NAME",
    "KICAD_CLI_SHA256",
    "KICAD_DEB",
    "KICAD_DEB_BYTES",
    "KICAD_DEB_SHA256",
    "KICAD_DEB_URL",
    "KICAD_ENV_VAR",
    "KICAD_HOMEPAGE",
    "KICAD_LATEST_TAG",
    "KICAD_LATEST_TAG_COMMIT",
    "KICAD_LICENSE",
    "KICAD_PACKAGE_VERSION",
    "KICAD_SOURCE",
    "KICAD_TAG_COMMIT",
    "KICAD_VERSION",
    "NETLIST_FILE",
    "PROJECT_FILE",
    "R_OHM",
    "R_VALUE",
    "RUN_RECORD",
    "SCHEMATIC_FILE",
    "SYMBOL_LIBRARIES",
    "VSIN_SIM_PARAMS",
    "VSIN_VALUE",
    "KicadAdapter",
    "KicadComponent",
    "KicadControlAssessment",
    "KicadErcReport",
    "KicadInput",
    "KicadNet",
    "KicadNetlist",
    "KicadNetlistValidation",
    "KicadRunAssessment",
    "assess_kicad_control_run",
    "assess_kicad_run",
    "build_schematic_text",
    "default_input",
    "discover_kicad",
    "embedded_symbol_definitions",
    "extract_rc_from_netlist",
    "kicad_available",
    "kicad_symbol_dir",
    "kicad_version",
    "normalize_netlist_text",
    "parse_erc_report",
    "parse_kicad_netlist",
    "parse_sexp",
    "parse_si_value",
    "rc_corner_frequency",
    "run_kicad_control",
    "sym_lib_table_text",
    "validate_kicad_netlist",
]
