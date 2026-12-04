#!/usr/bin/env bash
# Install Netgen LVS (RTimothyEdwards/netgen) into an isolated prefix.
# Idempotent / resumable: re-running continues an interrupted install,
# and skips work whose sha256 already matches.
#
# Pinned source: version 1.5.334, source commit
# 676cca3747e60f730557f7037675ec7909770a9e (2026-11-24, "Claude Opus 5.5
# updated the built-in verilog parser to more correctly deal with bit
# bundles passed to an instance in a pin connection"), GPL (any version
# per the source headers; the shipped Copying file is the GPL v1 text --
# see docs/integrations/netgen.md). The tarball is fetched from the
# GitHub API tarball endpoint (the codeload endpoint returns 404
# through this VM's proxy) and sha256-verified before extraction. The
# build is a plain autoconf build (./configure --prefix=$PREFIX; make;
# make install) into $PREFIX only: no apt, no sudo, no system paths
# modified, no global install. The smoke test runs headless with
# `netgen -batch lvs ...` and needs no X server.
#
# Host prerequisites (checked by step 0; no installer is attempted):
# curl, sha256sum, tar, gcc, make, m4, tclsh, and the Tcl development
# files (tcl.h, tclConfig.sh). Work/downloads live under $HOME/.cache
# (NOT /tmp: this VM's /tmp is a 512 MB tmpfs and fills up).
set -euo pipefail

PREFIX="${NETGEN_PREFIX:-$HOME/.cache/textlayout-netgen}"
WORK="${NETGEN_WORK:-$HOME/.cache/textlayout-netgen-src}"
VERSION="1.5.334"
COMMIT="676cca3747e60f730557f7037675ec7909770a9e"
TARBALL="netgen-1.5.334.tar.gz"
TARBALL_URL="https://api.github.com/repos/RTimothyEdwards/netgen/tarball/${COMMIT}"
TARBALL_SHA256="4e10bfc983d3307cb08c54c4dbaab4d020da6b380dc92977501a14bfded53cae"
TARBALL_BYTES=596219
SRCDIR="RTimothyEdwards-netgen-676cca3"
JOBS="${NETGEN_JOBS:-2}"

# Step 0: host prerequisites (no apt, no sudo).
if [ "$(uname -m)" != "x86_64" ]; then
  echo "ERROR: this install is Linux x86_64 only (the build was verified on x86_64)" >&2
  exit 1
fi
for tool in curl sha256sum tar gcc make m4 tclsh; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "ERROR: host prerequisite '$tool' is missing (no installer is attempted)" >&2
    exit 1
  fi
done
for header in /usr/include/tcl8.6/tcl.h /usr/lib/x86_64-linux-gnu/tcl8.6/tclConfig.sh; do
  if [ ! -f "$header" ]; then
    echo "ERROR: host prerequisite '$header' is missing (install tcl-dev first)" >&2
    exit 1
  fi
done

mkdir -p "$WORK" "$PREFIX"
cd "$WORK"

download_verified() { # $1 = url, $2 = file, $3 = sha256
  if [ -f "$2" ]; then
    if echo "$3  $2" | sha256sum -c - >/dev/null 2>&1; then
      echo "have $2 (sha256 ok)"
      return 0
    fi
    echo "re-downloading $2 (sha256 mismatch on the cached copy)"
    rm -f "$2"
  fi
  echo "downloading $2"
  curl -fsSL -o "$2" "$1"
  echo "$3  $2" | sha256sum -c -
}

# The source tarball (596,219 bytes).
download_verified "$TARBALL_URL" "$TARBALL" "$TARBALL_SHA256"
if [ "$(stat -c %s "$TARBALL")" != "$TARBALL_BYTES" ]; then
  echo "ERROR: unexpected tarball size for $TARBALL" >&2
  exit 1
fi

# Extract once; a later run reuses the tree (and its build state).
if [ ! -d "$SRCDIR" ]; then
  echo "extracting $TARBALL"
  tar xzf "$TARBALL"
fi
cd "$SRCDIR"

# NOTE: the tree ships a stale checked-in Makefile, so configure must run
# unconditionally (a Makefile alone does not mean the tree is configured).
echo "configuring for prefix $PREFIX"
./configure --prefix="$PREFIX" > configure.log 2>&1 || { tail -40 configure.log; exit 1; }

echo "building (make -j$JOBS)"
make -j"$JOBS" > make.log 2>&1 || { tail -40 make.log; exit 1; }

echo "installing into $PREFIX"
make install > make-install.log 2>&1 || { tail -40 make-install.log; exit 1; }

BIN="$PREFIX/bin/netgen"
if [ ! -x "$BIN" ]; then
  echo "ERROR: $BIN is missing after install" >&2
  exit 1
fi
if [ ! -f "$PREFIX/lib/netgen/tcl/tclnetgen.so" ]; then
  echo "ERROR: $PREFIX/lib/netgen/tcl/tclnetgen.so is missing after install" >&2
  exit 1
fi
REPORTED="$("$BIN" -batch 2>&1 | sed -n 's/^Netgen \([0-9.]*\) compiled.*/\1/p')"
if [ "$REPORTED" != "$VERSION" ]; then
  echo "ERROR: unexpected version: '$REPORTED' (expected '$VERSION')" >&2
  exit 1
fi
printf '%s\n' "$VERSION" > "$PREFIX/.textlayout-netgen-version"
printf '%s\n' "$COMMIT" > "$PREFIX/.textlayout-netgen-commit"
echo "Netgen $VERSION installed to $PREFIX"
echo "binary: $BIN (wrapper $(stat -c %s "$BIN") bytes)"
echo "engine: $PREFIX/lib/netgen/tcl/tclnetgen.so ($(stat -c %s "$PREFIX/lib/netgen/tcl/tclnetgen.so") bytes)"
echo "stand-in: $PREFIX/lib/netgen/tcl/netgenexec ($(stat -c %s "$PREFIX/lib/netgen/tcl/netgenexec") bytes)"
sha256sum "$BIN" "$PREFIX/lib/netgen/tcl/netgenexec" "$PREFIX/lib/netgen/tcl/tclnetgen.so"
du -sh "$PREFIX"
