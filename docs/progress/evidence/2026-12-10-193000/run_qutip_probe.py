
import hashlib
import json
import math
import os
import sys
import time


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha_record(filename):
    size = os.path.getsize(filename)
    with open(filename, encoding="utf-8") as handle:
        text = handle.read()
    return {"file": filename, "bytes": size, "sha256": _file_sha256(filename)}


def _time_grid(inputs):
    n = inputs["n_times"]
    start = inputs["t_start"]
    end = inputs["t_end"]
    step = (end - start) / (n - 1)
    return [start + i * step for i in range(n)]


def _write_series(filename, solver, omega, times, expect, e_ops):
    payload = {
        "schema": "textlayout.qutip-expectations.v1",
        "solver": solver,
        "omega": omega,
        "times": times,
        "expectations": {name: list(map(float, row)) for name, row in zip(e_ops, expect)},
    }
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    return payload


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-no-rabi"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import qutip as qt

    omega = inputs["omega"] if mode == "probe" else inputs["control_omega"]
    times = _time_grid(inputs)
    psi0 = qt.basis(2, 0)
    hamiltonian = 0.5 * omega * qt.sigmax()
    e_ops = [qt.sigmax(), qt.sigmay(), qt.sigmaz()]
    options = {"rtol": inputs["rtol"], "atol": inputs["atol"]}
    t0 = time.perf_counter()
    mesolve_result = qt.mesolve(
        hamiltonian, psi0, times, [], e_ops=e_ops, options=options
    )
    mesolve_runtime = time.perf_counter() - t0
    _write_series(
        inputs["expectations_file"] if mode == "probe" else inputs["control_expectations_file"],
        "mesolve",
        omega,
        times,
        mesolve_result.expect,
        inputs["e_ops"],
    )
    record = {
        "schema": "textlayout.qutip-run.v1",
        "mode": mode,
        "engine": (
            "QuTiP mesolve (no collapse operators) + sesolve cross-check "
            "of a resonant Rabi oscillation (probe only)"
            if mode == "probe"
            else "QuTiP mesolve (no collapse operators) of the no-drive control"
        ),
        "qutip_version": qt.__version__,
        "options": options,
        "truth": {
            "omega": omega,
            "t_start": inputs["t_start"],
            "t_end": inputs["t_end"],
            "n_times": inputs["n_times"],
            "e_ops": list(inputs["e_ops"]),
        },
        "mesolve": _sha_record(
            inputs["expectations_file"] if mode == "probe" else inputs["control_expectations_file"]
        ),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "mesolve_runtime_seconds": mesolve_runtime,
        },
        "gates": {"max_abs_expectation_error": float(inputs["gate_max_abs_expectation_error"])},
    }
    if mode == "probe":
        t0 = time.perf_counter()
        sesolve_result = qt.sesolve(
            hamiltonian, psi0, times, e_ops=e_ops, options=options
        )
        record["results"]["sesolve_runtime_seconds"] = time.perf_counter() - t0
        _write_series(
            inputs["sesolve_expectations_file"],
            "sesolve",
            omega,
            times,
            sesolve_result.expect,
            inputs["e_ops"],
        )
        record["sesolve"] = _sha_record(inputs["sesolve_expectations_file"])
        record["results"]["runtime_seconds"] = time.perf_counter() - started
        print(
            f"qutip probe: rabi mesolve+sesolve, {inputs['n_times']} times, "
            f"mesolve {mesolve_runtime:.4f}s"
        )
    else:
        record["sesolve"] = "not_run"
        print(
            f"qutip control (no drive): omega=0 mesolve, {inputs['n_times']} times, "
            f"mesolve {mesolve_runtime:.4f}s"
        )
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
