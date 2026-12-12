
import hashlib
import json
import os
import sys
import time

os.environ.setdefault("DGLBACKEND", "pytorch")

CONTROL_MODE = "control-no-self-loops"
VALUES_SCHEMA = "textlayout.dgl-values.v1"
RUN_SCHEMA = "textlayout.dgl-run.v1"
ENGINE = "DGL GraphConv one layer (fixed weights, CPU float64)"
VERSION_FIELD = "dgl_version"
PRIMARY_KEY = "out00"


def compute_values(inputs, mode):
    import dgl
    import torch
    from dgl.nn import GraphConv

    truth = inputs["truth"]
    features = torch.tensor(truth["features"], dtype=torch.float64)
    edges = truth["edges"]
    graph = dgl.graph(
        (
            torch.tensor([int(e[0]) for e in edges], dtype=torch.long),
            torch.tensor([int(e[1]) for e in edges], dtype=torch.long),
        ),
        num_nodes=len(truth["features"]),
    )
    if mode == "probe":
        graph = dgl.add_self_loop(graph)
    conv = GraphConv(2, 2, bias=True, norm="both", allow_zero_in_degree=True).double()
    weight = truth["weight"]
    with torch.no_grad():
        # GraphConv weight is (in_features, out_features); the truth
        # matrix is (out_features, in_features), so transpose it.
        conv.weight.copy_(
            torch.tensor(
                [[weight[j][i] for j in range(2)] for i in range(2)],
                dtype=torch.float64,
            )
        )
        conv.bias.copy_(torch.tensor(truth["bias"], dtype=torch.float64))
        output = conv(graph, features)
    values = {}
    for i, row in enumerate(output.tolist()):
        for j, value in enumerate(row):
            values[f"out{i}{j}"] = float(value)
    return values, dgl.__version__, torch.__version__


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", CONTROL_MODE):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    values, version, torch_version = compute_values(inputs, mode)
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
        "torch_version": torch_version,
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
