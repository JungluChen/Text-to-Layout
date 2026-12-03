#!/bin/sh
# OpenVAF-reloaded v24.0.2mob isolated install (textlayout-openvaf).
# Verbatim install procedure recorded in docs/integrations/plugins/054-openvaf.json
# ("install.command"). Override the prefix with OPENVAF_INSTALL_PREFIX.
# OpenVAF-reloaded is a compiled Rust/LLVM binary: there is no PyPI
# distribution and no pyproject extra; the pinned GitHub release tarball
# is downloaded, hash-verified, and extracted into an isolated prefix
# only. The Verilog-A models it compiles are run in the pinned ngspice
# 47 binary from #051 ($HOME/.cache/textlayout-ngspice, already
# installed); this script does NOT install ngspice.
# Host runtime prerequisite (installed by step 0 below when missing;
# it is a generic system runtime library, NOT the tool itself):
#   libllvm18 1:18.1.3-1ubuntu1 (provides libLLVM.so.18.1, which the
#   Linux release binary is dynamically linked against; upstream
#   README: "On Linux the release needs the LLVM runtime library it
#   was built with, for example the libllvm18 package on Debian and
#   Ubuntu"). This VM loses apt-installed packages on a runtime
#   restart (observed 2026-12-03), so step 0 checks on every run.
set -eu
PREFIX="${OPENVAF_INSTALL_PREFIX:-$HOME/.cache/textlayout-openvaf}"
export PREFIX
mkdir -p "$PREFIX/src" "$PREFIX/bin"
# 0. Host runtime prerequisite: libLLVM.so.18.1.
if ! ldconfig -p 2>/dev/null | grep -q 'libLLVM.so.18.1'; then
  echo "installing missing host runtime prerequisite: libllvm18"
  export DEBIAN_FRONTEND=noninteractive
  sudo -n apt-get update -qq
  sudo -n apt-get install -y -qq libllvm18
fi
OPENVAF_TARBALL_SHA256="b12b7b1726d103e18c2588c3a1f91f8475cf03df8a3bde14d919797d221e3110"
OPENVAF_TARBALL_BYTES=26226644
OPENVAF_BINARY_SHA256="ca1037be094cbfecb1249a1f220c9c390bc265015dd177ec27800ed365d6ef3a"
OPENVAF_TARBALL_URL="https://github.com/OpenVAF/OpenVAF-Reloaded/releases/download/v24.0.2mob/openvaf-r-v24.0.2mob-linux-x86_64.tar.gz"
SRC="$PREFIX/src"
# 1. Pinned release tarball (hash- and size-verified).
#    No upstream SHA256SUMS file exists for v24.0.2mob (the release
#    carries no SHA256SUMS asset; the URL returns 404), so the pin is
#    the release tag v24.0.2mob (tag commit
#    fdf2522b70f42793f64b1c72f0195c96dea0cc19) plus the tarball sha256
#    observed on first download and recorded here.
if [ ! -f "$SRC/openvaf-r-v24.0.2mob-linux-x86_64.tar.gz" ]; then
  curl -sSL --retry 3 -o "$SRC/openvaf-r-v24.0.2mob-linux-x86_64.tar.gz" "$OPENVAF_TARBALL_URL"
fi
echo "$OPENVAF_TARBALL_SHA256  $SRC/openvaf-r-v24.0.2mob-linux-x86_64.tar.gz" | sha256sum -c -
[ "$(stat -c%s "$SRC/openvaf-r-v24.0.2mob-linux-x86_64.tar.gz")" = "$OPENVAF_TARBALL_BYTES" ]
# 2. Extract into the isolated prefix (idempotent).
if [ ! -x "$PREFIX/bin/openvaf-r" ]; then
  # --no-same-owner: this VM runs in an unprivileged user namespace, so
  # tar cannot chown the extracted files to the archive's uid/gid.
  tmp="$SRC/extract.$$"
  mkdir -p "$tmp"
  trap 'rm -rf "$tmp"' EXIT
  tar --no-same-owner -xzf "$SRC/openvaf-r-v24.0.2mob-linux-x86_64.tar.gz" -C "$tmp"
  cp "$tmp/openvaf-r-v24.0.2mob-linux-x86_64/bin/openvaf-r" "$PREFIX/bin/openvaf-r"
  chmod +x "$PREFIX/bin/openvaf-r"
  rm -rf "$tmp"
  trap - EXIT
fi
echo "$OPENVAF_BINARY_SHA256  $PREFIX/bin/openvaf-r" | sha256sum -c -
# 3. Verify: the binary runs. NOTE: this release build reports its own
#    version as "unknown" (openvaf-r --version prints
#    "OpenVAF-reloaded unknown"); the identity check is therefore the
#    binary sha256 above, not the --version string.
"$PREFIX/bin/openvaf-r" --version
ls -l "$PREFIX/bin/openvaf-r"
echo "OpenVAF install complete under $PREFIX"
