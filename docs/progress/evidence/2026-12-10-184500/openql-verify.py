"""Independent re-read of the retained OpenQL evidence (stdlib only).

Reads the retained ``bell_pair.qasm``, ``bell_pair_v11.qasm``,
``bell_pair_rt.qasm`` and ``bell_pair_control.qasm`` with a from-scratch
cQASM parser (no adapter import), re-simulates the two-qubit
statevector from first principles, and compares the amplitudes against
the exact Bell state ``|Phi+> = (|00> + |11>) / sqrt(2)``. Also checks
that the normalized file is exactly the deterministic 1.1 normalization
of the emitted file, that the round-tripped file reproduces the same
gate sequence (``measz q[i], b[i]`` reads back as ``measure q[i]``),
and that the no-cnot control program is detected (wrong sequence and
wrong state). Writes ``openql-reference-comparison.json`` next to this
script. Run: ``python3 openql-verify.py`` from this directory.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SQRT_HALF = 1.0 / math.sqrt(2.0)
BELL = [complex(SQRT_HALF, 0), 0j, 0j, complex(SQRT_HALF, 0)]
GATE = 1e-9

EXPECTED_GATES = [
    ("prepz", (0,)),
    ("prepz", (1,)),
    ("h", (0,)),
    ("ym90", (1,)),
    ("cz", (0, 1)),
    ("ry90", (1,)),
    ("measure", (0,)),
    ("measure", (1,)),
]
V11_NAMES = {"prepz": "prep_z", "ym90": "my90", "ry90": "y90"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_cqasm(text: str) -> dict:
    """Minimal from-scratch cQASM reader: version, kernel, gate lines."""

    version = None
    kernel = None
    qubits = None
    gates = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("version "):
            version = line.split(None, 1)[1]
        elif line.startswith("qubits "):
            qubits = int(line.split(None, 1)[1])
        elif line.startswith("pragma "):
            continue
        elif line.startswith("."):
            kernel = line[1:]
        elif line.startswith("{") or line.startswith("}") or line.startswith("skip "):
            raise ValueError("scheduled cQASM is not the canonical program output")
        else:
            parts = [p.strip() for p in line.split(",")]
            head = parts[0].split()
            name, first = head[0], head[1]
            operands = [first, *parts[1:]]
            qs: list[int] = []
            for token in operands:
                match = re.fullmatch(r"q\[(\d+)\]", token)
                if match is not None:
                    qs.append(int(match.group(1)))
            gates.append((name, tuple(qs)))
    return {"version": version, "kernel": kernel, "qubits": qubits, "gates": gates}


def normalize_to_v11(text: str, qubit_count: int) -> str:
    """The deterministic 1.1 normalization, reimplemented here."""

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
            name = V11_NAMES.get(parts[0], parts[0])
            lines.append(indent + name + (" " + parts[1] if len(parts) > 1 else ""))
        else:
            lines.append(raw)
    return "\n".join(lines) + "\n"


def ry(angle: float) -> tuple[complex, complex, complex, complex]:
    c, s = math.cos(angle / 2), math.sin(angle / 2)
    return (complex(c, 0), complex(-s, 0), complex(s, 0), complex(c, 0))


def apply_single(state: list[complex], n: int, target: int, m) -> list[complex]:
    bit = n - 1 - target
    out = list(state)
    for i, amp in enumerate(state):
        if (i >> bit) & 1 == 0:
            j = i | (1 << bit)
            out[i] = m[0] * state[i] + m[1] * state[j]
            out[j] = m[2] * state[i] + m[3] * state[j]
    return out


def simulate(gates, n: int) -> list[complex]:
    """Two-qubit statevector from the parsed gates (q[0] is the MSB)."""

    state: list[complex] = [0j] * (1 << n)
    state[0] = 1 + 0j
    half = math.sqrt(0.5)
    for name, qs in gates:
        if name in ("prepz", "prep_z"):
            bit = n - 1 - qs[0]
            state = [a if ((i >> bit) & 1) == 0 else 0j for i, a in enumerate(state)]
            norm = math.sqrt(sum(abs(a) ** 2 for a in state))
            state = [a / norm for a in state]
        elif name in ("measure", "measz"):
            pass
        elif name == "h":
            h = (complex(half, 0), complex(half, 0), complex(half, 0), complex(-half, 0))
            state = apply_single(state, n, qs[0], h)
        elif name in ("y90", "ry90"):
            state = apply_single(state, n, qs[0], ry(math.pi / 2))
        elif name in ("my90", "ym90"):
            state = apply_single(state, n, qs[0], ry(-math.pi / 2))
        elif name == "cz":
            cb, tb = n - 1 - qs[0], n - 1 - qs[1]
            state = [
                -a if ((i >> cb) & 1) == 1 and ((i >> tb) & 1) == 1 else a
                for i, a in enumerate(state)
            ]
        elif name == "cnot":
            cb, tb = n - 1 - qs[0], n - 1 - qs[1]
            out = list(state)
            for i, a in enumerate(state):
                if ((i >> cb) & 1) == 1 and ((i >> tb) & 1) == 0:
                    j = i | (1 << tb)
                    out[i], out[j] = state[j], a
            state = out
        else:
            raise ValueError(f"unsupported gate in independent re-read: {name!r}")
    return state


def main() -> None:
    qasm_text = (HERE / "bell_pair.qasm").read_text(encoding="utf-8")
    normalized_text = (HERE / "bell_pair_v11.qasm").read_text(encoding="utf-8")
    roundtrip_text = (HERE / "bell_pair_rt.qasm").read_text(encoding="utf-8")
    control_text = (HERE / "bell_pair_control.qasm").read_text(encoding="utf-8")
    program = parse_cqasm(qasm_text)
    normalized = parse_cqasm(normalized_text)
    roundtrip = parse_cqasm(roundtrip_text)
    control = parse_cqasm(control_text)
    amplitudes = simulate(program["gates"], 2)
    max_error = max(abs(a - b) for a, b in zip(amplitudes, BELL))
    roundtrip_gates = [
        ("measure" if name == "measz" else name, qs) for name, qs in roundtrip["gates"]
    ]
    control_amplitudes = simulate(control["gates"], 2)
    control_error = max(abs(a - b) for a, b in zip(control_amplitudes, BELL))
    comparison = {
        "schema": "textlayout.openql-reference-comparison.v1",
        "solver_output": "docs/progress/evidence/2026-12-10-184500/openql_run.json",
        "independent_reread": {
            "method": (
                "stdlib-only from-scratch cQASM re-read of the retained bell_pair.qasm "
                "(no adapter import): version, kernel, and gate lines parsed from the "
                "file; the two-qubit statevector recomputed from the parsed gates "
                "(q[0] is the most-significant bit) and compared against the exact "
                "Bell state |Phi+> = (|00> + |11>) / sqrt(2); the normalized file "
                "checked against a reimplemented deterministic 1.1 normalization; "
                "the round-tripped file checked gate by gate (measz q[i], b[i] reads "
                "back as measure q[i]); the no-cnot control file simulated the same way"
            ),
            "qasm_bytes": len(qasm_text.encode("utf-8")),
            "qasm_sha256": sha256_file(HERE / "bell_pair.qasm"),
            "qasm_version": program["version"],
            "qasm_kernel": program["kernel"],
            "gates": [[name, list(qs)] for name, qs in program["gates"]],
            "gates_match_expected": list(program["gates"]) == EXPECTED_GATES,
            "normalized_bytes": len(normalized_text.encode("utf-8")),
            "normalized_sha256": sha256_file(HERE / "bell_pair_v11.qasm"),
            "normalized_is_deterministic_normalization": (
                normalize_to_v11(qasm_text, 2) == normalized_text
            ),
            "normalized_version": normalized["version"],
            "normalized_qubits": normalized["qubits"],
            "roundtrip_bytes": len(roundtrip_text.encode("utf-8")),
            "roundtrip_sha256": sha256_file(HERE / "bell_pair_rt.qasm"),
            "roundtrip_kernel": roundtrip["kernel"],
            "roundtrip_gates_match_expected": roundtrip_gates == EXPECTED_GATES,
            "amplitudes": [[a.real, a.imag] for a in amplitudes],
            "bell_amplitudes": [[a.real, a.imag] for a in BELL],
            "max_abs_amp_error": max_error,
            "amp_00": amplitudes[0].real,
            "amp_00_exact": SQRT_HALF,
            "gate_max_abs_amp_error": GATE,
            "all_gates_pass": (
                list(program["gates"]) == EXPECTED_GATES
                and normalize_to_v11(qasm_text, 2) == normalized_text
                and roundtrip_gates == EXPECTED_GATES
                and max_error <= GATE
            ),
        },
        "control": {
            "qasm_bytes": len(control_text.encode("utf-8")),
            "qasm_sha256": sha256_file(HERE / "bell_pair_control.qasm"),
            "gates": [[name, list(qs)] for name, qs in control["gates"]],
            "sequence_differs": list(control["gates"]) != EXPECTED_GATES,
            "max_abs_amp_error": control_error,
            "state_differs": control_error > GATE,
            "control_detected": (
                list(control["gates"]) != EXPECTED_GATES and control_error > GATE
            ),
        },
        "determinism": {
            "method": (
                "the committed bell_pair.qasm sha256 is reproduced by two earlier "
                "independent processes (exploratory runs in scratch) and by the "
                "live-test repeat check, which recompiled in-process and compared "
                "bytes; the compiler output carries no timestamps"
            ),
            "qasm_sha256": sha256_file(HERE / "bell_pair.qasm"),
        },
    }
    (HERE / "openql-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
    )
    print(f"max_abs_amp_error = {max_error}")
    print(f"amp_00 = {amplitudes[0].real} (exact {SQRT_HALF})")
    print(f"control max_abs_amp_error = {control_error}")
    print(f"all_gates_pass = {comparison['independent_reread']['all_gates_pass']}")
    print(f"control_detected = {comparison['control']['control_detected']}")


if __name__ == "__main__":
    main()
