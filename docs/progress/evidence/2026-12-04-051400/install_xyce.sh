#!/bin/sh
# Xyce 7.10.0 isolated install (textlayout-xyce).
# Verbatim install procedure recorded in docs/integrations/plugins/052-xyce.json ("install.command").
# Override the prefix with XYCE_INSTALL_PREFIX for a repeat install.
# Host build prerequisites (installed by step 0 below when missing;
# they are generic toolchain/dev packages, NOT the tool itself -- Xyce
# itself is never installed into system paths):
#   gcc 13.3.0, gfortran 13.3.0, make, cmake 3.28.3, bison 3.8.2, flex 2.6.4,
#   libblas-dev 3.12.0-3build1.1, liblapack-dev 3.12.0-3build1.1.
# /tmp on this VM is a 512M tmpfs, so TMPDIR is pointed at $PREFIX/tmp.
set -eu
PREFIX="${XYCE_INSTALL_PREFIX:-$HOME/.cache/textlayout-xyce}"
export PREFIX
mkdir -p "$PREFIX/tmp" "$PREFIX/src" "$PREFIX/deps"
export TMPDIR="$PREFIX/tmp"
# 0. Host build prerequisites. They are generic toolchain/dev packages,
#    NOT the tool itself. This VM loses apt-installed packages on a
#    runtime restart (observed 2026-12-03: a restart wiped gfortran,
#    bison, flex, libblas-dev and liblapack-dev, which the cell's
#    os-intent replay then restored); install them here when missing so
#    a re-run after a restart does not fail at the first cmake step.
#    Skipped entirely when everything is already present.
missing_prereq=""
for tool in gfortran bison flex; do
  command -v "$tool" >/dev/null 2>&1 || missing_prereq="$missing_prereq $tool"
done
for pkg in libblas-dev liblapack-dev; do
  dpkg -s "$pkg" >/dev/null 2>&1 || missing_prereq="$missing_prereq $pkg"
done
if [ -n "$missing_prereq" ]; then
  echo "installing missing host prerequisites:$missing_prereq"
  export DEBIAN_FRONTEND=noninteractive
  sudo -n apt-get update -qq
  # shellcheck disable=SC2086
  sudo -n apt-get install -y -qq $missing_prereq
fi
XYCE_TARBALL_SHA256="b5a883196f0a2b3972fd13c541fecf04735bfabc7d124d7c7e17de707204f4e2"
XYCE_TARBALL_BYTES=26494374
TRILINOS_ZIP_SHA256="ab3d0d1cc73be4bc3c92c6a991b66ada89fcd6a59663c47c079592b497c3d1f3"
TRILINOS_ZIP_BYTES=231528416
SUITESPARSE_TARBALL_SHA256="9e2974e22dba26a3cffe269731339ae8e01365cfe921b06be6359902bd05862c"
SUITESPARSE_TARBALL_BYTES=87776029
# 1. Pinned sources (all three are GitHub codeload archives; the Sandia
#    download endpoint truncates the Xyce tarball transfer, see
#    docs/integrations/xyce.md -- the codeload tarball of the same
#    release tag is byte-verified below):
#    Xyce 7.10.0: tag Release-7.10.0, commit f18ab3816fcab005f510d429898f1067d0420d36
#    Trilinos 14.4: branch trilinos-release-14-4-branch, frozen at commit
#      975307431d60d0859ebaa27c9169cbb1d4287513 (2023-08-01, the 14.4 release)
#    SuiteSparse 7.10.1: tag v7.10.1, commit 31572b33461e17eb3836c8cda9b1e5920ab1dfa0
#    (Ubuntu 24.04 ships SuiteSparse 7.6.1, below Xyce's 7.8.3 minimum.)
SRC="$PREFIX/src"
if [ ! -f "$SRC/Xyce-Release-7.10.0.tar.gz" ]; then
  curl -sSL --retry 3 -o "$SRC/Xyce-Release-7.10.0.tar.gz" "https://codeload.github.com/Xyce/Xyce/tar.gz/refs/tags/Release-7.10.0"
fi
if [ ! -f "$SRC/trilinos-release-14-4-branch.zip" ]; then
  curl -sSL --retry 3 -o "$SRC/trilinos-release-14-4-branch.zip" "https://codeload.github.com/trilinos/Trilinos/zip/refs/heads/trilinos-release-14-4-branch"
fi
if [ ! -f "$SRC/SuiteSparse-7.10.1.tar.gz" ]; then
  curl -sSL --retry 3 -o "$SRC/SuiteSparse-7.10.1.tar.gz" "https://codeload.github.com/DrTimothyAldenDavis/SuiteSparse/tar.gz/refs/tags/v7.10.1"
fi
echo "$XYCE_TARBALL_SHA256  $SRC/Xyce-Release-7.10.0.tar.gz" | sha256sum -c -
[ "$(stat -c%s "$SRC/Xyce-Release-7.10.0.tar.gz")" = "$XYCE_TARBALL_BYTES" ]
echo "$TRILINOS_ZIP_SHA256  $SRC/trilinos-release-14-4-branch.zip" | sha256sum -c -
[ "$(stat -c%s "$SRC/trilinos-release-14-4-branch.zip")" = "$TRILINOS_ZIP_BYTES" ]
echo "$SUITESPARSE_TARBALL_SHA256  $SRC/SuiteSparse-7.10.1.tar.gz" | sha256sum -c -
[ "$(stat -c%s "$SRC/SuiteSparse-7.10.1.tar.gz")" = "$SUITESPARSE_TARBALL_BYTES" ]
# 2. Unpack (idempotent).
if [ ! -d "$SRC/Xyce-Release-7.10.0" ]; then
  tar xzf "$SRC/Xyce-Release-7.10.0.tar.gz" --no-same-owner -C "$SRC"
fi
if [ ! -d "$SRC/Trilinos-trilinos-release-14-4-branch" ]; then
  unzip -q "$SRC/trilinos-release-14-4-branch.zip" -d "$SRC"
fi
if [ ! -d "$SRC/SuiteSparse-7.10.1" ]; then
  tar xzf "$SRC/SuiteSparse-7.10.1.tar.gz" --no-same-owner -C "$SRC"
fi
# 3. SuiteSparse AMD only (suitesparse_config + amd), into $PREFIX/deps.
#    Xyce needs only AMD, via Trilinos (INSTALL.md "Building SuiteSparse").
#    Static only (BUILD_SHARED_LIBS=OFF): the isolated Xyce binary then
#    carries no runtime .so dependency on the deps prefix. SuiteSparse
#    7.x installs headers under include/suitesparse/, so Trilinos below
#    is pointed at that subdirectory for amd.h.
mkdir -p "$SRC/build-suitesparse"
cd "$SRC/build-suitesparse"
cmake \
  -D CMAKE_INSTALL_PREFIX="$PREFIX/deps" \
  -D CMAKE_BUILD_TYPE=Release \
  -D BUILD_SHARED_LIBS=OFF \
  -D SUITESPARSE_ENABLE_PROJECTS="suitesparse_config;amd" \
  "$SRC/SuiteSparse-7.10.1"
cmake --build . -j4 -t install
# 3b. Rebuild AMD the way Xyce itself prescribes, overwriting the
#    libamd.a from step 3 with a self-contained archive. The stock
#    SuiteSparse build produces a separate libsuitesparseconfig.a that
#    libamd.a depends on (SuiteSparse_malloc/free), but Trilinos records
#    only libamd.a in its AMD TPL config, so the static Xyce link fails
#    with 36 undefined references. This is a known upstream issue, see
#    Xyce 7.10.0 cmake/tps.cmake ("when building static libraries you
#    have to explicitly set this dependency" -- the suggested fix there
#    is commented out). Xyce's own cmake/trilinos/AMD/CMakeLists.txt
#    builds AMD with SuiteSparse_config.c compiled INTO libamd.a, so the
#    archive has no external dependency. No Xyce/Trilinos/SuiteSparse
#    source is patched; only the build procedure follows upstream's
#    prescribed AMD build. (libsuitesparseconfig.a from step 3 stays
#    installed but unused; headers stay in include/suitesparse/.)
mkdir -p "$SRC/build-amd-xyce"
cd "$SRC/build-amd-xyce"
cmake \
  -D SuiteSparsePath="$SRC/SuiteSparse-7.10.1" \
  -D CMAKE_INSTALL_PREFIX="$PREFIX/deps" \
  "$SRC/Xyce-Release-7.10.0/cmake/trilinos/AMD"
cmake --build . -j2 -t install
# 4. Trilinos 14.4 serial, Xyce-oriented package set from the Xyce tree
#    (cmake/trilinos/trilinos-base.cmake), into $PREFIX/deps/trilinos.
#    Serial only: no MPI (parallel Xyce is remaining scope). -j2: the VM
#    has 4 CPUs but only ~1.5 GB free memory during the build.
mkdir -p "$SRC/build-trilinos"
cd "$SRC/build-trilinos"
cmake \
  -C "$SRC/Xyce-Release-7.10.0/cmake/trilinos/trilinos-base.cmake" \
  -D CMAKE_INSTALL_PREFIX="$PREFIX/deps/trilinos" \
  -D CMAKE_BUILD_TYPE=Release \
  -D BUILD_SHARED_LIBS=OFF \
  -D TPL_ENABLE_MPI=OFF \
  -D AMD_LIBRARY_DIRS="$PREFIX/deps/lib" \
  -D AMD_INCLUDE_DIRS="$PREFIX/deps/include/suitesparse" \
  -D BLAS_LIBRARY_DIRS=/usr/lib/x86_64-linux-gnu \
  -D LAPACK_LIBRARY_DIRS=/usr/lib/x86_64-linux-gnu \
  "$SRC/Trilinos-trilinos-release-14-4-branch"
cmake --build . -j2 -t install
# 5. Xyce 7.10.0 serial, into $PREFIX. No FFTW on the include path, so
#    Harmonic Balance is disabled (remaining scope); plugin support
#    defaults OFF, so no ADMS build is needed.
mkdir -p "$SRC/build-xyce"
cd "$SRC/build-xyce"
cmake \
  -D CMAKE_INSTALL_PREFIX="$PREFIX" \
  -D CMAKE_BUILD_TYPE=Release \
  -D BUILD_SHARED_LIBS=OFF \
  -D Trilinos_ROOT="$PREFIX/deps/trilinos" \
  "$SRC/Xyce-Release-7.10.0"
cmake --build . -j2 -t install
# 6. Verify: the installed binary reports the pinned version and solves
#    a trivial DC circuit (the banner "Xyce Release 7.10.0-opensource"
#    is printed on every run; Xyce has no --version flag).
printf '* Xyce version probe\nR1 1 0 1k\nV1 1 0 DC 1\n.OP\n.PRINT DC V(1)\n.END\n' > "$PREFIX/tmp/version-probe.cir"
cd "$PREFIX/tmp" && "$PREFIX/bin/Xyce" version-probe.cir > version-probe.stdout.txt 2> version-probe.stderr.txt
grep -E "Xyce Release 7\.10\.0" version-probe.stdout.txt version-probe.stderr.txt
cat version-probe.cir.prn
ls -la "$PREFIX/bin/Xyce"
