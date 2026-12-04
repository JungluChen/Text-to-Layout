#!/usr/bin/env bash
# Install Magic VLSI (RTimothyEdwards/magic, the Magic VLSI layout editor)
# into an isolated prefix. Idempotent / resumable: re-running continues an
# interrupted install, and skips work whose sha256 already matches.
#
# Pinned source: release 8.3.709 (2026-11-27), source commit
# 6ca126a72484ac58d1a7116fe5a32ce162b9a15c (2026-11-26, "Corrected an
# issue with Euclidean-measure DRC rules"), UC Berkeley permissive
# licence (the LICENSE file in the tree; GitHub reports NOASSERTION
# because the licence text carries no SPDX identifier -- see
# docs/integrations/magic.md). The tarball is fetched from the GitHub
# API tarball endpoint (the codeload endpoint returns 404 through this
# VM's proxy) and sha256-verified before extraction. The build is a
# plain autoconf build (./configure --prefix=$PREFIX
# --disable-magic-builddate; make; make install) into $PREFIX only: no
# apt, no sudo, no system paths modified, no global install.
# --disable-magic-builddate omits the build date from the binary, so
# two builds of the same commit produce identical binaries. The full
# X11/Tk/Cairo/OpenGL build is kept (all host libraries were already
# installed on this VM); the smoke test runs headless with
# `magic -dnull -noconsole` and needs no X server.
#
# Host prerequisites (checked by step 0; no installer is attempted):
# curl, sha256sum, tar, gcc, make, m4, flex, bison, tclsh, and the
# Tcl/Tk/X11/Cairo development files (tcl.h, tk.h, tclConfig.sh,
# tkConfig.sh). Work/downloads live under $HOME/.cache (NOT /tmp:
# this VM's /tmp is a 512 MB tmpfs and fills up).
set -euo pipefail

PREFIX="${MAGIC_PREFIX:-$HOME/.cache/textlayout-magic}"
WORK="${MAGIC_WORK:-$HOME/.cache/textlayout-magic-src}"
VERSION="8.3.709"
COMMIT="6ca126a72484ac58d1a7116fe5a32ce162b9a15c"
TARBALL="magic-8.3.709.tar.gz"
TARBALL_URL="https://api.github.com/repos/RTimothyEdwards/magic/tarball/8.3.709"
TARBALL_SHA256="f24fade6fbf3d1b479129f9a66a51a5716d2a9f9458e55475716efad6b050bdf"
TARBALL_BYTES=3969551
SRCDIR="RTimothyEdwards-magic-1e7f0b8"
JOBS="${MAGIC_JOBS:-2}"

# Step 0: host prerequisites (no apt, no sudo).
if [ "$(uname -m)" != "x86_64" ]; then
  echo "ERROR: this install is Linux x86_64 only (the build was verified on x86_64)" >&2
  exit 1
fi
for tool in curl sha256sum tar gcc make m4 flex bison tclsh; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "ERROR: host prerequisite '$tool' is missing (no installer is attempted)" >&2
    exit 1
  fi
done
for header in /usr/include/tcl8.6/tcl.h /usr/include/tcl8.6/tk.h \
    /usr/lib/x86_64-linux-gnu/tcl8.6/tclConfig.sh \
    /usr/lib/x86_64-linux-gnu/tk8.6/tkConfig.sh; do
  if [ ! -f "$header" ]; then
    echo "ERROR: host prerequisite '$header' is missing (install tcl-dev/tk-dev first)" >&2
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

# The source tarball (3,969,551 bytes).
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

# Configure for this prefix. A tree counts as configured only when
# both generated files exist and config.status records this prefix
# (the top-level Makefile carries no prefix line, and `make distclean`
# removes defs.mak/config.status while leaving Makefile behind, so
# neither file alone is a usable signal). On a prefix mismatch, clean
# first so the baked-in CAD paths match this install.
CONFIGURED=0
if [ -f config.status ] && [ -f defs.mak ]; then
  if grep -Fq -- "--prefix=$PREFIX" config.status; then
    CONFIGURED=1
  else
    echo "tree was configured for a different prefix; cleaning before re-configure"
    make distclean >/dev/null 2>&1 || true
  fi
fi
if [ "$CONFIGURED" -eq 0 ]; then
  echo "configuring for prefix $PREFIX"
  ./configure --prefix="$PREFIX" --disable-magic-builddate
fi

echo "building (make -j$JOBS)"
make -j"$JOBS"

echo "installing into $PREFIX"
make install

BIN="$PREFIX/bin/magic"
if [ ! -x "$BIN" ]; then
  echo "ERROR: $BIN is missing after install" >&2
  exit 1
fi
if [ ! -f "$PREFIX/lib/magic/sys/scmos.tech" ]; then
  echo "ERROR: $PREFIX/lib/magic/sys/scmos.tech is missing after install" >&2
  exit 1
fi
REPORTED="$("$BIN" --version | tr -d '[:space:]')"
if [ "$REPORTED" != "$VERSION" ]; then
  echo "ERROR: unexpected version: '$REPORTED' (expected '$VERSION')" >&2
  exit 1
fi
printf '%s\n' "$VERSION" > "$PREFIX/.textlayout-magic-version"
printf '%s\n' "$COMMIT" > "$PREFIX/.textlayout-magic-commit"
echo "Magic $VERSION installed to $PREFIX"
echo "binary: $BIN ($("$BIN" --version), wrapper $(stat -c %s "$BIN") bytes)"
echo "engine: $PREFIX/lib/magic/tcl/tclmagic.so ($(stat -c %s "$PREFIX/lib/magic/tcl/tclmagic.so") bytes)"
sha256sum "$BIN" "$PREFIX/lib/magic/tcl/magicdnull" "$PREFIX/lib/magic/tcl/tclmagic.so"
du -sh "$PREFIX"
