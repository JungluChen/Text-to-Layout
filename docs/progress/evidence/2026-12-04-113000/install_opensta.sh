#!/bin/bash
# Install OpenSTA 3.2.0 (SC-pinned commit) into the isolated prefix.
# #066 SiliconCompiler. Separate file because install_siliconcompiler.sh
# is executing the Yosys build while this is written (never edit a
# running script). Resumable via .done-opensta marker.
# OpenSTA is required because SC 0.39.1 demands sta >= 3.0.1 and halts
# the synthesis.timing node on a version failure, while the #061
# OpenROAD bundle ships sta 2.6.0. SC's pinned OpenSTA commit is
# d5af9d0162f4fb07da818340c24aacbbc3a72a97 (2026-11-30, CMake project
# version 3.2.0). Method follows SC's toolscripts/ubuntu24/
# install-opensta.sh, except: swig and eigen come from apt (noble ships
# swig 4.2.0 and libeigen3-dev 3.4.0, both satisfy the CMake floors)
# instead of building swig from source, and everything installs into
# the isolated prefix (no sudo, no system install of the tool).
set -u
PREFIX="$HOME/.cache/textlayout-siliconcompiler"
SRC="$PREFIX/src"
export TMPDIR="$HOME/workspace/tmp"
mkdir -p "$TMPDIR" "$PREFIX" "$SRC"
LOG="$PREFIX/install-opensta.log"
exec > >(tee -a "$LOG") 2>&1
echo "=== install_opensta.sh $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

OPENSTA_GIT_URL="https://github.com/parallaxsw/OpenSTA.git"
OPENSTA_GIT_COMMIT="d5af9d0162f4fb07da818340c24aacbbc3a72a97"
CUDD_GIT_URL="https://github.com/The-OpenROAD-Project/cudd.git"
CUDD_GIT_TAG="3.0.0"

[ -f "$PREFIX/.done-opensta" ] && { echo "opensta: already done"; exit 0; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -y || apt-get update -y
apt-get install -y --no-install-recommends \
  swig libeigen3-dev automake autotools-dev libtool \
  tcl-dev bison flex libfl-dev zlib1g-dev \
  build-essential git cmake pkg-config

export NPROC="${NPROC:-$(nproc)}"
BUILD="$SRC/opensta-build"
mkdir -p "$BUILD"
cd "$BUILD"

# cudd 3.0.0 (BSD, required by OpenSTA; no apt package).
if [ ! -d cudd ]; then
  git clone --depth 1 -b "$CUDD_GIT_TAG" "$CUDD_GIT_URL" cudd
fi
cd cudd
git rev-parse HEAD | tee "$PREFIX/cudd.commit"
if [ ! -f "$PREFIX/lib/libcudd.a" ] && [ ! -f "$PREFIX/lib64/libcudd.a" ]; then
  autoreconf
  ./configure --prefix="$PREFIX"
  make -j"$NPROC"
  make install
fi
cd "$BUILD"

# opensta at the SC-pinned commit.
if [ ! -d opensta ]; then
  git clone "$OPENSTA_GIT_URL" opensta
fi
cd opensta
git checkout "$OPENSTA_GIT_COMMIT"
git submodule update --init --recursive
git rev-parse HEAD | tee "$PREFIX/opensta.commit"
# Resume a killed build: reuse the existing configured build dir when
# present (a VM/runtime restart can SIGTERM a long build, cf. #052);
# only configure fresh when there is no CMake cache yet.
if [ -f build/CMakeCache.txt ]; then
  cd build
  echo "resuming interrupted OpenSTA build in existing build dir"
else
  rm -rf build
  mkdir -p build && cd build
  cmake .. -DCMAKE_INSTALL_PREFIX="$PREFIX" -DCUDD_DIR="$PREFIX" \
    -DCMAKE_BUILD_TYPE=Release
fi
make -j"$NPROC"
make install

"$PREFIX/bin/sta" -version
"$PREFIX/bin/sta" -version | tee "$PREFIX/opensta.version"
touch "$PREFIX/.done-opensta"
echo "opensta: done"
echo "=== install_opensta.sh finished $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
