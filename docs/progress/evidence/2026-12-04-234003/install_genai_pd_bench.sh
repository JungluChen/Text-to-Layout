#!/bin/bash
# Install the Generative AI for Physical Design Benchmark dataset + its
# offline judge reader into an isolated prefix.
#
# Prefix: $HOME/.cache/textlayout-generative-ai-physical-design-benchmark
# (never a system path, never a global install).
# Resumable: every stage writes a .done-<stage> marker and skips when
# present (a VM/runtime restart can SIGTERM a long run, cf. #052/#065).
# Never edit this file while it is running (bash read offset).
# Logs to $PREFIX/install.log (tee). Exit codes are checked directly;
# do NOT pipe a stage through tail (that masks failures).
# Usage: bash install_genai_pd_bench.sh [stage]
#   stage: all|prereqs|fetch|dataset|venv|launcher|verify
#
# What is installed, and what is NOT:
#   - The upstream benchmark dataset (25 tasks, reference GDS/PNG,
#     5 runs x 5 LLMs of committed results, judge/test CSVs) from the
#     pinned commit tarball, extracted read-only to $PREFIX/dataset.
#   - An isolated Python 3.11.11 (python-build-standalone) + venv with
#     ONLY the offline-judge subset of upstream requirements.txt:
#     gdspy==1.6.13, numpy==2.0.0, PyYAML==6.0.1.
#   - NOT installed: litellm / openai / ibm-watsonx-ai / python-dotenv.
#     The generation side of the benchmark needs paid LLM API keys
#     (OPENAI_API_KEY, ANTHROPIC_API_KEY, WATSONX_*) and is out of
#     scope; the adapter judges already-committed results offline.
#   - No upstream .py file is executed at any stage. The verify stage
#     only re-reads a reference GDS with gdspy (our own -c snippet).
#   - The launcher bin/genai-pd-bench-smoke is our own script (dataset
#     presence + gdspy import check); it is the doctor probe target.
#
# Pins (see docs/integrations/generative-ai-physical-design-benchmark.md):
#   upstream  main 01e3aa194ec190fddf838010cdce81313dc7b8fb (2024-10-05)
#   py311     cpython-3.11.11+20241219 (astral-sh/python-build-standalone)
#   gdspy     1.6.13, numpy 2.0.0, PyYAML 6.0.1 (upstream requirements.txt)
set -euo pipefail

PREFIX="${TEXTLAYOUT_GENAI_PD_BENCH_PREFIX:-$HOME/.cache/textlayout-generative-ai-physical-design-benchmark}"
SRC="$PREFIX/src"
STAGE="${1:-all}"
export TMPDIR="$HOME/workspace/tmp"
mkdir -p "$TMPDIR" "$PREFIX" "$SRC"
LOG="$PREFIX/install.log"
exec > >(tee -a "$LOG") 2>&1
echo "=== install_genai_pd_bench.sh stage=$STAGE $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
echo "PREFIX=$PREFIX"

UPSTREAM_COMMIT="01e3aa194ec190fddf838010cdce81313dc7b8fb"
UPSTREAM_TARBALL_URL="https://codeload.github.com/wenboown/generative-ai-for-semiconductor-physical-design/tar.gz/${UPSTREAM_COMMIT}"
UPSTREAM_TARBALL_SHA256="5bad185e2ec4f5ae385d7d7713bbddebffd19a52b8ef12c6ffb45027f8e51f84"
UPSTREAM_TARBALL_BYTES=34137686

PY311_TARBALL_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20241219/cpython-3.11.11+20241219-x86_64-unknown-linux-gnu-install_only.tar.gz"
PY311_TARBALL_SHA256="579aa5409eb2d10df075baa9b4d53fef52a6e3f8b991907a54a25525f1f1151c"
PY311_TARBALL_BYTES=29967957

stage_prereqs() {
    [ -f "$PREFIX/.done-prereqs" ] && { echo "prereqs: done, skip"; return 0; }
    for tool in curl tar sha256sum; do
        command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 1; }
    done
    touch "$PREFIX/.done-prereqs"
    echo "prereqs: done"
}

fetch_one() {
    local url="$1" sha="$2" bytes="$3" dest="$4"
    if [ -f "$dest" ]; then
        if echo "$sha  $dest" | sha256sum -c - >/dev/null 2>&1 && [ "$(stat -c %s "$dest")" = "$bytes" ]; then
            echo "fetch: $dest already present and verified, skip"
            return 0
        fi
        echo "fetch: $dest present but failed verification, re-downloading"
        rm -f "$dest"
    fi
    curl -L -C - -o "$dest" "$url"
    echo "$sha  $dest" | sha256sum -c -
    [ "$(stat -c %s "$dest")" = "$bytes" ] || { echo "byte size mismatch for $dest" >&2; exit 1; }
}

stage_fetch() {
    [ -f "$PREFIX/.done-fetch" ] && { echo "fetch: done, skip"; return 0; }
    fetch_one "$UPSTREAM_TARBALL_URL" "$UPSTREAM_TARBALL_SHA256" "$UPSTREAM_TARBALL_BYTES" "$SRC/upstream.tar.gz"
    fetch_one "$PY311_TARBALL_URL" "$PY311_TARBALL_SHA256" "$PY311_TARBALL_BYTES" "$SRC/cpython-3.11.11-standalone.tar.gz"
    touch "$PREFIX/.done-fetch"
    echo "fetch: done"
}

stage_dataset() {
    [ -f "$PREFIX/.done-dataset" ] && { echo "dataset: done, skip"; return 0; }
    if [ ! -f "$PREFIX/dataset/examples.yaml" ]; then
        rm -rf "$PREFIX/dataset"
        mkdir -p "$PREFIX/dataset"
        tar xzf "$SRC/upstream.tar.gz" -C "$PREFIX/dataset" --strip-components=1
    fi
    ls "$PREFIX/dataset/examples.yaml" "$PREFIX/dataset/example_questions.yaml" \
       "$PREFIX/dataset/plots/test_result.csv" "$PREFIX/dataset/plots/judge_result.csv" \
       "$PREFIX/dataset/error_report.txt" "$PREFIX/dataset/examples_gds/Square.gds"
    find "$PREFIX/dataset/examples_gds" -name "*.gds" | wc -l
    touch "$PREFIX/.done-dataset"
    echo "dataset: done"
}

stage_venv() {
    [ -f "$PREFIX/.done-venv" ] && { echo "venv: done, skip"; return 0; }
    if [ ! -x "$PREFIX/py311/bin/python3" ]; then
        rm -rf "$PREFIX/py311"
        mkdir -p "$PREFIX/py311"
        tar xzf "$SRC/cpython-3.11.11-standalone.tar.gz" -C "$PREFIX/py311" --strip-components=1
    fi
    "$PREFIX/py311/bin/python3" --version
    if [ ! -x "$PREFIX/venv/bin/python" ]; then
        "$PREFIX/py311/bin/python3" -m venv "$PREFIX/venv"
    fi
    "$PREFIX/venv/bin/python" -m pip install --upgrade pip
    "$PREFIX/venv/bin/python" -m pip install "gdspy==1.6.13" "numpy==2.0.0" "PyYAML==6.0.1"
    "$PREFIX/venv/bin/python" -m pip freeze > "$PREFIX/pip-freeze.txt"
    cat "$PREFIX/pip-freeze.txt"
    touch "$PREFIX/.done-venv"
    echo "venv: done"
}

stage_launcher() {
    [ -f "$PREFIX/.done-launcher" ] && { echo "launcher: done, skip"; return 0; }
    mkdir -p "$PREFIX/bin"
    cat > "$PREFIX/bin/genai-pd-bench-smoke" <<EOF
#!$PREFIX/venv/bin/python
"""Probe launcher for the Generative AI for Physical Design Benchmark.

Verifies the isolated install without executing any upstream code:
the pinned dataset directory is present and gdspy (the offline GDS
reader) imports. Prints a JSON summary; exit 0 means FOUND.
"""
import json
import sys
from pathlib import Path

PREFIX = Path("$PREFIX")
DATASET = PREFIX / "dataset"
COMMIT = "$UPSTREAM_COMMIT"


def main() -> int:
    if not (DATASET / "examples.yaml").is_file():
        print("dataset examples.yaml missing", file=sys.stderr)
        return 1
    square = DATASET / "examples_gds" / "Square.gds"
    if not square.is_file():
        print("dataset examples_gds/Square.gds missing", file=sys.stderr)
        return 1
    try:
        import gdspy
    except ImportError as exc:
        print(f"gdspy import failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "tool": "generative-ai-physical-design-benchmark",
        "dataset_commit": COMMIT,
        "dataset": str(DATASET),
        "gdspy": gdspy.__version__,
        "reference_tasks": 25,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
EOF
    chmod +x "$PREFIX/bin/genai-pd-bench-smoke"
    touch "$PREFIX/.done-launcher"
    echo "launcher: done"
}

stage_verify() {
    [ -f "$PREFIX/.done-verify" ] && { echo "verify: done, skip"; return 0; }
    "$PREFIX/bin/genai-pd-bench-smoke" | tee "$PREFIX/verify-smoke.json"
    "$PREFIX/venv/bin/python" -c "
import gdspy
lib = gdspy.GdsLibrary()
lib.read_gds('$PREFIX/dataset/examples_gds/Square.gds')
cell = lib.top_level()[0]
print('top_cell', cell.name)
print('bbox_um', cell.get_bounding_box())
print('polygons', sum(len(v) for v in cell.get_polygons(by_spec=True).values()))
" | tee "$PREFIX/verify-square.txt"
    touch "$PREFIX/.done-verify"
    echo "verify: done"
}

case "$STAGE" in
    all)      stage_prereqs; stage_fetch; stage_dataset; stage_venv; stage_launcher; stage_verify ;;
    prereqs)  stage_prereqs ;;
    fetch)    stage_fetch ;;
    dataset)  stage_dataset ;;
    venv)     stage_venv ;;
    launcher) stage_launcher ;;
    verify)   stage_verify ;;
    *) echo "unknown stage: $STAGE" >&2; exit 2 ;;
esac
echo "=== stage $STAGE finished $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
