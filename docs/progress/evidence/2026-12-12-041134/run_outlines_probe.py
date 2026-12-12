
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

    from outlines.types import JsonSchema
    from outlines_core import Guide, Index, Vocabulary
    from outlines_core.json_schema import build_regex_from_schema

    schema = inputs["schema"]
    constraint = JsonSchema(schema)
    regex = build_regex_from_schema(json.dumps(schema))
    t0 = time.perf_counter()
    candidates = []
    for entry in inputs["candidates"]:
        candidates.append(
            {
                "name": entry["name"],
                "text": entry["text"],
                "outlines_matches": bool(constraint.matches(entry["text"])),
            }
        )
    match_runtime = time.perf_counter() - t0

    # Single-character vocabulary over printable ASCII; EOS id 0.
    chars = [chr(i) for i in range(32, 127)]
    vocabulary = Vocabulary(0, {char: [i + 1] for i, char in enumerate(chars)})
    index = Index(regex, vocabulary)

    def token_id(char):
        return chars.index(char) + 1

    def allowed_chars(guide):
        return sorted(chars[token - 1] for token in guide.get_tokens() if token > 0)

    t0 = time.perf_counter()
    guide = Guide(index)
    initial_state = int(index.get_initial_state())
    valid_text = inputs["valid_text"]
    valid_walk_ok = True
    for char in valid_text:
        if token_id(char) not in guide.get_tokens():
            valid_walk_ok = False
            break
        guide.advance(token_id(char))
    fsm = {
        "initial_state": initial_state,
        "final_states": sorted(int(state) for state in index.get_final_states()),
        "transitions_count": len(index.get_transitions()),
        "valid_text": valid_text,
        "valid_walk_ok": valid_walk_ok,
        "valid_finished": bool(guide.is_finished()),
        "valid_final_state": int(guide.get_state()),
        "allowed_after_valid": allowed_chars(guide),
    }
    control_guide = Guide(index)
    control_text = inputs["control_text"]
    blocked = None
    for position, char in enumerate(control_text):
        if token_id(char) not in control_guide.get_tokens():
            blocked = {
                "index": position,
                "char": char,
                "allowed_chars": allowed_chars(control_guide),
            }
            break
        control_guide.advance(token_id(char))
    fsm["control_text"] = control_text
    fsm["control_blocked"] = blocked
    fsm["control_finished"] = bool(control_guide.is_finished())
    fsm_runtime = time.perf_counter() - t0

    values = {
        "schema": "textlayout.outlines-constraint.v1",
        "mode": mode,
        "regex": regex,
        "candidates": candidates,
        "fsm": fsm,
    }
    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
    with open(values_name, "w", encoding="utf-8") as handle:
        json.dump(values, handle, indent=2)
        handle.write("\n")
    record = {
        "schema": "textlayout.outlines-run.v1",
        "mode": mode,
        "engine": (
            "Outlines JsonSchema constraint + outlines_core FSM guide "
            "over a layout-DSL fragment schema (no language model)"
        ),
        "outlines_version": importlib.metadata.version("outlines"),
        "outlines_core_version": importlib.metadata.version("outlines_core"),
        "truth": {
            "schema": schema,
            "valid_text": valid_text,
            "control_text": control_text,
            "mean_frequency_ghz": inputs["mean_frequency_ghz"],
        },
        "values": _sha_record(values_name),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "match_runtime_seconds": match_runtime,
            "fsm_runtime_seconds": fsm_runtime,
        },
    }
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    accepted = sum(1 for entry in candidates if entry["outlines_matches"])
    print(
        f"outlines {mode}: {accepted}/{len(candidates)} candidates accepted, "
        f"valid_finished={fsm['valid_finished']}, control_blocked={blocked}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
