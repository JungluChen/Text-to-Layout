#!/bin/sh
# ngspice 47 isolated install (textlayout-ngspice).
# Verbatim install procedure recorded in docs/integrations/plugins/051-ngspice.json ("install.command").
# Override the prefix with NGSPICE_INSTALL_PREFIX for a repeat install.
# Host build prerequisites (installed by this script with the user's
# passwordless sudo; they are generic toolchain/dev packages, NOT the
# tool itself -- ngspice itself is never installed into system paths):
#   libreadline-dev 8.2-4build1, libtool 2.4.7-7build1.
# Already present on this VM from earlier items: gcc 13.3.0, make,
# bison 3.8.2, flex 2.6.4, autoconf, automake, libncurses-dev 6.4.
# /tmp on this VM is a 512M tmpfs, so TMPDIR is pointed at $PREFIX/tmp.
set -eu
PREFIX="${NGSPICE_INSTALL_PREFIX:-$HOME/.cache/textlayout-ngspice}"
export PREFIX
TARBALL_SHA256="894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f"
TARBALL_MD5="ae9626cb4631ce90241a400aef42bf40"
TARBALL_BYTES=13105136
# SourceForge mirrors are flaky (truncated transfers); try them in order.
# A pre-downloaded tarball at $PREFIX/src/ngspice-47.tar.gz is reused
# when present (its sha256 is still verified below).
MIRRORS="https://cfhcable.dl.sourceforge.net/project/ngspice/ng-spice-rework/47/ngspice-47.tar.gz https://deac-fra.dl.sourceforge.net/project/ngspice/ng-spice-rework/47/ngspice-47.tar.gz https://versaweb.dl.sourceforge.net/project/ngspice/ng-spice-rework/47/ngspice-47.tar.gz https://downloads.sourceforge.net/project/ngspice/ng-spice-rework/47/ngspice-47.tar.gz"
mkdir -p "$PREFIX/tmp" "$PREFIX/src"
export DEBIAN_FRONTEND=noninteractive
sudo -n apt-get update -qq
sudo -n apt-get install -y -qq libreadline-dev libtool
# 1. Pinned source: ngspice 47 (2026-08-11), SourceForge release tarball.
if [ ! -f "$PREFIX/src/ngspice-47.tar.gz" ]; then
  for MIRROR in $MIRRORS; do
    if curl -sSL --retry 3 --retry-all-errors -o "$PREFIX/src/ngspice-47.tar.gz" "$MIRROR"; then
      break
    fi
    rm -f "$PREFIX/src/ngspice-47.tar.gz"
  done
fi
echo "$TARBALL_SHA256  $PREFIX/src/ngspice-47.tar.gz" | sha256sum -c -
echo "$TARBALL_MD5  $PREFIX/src/ngspice-47.tar.gz" | md5sum -c -
[ "$(stat -c%s "$PREFIX/src/ngspice-47.tar.gz")" = "$TARBALL_BYTES" ]
# 2. Unpack (idempotent) and configure out-of-tree, command-line only:
#    --without-x (no X11 GUI; batch SPICE only), --disable-debug,
#    --with-readline=yes. XSPICE, KLU, OSDI and OpenMP stay at their
#    defaults (enabled); CIDER is not enabled.
SRC="$PREFIX/src/ngspice-47"
if [ ! -d "$SRC" ]; then
  tar xzf "$PREFIX/src/ngspice-47.tar.gz" --no-same-owner -C "$PREFIX/src"
fi
mkdir -p "$SRC/release"
cd "$SRC/release"
export TMPDIR="$PREFIX/tmp"
../configure --without-x --disable-debug --with-readline=yes --prefix="$PREFIX" CFLAGS="-m64 -O2" LDFLAGS="-m64 -s"
# 3. Build and install into $PREFIX only.
make -j4
make install
# 4. Verify: the installed binary reports the pinned version.
"$PREFIX/bin/ngspice" --version
