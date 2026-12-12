#!/bin/bash
# Install the pinned GF180MCU PDK data slice into an isolated prefix.
# Prefix: $HOME/.cache/textlayout-gf180mcu-pdk (never a system path).
# Downloads the pinned superproject + sky130_fd_sc_hd library tarballs,
# sha256-verifies both, extracts only the probe slice (LICENSE, README,
# tech LEF, 4 cells' LEF + tt Liberty JSON); the full tarballs are kept
# under $PREFIX/src. No upstream code is executed. No apt, no pip.
# Usage: bash install_gf180mcu_pdk.sh [all|prereqs|fetch|extract|launcher|verify]
set -euo pipefail
PREFIX="${TEXTLAYOUT_GF180MCU_PDK_PREFIX:-$HOME/.cache/textlayout-gf180mcu-pdk}"
SRC="$PREFIX/src"
STAGE="${1:-all}"
export TMPDIR="${TMPDIR:-$HOME/workspace/.tmp}"
mkdir -p "$TMPDIR" "$PREFIX" "$SRC"
LOG="$PREFIX/install.log"
exec > >(tee -a "$LOG") 2>&1
echo "=== install_gf180mcu_pdk.sh stage=$STAGE $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
echo "PREFIX=$PREFIX"
SUPER_COMMIT="de3240d7529a6970437ac3344820aaae7839f215"
SUPER_URL="https://codeload.github.com/google/gf180mcu-pdk/tar.gz/${SUPER_COMMIT}"
SUPER_SHA256="e2501730175a16294af95a4a8882d7cc142a703f1da8e56110b69bcc46eea834"
SUPER_BYTES=33303486
LIB_COMMIT="43beb45e4d323a76239de436db2df6732e9a689b"
LIB_URL="https://codeload.github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_sc_mcu7t5v0/tar.gz/${LIB_COMMIT}"
LIB_SHA256="0a758dfbc4d27537ac5b81ec7eda3de2e14f4b6a0154b47386412542caae3741"
LIB_BYTES=130143548
stage_prereqs() {
    [ -f "$PREFIX/.done-prereqs" ] && { echo "prereqs: done, skip"; return 0; }
    for tool in curl tar sha256sum python3; do
        command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 1; }
    done
    touch "$PREFIX/.done-prereqs"; echo "prereqs: done"
}
fetch_one() {
    local url="$1" sha="$2" bytes="$3" dest="$4"
    if [ -f "$dest" ] && echo "$sha  $dest" | sha256sum -c - >/dev/null 2>&1 \
       && [ "$(stat -c %s "$dest")" = "$bytes" ]; then
        echo "fetch: $dest already present and verified, skip"; return 0
    fi
    rm -f "$dest"
    curl -L -o "$dest" "$url"
    echo "$sha  $dest" | sha256sum -c -
    [ "$(stat -c %s "$dest")" = "$bytes" ] || { echo "byte size mismatch for $dest" >&2; exit 1; }
}
stage_fetch() {
    [ -f "$PREFIX/.done-fetch" ] && { echo "fetch: done, skip"; return 0; }
    fetch_one "$SUPER_URL" "$SUPER_SHA256" "$SUPER_BYTES" "$SRC/super.tar.gz"
    fetch_one "$LIB_URL" "$LIB_SHA256" "$LIB_BYTES" "$SRC/sc_mcu7t.tar.gz"
    touch "$PREFIX/.done-fetch"; echo "fetch: done"
}
stage_extract() {
    [ -f "$PREFIX/.done-extract" ] && { echo "extract: done, skip"; return 0; }
    rm -rf "$PREFIX/pdk" "$PREFIX/superproject"
    mkdir -p "$PREFIX/pdk" "$PREFIX/superproject"
    tar xzf "$SRC/super.tar.gz" -C "$PREFIX/superproject" --strip-components=1 \
        "gf180mcu-pdk-${SUPER_COMMIT}/LICENSE" "gf180mcu-pdk-${SUPER_COMMIT}/README.rst" \
        "gf180mcu-pdk-${SUPER_COMMIT}/.gitmodules" "gf180mcu-pdk-${SUPER_COMMIT}/AUTHORS"
    tar xzf "$SRC/sc_mcu7t.tar.gz" -C "$PREFIX/pdk" --strip-components=1 --wildcards \
        "globalfoundries-pdk-libs-gf180mcu_fd_sc_mcu7t5v0-${LIB_COMMIT}/LICENSE" \
        "globalfoundries-pdk-libs-gf180mcu_fd_sc_mcu7t5v0-${LIB_COMMIT}/README.rst" \
        "globalfoundries-pdk-libs-gf180mcu_fd_sc_mcu7t5v0-${LIB_COMMIT}/AUTHORS" \
        '*/tech/gf180mcu_5LM_1TM_9K_7t_tech.lef' \
        '*/cells/inv/gf180mcu_fd_sc_mcu7t5v0__inv_1.lef' \
        '*/cells/inv/gf180mcu_fd_sc_mcu7t5v0__inv_1__tt_025C_5v00.lib.json' \
        '*/cells/nand2/gf180mcu_fd_sc_mcu7t5v0__nand2_1.lef' \
        '*/cells/nand2/gf180mcu_fd_sc_mcu7t5v0__nand2_1__tt_025C_5v00.lib.json' \
        '*/cells/and2/gf180mcu_fd_sc_mcu7t5v0__and2_1.lef' \
        '*/cells/and2/gf180mcu_fd_sc_mcu7t5v0__and2_1__tt_025C_5v00.lib.json' \
        '*/cells/dffq/gf180mcu_fd_sc_mcu7t5v0__dffq_1.lef' \
        '*/cells/dffq/gf180mcu_fd_sc_mcu7t5v0__dffq_1__tt_025C_5v00.lib.json'
    find "$PREFIX/pdk" "$PREFIX/superproject" -type f | sort
    touch "$PREFIX/.done-extract"; echo "extract: done"
}
stage_launcher() {
    [ -f "$PREFIX/.done-launcher" ] && { echo "launcher: done, skip"; return 0; }
    mkdir -p "$PREFIX/bin"
    cat > "$PREFIX/bin/gf180mcu-pdk-smoke" <<EOF
#!/usr/bin/env python3
"""Probe launcher for the GF180MCU PDK data slice.

Verifies the isolated install without executing any upstream code:
every probe file is present and hashes to its pinned sha256.
Prints a JSON summary; exit 0 means FOUND.
"""
import hashlib
import json
import sys
from pathlib import Path

PREFIX = Path("$PREFIX")
PDK = PREFIX / "pdk"
EXPECTED = {
    "tech/gf180mcu_5LM_1TM_9K_7t_tech.lef": "32cd69d62bafa86d3c749af26b96f87f87dc328a7513e7179aec484207a6b6b4",
    "cells/inv/gf180mcu_fd_sc_mcu7t5v0__inv_1.lef": "41a3e71f823e0a496f2b58ff48eeddf650d9982148d23654d75dc830a203a779",
    "cells/inv/gf180mcu_fd_sc_mcu7t5v0__inv_1__tt_025C_5v00.lib.json": "08f9c7928faf70aa6a6667cc9d804879ce97cdf585dca570a1d6d965dabf44f8",
    "cells/nand2/gf180mcu_fd_sc_mcu7t5v0__nand2_1.lef": "c2366c7e887ec35e7ce371c90ae1a6f29d4822ddc101c946419f5bb8b1708c5b",
    "cells/nand2/gf180mcu_fd_sc_mcu7t5v0__nand2_1__tt_025C_5v00.lib.json": "d45a5eb72c6a2a52b69abd50b3b2fe92a3a40b33d477852757a7330aa6088ac9",
    "cells/and2/gf180mcu_fd_sc_mcu7t5v0__and2_1.lef": "445688c61b9e1dcd5ab75f5c612ab108918e093123d76e42d33cc90ac52796ca",
    "cells/and2/gf180mcu_fd_sc_mcu7t5v0__and2_1__tt_025C_5v00.lib.json": "e11a6b4ed2cab45bee9e3b9e9fdab26ff1fac0e5a329d976ba8b69c074ed1dc8",
    "cells/dffq/gf180mcu_fd_sc_mcu7t5v0__dffq_1.lef": "a15e9ef105e9d2b3c65682bcb2f57343ef7c63adaac40487991b5cd2e9f893ec",
    "cells/dffq/gf180mcu_fd_sc_mcu7t5v0__dffq_1__tt_025C_5v00.lib.json": "b8da706a00d335df51aa5f0793013e83522c0c6371d264ecc470a4a903c902f5",
}


def main() -> int:
    for rel, sha in EXPECTED.items():
        path = PDK / rel
        if not path.is_file():
            print(f"missing {rel}", file=sys.stderr)
            return 1
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            print(f"sha256 mismatch {rel}", file=sys.stderr)
            return 1
    print(json.dumps({
        "tool": "gf180mcu-pdk",
        "upstream_commit": "$SUPER_COMMIT",
        "library_commit": "$LIB_COMMIT",
        "library": "gf180mcu_fd_sc_mcu7t5v0",
        "pdk": str(PDK),
        "verified_files": len(EXPECTED),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
EOF
    chmod +x "$PREFIX/bin/gf180mcu-pdk-smoke"
    touch "$PREFIX/.done-launcher"; echo "launcher: done"
}
stage_verify() {
    [ -f "$PREFIX/.done-verify" ] && { echo "verify: done, skip"; return 0; }
    "$PREFIX/bin/gf180mcu-pdk-smoke" | tee "$PREFIX/verify-smoke.json"
    grep -c "Apache License" "$PREFIX/pdk/LICENSE" "$PREFIX/superproject/LICENSE"
    touch "$PREFIX/.done-verify"; echo "verify: done"
}
case "$STAGE" in
    all)      stage_prereqs; stage_fetch; stage_extract; stage_launcher; stage_verify ;;
    prereqs)  stage_prereqs ;;
    fetch)    stage_fetch ;;
    extract)  stage_extract ;;
    launcher) stage_launcher ;;
    verify)   stage_verify ;;
    *) echo "unknown stage: $STAGE" >&2; exit 2 ;;
esac
echo "=== stage $STAGE finished $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
