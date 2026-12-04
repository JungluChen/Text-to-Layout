#!/bin/sh
# PyCircuit isolated install (textlayout-pycircuit-058).
# Verbatim install procedure recorded in docs/integrations/plugins/058-pycircuit.json
# ("install.command"). Override the prefix with PYCIRCUIT_INSTALL_PREFIX for a
# repeat install.
# PyCircuit is a Python circuit analysis environment (BSD-3-Clause,
# github.com/henjo/pycircuit): circuit design and simulation tools with its own
# numeric/symbolic AC, DC, transient, noise and small-signal analyses, plus
# post-processing and interfaces to other simulators. There are no tags or
# releases upstream (no PyPI release under the name `pycircuit` is this
# project: PyPI `pycircuit` 0.0.1 is David Craven's unrelated 2017 circuit
# description library), so the pin is the master-branch commit
# 478ff7035ccd659ec60f9f97add9a68208c51c50 (2026-10-04, "Merge pull request
# #19"), fetched as the codeload tarball, hash- and size-verified below.
# Upstream requires Python >= 3.11; the install uses a system python3.12 (or
# 3.11) and the dependency versions resolved for that commit on 2026-12-04.
# Everything lands in the isolated prefix only; no system paths are touched,
# no global install, the base install is unchanged. The script is resumable:
# each step is skipped when its verified output already exists, so a killed
# run can be re-run cleanly.
set -eu
PREFIX="${PYCIRCUIT_INSTALL_PREFIX:-$HOME/.cache/textlayout-pycircuit-058}"
export PREFIX
PYCIRCUIT_COMMIT="478ff7035ccd659ec60f9f97add9a68208c51c50"
TARBALL_URL="https://codeload.github.com/henjo/pycircuit/tar.gz/${PYCIRCUIT_COMMIT}"
TARBALL_SHA256="383d9bf0bfdae5f3283e32665e2021075398afcabadab3bf1ceafee8000fb5aa"
TARBALL_BYTES=339036
NUMPY_VERSION="2.5.5"
SCIPY_VERSION="1.18.1"
SYMPY_VERSION="1.14.0"
JAX_VERSION="0.12.1"
PYDOT_VERSION="4.0.1"
POLARS_WAVEFORM_VERSION="0.1.0"
PYTEST_XDIST_VERSION="3.8.0"
mkdir -p "$PREFIX/src"
# 0. Python >= 3.11: prefer python3.12, else python3.11, else python3.
if command -v python3.12 >/dev/null 2>&1; then
  PY="$(command -v python3.12)"
elif command -v python3.11 >/dev/null 2>&1; then
  PY="$(command -v python3.11)"
else
  PY="$(command -v python3)"
fi
echo "using python: $PY"
"$PY" -c "import sys; assert sys.version_info[:2] in ((3, 11), (3, 12)), sys.version; print(sys.version)"
# 1. Isolated venv (created by the picked interpreter) at $PREFIX/venv.
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PY" -m venv "$PREFIX/venv"
fi
VENV_PY="$PREFIX/venv/bin/python"
"$VENV_PY" -m pip install -q --upgrade pip
# 2. Pinned codeload tarball: download, hash- and size-verify, then install it
# from the verified file together with the pinned direct dependencies.
TARBALL_FILE="$PREFIX/src/pycircuit-${PYCIRCUIT_COMMIT}.tar.gz"
if [ ! -f "$TARBALL_FILE" ]; then
  curl -sSL --retry 3 --retry-all-errors -o "$TARBALL_FILE" "$TARBALL_URL"
fi
echo "$TARBALL_SHA256  $TARBALL_FILE" | sha256sum -c -
[ "$(stat -c%s "$TARBALL_FILE")" = "$TARBALL_BYTES" ]
"$VENV_PY" -m pip install -q "$TARBALL_FILE" "numpy==$NUMPY_VERSION" "scipy==$SCIPY_VERSION" "sympy==$SYMPY_VERSION" "jax==$JAX_VERSION" "pydot==$PYDOT_VERSION" "polars-waveform[pandas]==$POLARS_WAVEFORM_VERSION" "pytest-xdist==$PYTEST_XDIST_VERSION"
# 3. Verify: the venv python is 3.11/3.12, pycircuit imports and reports
# distribution version 0.0, every pinned dependency reports its pinned
# version, and the install's direct_url.json records the pinned tarball
# hash (pip records the archive hash for a local-file install) -- so the
# installed source is the pinned commit, not just any pycircuit 0.0.
"$VENV_PY" -c "import sys, importlib.metadata as m, json; assert sys.version_info[:2] in ((3, 11), (3, 12)), sys.version; assert m.version('pycircuit') == '0.0', m.version('pycircuit'); d = m.distribution('pycircuit'); u = json.loads(d.read_text('direct_url.json')); assert u.get('archive_info', {}).get('hash') == 'sha256=$TARBALL_SHA256', u; import pycircuit, numpy, scipy, sympy, jax, pydot, polars_waveform; assert numpy.__version__ == '$NUMPY_VERSION', numpy.__version__; assert scipy.__version__ == '$SCIPY_VERSION', scipy.__version__; assert sympy.__version__ == '$SYMPY_VERSION', sympy.__version__; assert jax.__version__ == '$JAX_VERSION', jax.__version__; assert pydot.__version__ == '$PYDOT_VERSION', pydot.__version__; assert polars_waveform.__version__ == '$POLARS_WAVEFORM_VERSION', polars_waveform.__version__; print('pycircuit', m.version('pycircuit'), '| python', '.'.join(str(v) for v in sys.version_info[:3]), '| numpy', numpy.__version__, '| scipy', scipy.__version__, '| sympy', sympy.__version__, '| jax', jax.__version__, '| pydot', pydot.__version__, '| polars-waveform', polars_waveform.__version__)"
"$VENV_PY" -m pip freeze
echo "PyCircuit install complete under $PREFIX"
