"""Typed OpenQL adapter: Bell-pair compile + cQASM round-trip + statevector check.

OpenQL (``github.com/QuTech-Delft/OpenQL``, Apache-2.0) is a quantum
programming framework and compiler: it compiles a high-level quantum
program into cQASM (the intermediate quantum assembly language) and,
for a target platform, scheduled micro-code. The bounded scope is the
one hardware-free numeric surface it exposes that can be executed on
this machine and checked against an exact first-principles reference:
its compiler for the built-in ``cc_light`` platform, applied to a
two-qubit Bell-pair program, plus an independent readback of the
emitted cQASM. A Bell pair (``prepz`` both qubits, ``h`` on q[0],
``cnot`` q[0] -> q[1], ``measure`` both qubits) is compiled with the
real upstream OpenQL 0.12.2 in the isolated venv, the emitted
``bell_pair.qasm`` is read back by the repository's own stdlib cQASM
parser (no upstream reader involved), the two-qubit statevector is
recomputed from the parsed gates, and the amplitudes are compared
against the exact Bell state ``|Phi+> = (|00> + |11>) / sqrt(2)``.
The same emitted file is then fed back through OpenQL's own
``cQasmReader`` and recompiled: the round-tripped program must emit
the same gate sequence. No simulation, hardware execution, eQASM
micro-code claim, or full-toolkit claim is covered. This item plugs
quantum-circuit compilation into the repository's interchange flow,
which otherwise has no compiler surface at all — the repository
simulates and lays out superconducting circuits, but nothing in it
compiles a quantum program to assembly.

Four upstream facts a reader must not re-discover:

1. **The PyPI distribution is ``qutechopenql``, the module is
   ``openql``.** ``pip install qutechopenql==0.12.2`` provides
   ``import openql as ql`` (the original API; the new API has no
   Python bindings yet in 0.12.2). The wheel is self-contained
   (``requires_dist`` is only ``msvc-runtime`` on Windows).
2. **The platform is a built-in architecture name, not a file.** The
   upstream ``getting_started.py`` example passes
   ``res/v1x/json/config_cc_light.json`` to ``ql.Platform``, but that
   file is only the *instruction table* (a bare JSON array) and the
   constructor rejects it (``'hardware_settings' section is not
   specified``). The working surface is the built-in architecture:
   ``ql.Platform("myPlatform", "cc_light")`` (see upstream
   ``test/v1x/python/test_Platform.py::test_platform_architectures``).
   The built-in ``cc_light`` platform ships inside the pinned wheel,
   so the wheel hash pins the platform too. Its hardware has 7
   qubits; the probe program uses 2.
3. **The compiler decomposes ``cnot``.** The platform's published
   gate decomposition (``ql.Platform.get_platform_json('cc_light')``)
   is ``cnot %0,%1 -> [ym90 %1, cz %0,%1, ry90 %1]``, so the emitted
   program is ``prepz q[0], prepz q[1], h q[0], ym90 q[1],
   cz q[0], q[1], ry90 q[1], measure q[0], measure q[1]`` — the
   ``cnot`` is gone, replaced by the decomposition triple. The
   decomposition is still exactly a CNOT (``ym90`` then ``cz`` then
   ``ry90`` on the target maps ``|10>`` to ``|11>`` with no relative
   phase; the opposite order would give ``|Phi->``), so the simulated
   final state is ``|Phi+>``, verified numerically below.
4. **The bundled cQASM reader lags the compiler by one dialect
   version.** The compiler emits cQASM ``version 1.2`` with a
   ``pragma @ql.name(...)`` line and platform instruction names
   (``prepz``, ``ym90``, ``ry90``); ``cQasmReader`` accepts at most
   ``version 1.1`` and resolves only standard cQASM 1.1 gate names
   (``prep_z``, ``my90``, ``y90``) plus a ``qubits N`` declaration.
   The round-trip therefore normalizes the header (``1.2`` -> ``1.1``,
   drop the pragma, add ``qubits 2``) and renames exactly three gates
   through the platform config's own name table in reverse
   (``prepz`` -> ``prep_z``, ``ym90`` -> ``my90``, ``ry90`` ->
   ``y90``); every gate line is otherwise byte-identical. The reader
   then maps ``measure`` to the platform's ``measz q[i], b[i]`` (an
   explicit classical bit), and names the re-read kernel
   ``.bell_pair_0``. Both renames are documented normalizations, not
   silent edits: the adapter re-derives the normalized file from the
   retained emitted file and rejects any difference.

The ``measure``/``measz`` redefinition warnings on stderr (``instruction
'measure' redefined: the old definition will be overwritten!``) are
the expected signature of loading the built-in ``cc_light`` platform
(the platform JSON defines ``measure`` twice, for ``Q`` and ``QB``
operands); they are warnings, not errors, and the compile still
returns 0.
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

OPENQL_SOURCE = "https://github.com/QuTech-Delft/OpenQL"
OPENQL_VERSION = "0.12.2"
#: Release ``0.12.2`` (published 2024-01-09); the tag commit, verified
#: via the GitHub API (``GET /repos/QuTech-Delft/OpenQL/git/ref/tags/0.12.2``).
OPENQL_TAG_COMMIT = "68d1516abd4345e934603b6e0ce13dd5aa7c0b3d"
#: ``develop`` HEAD at review time (2024-01-09), verified via the
#: GitHub API.
OPENQL_MAIN_COMMIT = "67fe6ee9b1e0179ed0db715af693596aa89567d6"
#: PyPI wheel ``qutechopenql-0.12.2-cp312-cp312-manylinux_2_27_x86_64.
#: manylinux_2_28_x86_64.whl`` (6,760,992 bytes), downloaded and
#: hash-verified against the PyPI record before install.
OPENQL_WHEEL = "qutechopenql-0.12.2-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"
OPENQL_WHEEL_SHA256 = "87a38a148be507686cedb87943ce8acc5a2e127ef064582df49771e6917eb606"
OPENQL_WHEEL_SIZE_BYTES = 6760992
OPENQL_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/77/d8/"
    "e2d505539af73b1c5b1d791994d538bc23e50411956b7e609ba884f51901/"
    "qutechopenql-0.12.2-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"
)
OPENQL_LICENSE = "Apache-2.0"
#: The built-in platform architecture the probe compiles for. The
#: platform ships inside the pinned wheel, so the wheel hash pins it.
OPENQL_PLATFORM = "cc_light"
#: ``cc_light`` hardware qubits (``hardware_settings.qubit_number``).
OPENQL_PLATFORM_QUBITS = 7
#: The platform's published CNOT decomposition, read live from
#: ``ql.Platform.get_platform_json('cc_light')`` at probe time and
#: checked against this pin.
OPENQL_CNOT_DECOMPOSITION: tuple[str, ...] = ("ym90 %1", "cz %0,%1", "ry90 %1")
OPENQL_ENV_VAR = "TEXTLAYOUT_OPENQL"
OPENQL_CACHE_DIRNAME = "textlayout-openql"
OPENQL_SMOKE_LAUNCHER = "openql-smoke"

#: Fixed smoke case (predeclared): a two-qubit Bell pair on ``cc_light``.
#: ``prepz`` both qubits, ``h`` on q[0], ``cnot`` q[0] -> q[1],
#: ``measure`` both qubits. The compiler decomposes the ``cnot`` per
#: the platform rule above, so the emitted sequence is the eight gates
#: in EXPECTED_EMITTED_GATES. The exact final state (pre-measurement)
#: is |Phi+> = (|00> + |11>) / sqrt(2).
PROGRAM_NAME = "bell_pair"
KERNEL_NAME = "bell_pair"
ROUNDTRIP_PROGRAM_NAME = "bell_pair_rt"
CONTROL_PROGRAM_NAME = "bell_pair_control"
QUBIT_COUNT = 2
SQRT_HALF = 0.70710678118654752440  # 1 / sqrt(2)
BELL_AMPLITUDES: tuple[complex, ...] = (
    complex(SQRT_HALF, 0.0),
    complex(0.0, 0.0),
    complex(0.0, 0.0),
    complex(SQRT_HALF, 0.0),
)

#: Acceptance gate (predeclared): the largest absolute amplitude error
#: between the statevector simulated from the emitted cQASM and the
#: exact Bell state must be at most 1e-9. The observed error is ~1e-16
#: (float rounding of the 90-degree rotations), so the gate sits far
#: above the observed error while still rejecting a wrong gate, a
#: wrong decomposition order, or a mis-parsed program.
GATE_MAX_ABS_AMP_ERROR = 1e-9
GATE_MAX_REL_AMP_ERROR = 1e-9

#: Expected emitted gate sequence of ``bell_pair.qasm``: the programmed
#: gates with the ``cnot`` replaced by the platform decomposition.
EXPECTED_EMITTED_GATES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("prepz", (0,)),
    ("prepz", (1,)),
    ("h", (0,)),
    ("ym90", (1,)),
    ("cz", (0, 1)),
    ("ry90", (1,)),
    ("measure", (0,)),
    ("measure", (1,)),
)
#: The programmed gates (before decomposition), as given to the kernel.
EXPECTED_PROGRAMMED_GATES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("prepz", (0,)),
    ("prepz", (1,)),
    ("h", (0,)),
    ("cnot", (0, 1)),
    ("measure", (0,)),
    ("measure", (1,)),
)
#: Control program: the same Bell pair with the ``cnot`` omitted. Its
#: final state is (|00> + |10>) / sqrt(2), which is not a Bell state.
EXPECTED_CONTROL_GATES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("prepz", (0,)),
    ("prepz", (1,)),
    ("h", (0,)),
    ("measure", (0,)),
    ("measure", (1,)),
)
#: cQASM 1.1 gate names for the platform instruction names the compiler
#: emits: the inverse of the platform config's own name table
#: (``config_cc_light.json`` maps cQASM name -> ``ql_name``).
V11_GATE_NAMES: dict[str, str] = {
    "prepz": "prep_z",
    "ym90": "my90",
    "ry90": "y90",
}
#: The exact header the compiler writes for the probe program.
EXPECTED_HEADER = "# Generated by OpenQL 0.12.2 for program bell_pair"
EXPECTED_CQASM_VERSION = "1.2"

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")


def _driver_source() -> str:
    """Self-contained OpenQL probe driver (runs in the isolated venv)."""

    return '''"""OpenQL Bell-pair probe driver (generated by textlayout).

Runs under the isolated openql venv python: compiles the two-qubit
Bell-pair program from the typed input record with the real upstream
OpenQL (built-in cc_light platform, optimize=no, scheduler=ASAP,
write_qasm_files=yes), normalizes the emitted cQASM 1.2 file to the
1.1 dialect the bundled cQasmReader accepts, feeds it back through
the reader into a fresh program, recompiles it, and writes
openql_run.json next to the artifacts. No repository code is imported.

Usage: run_openql_probe.py <input.json> [probe|control-no-cnot]
The control mode builds the same program without the cnot gate and
writes openql_control_run.json instead (forward compile only; the
round-trip is not run for the control).
"""

import hashlib
import json
import os
import sys
import time


def _file_sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


#: Platform instruction name -> standard cQASM 1.1 gate name: the
#: inverse of the cc_light config's own name table.
V11_GATE_NAMES = {"prepz": "prep_z", "ym90": "my90", "ry90": "y90"}


def _normalize_to_v11(text, qubit_count):
    """Normalize emitted cQASM 1.2 to the 1.1 dialect the reader takes.

    ``version 1.2`` -> ``version 1.1``, drop the ``pragma @ql.name``
    line, add the ``qubits N`` declaration the 1.1 reader requires,
    rename the three platform instruction names through the config's
    own name table. Every gate line is otherwise byte-identical.
    """

    lines = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("version "):
            lines.append("version 1.1")
            lines.append(f"qubits {qubit_count}")
        elif stripped.startswith("pragma @ql.name"):
            continue
        elif stripped and not stripped.startswith("#") and not stripped.startswith("."):
            indent = raw[: len(raw) - len(raw.lstrip())]
            parts = stripped.split(None, 1)
            name = V11_GATE_NAMES.get(parts[0], parts[0])
            lines.append(indent + name + (" " + parts[1] if len(parts) > 1 else ""))
        else:
            lines.append(raw)
    return "\\n".join(lines) + "\\n"


def _gate_records(gates):
    return [
        {"name": name, "qubits": list(qubits)} for name, qubits in gates
    ]


def _compile_program(ql, platform, program_name, gates, qubit_count):
    program = ql.Program(program_name, platform, qubit_count)
    kernel = ql.Kernel(program_name, platform, qubit_count)
    for name, qubits in gates:
        kernel.gate(name, list(qubits))
    program.add_kernel(kernel)
    program.compile()
    return program


def _sha_record(filename):
    return {
        "file": filename,
        "bytes": os.path.getsize(filename),
        "sha256": _file_sha256(filename),
    }


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-no-cnot"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import openql as ql

    ql.initialize()
    ql.set_option("output_dir", os.getcwd())
    ql.set_option("optimize", "no")
    ql.set_option("scheduler", "ASAP")
    ql.set_option("log_level", "LOG_WARNING")
    ql.set_option("write_qasm_files", "yes")
    platform_json = ql.Platform.get_platform_json(inputs["platform"])
    platform = ql.Platform("myPlatform", inputs["platform"])
    if mode == "probe":
        program_name = inputs["program_name"]
        gates = [
            (gate["name"], tuple(gate["qubits"])) for gate in inputs["gates"]
        ]
        record_name = inputs["run_record"]
    else:
        program_name = inputs["control_program_name"]
        gates = [
            (gate["name"], tuple(gate["qubits"]))
            for gate in inputs["control_gates"]
        ]
        record_name = inputs["control_run_record"]
    _compile_program(
        ql, platform, program_name, gates, inputs["qubit_count"]
    )
    qasm_file = f"{program_name}.qasm"
    with open(qasm_file, encoding="utf-8") as handle:
        qasm_text = handle.read()
    record = {
        "schema": "textlayout.openql-run.v1",
        "mode": mode,
        "engine": (
            "OpenQL Program/Kernel compile on the built-in cc_light "
            "platform (optimize=no, scheduler=ASAP) + cQasmReader "
            "round-trip (probe only)"
        ),
        "openql_version": ql.get_version(),
        "platform": {
            "name": inputs["platform"],
            "qubit_number": platform_json["hardware_settings"]["qubit_number"],
            "eqasm_compiler": platform_json.get("eqasm_compiler"),
            "gate_decomposition": platform_json.get("gate_decomposition", {}),
        },
        "truth": {
            "program_name": program_name,
            "qubit_count": inputs["qubit_count"],
            "programmed_gates": _gate_records(gates),
        },
        "emitted": _sha_record(qasm_file),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
        },
        "gates": {"max_abs_amp_error": float(inputs["gate_max_abs_amp_error"])},
    }
    if mode == "probe":
        normalized = _normalize_to_v11(qasm_text, inputs["qubit_count"])
        with open(inputs["normalized_file"], "w", encoding="utf-8") as handle:
            handle.write(normalized)
        record["normalized"] = _sha_record(inputs["normalized_file"])
        rt_program = ql.Program(
            inputs["roundtrip_program_name"], platform, inputs["qubit_count"]
        )
        reader = ql.cQasmReader(platform, rt_program)
        reader.file2circuit(inputs["normalized_file"])
        rt_program.compile()
        rt_file = f"{inputs['roundtrip_program_name']}.qasm"
        record["roundtrip"] = _sha_record(rt_file)
        record["results"]["runtime_seconds"] = time.perf_counter() - started
        print(
            f"openql probe: {program_name} compiled, "
            f"{record['emitted']['bytes']} bytes cQASM, round-trip "
            f"{record['roundtrip']['bytes']} bytes"
        )
    else:
        record["roundtrip"] = "not_run"
        print(
            f"openql control (no cnot): {program_name} compiled, "
            f"{record['emitted']['bytes']} bytes cQASM"
        )
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


DRIVER_SCRIPT = "run_openql_probe.py"
INPUT_RECORD = "openql_smoke_input.json"
RUN_RECORD = "openql_run.json"
CONTROL_RUN_RECORD = "openql_control_run.json"
QASM_FILE = "bell_pair.qasm"
NORMALIZED_FILE = "bell_pair_v11.qasm"
ROUNDTRIP_FILE = "bell_pair_rt.qasm"
CONTROL_QASM_FILE = "bell_pair_control.qasm"


class GateSpec(BaseModel):
    """One programmed kernel gate: name plus target qubit indices."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    qubits: tuple[int, ...] = Field(min_length=1, max_length=3)


def _gate_tuples(gates: tuple[GateSpec, ...]) -> tuple[tuple[str, tuple[int, ...]], ...]:
    return tuple((gate.name, gate.qubits) for gate in gates)


class OpenqlInput(BaseModel):
    """Explicit inputs for the fixed Bell-pair smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    openql_version: str = Field(default=OPENQL_VERSION, pattern=r"^0\.12\.2$")
    openql_main_commit: str = Field(default=OPENQL_MAIN_COMMIT, min_length=40, max_length=40)
    openql_tag_commit: str = Field(default=OPENQL_TAG_COMMIT, min_length=40, max_length=40)
    wheel_sha256: str = Field(default=OPENQL_WHEEL_SHA256, min_length=64, max_length=64)
    platform: str = Field(default=OPENQL_PLATFORM, pattern=r"^cc_light$")
    platform_qubits: int = Field(default=OPENQL_PLATFORM_QUBITS, gt=0)
    program_name: str = Field(default=PROGRAM_NAME, min_length=1)
    kernel_name: str = Field(default=KERNEL_NAME, min_length=1)
    roundtrip_program_name: str = Field(default=ROUNDTRIP_PROGRAM_NAME, min_length=1)
    control_program_name: str = Field(default=CONTROL_PROGRAM_NAME, min_length=1)
    qubit_count: int = Field(default=QUBIT_COUNT, gt=0)
    gates: tuple[GateSpec, ...] = Field(
        default=tuple(
            GateSpec(name=name, qubits=qubits) for name, qubits in EXPECTED_PROGRAMMED_GATES
        )
    )
    control_gates: tuple[GateSpec, ...] = Field(
        default=tuple(GateSpec(name=name, qubits=qubits) for name, qubits in EXPECTED_CONTROL_GATES)
    )
    gate_max_abs_amp_error: float = Field(default=GATE_MAX_ABS_AMP_ERROR, gt=0)
    gate_max_rel_amp_error: float = Field(default=GATE_MAX_REL_AMP_ERROR, gt=0)
    input_record: str = Field(default=INPUT_RECORD)
    driver_script: str = Field(default=DRIVER_SCRIPT)
    run_record: str = Field(default=RUN_RECORD)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD)
    qasm_file: str = Field(default=QASM_FILE)
    normalized_file: str = Field(default=NORMALIZED_FILE)
    roundtrip_file: str = Field(default=ROUNDTRIP_FILE)
    control_qasm_file: str = Field(default=CONTROL_QASM_FILE)

    @model_validator(mode="after")
    def _model_consistent(self) -> "OpenqlInput":
        if _gate_tuples(self.gates) != EXPECTED_PROGRAMMED_GATES:
            raise ValueError("gates are not the predeclared Bell-pair program")
        if _gate_tuples(self.control_gates) != EXPECTED_CONTROL_GATES:
            raise ValueError("control_gates are not the predeclared no-cnot program")
        if self.qubit_count != QUBIT_COUNT:
            raise ValueError("qubit_count is not the predeclared 2")
        if self.program_name != self.kernel_name:
            raise ValueError("program_name and kernel_name must match (one kernel)")
        return self


# --- cQASM parsing (stdlib only) -------------------------------------------


@dataclass(frozen=True, slots=True)
class CqasmGate:
    """One gate line of a cQASM program: name, qubits, angle, bit."""

    name: str
    qubits: tuple[int, ...]
    angle: float | None = None
    bit: int | None = None


@dataclass(frozen=True, slots=True)
class CqasmProgram:
    """A parsed cQASM program (one kernel)."""

    version: str
    header: str
    program_name: str | None
    kernel_name: str
    qubits: int | None
    gates: tuple[CqasmGate, ...]


_GATE_TOKEN_RE = re.compile(r"^(q|b)\[(\d+)\]$")
_FLOAT_RE = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")


def _parse_gate_line(line: str) -> CqasmGate:
    """Parse one flat gate line such as ``cz q[0], q[1]``.

    The first token is the gate name; every following comma-separated
    token is a qubit ``q[N]``, a classical bit ``b[N]`` (``measz`` only),
    or a rotation angle (``rx``/``ry``/``rz``). Raises ``ValueError``
    on anything else.
    """

    parts = [part.strip() for part in line.split(",")]
    if not parts or not parts[0]:
        raise ValueError(f"empty gate line: {line!r}")
    head = parts[0].split()
    if len(head) != 2:
        raise ValueError(f"gate line must start with '<name> q[N]': {line!r}")
    name = head[0]
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError(f"invalid gate name: {name!r}")
    tokens = [head[1], *parts[1:]]
    qubits: list[int] = []
    bit: int | None = None
    angle: float | None = None
    for token in tokens:
        match = _GATE_TOKEN_RE.match(token)
        if match is not None:
            if match.group(1) == "q":
                qubits.append(int(match.group(2)))
            else:
                if bit is not None:
                    raise ValueError(f"gate line has two classical bits: {line!r}")
                bit = int(match.group(2))
        elif _FLOAT_RE.match(token):
            if angle is not None:
                raise ValueError(f"gate line has two angles: {line!r}")
            angle = float(token)
        else:
            raise ValueError(f"unrecognized gate operand: {token!r} in {line!r}")
    if not qubits:
        raise ValueError(f"gate line has no qubit: {line!r}")
    return CqasmGate(name=name, qubits=tuple(qubits), angle=angle, bit=bit)


def parse_cqasm(text: str) -> CqasmProgram:
    """Parse a flat cQASM program into header, kernel, and gates.

    Accepts the compiler's 1.2 output (``# Generated by OpenQL ...``
    header, ``version 1.2``, ``pragma @ql.name(...)``, one ``.kernel``
    section) and the normalized 1.1 form (``version 1.1``,
    ``qubits N``). Scheduled files (``{ ... }`` bundles, ``skip N``)
    are rejected: the canonical artifact is the unscheduled program.
    Raises ``ValueError`` on a malformed document.
    """

    version: str | None = None
    header = ""
    program_name: str | None = None
    kernel_name: str | None = None
    qubits: int | None = None
    gates: list[CqasmGate] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith("# Generated by OpenQL"):
                header = line
                match = re.search(r"for program (\S+)\s*$", line)
                if match is not None:
                    program_name = match.group(1)
            continue
        if line.startswith("version "):
            version = line[len("version ") :].strip()
            continue
        if line.startswith("pragma "):
            match = re.fullmatch(r'pragma @ql\.name\("([^"]+)"\)', line)
            if match is None:
                raise ValueError(f"unsupported pragma line: {line!r}")
            if program_name is not None and program_name != match.group(1):
                raise ValueError("pragma program name disagrees with the header")
            program_name = match.group(1)
            continue
        if line.startswith("qubits "):
            qubits = int(line[len("qubits ") :].strip())
            continue
        if line.startswith("."):
            if kernel_name is not None:
                raise ValueError("cQASM program must contain exactly one kernel")
            kernel_name = line[1:].strip()
            if not kernel_name:
                raise ValueError("cQASM kernel line has no name")
            continue
        if line.startswith("{") or line.startswith("}") or line.startswith("skip "):
            raise ValueError("scheduled cQASM (bundles/skip) is not the canonical program output")
        gates.append(_parse_gate_line(line))
    if version is None:
        raise ValueError("cQASM program is missing a version line")
    if kernel_name is None:
        raise ValueError("cQASM program is missing a kernel")
    if not gates:
        raise ValueError("cQASM program has no gates")
    return CqasmProgram(
        version=version,
        header=header,
        program_name=program_name,
        kernel_name=kernel_name,
        qubits=qubits,
        gates=tuple(gates),
    )


def gate_sequence(program: CqasmProgram) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """The gate sequence of a parsed program (names + qubits only)."""

    return tuple((gate.name, gate.qubits) for gate in program.gates)


def normalize_cqasm_to_v11(text: str, qubit_count: int) -> str:
    """Normalize emitted cQASM 1.2 to the 1.1 dialect the reader takes.

    ``version 1.2`` -> ``version 1.1``, drop the ``pragma @ql.name``
    line, add the ``qubits N`` declaration the 1.1 reader requires,
    rename the three platform instruction names through the config's
    own name table. Every gate line is otherwise byte-identical.
    """

    lines: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("version "):
            lines.append("version 1.1")
            lines.append(f"qubits {qubit_count}")
        elif stripped.startswith("pragma @ql.name"):
            continue
        elif stripped and not stripped.startswith("#") and not stripped.startswith("."):
            indent = raw[: len(raw) - len(raw.lstrip())]
            parts = stripped.split(None, 1)
            name = V11_GATE_NAMES.get(parts[0], parts[0])
            lines.append(indent + name + (" " + parts[1] if len(parts) > 1 else ""))
        else:
            lines.append(raw)
    return "\n".join(lines) + "\n"


def roundtrip_gate_sequence(
    program: CqasmProgram,
) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """The gate sequence of a re-read program, in emitted-file terms.

    The reader maps cQASM ``measure`` to the platform's ``measz
    q[i], b[i]`` (an explicit classical bit); that is the same
    measurement of the same qubit, so ``measz`` reads back as
    ``measure`` here — but only when the classical destination is
    exactly the qubit's own bit (``b[i]`` for ``q[i]``). A ``measz``
    whose bit is missing or points at another bit is left as
    ``measz``, so the sequence can never equal the expected one: the
    comparison must not silently discard a changed classical
    destination. Anything else is compared verbatim.
    """

    sequence: list[tuple[str, tuple[int, ...]]] = []
    for gate in program.gates:
        if gate.name == "measz" and len(gate.qubits) == 1 and gate.bit == gate.qubits[0]:
            name = "measure"
        else:
            name = gate.name
        sequence.append((name, gate.qubits))
    return tuple(sequence)


# --- two-qubit statevector simulation (stdlib only) -------------------------


def _single_qubit_matrix(
    name: str, angle: float | None
) -> tuple[complex, complex, complex, complex]:
    """The 2x2 unitary of a supported single-qubit gate."""

    half = math.sqrt(0.5)
    if name == "h":
        return (complex(half, 0), complex(half, 0), complex(half, 0), complex(-half, 0))
    if name == "x":
        return (0j, 1 + 0j, 1 + 0j, 0j)
    if name == "y":
        return (0j, -1j, 1j, 0j)
    if name == "z":
        return (1 + 0j, 0j, 0j, -1 + 0j)
    if name == "s":
        return (1 + 0j, 0j, 0j, 1j)
    if name == "t":
        return (1 + 0j, 0j, 0j, complex(half, half))
    if name in ("x90", "rx90"):
        return _rotation_matrix("x", math.pi / 2.0)
    if name in ("mx90",):
        return _rotation_matrix("x", -math.pi / 2.0)
    if name in ("y90", "ry90"):
        return _rotation_matrix("y", math.pi / 2.0)
    if name in ("my90", "ym90"):
        return _rotation_matrix("y", -math.pi / 2.0)
    if name == "rx":
        if angle is None:
            raise ValueError("rx requires an angle")
        return _rotation_matrix("x", angle)
    if name == "ry":
        if angle is None:
            raise ValueError("ry requires an angle")
        return _rotation_matrix("y", angle)
    if name == "rz":
        if angle is None:
            raise ValueError("rz requires an angle")
        return _rotation_matrix("z", angle)
    raise ValueError(f"unsupported single-qubit gate for simulation: {name!r}")


def _rotation_matrix(axis: str, angle: float) -> tuple[complex, complex, complex, complex]:
    """``exp(-i * angle * sigma_axis / 2)`` as a 2x2 matrix."""

    c = math.cos(angle / 2.0)
    s = math.sin(angle / 2.0)
    if axis == "x":
        return (complex(c, 0), complex(0, -s), complex(0, -s), complex(c, 0))
    if axis == "y":
        return (complex(c, 0), complex(-s, 0), complex(s, 0), complex(c, 0))
    return (complex(c, -s), 0j, 0j, complex(c, s))


def _apply_single(
    state: list[complex],
    n_qubits: int,
    target: int,
    matrix: tuple[complex, complex, complex, complex],
) -> list[complex]:
    """Apply a 2x2 unitary to one qubit (q[0] is the most-significant bit)."""

    bit = n_qubits - 1 - target
    out = list(state)
    for index, amplitude in enumerate(state):
        if (index >> bit) & 1 == 0:
            partner = index | (1 << bit)
            a0 = state[index]
            a1 = state[partner]
            out[index] = matrix[0] * a0 + matrix[1] * a1
            out[partner] = matrix[2] * a0 + matrix[3] * a1
    return out


def _apply_cnot(state: list[complex], n_qubits: int, control: int, target: int) -> list[complex]:
    """Apply a CNOT (flip the target where the control is 1)."""

    control_bit = n_qubits - 1 - control
    target_bit = n_qubits - 1 - target
    out = list(state)
    for index, amplitude in enumerate(state):
        if ((index >> control_bit) & 1) == 1 and ((index >> target_bit) & 1) == 0:
            partner = index | (1 << target_bit)
            out[index] = state[partner]
            out[partner] = amplitude
    return out


def _apply_cz(state: list[complex], n_qubits: int, control: int, target: int) -> list[complex]:
    """Apply a CZ (phase -1 where both qubits are 1)."""

    control_bit = n_qubits - 1 - control
    target_bit = n_qubits - 1 - target
    out = list(state)
    for index, amplitude in enumerate(state):
        if ((index >> control_bit) & 1) == 1 and ((index >> target_bit) & 1) == 1:
            out[index] = -amplitude
    return out


def _apply_swap(state: list[complex], n_qubits: int, first: int, second: int) -> list[complex]:
    """Apply a SWAP of two qubits."""

    first_bit = n_qubits - 1 - first
    second_bit = n_qubits - 1 - second
    out = list(state)
    for index, amplitude in enumerate(state):
        first_set = (index >> first_bit) & 1
        second_set = (index >> second_bit) & 1
        if first_set != second_set:
            partner = index ^ (1 << first_bit) ^ (1 << second_bit)
            if index < partner:
                out[index] = state[partner]
                out[partner] = amplitude
    return out


def simulate_statevector(gates: tuple[CqasmGate, ...], n_qubits: int) -> tuple[complex, ...]:
    """Simulate a parsed gate sequence from |0...0> (stdlib only).

    ``prepz``/``prep_z`` reset the qubit to |0> (amplitudes with the
    qubit set are zeroed, then the state is renormalized);
    ``measure``/``measz`` are terminal markers that record the measured
    qubit and leave the state unchanged (the comparison is on the
    pre-measurement state). Raises ``ValueError`` on an unsupported
    gate, a bad qubit index, or a zero-norm reset.
    """

    state: list[complex] = [0j] * (1 << n_qubits)
    state[0] = 1 + 0j
    measured: list[int] = []
    for gate in gates:
        for qubit in gate.qubits:
            if qubit < 0 or qubit >= n_qubits:
                raise ValueError(f"gate {gate.name} targets out-of-range qubit {qubit}")
        if gate.name in ("prepz", "prep_z"):
            if len(gate.qubits) != 1:
                raise ValueError("prepz takes exactly one qubit")
            bit = n_qubits - 1 - gate.qubits[0]
            state = [amp if ((index >> bit) & 1) == 0 else 0j for index, amp in enumerate(state)]
            norm = math.sqrt(sum(abs(amp) ** 2 for amp in state))
            if norm == 0.0:
                raise ValueError("prepz reset produced a zero-norm state")
            state = [amp / norm for amp in state]
        elif gate.name in ("measure", "measz"):
            if len(gate.qubits) != 1:
                raise ValueError("measure takes exactly one qubit")
            measured.append(gate.qubits[0])
        elif gate.name in ("cnot",):
            if len(gate.qubits) != 2:
                raise ValueError("cnot takes exactly two qubits")
            state = _apply_cnot(state, n_qubits, gate.qubits[0], gate.qubits[1])
        elif gate.name in ("cz",):
            if len(gate.qubits) != 2:
                raise ValueError("cz takes exactly two qubits")
            state = _apply_cz(state, n_qubits, gate.qubits[0], gate.qubits[1])
        elif gate.name in ("swap",):
            if len(gate.qubits) != 2:
                raise ValueError("swap takes exactly two qubits")
            state = _apply_swap(state, n_qubits, gate.qubits[0], gate.qubits[1])
        elif gate.name in ("i",):
            if len(gate.qubits) != 1:
                raise ValueError("i takes exactly one qubit")
        else:
            if len(gate.qubits) != 1:
                raise ValueError(f"gate {gate.name} takes exactly one qubit")
            matrix = _single_qubit_matrix(gate.name, gate.angle)
            state = _apply_single(state, n_qubits, gate.qubits[0], matrix)
    return tuple(state)


def max_amplitude_error(amplitudes: tuple[complex, ...], truth: tuple[complex, ...]) -> float:
    """Largest absolute amplitude error against the exact state."""

    if len(amplitudes) != len(truth):
        raise ValueError("amplitude vectors have different lengths")
    return max(abs(observed - exact) for observed, exact in zip(amplitudes, truth))


def default_input() -> OpenqlInput:
    """The one predeclared smoke case, from the module-level truth."""

    return OpenqlInput()


class OpenqlRunAssessment(BaseModel):
    """Strict reading of an ``openql_run.json`` plus its .qasm files."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.openql-run\.v1$")
    gate_sequence_ok: bool
    decomposition_ok: bool
    normalization_ok: bool
    roundtrip_ok: bool
    amplitudes: tuple[tuple[float, float], ...]
    amp_00: float = Field(ge=-1, le=1)
    max_amp_error: float = Field(ge=0)
    measured_qubits: tuple[int, ...]
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class OpenqlControlAssessment(BaseModel):
    """Strict reading of an ``openql_control_run.json`` (no-cnot control)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.openql-run\.v1$")
    mode: str = Field(pattern=r"^control-no-cnot$")
    sequence_differs: bool
    state_differs: bool
    max_amp_error: float = Field(ge=0)
    control_detected: bool


def _record_fields(run: dict[str, Any]) -> tuple[str, int, bool, dict[str, Any], dict[str, Any]]:
    """Pull the shared record fields out of a run record, strictly."""

    try:
        results = run["results"]
        solver_success = bool(results["solver_success"])
        return_code = int(results["return_code"])
        platform = run["platform"]
        truth = run["truth"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"OpenQL run record is missing required fields: {exc}") from exc
    return run["schema"], return_code, solver_success, platform, truth


def assess_openql_run(
    run: dict[str, Any],
    qasm_path: str | Path,
    normalized_path: str | Path,
    roundtrip_path: str | Path,
) -> OpenqlRunAssessment:
    """Validate a run record and its .qasm files, judging the gates.

    The emitted sequence must equal the predeclared one (programmed
    gates with the ``cnot`` replaced by the platform decomposition);
    the recorded live decomposition must equal the pinned rule; the
    retained normalized file must be exactly the deterministic
    normalization of the retained emitted file; the round-tripped
    program must emit the same gate sequence; and the statevector
    simulated from the parsed emitted gates must match the exact Bell
    state within the gate. Raises ``ValueError`` on a malformed record
    or an unparseable file.
    """

    schema, return_code, solver_success, platform, truth = _record_fields(run)
    recorded_version = str(run.get("openql_version", ""))
    try:
        platform_name = str(platform["name"])
        platform_qubits = int(platform["qubit_number"])
        decomposition = platform["gate_decomposition"]
        truth_program = str(truth["program_name"])
        truth_qubits = int(truth["qubit_count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"OpenQL run record platform/truth is invalid: {exc}") from exc
    try:
        qasm_text = Path(qasm_path).read_text(encoding="utf-8")
        normalized_text = Path(normalized_path).read_text(encoding="utf-8")
        roundtrip_text = Path(roundtrip_path).read_text(encoding="utf-8")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"OpenQL qasm files are missing or invalid: {exc}") from exc
    program = parse_cqasm(qasm_text)
    normalized_program = parse_cqasm(normalized_text)
    roundtrip_program = parse_cqasm(roundtrip_text)
    decomposition_ok = (
        platform_name == OPENQL_PLATFORM
        and platform_qubits == OPENQL_PLATFORM_QUBITS
        and isinstance(decomposition, dict)
        and [str(item) for item in decomposition.get("cnot %0,%1", [])]
        == list(OPENQL_CNOT_DECOMPOSITION)
    )
    sequence_ok = (
        recorded_version == OPENQL_VERSION
        and truth_program == PROGRAM_NAME
        and truth_qubits == QUBIT_COUNT
        and program.version == EXPECTED_CQASM_VERSION
        and program.header == EXPECTED_HEADER
        and program.program_name == PROGRAM_NAME
        and program.kernel_name == KERNEL_NAME
        and program.qubits is None
        and gate_sequence(program) == EXPECTED_EMITTED_GATES
    )
    normalization_ok = (
        normalize_cqasm_to_v11(qasm_text, QUBIT_COUNT) == normalized_text
        and normalized_program.version == "1.1"
        and normalized_program.qubits == QUBIT_COUNT
        and normalized_program.kernel_name == KERNEL_NAME
        and gate_sequence(normalized_program)
        == tuple(
            (V11_GATE_NAMES.get(name, name), qubits) for name, qubits in EXPECTED_EMITTED_GATES
        )
    )
    roundtrip_ok = (
        roundtrip_program.version == EXPECTED_CQASM_VERSION
        and roundtrip_program.program_name == ROUNDTRIP_PROGRAM_NAME
        and roundtrip_program.kernel_name == f"{KERNEL_NAME}_0"
        and roundtrip_gate_sequence(roundtrip_program) == EXPECTED_EMITTED_GATES
    )
    measured = tuple(gate.qubits[0] for gate in program.gates if gate.name in ("measure", "measz"))
    amplitudes = simulate_statevector(program.gates, QUBIT_COUNT)
    amp_error = max_amplitude_error(amplitudes, BELL_AMPLITUDES)
    amp_00 = amplitudes[0].real
    all_pass = (
        solver_success
        and return_code == 0
        and decomposition_ok
        and sequence_ok
        and normalization_ok
        and roundtrip_ok
        and measured == (0, 1)
        and amp_error <= GATE_MAX_ABS_AMP_ERROR
        and abs(amp_00 - SQRT_HALF) / SQRT_HALF <= GATE_MAX_REL_AMP_ERROR
    )
    return OpenqlRunAssessment(
        record_schema=schema,
        gate_sequence_ok=sequence_ok,
        decomposition_ok=decomposition_ok,
        normalization_ok=normalization_ok,
        roundtrip_ok=roundtrip_ok,
        amplitudes=tuple((amp.real, amp.imag) for amp in amplitudes),
        amp_00=amp_00,
        max_amp_error=amp_error,
        measured_qubits=measured,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_openql_control_run(
    run: dict[str, Any], qasm_path: str | Path
) -> OpenqlControlAssessment:
    """Validate a no-cnot control run: the fault must be detected.

    The control program omits the ``cnot``, so its emitted sequence
    differs from the predeclared one and its simulated final state
    (``(|00> + |10>) / sqrt(2)``) differs from the Bell state by
    ~0.7071. The control passes when both differences are detected.
    """

    schema, return_code, solver_success, _platform, truth = _record_fields(run)
    try:
        mode = str(run["mode"])
        truth_program = str(truth["program_name"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"OpenQL control run record is missing required fields: {exc}") from exc
    try:
        qasm_text = Path(qasm_path).read_text(encoding="utf-8")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"OpenQL control qasm file is missing or invalid: {exc}") from exc
    program = parse_cqasm(qasm_text)
    sequence_differs = gate_sequence(program) != EXPECTED_EMITTED_GATES
    amplitudes = simulate_statevector(program.gates, QUBIT_COUNT)
    amp_error = max_amplitude_error(amplitudes, BELL_AMPLITUDES)
    state_differs = amp_error > GATE_MAX_ABS_AMP_ERROR
    return OpenqlControlAssessment(
        record_schema=schema,
        mode=mode,
        sequence_differs=sequence_differs,
        state_differs=state_differs,
        max_amp_error=amp_error,
        control_detected=(
            mode == "control-no-cnot"
            and truth_program == CONTROL_PROGRAM_NAME
            and return_code == 0
            and solver_success
            and sequence_differs
            and state_differs
        ),
    )


def _prefix_from_openql_smoke(launcher: Path) -> Path | None:
    """Map an ``openql-smoke`` path to the install prefix, or None.

    Layout is ``$PREFIX/bin/openql-smoke`` (the install script's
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
            candidate / "bin" / OPENQL_SMOKE_LAUNCHER
        ).is_file():
            return candidate.absolute()
        return None
    if candidate.is_file():
        if candidate.name == OPENQL_SMOKE_LAUNCHER:
            return _prefix_from_openql_smoke(candidate)
        if candidate.name == "python":
            venv_bin = candidate.parent
            if venv_bin.name == "bin" and venv_bin.parent.name == "venv":
                return venv_bin.parent.parent.absolute()
        return None
    resolved = shutil.which(value)
    if resolved:
        return _prefix_from_openql_smoke(Path(resolved))
    return None


def _locate_openql(explicit: str | None = None) -> Path | None:
    """Locate the isolated OpenQL prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_OPENQL`` (a prefix directory, the
    ``openql-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``openql-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path is made
    absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(OPENQL_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(OPENQL_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_openql_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{OPENQL_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_openql_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_openql(explicit: str | None = None) -> str | None:
    """Return the discovered isolated OpenQL install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_openql(explicit)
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


def _current_interpreter_has_openql() -> bool:
    """True when ``openql`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally. ``find_spec`` never executes the package
    ``__init__`` (which would import the SWIG bindings), so this is safe.
    """

    return importlib.util.find_spec("openql") is not None


def openql_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``openql`` is importable there (a developer install).
    """

    prefix = _locate_openql(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_openql():
        return sys.executable
    return None


def openql_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered OpenQL install, or None."""

    prefix = _locate_openql(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "qutechopenql")
    if _current_interpreter_has_openql():
        try:
            import importlib.metadata

            return importlib.metadata.version("qutechopenql")
        except Exception:
            return None
    return None


def openql_available(explicit: str | None = None) -> bool:
    """True only when the pinned OpenQL 0.12.2 install is discoverable."""

    if openql_python(explicit) is None:
        return False
    return openql_version(explicit) == OPENQL_VERSION


@dataclass(frozen=True, slots=True)
class OpenqlAdapter:
    """Fixed-probe OpenQL adapter satisfying ``SolverAdapter``."""

    name: str = "openql"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_openql(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return openql_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed Bell-pair smoke-case inputs; no solve is run here.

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
                solver="openql",
                readiness_level=0,
                reason=f"OpenQL probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="openql",
                readiness_level=0,
                reason=f"OpenQL probe preparation failed: {exc}",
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
            solver="openql",
            readiness_level=2,
            reason="OpenQL Bell-pair probe inputs prepared; no solve run.",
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
        """Run the pinned upstream OpenQL probe and read back its cQASM."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="openql",
                readiness_level=prepared.readiness_level,
                reason="Prepared OpenQL run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = OpenqlInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="openql",
                readiness_level=prepared.readiness_level,
                reason=f"OpenQL probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="openql",
                readiness_level=prepared.readiness_level,
                reason=("OpenQL 0.12.2 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = openql_python(executable)
            if python is None:
                raise ValueError("OpenQL 0.12.2 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="openql",
            )
            if execution.returncode != 0:
                raise ValueError(f"OpenQL probe run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            qasm_path = out / inputs.qasm_file
            normalized_path = out / inputs.normalized_file
            roundtrip_path = out / inputs.roundtrip_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_openql_run(record, qasm_path, normalized_path, roundtrip_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "OpenQL run record")
            require_artifact(qasm_path, "OpenQL cQASM program")
            require_artifact(normalized_path, "OpenQL normalized cQASM program")
            require_artifact(roundtrip_path, "OpenQL round-tripped cQASM program")
            require_artifact(execution.stdout_path, "OpenQL stdout")
            require_artifact(execution.stderr_path, "OpenQL stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="openql",
                readiness_level=prepared.readiness_level,
                reason=f"OpenQL probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The |00> amplitude comparison is the truthful record of the
        # read-back Bell state, and it stays in extracted_quantities.
        # The result-level comparison is a different thing: the shared
        # ``SimulationResult.physics_verified`` property treats a passing
        # top-level comparison as a physics-verified claim, so a run
        # rejected by any other gate (sequence, normalization,
        # round-trip) must not carry one -- otherwise
        # ``result.to_dict()`` would report ``physics_verified: true``
        # for a run ``verify()`` rejects.
        amplitude_comparison = target_comparison(
            assessment.amp_00,
            SQRT_HALF,
            GATE_MAX_REL_AMP_ERROR * 100.0,
            "Bell-state |00> amplitude vs 1/sqrt(2)",
        )
        quantities: dict[str, Any] = {
            "amp_00": assessment.amp_00,
            "max_amp_error": assessment.max_amp_error,
            "amplitudes": assessment.amplitudes,
            "gate_sequence_ok": assessment.gate_sequence_ok,
            "decomposition_ok": assessment.decomposition_ok,
            "normalization_ok": assessment.normalization_ok,
            "roundtrip_ok": assessment.roundtrip_ok,
            "measured_qubits": assessment.measured_qubits,
            "amplitude_comparison": amplitude_comparison,
            "all_gates_pass": all_pass,
            "openql_version": record["openql_version"],
            "openql_tag_commit": OPENQL_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "qasm": str(qasm_path),
                "normalized": str(normalized_path),
                "roundtrip": str(roundtrip_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="openql",
            readiness_level=4 if all_pass else 3,
            reason=(
                "OpenQL 0.12.2 compiled the two-qubit Bell pair to cQASM "
                "whose read-back gates simulate to the exact Bell state "
                "within the gate, with the cnot decomposition matching "
                "the platform rule and the cQasmReader round-trip "
                "reproducing the same gate sequence."
                if all_pass
                else "OpenQL 0.12.2 probe executed; the sequence/normalization/round-trip/state gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: see the note above. A passing
            # amplitude comparison must not mint physics_verified when
            # another gate failed.
            target_comparison=(
                target_comparison(
                    assessment.amp_00,
                    SQRT_HALF,
                    GATE_MAX_REL_AMP_ERROR * 100.0,
                    "Bell-state |00> amplitude",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed two-qubit Bell-pair compile probe only; not a "
                "simulation, hardware execution, eQASM micro-code, or "
                "full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"OpenQL {record['openql_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> OpenqlRunAssessment:
        """Read an ``openql_run.json`` and its .qasm files, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"OpenQL run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("OpenQL run record is not a JSON object")
        return assess_openql_run(
            record, directory / QASM_FILE, directory / NORMALIZED_FILE, directory / ROUNDTRIP_FILE
        )

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the |00> amplitude.

        The error is recomputed from the extracted and model amplitude
        values, never copied from a caller-supplied pass flag, and the
        contract itself rejects a PHYSICS_VERIFIED claim that lacks a
        solver, a parser, an extracted value, or existing non-empty
        solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("amp_00")
        target = SQRT_HALF
        if isinstance(extracted, (int, float)) and math.isfinite(extracted) and target != 0:
            error_pct: float | None = abs(float(extracted) - float(target)) / float(target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=("Bell-state |00> amplitude vs 1/sqrt(2) (|Phi+> = (|00> + |11>) / sqrt(2))"),
            target_value=float(target),
            target_unit="amplitude",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="amplitude",
            analytical_value=float(target),
            analytical_model=(
                "Bell pair: prepz q[0], prepz q[1], h q[0], cnot q[0], q[1] "
                "(decomposed by cc_light as ym90 q[1], cz q[0], q[1], ry90 q[1]); "
                "exact final state |Phi+> = (|00> + |11>) / sqrt(2)"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_REL_AMP_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "OpenQL 0.12.2",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts[key] for key in ("input", "driver") if key in result.artifacts]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "qasm", "normalized", "roundtrip", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.openql_adapter.OpenqlAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted amplitude, no in-tolerance target comparisons,
        or no retained solver outputs must not verify: the shared
        evidence contract is the only place the PHYSICS_VERIFIED claim
        can be minted. The amplitude gate is recomputed here from the
        extracted ``amp_00`` against ``1/sqrt(2)`` — a supplied
        ``amplitude_comparison`` flag saying ``within_tolerance`` is
        never trusted on its own.
        """

        if result.solver != "openql" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        amp_value = result.extracted_quantities.get("amp_00")
        if (
            not isinstance(amp_value, (int, float))
            or not math.isfinite(amp_value)
            or abs(float(amp_value) - SQRT_HALF) / SQRT_HALF > GATE_MAX_REL_AMP_ERROR
        ):
            return False
        amplitude_comparison = result.extracted_quantities.get("amplitude_comparison")
        if (
            not isinstance(amplitude_comparison, dict)
            or amplitude_comparison.get("within_tolerance") is not True
        ):
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the |00> amplitude of the statevector
        simulated from the gates read back out of the upstream OpenQL
        0.12.2 cQASM of the two-qubit Bell pair agrees with the exact
        ``1/sqrt(2)`` within the stated gate, with the cnot
        decomposition matching the platform rule and the cQasmReader
        round-trip reproducing the same gate sequence. No simulation,
        hardware execution, eQASM micro-code, or full-toolkit claim is
        implied.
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
            "schema": "textlayout.openql-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "openql",
            "required_openql_version": OPENQL_VERSION,
            "source_pin": OPENQL_TAG_COMMIT,
            "source_main_commit": OPENQL_MAIN_COMMIT,
            "wheel_sha256": OPENQL_WHEEL_SHA256,
            "quantity": "Bell-state |00> amplitude vs 1/sqrt(2) (|Phi+> = (|00> + |11>) / sqrt(2))",
            "gates": {
                "max_abs_amp_error": GATE_MAX_ABS_AMP_ERROR,
                "max_rel_amp_error": GATE_MAX_REL_AMP_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.openql_adapter.OpenqlAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BELL_AMPLITUDES",
    "CONTROL_PROGRAM_NAME",
    "CONTROL_QASM_FILE",
    "EXPECTED_CONTROL_GATES",
    "EXPECTED_CQASM_VERSION",
    "EXPECTED_EMITTED_GATES",
    "EXPECTED_HEADER",
    "EXPECTED_PROGRAMMED_GATES",
    "GATE_MAX_ABS_AMP_ERROR",
    "GATE_MAX_REL_AMP_ERROR",
    "KERNEL_NAME",
    "NORMALIZED_FILE",
    "OPENQL_CACHE_DIRNAME",
    "OPENQL_CNOT_DECOMPOSITION",
    "OPENQL_ENV_VAR",
    "OPENQL_LICENSE",
    "OPENQL_MAIN_COMMIT",
    "OPENQL_PLATFORM",
    "OPENQL_PLATFORM_QUBITS",
    "OPENQL_SMOKE_LAUNCHER",
    "OPENQL_SOURCE",
    "OPENQL_TAG_COMMIT",
    "OPENQL_VERSION",
    "OPENQL_WHEEL",
    "OPENQL_WHEEL_SHA256",
    "OPENQL_WHEEL_SIZE_BYTES",
    "OPENQL_WHEEL_URL",
    "PROGRAM_NAME",
    "QASM_FILE",
    "QUBIT_COUNT",
    "ROUNDTRIP_FILE",
    "ROUNDTRIP_PROGRAM_NAME",
    "SQRT_HALF",
    "V11_GATE_NAMES",
    "CqasmGate",
    "CqasmProgram",
    "GateSpec",
    "OpenqlAdapter",
    "OpenqlControlAssessment",
    "OpenqlInput",
    "OpenqlRunAssessment",
    "assess_openql_control_run",
    "assess_openql_run",
    "default_input",
    "discover_openql",
    "gate_sequence",
    "max_amplitude_error",
    "normalize_cqasm_to_v11",
    "openql_available",
    "openql_python",
    "openql_version",
    "parse_cqasm",
    "roundtrip_gate_sequence",
    "simulate_statevector",
]
