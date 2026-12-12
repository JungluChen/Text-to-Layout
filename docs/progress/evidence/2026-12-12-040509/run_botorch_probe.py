
import hashlib
import json
import os
import sys
import time

CONTROL_MODE = "control-offset-targets"
VALUES_SCHEMA = "textlayout.botorch-values.v1"
RUN_SCHEMA = "textlayout.botorch-run.v1"
ENGINE = "BoTorch SingleTaskGP posterior + ExpectedImprovement (fixed hypers, CPU float64)"
VERSION_FIELD = "botorch_version"
PRIMARY_KEY = "mean1"


def compute_values(inputs, mode):
    import math

    import torch
    from botorch.acquisition import ExpectedImprovement
    from botorch.models import SingleTaskGP
    from gpytorch.kernels import RBFKernel, ScaleKernel
    from gpytorch.likelihoods import GaussianLikelihood
    from gpytorch.means import ConstantMean

    import botorch

    torch.set_default_dtype(torch.float64)
    truth = inputs["truth"]
    offset = 0.0 if mode == "probe" else float(truth["control_offset"])
    train_x = torch.tensor([[x] for x in truth["train_x"]], dtype=torch.float64)
    train_y = torch.tensor(
        [[math.sin(2.0 * math.pi * x) + offset] for x in truth["train_x"]],
        dtype=torch.float64,
    )
    likelihood = GaussianLikelihood(noise_constraint=None)
    likelihood.noise = torch.tensor(float(truth["noise"]), dtype=torch.float64)
    covar = ScaleKernel(RBFKernel(lengthscale_constraint=None))
    covar.outputscale = torch.tensor(float(truth["outputscale"]), dtype=torch.float64)
    covar.base_kernel.lengthscale = torch.tensor(
        float(truth["lengthscale"]), dtype=torch.float64
    )
    mean_module = ConstantMean()
    mean_module.constant = torch.tensor(float(truth["mean_constant"]), dtype=torch.float64)
    model = SingleTaskGP(
        train_x,
        train_y,
        likelihood=likelihood,
        covar_module=covar,
        mean_module=mean_module,
        input_transform=None,
        outcome_transform=None,
    )
    model.eval()
    test_x = torch.tensor([[x] for x in truth["test_x"]], dtype=torch.float64)
    best_f = float(train_y.max())
    with torch.no_grad():
        posterior = model.posterior(test_x)
        means = posterior.mean.squeeze(-1).tolist()
        variances = posterior.variance.squeeze(-1).tolist()
        ei = ExpectedImprovement(model, best_f=best_f)(test_x.unsqueeze(1)).tolist()
    values = {"best_f": best_f}
    for i in range(len(truth["test_x"])):
        values[f"mean{i}"] = float(means[i])
        values[f"var{i}"] = float(variances[i])
        values[f"ei{i}"] = float(ei[i])
    return values, botorch.__version__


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
