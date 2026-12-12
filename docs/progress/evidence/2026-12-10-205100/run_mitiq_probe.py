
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


def _write_values(filename, mode, circuit, values, noise_p, scale_factors):
    payload = {
        "schema": "textlayout.mitiq-zne.v1",
        "mode": mode,
        "circuit": list(circuit),
        "values": values,
        "noise_p": noise_p,
        "scale_factors": list(scale_factors),
    }
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    return payload


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-identity"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import numpy as np
    import cirq
    import mitiq
    from mitiq import zne

    z_matrix = np.array([[1.0, 0.0], [0.0, -1.0]])
    qubit = cirq.LineQubit.range(1)[0]
    gate = cirq.X(qubit) if mode == "probe" else cirq.I(qubit)
    circuit = cirq.Circuit(gate)
    circuit_gates = inputs["circuit_gates"] if mode == "probe" else inputs["control_gates"]

    def make_executor(noise_p):
        def executor(circ):
            if noise_p is None:
                sim = cirq.DensityMatrixSimulator()
            else:
                sim = cirq.DensityMatrixSimulator(
                    noise=cirq.ConstantQubitNoiseModel(cirq.depolarize(noise_p))
                )
            rho = sim.simulate(circ).final_density_matrix
            return float(np.real(np.trace(rho @ z_matrix)))

        return executor

    noise_p = inputs["noise_p"]
    scale_factors = inputs["scale_factors"]
    noiseless = make_executor(None)
    noisy = make_executor(noise_p)
    t0 = time.perf_counter()
    unmitigated_noiseless = noiseless(circuit)
    richardson_noiseless = float(
        zne.execute_with_zne(
            circuit,
            noiseless,
            factory=zne.RichardsonFactory(list(scale_factors)),
            scale_noise=zne.scaling.fold_all,
        )
    )
    linear_noiseless = float(
        zne.execute_with_zne(
            circuit,
            noiseless,
            factory=zne.LinearFactory(list(scale_factors)),
            scale_noise=zne.scaling.fold_all,
        )
    )
    zne_runtime = time.perf_counter() - t0
    values = {
        "unmitigated_noiseless": unmitigated_noiseless,
        "richardson_noiseless": richardson_noiseless,
        "linear_noiseless": linear_noiseless,
    }
    if mode == "probe":
        t0 = time.perf_counter()
        unmitigated_noisy = noisy(circuit)
        linear_noisy = float(
            zne.execute_with_zne(
                circuit,
                noisy,
                factory=zne.LinearFactory(list(scale_factors)),
                scale_noise=zne.scaling.fold_all,
            )
        )
        richardson_noisy = float(
            zne.execute_with_zne(
                circuit,
                noisy,
                factory=zne.RichardsonFactory(list(scale_factors)),
                scale_noise=zne.scaling.fold_all,
            )
        )
        noisy_runtime = time.perf_counter() - t0
        values.update(
            {
                "unmitigated_noisy": unmitigated_noisy,
                "linear_noisy": linear_noisy,
                "richardson_noisy": richardson_noisy,
            }
        )
    else:
        noisy_runtime = 0.0
    _write_values(
        inputs["values_file"] if mode == "probe" else inputs["control_values_file"],
        mode,
        circuit_gates,
        values,
        noise_p,
        scale_factors,
    )
    record = {
        "schema": "textlayout.mitiq-run.v1",
        "mode": mode,
        "engine": (
            "Mitiq ZNE (Richardson primary, Linear cross-check, fold_all) of <Z> for one X gate"
            if mode == "probe"
            else "Mitiq ZNE of <Z> for the identity-gate control"
        ),
        "mitiq_version": mitiq.__version__,
        "circuit": {
            "gates": circuit_gates,
            "ideal_z": inputs["ideal_z"] if mode == "probe" else inputs["control_z"],
        },
        "truth": {
            "circuit_gates": inputs["circuit_gates"],
            "control_gates": inputs["control_gates"],
            "ideal_z": inputs["ideal_z"],
            "control_z": inputs["control_z"],
            "noise_p": noise_p,
            "scale_factors": list(scale_factors),
        },
        "values": _sha_record(
            inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
        ),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "zne_runtime_seconds": zne_runtime,
            "noisy_runtime_seconds": noisy_runtime,
        },
        "gates": {"max_abs_z_error": float(inputs["gate_max_abs_z_error"])},
    }
    if mode == "probe":
        record["results"]["runtime_seconds"] = time.perf_counter() - started
        print(
            f"mitiq probe: ZNE <Z> X gate, Richardson {richardson_noiseless:.15f}, "
            f"Linear {linear_noiseless:.15f}, noisy Linear {linear_noisy:.15f}"
        )
    else:
        print(
            f"mitiq control (identity): <Z> Richardson {richardson_noiseless:.15f}, "
            f"Linear {linear_noiseless:.15f}"
        )
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
