#!/usr/bin/env bash
# Install OpenROAD (The OpenROAD Project RTL-to-GDS application) into an
# isolated prefix. Idempotent / resumable: re-running continues an
# interrupted install, and skips work whose sha256 already matches.
#
# Pinned build: Precision Innovations prebuilt .deb of OpenROAD
# 2.0-17598-ga008522d8 (release 2024-12-14, source commit
# a008522d88b669ac4c985609533cf5a3d2649222, 2024-12-11), BSD-3-Clause.
# The .deb is built for Ubuntu 22.04 (jammy) amd64; its nine missing
# runtime libraries are supplied as pinned jammy .debs from the Ubuntu
# pool (direct pool URLs, each sha256-verified; the jammy release pocket
# is frozen, so these versions never change). Everything is extracted
# with dpkg-deb -x into $PREFIX only: no dpkg/apt install, no system
# paths modified, no global install, no sudo. The binary needs
# LD_LIBRARY_PATH at run time (see openroad_adapter.openroad_runtime_env);
# the install script verifies that with `ldd` and `-version`.
#
# Host prerequisites: curl, dpkg-deb, sha256sum, ldd (all present on a
# stock Ubuntu install; no apt step is needed). Linux x86_64 only: the
# .deb and the runtime .debs are amd64. Work/downloads live under
# $HOME/.cache (NOT /tmp: this VM's /tmp is a 512 MB tmpfs and fills up).
set -euo pipefail

PREFIX="${OPENROAD_PREFIX:-$HOME/.cache/textlayout-openroad}"
WORK="${OPENROAD_WORK:-$HOME/.cache/textlayout-openroad-src}"
VERSION="2.0-17598-ga008522d8"
COMMIT="a008522d88b669ac4c985609533cf5a3d2649222"
DEB="openroad_${VERSION}_amd64-ubuntu-22.04.deb"
DEB_URL="https://github.com/Precision-Innovations/OpenROAD/releases/download/2024-12-14/${DEB}"
DEB_SHA256="40ed178396b0276a5d5dfbbe695c9de9aac9088157a6655be02b39a0cef07207"
POOL="http://archive.ubuntu.com/ubuntu/pool"

# Runtime .debs, pinned (jammy release pocket, frozen): filename, pool path,
# sha256. Verified 2026-12-04: the pool-direct bytes are identical to the
# bytes `apt-get download` resolves from the jammy index.
RUNTIME_DEBS=(
  "libpython3.10_3.10.4-3_amd64.deb main/p/python3.10 220139c612b3bd29645d4d7e93e0169344187e1229828d5802bca3b29abfe19a"
  "libqt5charts5_5.15.3-1_amd64.deb universe/q/qtcharts-opensource-src 98623383fe61f9287e36a6fd4f41fc3383b88707be1abad22f8dcf1b1e876eaa"
  "libqt5core5a_5.15.3+dfsg-2_amd64.deb universe/q/qtbase-opensource-src 0ad0aa3045322d75ba2675f42b02557ecf33cc03578d98c9f1791b74200d7ac8"
  "libqt5gui5_5.15.3+dfsg-2_amd64.deb universe/q/qtbase-opensource-src 714eea4cb5d99e80dcf7c88d6765932f1411efacc5970f07466cd834c34b259d"
  "libqt5widgets5_5.15.3+dfsg-2_amd64.deb universe/q/qtbase-opensource-src b4c8a9a67e9df364c77db4ec5970c6b4c1eab31341a7164f3cf1ba54ccbccf0c"
  "tcl-tclreadline_2.3.8-1_amd64.deb universe/t/tclreadline 7f8f3cb3ffc348c6954d9a05eb9a7052c96004bb0af16a8690c26498ac043ff1"
  "libmd4c0_0.4.8-1_amd64.deb universe/m/md4c a4b590a9ac2101e396f1c35f421c53d75fa1afe3a5029709ceddd8cd66d1d475"
  "libdouble-conversion3_3.1.7-4_amd64.deb universe/d/double-conversion 541e10ca8534d30b6915dd15746c832467b3f9d405915e527282ddc38a471146"
  "libicu70_70.1-2_amd64.deb main/i/icu 58a154f6307289813da2276f900498ef536ae7c0522d2cf31a3c3c5cf62dfd9a"
)

# Step 0: host prerequisites (no apt, no sudo).
if [ "$(uname -m)" != "x86_64" ]; then
  echo "ERROR: this install is Linux x86_64 only (the .deb is amd64)" >&2
  exit 1
fi
for tool in curl dpkg-deb sha256sum ldd; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "ERROR: host prerequisite '$tool' is missing (no installer is attempted)" >&2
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

# The OpenROAD .deb (57 MB).
download_verified "$DEB_URL" "$DEB" "$DEB_SHA256"

# The nine runtime .debs (11 MB total).
for entry in "${RUNTIME_DEBS[@]}"; do
  read -r file poolpath sha256sum_expected <<< "$entry"
  download_verified "${POOL}/${poolpath}/${file}" "$file" "$sha256sum_expected"
done

# Extract everything into the isolated prefix (safe to repeat: dpkg-deb -x
# overwrites, and the marker below records a verified install).
dpkg-deb -x "$DEB" "$PREFIX"
for entry in "${RUNTIME_DEBS[@]}"; do
  read -r file _poolpath _sha <<< "$entry"
  dpkg-deb -x "$file" "$PREFIX"
done

BIN="$PREFIX/usr/bin/openroad"
if [ ! -x "$BIN" ]; then
  echo "ERROR: $BIN is missing after extraction" >&2
  exit 1
fi
LD_LIBRARY_PATH="$PREFIX/opt/or-tools/lib:$PREFIX/usr/lib:$PREFIX/usr/lib/x86_64-linux-gnu"
export LD_LIBRARY_PATH
if ldd "$BIN" 2>&1 | grep -q "not found"; then
  echo "ERROR: missing shared libraries for $BIN:" >&2
  ldd "$BIN" 2>&1 | grep "not found" >&2 || true
  exit 1
fi
REPORTED="$("$BIN" -version | tr -d '[:space:]')"
if [ "$REPORTED" != "v$VERSION" ]; then
  echo "ERROR: unexpected version: '$REPORTED' (expected 'v$VERSION')" >&2
  exit 1
fi
printf '%s\n' "$VERSION" > "$PREFIX/.textlayout-openroad-version"
printf '%s\n' "$COMMIT" > "$PREFIX/.textlayout-openroad-commit"
echo "OpenROAD $VERSION installed to $PREFIX"
echo "binary: $BIN ($("$BIN" -version), $(stat -c %s "$BIN") bytes)"
du -sh "$PREFIX"
