#!/bin/bash
# Install gds2Para (LayoutAnalyzer) + its build dependencies into an isolated prefix.
#
# Prefix: $HOME/.cache/textlayout-gds2parasitics (never a system path,
# never a global install). Run as root for the apt step, or as the user
# when the host prerequisites are already present.
# Resumable: every stage writes a .done-<stage> marker and skips when
# present (a VM/runtime restart can SIGTERM a long run, cf. #052/#065).
# Never edit this file while it is running (bash read offset).
# Logs to $PREFIX/install.log (tee). Exit codes are checked directly;
# do NOT pipe a stage through tail (that masks failures).
# Usage: bash install_gds2parasitics.sh [stage]
#   stage: all|prereqs|fetch|hypre|limbo|build|verify
#
# Stages:
#   0 prereqs   apt host prerequisites (lemon, curl, ca-certificates,
#               gnupg) when missing; Intel oneAPI apt repo + the
#               intel-oneapi-mkl-devel package (MKL static libs +
#               headers; gds2Para's makefile links libmkl_intel_ilp64.a,
#               libmkl_core.a, libmkl_sequential.a and calls
#               mkl_sparse_* throughout its live -s path, so MKL is a
#               hard requirement, not an optional BLAS).
#   1 fetch     pinned codeload tarballs (resumable curl + sha256 +
#               byte-size check), extracted to $SRC/<name>.
#   2 hypre     HYPRE v2.32.0 cmake build + in-source install
#               (hypre/src/hypre/{include,lib}), -j2.
#   3 limbo     Limbo 3.3.0 LEF/DEF third-party readers + GDSII/LEF/DEF
#               parsers (make -j2), per upstream INSTALL.md steps 12-14.
#   4 build     gds2Para LayoutAnalyzer (upstream makefile, -j2) with
#               env vars; binary + examples copied to $PREFIX/bin and
#               $PREFIX/share/examples.
#   5 verify    LayoutAnalyzer --help and -r readback of the upstream
#               singleStrip_100 example (no solve).
#
# Pins (see docs/integrations/gds2parasitics.md for the review):
#   gds2Para      master 974914e2e6349b9e18eef05642057a8b655efc59
#   Limbo         tag 3.3.0, 64b1b410059af99d24d3f841698d9898a90cbadd
#   Parser-SPEF   master ae991525d6a98aad2369fb13ad94d8c9eea6801f (MIT, header-only)
#   HYPRE         tag v2.32.0, 80b4804e61e05fd539fb31b7247f61a61bd01492
#   Intel MKL     apt intel-oneapi-mkl-devel (latest 2026.2.x at install time)
#   Eigen         system libeigen3-dev 3.4.0 (/usr/include/eigen3)
#   Boost         system libboost 1.83 headers (/usr/include)
#   OpenMPI       system libopenmpi-dev 4.1.6 (mpicc/mpicxx)
set -euo pipefail

PREFIX="${TEXTLAYOUT_GDS2PARA_PREFIX:-$HOME/.cache/textlayout-gds2parasitics}"
SRC="$PREFIX/src"
STAGE="${1:-all}"
export TMPDIR="$HOME/workspace/tmp"
mkdir -p "$TMPDIR" "$PREFIX" "$SRC"
LOG="$PREFIX/install.log"
exec > >(tee -a "$LOG") 2>&1
echo "=== install_gds2parasitics.sh stage=$STAGE $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
echo "PREFIX=$PREFIX"

GDS2PARA_COMMIT="974914e2e6349b9e18eef05642057a8b655efc59"
GDS2PARA_TARBALL_URL="https://codeload.github.com/purdue-onchip/gds2Para/tar.gz/${GDS2PARA_COMMIT}"
GDS2PARA_TARBALL_SHA256="3afdd8f40413e9f4bc6473736bfee7d81919ab27a6ba9212f905b8b3a46fbb59"
GDS2PARA_TARBALL_BYTES=1803702
LIMBO_COMMIT="64b1b410059af99d24d3f841698d9898a90cbadd"
LIMBO_TARBALL_URL="https://codeload.github.com/limbo018/Limbo/tar.gz/${LIMBO_COMMIT}"
LIMBO_TARBALL_SHA256="125359bb2c7a95165eee437445020d184abe4bb98ec93645ed7886fdf072a38c"
LIMBO_TARBALL_BYTES=3731642
SPEF_COMMIT="ae991525d6a98aad2369fb13ad94d8c9eea6801f"
SPEF_TARBALL_URL="https://codeload.github.com/OpenTimer/Parser-SPEF/tar.gz/${SPEF_COMMIT}"
SPEF_TARBALL_SHA256="52e305c16490e352d9f648affcb774dbf51c39184a481fe710a3dcc55c6b8a2b"
SPEF_TARBALL_BYTES=67570261
HYPRE_COMMIT="80b4804e61e05fd539fb31b7247f61a61bd01492"
HYPRE_TARBALL_URL="https://codeload.github.com/hypre-space/hypre/tar.gz/${HYPRE_COMMIT}"
HYPRE_TARBALL_SHA256="0725ce4f394646e91a7d28ac057125a70d5389509c2b0c7739cfe14c791767df"
HYPRE_TARBALL_BYTES=7522643

MKL_DIR="/opt/intel/oneapi/mkl/latest"

stage_prereqs() {
    [ -f "$PREFIX/.done-prereqs" ] && { echo "prereqs: done, skip"; return 0; }
    export DEBIAN_FRONTEND=noninteractive
    missing=""
    for pkg in lemon curl ca-certificates gnupg build-essential cmake gfortran libopenmpi-dev libeigen3-dev libboost-dev; do
        dpkg -s "$pkg" >/dev/null 2>&1 || missing="$missing $pkg"
    done
    if [ -n "$missing" ]; then
        apt-get update -y || apt-get update -y
        # shellcheck disable=SC2086
        apt-get install -y --no-install-recommends $missing
    else
        echo "prereqs: host packages all present, nothing to install"
    fi
    for tool in gcc g++ gfortran make cmake mpicc mpicxx lemon; do
        command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 1; }
    done
    # Intel oneAPI apt repo (idempotent).
    if [ ! -f /etc/apt/sources.list.d/intel-oneapi.list ]; then
        curl -fsSL https://apt.repos.intel.com/intel-gpg-keys/GPG-PUB-KEY-INTEL-SW-PRODUCTS.PUB \
            | gpg --dearmor -o /usr/share/keyrings/oneapi-archive-keyring.gpg
        # The keyring must be world-readable: apt's _apt user verifies
        # the InRelease against it, and a restrictive umask (0007)
        # leaves it 660, which fails as NO_PUBKEY / "not signed".
        chmod 644 /usr/share/keyrings/oneapi-archive-keyring.gpg
        echo "deb [signed-by=/usr/share/keyrings/oneapi-archive-keyring.gpg] https://apt.repos.intel.com/oneapi all main" \
            > /etc/apt/sources.list.d/intel-oneapi.list
        apt-get update -y || apt-get update -y
    else
        echo "prereqs: Intel oneAPI repo already configured"
    fi
    if [ ! -f "$MKL_DIR/lib/intel64/libmkl_intel_ilp64.a" ]; then
        apt-get install -y intel-oneapi-mkl-devel
    else
        echo "prereqs: MKL static libs already present"
    fi
    ls -la "$MKL_DIR/lib/intel64/libmkl_intel_ilp64.a" "$MKL_DIR/lib/intel64/libmkl_core.a" "$MKL_DIR/lib/intel64/libmkl_sequential.a" "$MKL_DIR/include/mkl.h" "$MKL_DIR/include/mkl_spblas.h"
    dpkg -l | grep -E 'intel-oneapi-mkl' | tee "$PREFIX/mkl-versions.txt"
    touch "$PREFIX/.done-prereqs"
    echo "prereqs: done"
}

fetch_one() {
    local url="$1" sha="$2" bytes="$3" dest="$4"
    if [ -f "$dest" ]; then
        if echo "$sha  $dest" | sha256sum -c - >/dev/null 2>&1 && [ "$(stat -c %s "$dest")" = "$bytes" ]; then
            echo "fetch: $dest already present and verified, skip"
            return 0
        fi
        echo "fetch: $dest present but failed verification, re-downloading"
        rm -f "$dest"
    fi
    curl -L -C - -o "$dest" "$url"
    echo "$sha  $dest" | sha256sum -c -
    [ "$(stat -c %s "$dest")" = "$bytes" ] || { echo "byte size mismatch for $dest" >&2; exit 1; }
}

extract_one() {
    local tarball="$1" dirname="$2"
    if [ -d "$SRC/$dirname" ]; then
        echo "fetch: $SRC/$dirname already extracted, skip"
        return 0
    fi
    mkdir -p "$SRC/$dirname"
    tar xzf "$tarball" -C "$SRC/$dirname" --strip-components=1
}

stage_fetch() {
    [ -f "$PREFIX/.done-fetch" ] && { echo "fetch: done, skip"; return 0; }
    fetch_one "$GDS2PARA_TARBALL_URL" "$GDS2PARA_TARBALL_SHA256" "$GDS2PARA_TARBALL_BYTES" "$SRC/gds2para.tar.gz"
    fetch_one "$LIMBO_TARBALL_URL" "$LIMBO_TARBALL_SHA256" "$LIMBO_TARBALL_BYTES" "$SRC/limbo.tar.gz"
    fetch_one "$SPEF_TARBALL_URL" "$SPEF_TARBALL_SHA256" "$SPEF_TARBALL_BYTES" "$SRC/parser-spef.tar.gz"
    fetch_one "$HYPRE_TARBALL_URL" "$HYPRE_TARBALL_SHA256" "$HYPRE_TARBALL_BYTES" "$SRC/hypre.tar.gz"
    extract_one "$SRC/gds2para.tar.gz" gds2Para
    extract_one "$SRC/limbo.tar.gz" Limbo
    extract_one "$SRC/parser-spef.tar.gz" Parser-SPEF
    extract_one "$SRC/hypre.tar.gz" hypre
    ls "$SRC/gds2Para/makefile" "$SRC/Limbo/Include.mk" "$SRC/Parser-SPEF/parser-spef/parser-spef.hpp" "$SRC/hypre/src/CMakeLists.txt"
    touch "$PREFIX/.done-fetch"
    echo "fetch: done"
}

stage_hypre() {
    [ -f "$PREFIX/.done-hypre" ] && { echo "hypre: done, skip"; return 0; }
    if [ ! -f "$SRC/hypre/src/hypre/include/HYPRE.h" ]; then
        mkdir -p "$SRC/hypre/src/cmbuild"
        cd "$SRC/hypre/src/cmbuild"
        FC_BIN="$(command -v mpifort || command -v gfortran)"
        cmake .. -DCMAKE_C_COMPILER="$(command -v mpicc)" -DCMAKE_CXX_COMPILER="$(command -v mpicxx)" -DCMAKE_Fortran_COMPILER="$FC_BIN" -DCMAKE_BUILD_TYPE=Release
        make install -j2
        cd "$SRC"
    fi
    ls -la "$SRC/hypre/src/hypre/include/HYPRE.h" "$SRC/hypre/src/hypre/lib/libHYPRE.a"
    touch "$PREFIX/.done-hypre"
    echo "hypre: done"
}

stage_limbo() {
    [ -f "$PREFIX/.done-limbo" ] && { echo "limbo: done, skip"; return 0; }
    export BOOST_DIR=/usr/include
    # LEF/DEF third-party readers (INSTALL.md step 12). Serial make:
    # the lefdef 5.8 Makefiles race under -j2 (lef_keywords.o compiles
    # before bison generates lef.tab.h; "fatal error: lef.tab.h: No
    # such file or directory" / "mv: cannot stat 'lef.tab.c'").
    if [ ! -f "$SRC/Limbo/limbo/thirdparty/lefdef/5.8/lef/lib/libclef.a" ] && [ ! -f "$SRC/Limbo/limbo/thirdparty/lefdef/5.8/lef/clef/liblef.a" ]; then
        (cd "$SRC/Limbo/limbo/thirdparty/lefdef/5.8/lef" && make)
        (cd "$SRC/Limbo/limbo/thirdparty/lefdef/5.8/def" && make)
    else
        echo "limbo: lefdef already built, skip"
    fi
    # GDSII / LEF / DEF parsers (INSTALL.md step 13).
    (cd "$SRC/Limbo/limbo/parsers/gdsii/stream" && make -j2)
    (cd "$SRC/Limbo/limbo/parsers/lef/adapt" && make -j2)
    (cd "$SRC/Limbo/limbo/parsers/def/adapt" && make -j2)
    ls -la "$SRC/Limbo/lib/libgdsparser.a" "$SRC/Limbo/lib/liblefparseradapt.a" "$SRC/Limbo/lib/libdefparseradapt.a"
    touch "$PREFIX/.done-limbo"
    echo "limbo: done"
}

stage_build() {
    [ -f "$PREFIX/.done-build" ] && { echo "build: done, skip"; return 0; }
    export CC="$(command -v gcc)"
    export CXX="$(command -v g++)"
    export FC="$(command -v gfortran)"
    export OMPI_CC="$CC" OMPI_CXX="$CXX" OMPI_FC="$FC"
    export BOOST_DIR=/usr/include
    export LIMBO_DIR="$SRC/Limbo"
    export PARSER_SPEF_DIR="$SRC/Parser-SPEF"
    export EIGEN_DIR=/usr/include/eigen3
    export HYPRE_DIR="$SRC/hypre"
    export MKL_DIR="$MKL_DIR"
    cd "$SRC/gds2Para"
    make -j2
    ls -la LayoutAnalyzer
    mkdir -p "$PREFIX/bin" "$PREFIX/share/examples"
    cp LayoutAnalyzer "$PREFIX/bin/LayoutAnalyzer"
    cp examples/singleStrip_100.gds examples/singleStrip_100.sim_input examples/inv.gds examples/inv.sim_input "$PREFIX/share/examples/"
    (cd "$PREFIX" && find . -type f -printf '%s\n' | awk '{s+=$1} END {print s}' > prefix-bytes.txt)
    touch "$PREFIX/.done-build"
    echo "build: done"
}

stage_verify() {
    [ -f "$PREFIX/.done-verify" ] && { echo "verify: done, skip"; return 0; }
    "$PREFIX/bin/LayoutAnalyzer" --help | tee "$PREFIX/verify-help.txt"
    mkdir -p "$PREFIX/verify"
    (cd "$PREFIX/verify" && "$PREFIX/bin/LayoutAnalyzer" -r "$PREFIX/share/examples/singleStrip_100.gds" | tee readback.log)
    touch "$PREFIX/.done-verify"
    echo "verify: done"
}

case "$STAGE" in
    all)      stage_prereqs; stage_fetch; stage_hypre; stage_limbo; stage_build; stage_verify ;;
    prereqs)  stage_prereqs ;;
    fetch)    stage_fetch ;;
    hypre)    stage_hypre ;;
    limbo)    stage_limbo ;;
    build)    stage_build ;;
    verify)   stage_verify ;;
    *) echo "unknown stage: $STAGE" >&2; exit 2 ;;
esac
echo "=== stage $STAGE finished $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
