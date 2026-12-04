#!/bin/sh
# SPICE OPUS 3.0 r407 isolated install (textlayout-spice-opus).
# Verbatim install procedure recorded in docs/integrations/plugins/056-spice-opus.json ("install.command").
# Override the prefix with SPICE_OPUS_INSTALL_PREFIX for a repeat install.
# SPICE OPUS is distributed as a prebuilt binary tarball by the Faculty of
# Electrical Engineering, University of Ljubljana (no source build, no PyPI
# distribution, no git repository): the pinned tarball is downloaded from
# the official download page, hash- and size-verified, unpacked, and
# installed with the upstream install script into an isolated prefix only
# (the documented procedure: ./install <prefix>; /usr/local is only the
# README's suggestion). The install script removes any previous SPICE OPUS
# in that prefix tree; the prefix is ours alone, so that is safe.
# Host runtime prerequisites: the prebuilt binary is dynamically linked
# (X11/xcb runtime libraries); step 0 below checks ldd for missing
# libraries and installs them with the user's passwordless sudo only when
# actually missing (generic system runtime libraries, NOT the tool itself).
# On Ubuntu 24.04 all of them are already present, so step 0 is a no-op.
# The GUI needs an X server, but the adapter only uses console batch mode
# (spiceopus -c -b), which runs with no DISPLAY set.
set -eu
PREFIX="${SPICE_OPUS_INSTALL_PREFIX:-$HOME/.cache/textlayout-spice-opus}"
export PREFIX
TARBALL_SHA256="3238984426e230be76ecec7296b342298c0e187d72f2d2426f79bc763f22aaa5"
TARBALL_BYTES=33772048
TARBALL_URL="https://www.spiceopus.si/download/spice_opus3v0r407_linux_x86_64.tar.gz"
TARBALL_FILE="spice_opus3v0r407_linux_x86_64.tar.gz"
mkdir -p "$PREFIX/src"
# 0. Host runtime prerequisites (only when ldd reports missing libraries).
# Checked after extraction in step 2 below, once the binary exists.
# 1. Pinned binary tarball: SPICE OPUS 3.0 r407 (build 2023-08-23, Debian 12
# Bookworm amd64), the newest build on the official download page
# (https://www.spiceopus.si/download/downloadl.html). Upstream publishes
# no SHA256SUMS file, so the pin is the download URL plus the tarball
# sha256 and byte count observed on first download and recorded here.
if [ ! -f "$PREFIX/src/$TARBALL_FILE" ]; then
  curl -sSL --retry 3 --retry-all-errors -o "$PREFIX/src/$TARBALL_FILE" "$TARBALL_URL"
fi
echo "$TARBALL_SHA256  $PREFIX/src/$TARBALL_FILE" | sha256sum -c -
[ "$(stat -c%s "$PREFIX/src/$TARBALL_FILE")" = "$TARBALL_BYTES" ]
# 2. Extract (idempotent) and install into the isolated prefix with the
# upstream install script (documented procedure, ./install <prefix>).
EXTRACTED="$PREFIX/src/spice_opus3v0r407_linux_x86_64"
if [ ! -d "$EXTRACTED" ]; then
  tar --no-same-owner -xzf "$PREFIX/src/$TARBALL_FILE" -C "$PREFIX/src"
fi
# 0 (continued). Host runtime prerequisites: the prebuilt binary is
# dynamically linked (X11/xcb runtime libraries). Only when ldd reports
# missing libraries, install them with the user's passwordless sudo
# (generic system runtime libraries, NOT the tool itself).
MISSING_LIBS="$(ldd "$EXTRACTED/bin/spiceopus.bin" 2>/dev/null | grep 'not found' || true)"
if [ -n "$MISSING_LIBS" ]; then
  echo "installing missing host runtime libraries for SPICE OPUS:"
  echo "$MISSING_LIBS"
  export DEBIAN_FRONTEND=noninteractive
  sudo -n apt-get update -qq || echo "apt-get update failed; continuing with existing lists"
  sudo -n apt-get install -y -qq libx11-6 libxcb1 libxcb-glx0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-render0 libxcb-shape0 libxcb-shm0 libxcb-sync1 libxcb-xfixes0 libxcb-xinerama0 libxcb-xkb1 libxcb-xinput0 libsm6 libice6 libxkbcommon-x11-0 libxkbcommon0 libx11-xcb1
fi
cd "$EXTRACTED"
./install "$PREFIX"
# 3. Verify: the installed binary reports the pinned version, and ldd
# finds every linked library.
if ldd "$PREFIX/bin/spiceopus.bin" | grep -q 'not found'; then
  echo "spiceopus.bin has missing shared libraries:" >&2
  ldd "$PREFIX/bin/spiceopus.bin" | grep 'not found' >&2
  exit 1
fi
printf 'version\nquit\n' | "$PREFIX/bin/spiceopus" -c | grep -F 'version: 3.0 r407'
echo "SPICE OPUS install complete under $PREFIX"
