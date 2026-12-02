"""PycQED typed adapter: absent-tool honesty, hanger-fit execution, reference.

The deterministic tests run without PycQED installed: they exercise the
missing-package path, the strict fit-record parser on the retained real
fit output, and the adapter's fit path behind a stub ``pycqed`` package
that implements the upstream hanger formulas. The live test installs the
real pinned PycQED 0.3.0 in an isolated target directory and runs the
adapter against it; it runs only with TEXTLAYOUT_PYCQED_LIVE=1 (the
pinned qutip 4.7.3 must be built from source) and skips (never fails)
when the network, pip, or a fit dependency is unavailable.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.pycqed_adapter import (
    GATE_F0_REL,
    GATE_QE_REL,
    GATE_Q_REL,
    HANGER_TRUTH,
    PYCQED_ENV_VAR,
    PYCQED_PIN,
    PYCQED_VERSION,
    PycqedAdapter,
    assess_hanger_fit,
    discover_pycqed,
    pycqed_available,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_FIT = ROOT / "docs/progress/evidence/2026-12-02-154807/pycqed_fit.json"
RETAINED_S21 = ROOT / "docs/progress/evidence/2026-12-02-154807/pycqed_s21.csv"


def _purge_pycqed_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every imported ``pycqed`` module so discovery re-probes."""

    for name in [n for n in sys.modules if n == "pycqed" or n.startswith("pycqed.")]:
        monkeypatch.delitem(sys.modules, name, raising=False)


def _neutralize_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient PycQED discovery surface for hermetic absent tests.

    Never call ``monkeypatch.syspath_prepend`` on the same ``monkeypatch``
    after this: ``setattr`` restores ``sys.path`` in ``undo()`` *before* the
    ``_savesyspath`` snapshot (taken after this replacement) is written back,
    so the combination leaves ``sys.path == [tmp_path]`` for the rest of the
    session and breaks every later lazy import (``_strptime``, package
    metadata, ...). ``sys.path`` is already exactly ``[tmp_path]`` here, so
    no prepend is needed.
    """

    monkeypatch.delenv(PYCQED_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    _purge_pycqed_modules(monkeypatch)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PycqedAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PycqedProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_pycqed_is_a_module_probe() -> None:
    spec = load_probe_specs()[9]
    assert spec.modules == ("pycqed",)
    assert spec.env_var == PYCQED_ENV_VAR
    assert spec.kind == "python"
    assert not spec.executables


def test_probe_reports_missing_without_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 9)
    probe = probe_target(target, load_probe_specs()[9])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "pycqed"
    package.mkdir()
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYCQED_VERSION}"\n', encoding="utf-8"
    )
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.
    target = next(t for t in load_targets() if t.id == 9)
    probe = probe_target(target, load_probe_specs()[9], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == PYCQED_VERSION
    assert probe.path == str(package / "__init__.py")


# --- Adapter shape and absent-package honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PycqedAdapter()
    assert adapter.name == "pycqed"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_package_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    assert discover_pycqed() is None
    assert pycqed_available() is False
    adapter = PycqedAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "pycqed"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "pycqed_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pycqed_version"] == PYCQED_VERSION
    assert evidence["source_pin"] == PYCQED_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PycqedAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="pycqed", readiness_level=2, reason="no dir"
    )
    result = PycqedAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Strict parsing of the retained real fit output (C4/C5) ------------------


def test_parse_retained_fit_matches_truth() -> None:
    assessment = PycqedAdapter().parse(RETAINED_FIT)
    assert assessment.all_gates_pass is True
    assert abs(assessment.f0_rel_error) <= GATE_F0_REL
    assert abs(assessment.q_rel_error) <= GATE_Q_REL
    assert abs(assessment.qe_rel_error) <= GATE_QE_REL
    assert assessment.fitted_f0_hz == pytest.approx(HANGER_TRUTH["f0"], rel=1e-4)
    assert assessment.fitted_q_loaded == pytest.approx(HANGER_TRUTH["Q"], rel=0.02)
    assert assessment.fitted_q_external == pytest.approx(HANGER_TRUTH["Qe"], rel=0.05)


def test_parse_tampered_fit_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_FIT.read_bytes())
    record["fitted"]["f0"] = HANGER_TRUTH["f0"] * 1.10
    record["errors"]["f0_rel"] = 0.10
    tampered = tmp_path / "pycqed_fit.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_hanger_fit(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert abs(assessment.f0_rel_error) == pytest.approx(0.10)


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "pycqed_fit.json"
    truncated.write_bytes(RETAINED_FIT.read_bytes()[:100])
    with pytest.raises(ValueError):
        PycqedAdapter().parse(truncated)


def test_retained_s21_is_independently_readable() -> None:
    import numpy as np

    data = np.loadtxt(RETAINED_S21, delimiter=",", skiprows=1)
    assert data.shape == (401, 3)
    assert data[0, 0] == pytest.approx(HANGER_TRUTH["f0"] - 4.0e6)
    assert data[-1, 0] == pytest.approx(HANGER_TRUTH["f0"] + 4.0e6)
    magnitudes = np.hypot(data[:, 1], data[:, 2])
    assert magnitudes.min() < 0.6  # the resonance dip is present
    assert magnitudes.max() <= 1.05


# --- Fit path behind a stub pycqed package (C4 mechanics) --------------------


_STUB_FITTING_MODELS = '''"""Test stub: upstream hanger formulas, pure NumPy (no PycQED import)."""

import numpy as np


def hanger_func_complex_SI(f, f0, Q, Qe, A, theta, phi_v, phi_0, slope=1):
    slope_corr = (1 + slope * (f - f0) / f0)
    propagation_delay_corr = np.exp(1j * (phi_v * f + phi_0))
    hanger_contribution = (1 - Q / Qe * np.exp(1j * theta) /
                           (1 + 2.j * Q * (f - f0) / f0))
    return A * slope_corr * hanger_contribution * propagation_delay_corr


def hanger_func_complex_SI_pars(f, pars):
    return hanger_func_complex_SI(f, pars["f0"], pars["Ql"], pars["Qe"],
                                  pars["A"], pars["theta"], pars["phi_v"],
                                  pars["phi_0"], pars["alpha"])


def residual_complex_fcn(pars, cmp_fcn, x, y):
    res = cmp_fcn(x, pars) - y
    return np.append(res.real, res.imag)
'''


def _stub_pycqed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install a stub ``pycqed`` package exposing only the fit surface."""

    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "pycqed"
    analysis = package / "analysis"
    analysis.mkdir(parents=True)
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYCQED_VERSION}"\n', encoding="utf-8"
    )
    analysis.joinpath("__init__.py").write_text("", encoding="utf-8")
    analysis.joinpath("fitting_models.py").write_text(
        _STUB_FITTING_MODELS, encoding="utf-8"
    )
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.


@pytest.mark.skipif(
    importlib.util.find_spec("lmfit") is None
    or importlib.util.find_spec("numpy") is None,
    reason="lmfit/numpy not installed",
)
def test_execute_with_stub_pycqed_fits_back_truth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_pycqed(tmp_path, monkeypatch)
    adapter = PycqedAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["fitted_f0_hz"] == pytest.approx(
        HANGER_TRUTH["f0"], rel=1e-4
    )
    assert result.extracted_quantities["fitted_q_loaded"] == pytest.approx(
        HANGER_TRUTH["Q"], rel=0.02
    )
    assert result.extracted_quantities["fitted_q_external"] == pytest.approx(
        HANGER_TRUTH["Qe"], rel=0.05
    )
    assert result.return_code == 0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert result.evidence_stage == "compared"
    assert (tmp_path / "probe-run" / "pycqed_fit.json").is_file()
    assert (tmp_path / "probe-run" / "pycqed_s21.csv").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity"].startswith("hanger-resonator S21 fit")
    reparsed = adapter.parse(tmp_path / "probe-run" / "pycqed_fit.json")
    assert reparsed.all_gates_pass is True


# --- Live execution against the real pinned PycQED (C3/C4/C5) ----------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_PYCQED_LIVE", "") != "1",
    reason=(
        "live PycQED install test runs only with TEXTLAYOUT_PYCQED_LIVE=1: "
        "the pinned qutip 4.7.3 must be built from source (~9 min) and the "
        "full recipe is recorded in docs/integrations/plugins/009-pycqed.json; "
        "the real execution evidence is the local run in "
        "docs/progress/evidence/2026-12-02-154807/"
    ),
)
def test_live_adapter_execution_with_real_pycqed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Install the pinned PycQED 0.3.0 isolated, then run the adapter.

    Skips (never fails) when the network, pip, or a fit dependency is
    unavailable, so an offline runner cannot turn an optional-tool test red.
    The install mirrors the manifest recipe: qutip 4.7.3 is built from
    source against numpy 1.26.4 + Cython 0.29.37, then Cython 3.0.12 is
    installed for the runtime pyximport, and scipy is pinned to 1.11.4
    (the newest scipy keeping the scipy.array / sph_harm names qutip
    4.7.3 needs).
    """

    target = tmp_path / "site-packages"
    target.mkdir()
    pip_tmp = tmp_path / "pip-tmp"
    pip_tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(pip_tmp)}
    git_pin = (
        "pycqed @ git+https://github.com/DiCarloLab-Delft/PycQED_py3.git@" + PYCQED_PIN
    )
    installs = [
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "--no-deps", git_pin],
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "numpy==1.26.4", "scipy==1.11.4", "Cython==0.29.37",
         "setuptools", "wheel"],
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "qutip==4.7.3", "--no-build-isolation"],
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "numpy==1.26.4", "Cython==3.0.12"],
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "--no-deps", "numpy==1.26.4", "lmfit", "matplotlib", "h5py",
         "pandas", "hsluv", "qcodes_loop", "qcodes", "PyQt5", "pyqtgraph",
         "astunparse"],
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "numpy==1.26.4", "jsonschema", "uncertainties", "xarray==2025.3.1",
         "colorama", "Pillow", "pyparsing", "python-dateutil", "cycler",
         "kiwisolver", "fonttools", "contourpy==1.3.1", "packaging",
         "PyQt5-Qt5==5.15.19", "PyQt5-sip==12.20.1", "asteval", "dill"],
    ]
    for command in installs:
        installed = subprocess.run(
            command, capture_output=True, text=True, timeout=1200, check=False, env=env
        )
        if installed.returncode != 0:
            pytest.skip(f"pip install failed; network unavailable? {installed.stderr[-500:]}")
    monkeypatch.syspath_prepend(str(target))
    request.addfinalizer(_purge_pycqed_modules_after_live)
    try:
        import numpy  # noqa: F401 - ambient numpy/scipy/matplotlib required
        import scipy  # noqa: F401
        import matplotlib  # noqa: F401
        import lmfit  # noqa: F401
        from pycqed.analysis import fitting_models  # noqa: F401
    except ImportError as exc:
        pytest.skip(f"fit dependency unavailable after install: {exc}")
    adapter = PycqedAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


def _purge_pycqed_modules_after_live() -> None:
    for name in [n for n in sys.modules if n == "pycqed" or n.startswith("pycqed.")]:
        sys.modules.pop(name, None)
