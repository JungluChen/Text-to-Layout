
import hashlib
import json
import os
import sys
import time

CONTROL_MODE = "control-shifted-point"
VALUES_SCHEMA = "textlayout.jax-values.v1"
RUN_SCHEMA = "textlayout.jax-run.v1"
ENGINE = "JAX value_and_grad/jacfwd/vmap/jit of a fixed analytic field (CPU, float64)"
VERSION_FIELD = "jax_version"
PRIMARY_KEY = "value"


def compute_values(inputs, mode):
    import jax
    import jax.numpy as jnp

    jax.config.update("jax_enable_x64", True)
    jax.config.update("jax_platform_name", "cpu")
    if jax.default_backend() != "cpu":
        raise RuntimeError(f"JAX probe requires CPU backend, got {jax.default_backend()}")
    truth = inputs["truth"]
    a = jnp.array(truth["coeffs_a"], dtype=jnp.float64)
    c = jnp.array(truth["coeffs_c"], dtype=jnp.float64)
    b = float(truth["coeff_b"])
    point = truth["point"] if mode == "probe" else truth["control_point"]
    x = jnp.array(point, dtype=jnp.float64)

    def field(v):
        return jnp.sum(a * v**2) + b * jnp.sin(jnp.dot(c, v))

    def residuals(v):
        return jnp.array([v[0] ** 2 - v[1], jnp.sin(v[1]) + v[2] ** 2, v[0] * v[2] - 1.0])

    value, grad = jax.value_and_grad(field)(x)
    jac = jax.jacfwd(residuals)(x)
    batch = jnp.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], point], dtype=jnp.float64)
    vmapped = jax.vmap(field)(batch)
    jitted = jax.jit(field)(x)
    values = {"value": float(value), "jit_value": float(jitted)}
    for i in range(3):
        values[f"grad{i}"] = float(grad[i])
    for i in range(3):
        for j in range(3):
            values[f"jac{i}{j}"] = float(jac[i, j])
    for i in range(3):
        values[f"vmap{i}"] = float(vmapped[i])
    return values, jax.__version__


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", CONTROL_MODE):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    values, version = compute_values(inputs, mode)
    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
    payload = {
        "schema": VALUES_SCHEMA,
        "mode": mode,
        "values": values,
    }
    with open(values_name, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    digest = hashlib.sha256()
    with open(values_name, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    record = {
        "schema": RUN_SCHEMA,
        "mode": mode,
        "engine": ENGINE,
        VERSION_FIELD: version,
        "truth": inputs["truth"],
        "values": {
            "file": values_name,
            "bytes": os.path.getsize(values_name),
            "sha256": digest.hexdigest(),
        },
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
        },
        "gates": {"max_abs_error": float(inputs["gate_max_abs_error"])},
    }
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    print(f"{ENGINE}: mode={mode} primary={values[PRIMARY_KEY]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
