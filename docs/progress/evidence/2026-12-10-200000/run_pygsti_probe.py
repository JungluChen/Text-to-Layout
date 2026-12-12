
import hashlib
import json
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
    return {"file": filename, "bytes": os.path.getsize(filename), "sha256": _file_sha256(filename)}


def _write_probabilities(filename, solver, circuits, probabilities):
    payload = {
        "schema": "textlayout.pygsti-probabilities.v1",
        "solver": solver,
        "circuits": [list(gates) for gates in circuits],
        "probabilities": probabilities,
    }
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    return payload


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-no-gates"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import numpy as np
    import pygsti
    from pygsti.baseobjs import Label
    from pygsti.modelpacks import smq1Q_XY

    t0 = time.perf_counter()
    model = smq1Q_XY.target_model()
    model_runtime = time.perf_counter() - t0
    circuits = [list(gates) for gates in inputs["circuits"]]
    if mode == "control-no-gates":
        circuits = [[] for _ in circuits]
    labels = [[(name, 0) for name in gates] for gates in circuits]
    t0 = time.perf_counter()
    probabilities = []
    for gates in labels:
        circuit = pygsti.circuits.Circuit(tuple(gates))
        probs = model.probabilities(circuit)
        probabilities.append({"0": float(probs[("0",)]), "1": float(probs[("1",)])})
    probabilities_runtime = time.perf_counter() - t0
    t0 = time.perf_counter()
    superops = {
        "Gxpi2": np.asarray(model.operations[Label(("Gxpi2", 0))].to_dense()),
        "Gypi2": np.asarray(model.operations[Label(("Gypi2", 0))].to_dense()),
    }
    rho0 = np.asarray(model.preps[Label("rho0")].to_dense())
    povm = model.povms[Label("Mdefault")]
    effect0 = np.asarray(povm["0"].to_dense())
    effect1 = np.asarray(povm["1"].to_dense())
    crosscheck = []
    for gates in circuits:
        vec = rho0.copy()
        for name in gates:
            vec = superops[name] @ vec
        crosscheck.append({"0": float(effect0 @ vec), "1": float(effect1 @ vec)})
    crosscheck_runtime = time.perf_counter() - t0
    _write_probabilities(
        inputs["probabilities_file"] if mode == "probe" else inputs["control_probabilities_file"],
        "probabilities",
        circuits,
        probabilities,
    )
    if mode == "probe":
        _write_probabilities(inputs["crosscheck_file"], "superoperator", circuits, crosscheck)
    record = {
        "schema": "textlayout.pygsti-run.v1",
        "mode": mode,
        "engine": (
            "pyGSTi smq1Q_XY target-model probabilities + superoperator cross-check"
            if mode == "probe"
            else "pyGSTi smq1Q_XY target-model probabilities of the no-gates control"
        ),
        "pygsti_version": pygsti.__version__,
        "model": {
            "modelpack": "smq1Q_XY",
            "type": type(model).__name__,
            "operations": ["Gxpi2", "Gypi2"],
            "preparation": "rho0",
            "povm": "Mdefault",
        },
        "truth": {
            "circuits": inputs["circuits"],
            "modelpack": "smq1Q_XY",
        },
        "probabilities": _sha_record(
            inputs["probabilities_file"]
            if mode == "probe"
            else inputs["control_probabilities_file"]
        ),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "model_runtime_seconds": model_runtime,
            "probabilities_runtime_seconds": probabilities_runtime,
            "crosscheck_runtime_seconds": crosscheck_runtime,
        },
        "gates": {"max_abs_probability_error": float(inputs["gate_max_abs_probability_error"])},
    }
    if mode == "probe":
        record["crosscheck"] = _sha_record(inputs["crosscheck_file"])
        record["results"]["runtime_seconds"] = time.perf_counter() - started
        print(
            f"pygsti probe: smq1Q_XY ladder {len(circuits)} circuits, "
            f"probabilities {probabilities_runtime:.4f}s"
        )
    else:
        record["crosscheck"] = "not_run"
        print(
            f"pygsti control (no gates): {len(circuits)} empty circuits, "
            f"probabilities {probabilities_runtime:.4f}s"
        )
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
