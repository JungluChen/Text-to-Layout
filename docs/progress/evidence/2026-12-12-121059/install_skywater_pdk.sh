#!/bin/bash
# Install the pinned SkyWater SKY130 PDK data slice into an isolated prefix.
# Prefix: $HOME/.cache/textlayout-skywater-pdk (never a system path).
# Downloads the pinned superproject + sky130_fd_sc_hd library tarballs,
# sha256-verifies both, extracts only the probe slice (LICENSE, README,
# tech LEF, 4 cells' LEF + tt Liberty JSON); the full tarballs are kept
# under $PREFIX/src. No upstream code is executed. No apt, no pip.
# Usage: bash install_skywater_pdk.sh [all|prereqs|fetch|extract|launcher|verify]
set -euo pipefail
PREFIX="${TEXTLAYOUT_SKYWATER_PDK_PREFIX:-$HOME/.cache/textlayout-skywater-pdk}"
SRC="$PREFIX/src"
STAGE="${1:-all}"
export TMPDIR="${TMPDIR:-$HOME/workspace/.tmp}"
mkdir -p "$TMPDIR" "$PREFIX" "$SRC"
LOG="$PREFIX/install.log"
exec > >(tee -a "$LOG") 2>&1
echo "=== install_skywater_pdk.sh stage=$STAGE $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
echo "PREFIX=$PREFIX"
SUPER_COMMIT="7198cf647113f56041e02abf3eb623692820c5e1"
SUPER_URL="https://codeload.github.com/google/skywater-pdk/tar.gz/${SUPER_COMMIT}"
SUPER_SHA256="82fa372bd6a526821e8f031ddcd04eee24b68e7efc011d01dac4e91828389270"
SUPER_BYTES=2462950
LIB_COMMIT="ac7fb61f06e6470b94e8afdf7c25268f62fbd7b1"
LIB_URL="https://codeload.github.com/google/skywater-pdk-libs-sky130_fd_sc_hd/tar.gz/${LIB_COMMIT}"
LIB_SHA256="c613384ff89ea065c0d91e31db223471d7d70e546f6972c3b96f2abb8e7a8faf"
LIB_BYTES=81763296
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
    fetch_one "$LIB_URL" "$LIB_SHA256" "$LIB_BYTES" "$SRC/sc_hd.tar.gz"
    touch "$PREFIX/.done-fetch"; echo "fetch: done"
}
stage_extract() {
    [ -f "$PREFIX/.done-extract" ] && { echo "extract: done, skip"; return 0; }
    rm -rf "$PREFIX/pdk" "$PREFIX/superproject"
    mkdir -p "$PREFIX/pdk" "$PREFIX/superproject"
    tar xzf "$SRC/super.tar.gz" -C "$PREFIX/superproject" --strip-components=1 \
        "skywater-pdk-${SUPER_COMMIT}/LICENSE" "skywater-pdk-${SUPER_COMMIT}/README.rst" \
        "skywater-pdk-${SUPER_COMMIT}/.gitmodules" "skywater-pdk-${SUPER_COMMIT}/AUTHORS"
    tar xzf "$SRC/sc_hd.tar.gz" -C "$PREFIX/pdk" --strip-components=1 --wildcards \
        "skywater-pdk-libs-sky130_fd_sc_hd-${LIB_COMMIT}/LICENSE" \
        "skywater-pdk-libs-sky130_fd_sc_hd-${LIB_COMMIT}/README.rst" '*/tech/*' \
        '*/cells/inv/sky130_fd_sc_hd__inv_1.lef' \
        '*/cells/inv/sky130_fd_sc_hd__inv_1__tt_025C_1v80.lib.json' \
        '*/cells/nand2/sky130_fd_sc_hd__nand2_1.lef' \
        '*/cells/nand2/sky130_fd_sc_hd__nand2_1__tt_025C_1v80.lib.json' \
        '*/cells/and2/sky130_fd_sc_hd__and2_1.lef' \
        '*/cells/and2/sky130_fd_sc_hd__and2_1__tt_025C_1v80.lib.json' \
        '*/cells/dfxtp/sky130_fd_sc_hd__dfxtp_1.lef' \
        '*/cells/dfxtp/sky130_fd_sc_hd__dfxtp_1__tt_025C_1v80.lib.json'
    find "$PREFIX/pdk" "$PREFIX/superproject" -type f | sort
    touch "$PREFIX/.done-extract"; echo "extract: done"
}
stage_launcher() {
    [ -f "$PREFIX/.done-launcher" ] && { echo "launcher: done, skip"; return 0; }
    mkdir -p "$PREFIX/bin"
    cat > "$PREFIX/bin/skywater-pdk-smoke" <<EOF
#!/usr/bin/env python3
"""Probe launcher for the SkyWater SKY130 PDK data slice.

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
    "tech/sky130_fd_sc_hd.tlef": "c8351e320a3d89640a1aae4cc0991d41646553362007fb45f40d3882d3b1688f",
    "cells/inv/sky130_fd_sc_hd__inv_1.lef": "271694f8d1223b72fd14af21c5666b28649c39083d60e9525b208a7fa3cef5ea",
    "cells/inv/sky130_fd_sc_hd__inv_1__tt_025C_1v80.lib.json": "2ebd0770e6de56dd67ce2c46c3d242be923778492c2ab814dfd3741445f8f86d",
    "cells/nand2/sky130_fd_sc_hd__nand2_1.lef": "f3b99f7946a7e667aa21041a989c0c7b46dfa25596f80b9cea56edfb60363e0e",
    "cells/nand2/sky130_fd_sc_hd__nand2_1__tt_025C_1v80.lib.json": "711e6d445b53abceb2cf126022d6cc4892fc670cb49bbf3ee1bd9319b18dd632",
    "cells/and2/sky130_fd_sc_hd__and2_1.lef": "4f82ff0260110fd38c0b5b0647a363cfcb38b564935360b5b670a5079a909847",
    "cells/and2/sky130_fd_sc_hd__and2_1__tt_025C_1v80.lib.json": "1d05a8f751e2fb1030ac056989936f1c4b1e73c4cd7e43060433e64383773e03",
    "cells/dfxtp/sky130_fd_sc_hd__dfxtp_1.lef": "fc7b01be5e30691de4455f55cec6bb5cd7d954af0be4553198580b74c17db529",
    "cells/dfxtp/sky130_fd_sc_hd__dfxtp_1__tt_025C_1v80.lib.json": "6f7793786ce917e03b70c2420e6ca202f42a361f9d453739f71fba44832e1b7f",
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
        "tool": "skywater-pdk",
        "upstream_commit": "$SUPER_COMMIT",
        "library_commit": "$LIB_COMMIT",
        "library": "sky130_fd_sc_hd",
        "pdk": str(PDK),
        "verified_files": len(EXPECTED),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
EOF
    chmod +x "$PREFIX/bin/skywater-pdk-smoke"
    touch "$PREFIX/.done-launcher"; echo "launcher: done"
}
stage_verify() {
    [ -f "$PREFIX/.done-verify" ] && { echo "verify: done, skip"; return 0; }
    "$PREFIX/bin/skywater-pdk-smoke" | tee "$PREFIX/verify-smoke.json"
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
