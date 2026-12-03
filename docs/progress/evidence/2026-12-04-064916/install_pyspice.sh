#!/bin/sh
# PySpice 1.5 isolated install (textlayout-pyspice).
# Verbatim install procedure recorded in docs/integrations/plugins/053-pyspice.json
# ("install.command"). Override the prefix with PYSPICE_INSTALL_PREFIX.
# PySpice is a Python binding only: it needs the ngspice shared library
# (libngspice.so) as its backend. The #051 ngspice 47 build is a batch
# binary only (no shared library), so this script builds ngspice 47 a
# second time, from the same pinned SourceForge tarball (same sha256),
# with --with-ngshared, into its own prefix -- it does not touch
# the #051 install or any system path. (ngspice 47's configure option
# is --with-ngshared; the older --with-ngspice-shared spelling is
# silently unrecognised in 47 -- verified from configure --help and
# config.log -- and builds no shared library.)
# Host build prerequisites (installed by step 0 below when missing;
# they are generic toolchain/dev packages, NOT the tool itself):
#   gcc 13.3.0, make, bison 3.8.2, flex 2.6.4, libreadline-dev 8.2-4build1,
#   libtool 2.4.7-7build1.
# /tmp on this VM is a 512M tmpfs, so TMPDIR is pointed at $PREFIX/tmp.
set -eu
PREFIX="${PYSPICE_INSTALL_PREFIX:-$HOME/.cache/textlayout-pyspice}"
export PREFIX
mkdir -p "$PREFIX/tmp" "$PREFIX/src" "$PREFIX/ngspice" "$PREFIX/venv"
export TMPDIR="$PREFIX/tmp"
# 0. Host build prerequisites. Generic toolchain/dev packages, NOT the
#    tool itself. This VM loses apt-installed packages on a runtime
#    restart (observed 2026-12-03); install them here when missing so a
#    re-run after a restart does not fail at the first configure step.
#    Skipped entirely when everything is already present.
missing_prereq=""
for tool in gcc make bison flex; do
  command -v "$tool" >/dev/null 2>&1 || missing_prereq="$missing_prereq $tool"
done
for pkg in libreadline-dev libtool; do
  dpkg -s "$pkg" >/dev/null 2>&1 || missing_prereq="$missing_prereq $pkg"
done
if [ -n "$missing_prereq" ]; then
  echo "installing missing host prerequisites:$missing_prereq"
  export DEBIAN_FRONTEND=noninteractive
  sudo -n apt-get update -qq
  # shellcheck disable=SC2086
  sudo -n apt-get install -y -qq $missing_prereq
fi
NGSPICE_TARBALL_SHA256="894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f"
NGSPICE_TARBALL_BYTES=13105136
PYSPICE_WHEEL_SHA256="a7512163136a6af5911ba280dc97f70224ed5acfcd5647edbafca9e2053d229c"
PYSPICE_WHEEL_URL="https://files.pythonhosted.org/packages/55/5e/b41350ab2547751fa6c81e9da5174af585b41e70e2241e4e46c77f17dd8d/PySpice-1.5-py2.py3-none-any.whl"
SRC="$PREFIX/src"
# 1. Pinned ngspice 47 source (the #051 tarball, same sha256). Reuse the
#    #051 copy when present so no second download is needed; otherwise
#    fetch from the official SourceForge release channel. The hash is
#    verified either way.
if [ ! -f "$SRC/ngspice-47.tar.gz" ]; then
  if [ -f "$HOME/.cache/textlayout-ngspice/src/ngspice-47.tar.gz" ]; then
    cp "$HOME/.cache/textlayout-ngspice/src/ngspice-47.tar.gz" "$SRC/ngspice-47.tar.gz"
  else
    curl -sSL --retry 3 -o "$SRC/ngspice-47.tar.gz" "https://sourceforge.net/projects/ngspice/files/ng-spice-rework/47/ngspice-47.tar.gz/download"
  fi
fi
echo "$NGSPICE_TARBALL_SHA256  $SRC/ngspice-47.tar.gz" | sha256sum -c -
[ "$(stat -c%s "$SRC/ngspice-47.tar.gz")" = "$NGSPICE_TARBALL_BYTES" ]
# 2. Unpack (idempotent) and build the shared library out of tree.
if [ ! -d "$SRC/ngspice-47" ]; then
  # --no-same-owner: this VM runs in an unprivileged user namespace, so
  # tar cannot chown the extracted files to the archive's uid/gid.
  tar --no-same-owner -xzf "$SRC/ngspice-47.tar.gz" -C "$SRC"
fi
BUILD="$SRC/build-shared"
mkdir -p "$BUILD"
cd "$BUILD"
if [ ! -f Makefile ]; then
  "$SRC/ngspice-47/configure" --without-x --disable-debug --with-readline=yes --with-ngshared --prefix="$PREFIX/ngspice" CFLAGS="-m64 -O2" LDFLAGS="-m64 -s"
fi
make -j2
make install
# 3. Isolated venv + pinned PySpice 1.5 wheel (sha256-verified download).
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  python3 -m venv "$PREFIX/venv"
fi
if [ ! -f "$SRC/PySpice-1.5-py2.py3-none-any.whl" ]; then
  curl -sSL --retry 3 -o "$SRC/PySpice-1.5-py2.py3-none-any.whl" "$PYSPICE_WHEEL_URL"
fi
echo "$PYSPICE_WHEEL_SHA256  $SRC/PySpice-1.5-py2.py3-none-any.whl" | sha256sum -c -
"$PREFIX/venv/bin/pip" install --quiet --upgrade pip
"$PREFIX/venv/bin/pip" install --quiet "$SRC/PySpice-1.5-py2.py3-none-any.whl"
# 4. Verify: PySpice imports, version is 1.5, libngspice.so exists.
"$PREFIX/venv/bin/python" -c "import PySpice; print('PySpice', PySpice.__version__)"
ls -l "$PREFIX/ngspice/lib/libngspice.so"
echo "PySpice install complete under $PREFIX"
