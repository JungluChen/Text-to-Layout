#!/bin/sh
# Ahkab 0.18 isolated install (textlayout-ahkab).
# Verbatim install procedure recorded in docs/integrations/plugins/057-ahkab.json
# ("install.command"). Override the prefix with AHKAB_INSTALL_PREFIX for a
# repeat install.
# Ahkab is a pure-Python SPICE-like simulator (GPL-2.0, github.com/ahkab/ahkab),
# last released as 0.18 on 2015-07-12 (PyPI sdist ahkab-0.18.tar.gz, 163,005
# bytes, sha256 69625db9c5c8c4e20f16e6c0afe15b34cfce85c80a41049feda30891dcdbffe5;
# tag v0.18 commit e6314347519d97b06fd68d1fbdb9c3348009a4c2; master HEAD
# 1e8939194b689909b8184ce7eba478b485ff9e3a, 2019-03-21). Upstream is
# unmaintained, and 0.18 only runs unmodified on Python 3.11 with era
# dependencies: it imports the stdlib `imp` module (removed in Python 3.12),
# uses `np.complex` (removed in NumPy >= 1.24), and imports the
# `scipy.signal` top-level window functions (removed in SciPy >= 1.13).
# The install therefore pins Python 3.11 (a system python3.11 when present,
# else a python-build-standalone 3.11.11 tarball, hash-verified below) and
# the era dependency set numpy==1.23.5 scipy==1.12.0 sympy==1.14.0
# tabulate==0.10.0. No Ahkab source is patched; Python 3.12+ support is
# remaining scope (it would need upstream fixes or compatibility shims).
# Everything lands in the isolated prefix only; no system paths are touched,
# no global install, the base install is unchanged. The script is resumable:
# each step is skipped when its verified output already exists, so a killed
# run (this VM restarts and clears apt state) can be re-run cleanly.
set -eu
PREFIX="${AHKAB_INSTALL_PREFIX:-$HOME/.cache/textlayout-ahkab}"
export PREFIX
PY311_TARBALL_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20241219/cpython-3.11.11+20241219-x86_64-unknown-linux-gnu-install_only.tar.gz"
PY311_TARBALL_SHA256="579aa5409eb2d10df075baa9b4d53fef52a6e3f8b991907a54a25525f1f1151c"
PY311_TARBALL_BYTES=29967957
AHKAB_SDIST_SHA256="69625db9c5c8c4e20f16e6c0afe15b34cfce85c80a41049feda30891dcdbffe5"
AHKAB_SDIST_BYTES=163005
mkdir -p "$PREFIX/src"
# 0. Python 3.11: prefer a system python3.11; otherwise fetch the standalone
# 3.11.11 tarball (hash- and size-verified) and extract it under the prefix.
if command -v python3.11 >/dev/null 2>&1; then
  PY311="$(command -v python3.11)"
  echo "using system python3.11: $PY311"
else
  TARBALL_FILE="$PREFIX/src/cpython-3.11.11-standalone.tar.gz"
  if [ ! -f "$TARBALL_FILE" ]; then
    curl -sSL --retry 3 --retry-all-errors -o "$TARBALL_FILE" "$PY311_TARBALL_URL"
  fi
  echo "$PY311_TARBALL_SHA256  $TARBALL_FILE" | sha256sum -c -
  [ "$(stat -c%s "$TARBALL_FILE")" = "$PY311_TARBALL_BYTES" ]
  if [ ! -x "$PREFIX/py311/python/bin/python3.11" ]; then
    mkdir -p "$PREFIX/py311"
    tar --no-same-owner -xzf "$TARBALL_FILE" -C "$PREFIX/py311"
  fi
  PY311="$PREFIX/py311/python/bin/python3.11"
  echo "using standalone python3.11: $PY311"
fi
"$PY311" --version
# 1. Isolated venv (created by the 3.11 interpreter) at $PREFIX/venv.
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PY311" -m venv "$PREFIX/venv"
fi
VENV_PY="$PREFIX/venv/bin/python"
"$VENV_PY" -m pip install -q --upgrade pip
# 2. Pinned Ahkab sdist: download, hash- and size-verify, then install it
# from the verified file together with the pinned era dependencies.
SDIST_FILE="$PREFIX/src/ahkab-0.18.tar.gz"
if [ ! -f "$SDIST_FILE" ]; then
  "$VENV_PY" -m pip download "ahkab==0.18" --no-deps --no-binary :all: -d "$PREFIX/src" -q
fi
echo "$AHKAB_SDIST_SHA256  $SDIST_FILE" | sha256sum -c -
[ "$(stat -c%s "$SDIST_FILE")" = "$AHKAB_SDIST_BYTES" ]
"$VENV_PY" -m pip install -q "$SDIST_FILE" "numpy==1.23.5" "scipy==1.12.0" "sympy==1.14.0" "tabulate==0.10.0"
# 3. Verify: the venv python is 3.11, ahkab imports and reports 0.18, and
# every pinned dependency reports its pinned version.
"$VENV_PY" -c "import sys; assert sys.version_info[:2] == (3, 11), sys.version; import ahkab, numpy, scipy, sympy, tabulate; assert ahkab.__version__ == '0.18', ahkab.__version__; assert numpy.__version__ == '1.23.5', numpy.__version__; assert scipy.__version__ == '1.12.0', scipy.__version__; assert sympy.__version__ == '1.14.0', sympy.__version__; assert tabulate.__version__ == '0.10.0', tabulate.__version__; print('ahkab', ahkab.__version__, '| numpy', numpy.__version__, '| scipy', scipy.__version__, '| sympy', sympy.__version__, '| tabulate', tabulate.__version__)"
"$VENV_PY" -m pip freeze
echo "Ahkab install complete under $PREFIX"
