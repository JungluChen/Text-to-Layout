"""Typed Netgen LVS adapter: SPICE-netlist comparison probe.

Netgen (``github.com/RTimothyEdwards/netgen``, Open Circuit Design's
Netgen complete LVS tool) compares two netlists and reports whether
they are the same circuit, and if not, exactly where they differ. It
is pillar 7's fourth item and a genuinely distinct engine from every
completed item: no earlier item compares two netlists for LVS. #063
Magic *extracts* a netlist from painted layout but never compares two
netlists; #061 OpenROAD *places* a digital netlist and writes a DEF
but never runs LVS; #051 ngspice, #052 Xyce, #056 SPICE OPUS, #057
Ahkab, #058 PyCircuit and #060 GnuCAP *simulate* a netlist but never
compare two of them. This item covers Netgen's own ``netgen`` binary
and its batch ``lvs`` command, not a wrapper around it.

The pinned build is Netgen ``1.5.334`` (source commit
``676cca3747e60f730557f7037675ec7909770a9e``, 2026-11-24 — the master
head at check time, so there is no pin-vs-latest gap), GPL (any
version per the source-file headers; the shipped ``Copying`` file is
the GPL v1 text — see ``docs/integrations/netgen.md``), built from
source with the stock autoconf build (``./configure
--prefix=$PREFIX; make; make install``) into an isolated prefix
(``$HOME/.cache/textlayout-netgen``) — no system install, no sudo;
see ``docs/integrations/netgen.md`` and
``docs/integrations/plugins/064-netgen.json`` for the full review.
``netgen -batch`` with no command prints ``Netgen 1.5.334 compiled
on ...``. The smoke test runs headless with ``netgen -batch lvs ...``
and needs no X server (``-batch`` implies noconsole mode and exits
after the command).

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with independent
re-reads: one fixed CMOS inverter cell (``inv``) written as two
identical SPICE netlists — one PMOS (M1, W=2u L=0.5u) and one NMOS
(M2, W=1u L=0.5u) between ``in``/``out``/``vdd``/``gnd`` — compared
with ``netgen -batch lvs "inv_a.spice inv" "inv_b.spice inv" nosetup
comp_match.out -json``. The ``nosetup`` setup means the default
rules apply: device classes must match by name, transistor
source/drain permute, and no device properties (W/L) are compared —
property comparison is opt-in via a setup file's ``property``
commands, so the probe deliberately claims topology-plus-class LVS
only. Netgen writes the comparison to the log file
(``comp_match.out``) and, with ``-json``, a machine-readable
``comp_match.json`` beside it. Both are re-read independently:

* stdout: ``Circuit 1 contains 2 devices, Circuit 2 contains 2
  devices.`` / ``Circuit 1 contains 4 nets, Circuit 2 contains 4
  nets.`` / ``Final result: Circuits match uniquely.``; the log
  renders the same comparison as a two-column table (``Number of
  devices: 2 | Number of devices: 2``, ``Netlists match
  uniquely.``) and is parsed with its own strict parser.
* JSON: devices ``[[pmos, 1], [nmos, 1]]`` in both circuits, nets
  ``[4, 4]``, ``badnets`` and ``badelements`` empty, pins
  ``[out, in, vdd, gnd]`` in both circuits.

Observed on the pinned build on Linux: return code 0, all 8 gates
pass. The log/JSON files carry no timestamps, so a repeat run
reproduces every number and the file bytes. A mismatch control
proves the gates non-vacuous: the same inverter with the NMOS
deleted fails with ``Netlists do not match.``, device counts 2 vs
1, net counts 4 vs 3, and the JSON localises the difference to the
unmatched instance ``nmos:2`` (M2, drain/gate/source/bulk) and the
``gnd`` net; see the reference-comparison evidence. Netgen returns
exit code 0 even on a mismatch, so the adapter never trusts the
exit code alone — the verdict is always parsed from the output.
Hierarchical LVS, property comparison via a setup file, Verilog
netlists, the GUI, and any full-toolkit claim are out of scope; see
``remaining_scope``.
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from textlayout.evidence.contract import (
    EvidenceError,
    EvidenceStatus,
    QuantityEvidence,
)
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

NETGEN_SOURCE = "https://github.com/RTimothyEdwards/netgen"
NETGEN_HOMEPAGE = "https://opencircuitdesign.com/netgen/"
NETGEN_LICENSE = "GPL-1.0-or-later"
NETGEN_ENV_VAR = "TEXTLAYOUT_NETGEN"
NETGEN_CACHE_DIRNAME = "textlayout-netgen"

NETGEN_VERSION = "1.5.334"
NETGEN_COMMIT = "676cca3747e60f730557f7037675ec7909770a9e"
NETGEN_COMMIT_DATE = "2026-11-24"
NETGEN_COMMIT_SUBJECT = (
    "Claude Opus 5.5 updated the built-in verilog parser to more "
    "correctly deal with bit bundles passed to an instance in a pin "
    "connection."
)
NETGEN_TARBALL_URL = (
    "https://api.github.com/repos/RTimothyEdwards/netgen/tarball/"
    "676cca3747e60f730557f7037675ec7909770a9e"
)
NETGEN_TARBALL_SHA256 = (
    "4e10bfc983d3307cb08c54c4dbaab4d020da6b380dc92977501a14bfded53cae"
)
NETGEN_TARBALL_BYTES = 596219

NETGEN_WRAPPER_SHA256 = (
    "90261df7d1cfd6c1bd179743f2ae2ba4b644aa2f6832734c06373bfc18f606b2"
)
NETGEN_WRAPPER_BYTES = 2340
NETGEN_EXEC_SHA256 = "9c6d0367e053b4df3445a31d2ef9f13ef0343e57d8722ec793808658f84ab4a9"
NETGEN_EXEC_BYTES = 20000
NETGEN_ENGINE_SHA256 = (
    "403444539a832306c7c01c739d7454c43eabff4fbdca69eb07dbecbd7cd7dfd5"
)
NETGEN_ENGINE_BYTES = 1320072

COMPONENT_NAME = "inv"
INPUT_FILE = "netgen_smoke_input.json"
RUN_RECORD_FILE = "netgen_run.json"
STDOUT_FILE = "netgen.stdout.txt"
STDERR_FILE = "netgen.stderr.txt"
CIRCUIT_A_FILE = "inv_a.spice"
CIRCUIT_B_FILE = "inv_b.spice"
LOG_FILE = "comp_match.out"
JSON_FILE = "comp_match.json"

# Device counts and net counts are exact integers; the evidence
# tolerance is a formality for the shared contract (error is 0.0).
GATE_COUNT_MAX_REL_ERROR = 0.0
GATE_COUNT_TOLERANCE_PCT = 1e-9

INV_SPICE = """\
* CMOS inverter, schematic side
.subckt inv in out vdd gnd
M1 out in vdd vdd pmos W=2u L=0.5u
M2 out in gnd gnd nmos W=1u L=0.5u
.ends inv
"""

# The mismatch control: the same inverter with the NMOS deleted.
# Not part of the adapter smoke case; the harness runs it through the
# real binary and records it in the reference-comparison evidence.
INV_BAD_SPICE = """\
* CMOS inverter, layout side with the NMOS missing (deliberate mismatch)
.subckt inv in out vdd gnd
M1 out in vdd vdd pmos W=2u L=0.5u
.ends inv
"""

EXPECTED_DEVICES_CIRCUIT_1 = 2
EXPECTED_DEVICES_CIRCUIT_2 = 2
EXPECTED_NETS_CIRCUIT_1 = 4
EXPECTED_NETS_CIRCUIT_2 = 4
EXPECTED_DEVICE_CLASSES: dict[str, int] = {"pmos": 1, "nmos": 1}
EXPECTED_PINS: list[str] = ["out", "in", "vdd", "gnd"]
EXPECTED_BAD_INSTANCE = "nmos:2"
EXPECTED_BAD_NET = "gnd"


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


# --- stdout / log parsing (text; strict, no blind number scan) ---

_DEVICE_RE = re.compile(
    r"Circuit 1 contains (\d+) devices, Circuit 2 contains (\d+) devices\."
)
_NETS_RE = re.compile(
    r"Circuit 1 contains (\d+) nets,\s+Circuit 2 contains (\d+) nets\."
)
_MATCH_RE = re.compile(r"Circuits match uniquely\.")
_MISMATCH_RE = re.compile(r"Netlists do not match\.")
_LVS_DONE_RE = re.compile(r"LVS Done\.")
# The comp log file renders the same comparison as a two-column
# table instead of the stdout sentences.
_LOG_DEVICES_RE = re.compile(
    r"Number of devices: (\d+)(?: \*\*Mismatch\*\*)?\s*\|Number of devices: (\d+)(?: \*\*Mismatch\*\*)?"
)
_LOG_NETS_RE = re.compile(
    r"Number of nets: (\d+)(?: \*\*Mismatch\*\*)?\s*\|Number of nets: (\d+)(?: \*\*Mismatch\*\*)?"
)
_LOG_MATCH_RE = re.compile(r"Netlists match uniquely\.")
_LOG_MISMATCH_RE = re.compile(r"Netlists do not match\.")


@dataclass(frozen=True, slots=True)
class NetgenTextSummary:
    """Counts and verdict parsed from stdout or the .out log file."""

    devices_circuit_1: int
    devices_circuit_2: int
    nets_circuit_1: int
    nets_circuit_2: int
    matched: bool | None
    lvs_done: bool


def parse_netgen_text_summary(text: str) -> NetgenTextSummary:
    """Parse one ``lvs`` text output (stdout or the comp log file).

    Raises ``ValueError`` when the count lines or the final verdict
    are absent — a run that printed no verdict (e.g. an unreadable
    netlist, "Cannot find cell ...") is a failed run, not a match.
    """

    device_match = _DEVICE_RE.search(text)
    if device_match is None:
        raise ValueError("netgen output has no 'Circuit 1 contains N devices' line")
    nets_match = _NETS_RE.search(text)
    if nets_match is None:
        raise ValueError("netgen output has no 'Circuit 1 contains N nets' line")
    has_match = _MATCH_RE.search(text) is not None
    has_mismatch = _MISMATCH_RE.search(text) is not None
    if has_match and has_mismatch:
        raise ValueError("netgen output claims both a match and a mismatch")
    matched: bool | None
    if has_match:
        matched = True
    elif has_mismatch:
        matched = False
    else:
        matched = None
    return NetgenTextSummary(
        devices_circuit_1=int(device_match.group(1)),
        devices_circuit_2=int(device_match.group(2)),
        nets_circuit_1=int(nets_match.group(1)),
        nets_circuit_2=int(nets_match.group(2)),
        matched=matched,
        lvs_done=_LVS_DONE_RE.search(text) is not None,
    )


def parse_netgen_log_summary(text: str) -> NetgenTextSummary:
    """Parse the comp log file's two-column subcircuit summary.

    The log renders counts as ``Number of devices: 2 |Number of
    devices: 2`` (with a ``**Mismatch**`` suffix on a mismatch) and
    the verdict as ``Netlists match uniquely.`` /
    ``Netlists do not match.`` — different sentences from stdout, so
    it gets its own strict parser. Raises ``ValueError`` when the
    count rows or the verdict are absent.
    """

    device_match = _LOG_DEVICES_RE.search(text)
    if device_match is None:
        raise ValueError("netgen log has no 'Number of devices:' summary row")
    nets_match = _LOG_NETS_RE.search(text)
    if nets_match is None:
        raise ValueError("netgen log has no 'Number of nets:' summary row")
    has_match = (
        _LOG_MATCH_RE.search(text) is not None or _MATCH_RE.search(text) is not None
    )
    has_mismatch = _LOG_MISMATCH_RE.search(text) is not None
    if has_match and has_mismatch:
        raise ValueError("netgen log claims both a match and a mismatch")
    matched: bool | None
    if has_match:
        matched = True
    elif has_mismatch:
        matched = False
    else:
        matched = None
    return NetgenTextSummary(
        devices_circuit_1=int(device_match.group(1)),
        devices_circuit_2=int(device_match.group(2)),
        nets_circuit_1=int(nets_match.group(1)),
        nets_circuit_2=int(nets_match.group(2)),
        matched=matched,
        lvs_done=_LVS_DONE_RE.search(text) is not None,
    )


# --- JSON parsing (structure, not regex on numbers) ---

_NO_MATCH_ELEMENT = "(no matching element)"
_NO_MATCH_INSTANCE = "(no matching instance)"
_NO_MATCH_NET = "(no matching net)"


@dataclass(frozen=True, slots=True)
class NetgenLvsJson:
    """The ``comp.json`` record for one top-level cell comparison."""

    cell_names: tuple[str, str]
    device_classes: tuple[dict[str, int], dict[str, int]]
    nets: tuple[int, int]
    bad_net_names: tuple[tuple[str, ...], tuple[str, ...]]
    bad_instance_names: tuple[str, ...]
    pins: tuple[tuple[str, ...], tuple[str, ...]]

    @property
    def devices(self) -> tuple[int, int]:
        return (
            sum(self.device_classes[0].values()),
            sum(self.device_classes[1].values()),
        )

    @property
    def bad_net_count(self) -> int:
        return len(self.bad_net_names[0]) + len(self.bad_net_names[1])

    @property
    def bad_instance_count(self) -> int:
        return len(self.bad_instance_names)


def _device_classes(raw: Any) -> dict[str, int]:
    """Validate one circuit's ``devices`` list: [[class, count], ...]."""

    if not isinstance(raw, list):
        raise ValueError("netgen JSON devices entry is not a list")
    classes: dict[str, int] = {}
    for entry in raw:
        if not isinstance(entry, list) or len(entry) != 2:
            raise ValueError("netgen JSON device entry is not a [class, count] pair")
        name, count = entry
        if (
            not isinstance(name, str)
            or not isinstance(count, int)
            or isinstance(count, bool)
        ):
            raise ValueError("netgen JSON device entry has a bad class or count")
        if count < 0:
            raise ValueError("netgen JSON device count is negative")
        classes[name] = classes.get(name, 0) + count
    return classes


def _net_names(raw: Any) -> tuple[str, ...]:
    """Net names from one side of a ``badnets`` entry (names only)."""

    if not isinstance(raw, list):
        raise ValueError("netgen JSON badnets entry is not a list")
    names: list[str] = []
    for entry in raw:
        if not isinstance(entry, list) or not entry or not isinstance(entry[0], str):
            raise ValueError("netgen JSON badnet entry has no net name")
        name = entry[0]
        if name != _NO_MATCH_NET:
            names.append(name)
    return tuple(names)


def _instance_names(raw: Any) -> tuple[str, ...]:
    """Unmatched instance names from a ``badelements`` entry."""

    if not isinstance(raw, list):
        raise ValueError("netgen JSON badelements entry is not a list")
    names: list[str] = []
    for side in raw:
        if not isinstance(side, list):
            raise ValueError("netgen JSON badelements side is not a list")
        for entry in side:
            if (
                not isinstance(entry, list)
                or not entry
                or not isinstance(entry[0], str)
            ):
                raise ValueError("netgen JSON badelement entry has no instance name")
            name = entry[0]
            if name not in (_NO_MATCH_INSTANCE, _NO_MATCH_ELEMENT):
                names.append(name)
    return tuple(names)


def parse_netgen_json(data: Any) -> NetgenLvsJson:
    """Parse and validate the ``-json`` output of one ``lvs`` run.

    The file is a one-element list whose element describes the single
    top-level cell compared. Every field is validated structurally:
    device classes are [name, count] pairs, nets are [n1, n2], and
    the bad-net / bad-element lists are walked as nested lists, never
    scanned for bare numbers (a name such as ``nmos:2`` must not be
    mistaken for a count).
    """

    if not isinstance(data, list) or len(data) != 1:
        raise ValueError("netgen JSON must be a one-element list")
    cell = data[0]
    if not isinstance(cell, dict):
        raise ValueError("netgen JSON cell entry is not an object")
    for key in ("name", "devices", "nets", "badnets", "badelements", "pins"):
        if key not in cell:
            raise ValueError(f"netgen JSON cell entry is missing {key!r}")
    names = cell["name"]
    if (
        not isinstance(names, list)
        or len(names) != 2
        or not all(isinstance(n, str) for n in names)
    ):
        raise ValueError("netgen JSON cell name is not a [name, name] pair")
    devices = cell["devices"]
    if not isinstance(devices, list) or len(devices) != 2:
        raise ValueError("netgen JSON devices is not a two-circuit list")
    nets = cell["nets"]
    if (
        not isinstance(nets, list)
        or len(nets) != 2
        or not all(isinstance(n, int) and not isinstance(n, bool) for n in nets)
        or any(n < 0 for n in nets)
    ):
        raise ValueError("netgen JSON nets is not a [n1, n2] pair of counts")
    badnets = cell["badnets"]
    if not isinstance(badnets, list):
        raise ValueError("netgen JSON badnets is not a list")
    bad_net_names: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
    for entry in badnets:
        if not isinstance(entry, list) or len(entry) != 2:
            raise ValueError("netgen JSON badnets entry is not a two-side list")
        bad_net_names.append((_net_names(entry[0]), _net_names(entry[1])))
    merged_bad_nets: tuple[tuple[str, ...], tuple[str, ...]] = (
        tuple(n for pair in bad_net_names for n in pair[0]),
        tuple(n for pair in bad_net_names for n in pair[1]),
    )
    badelements = cell["badelements"]
    if not isinstance(badelements, list):
        raise ValueError("netgen JSON badelements is not a list")
    bad_instances: list[str] = []
    for entry in badelements:
        bad_instances.extend(_instance_names(entry))
    pins = cell["pins"]
    if not isinstance(pins, list) or len(pins) != 2:
        raise ValueError("netgen JSON pins is not a two-circuit list")
    pin_lists: list[tuple[str, ...]] = []
    for side in pins:
        if not isinstance(side, list) or not all(isinstance(p, str) for p in side):
            raise ValueError("netgen JSON pin list is not a list of names")
        pin_lists.append(tuple(side))
    return NetgenLvsJson(
        cell_names=(names[0], names[1]),
        device_classes=(_device_classes(devices[0]), _device_classes(devices[1])),
        nets=(nets[0], nets[1]),
        bad_net_names=merged_bad_nets,
        bad_instance_names=tuple(bad_instances),
        pins=(pin_lists[0], pin_lists[1]),
    )


@dataclass(frozen=True, slots=True)
class NetgenLvsAnalysis:
    """Everything one ``lvs`` run produced, from all three outputs."""

    return_code: int
    stdout: NetgenTextSummary
    log: NetgenTextSummary
    result_json: NetgenLvsJson


def analyse_netgen_run(
    *,
    return_code: int,
    stdout_text: str,
    log_text: str,
    json_data: Any,
) -> NetgenLvsAnalysis:
    """Parse stdout, the comp log and the comp JSON into one analysis."""

    return NetgenLvsAnalysis(
        return_code=return_code,
        stdout=parse_netgen_text_summary(stdout_text),
        log=parse_netgen_log_summary(log_text),
        result_json=parse_netgen_json(json_data),
    )


def gate_results(analysis: NetgenLvsAnalysis) -> dict[str, bool]:
    """The 8 gates for the fixed inverter LVS probe."""

    stdout = analysis.stdout
    log = analysis.log
    result_json = analysis.result_json
    return {
        "returncode_is_0": analysis.return_code == 0,
        "stdout_verdict_match": stdout.matched is True and stdout.lvs_done,
        "stdout_counts_are_2_devices_4_nets": (
            stdout.devices_circuit_1 == EXPECTED_DEVICES_CIRCUIT_1
            and stdout.devices_circuit_2 == EXPECTED_DEVICES_CIRCUIT_2
            and stdout.nets_circuit_1 == EXPECTED_NETS_CIRCUIT_1
            and stdout.nets_circuit_2 == EXPECTED_NETS_CIRCUIT_2
        ),
        "log_counts_match_stdout": (
            log.devices_circuit_1 == stdout.devices_circuit_1
            and log.devices_circuit_2 == stdout.devices_circuit_2
            and log.nets_circuit_1 == stdout.nets_circuit_1
            and log.nets_circuit_2 == stdout.nets_circuit_2
            and log.matched is True
        ),
        "json_counts_match_stdout": (
            result_json.devices == (stdout.devices_circuit_1, stdout.devices_circuit_2)
            and result_json.nets == (stdout.nets_circuit_1, stdout.nets_circuit_2)
        ),
        "json_classes_are_pmos_1_nmos_1": (
            result_json.device_classes[0] == EXPECTED_DEVICE_CLASSES
            and result_json.device_classes[1] == EXPECTED_DEVICE_CLASSES
        ),
        "json_pins_are_out_in_vdd_gnd": (
            list(result_json.pins[0]) == EXPECTED_PINS
            and list(result_json.pins[1]) == EXPECTED_PINS
        ),
        "json_no_badnets_or_badelements": (
            result_json.bad_net_count == 0 and result_json.bad_instance_count == 0
        ),
    }


class NetgenInput(BaseModel):
    """Explicit inputs for the fixed inverter LVS probe."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    netgen_version: str = Field(default=NETGEN_VERSION, pattern=r"^1\.5\.334$")
    netgen_commit: str = Field(default=NETGEN_COMMIT, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=NETGEN_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    circuit_a_spice: str = Field(default=INV_SPICE, min_length=1)
    circuit_b_spice: str = Field(default=INV_SPICE, min_length=1)
    expected_devices_circuit_1: int = Field(default=EXPECTED_DEVICES_CIRCUIT_1, gt=0)
    expected_devices_circuit_2: int = Field(default=EXPECTED_DEVICES_CIRCUIT_2, gt=0)
    expected_nets_circuit_1: int = Field(default=EXPECTED_NETS_CIRCUIT_1, gt=0)
    expected_nets_circuit_2: int = Field(default=EXPECTED_NETS_CIRCUIT_2, gt=0)


class NetgenRunAssessment(BaseModel):
    """Strict reading of a ``netgen_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.netgen-lvs-run\.v1$"
    )
    netgen_version: str = Field(pattern=r"^1\.5\.334$")
    devices_circuit_1: int = Field(ge=0)
    devices_circuit_2: int = Field(ge=0)
    nets_circuit_1: int = Field(ge=0)
    nets_circuit_2: int = Field(ge=0)
    device_classes_circuit_1: dict[str, int]
    device_classes_circuit_2: dict[str, int]
    pins_circuit_1: list[str]
    pins_circuit_2: list[str]
    bad_net_count: int = Field(ge=0)
    bad_instance_count: int = Field(ge=0)
    bad_instance_names: list[str]
    # Raw per-output values, so every gate is recomputed here from
    # recorded quantities instead of trusting the recorded flags.
    stdout_matched: bool
    stdout_lvs_done: bool
    log_devices_circuit_1: int = Field(ge=0)
    log_devices_circuit_2: int = Field(ge=0)
    log_nets_circuit_1: int = Field(ge=0)
    log_nets_circuit_2: int = Field(ge=0)
    log_matched: bool
    json_devices_circuit_1: int = Field(ge=0)
    json_devices_circuit_2: int = Field(ge=0)
    json_nets_circuit_1: int = Field(ge=0)
    json_nets_circuit_2: int = Field(ge=0)
    stdout_sha256: str = Field(min_length=64, max_length=64)
    stdout_bytes: int = Field(ge=0)
    log_sha256: str = Field(min_length=64, max_length=64)
    log_bytes: int = Field(ge=0)
    json_sha256: str = Field(min_length=64, max_length=64)
    json_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    gate_results: dict[str, bool]
    all_gates_pass: bool


def default_input() -> NetgenInput:
    """The one predeclared smoke case, from the module-level truth."""

    return NetgenInput()


def assess_netgen_run(run: dict[str, Any]) -> NetgenRunAssessment:
    """Judge a run record against the predeclared probe truth.

    The recorded ``all_gates_pass`` flag and the recorded gate
    entries are never trusted on their own: every gate is recomputed
    from the record's own numbers (stdout/log/JSON counts, class
    maps, pin lists, bad-net / bad-element counts), and the record
    only assesses as passing when the recomputed gates agree with
    the recorded ones. A tampered record therefore assesses as
    failed, never as passed. A structurally missing or mistyped
    record raises ``ValueError``.
    """

    try:
        gate_results_record = run["gate_results"]
        raw = NetgenRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "netgen_version": run["netgen_version"],
                "devices_circuit_1": run["devices_circuit_1"],
                "devices_circuit_2": run["devices_circuit_2"],
                "nets_circuit_1": run["nets_circuit_1"],
                "nets_circuit_2": run["nets_circuit_2"],
                "device_classes_circuit_1": dict(run["device_classes_circuit_1"]),
                "device_classes_circuit_2": dict(run["device_classes_circuit_2"]),
                "pins_circuit_1": list(run["pins_circuit_1"]),
                "pins_circuit_2": list(run["pins_circuit_2"]),
                "bad_net_count": run["bad_net_count"],
                "bad_instance_count": run["bad_instance_count"],
                "bad_instance_names": list(run["bad_instance_names"]),
                "stdout_matched": run["stdout_matched"],
                "stdout_lvs_done": run["stdout_lvs_done"],
                "log_devices_circuit_1": run["log_devices_circuit_1"],
                "log_devices_circuit_2": run["log_devices_circuit_2"],
                "log_nets_circuit_1": run["log_nets_circuit_1"],
                "log_nets_circuit_2": run["log_nets_circuit_2"],
                "log_matched": run["log_matched"],
                "json_devices_circuit_1": run["json_devices_circuit_1"],
                "json_devices_circuit_2": run["json_devices_circuit_2"],
                "json_nets_circuit_1": run["json_nets_circuit_1"],
                "json_nets_circuit_2": run["json_nets_circuit_2"],
                "stdout_sha256": run["stdout_sha256"],
                "stdout_bytes": run["stdout_bytes"],
                "log_sha256": run["log_sha256"],
                "log_bytes": run["log_bytes"],
                "json_sha256": run["json_sha256"],
                "json_bytes": run["json_bytes"],
                "return_code": run["return_code"],
                "solver_success": run["solver_success"],
                "gate_results": dict(gate_results_record),
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"netgen run record is missing or invalid: {exc}") from exc
    recomputed = {
        "returncode_is_0": raw.return_code == 0,
        "stdout_verdict_match": (raw.stdout_matched is True and raw.stdout_lvs_done),
        "stdout_counts_are_2_devices_4_nets": (
            raw.devices_circuit_1 == EXPECTED_DEVICES_CIRCUIT_1
            and raw.devices_circuit_2 == EXPECTED_DEVICES_CIRCUIT_2
            and raw.nets_circuit_1 == EXPECTED_NETS_CIRCUIT_1
            and raw.nets_circuit_2 == EXPECTED_NETS_CIRCUIT_2
        ),
        "log_counts_match_stdout": (
            raw.log_devices_circuit_1 == raw.devices_circuit_1
            and raw.log_devices_circuit_2 == raw.devices_circuit_2
            and raw.log_nets_circuit_1 == raw.nets_circuit_1
            and raw.log_nets_circuit_2 == raw.nets_circuit_2
            and raw.log_matched is True
        ),
        "json_counts_match_stdout": (
            raw.json_devices_circuit_1 == raw.devices_circuit_1
            and raw.json_devices_circuit_2 == raw.devices_circuit_2
            and raw.json_nets_circuit_1 == raw.nets_circuit_1
            and raw.json_nets_circuit_2 == raw.nets_circuit_2
        ),
        "json_classes_are_pmos_1_nmos_1": (
            raw.device_classes_circuit_1 == EXPECTED_DEVICE_CLASSES
            and raw.device_classes_circuit_2 == EXPECTED_DEVICE_CLASSES
        ),
        "json_pins_are_out_in_vdd_gnd": (
            raw.pins_circuit_1 == EXPECTED_PINS and raw.pins_circuit_2 == EXPECTED_PINS
        ),
        "json_no_badnets_or_badelements": (
            raw.bad_net_count == 0 and raw.bad_instance_count == 0
        ),
    }
    # Every gate is recomputed above from the record's own numbers; a
    # record that claims a wrong count, a wrong class map, wrong pins,
    # or a wrong gate flag must never assess as passed.
    # ``entries_agree`` below enforces that the recorded gates equal
    # the recomputed ones for every gate.
    entries_agree = all(
        gate_results_record.get(key) == value for key, value in recomputed.items()
    )
    truth_ok = (
        raw.netgen_version == NETGEN_VERSION
        and raw.return_code == 0
        and raw.solver_success is True
        and raw.solver_success == (raw.return_code == 0)
    )
    passes = bool(
        raw.all_gates_pass and truth_ok and entries_agree and all(recomputed.values())
    )
    return NetgenRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "netgen_version": raw.netgen_version,
            "devices_circuit_1": raw.devices_circuit_1,
            "devices_circuit_2": raw.devices_circuit_2,
            "nets_circuit_1": raw.nets_circuit_1,
            "nets_circuit_2": raw.nets_circuit_2,
            "device_classes_circuit_1": dict(raw.device_classes_circuit_1),
            "device_classes_circuit_2": dict(raw.device_classes_circuit_2),
            "pins_circuit_1": list(raw.pins_circuit_1),
            "pins_circuit_2": list(raw.pins_circuit_2),
            "bad_net_count": raw.bad_net_count,
            "bad_instance_count": raw.bad_instance_count,
            "bad_instance_names": list(raw.bad_instance_names),
            "stdout_matched": raw.stdout_matched,
            "stdout_lvs_done": raw.stdout_lvs_done,
            "log_devices_circuit_1": raw.log_devices_circuit_1,
            "log_devices_circuit_2": raw.log_devices_circuit_2,
            "log_nets_circuit_1": raw.log_nets_circuit_1,
            "log_nets_circuit_2": raw.log_nets_circuit_2,
            "log_matched": raw.log_matched,
            "json_devices_circuit_1": raw.json_devices_circuit_1,
            "json_devices_circuit_2": raw.json_devices_circuit_2,
            "json_nets_circuit_1": raw.json_nets_circuit_1,
            "json_nets_circuit_2": raw.json_nets_circuit_2,
            "stdout_sha256": raw.stdout_sha256,
            "stdout_bytes": raw.stdout_bytes,
            "log_sha256": raw.log_sha256,
            "log_bytes": raw.log_bytes,
            "json_sha256": raw.json_sha256,
            "json_bytes": raw.json_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "gate_results": dict(recomputed),
            "all_gates_pass": passes,
        }
    )


def netgen_binary_hashes(executable: str) -> dict[str, str]:
    """Hashes of the launcher plus the engine files under its prefix.

    The discovered executable is the ``bin/netgen`` wrapper script;
    the real engine is ``lib/netgen/tcl/tclnetgen.so`` with the
    ``netgenexec`` wish stand-in beside it. All three are hashed when
    the prefix layout is present; otherwise only the wrapper itself
    is hashed.
    """

    exe = Path(executable).absolute()
    hashes = {"wrapper_sha256": hashlib.sha256(exe.read_bytes()).hexdigest()}
    tcl_dir = exe.parent.parent / "lib" / "netgen" / "tcl"
    for key, name in (
        ("exec_sha256", "netgenexec"),
        ("engine_sha256", "tclnetgen.so"),
    ):
        candidate = tcl_dir / name
        if candidate.is_file():
            hashes[key] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    return hashes


def _locate_netgen(explicit: str | None = None) -> str | None:
    """Locate the ``netgen`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_NETGEN`` (a path or a ``PATH``
    name), ``netgen`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. An
    install-prefix directory is accepted too: the isolated install
    lays out as ``$PREFIX/bin/netgen``. Returns the path string, or
    ``None`` when nothing is located. The path is made absolute
    WITHOUT resolving symlinks (the #056 lesson): resolving could
    rename a launcher reached through a symlink.
    """

    for value in (
        explicit,
        os.environ.get(NETGEN_ENV_VAR) if explicit is None else None,
    ):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate.absolute())
        if candidate.is_dir():
            for sub in (
                "bin/netgen",
                "netgen",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate.absolute())
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("netgen")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "netgen",
            "*/netgen",
            "*/bin/netgen",
            "*/*/netgen",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_netgen(explicit: str | None = None) -> str | None:
    """Return the discovered ``netgen`` path, or ``None``.

    Discovery never installs, downloads, or executes a Netgen workload.
    """

    try:
        return _locate_netgen(explicit)
    except (OSError, ValueError):
        return None


_VERSION_RE = re.compile(r"(?m)^Netgen (\d+\.\d+\.\d+) compiled on ")


def netgen_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary, or None.

    ``netgen -batch`` with no command prints ``Netgen 1.5.334
    compiled on ...`` and exits 0 (``-batch`` implies noconsole mode,
    so no console window and no workload are involved).
    """

    executable = discover_netgen(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "-batch"],
            input="",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search((completed.stdout or "") + (completed.stderr or ""))
    if match is None:
        return None
    return match.group(1).strip()


def netgen_available(explicit: str | None = None) -> bool:
    """True only when the pinned Netgen build is discoverable."""

    if discover_netgen(explicit) is None:
        return False
    return netgen_version(explicit) == NETGEN_VERSION


class NetgenAdapter:
    """Typed adapter for the pinned ``netgen`` build."""

    name = "netgen"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_netgen(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return netgen_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed inverter LVS probe inputs; no Netgen run here.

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
                solver="netgen",
                readiness_level=0,
                reason=f"netgen probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="netgen",
                readiness_level=0,
                reason=f"netgen probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (out / CIRCUIT_A_FILE).write_text(inputs.circuit_a_spice, encoding="utf-8")
        (out / CIRCUIT_B_FILE).write_text(inputs.circuit_b_spice, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="netgen",
            readiness_level=2,
            reason="netgen inverter LVS probe input prepared; no netgen run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "circuit_a": str(out / CIRCUIT_A_FILE),
                "circuit_b": str(out / CIRCUIT_B_FILE),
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
        """Run the pinned ``netgen`` on the prepared SPICE pair and parse it."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="netgen",
                readiness_level=prepared.readiness_level,
                reason="Prepared netgen run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        # Resolve the output directory: prepare() may have been given a
        # relative path, and every path the child process sees must be
        # anchored at it.
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = NetgenInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="netgen",
                readiness_level=prepared.readiness_level,
                reason=f"netgen probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        # Resolve the executable once and use that resolved path for
        # probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        # The path is made absolute WITHOUT resolving symlinks (the
        # #056 lesson): resolving could rename a launcher reached
        # through a symlink and break its ``$0``-relative lookup.
        exe = discover_netgen(executable)
        if exe is not None:
            exe = str(Path(exe).absolute())
        if exe is None or not netgen_available(exe):
            return SimulationResult(
                status="skipped",
                solver="netgen",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned Netgen 1.5.334 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        circuit_a_path = out / CIRCUIT_A_FILE
        circuit_b_path = out / CIRCUIT_B_FILE
        if not circuit_a_path.is_file():
            circuit_a_path.write_text(inputs.circuit_a_spice, encoding="utf-8")
        if not circuit_b_path.is_file():
            circuit_b_path.write_text(inputs.circuit_b_spice, encoding="utf-8")
        artifacts["circuit_a"] = str(circuit_a_path.resolve())
        artifacts["circuit_b"] = str(circuit_b_path.resolve())
        stdout_path = out / STDOUT_FILE
        stderr_path = out / STDERR_FILE
        record_path = out / RUN_RECORD_FILE
        log_path = out / LOG_FILE
        json_path = out / JSON_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale stdout/stderr, log, JSON, and run record before
        # launching, so a zero-exit launch that prints nothing is
        # reported as failed instead of re-promoting the old tables.
        # (Netgen returns exit 0 even on a mismatch, so stale outputs
        # would be doubly misleading here.)
        for stale in (stdout_path, stderr_path, record_path, log_path, json_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        command = (
            exe,
            "-batch",
            "lvs",
            f"{CIRCUIT_A_FILE} {COMPONENT_NAME}",
            f"{CIRCUIT_B_FILE} {COMPONENT_NAME}",
            "nosetup",
            LOG_FILE,
            "-json",
        )
        try:
            execution = run_subprocess(
                list(command),
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="netgen",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="netgen",
                readiness_level=prepared.readiness_level,
                reason="netgen timed out; partial output retained in netgen logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="netgen",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"netgen exited with return code {execution.returncode}; "
                    "see netgen.stdout.txt / netgen.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=NETGEN_VERSION,
            )
        try:
            require_artifact(stdout_path, "netgen stdout output")
            require_artifact(log_path, "netgen comp log output")
            require_artifact(json_path, "netgen comp JSON output")
            stdout_bytes = stdout_path.read_bytes()
            log_bytes = log_path.read_bytes()
            json_bytes = json_path.read_bytes()
            stdout = stdout_bytes.decode("utf-8", "replace")
            log_text = log_bytes.decode("utf-8", "replace")
            json_data = json.loads(json_bytes.decode("utf-8"))
            analysis = analyse_netgen_run(
                return_code=execution.returncode,
                stdout_text=stdout,
                log_text=log_text,
                json_data=json_data,
            )
            if analysis.stdout.matched is None:
                raise ValueError("netgen output carries no final LVS verdict")
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="netgen",
                readiness_level=prepared.readiness_level,
                reason=f"netgen output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=NETGEN_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        binary_hashes = netgen_binary_hashes(exe)
        result_json = analysis.result_json
        record = {
            "schema": "textlayout.netgen-lvs-run.v1",
            "netgen_version": NETGEN_VERSION,
            "netgen_commit": NETGEN_COMMIT,
            "netgen_tarball_sha256": NETGEN_TARBALL_SHA256,
            "component": COMPONENT_NAME,
            "devices_circuit_1": analysis.stdout.devices_circuit_1,
            "devices_circuit_2": analysis.stdout.devices_circuit_2,
            "nets_circuit_1": analysis.stdout.nets_circuit_1,
            "nets_circuit_2": analysis.stdout.nets_circuit_2,
            "device_classes_circuit_1": dict(result_json.device_classes[0]),
            "device_classes_circuit_2": dict(result_json.device_classes[1]),
            "pins_circuit_1": list(result_json.pins[0]),
            "pins_circuit_2": list(result_json.pins[1]),
            "bad_net_count": result_json.bad_net_count,
            "bad_instance_count": result_json.bad_instance_count,
            "bad_instance_names": list(result_json.bad_instance_names),
            "stdout_matched": analysis.stdout.matched,
            "stdout_lvs_done": analysis.stdout.lvs_done,
            "log_devices_circuit_1": analysis.log.devices_circuit_1,
            "log_devices_circuit_2": analysis.log.devices_circuit_2,
            "log_nets_circuit_1": analysis.log.nets_circuit_1,
            "log_nets_circuit_2": analysis.log.nets_circuit_2,
            "log_matched": analysis.log.matched,
            "json_devices_circuit_1": result_json.devices[0],
            "json_devices_circuit_2": result_json.devices[1],
            "json_nets_circuit_1": result_json.nets[0],
            "json_nets_circuit_2": result_json.nets[1],
            "results": {
                "cell_names": list(result_json.cell_names),
                "bad_net_names_circuit_1": list(result_json.bad_net_names[0]),
                "bad_net_names_circuit_2": list(result_json.bad_net_names[1]),
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "count_max_rel_error": GATE_COUNT_MAX_REL_ERROR,
                "note": (
                    "observed values on the pinned build on Linux are "
                    "2 devices and 4 nets in both circuits, classes "
                    "pmos 1 / nmos 1, pins out/in/vdd/gnd, no bad nets "
                    "or bad elements, verdict 'Circuits match uniquely.'; "
                    "the gates sit at exact recomputation while still "
                    "rejecting a wrong flow, case, or install."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "binary_hashes": binary_hashes,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                CIRCUIT_A_FILE: hashlib.sha256(
                    Path(artifacts["circuit_a"]).read_bytes()
                ).hexdigest(),
                CIRCUIT_B_FILE: hashlib.sha256(
                    Path(artifacts["circuit_b"]).read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                LOG_FILE: hashlib.sha256(log_bytes).hexdigest(),
                JSON_FILE: hashlib.sha256(json_bytes).hexdigest(),
                STDOUT_FILE: hashlib.sha256(stdout_bytes).hexdigest(),
            },
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "log_sha256": hashlib.sha256(log_bytes).hexdigest(),
            "log_bytes": len(log_bytes),
            "json_sha256": hashlib.sha256(json_bytes).hexdigest(),
            "json_bytes": len(json_bytes),
            "return_code": execution.returncode,
            "solver_success": execution.returncode == 0,
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_log"] = str(log_path)
        artifacts["output_json"] = str(json_path)
        artifacts["output_stdout"] = str(stdout_path)
        quantities: dict[str, Any] = {
            "devices_circuit_1": analysis.stdout.devices_circuit_1,
            "devices_circuit_2": analysis.stdout.devices_circuit_2,
            "nets_circuit_1": analysis.stdout.nets_circuit_1,
            "nets_circuit_2": analysis.stdout.nets_circuit_2,
            "device_classes_circuit_1": dict(result_json.device_classes[0]),
            "device_classes_circuit_2": dict(result_json.device_classes[1]),
            "pins_circuit_1": list(result_json.pins[0]),
            "pins_circuit_2": list(result_json.pins[1]),
            "bad_net_count": result_json.bad_net_count,
            "bad_instance_count": result_json.bad_instance_count,
            "bad_instance_names": list(result_json.bad_instance_names),
            "matched": analysis.stdout.matched,
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "log_sha256": hashlib.sha256(log_bytes).hexdigest(),
            "log_bytes": len(log_bytes),
            "json_sha256": hashlib.sha256(json_bytes).hexdigest(),
            "json_bytes": len(json_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="netgen",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Netgen 1.5.334 inverter LVS probe executed; the two "
                "identical SPICE netlists compare as 2 devices / 4 nets "
                "in both circuits, classes pmos 1 / nmos 1, pins "
                "out/in/vdd/gnd, no bad nets or bad elements, verdict "
                "'Circuits match uniquely.'."
                if all_pass
                else "Netgen 1.5.334 inverter LVS probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(analysis.stdout.devices_circuit_1),
                float(EXPECTED_DEVICES_CIRCUIT_1),
                GATE_COUNT_TOLERANCE_PCT,
                "device count in circuit 1 vs the predeclared inverter (1 PMOS + 1 NMOS)",
            ),
            warnings=(
                (
                    "Fixed inverter topology-plus-class LVS probe only; "
                    "not a hierarchical, property-comparing, Verilog, GUI, "
                    "or full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"Netgen {NETGEN_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> NetgenRunAssessment:
        """Read a ``netgen_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"netgen run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("netgen run record is not a JSON object")
        return assess_netgen_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for one extracted quantity.

        The contract's validator enforces what a bare
        ``all_gates_pass`` flag cannot: a verified claim needs a named
        solver and parser, a finite extracted value, a computed
        in-tolerance error, and existing non-empty solver output files
        on disk.
        """

        quantities = result.extracted_quantities
        devices = quantities.get("devices_circuit_1")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered count stay verified.
        if (
            isinstance(devices, (int, float))
            and math.isfinite(devices)
            and EXPECTED_DEVICES_CIRCUIT_1 != 0
        ):
            error_pct: float | None = (
                rel_err(float(devices), float(EXPECTED_DEVICES_CIRCUIT_1)) * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "device count in circuit 1 of the LVS comparison vs the "
                "predeclared inverter (1 PMOS + 1 NMOS)"
            ),
            target_value=float(EXPECTED_DEVICES_CIRCUIT_1),
            target_unit="devices",
            extracted_value=(devices if isinstance(devices, (int, float)) else None),
            extracted_unit="devices",
            error_percent=error_pct,
            tolerance_percent=GATE_COUNT_TOLERANCE_PCT,
            status=status,
            solver=f"Netgen {NETGEN_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["circuit_a"]]
                if "circuit_a" in result.artifacts
                else []
            ),
            output_files=(
                [result.artifacts["output_json"]]
                if "output_json" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.netgen_adapter.NetgenAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        device count and existing non-empty solver output on disk.
        Deleting the comp JSON after execution therefore un-verifies
        the run.
        """

        if result.solver != "netgen" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            # Pydantic wraps the validator's EvidenceError in a
            # ValidationError; either one means the contract refuses
            # the claim, so the result is not verified.
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pinned ``Netgen`` build (``1.5.334``,
        commit ``676cca3747e60f730557f7037675ec7909770a9e``)
        inverter LVS probe (two identical SPICE netlists of cell
        ``inv``: 1 PMOS + 1 NMOS between ``in``/``out``/``vdd``/
        ``gnd``, batch ``lvs`` with ``nosetup``) compares as 2 devices
        and 4 nets in both circuits, classes pmos 1 / nmos 1, pins
        out/in/vdd/gnd, no bad nets or bad elements, verdict
        "Circuits match uniquely.", all within the stated gates. No
        hierarchical LVS, property comparison, Verilog, GUI, or
        full-toolkit claim is implied.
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
            quantity_evidence = self._quantity_evidence(result, status).model_dump(
                mode="json"
            )
        return {
            "schema": "textlayout.netgen-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "netgen",
            "required_netgen_version": NETGEN_VERSION,
            "netgen_version": NETGEN_VERSION,
            "netgen_commit": NETGEN_COMMIT,
            "netgen_tarball_sha256": NETGEN_TARBALL_SHA256,
            "source_pin": NETGEN_COMMIT,
            "quantity": (
                "device count in circuit 1 of the LVS comparison vs the "
                "predeclared inverter (1 PMOS + 1 NMOS), with the net "
                "count, device classes, pins, and bad-net / bad-element "
                "lists vs the predeclared probe truth"
            ),
            "gates": {
                "count_max_rel_error": GATE_COUNT_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.netgen_adapter.NetgenAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CIRCUIT_A_FILE",
    "CIRCUIT_B_FILE",
    "COMPONENT_NAME",
    "EXPECTED_BAD_INSTANCE",
    "EXPECTED_BAD_NET",
    "EXPECTED_DEVICES_CIRCUIT_1",
    "EXPECTED_DEVICES_CIRCUIT_2",
    "EXPECTED_DEVICE_CLASSES",
    "EXPECTED_NETS_CIRCUIT_1",
    "EXPECTED_NETS_CIRCUIT_2",
    "EXPECTED_PINS",
    "GATE_COUNT_MAX_REL_ERROR",
    "GATE_COUNT_TOLERANCE_PCT",
    "INPUT_FILE",
    "INV_BAD_SPICE",
    "INV_SPICE",
    "JSON_FILE",
    "LOG_FILE",
    "NETGEN_CACHE_DIRNAME",
    "NETGEN_COMMIT",
    "NETGEN_COMMIT_DATE",
    "NETGEN_COMMIT_SUBJECT",
    "NETGEN_ENGINE_BYTES",
    "NETGEN_ENGINE_SHA256",
    "NETGEN_ENV_VAR",
    "NETGEN_EXEC_BYTES",
    "NETGEN_EXEC_SHA256",
    "NETGEN_LICENSE",
    "NETGEN_TARBALL_BYTES",
    "NETGEN_TARBALL_SHA256",
    "NETGEN_TARBALL_URL",
    "NETGEN_VERSION",
    "NETGEN_WRAPPER_BYTES",
    "NETGEN_WRAPPER_SHA256",
    "NetgenAdapter",
    "NetgenInput",
    "NetgenLvsAnalysis",
    "NetgenLvsJson",
    "NetgenRunAssessment",
    "NetgenTextSummary",
    "RUN_RECORD_FILE",
    "STDERR_FILE",
    "STDOUT_FILE",
    "analyse_netgen_run",
    "assess_netgen_run",
    "default_input",
    "discover_netgen",
    "gate_results",
    "netgen_available",
    "netgen_binary_hashes",
    "netgen_version",
    "parse_netgen_json",
    "parse_netgen_log_summary",
    "parse_netgen_text_summary",
    "rel_err",
]
