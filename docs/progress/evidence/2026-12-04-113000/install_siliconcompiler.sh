#!/bin/bash
# Install SiliconCompiler 0.39.1 + its flow tools into an isolated prefix.
#
# Prefix: $HOME/.cache/textlayout-siliconcompiler (never a system path,
# never a global install). Run as root. Resumable: every stage writes a
# .done-<stage> marker and skips when present; long builds reuse their
# build dirs (a VM/runtime restart can SIGTERM a long build, cf. #052).
# Never edit this file while it is running (bash read offset).
# Logs to $PREFIX/install.log (tee). Exit codes are checked directly;
# do NOT pipe a stage through tail (that masks failures).
# Usage: bash install_siliconcompiler.sh [stage]
#   stage: all|prereqs|venv|yosys|klayout|opensta|openroad
#
# Stages:
#   0 prereqs   apt host toolchain + Qt5/X11 runtime libs for KLayout.
#   1 venv      Python venv; siliconcompiler 0.39.1 + lambdapdk 0.2.24
#               wheels downloaded with resumable curl + sha256, installed
#               from local files (no pip index at install time).
#   2 yosys     v0.71 built from source (YosysHQ/yosys, tag v0.71).
#   3 klayout   0.30.14 .deb extracted with dpkg-deb -x (no dpkg install);
#               Qt5 libs via apt; verified with `klayout -zz -v`
#               (plain `-v` does NOT load Qt and hides missing libs).
#   4 opensta   3.2.0 built from source at the commit SC 0.39.1 pins
#               (d5af9d0162f4fb07da818340c24aacbbc3a72a97), with CUDD 3.0.0
#               built from source; apt swig/eigen instead of building
#               swig. The #061 OpenSTA 2.6.0 is below SC's >=3.0.1 floor,
#               so a source build is required (no `novercheck` bypass).
#   5 openroad  26Q4-3009-gd0bead1168 extracted from the official
#               openroad/ubuntu24.04 image tag 26Q4-3009-gd0bead1168
#               (digest sha256:0fa9738c19512e8bfa5e44e8c265c4b6f6cd4075ffb26bb3db343070796982fe)
#               via `docker create` + `docker cp` of /OpenROAD/install
#               (no container is ever run). This is exactly the commit SC
#               0.39.1 pins in its _tools.json. Two other OpenROAD builds
#               were tried and FAILED SC 0.39.1's flow: the Dec-2024
#               2.0-17598 binary fails pre-link `set_dont_use` ("no network
#               has been linked"), and the newer 26Q4-3225 image build fails
#               `estimate_parasitics -global_routing` after detailed_route
#               (EST-0021). Docker is installed first if missing (official
#               Docker CE apt repo; daemon config iptables=false,
#               bridge=none, data-root under $HOME -- the VM cannot start
#               containers, but pull/create/cp work).
#
# The Sky130 PDK data (lambdapdk-v0.2.24-ae418d5b9b196ca4, 358 MB) is
# downloaded by lambdapdk on first flow use into $PREFIX/sc-cache; it is
# not part of this script (recorded in the evidence install record).
set -euo pipefail

PREFIX="${TEXTLAYOUT_SILICONCOMPILER_PREFIX:-$HOME/.cache/textlayout-siliconcompiler}"
SRC="$PREFIX/src"
VENV="$PREFIX/venv"
STAGE="${1:-all}"
NPROC="$(nproc)"
export TMPDIR="$HOME/workspace/tmp"
mkdir -p "$TMPDIR" "$PREFIX" "$SRC"
LOG="$PREFIX/install.log"
exec > >(tee -a "$LOG") 2>&1
echo "=== install_siliconcompiler.sh stage=$STAGE $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
echo "PREFIX=$PREFIX"

SC_WHEEL_URL="https://files.pythonhosted.org/packages/35/9c/42619f4e0076cc8f03f3e3b96b3baca10822d5df02e71065bd759b8f78e8/siliconcompiler-0.39.1-py3-none-any.whl"
SC_WHEEL_SHA256="6858d752a5a9ed2e84ec8954a861a3a9d20a100c82ef69c6b727d774a8f300c7"
YOSYS_GIT_URL="https://github.com/YosysHQ/yosys.git"
YOSYS_GIT_COMMIT="v0.71"
KLAYOUT_VERSION="0.30.14"
KLAYOUT_DEB_URL="https://www.klayout.org/downloads/Ubuntu-24/klayout_${KLAYOUT_VERSION}-1_amd64.deb"
KLAYOUT_DEB_SHA256="7a9ce3a5001894dc6a4bd61057b7cf8f95e76152e0e754d2c4cf7fa8bcc4ddf0"
OPENSTA_GIT_COMMIT="d5af9d0162f4fb07da818340c24aacbbc3a72a97"
OPENROAD_IMAGE="openroad/ubuntu24.04:26Q4-3009-gd0bead1168"
OPENROAD_IMAGE_DIGEST="sha256:0fa9738c19512e8bfa5e44e8c265c4b6f6cd4075ffb26bb3db343070796982fe"
OPENROAD_VERSION="26Q4-3009-gd0bead1168"

stage_prereqs() {
    [ -f "$PREFIX/.done-prereqs" ] && { echo "prereqs: done, skip"; return 0; }
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -y || apt-get update -y
    apt-get install -y --no-install-recommends \
        build-essential clang bison flex libreadline-dev gawk tcl-dev \
        libffi-dev git libfl-dev graphviz xdot pkg-config python3 \
        libboost-all-dev zlib1g-dev cmake wget curl ca-certificates \
        dpkg-dev python3.12-venv python3-pip \
        swig libeigen3-dev automake autotools-dev libtool \
        libqt5core5t64 libqt5designer5 libqt5gui5t64 libqt5multimedia5 \
        libqt5multimediawidgets5 libqt5network5t64 libqt5opengl5t64 \
        libqt5printsupport5t64 libqt5sql5t64 libqt5svg5 libqt5widgets5t64 \
        libqt5xml5t64 libqt5xmlpatterns5 libgit2-1.7 libruby3.2 \
        libxcb-cursor0
    # Verify the Qt5 libs actually landed (an earlier piped apt run
    # failed silently and only showed up at `klayout -zz -v` time).
    ldconfig -p | grep -q libQt5Core.so.5 || { echo "Qt5 libs missing after apt"; exit 1; }
    touch "$PREFIX/.done-prereqs"
    echo "prereqs: done"
}

stage_venv() {
    [ -f "$PREFIX/.done-venv" ] && { echo "venv: done, skip"; return 0; }
    if [ ! -x "$VENV/bin/python" ]; then
        python3.12 -m venv "$VENV"
    fi
    "$VENV/bin/python" -m pip install --upgrade pip
    WHEEL="$SRC/siliconcompiler-0.39.1-py3-none-any.whl"
    curl -L -C - -o "$WHEEL" "$SC_WHEEL_URL"
    echo "$SC_WHEEL_SHA256  $WHEEL" | sha256sum -c -
    "$VENV/bin/pip" install --no-cache-dir "$WHEEL"
    "$VENV/bin/python" -c "import siliconcompiler; assert siliconcompiler.__version__ == '0.39.1'"
    "$VENV/bin/python" -c "import lambdapdk; print('lambdapdk', getattr(lambdapdk, '__version__', 'unknown'))"
    "$VENV/bin/sc-show" --help >/dev/null
    touch "$PREFIX/.done-venv"
    echo "venv: done (siliconcompiler 0.39.1 + lambdapdk 0.2.24)"
}

stage_yosys() {
    [ -f "$PREFIX/.done-yosys" ] && { echo "yosys: done, skip"; return 0; }
    cd "$SRC"
    if [ ! -d yosys-build/yosys ]; then
        rm -rf "$SRC/yosys-build"
        mkdir -p "$SRC/yosys-build"
        git clone "$YOSYS_GIT_URL" yosys-build/yosys
    fi
    cd yosys-build/yosys
    git checkout "$YOSYS_GIT_COMMIT"
    git submodule update --init --recursive
    git rev-parse HEAD | tee "$PREFIX/yosys.commit"
    mkdir -p build && cd build
    cmake -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" ..
    make -j"$NPROC"
    make install
    "$PREFIX/bin/yosys" -V | grep -q "Yosys 0.71" || { echo "yosys version check failed"; exit 1; }
    touch "$PREFIX/.done-yosys"
    echo "yosys: done"
}

stage_klayout() {
    [ -f "$PREFIX/.done-klayout" ] && { echo "klayout: done, skip"; return 0; }
    DEB="$SRC/klayout_${KLAYOUT_VERSION}-1_amd64.deb"
    curl -L -C - -o "$DEB" "$KLAYOUT_DEB_URL"
    echo "$KLAYOUT_DEB_SHA256  $DEB" | sha256sum -c -
    sha256sum "$DEB" | tee "$PREFIX/klayout.deb.sha256"
    dpkg-deb --info "$DEB" | tee "$PREFIX/klayout.deb.info"
    rm -rf "$PREFIX/klayout-pkg"
    mkdir -p "$PREFIX/klayout-pkg"
    dpkg-deb -x "$DEB" "$PREFIX/klayout-pkg"
    # `-zz -v` loads the full app (Qt); plain `-v` does not and hides
    # missing Qt libs (lazy binding). LD_LIBRARY_PATH is needed for
    # KLayout's own bundled libs.
    LD_LIBRARY_PATH="$PREFIX/klayout-pkg/usr/lib/klayout" \
        "$PREFIX/klayout-pkg/usr/bin/klayout" -zz -v | grep -q "KLayout 0.30.14" \
        || { echo "klayout -zz -v check failed"; exit 1; }
    touch "$PREFIX/.done-klayout"
    echo "klayout: done"
}

stage_opensta() {
    [ -f "$PREFIX/.done-opensta" ] && { echo "opensta: done, skip"; return 0; }
    cd "$SRC"
    mkdir -p opensta-build && cd opensta-build
    if [ ! -f "$PREFIX/lib/libcudd.a" ]; then
        if [ ! -d cudd ]; then
            git clone --depth 1 -b 3.0.0 https://github.com/The-OpenROAD-Project/cudd.git cudd
        fi
        cd cudd
        git rev-parse HEAD | tee "$PREFIX/cudd.commit"
        autoreconf -i
        ./configure --prefix="$PREFIX"
        make -j"$NPROC"
        make install
        cd ..
    fi
    if [ ! -d opensta ]; then
        git clone https://github.com/The-OpenROAD-Project/OpenSTA.git opensta
    fi
    cd opensta
    git checkout "$OPENSTA_GIT_COMMIT"
    git submodule update --init --recursive
    git rev-parse HEAD | tee "$PREFIX/opensta.commit"
    # Resume a killed build: reuse the configured build dir when present.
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
    "$PREFIX/bin/sta" -version | grep -q "^3.2.0" || { echo "sta version check failed"; exit 1; }
    printf '3.2.0\n' > "$PREFIX/opensta.version"
    touch "$PREFIX/.done-opensta"
    echo "opensta: done"
}

stage_docker() {
    # Docker CE (official apt repo) + daemon config, only if missing.
    # The VM cannot start containers (unprivileged userns, runc setns
    # EPERM), but pull/create/cp work; this stage only needs those.
    if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
        echo "docker: already present, skip install"
        return 0
    fi
    export DEBIAN_FRONTEND=noninteractive
    if grep -q "mirror.cogentco.com" /etc/apt/sources.list.d/ubuntu.sources 2>/dev/null; then
        sed -i 's| http://mirror.cogentco.com/pub/linux/ubuntu||' /etc/apt/sources.list.d/ubuntu.sources
    fi
    apt-get update -y || apt-get update -y
    apt-get install -y ca-certificates curl gnupg
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable" > /etc/apt/sources.list.d/docker.list
    apt-get update -y
    apt-get install -y docker-ce docker-ce-cli containerd.io
    mkdir -p /home/hatch/docker-data/docker /home/hatch/docker-data/containerd
    printf 'root = "/home/hatch/docker-data/containerd"\nstate = "/run/containerd"\ndisabled_plugins = ["cri"]\n' > /etc/containerd/config.toml
    cat > /etc/docker/daemon.json <<'EOF'
{
  "iptables": false,
  "bridge": "none",
  "log-level": "info",
  "data-root": "/home/hatch/docker-data/docker",
  "default-runtime": "runc-nokeyring",
  "runtimes": {
    "runc-nokeyring": {
      "path": "/home/hatch/docker-data/runc-nokeyring.py"
    }
  }
}
EOF
    cat > /home/hatch/docker-data/runc-nokeyring.py <<'EOF'
#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
if "create" in args:
    i = args.index("create")
    args.insert(i + 1, "--no-new-keyring")
os.execv("/usr/bin/runc", ["/usr/bin/runc"] + args)
EOF
    chmod +x /home/hatch/docker-data/runc-nokeyring.py
    mkdir -p /etc/systemd/system/docker.service.d
    printf '[Service]\nEnvironment="HTTP_PROXY=http://hatch-egress-proxy:3128"\nEnvironment="HTTPS_PROXY=http://hatch-egress-proxy:3128"\nEnvironment="NO_PROXY=localhost,127.0.0.1,::1,198.19.0.1,198.19.0.2"\nEnvironment="SSL_CERT_FILE=/run/hatch/egress-tls/ca-bundle.pem"\n' > /etc/systemd/system/docker.service.d/http-proxy.conf
    systemctl daemon-reload
    systemctl restart containerd docker
    docker version --format 'client {{.Client.Version}} / server {{.Server.Version}}'
    echo "docker: installed"
}

stage_openroad() {
    [ -f "$PREFIX/.done-openroad" ] && { echo "openroad: done, skip"; return 0; }
    if [ -x "$PREFIX/openroad-pkg/bin/openroad" ] \
        && [ "$("$PREFIX/openroad-pkg/bin/openroad" -version 2>/dev/null | tr -d ' \n')" = "$OPENROAD_VERSION" ]; then
        touch "$PREFIX/.done-openroad"
        echo "openroad: already extracted at the pinned version, skip"
        return 0
    fi
    stage_docker
    docker pull "$OPENROAD_IMAGE"
    docker rm -f or-extract-066 >/dev/null 2>&1 || true
    docker create --name or-extract-066 "$OPENROAD_IMAGE" true
    rm -rf "$PREFIX/openroad-pkg"
    mkdir -p "$PREFIX/openroad-pkg"
    docker cp or-extract-066:/OpenROAD/install/. "$PREFIX/openroad-pkg/"
    docker rm or-extract-066
    docker images "$OPENROAD_IMAGE" --format '{{.Digest}}' | tee "$PREFIX/openroad.image-digest"
    grep -q "$OPENROAD_IMAGE_DIGEST" "$PREFIX/openroad.image-digest" \
        || { echo "openroad image digest mismatch"; exit 1; }
    [ "$("$PREFIX/openroad-pkg/bin/openroad" -version 2>/dev/null | tr -d ' \n')" = "$OPENROAD_VERSION" ] \
        || { echo "openroad version check failed"; exit 1; }
    touch "$PREFIX/.done-openroad"
    echo "openroad: done"
}

case "$STAGE" in
    all)     stage_prereqs; stage_venv; stage_yosys; stage_klayout; stage_opensta; stage_openroad ;;
    prereqs) stage_prereqs ;;
    venv)    stage_venv ;;
    yosys)   stage_yosys ;;
    klayout) stage_klayout ;;
    opensta) stage_opensta ;;
    openroad) stage_openroad ;;
    *) echo "unknown stage: $STAGE" >&2; exit 2 ;;
esac
echo "=== stage $STAGE finished $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
