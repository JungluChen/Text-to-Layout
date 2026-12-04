#!/bin/bash
# Install BAG Framework 2.0 + gdspy into an isolated prefix.
#
# Prefix: $HOME/.cache/textlayout-bag-framework (never a system path,
# never a global install). Run as root for the apt step, or as the user
# when the host prerequisites are already present.
# Resumable: every stage writes a .done-<stage> marker and skips when
# present (a VM/runtime restart can SIGTERM a long run, cf. #052).
# Never edit this file while it is running (bash read offset).
# Logs to $PREFIX/install.log (tee). Exit codes are checked directly;
# do NOT pipe a stage through tail (that masks failures).
# Usage: bash install_bag_framework.sh [stage]
#   stage: all|prereqs|venv|launcher
#
# Stages:
#   0 prereqs   apt host prerequisites (python3.12-venv, curl,
#               ca-certificates) when missing.
#   1 venv      Python venv; setuptools 80.9.0 (BAG 2.0 imports
#               pkg_resources, removed from setuptools >= 81); the pinned
#               BAG_framework tarball downloaded with resumable curl +
#               sha256 and pip-installed; gdspy 1.6.13 (GDS export +
#               independent re-read). Verified with `import bag`.
#   2 launcher  $PREFIX/bin/bag-smoke probe launcher (venv python that
#               prints the installed bag version); this is the executable
#               the doctor probe looks for (BAG ships no CLI of its own).
#
# The install needs no Cadence tool, no OpenAccess database and no
# commercial PDK: the smoke case uses BAG's pure-Python GDS export path
# (TemplateDB gds_lay_file + gdspy) with BAG's own DummyTechInfo.
# The cybag_oa submodule (OpenAccess C++ bridge, no license file) is
# NOT fetched and NOT needed for the GDS path.
set -euo pipefail

PREFIX="${TEXTLAYOUT_BAG_FRAMEWORK_PREFIX:-$HOME/.cache/textlayout-bag-framework}"
SRC="$PREFIX/src"
VENV="$PREFIX/venv"
STAGE="${1:-all}"
export TMPDIR="$HOME/workspace/tmp"
mkdir -p "$TMPDIR" "$PREFIX" "$SRC"
LOG="$PREFIX/install.log"
exec > >(tee -a "$LOG") 2>&1
echo "=== install_bag_framework.sh stage=$STAGE $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
echo "PREFIX=$PREFIX"

BAG_COMMIT="daf4b0aaa72f056c7b3c90a402812a07dba9b4d7"
BAG_TARBALL_URL="https://codeload.github.com/ucb-art/BAG_framework/tar.gz/${BAG_COMMIT}"
BAG_TARBALL_SHA256="752228274e193dada586be05f1ebf6bf03dd69e66ca3be373025d34853cbe588"
BAG_TARBALL_BYTES=824847
SETUPTOOLS_VERSION="80.9.0"
GDSPY_VERSION="1.6.13"

stage_prereqs() {
    [ -f "$PREFIX/.done-prereqs" ] && { echo "prereqs: done, skip"; return 0; }
    export DEBIAN_FRONTEND=noninteractive
    missing=""
    for pkg in python3.12-venv curl ca-certificates; do
        dpkg -s "$pkg" >/dev/null 2>&1 || missing="$missing $pkg"
    done
    if [ -n "$missing" ]; then
        apt-get update -y || apt-get update -y
        # shellcheck disable=SC2086
        apt-get install -y --no-install-recommends $missing
    else
        echo "prereqs: all present, nothing to install"
    fi
    python3.12 --version
    touch "$PREFIX/.done-prereqs"
    echo "prereqs: done"
}

stage_venv() {
    [ -f "$PREFIX/.done-venv" ] && { echo "venv: done, skip"; return 0; }
    if [ ! -x "$VENV/bin/python" ]; then
        python3.12 -m venv "$VENV"
    fi
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/pip" install --quiet "setuptools==$SETUPTOOLS_VERSION"
    TARBALL="$SRC/bag-framework-${BAG_COMMIT}.tar.gz"
    curl -L -C - -o "$TARBALL" "$BAG_TARBALL_URL"
    echo "$BAG_TARBALL_SHA256  $TARBALL" | sha256sum -c -
    [ "$(stat -c %s "$TARBALL")" = "$BAG_TARBALL_BYTES" ] \
        || { echo "tarball byte size mismatch"; exit 1; }
    "$VENV/bin/pip" install --quiet "$TARBALL"
    "$VENV/bin/pip" install --quiet "gdspy==$GDSPY_VERSION"
    "$VENV/bin/python" -c "import importlib.metadata; assert importlib.metadata.version('bag') == '2.0'"
    "$VENV/bin/python" -c "import bag, gdspy; print('bag 2.0 + gdspy', gdspy.__version__, 'OK')"
    "$VENV/bin/pip" freeze | tee "$PREFIX/installed-versions.txt"
    touch "$PREFIX/.done-venv"
    echo "venv: done (bag 2.0 + gdspy $GDSPY_VERSION)"
}

stage_launcher() {
    [ -f "$PREFIX/.done-launcher" ] && { echo "launcher: done, skip"; return 0; }
    mkdir -p "$PREFIX/bin"
    cat > "$PREFIX/bin/bag-smoke" <<'EOF'
#!/bin/bash
# Probe launcher for the isolated BAG Framework install.
# Prints the installed bag version; never runs a workload.
PREFIX="$(cd "$(dirname "$0")/.." && pwd)"
exec "$PREFIX/venv/bin/python" -c "import importlib.metadata; print('bag', importlib.metadata.version('bag'))" "$@"
EOF
    chmod +x "$PREFIX/bin/bag-smoke"
    "$PREFIX/bin/bag-smoke" | grep -q "^bag 2.0" \
        || { echo "bag-smoke version check failed"; exit 1; }
    touch "$PREFIX/.done-launcher"
    echo "launcher: done"
}

case "$STAGE" in
    all)      stage_prereqs; stage_venv; stage_launcher ;;
    prereqs)  stage_prereqs ;;
    venv)     stage_venv ;;
    launcher) stage_launcher ;;
    *) echo "unknown stage: $STAGE" >&2; exit 2 ;;
esac
echo "=== stage $STAGE finished $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
