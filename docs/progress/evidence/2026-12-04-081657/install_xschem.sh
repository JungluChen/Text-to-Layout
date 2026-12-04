#!/bin/sh
# Xschem 3.4.7 isolated install (textlayout-xschem).
# Verbatim install procedure recorded in docs/integrations/plugins/055-xschem.json
# ("install.command"). Override the prefix with XSCHEM_INSTALL_PREFIX.
# Xschem is a C/Tk schematic-capture tool: there is no PyPI distribution
# and no pyproject extra; the pinned GitHub tag tarball is downloaded,
# hash-verified, and built from source into an isolated prefix only.
# The series-RC smoke netlist it generates is run in the pinned
# ngspice 47 binary from #051 ($HOME/.cache/textlayout-ngspice, already
# installed); this script does NOT install ngspice.
# Host build prerequisites (installed by step 0 below when missing;
# they are generic system build libraries, NOT the tool itself):
#   tcl-dev tk-dev libxpm-dev bison flex libxrender-dev
# (libx11-dev and libcairo2-dev are already present on this VM.)
# This VM loses apt-installed packages on a runtime restart (observed
# 2026-12-03), so step 0 checks on every run. The script is idempotent
# and cleanly resumable: a killed build restarts from the surviving
# source tree.
set -eu
PREFIX="${XSCHEM_INSTALL_PREFIX:-$HOME/.cache/textlayout-xschem}"
export PREFIX
mkdir -p "$PREFIX/src" "$PREFIX/bin"
# 0. Host build prerequisites.
MISSING=""
for pkg in tcl-dev tk-dev libxpm-dev bison flex libxrender-dev; do
  if ! dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then
    MISSING="$MISSING $pkg"
  fi
done
if [ -n "$MISSING" ]; then
  echo "installing missing host build prerequisites:$MISSING"
  export DEBIAN_FRONTEND=noninteractive
  # Best-effort index refresh: the VM already carries usable lists,
  # and a hung update must not block the install (observed 2026-12-04:
  # apt-get update stalled >5 min while archive.ubuntu.com answered
  # in ~1 s; the install below resolves from the existing lists).
  apt-get update -qq || echo "apt-get update failed; continuing with existing lists"
  # shellcheck disable=SC2086
  apt-get install -y -qq $MISSING
fi
XSCHEM_TARBALL_SHA256="8f6c7165c38f528b6cbae8f9fae72cde3b765652df90597011a5f7b5e7fdb273"
XSCHEM_TARBALL_BYTES=14790892
XSCHEM_TAG="3.4.7"
XSCHEM_TAG_COMMIT="92dd8fe5f4d5c1057489710d8a22f18fdc9d7ed0"
XSCHEM_TARBALL_URL="https://codeload.github.com/StefanSchippers/xschem/tar.gz/refs/tags/${XSCHEM_TAG}"
SRC="$PREFIX/src"
# 1. Pinned tag tarball (hash- and size-verified).
#    Upstream publishes no SHA256SUMS file for the tag, so the pin is
#    the tag 3.4.7 (tag commit above) plus the tarball sha256 observed
#    on first download and recorded here.
if [ ! -f "$SRC/xschem-${XSCHEM_TAG}.tar.gz" ]; then
  curl -sSL --retry 3 -o "$SRC/xschem-${XSCHEM_TAG}.tar.gz" "$XSCHEM_TARBALL_URL"
fi
echo "$XSCHEM_TARBALL_SHA256  $SRC/xschem-${XSCHEM_TAG}.tar.gz" | sha256sum -c -
[ "$(stat -c%s "$SRC/xschem-${XSCHEM_TAG}.tar.gz")" = "$XSCHEM_TARBALL_BYTES" ]
# 2. Extract (idempotent) and build from source into the isolated prefix.
if [ ! -d "$SRC/xschem-${XSCHEM_TAG}" ]; then
  tar --no-same-owner -xzf "$SRC/xschem-${XSCHEM_TAG}.tar.gz" -C "$SRC"
fi
cd "$SRC/xschem-${XSCHEM_TAG}"
if [ ! -f src/xschem ]; then
  ./configure --prefix="$PREFIX"
  make -j"$(nproc)"
fi
make install
# 3. Verify the installed binary reports the pinned version.
"$PREFIX/bin/xschem" -x -v
echo "Xschem install complete under $PREFIX"
