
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


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-antenna"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import importlib.metadata

    import dspy
    from dspy.utils.dummies import DummyLM

    class LayoutExtraction(dspy.Signature):
        """Extract the component kind and frequency from a layout description."""

        description: str = dspy.InputField()
        component: str = dspy.OutputField()
        frequency_ghz: float = dspy.OutputField()

    answers = inputs["answers"] if mode == "probe" else inputs["control_answers"]
    dspy.configure(lm=DummyLM([dict(answer) for answer in answers]))
    program = dspy.Predict(LayoutExtraction)
    devset = [
        dspy.Example(
            description=case["description"],
            component=case["component"],
            frequency_ghz=case["frequency_ghz"],
        ).with_inputs("description")
        for case in inputs["cases"]
    ]

    def exact_match(example, prediction, trace=None):
        return float(
            prediction.component == example.component
            and float(prediction.frequency_ghz) == float(example.frequency_ghz)
        )

    t0 = time.perf_counter()
    evaluate = dspy.Evaluate(
        devset=devset, metric=exact_match, num_threads=1, display_progress=False
    )
    result = evaluate(program)
    evaluate_runtime = time.perf_counter() - t0
    predictions = []
    for case, (_example, prediction, score) in zip(inputs["cases"], result.results):
        predictions.append(
            {
                "name": case["name"],
                "description": case["description"],
                "component": str(prediction.component),
                "frequency_ghz": float(prediction.frequency_ghz),
                "frequency_type": type(prediction.frequency_ghz).__name__,
                "score": float(score),
            }
        )
    values = {
        "schema": "textlayout.dspy-predictions.v1",
        "mode": mode,
        "input_fields": list(LayoutExtraction.input_fields),
        "output_fields": list(LayoutExtraction.output_fields),
        "predictions": predictions,
        "evaluate_score": float(result.score),
    }
    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
    with open(values_name, "w", encoding="utf-8") as handle:
        json.dump(values, handle, indent=2)
        handle.write("\n")
    record = {
        "schema": "textlayout.dspy-run.v1",
        "mode": mode,
        "engine": (
            "DSPy Signature + Predict + Evaluate over DummyLM canned "
            "answers (no language model)"
        ),
        "dspy_version": importlib.metadata.version("dspy"),
        "truth": {
            "cases": inputs["cases"],
            "mean_frequency_ghz": inputs["mean_frequency_ghz"],
            "expected_score": inputs["expected_score"],
        },
        "values": _sha_record(values_name),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "evaluate_runtime_seconds": evaluate_runtime,
        },
    }
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    print(
        f"dspy {mode}: evaluate_score={float(result.score)}, "
        f"predictions={[(p['component'], p['frequency_ghz']) for p in predictions]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
