"""Meep typed adapter: absent-tool honesty, reflectance execution, reference.

The deterministic tests run without Meep installed: they exercise the
missing-Python path, the strict flux parser on canned solver output,
the Fresnel reference, and the adapter's run path behind a stub
Meep-capable Python that prints a canned flux record derived from the
analytic reflectance. The stub is a POSIX script, so the
stub-execution tests skip on Windows (where Meep runs via WSL, not
natively). The live test runs the adapter against the real pinned
Meep 1.35.1 Python; it runs only with TEXTLAYOUT_MEEP_LIVE=1
and skips (never fails) when the Python is absent.
"""

from __future__ import annotations

import os
import stat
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
from textlayout.solvers.meep_adapter import (
    DIELECTRIC_INDEX,
    FRESNEL_REFLECTANCE,
    GATE_MAX_REL_MEAN_REFLECTANCE_ERROR,
    MEEP_COMMIT,
    MEEP_CONDA_SHA256,
    MEEP_ENV_VAR,
    MEEP_VERSION,
    NFREQ,
    MeepAdapter,
    assess_meep_run,
    default_input,
    discover_meep,
    fresnel_reflectance,
    meep_available,
    parse_flux_record,
    reflectance_script_text,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-03-013142/meep_run.json"
RETAINED_INPUT = ROOT / "docs/progress/evidence/2026-12-03-013142/reflectance.py"
RETAINED_FLUX = ROOT / "docs/progress/evidence/2026-12-03-013142/meep_flux.json"


def _neutralize_meep_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Meep discovery surface for hermetic tests.

    Meep is discovered from ``TEXTLAYOUT_MEEP``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-meep``
    install record. All four are neutralized here; the hermetic tests
    below must not depend on a Meep install that happens to be
    installed on the machine running the suite.
    """

    monkeypatch.delenv(MEEP_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_meep`` also consults $HOME/.cache/textlayout-meep;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``MeepAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="MeepProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_python(path: Path, *, failing: bool = False) -> Path:
    """Write a stub Meep-capable Python for adapter tests.

    ``-c "import meep; ..."`` prints the pinned version; a
    ``reflectance.py`` run writes a canned ``meep_flux.json`` whose
    reflectance is the Fresnel value shifted by +5e-4, inside the
    adapter gate. A failing stub exits 3 without writing the flux file.
    """

    reflectance = FRESNEL_REFLECTANCE * (1.0 + 5e-4)
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real Meep can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and meep_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub Meep Python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import os\n"
        "import sys\n"
        "\n"
        f"REFLECTANCE = {reflectance!r}\n"
        f"NFREQ = {NFREQ}\n"
        "if '-c' in sys.argv:\n"
        "    print('1.35.1')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub meep: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "frequencies = [1.25 + (1.25 * i / (NFREQ - 1)) for i in range(NFREQ)]\n"
        "empty_flux = [3.6774816846300333e-06 * (1.0 + 0.01 * i) for i in range(NFREQ)]\n"
        "refl_flux = [-REFLECTANCE * v for v in empty_flux]\n"
        "with open(os.path.join(os.getcwd(), 'meep_flux.json'), 'w', encoding='utf-8') as fh:\n"
        "    json.dump({\n"
        "        'schema': 'textlayout.meep-flux.v1',\n"
        "        'frequencies': frequencies,\n"
        "        'wavelengths_um': [1.0 / f for f in frequencies],\n"
        "        'empty_flux': empty_flux,\n"
        "        'refl_flux': refl_flux,\n"
        "        'reflectance': [REFLECTANCE] * NFREQ,\n"
        "    }, fh, indent=2)\n"
        "    fh.write('\\n')\n"
        "for i, f in enumerate(frequencies):\n"
        "    print(f'refl:, 0.0, {1.0 / f}, 0.0, {REFLECTANCE}')\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_meep_is_a_python_plus_executable_probe() -> None:
    spec = load_probe_specs()[15]
    assert spec.modules == ("meep",)
    assert spec.executables == ("meep",)
    assert spec.env_var == MEEP_ENV_VAR
    assert spec.kind == "python+executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meep_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 15)
    probe = probe_target(target, load_probe_specs()[15], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meep_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(MEEP_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 15)
    probe = probe_target(target, load_probe_specs()[15], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-Python honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = MeepAdapter()
    assert adapter.name == "meep"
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


def test_absent_python_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meep_discovery(tmp_path, monkeypatch)
    assert discover_meep() is None
    assert meep_available() is False
    adapter = MeepAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "meep"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "meep_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "reflectance.py").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_meep_version"] == MEEP_VERSION
    assert evidence["source_pin"] == MEEP_COMMIT
    assert evidence["conda_sha256"] == MEEP_CONDA_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meep_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = MeepAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meep_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="meep", readiness_level=2, reason="no dir"
    )
    result = MeepAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Fresnel reference (C5, no Meep needed) ----------------------------------


def test_fresnel_reference_matches_first_principles_value() -> None:
    assert fresnel_reflectance() == pytest.approx(
        ((1.0 - DIELECTRIC_INDEX) / (1.0 + DIELECTRIC_INDEX)) ** 2,
        rel=1e-12,
    )
    assert fresnel_reflectance() == pytest.approx(0.308641975308642, rel=1e-12)
    assert FRESNEL_REFLECTANCE == pytest.approx(0.308641975308642, rel=1e-12)
    assert default_input().fresnel_reflectance == pytest.approx(
        0.308641975308642, rel=1e-12
    )


def test_reflectance_script_text_follows_tutorial() -> None:
    text = reflectance_script_text()
    assert "resolution = 200" in text
    assert "mp.Medium(index=3.5)" in text
    assert "stop_when_fields_decayed" in text
    assert "load_minus_flux_data" in text
    assert "meep_flux.json" in text
    assert "dimensions = 1" in text
    assert "GaussianSource(fcen, fwidth=df)" in text


def test_reflectance_script_text_matches_retained_evidence_input() -> None:
    assert RETAINED_INPUT.read_text(encoding="utf-8") == reflectance_script_text()


# --- Strict flux parser (C4, no Meep needed) ---------------------------------


def _valid_flux_record() -> dict:
    return {
        "schema": "textlayout.meep-flux.v1",
        "frequencies": [1.25 + (1.25 * i / (NFREQ - 1)) for i in range(NFREQ)],
        "wavelengths_um": [0.8 - (0.4 * i / (NFREQ - 1)) for i in range(NFREQ)],
        "empty_flux": [1.0e-6] * NFREQ,
        "refl_flux": [-FRESNEL_REFLECTANCE * 1.0e-6] * NFREQ,
        "reflectance": [FRESNEL_REFLECTANCE] * NFREQ,
    }


def test_parser_reads_valid_flux_record() -> None:
    values = parse_flux_record(_valid_flux_record())
    assert len(values) == NFREQ
    assert all(v == pytest.approx(FRESNEL_REFLECTANCE) for v in values)


def test_parser_rejects_wrong_schema() -> None:
    record = _valid_flux_record()
    record["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError, match="unexpected Meep flux schema"):
        parse_flux_record(record)


def test_parser_rejects_wrong_length() -> None:
    record = _valid_flux_record()
    record["reflectance"] = record["reflectance"][:-1]
    with pytest.raises(ValueError, match="expected 50 flux entries"):
        parse_flux_record(record)


def test_parser_rejects_unphysical_reflectance() -> None:
    record = _valid_flux_record()
    record["reflectance"] = [1.5] * NFREQ
    with pytest.raises(ValueError, match="unphysical reflectance"):
        parse_flux_record(record)


def test_parser_rejects_non_finite_reflectance() -> None:
    record = _valid_flux_record()
    record["reflectance"] = [float("nan")] * NFREQ
    with pytest.raises(ValueError, match="non-finite reflectance"):
        parse_flux_record(record)


# --- Stub-Python execution path (C4, deterministic, no real Meep) -------------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Meep Python is a POSIX script; on Windows Meep runs via WSL",
)
def test_stub_meep_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meep_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(MEEP_ENV_VAR, str(stub))
    assert meep_available() is True
    adapter = MeepAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_mean_reflectance_error"] == pytest.approx(
        5e-4, rel=1e-6
    )
    assert result.extracted_quantities["mean_reflectance"] == pytest.approx(
        FRESNEL_REFLECTANCE, rel=GATE_MAX_REL_MEAN_REFLECTANCE_ERROR
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.rel_mean_reflectance_error == pytest.approx(5e-4, rel=1e-6)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Meep Python is a POSIX script; on Windows Meep runs via WSL",
)
def test_stub_meep_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meep_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python", failing=True)
    monkeypatch.setenv(MEEP_ENV_VAR, str(stub))
    adapter = MeepAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = MeepAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rel_mean_reflectance_error <= GATE_MAX_REL_MEAN_REFLECTANCE_ERROR
    assert assessment.mean_reflectance == pytest.approx(0.306686060029443, rel=1e-12)
    assert assessment.fresnel_reflectance == pytest.approx(0.308641975308642, rel=1e-12)


def test_parse_retained_flux_matches_run_record() -> None:
    import json

    flux = json.loads(RETAINED_FLUX.read_text(encoding="utf-8"))
    values = parse_flux_record(flux)
    assert len(values) == NFREQ
    mean = sum(values) / len(values)
    assert mean == pytest.approx(0.306686060029443, rel=1e-12)
    assert min(values) == pytest.approx(0.3052442562570316, rel=1e-12)
    assert max(values) == pytest.approx(0.3079613589394658, rel=1e-12)


def test_assess_rejects_tampered_gate_flag() -> None:
    import json

    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_mean_reflectance_error"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_meep_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real Meep; opt-in only) ---------------------------------------


def test_live_meep_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned Meep 1.35.1, when present.

    Runs only with TEXTLAYOUT_MEEP_LIVE=1; skips (never fails) when
    the Python is absent.
    """

    if os.environ.get("TEXTLAYOUT_MEEP_LIVE") != "1":
        pytest.skip("live Meep test needs TEXTLAYOUT_MEEP_LIVE=1")
    if not meep_available():
        pytest.skip("pinned Meep 1.35.1 Python not discovered")
    adapter = MeepAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=1800)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mean_reflectance"] == pytest.approx(
        fresnel_reflectance(), rel=GATE_MAX_REL_MEAN_REFLECTANCE_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
