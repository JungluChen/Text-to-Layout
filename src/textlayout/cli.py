"""Command-line interface for textlayout.

Four subcommands cover the usage modes from a single shared core:

    textlayout prompt "Create a 0.6 pF IDC ..." --out out/idc_demo  # NL -> closed loop
    textlayout generate spec.json --out out_dir   # DSL file -> verified artifacts
    textlayout verify   spec.json                 # DSL file -> verification report
    textlayout doctor                             # environment + solver health check
    textlayout serve    --host 0.0.0.0 --port 8000  # run the plugin API server
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from textlayout import __version__
from textlayout.errors import TextLayoutError

# NOTE: this module deliberately does NOT import build_default_workflow,
# build_from_text_workflow, or LayoutSpec at module level. Those names live
# behind the lazy package __init__ (see textlayout._lazy) and importing them
# here would pull the whole solver/research stack into every CLI invocation,
# including `textlayout --help`. Each command imports what it needs locally.

if TYPE_CHECKING:  # pragma: no cover
    from textlayout.chip_lattice import QubitLattice
    from textlayout.measurement import CalibrationOverlay
    from textlayout.epr import EPRResult
    from textlayout.measurement import MeasurementRecord, SimulatedPrediction
    from textlayout.mesh.classification import GciResult, MeshSpec
    from textlayout.plotting.render import PlotOptions
    from textlayout.schemas.dsl import LayoutSpec


def _load_spec(path: str) -> LayoutSpec:
    from textlayout.schemas.dsl import LayoutSpec

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return LayoutSpec.model_validate(data)


def _load_lattice(path: str) -> "QubitLattice":
    from textlayout.chip_lattice import QubitLattice

    source = Path(path)
    text = source.read_text(encoding="utf-8")
    if source.suffix.lower() in {".yaml", ".yml"}:
        import yaml

        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    return QubitLattice.model_validate(data)


def _pdk_provenance_payload(technology_name: str) -> dict[str, object]:
    """Every report must record which PDK backed it -- name, version, file
    hash, and calibration status -- or say plainly that none is available.
    """
    from textlayout.pdk import find_pdk_provenance_for_technology

    provenance = find_pdk_provenance_for_technology(technology_name)
    if provenance is None:
        return {
            "available": False,
            "technology": technology_name,
            "note": f"Technology {technology_name!r} is not backed by a PDK YAML "
            "(e.g. the built-in generic_2metal Technology, which predates the "
            "PDK schema). No PDK provenance is available.",
        }
    return {"available": True, **provenance.model_dump(mode="json")}


def _cmd_kqcircuits(args: argparse.Namespace) -> int:
    from pydantic import ValidationError
    from textlayout.external.kqcircuits_bridge import (
        StraightCPWRequest,
        generate_straight_cpw,
    )

    try:
        request = StraightCPWRequest.model_validate_json(
            Path(args.request).read_text(encoding="utf-8")
        )
        result = generate_straight_cpw(
            request, python=Path(args.python), output_dir=Path(args.out)
        )
    except (OSError, ValueError, ValidationError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(result.model_dump_json(indent=2))
    return 0 if result.geometry_verified else 1


def _cmd_quantum_metal_mask(args: argparse.Namespace) -> int:
    from textlayout.external.quantum_metal_mask import (
        TransmonMaskRequest,
        generate_transmon_mask,
    )

    try:
        request = TransmonMaskRequest.model_validate_json(
            Path(args.request).read_text(encoding="utf-8")
        )
        result = generate_transmon_mask(
            request, python=Path(args.python), output_dir=Path(args.out)
        )
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(result.model_dump_json(indent=2))
    return 0 if result.geometry_verified else 1


def _cmd_pyepr_circuit(args: argparse.Namespace) -> int:
    from textlayout.external.pyepr_circuit import CircuitRequest, run_circuit

    try:
        request = CircuitRequest.model_validate_json(
            Path(args.request).read_text(encoding="utf-8")
        )
        result = run_circuit(
            request, python=Path(args.python), output_dir=Path(args.out)
        )
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(result.model_dump_json(indent=2))
    return 0 if result.numerical_checks_passed else 1


def _cmd_circuitq_lc(args: argparse.Namespace) -> int:
    from textlayout.external.circuitq_lc import LCRequest, run_lc

    try:
        request = LCRequest.model_validate_json(
            Path(args.request).read_text(encoding="utf-8")
        )
        result = run_lc(request, python=Path(args.python), output_dir=Path(args.out))
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(result.model_dump_json(indent=2))
    return 0 if result.numerical_checks_passed else 1


def _cmd_squadds_metadata(args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from textlayout.external.squadds_metadata_runner import run_metadata

    try:
        result = run_metadata(
            Path(args.database),
            python=Path(args.python),
            output_dir=Path(args.out),
            timeout_seconds=args.timeout,
        )
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(asdict(result), indent=2, allow_nan=False))
    return 0 if result.assessment is not None and result.failure_reason is None else 1


def _cmd_squadds_prior(args: argparse.Namespace) -> int:
    from textlayout.external.squadds_mcp import load_wm1_prior

    try:
        prior = load_wm1_prior(Path(args.database), args.device)
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(prior.to_dict(), indent=2, allow_nan=False))
    return 0


def _cmd_sqcircuit_lc(args: argparse.Namespace) -> int:
    from textlayout.evidence.contract import EvidenceStatus
    from textlayout.external.sqcircuit_lc import SQcircuitLCRequest
    from textlayout.external.sqcircuit_runner import run_sqcircuit_lc

    try:
        request = SQcircuitLCRequest.model_validate_json(
            Path(args.request).read_text(encoding="utf-8")
        )
        result = run_sqcircuit_lc(
            request,
            python=Path(args.python),
            output_dir=Path(args.out),
            timeout_seconds=args.timeout,
        )
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(result.model_dump_json(indent=2))
    return 0 if result.status == EvidenceStatus.SIMULATION_EXECUTED else 1


def _cmd_prompt(args: argparse.Namespace) -> int:
    from textlayout import build_from_text_workflow

    workflow = build_from_text_workflow()
    result = workflow.run(
        args.prompt,
        args.out,
        tolerance_percent=args.tolerance,
        execute_solver=not args.no_solver,
        solver_executable=args.executable,
    )
    payload = result.to_dict()
    payload["pdk_provenance"] = _pdk_provenance_payload(result.spec.technology)
    if getattr(args, "include_epr", False):
        from textlayout.epr import render_markdown as render_epr_markdown
        from textlayout.epr import write_epr_report

        epr_result = _run_epr(result.spec, frequency_ghz=None)
        payload["epr"] = epr_result.to_dict()
        payload["epr_files"] = write_epr_report(epr_result, args.out)
        report_path = result.files.get("report")
        if report_path:
            _append_epr_section_to_report(
                Path(report_path), render_epr_markdown(epr_result)
            )
    missing = result.missing_circuit_simulators
    if args.strict_simulation and missing:
        payload["strict_simulation_failure"] = (
            f"requested circuit simulators are not installed: {', '.join(missing)}"
        )
        print(json.dumps(payload, indent=2))
        return 3
    print(json.dumps(payload, indent=2))
    return 0 if result.ok else 2


def _cmd_generate(args: argparse.Namespace) -> int:
    from textlayout import build_default_workflow

    workflow = build_default_workflow()
    spec = _load_spec(args.spec)
    result = workflow.run(spec, output_dir=args.out)
    print(
        json.dumps(
            {
                "summary": result.summary,
                "verification": result.report.to_dict(),
                "files": dict(result.files),
                "pdk_provenance": _pdk_provenance_payload(spec.technology),
            },
            indent=2,
        )
    )
    return 0 if result.report.passed else 2


def _cmd_interchange_export_dxf(args: argparse.Namespace) -> int:
    """Export a verified DSL layout to DXF (failed verification exports nothing)."""
    import shutil
    import tempfile

    out = Path(args.out)
    if out.suffix.casefold() != ".dxf":
        print(
            json.dumps({"error": "ValueError", "message": "--out must end in .dxf"}),
            file=sys.stderr,
        )
        return 1
    try:
        spec = _load_spec(args.spec)
        from textlayout import build_default_workflow

        workflow = build_default_workflow()
        with tempfile.TemporaryDirectory() as tmp:
            result = workflow.run(spec, formats=["dxf"], output_dir=tmp, stem="layout")
            if not result.report.passed:
                print(
                    json.dumps(
                        {
                            "exported": False,
                            "verification": result.report.to_dict(),
                        },
                        indent=2,
                    )
                )
                return 2
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(result.files["dxf"]), out)
    except (OSError, ValueError, KeyError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(
        json.dumps(
            {
                "exported": True,
                "format": "dxf",
                "path": str(out),
                "units": "um",
                "polygon_count": len(result.geometry.polygons),
                "layers": list(result.geometry.layers()),
                "verification_status": result.report.status,
            },
            indent=2,
        )
    )
    return 0


def _cmd_interchange_import_dxf(args: argparse.Namespace) -> int:
    """Import supported DXF polygons to a Geometry IR JSON document."""
    from textlayout.interchange import read_dxf

    try:
        geometry = read_dxf(args.input, assume_unit=args.assume_unit)
        payload = {
            "schema": "textlayout.geometry.v1",
            "name": geometry.name,
            "units": "um",
            "layers": list(geometry.layers()),
            "polygons": [
                {"layer": polygon.layer, "points": [list(point) for point in polygon.points]}
                for polygon in geometry.polygons
            ],
            "metadata": dict(geometry.metadata),
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(
        json.dumps(
            {
                "imported": True,
                "format": "dxf",
                "path": str(out),
                "units": "um",
                "polygon_count": len(geometry.polygons),
                "layers": list(geometry.layers()),
            },
            indent=2,
        )
    )
    return 0


def _cmd_interchange_convert_touchstone(args: argparse.Namespace) -> int:
    """Convert a .s1p/.s2p file between Touchstone units/data formats."""
    from textlayout.interchange import read_touchstone, write_touchstone

    try:
        network = read_touchstone(args.input)
        out = write_touchstone(
            network,
            args.out,
            data_format=args.format,
            unit=args.unit,
        )
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(
        json.dumps(
            {
                "converted": True,
                "format": "touchstone",
                "path": str(out),
                "port_count": network.port_count,
                "sample_count": len(network.frequencies_hz),
                "reference_ohm": network.reference_ohm,
                "data_format": args.format,
                "frequency_unit": args.unit,
            },
            indent=2,
        )
    )
    return 0


def _append_epr_section_to_report(report_path: Path, epr_markdown: str) -> None:
    """Fold the EPR/coherence markdown into the main design report as one section.

    Demotes the EPR report's own top-level heading by one level so it nests
    under the design report instead of competing with it, then appends a
    horizontal rule + the demoted section. Never overwrites — the design
    report's capacitance/inductance content is untouched.
    """
    if not report_path.is_file():
        return
    demoted = "\n".join(
        f"#{line}" if line.startswith("#") else line
        for line in epr_markdown.splitlines()
    )
    existing = report_path.read_text(encoding="utf-8")
    report_path.write_text(
        existing.rstrip("\n") + "\n\n---\n\n" + demoted, encoding="utf-8"
    )


def _cmd_verify(args: argparse.Namespace) -> int:
    if args.reference:
        if args.spec or args.include_epr:
            raise ValueError(
                "--reference cannot be combined with a DSL spec or --include-epr"
            )
        from textlayout.verification.squadds_reference import validate

        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        try:
            payload = validate(Path(args.cache), out, offline=args.offline)
        except (OSError, ValueError, RuntimeError, KeyError, StopIteration) as exc:
            payload = {
                "mask_geometry_passed": False,
                "error": str(exc),
                "electrical_reproduction_status": "NOT_EVALUATED",
            }
        (out / "results.json").write_text(json.dumps(payload, indent=2) + "\n")
        print(json.dumps(payload, indent=2))
        return 0 if payload["mask_geometry_passed"] else 2
    if not args.spec:
        raise ValueError("verify requires a DSL spec or --reference")
    from textlayout import build_default_workflow

    workflow = build_default_workflow()
    spec = _load_spec(args.spec)
    report = workflow.verify_only(spec)
    payload = report.to_dict()
    payload["pdk_provenance"] = _pdk_provenance_payload(spec.technology)
    if getattr(args, "include_epr", False):
        payload["epr"] = _run_epr(spec, frequency_ghz=args.frequency_ghz).to_dict()
    print(json.dumps(payload, indent=2))
    return 0 if report.passed else 2


def _run_epr(
    spec: LayoutSpec, *, frequency_ghz: float | None, pdk: str | None = None
) -> "EPRResult":
    """Run the default EPR backend with PDK-backed materials and provenance.

    Every EPR result carries the exact PDK file (name, version, sha256,
    calibration status) its material assumptions came from — defaulting to
    ``generic_2metal`` (illustrative, NOT fabrication-ready) when the caller
    does not name one. Using a PDK never changes the honesty status: the
    analytical backend stays EPR_ANALYTICAL_ONLY.
    """
    from textlayout.epr import (
        DEFAULT_PDK_NAME,
        default_epr_backend,
        materials_db_from_pdk,
    )

    frequency = frequency_ghz
    if frequency is None:
        target = spec.target.get("frequency_ghz")
        frequency = (
            float(target) if isinstance(target, (int, float)) and target > 0 else 6.0
        )
    materials, pdk_provenance = materials_db_from_pdk(pdk or DEFAULT_PDK_NAME)
    result = default_epr_backend().analyze(
        spec, frequency_ghz=frequency, materials=materials
    )
    return result.model_copy(
        update={"pdk_provenance": pdk_provenance.model_dump(mode="json")}
    )


def _cmd_epr(args: argparse.Namespace) -> int:
    from textlayout.epr import EPR_STATUS_SKIPPED, write_epr_report

    spec = _load_spec(args.spec)
    try:
        result = _run_epr(spec, frequency_ghz=args.frequency_ghz, pdk=args.pdk)
    except FileNotFoundError as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 2
    payload = result.to_dict()
    if args.out:
        payload["files"] = write_epr_report(result, args.out)
    print(json.dumps(payload, indent=2))
    return 0 if result.status != EPR_STATUS_SKIPPED or not args.strict else 3


def _cmd_yield_jj(args: argparse.Namespace) -> int:
    from textlayout.yield_model import (
        FrequencyTarget,
        JJProcessModel,
        JunctionGeometry,
        run_jj_yield,
        write_yield_report,
    )

    process = JJProcessModel(
        target_jc_ua_per_um2=args.jc,
        wafer_jc_sigma_pct=args.wafer_sigma_pct,
        local_jc_sigma_pct=args.local_sigma_pct,
        cd_sigma_nm=args.cd_sigma_nm,
        junction_area_bias_um2=args.area_bias_um2,
        spatial_gradient_pct_per_mm=args.gradient_pct_per_mm,
    )
    junction = JunctionGeometry(width_um=args.width_um, height_um=args.height_um)
    target = FrequencyTarget(
        target_ghz=args.target_ghz, tolerance_mhz=args.tolerance_mhz
    )
    result = run_jj_yield(
        process=process,
        junction=junction,
        shunt_c_pf=args.shunt_c_pf,
        target=target,
        n_samples=args.n_samples,
        seed=args.seed,
    )
    payload = result.to_dict()
    if args.out:
        payload["files"] = write_yield_report(result, args.out)
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_yield_qubit_array(args: argparse.Namespace) -> int:
    from textlayout.yield_model import (
        FrequencyTarget,
        JJProcessModel,
        JunctionGeometry,
        run_qubit_array_yield,
        write_yield_report,
    )

    process = JJProcessModel(
        target_jc_ua_per_um2=args.jc,
        wafer_jc_sigma_pct=args.wafer_sigma_pct,
        local_jc_sigma_pct=args.local_sigma_pct,
        cd_sigma_nm=args.cd_sigma_nm,
        junction_area_bias_um2=args.area_bias_um2,
        spatial_gradient_pct_per_mm=args.gradient_pct_per_mm,
    )
    junction = JunctionGeometry(width_um=args.width_um, height_um=args.height_um)
    target = FrequencyTarget(
        target_ghz=args.target_ghz, tolerance_mhz=args.tolerance_mhz
    )
    result = run_qubit_array_yield(
        process=process,
        junction=junction,
        shunt_c_pf=args.shunt_c_pf,
        target=target,
        n_qubits=args.n_qubits,
        n_chips=args.n_chips,
        qubit_pitch_mm=args.qubit_pitch_mm,
        seed=args.seed,
    )
    payload = result.to_dict()
    if args.out:
        payload["files"] = write_yield_report(result, args.out)
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_chip_analyze(args: argparse.Namespace) -> int:
    from textlayout.chip_lattice import (
        run_chip_collision_yield,
        write_chip_yield_report,
    )

    lattice = _load_lattice(args.lattice)
    result = run_chip_collision_yield(lattice, n_samples=args.n_samples, seed=args.seed)
    payload = result.to_dict()
    if args.out:
        payload["files"] = write_chip_yield_report(result, args.out)
    print(json.dumps(payload, indent=2))
    return 0 if result.nominal_report.collision_free or not args.strict else 2


def _cmd_chip_optimize(args: argparse.Namespace) -> int:
    from textlayout.chip_lattice import optimize_frequencies, write_chip_optimize_report

    lattice = _load_lattice(args.lattice)
    result = optimize_frequencies(
        lattice, max_retune_mhz=args.max_retune_mhz, step_mhz=args.step_mhz
    )
    payload = result.to_dict()
    if args.out:
        payload["files"] = write_chip_optimize_report(result, args.out)
    print(json.dumps(payload, indent=2))
    return 0 if result.after.collision_free or not args.strict else 2


def _cmd_pdk_list(args: argparse.Namespace) -> int:
    from textlayout import build_default_workflow

    workflow = build_default_workflow()
    print(json.dumps({"technologies": workflow.technology_names}, indent=2))
    return 0


def _cmd_pdk_info(args: argparse.Namespace) -> int:
    from textlayout.knowledge.technology_library import PDKS_DIR
    from textlayout.pdk import load_pdk

    for pdk_path in sorted(PDKS_DIR.glob("*.yaml")):
        pdk = load_pdk(pdk_path)
        if pdk.name == args.name:
            payload = pdk.model_dump(mode="json")
            print(json.dumps(payload, indent=2))
            return 0
    print(
        json.dumps(
            {
                "error": "not a PDK-backed technology",
                "message": (
                    f"{args.name!r} is not loaded from a PDK YAML (it may be the "
                    "built-in generic_2metal Technology, which predates the PDK "
                    "schema). No richer PDK metadata is available."
                ),
            }
        ),
        file=sys.stderr,
    )
    return 1


def _load_predictions(path: str) -> "list[SimulatedPrediction]":
    from textlayout.measurement import load_predictions

    return load_predictions(path)


def _load_measurements(path: str) -> "list[MeasurementRecord]":
    from textlayout.measurement import load_measurements

    return load_measurements(path)


def _cmd_measurement_compare(args: argparse.Namespace) -> int:
    from textlayout.measurement import (
        build_comparison_summary,
        compare_all,
        pair_by_design_hash,
        write_comparison_bundle,
        write_comparison_report,
    )

    predictions = _load_predictions(args.predicted)
    measurements = _load_measurements(args.measured)
    pairs = pair_by_design_hash(predictions, measurements)
    residuals = compare_all(pairs)
    summary = build_comparison_summary(
        residuals,
        n_predictions=len(predictions),
        n_measurements=len(measurements),
        n_matched=len(pairs),
        any_synthetic=(not measurements) or any(m.synthetic for m in measurements),
        pdk_names=[p.pdk_name for p in predictions if p.pdk_name],
    )
    payload: dict[str, object] = {
        "summary": summary,
        "residuals": [r.model_dump(mode="json") for r in residuals],
    }
    if args.out:
        files = write_comparison_bundle(residuals, summary, args.out)
        # legacy artifact names kept for compatibility, under distinct keys
        legacy = write_comparison_report(residuals, args.out)
        files["legacy_json"] = legacy["json"]
        files["legacy_markdown"] = legacy["markdown"]
        payload["files"] = files
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_measurement_calibrate(args: argparse.Namespace) -> int:
    from textlayout.epr.pdk_bridge import resolve_pdk_path
    from textlayout.measurement import (
        build_calibration,
        build_overlay,
        write_calibration,
        write_calibration_report,
        write_overlay,
    )

    predictions = _load_predictions(args.predicted)
    measurements = _load_measurements(args.measured)
    calibration = build_calibration(
        predictions, measurements, synthetic=not args.production
    )
    base_pdk_path = resolve_pdk_path(args.base_pdk)
    overlay = build_overlay(
        predictions,
        measurements,
        base_pdk_path=base_pdk_path,
        input_files=[args.predicted, args.measured],
        min_samples=args.min_samples,
    )
    if args.production and overlay.is_synthetic:
        print(
            json.dumps(
                {
                    "error": "--production was passed but at least one measurement "
                    "record is marked synthetic; refusing to emit a "
                    "measurement-calibrated overlay from fixture data."
                },
                indent=2,
            )
        )
        return 2
    # The v0.3 payload put the calibration fields (`synthetic`, `corrections`,
    # `n_records`, ...) at the top level. Keep them there and add `overlay`
    # alongside, so existing consumers of `textlayout measurement calibrate`
    # keep working. See docs/deprecation_policy.md.
    payload: dict[str, object] = dict(calibration.to_dict())
    payload["overlay"] = overlay.to_dict()
    if args.out:
        out = Path(args.out)
        files = {
            "calibration": str(
                write_calibration(calibration, out / "calibration.yaml")
            ),
            "overlay": str(write_overlay(overlay, out / "calibrated_pdk_overlay.yaml")),
        }
        files.update(write_calibration_report(calibration, args.out))
        report = {
            "schema": "textlayout.measurement-calibration-report.v1",
            "overlay": overlay.to_dict(),
            "legacy_calibration": calibration.to_dict(),
        }
        json_path = out / "measurement_calibration_report.json"
        json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        md_path = out / "measurement_calibration_report.md"
        md_path.write_text(_render_overlay_markdown(overlay), encoding="utf-8")
        files["report_json"] = str(json_path)
        files["report_markdown"] = str(md_path)
        payload["files"] = files
    print(json.dumps(payload, indent=2))
    return 0


def _render_overlay_markdown(overlay: "CalibrationOverlay") -> str:
    lines = [
        f"# Measurement calibration — base PDK `{overlay.base_pdk_name}` "
        f"v{overlay.base_pdk_version}",
        "",
        f"- **Status:** **{overlay.calibration_status}** "
        f"(synthetic inputs: {overlay.is_synthetic})",
        f"- **Fabrication readiness:** {overlay.fabrication_readiness}",
        f"- **Base PDK sha256:** `{overlay.base_pdk_hash_sha256}`",
        f"- **Fit method:** {overlay.fit_method}",
        f"- **Fitted:** {overlay.fit_timestamp}",
        f"- Records used: {len(overlay.records_used)} · rejected/unmatched: "
        f"{len(overlay.records_rejected)}",
        "",
        "## Correction factors",
        "",
        "| Factor | Scale | Uncertainty (MAD %) | N | Status |",
        "| --- | --- | --- | --- | --- |",
    ]
    for factor in overlay.factors.values():
        scale = f"{factor.scale:.6g}" if factor.scale is not None else "—"
        unc = (
            f"{factor.uncertainty_pct:.2f}%"
            if factor.uncertainty_pct is not None
            else "—"
        )
        lines.append(
            f"| {factor.name} | {scale} | {unc} | {factor.n_pairs} | {factor.status} |"
        )
    if overlay.jc_sigma_update_pct is not None:
        lines += [
            "",
            f"- Updated wafer-level Jc sigma estimate: {overlay.jc_sigma_update_pct:.3f}%",
        ]
    if overlay.warnings:
        lines += ["", "## Warnings", ""]
        lines += [f"- {w}" for w in overlay.warnings]
    lines += [
        "",
        "## Honesty statement",
        "",
        "A calibration overlay is NOT foundry qualification. Factors fitted from",
        "synthetic fixtures (SYNTHETIC_CALIBRATION_ONLY) demonstrate the pipeline",
        "and say nothing about any real process. Apply with",
        "`textlayout pdk apply-calibration`; the base PDK file is never edited.",
        "",
    ]
    return "\n".join(lines)


def _cmd_pdk_apply_calibration(args: argparse.Namespace) -> int:
    from textlayout.epr.pdk_bridge import resolve_pdk_path
    from textlayout.measurement import apply_overlay_to_pdk, load_overlay
    from textlayout.pdk.provenance import describe_pdk_file

    overlay = load_overlay(args.overlay)
    base_path = resolve_pdk_path(args.base)
    try:
        out_path = apply_overlay_to_pdk(base_path, overlay, args.out)
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 2
    calibrated = describe_pdk_file(out_path)
    print(
        json.dumps(
            {
                "calibrated_pdk": str(out_path),
                "calibrated_pdk_provenance": calibrated.model_dump(mode="json"),
                "base_pdk_hash_sha256": overlay.base_pdk_hash_sha256,
                "calibration_status": overlay.calibration_status,
                "is_synthetic": overlay.is_synthetic,
                "note": "Use the calibrated file downstream, e.g. "
                f"`textlayout epr <spec> --pdk {out_path}`.",
            },
            indent=2,
        )
    )
    return 0


def _cmd_evidence_check(args: argparse.Namespace) -> int:
    """Validate an evidence ledger: schema + every recorded state transition.

    Exit 0 when the chain is legal, 3 when a claim was promoted illegally (for
    example a hand-edited ledger that raised SKIPPED_SOLVER_ABSENT straight to
    PHYSICS_VERIFIED). Intended for CI over stored evidence.
    """
    from textlayout.evidence import EvidenceError, EvidenceLedger

    payload = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
    try:
        ledger = EvidenceLedger.from_dict(payload)
    except (EvidenceError, ValueError) as exc:
        print(
            json.dumps(
                {"ok": False, "ledger": str(args.ledger), "error": str(exc)}, indent=2
            )
        )
        return 3
    current = ledger.current
    print(
        json.dumps(
            {
                "ok": True,
                "ledger": str(args.ledger),
                "quantity": ledger.quantity,
                "n_records": len(ledger.history),
                "current_status": current.status.value if current else None,
                "current_confidence": (
                    current.confidence_class.name if current else "NONE"
                ),
                "transitions_validated": max(len(ledger.history) - 1, 0),
            },
            indent=2,
        )
    )
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    from textlayout.doctor import render_text, run_doctor

    report = run_doctor(
        output_dir=args.out,
        strict=args.strict,
        strict_em=args.strict_em,
        strict_fullchip=args.strict_fullchip,
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(render_text(report))
    return 0 if report.ok else 1


def _cmd_update_check(args: argparse.Namespace) -> int:
    """Explicit update check; exit 10 means a newer release is available."""
    from textlayout.updates import (
        UpdateStatus,
        check_for_updates,
        default_state_path,
        load_update_state,
        record_update_result,
        save_update_state,
    )

    result = check_for_updates(__version__, timeout=args.timeout)
    state_path = default_state_path()
    state = record_update_result(load_update_state(state_path), result)
    save_update_state(state_path, state)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(f"Current version: {result.current_version}")
        print(f"Latest version: {result.latest_version or 'none published'}")
        print(f"Status: {result.status.value}")
        if result.release is not None:
            print(f"Release notes: {result.release.html_url}")
        if result.download_url:
            print(f"Download: {result.download_url}")
        if result.message:
            print(result.message)
    if result.status is UpdateStatus.UPDATE_AVAILABLE:
        return 10
    if result.status is UpdateStatus.UNAVAILABLE:
        return 1
    return 0


def _emit_theory_result(result: object, *, as_json: bool) -> int:
    """Print a theory-calculator result; exit 1 when the model is invalid.

    Invalid inputs (ValueError) are handled by the callers as exit 2,
    matching argparse usage errors.
    """
    from textlayout.quantum.theory import TheoryResult

    assert isinstance(result, TheoryResult)
    payload = result.to_dict()
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"{payload['calculator']}: valid={payload['valid']}")
        for key, value in payload["values"].items():
            print(f"  {key}: {value}")
        for warning in payload["warnings"]:
            print(f"  warning: {warning}")
    return 0 if result.valid else 1


def _theory_error(exc: ValueError) -> int:
    print(json.dumps({"error": "ValueError", "message": str(exc)}), file=sys.stderr)
    return 2


def _cmd_theory_jpa(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import jpa_gain

    try:
        result = jpa_gain(
            f_signal_hz=args.f_ghz * 1e9,
            kappa_ext_hz=args.kappa_ext_mhz * 1e6,
            kappa_int_hz=args.kappa_int_mhz * 1e6,
            g_p_hz=args.g_p_mhz * 1e6 if args.g_p_mhz is not None else None,
            rho=args.rho,
            detuning_hz=args.detuning_mhz * 1e6,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_convert(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import conversion_efficiency

    try:
        result = conversion_efficiency(
            g_hz=args.g_mhz * 1e6,
            kappa_a_hz=args.kappa_a_mhz * 1e6,
            kappa_b_hz=args.kappa_b_mhz * 1e6,
            detuning_a_hz=args.detuning_a_mhz * 1e6,
            detuning_b_hz=args.detuning_b_mhz * 1e6,
            extraction_a=args.extraction_a,
            extraction_b=args.extraction_b,
            thermal_occupation=args.thermal_occupation,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_squid(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import squid_flux_modulation

    try:
        result = squid_flux_modulation(
            ic_total_a=args.ic_ua * 1e-6,
            ec_hz=args.ec_mhz * 1e6,
            flux_ratio=args.flux_ratio,
            asymmetry=args.asymmetry,
            loop_inductance_ph=args.loop_inductance_ph,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_squeeze(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import squeezing_noise_budget

    gain_linear = args.gain_linear
    if args.gain_db is not None:
        gain_linear = 10.0 ** (args.gain_db / 10.0)
    try:
        result = squeezing_noise_budget(
            r=args.r,
            squeezing_db=args.squeezing_db,
            gain_linear=gain_linear,
            f_hz=args.f_ghz * 1e9 if args.f_ghz is not None else None,
            claimed_n_add=args.claimed_n_add,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_kinetic(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import kinetic_inductance

    try:
        result = kinetic_inductance(
            lambda_m=args.lambda_nm * 1e-9,
            thickness_m=args.thickness_nm * 1e-9,
            width_m=args.width_um * 1e-6 if args.width_um is not None else None,
            effective_width_m=(
                args.effective_width_um * 1e-6
                if args.effective_width_um is not None
                else None
            ),
            crowding_factor=args.crowding_factor,
            geometric_inductance_per_m=(
                args.l_geo_nh_per_m * 1e-9
                if args.l_geo_nh_per_m is not None
                else None
            ),
            capacitance_per_m=(
                args.capacitance_pf_per_m * 1e-12
                if args.capacitance_pf_per_m is not None
                else None
            ),
            z0_ohm=args.z0_ohm,
            phase_velocity_m_per_s=args.vp_m_per_s,
            epsilon_eff=args.epsilon_eff,
            f_geometric_hz=(
                args.f_geo_ghz * 1e9 if args.f_geo_ghz is not None else None
            ),
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_mattis_bardeen(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import mattis_bardeen

    temperature_k = args.temperature_k
    if args.temperature_mk is not None:
        temperature_k = args.temperature_mk * 1e-3
    try:
        result = mattis_bardeen(
            f_hz=args.f_ghz * 1e9,
            temperature_k=temperature_k,
            tc_k=args.tc_k,
            lambda0_m=args.lambda_nm * 1e-9,
            sigma_n_s_per_m=args.sigma_n,
            resistivity_ohm_m=(
                args.resistivity_uohm_cm * 1e-8
                if args.resistivity_uohm_cm is not None
                else None
            ),
            delta_uev=args.delta_uev,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_tls(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import TlsChannel, tls_loss_budget

    try:
        channels = []
        for spec in args.channel:
            parts = spec.split(":")
            if len(parts) not in (3, 5) or not parts[0].strip():
                raise ValueError(
                    f"invalid --channel {spec!r}: expected "
                    "name:participation:tan_delta or "
                    "name:participation:tan_delta:tan_delta_low:tan_delta_high"
                )
            numbers = [float(part) for part in parts[1:]]
            channels.append(
                TlsChannel(
                    name=parts[0].strip(),
                    participation=numbers[0],
                    tan_delta=numbers[1],
                    tan_delta_low=numbers[2] if len(numbers) == 4 else None,
                    tan_delta_high=numbers[3] if len(numbers) == 4 else None,
                )
            )
        result = tls_loss_budget(
            channels,
            f_hz=args.f_ghz * 1e9 if args.f_ghz is not None else None,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _parse_loss_budget_channel(spec: str) -> dict[str, Any]:
    """Parse one ``--channel`` spec for ``theory loss-budget``.

    TLS: ``name:tls:p_lo,p_nom,p_hi:td_lo,td_nom,td_hi[:status
    [:provenance[:measurement]]]``. Rate: ``name:rate:invq_lo,invq_nom,
    invq_hi[:status[:provenance[:measurement]]]``. A high bound of
    ``inf`` means the loss is unbounded above (no Q floor).
    """
    parts = spec.split(":", 6)
    if len(parts) < 3 or not parts[0].strip():
        raise ValueError(
            f"invalid --channel {spec!r}: expected "
            "name:tls:p_lo,p_nom,p_hi:td_lo,td_nom,td_hi[...]"
            " or name:rate:invq_lo,invq_nom,invq_hi[...]"
        )
    name, kind = parts[0].strip(), parts[1].strip()
    channel: dict[str, Any] = {"name": name, "kind": kind}
    rest = parts[2:]
    if kind == "tls":
        if len(rest) < 2:
            raise ValueError(
                f"invalid --channel {spec!r}: a TLS channel needs "
                "participation and tan_delta triples"
            )
        try:
            p_values = [float(v) for v in rest[0].split(",")]
            td_values = [float(v) for v in rest[1].split(",")]
        except ValueError:
            raise ValueError(
                f"invalid --channel {spec!r}: participation and "
                "tan_delta triples must be numbers"
            ) from None
        if len(p_values) != 3 or len(td_values) != 3:
            raise ValueError(
                f"invalid --channel {spec!r}: participation and "
                "tan_delta triples need exactly 3 values each"
            )
        channel["p_low"], channel["p_nominal"], channel["p_high"] = p_values
        (
            channel["tan_delta_low"],
            channel["tan_delta_nominal"],
            channel["tan_delta_high"],
        ) = td_values
        extra = rest[2:]
    elif kind == "rate":
        try:
            inv_q = [float(v) for v in rest[0].split(",")]
        except ValueError:
            raise ValueError(
                f"invalid --channel {spec!r}: inv_q triple must be "
                "numbers"
            ) from None
        if len(inv_q) != 3:
            raise ValueError(
                f"invalid --channel {spec!r}: inv_q triple needs "
                "exactly 3 values"
            )
        channel["inv_q_low"], channel["inv_q_nominal"], channel[
            "inv_q_high"
        ] = inv_q
        extra = rest[1:]
    else:
        raise ValueError(
            f"invalid --channel {spec!r}: kind must be 'tls' or 'rate'"
        )
    if extra:
        channel["status"] = extra[0].strip() or "assumed"
    if len(extra) > 1:
        channel["provenance"] = extra[1]
    if len(extra) > 2:
        channel["measurement"] = extra[2]
    return channel


def _cmd_theory_loss_budget(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import (
        LOSS_BUDGET_DEFAULT_SAMPLES,
        LOSS_BUDGET_DEFAULT_SEED,
        loss_budget,
    )

    try:
        channels: list[dict[str, Any]] = []
        f_ghz: float | None = args.f_ghz
        n_samples: int | None = args.samples
        seed: int | None = args.seed
        if args.channels_file is not None:
            try:
                payload = json.loads(Path(args.channels_file).read_text())
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(
                    f"cannot read channels file {args.channels_file!r}: "
                    f"{exc}"
                ) from None
            if not isinstance(payload, dict):
                raise ValueError(
                    f"channels file {args.channels_file!r} must contain "
                    "a JSON object"
                )
            file_channels = payload.get("channels")
            if not isinstance(file_channels, list):
                raise ValueError(
                    f"channels file {args.channels_file!r} needs a "
                    "'channels' list"
                )
            channels.extend(file_channels)
            if f_ghz is None and payload.get("f_ghz") is not None:
                f_ghz = float(payload["f_ghz"])
            if n_samples is None and payload.get("samples") is not None:
                n_samples = int(payload["samples"])
            if seed is None and payload.get("seed") is not None:
                seed = int(payload["seed"])
        if args.channel:
            channels.extend(
                _parse_loss_budget_channel(spec) for spec in args.channel
            )
        if not channels:
            raise ValueError(
                "at least one loss channel is required "
                "(--channel or --channels-file)"
            )
        result = loss_budget(
            channels,
            f_hz=f_ghz * 1e9 if f_ghz is not None else None,
            n_samples=(
                n_samples
                if n_samples is not None
                else LOSS_BUDGET_DEFAULT_SAMPLES
            ),
            seed=seed if seed is not None else LOSS_BUDGET_DEFAULT_SEED,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_twpa_kerr(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import asymmetric_squid_kerr

    try:
        result = asymmetric_squid_kerr(
            r=args.r,
            flux_ratio=args.flux_ratio,
            i_js0_ua=args.i_ua,
            c_gnd_ff=args.cgnd_ff,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_twpa_snail(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import snail_kerr

    try:
        result = snail_kerr(
            r=args.r,
            i0_ua=args.i0_ua,
            cg_ff=args.cg_ff,
            flux_ratio=args.flux_ratio,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_twpa(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import twpa_gain

    try:
        result = twpa_gain(
            r=args.r,
            flux_ratio=args.flux_ratio,
            i_js0_ua=args.i_ua,
            c_gnd_ff=args.cgnd_ff,
            c_js_ff=args.cjs_ff,
            f_pump_hz=args.f_pump_ghz * 1e9,
            f_signal_hz=args.f_signal_ghz * 1e9,
            n_cells=args.n_cells,
            alpha_p_per_cell_rad=args.alpha_p_per_cell,
            theta_nl_rad=args.theta_nl,
            cell_length_um=args.cell_length_um,
            l_series_ph=args.l_series_ph,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_twpa_phase_match(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import twpa_phase_match

    try:
        result = twpa_phase_match(
            r=args.r,
            flux_ratio=args.flux_ratio,
            i_js0_ua=args.i_ua,
            c_gnd_ff=args.cgnd_ff,
            c_js_ff=args.cjs_ff,
            f_pump_hz=args.f_pump_ghz * 1e9,
            alpha_p_per_cell_rad=args.alpha_p_per_cell,
            n_cells=args.n_cells,
            l_series_ph=args.l_series_ph,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_twpa_balanced(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import balanced_twpa

    try:
        result = balanced_twpa(
            eta=args.eta,
            amplitude_imbalance_db=args.amplitude_imbalance_db,
            phase_imbalance_deg=args.epsilon_deg,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_material(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import material_properties

    try:
        result = material_properties(args.name)
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _plot_options(args: argparse.Namespace) -> PlotOptions:
    from textlayout.plotting.render import PlotOptions

    return PlotOptions(
        title=args.title or "",
        xlabel=args.xlabel or "",
        ylabel=args.ylabel or "",
        xlim=tuple(args.xlim) if args.xlim else None,
        ylim=tuple(args.ylim) if args.ylim else None,
        xscale=args.xscale,
        yscale=args.yscale,
        grid=not args.no_grid,
        legend=not args.no_legend,
        style=args.style,
        figsize=tuple(args.figsize) if args.figsize else None,
        dpi=args.dpi,
    )


def _emit_plot(result: object, *, kind: str) -> int:
    from textlayout.plotting.render import ExportResult

    assert isinstance(result, ExportResult)
    print(json.dumps({"plot": kind, **result.summary()}, indent=2))
    return 0


def _plot_error(exc: Exception) -> int:
    print(
        json.dumps({"error": type(exc).__name__, "message": str(exc)}),
        file=sys.stderr,
    )
    return 2


def _cmd_plot_gain(args: argparse.Namespace) -> int:
    from textlayout.plotting.render import export_plot
    from textlayout.plotting.sources import TwpaSweepParams, twpa_gain_sweep

    try:
        data = twpa_gain_sweep(
            TwpaSweepParams(
                r=args.r,
                flux_ratio=args.flux_ratio,
                i_js0_ua=args.i_ua,
                c_gnd_ff=args.cgnd_ff,
                c_js_ff=args.cjs_ff,
                f_pump_ghz=args.f_pump_ghz,
                n_cells=args.n_cells,
                alpha_p_per_cell_rad=args.alpha_p_per_cell,
                theta_nl_rad=args.theta_nl,
                cell_length_um=args.cell_length_um,
                l_series_ph=args.l_series_ph,
            ),
            f_start_ghz=args.f_start_ghz,
            f_stop_ghz=args.f_stop_ghz,
            n_points=args.n_points,
        )
        result = export_plot(
            data,
            _plot_options(args),
            kind="gain",
            out=args.out,
            image_formats=tuple(args.format or ["png"]),
            data_formats=tuple(args.data_out or ["csv", "json", "npz"]),
        )
    except (ValueError, OSError) as exc:
        return _plot_error(exc)
    return _emit_plot(result, kind="gain")


def _cmd_plot_sparam(args: argparse.Namespace) -> int:
    from textlayout.plotting.data import load_touchstone
    from textlayout.plotting.render import export_plot

    try:
        data = load_touchstone(
            args.import_file,
            params=tuple(args.param or ["S21"]),
            magnitude=args.magnitude,
        )
        result = export_plot(
            data,
            _plot_options(args),
            kind="sparam",
            out=args.out,
            image_formats=tuple(args.format or ["png"]),
            data_formats=tuple(args.data_out or ["csv", "json", "npz"]),
        )
    except (ValueError, OSError) as exc:
        return _plot_error(exc)
    return _emit_plot(result, kind="sparam")


def _cmd_plot_ringdown(args: argparse.Namespace) -> int:
    from textlayout.plotting.render import export_plot
    from textlayout.plotting.sources import ringdown_envelope

    try:
        data = ringdown_envelope(
            f0_ghz=args.f0_ghz, q=args.q, t_max_ns=args.t_max_ns, n_points=args.n_points
        )
        result = export_plot(
            data,
            _plot_options(args),
            kind="ringdown",
            out=args.out,
            image_formats=tuple(args.format or ["png"]),
            data_formats=tuple(args.data_out or ["csv", "json", "npz"]),
        )
    except (ValueError, OSError) as exc:
        return _plot_error(exc)
    return _emit_plot(result, kind="ringdown")


def _cmd_plot_xy(args: argparse.Namespace) -> int:
    from textlayout.plotting.data import PlotData, load_csv, load_plot_data, load_touchstone
    from textlayout.plotting.render import export_plot

    try:
        suffix = Path(args.import_file).suffix.casefold()
        if suffix == ".csv":
            # Forward the selected x column: the importer defaults to
            # the first column, and the later check alone cannot recover
            # a non-first x axis (Codex review on PR #114).
            data = load_csv(args.import_file, x_column=args.x_col)
        elif suffix in {".s1p", ".s2p"}:
            # Pass the requested series into the Touchstone importer:
            # it defaults to S21 only, so a .s1p file (S11 only) or a
            # --y-col S11/S12/S22 request would otherwise fail at load.
            if args.y_col:
                params = tuple(args.y_col)
            elif suffix == ".s1p":
                params = ("S11",)
            else:
                params = ("S11", "S21", "S12", "S22")
            data = load_touchstone(args.import_file, params=params)
        else:
            data = load_plot_data(args.import_file)
        if args.y_col:
            wanted = set(args.y_col)
            kept = tuple(s for s in data.series if s.label in wanted)
            missing = wanted - {s.label for s in data.series}
            if missing:
                raise ValueError(f"{args.import_file}: no column(s) {', '.join(sorted(missing))}")
            data = PlotData(
                data.x,
                data.x_label,
                kept,
                y_label=data.y_label,
                provenance=data.provenance,
                source_name=data.source_name,
            )
        if args.x_col and args.x_col != data.x_label:
            raise ValueError(
                f"{args.import_file}: x column is {data.x_label!r}, not {args.x_col!r}"
            )
        result = export_plot(
            data,
            _plot_options(args),
            kind="xy",
            out=args.out,
            image_formats=tuple(args.format or ["png"]),
            data_formats=tuple(args.data_out or ["csv", "json", "npz"]),
        )
    except (ValueError, OSError) as exc:
        return _plot_error(exc)
    return _emit_plot(result, kind="xy")


def _cmd_cad_new(args: argparse.Namespace) -> int:
    from textlayout.cad import CadDocument, CadLayer

    doc = CadDocument(args.name, grid_um=args.grid_um)
    for layer_name in args.layer or []:
        doc.add_layer(CadLayer(layer_name))
    doc.save(args.out)
    print(f"Wrote CAD document {args.out} (state: Draft).")
    return 0


def _cmd_cad_drc(args: argparse.Namespace) -> int:
    from textlayout.cad import CadDocument, DrcContext, get_profile

    try:
        doc = CadDocument.load(args.document)
        profile = get_profile(args.profile)
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 2
    bounds: tuple[float, float, float, float] | None = None
    if args.chip_bounds_um:
        raw_bounds = [float(v) for v in args.chip_bounds_um]
        if len(raw_bounds) != 4:
            print(json.dumps({"error": "ValueError", "message": "--chip-bounds needs 4 values"}), file=sys.stderr)
            return 2
        bounds = (raw_bounds[0], raw_bounds[1], raw_bounds[2], raw_bounds[3])
    context = DrcContext(
        deposition=args.deposition,
        patterning=args.patterning,
        film_thickness_um=args.film_thickness_um,
        resist_thickness_um=args.resist_thickness_um,
        chip_bounds_um=bounds,
    )
    report = doc.verify(profile, context)
    payload = report.to_dict()
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"DRC profile {profile.profile_id} ({profile.name}): "
              f"{'PASS' if report.passed else 'FAIL'} "
              f"({len(report.errors)} errors, {len(report.warnings)} warnings)")
        for finding in report.findings:
            print(f"[{finding.severity.upper()}] {finding.rule_id}: {finding.message}")
        for skipped in report.skipped:
            print(f"[skipped] {skipped}")
    return 0 if report.passed else 1


def _cmd_cad_export(args: argparse.Namespace) -> int:
    from textlayout.cad import CadDocument, get_profile
    from textlayout.exporters.gds_exporter import GdsExporter
    from textlayout.exporters.json_exporter import JsonExporter
    from textlayout.knowledge import GENERIC_2METAL

    try:
        doc = CadDocument.load(args.document)
        profile = get_profile(args.profile)
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 2
    # "Failed verification never exports" (AGENTS.md invariant 3): verify
    # fresh against an explicit profile before writing anything. Loading
    # always resets a document to Draft, so a stored verdict cannot
    # authorize this export either. Default DRC context: checks that need
    # process inputs (F2/F3/F13) are skipped, not assumed.
    report = doc.verify(profile)
    if not report.passed:
        print(json.dumps({
            "error": "DrcFailed",
            "message": (
                f"Refusing to export: DRC profile {profile.profile_id} failed "
                f"({len(report.errors)} errors). Run `textlayout cad drc` for "
                "the findings; no file was written."
            ),
            "profile": profile.profile_id,
            "errors": [f.rule_id for f in report.findings if f.severity == "error"],
        }), file=sys.stderr)
        return 1
    geometry = doc.to_geometry()
    out = Path(args.out)
    try:
        if args.format == "json":
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(JsonExporter().render(geometry, GENERIC_2METAL) + "\n", encoding="utf-8")
        else:
            GdsExporter().write(geometry, GENERIC_2METAL, out)
    except Exception as exc:  # noqa: BLE001 - export errors are user-facing
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 1
    print(f"Wrote {args.format} geometry to {out} (CAD state: {doc.state}).")
    return 0


def _mesh_spec_from_args(args: argparse.Namespace) -> MeshSpec:
    from textlayout.mesh.classification import MeshSpec

    if args.preset != "custom":
        if args.frequency_ghz is None or args.smallest_feature_um is None:
            raise ValueError("--preset requires --frequency-ghz and --smallest-feature-um")
        spec = MeshSpec.from_preset(
            args.preset,
            frequency_ghz=args.frequency_ghz,
            epsilon_eff=args.eps_eff,
            smallest_feature_um=args.smallest_feature_um,
            has_jj=args.has_jj,
            element_order=args.element_order,
        )
        # Explicit sizes are preserved, not discarded: a preset plus
        # --cell-size-x-um 100 is an anisotropic spec, and the
        # downstream validation (worst-axis classification, to_controls
        # anisotropy rejection) handles it honestly. An overridden
        # spec is no longer the preset, so it is labelled custom.
        overrides: dict[str, object] = {}
        if args.cell_size_um is not None:
            overrides["cell_size_um"] = args.cell_size_um
        for key, value in (
            ("cell_size_x_um", args.cell_size_x_um),
            ("cell_size_y_um", args.cell_size_y_um),
            ("cell_size_z_um", args.cell_size_z_um),
        ):
            if value is not None:
                overrides[key] = value
        if overrides:
            overrides["preset"] = "custom"
            return spec.model_copy(update=overrides)
        return spec
    return MeshSpec(
        preset="custom",
        cell_size_um=args.cell_size_um if args.cell_size_um is not None else 50.0,
        cell_size_x_um=args.cell_size_x_um,
        cell_size_y_um=args.cell_size_y_um,
        cell_size_z_um=args.cell_size_z_um,
        element_order=args.element_order,
        frequency_ghz=args.frequency_ghz,
        epsilon_eff=args.eps_eff,
        smallest_feature_um=args.smallest_feature_um,
        has_jj=args.has_jj,
    )


def _mesh_gci_from_args(args: argparse.Namespace) -> GciResult | None:
    from textlayout.mesh.classification import richardson_gci, two_point_gci

    if args.gci_values:
        values = [float(v) for v in args.gci_values.split(",")]
        if len(values) != 3:
            raise ValueError("--gci needs exactly three values: fine,medium,coarse")
        return richardson_gci(values[0], values[1], values[2], ratio=args.gci_ratio)
    if args.gci_two_values:
        values = [float(v) for v in args.gci_two_values.split(",")]
        if len(values) != 2:
            raise ValueError("--gci-two needs exactly two values: fine,coarse")
        if args.assumed_order is None:
            raise ValueError("--gci-two needs --assumed-order")
        return two_point_gci(
            values[0], values[1], ratio=args.gci_ratio, assumed_order=args.assumed_order
        )
    return None


def _cmd_mesh_classify(args: argparse.Namespace) -> int:
    from textlayout.mesh.classification import MeshThresholds, classify

    try:
        spec = _mesh_spec_from_args(args)
        gci = _mesh_gci_from_args(args)
        thresholds = (
            MeshThresholds(**json.loads(args.thresholds_json)) if args.thresholds_json else None
        )
        result = classify(spec, thresholds, gci=gci)
    except ValueError as exc:
        print(json.dumps({"error": "ValueError", "message": str(exc)}), file=sys.stderr)
        return 2
    payload = {
        "spec": spec.model_dump(mode="json"),
        "classification": result.to_dict(),
        "gci": gci.to_dict() if gci is not None else None,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"Mesh classification: {result.label.upper()}")
        for reason in result.reasons:
            print(f"  - {reason}")
        for warning in result.warnings:
            print(f"  warning: {warning}")
    return 0


def _cmd_mesh_ladder(args: argparse.Namespace) -> int:
    from textlayout.mesh.classification import build_ladder

    try:
        finest = _mesh_spec_from_args(args)
        ladder = build_ladder(finest, steps=args.steps, ratio=args.ratio)
    except ValueError as exc:
        print(json.dumps({"error": "ValueError", "message": str(exc)}), file=sys.stderr)
        return 2
    payload = {
        "steps": len(ladder),
        "ratio": args.ratio,
        "specs": [spec.model_dump(mode="json") for spec in ladder],
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"Mesh ladder: {len(ladder)} levels, ratio {args.ratio} (coarse -> fine):")
        for index, spec in enumerate(ladder):
            print(f"  level {index}: cell {spec.cell_size_um:g} um, order {spec.element_order}")
    return 0


def _cmd_mesh_generate(args: argparse.Namespace) -> int:
    from textlayout.cad import CadDocument
    from textlayout.mesh.gmsh_pipeline import SubstrateStack, mesh_geometry, write_manifest

    try:
        doc = CadDocument.load(args.cad)
        spec = _mesh_spec_from_args(args)
        # Anisotropic per-axis sizes raise here (the Gmsh pipeline takes
        # scalar sizes only); exit 2 with a JSON error, not a traceback.
        controls = spec.to_controls()
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = mesh_geometry(
        doc.to_geometry(),
        SubstrateStack(),
        out / "model.msh",
        controls=controls,
    )
    manifest_path = write_manifest(manifest, out / "mesh-manifest.json")
    payload = manifest.model_dump(mode="json", by_alias=True)
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"Mesh status: {manifest.status} (manifest: {manifest_path})")
        if manifest.reason:
            print(f"  {manifest.reason}")
        print("  openEMS FDTD grid: planned — MeshSpec cell sizes are recorded in the")
        print("  manifest; the Octave driver still uses its geometry snapping rules.")
    return 0 if manifest.mesh_available else 1


def _cmd_setup_list(args: argparse.Namespace) -> int:
    from textlayout.provisioning import current_platform, install_route, list_tools

    rows = []
    for tool in list_tools():
        route = install_route(tool)
        rows.append(
            {
                "tool": tool,
                "platform": current_platform(),
                "method": route.method if route else "none",
                "install_command": route.command if route else "",
                "runnable": bool(route and route.argv is not None),
                "note": route.note if route else "",
            }
        )
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for row in rows:
            command = row["install_command"] or "(no one-command installer)"
            print(f"{row['tool']}: [{row['method']}] {command}")
            if row["note"]:
                print(f"  {row['note']}")
    return 0


def _cmd_setup_install(args: argparse.Namespace) -> int:
    from textlayout.setup import confirmed_install

    result = confirmed_install(
        args.tool,
        confirm=args.confirm,
        log_path=Path(args.log) if args.log else None,
    )
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(f"setup install {args.tool}: {result.status}")
        if result.command:
            print(f"  command: {result.command}")
        if result.detail:
            print(f"  {result.detail}")
    return 0 if result.status == "installed" else 1
def _emit_model_result(model: object, *, as_json: bool) -> int:
    """Print a pydantic result (transmon prediction / L_s diagnosis)."""
    payload = model.model_dump(mode="json")  # type: ignore[attr-defined]
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"{payload.get('schema_version', 'result')}")
        for key, value in payload.items():
            if key == "schema_version":
                continue
            print(f"  {key}: {value}")
    return 0


def _cmd_theory_transmon(args: argparse.Namespace) -> int:
    from textlayout.quantum.transmon_prediction import (
        SeriesLTransmonSpectrum,
        TransmonPrediction,
        predict_from_geometry,
        transmon_spectrum_series_l,
    )

    result: SeriesLTransmonSpectrum | TransmonPrediction
    try:
        if args.ej_ghz is not None or args.ec_ghz is not None:
            if args.ej_ghz is None or args.ec_ghz is None:
                raise ValueError(
                    "direct route needs both --ej-ghz and --ec-ghz"
                )
            if args.lj_nh is not None:
                raise ValueError(
                    "give either --lj-nh (geometry route) or "
                    "--ej-ghz/--ec-ghz (direct route), not both"
                )
            result = transmon_spectrum_series_l(
                args.ej_ghz,
                args.ec_ghz,
                args.ls_ph,
                c_j_ff=args.cj_ff,
                l_s_source=args.ls_source,
            )
        else:
            if args.lj_nh is None:
                raise ValueError(
                    "give --lj-nh (geometry route) or --ej-ghz/--ec-ghz "
                    "(direct route)"
                )
            for name in ("cross_length_um", "claw_length_um", "ground_spacing_um"):
                if getattr(args, name) is None:
                    raise ValueError(
                        f"geometry route needs --{name.replace('_', '-')}"
                    )
            result = predict_from_geometry(
                args.lj_nh,
                args.cross_length_um,
                args.claw_length_um,
                args.ground_spacing_um,
                l_s_ph=args.ls_ph,
                l_s_source=args.ls_source,
                c_j_ff=args.cj_ff,
            )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_model_result(result, as_json=args.json)


def _cmd_theory_ls_diagnosis(args: argparse.Namespace) -> int:
    from textlayout.quantum.transmon_prediction import joint_ls_diagnosis

    try:
        result = joint_ls_diagnosis(
            args.ej_ghz,
            args.ec_ghz,
            args.f01_meas_ghz,
            args.alpha_meas_mhz,
            c_j_ff=args.cj_ff,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_model_result(result, as_json=args.json)


def _cmd_theory_series_shift(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import series_inductance_shift

    try:
        result = series_inductance_shift(
            l_series_h=args.ls_ph * 1e-12,
            l_total_h=args.l_tot_nh * 1e-9,
            f0_hz=args.f_ghz * 1e9 if args.f_ghz is not None else None,
            z0_ohm=args.z0_ohm,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_resonator(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import resonator_parasitic_budget

    try:
        result = resonator_parasitic_budget(
            f_geometric_hz=args.f_ghz * 1e9,
            l_geometric_h=args.l_geo_nh * 1e-9,
            l_kinetic_h=args.l_kinetic_ph * 1e-12,
            l_parasitic_distributed_h=args.l_parasitic_ph * 1e-12,
            l_series_lumped_h=args.l_series_ph * 1e-12,
            z0_geometric_ohm=args.z0_ohm,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_mutual(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import mutual_inductance_bound

    try:
        result = mutual_inductance_bound(
            length_m=args.length_mm * 1e-3,
            spacing_m=args.spacing_um * 1e-6,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_wirebond(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import wirebond_inductance

    try:
        result = wirebond_inductance(
            length_mm=args.length_mm,
            n_parallel=args.n_parallel,
            f_hz=args.f_ghz * 1e9 if args.f_ghz is not None else None,
            near_flux_tunable=args.near_flux_tunable,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_airbridge(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import airbridge_inductance

    try:
        result = airbridge_inductance(
            length_um=args.length_um,
            width_um=args.width_um,
            f_hz=args.f_ghz * 1e9 if args.f_ghz is not None else None,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)

def _cmd_theory_kappa(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import purcell_filter_kappa

    try:
        result = purcell_filter_kappa(
            f_qubit_hz=args.fq_ghz * 1e9,
            f_res_hz=args.fr_ghz * 1e9,
            kappa_hz=args.kappa_mhz * 1e6,
            g_hz=args.g_mhz * 1e6,
            f_filter_hz=args.ff_ghz * 1e9 if args.ff_ghz is not None else None,
            kappa_filter_hz=(
                args.kappa_f_mhz * 1e6 if args.kappa_f_mhz is not None else None
            ),
            t1_target_s=(
                args.t1_target_us * 1e-6 if args.t1_target_us is not None else None
            ),
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_zz(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import zz_rate

    try:
        result = zz_rate(
            g_hz=args.g_mhz * 1e6,
            delta_hz=args.delta_mhz * 1e6,
            alpha1_hz=args.alpha1_mhz * 1e6,
            alpha2_hz=args.alpha2_mhz * 1e6,
            zz_limit_hz=args.zz_limit_khz * 1e3,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_coupler(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import (
        coupler_zero_crossing,
        tunable_coupler_gtilde,
    )

    try:
        result = tunable_coupler_gtilde(
            g1_hz=args.g1_mhz * 1e6,
            g2_hz=args.g2_mhz * 1e6,
            g12_hz=args.g12_mhz * 1e6,
            f_q1_hz=args.fq1_ghz * 1e9,
            f_q2_hz=args.fq2_ghz * 1e9,
            f_c_hz=args.fc_ghz * 1e9,
        )
        if not args.find_off:
            return _emit_theory_result(result, as_json=args.json)
        off = coupler_zero_crossing(
            g1_hz=args.g1_mhz * 1e6,
            g2_hz=args.g2_mhz * 1e6,
            g12_hz=args.g12_mhz * 1e6,
            f_q1_hz=args.fq1_ghz * 1e9,
            f_q2_hz=args.fq2_ghz * 1e9,
            f_c_lo_hz=args.fc_lo_ghz * 1e9,
            f_c_hi_hz=args.fc_hi_ghz * 1e9,
        )
        payload = result.to_dict()
        payload["zero_crossing"] = off.to_dict()
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"{payload['calculator']}: valid={payload['valid']}")
            for key, value in payload["values"].items():
                print(f"  {key}: {value}")
            print(
                "  zero_crossing: valid="
                f"{off.valid}, f_c_off_hz={off.f_c_off_hz}"
            )
        return 0 if (result.valid and off.valid) else 1
    except ValueError as exc:
        return _theory_error(exc)


def _cmd_theory_coupler_cap(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import coupler_g_from_capacitance

    try:
        result = coupler_g_from_capacitance(
            c1_ff=args.c1_ff,
            c2_ff=args.c2_ff,
            cc_ff=args.cc_ff,
            c1c_ff=args.c1c_ff,
            c2c_ff=args.c2c_ff,
            c12_ff=args.c12_ff,
            f_q1_hz=args.fq1_ghz * 1e9,
            f_q2_hz=args.fq2_ghz * 1e9,
            f_c_hz=args.fc_ghz * 1e9,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_theory_cr(args: argparse.Namespace) -> int:
    from textlayout.quantum.theory import cross_resonance_rate

    try:
        result = cross_resonance_rate(
            g_hz=args.g_mhz * 1e6,
            delta_hz=args.delta_mhz * 1e6,
            alpha_hz=args.alpha_mhz * 1e6,
            drive_hz=args.drive_mhz * 1e6,
        )
    except ValueError as exc:
        return _theory_error(exc)
    return _emit_theory_result(result, as_json=args.json)


def _cmd_chip_yield_curve(args: argparse.Namespace) -> int:
    from textlayout.chip_lattice import sigma_for_target_yield, yield_vs_spread

    lattice = _load_lattice(args.lattice)
    try:
        sigmas = [float(s) for s in args.sigmas.split(",") if s.strip()]
        results = yield_vs_spread(
            lattice, sigmas, n_samples=args.n_samples, seed=args.seed
        )
    except ValueError as exc:
        print(json.dumps({"error": "ValueError", "message": str(exc)}), file=sys.stderr)
        return 2
    rows: list[tuple[float, float, float, float]] = []
    for sigma, result in zip(sigmas, results, strict=True):
        ci_lo, ci_hi = result.collision_free_ci95_pct
        rows.append((sigma, result.collision_free_pct, ci_lo, ci_hi))
    points = [
        {
            "sigma_mhz": sigma,
            "collision_free_pct": pct,
            "collision_free_ci95_pct": [ci_lo, ci_hi],
        }
        for sigma, pct, ci_lo, ci_hi in rows
    ]
    payload: dict[str, object] = {
        "lattice": lattice.name,
        "n_samples": args.n_samples,
        "seed": args.seed,
        "points": points,
        "sigma_for_90pct_yield_mhz": sigma_for_target_yield(sigmas, results, 90.0),
        "sigma_for_50pct_yield_mhz": sigma_for_target_yield(sigmas, results, 50.0),
    }
    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "yield_curve.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        lines = ["sigma_mhz,collision_free_pct,ci95_lo,ci95_hi"]
        for sigma, pct, ci_lo, ci_hi in rows:
            lines.append(f"{sigma},{pct:.4f},{ci_lo:.4f},{ci_hi:.4f}")
        (out_dir / "yield_curve.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        payload["files"] = {
            "json": str(out_dir / "yield_curve.json"),
            "csv": str(out_dir / "yield_curve.csv"),
        }
    print(json.dumps(payload, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Gallery commands (exit 0/1/2: 0 all checks pass, 1 built but some check
# invalid/blocked, 2 bad input — the theory-CLI contract).
# ---------------------------------------------------------------------------


def _cmd_gallery_profiles(args: argparse.Namespace) -> int:
    from textlayout.process_gallery import PROFILES

    payload = {
        profile_id: {
            "name": profile.name,
            "min_feature_um": profile.min_feature_um.model_dump(mode="json"),
            "min_spacing_um": profile.min_spacing_um.model_dump(mode="json"),
            "overlay_um": profile.overlay_um.model_dump(mode="json"),
            "pdk_name": profile.pdk_name,
        }
        for profile_id, profile in sorted(PROFILES.items())
    }
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_gallery_profile(args: argparse.Namespace) -> int:
    from textlayout.process_gallery import get_profile

    try:
        profile = get_profile(args.profile_id)
    except KeyError as exc:
        print(json.dumps({"error": "KeyError", "message": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(profile.model_dump(mode="json"), indent=2))
    return 0


def _cmd_gallery_test_structure(args: argparse.Namespace) -> int:
    from textlayout.generators.process_test_structure import explain_test_structure
    from textlayout.generators.registry import default_registry
    from textlayout.knowledge.technology_library import default_technology_library
    from textlayout.schemas.dsl import ProcessTestStructureSpec

    try:
        spec = ProcessTestStructureSpec(kind=args.kind)
    except ValueError as exc:
        return _theory_error(exc)
    try:
        explanation = explain_test_structure(args.kind)
    except KeyError as exc:
        print(json.dumps({"error": "KeyError", "message": str(exc)}), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"kind": args.kind, **explanation}, indent=2))
        return 0
    registry = default_registry(discover=False)
    tech = default_technology_library().get("generic_2metal")
    geometry = registry.get("ProcessTestStructure").generate(spec, tech, (0.0, 0.0))
    print(f"ProcessTestStructure kind={args.kind}: {len(geometry.polygons)} polygons")
    print(f"  measures: {explanation['measures']}")
    print(f"  how to read: {explanation['how_to_read']}")
    print(f"  assumptions: {explanation['assumptions']}")
    for key, value in geometry.metadata.items():
        if key in {"component", "kind", "measures", "how_to_read", "assumptions", "min_ports"}:
            continue
        print(f"  {key}: {value}")
    return 0


def _cmd_gallery_check(args: argparse.Namespace) -> int:
    """DRC-style process-rule checks for a layout against a profile.

    Runs the profile's process-rule calculators (evaporation step,
    lift-off, overlay/overlap, wet-etch) on the layout's stated premise
    values from its metadata, plus the profile's forbidden-combo list.
    This is a premise check, not a geometry DRC — run ``textlayout pdk``
    / ``run_drc`` for the geometry deck (see docs/process-gallery.md).
    """
    from textlayout.process_gallery import get_profile
    from textlayout.process_gallery.rules import (
        GalleryResult,
        evaporation_step_check,
        lift_off_check,
        overlay_overlap_check,
        wet_etch_check,
    )

    try:
        profile = get_profile(args.profile)
    except KeyError as exc:
        print(json.dumps({"error": "KeyError", "message": str(exc)}), file=sys.stderr)
        return 2
    try:
        spec = _load_spec(args.layout)
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 2
    premise = spec.metadata.get("process_premise") or {}
    results: list[GalleryResult] = []
    try:
        if "step_height_nm" in premise and "film_thickness_nm" in premise:
            results.append(
                evaporation_step_check(premise["step_height_nm"], premise["film_thickness_nm"])
            )
        if "resist_thickness_nm" in premise and "metal_thickness_nm" in premise:
            results.append(
                lift_off_check(
                    premise["resist_thickness_nm"],
                    premise["metal_thickness_nm"],
                    premise.get("spacing_um"),
                )
            )
        if "overlap_um" in premise and "overlay_um" in premise:
            results.append(
                overlay_overlap_check(
                    premise["overlap_um"],
                    premise["overlay_um"],
                    premise.get("margin_um", 0.0),
                )
            )
        if "wet_etch_feature_um" in premise and "wet_etch_film_um" in premise:
            results.append(
                wet_etch_check(premise["wet_etch_feature_um"], premise["wet_etch_film_um"])
            )
    except ValueError as exc:
        return _theory_error(exc)
    payload = {
        "profile": profile.id,
        "layout": args.layout,
        "forbidden_combos": profile.forbidden_combo_ids,
        "checks": [result.to_dict() for result in results],
        "all_valid": all(result.valid for result in results),
    }
    print(json.dumps(payload, indent=2))
    return 0 if payload["all_valid"] else 1

def _cmd_jobs_start(args: argparse.Namespace) -> int:
    from textlayout.jobs import record_summary, start_job

    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print(
            json.dumps(
                {"error": "missing command; use: textlayout jobs start -- <cmd>"}
            )
        )
        return 2
    env_overrides: dict[str, str] = {}
    for item in args.env or []:
        if "=" not in item:
            print(
                json.dumps(
                    {"error": f"invalid --env value {item!r}; expected KEY=VALUE"}
                )
            )
            return 2
        key, value = item.split("=", 1)
        env_overrides[key] = value
    record = start_job(
        command,
        cwd=args.cwd,
        job_root=args.job_root,
        env_overrides=env_overrides,
        inventory_root=args.inventory_root,
    )
    print(json.dumps(record_summary(record), indent=2))
    return 0


def _cmd_jobs_status(args: argparse.Namespace) -> int:
    from textlayout.jobs import record_summary, status_job

    record = status_job(args.job_id, job_root=args.job_root)
    print(json.dumps(record_summary(record), indent=2))
    return 0


def _cmd_jobs_collect(args: argparse.Namespace) -> int:
    from textlayout.jobs import collect_job, record_summary

    record = collect_job(args.job_id, job_root=args.job_root)
    print(json.dumps(record_summary(record), indent=2))
    return 0


def _cmd_jobs_cancel(args: argparse.Namespace) -> int:
    from textlayout.jobs import cancel_job, record_summary

    record = cancel_job(args.job_id, job_root=args.job_root)
    print(json.dumps(record_summary(record), indent=2))
    return 0


def _cmd_jobs_resume(args: argparse.Namespace) -> int:
    from textlayout.jobs import record_summary, resume_job

    record = resume_job(args.job_id, job_root=args.job_root)
    print(json.dumps(record_summary(record), indent=2))
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "textlayout.backend.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=False,
    )
    return 0


def _cmd_simulate_palace_resonator(args: argparse.Namespace) -> int:
    from pathlib import Path

    from textlayout.jobs import cancel_job, record_summary, start_job, status_job
    from textlayout.solvers.palace.backend import DEFAULT_LAYOUT
    from textlayout.solvers.palace.benchmark_v017 import (
        AMRSettings,
        palace_resonator_status,
        run_quarter_wave_benchmark_v017,
    )
    from textlayout.solvers.palace.config import DomainExtents
    from textlayout.solvers.palace.models import PalaceBoundedAMRPolicy
    from textlayout.solvers.palace.stages import (
        palace_job_profile_from_payload,
        refresh_stage_job_profiles,
        read_palace_job_profile,
        write_palace_job_profile,
    )

    out_dir = Path(args.out).resolve()
    job_root = Path(args.job_root).resolve() if args.job_root else out_dir / "jobs"

    if args.job_status:
        profile = read_palace_job_profile(out_dir)
        if profile is None:
            print(json.dumps({"error": f"no Palace job profile found in {out_dir}"}))
            return 2
        record = status_job(profile.job_id, job_root=job_root)
        updated = palace_job_profile_from_payload(
            record.model_dump(mode="json"),
            upstream_stage_evidence_ids=profile.upstream_stage_evidence_ids,
        )
        write_palace_job_profile(out_dir, updated)
        refreshed = refresh_stage_job_profiles(out_dir, updated)
        print(
            json.dumps(
                {
                    "schema": "textlayout.palace-job-status.v1",
                    "job": record_summary(record),
                    "profile": updated.model_dump(mode="json", by_alias=True),
                    "refreshed_stage_records": [item.stage for item in refreshed],
                },
                indent=2,
            )
        )
        return 0

    if args.cancel:
        profile = read_palace_job_profile(out_dir)
        if profile is None:
            print(json.dumps({"error": f"no Palace job profile found in {out_dir}"}))
            return 2
        record = cancel_job(profile.job_id, job_root=job_root)
        updated = palace_job_profile_from_payload(
            record.model_dump(mode="json"),
            upstream_stage_evidence_ids=profile.upstream_stage_evidence_ids,
        )
        write_palace_job_profile(out_dir, updated)
        refreshed = refresh_stage_job_profiles(out_dir, updated)
        print(
            json.dumps(
                {
                    "schema": "textlayout.palace-job-cancel.v1",
                    "job": record_summary(record),
                    "profile": updated.model_dump(mode="json", by_alias=True),
                    "refreshed_stage_records": [item.stage for item in refreshed],
                },
                indent=2,
            )
        )
        return 0

    if args.background:
        command = [
            sys.executable,
            "-m",
            "textlayout.cli",
            "simulate",
            "palace-resonator",
            "--out",
            str(out_dir),
            "--resume",
            "--processes",
            str(args.processes),
            "--timeout",
            str(args.timeout),
            "--mesh-scale",
            str(args.mesh_scale),
            "--amr-iterations",
            str(args.amr_iterations),
            "--amr-update-fraction",
            str(args.amr_update_fraction),
            "--sweep-amr-iterations",
            str(args.sweep_amr_iterations),
            "--mode-count",
            str(args.mode_count),
        ]
        if args.stage:
            command.extend(["--stage", args.stage])
        if args.from_stage:
            command.extend(["--from-stage", args.from_stage])
        if args.solved_states is not None:
            command.extend(
                [
                    "--solved-states",
                    str(args.solved_states),
                    "--max-rss-gib",
                    str(args.max_rss_gib),
                    "--max-runtime-seconds",
                    str(args.max_runtime_seconds),
                ]
            )
            if args.save_final_mesh:
                command.append("--save-final-mesh")
        if args.bounded_validation_profile:
            command.append("--bounded-validation-profile")
        record = start_job(
            command,
            cwd=Path.cwd(),
            job_root=job_root,
            inventory_root=out_dir,
            env_overrides={"TEXTLAYOUT_PALACE_OUTPUT_DIR": str(out_dir)},
        )
        profile = palace_job_profile_from_payload(record.model_dump(mode="json"))
        write_palace_job_profile(out_dir, profile)
        print(
            json.dumps(
                {
                    "schema": "textlayout.palace-background-job.v1",
                    "job": record_summary(record),
                    "profile": profile.model_dump(mode="json", by_alias=True),
                },
                indent=2,
            )
        )
        return 0

    if args.status:
        print(json.dumps(palace_resonator_status(out_dir), indent=2))
        return 0

    # --sweep-amr-iterations 0 skips the domain/physical sweeps entirely (a
    # reduced preflight that exercises only the base AMR study). A positive
    # value runs the sweeps at that AMR budget; it is not merged with the main
    # study's budget.
    validation_profile = args.bounded_validation_profile
    if validation_profile:
        args.processes = 1
        args.mode_count = 2
        args.mesh_scale = 4.0
        args.solved_states = 2
        args.amr_iterations = 1
        args.sweep_amr_iterations = 0
        args.save_final_mesh = False
    skip_sweeps = args.sweep_amr_iterations == 0
    sweep_kwargs: dict[str, object] = {}
    if skip_sweeps:
        sweep_kwargs = {
            "numerical_sweep_values": {},
            "physical_sweep_values": {},
        }
    else:
        sweep_kwargs = {
            "sweep_amr": AMRSettings(max_iterations=args.sweep_amr_iterations)
        }
    bounded_policy = None
    if args.solved_states is not None:
        bounded_policy = PalaceBoundedAMRPolicy(
            solved_states=args.solved_states,
            retain_final_adapted_mesh=args.save_final_mesh,
            perform_adaptation_after_final_solve=args.save_final_mesh,
            save_final_mesh=args.save_final_mesh,
            max_runtime_seconds=args.max_runtime_seconds,
            max_rss_bytes=int(args.max_rss_gib * 1024**3),
            max_elements=200_000 if validation_profile else None,
            max_dofs=2_000_000 if validation_profile else None,
        )
    result = run_quarter_wave_benchmark_v017(
        out_dir,
        layout_path=DEFAULT_LAYOUT,
        processes=args.processes,
        timeout_seconds=args.timeout,
        mesh_scale=args.mesh_scale,
        mode_count=args.mode_count,
        amr=AMRSettings(
            max_iterations=args.amr_iterations,
            update_fraction=args.amr_update_fraction,
            bounded_policy=bounded_policy,
        ),
        resume=args.resume,
        stop_after_stage=args.stage,
        from_stage=args.from_stage,
        extents=(
            DomainExtents(
                substrate_thickness_um=150.0,
                vacuum_height_um=150.0,
                lid_height_um=200.0,
                lateral_margin_um=50.0,
            )
            if validation_profile
            else None
        ),
        **sweep_kwargs,  # type: ignore[arg-type]
    )
    print(result.model_dump_json(indent=2))
    return (
        1
        if result.status
        in {
            "SKIPPED_SOLVER_ABSENT",
            "SIMULATION_INVALID",
            "RESOURCE_BUDGET_REJECTED",
            "RESOURCE_LIMIT_TERMINATED",
        }
        else 0
    )


def _cmd_simulate_palace_diagnostic(args: argparse.Namespace) -> int:
    from textlayout.solvers.palace.backend import DEFAULT_LAYOUT
    from textlayout.solvers.palace.diagnostic import run_diagnostic_multimode_catalog

    result = run_diagnostic_multimode_catalog(
        args.out,
        layout_path=DEFAULT_LAYOUT,
        mesh_path=args.mesh,
        fem_model_path=args.fem_model,
        mode_count=args.mode_count,
        processes=1,
        timeout_seconds=args.timeout,
        max_rss_bytes=int(args.max_rss_gib * 1024**3),
    )
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    return 0 if result.status in {"OUTPUT_PARSED", "SKIPPED_SOLVER_ABSENT"} else 1


def _cmd_simulate_sqdmetal_tier1(args: argparse.Namespace) -> int:
    from textlayout.solvers.palace.benchmark_sqdmetal import run_sqdmetal_tier1

    structures = tuple(
        item.strip() for item in args.structures.split(",") if item.strip()
    )
    mesh_scales = tuple(float(v) for v in args.mesh_scales.split(",") if v.strip())
    # F6: getattr for Namespaces built before these options existed; an
    # expected count of 0 disables the ARPACK-variance label (workflow
    # convention for "no reference count available").
    expected_gmres_systems = getattr(args, "expected_gmres_systems", None)
    if expected_gmres_systems == 0:
        expected_gmres_systems = None
    result = run_sqdmetal_tier1(
        args.out,
        structures=structures,
        mesh_scales=mesh_scales,
        solver_order=args.solver_order,
        processes=args.processes,
        timeout_seconds=args.timeout,
        max_dofs=args.max_dofs,
        max_rss_gib=args.max_rss_gib,
        prepare_only=args.prepare_only,
        expected_gmres_systems=expected_gmres_systems,
        arpack_retry_seed=getattr(args, "arpack_retry_seed", 20261207),
    )
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    return (
        0
        if result.status
        in {"PREPARED_SOLVER_ABSENT", "REDUCED_SCALE_EXECUTED", "REPLICATED"}
        else 1
    )


def _cmd_design(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from textlayout import build_default_workflow
    from textlayout.evidence import EvidenceStatus
    from textlayout.requirements import DesignRequirements, run_requirements

    try:
        requirements = DesignRequirements.model_validate_json(
            Path(args.requirements).read_text(encoding="utf-8")
        )
    except (OSError, ValidationError) as exc:
        print(
            json.dumps({"error": "InvalidDesignRequirements", "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    result = run_requirements(
        requirements,
        args.out,
        workflow=build_default_workflow(),
        execute_solver=not args.no_solver,
        solver_executable=args.executable,
    )
    payload = result.to_dict()
    payload["requirements"] = requirements.model_dump(mode="json")
    payload["intent"] = result.intent.model_dump(mode="json")
    payload["verification"] = result.generate.report.to_dict()
    print(json.dumps(payload, indent=2))
    if not result.ok:
        return 1
    if (
        args.require_simulation
        and result.evidence.status != EvidenceStatus.PHYSICS_VERIFIED
    ):
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="textlayout", description="Text-to-Layout CLI"
    )
    parser.add_argument(
        "--version", action="version", version=f"textlayout {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_design = sub.add_parser(
        "design", help="Choose and build a device from a typed electrical goal."
    )
    p_design.add_argument("requirements", help="JSON file matching DesignRequirements")
    p_design.add_argument("--out", default="out/design", help="Artifact directory")
    p_design.add_argument("--no-solver", action="store_true")
    p_design.add_argument("--executable", default=None)
    p_design.add_argument("--require-simulation", action="store_true")
    p_design.set_defaults(func=_cmd_design)

    p_prompt = sub.add_parser(
        "prompt",
        help="Natural-language request -> intent, layout, verification, simulation, report.",
    )
    p_prompt.add_argument(
        "prompt",
        help="e.g. 'Create a 0.6 pF IDC on silicon at 6 GHz with 2 um min gap'",
    )
    p_prompt.add_argument(
        "--out", default="out/textlayout_prompt", help="Output directory."
    )
    p_prompt.add_argument(
        "--tolerance", type=float, default=5.0, help="Tolerance in percent."
    )
    p_prompt.add_argument(
        "--no-solver",
        action="store_true",
        help="Prepare solver inputs but do not attempt to execute a solver.",
    )
    p_prompt.add_argument(
        "--executable",
        default=None,
        help="Explicit component solver path (FasterCap, Octave/openEMS, FastHenry, or JoSIM).",
    )
    p_prompt.add_argument(
        "--strict-simulation",
        action="store_true",
        help="Exit non-zero when a requested circuit simulator (JoSIM/PSCAN2/WRspice) "
        "is not installed. Default: prepare inputs and report the absence honestly.",
    )
    p_prompt.add_argument(
        "--include-epr",
        action="store_true",
        help="Append an EPR_ANALYTICAL_ONLY loss-participation / coherence estimate to "
        "the design report (epr_report.json/.md alongside the usual artifacts). "
        "Capacitance/inductance accuracy does not imply coherence accuracy.",
    )
    p_prompt.set_defaults(func=_cmd_prompt)

    p_gen = sub.add_parser(
        "generate", help="Generate verified artifacts from a DSL file."
    )
    p_gen.add_argument("spec", help="Path to a Layout DSL JSON file.")
    p_gen.add_argument(
        "--out", default="workspace/textlayout", help="Output directory."
    )
    p_gen.set_defaults(func=_cmd_generate)

    p_interchange = sub.add_parser(
        "interchange",
        help="Commercial-format import/export (DXF geometry, Touchstone S-parameters).",
    )
    interchange_sub = p_interchange.add_subparsers(dest="interchange_command", required=True)
    p_export_dxf = interchange_sub.add_parser(
        "export-dxf", help="Export a verified DSL layout to DXF (micrometres)."
    )
    p_export_dxf.add_argument("spec", help="Path to a Layout DSL JSON file.")
    p_export_dxf.add_argument("--out", required=True, help="Output .dxf file.")
    p_export_dxf.set_defaults(func=_cmd_interchange_export_dxf)
    p_import_dxf = interchange_sub.add_parser(
        "import-dxf", help="Import closed DXF polygons to Geometry IR JSON."
    )
    p_import_dxf.add_argument("input", help="Input .dxf file.")
    p_import_dxf.add_argument("--out", required=True, help="Output geometry JSON file.")
    p_import_dxf.add_argument(
        "--assume-unit",
        default="um",
        choices=["um", "mm", "cm", "m", "nm", "mil", "in", "ft"],
        help="Unit assumed only when the DXF declares none (default: um).",
    )
    p_import_dxf.set_defaults(func=_cmd_interchange_import_dxf)
    p_convert_touchstone = interchange_sub.add_parser(
        "convert-touchstone",
        help="Convert .s1p/.s2p between Touchstone units and RI/MA/DB formats.",
    )
    p_convert_touchstone.add_argument("input", help="Input .s1p or .s2p file.")
    p_convert_touchstone.add_argument("--out", required=True, help="Output .s1p/.s2p file.")
    p_convert_touchstone.add_argument(
        "--format", default="RI", choices=["RI", "MA", "DB"], help="Output data format."
    )
    p_convert_touchstone.add_argument(
        "--unit",
        default="GHz",
        choices=["Hz", "kHz", "MHz", "GHz"],
        help="Output frequency unit.",
    )
    p_convert_touchstone.set_defaults(func=_cmd_interchange_convert_touchstone)

    p_ver = sub.add_parser("verify", help="Verify a DSL file (no export).")
    p_ver.add_argument("spec", nargs="?", help="Path to a Layout DSL JSON file.")
    p_ver.add_argument(
        "--reference",
        action="store_true",
        help="Check pinned SQuADDS mask geometry; electrical agreement is not inferred.",
    )
    p_ver.add_argument(
        "--cache", default=str(Path.home() / ".cache" / "textlayout" / "squadds")
    )
    p_ver.add_argument("--out", default="out/squadds_reference")
    p_ver.add_argument(
        "--offline",
        action="store_true",
        help="Require hash-verified cached reference assets.",
    )
    p_ver.add_argument(
        "--include-epr",
        action="store_true",
        help="Append an EPR_ANALYTICAL_ONLY loss-participation / coherence estimate "
        "to the verification report.",
    )
    p_ver.add_argument(
        "--frequency-ghz",
        type=float,
        default=None,
        help="Frequency for the EPR coherence estimate (default: spec target or 6 GHz).",
    )
    p_ver.set_defaults(func=_cmd_verify)

    p_epr = sub.add_parser(
        "epr",
        help="Loss-participation (EPR) and coherence estimate for a DSL file. "
        "EPR_ANALYTICAL_ONLY by default; never a field solution.",
    )
    p_epr.add_argument("spec", help="Path to a Layout DSL JSON file.")
    p_epr.add_argument(
        "--frequency-ghz",
        type=float,
        default=None,
        help="Analysis frequency (default: spec target frequency or 6 GHz).",
    )
    p_epr.add_argument(
        "--out",
        default="out/evidence",
        help="Directory for epr_report.json / epr_report.md (default: out/evidence).",
    )
    p_epr.add_argument(
        "--pdk",
        default=None,
        help="PDK name (e.g. generic_2metal) or YAML path backing the material "
        "assumptions; recorded with file hash in the report. Default: "
        "generic_2metal (illustrative, NOT fabrication-ready).",
    )
    p_epr.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when the EPR backend is unavailable (skipped).",
    )
    p_epr.set_defaults(func=_cmd_epr)

    p_evidence = sub.add_parser(
        "evidence",
        help="Inspect and validate evidence ledgers (the source of truth for every physics claim).",
    )
    evidence_sub = p_evidence.add_subparsers(dest="evidence_command", required=True)

    p_evidence_check = evidence_sub.add_parser(
        "check",
        help="Validate an evidence ledger: re-check the schema and every recorded "
        "state transition. Exits 3 on an illegal confidence promotion.",
    )
    p_evidence_check.add_argument(
        "ledger", help="Path to an evidence-ledger JSON file."
    )
    p_evidence_check.set_defaults(func=_cmd_evidence_check)

    p_doc = sub.add_parser(
        "doctor", help="Check the environment (imports, solvers, write perms)."
    )
    p_doc.add_argument(
        "--out", default="out", help="Output directory to probe for writability."
    )
    p_doc.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    p_doc.add_argument(
        "--strict",
        action="store_true",
        help="Treat missing external solvers as failures. Default: report them as optional.",
    )
    p_doc.add_argument(
        "--strict-em",
        action="store_true",
        help="Require openEMS, CSXCAD, Octave interfaces, and scikit-rf.",
    )
    p_doc.add_argument(
        "--strict-fullchip",
        action="store_true",
        help="Require Palace, Gmsh, and meshio for the future full-chip FEM path.",
    )
    p_doc.set_defaults(func=_cmd_doctor)

    p_update = sub.add_parser(
        "update", help="Check GitHub Releases for a newer Text-to-Layout version."
    )
    update_sub = p_update.add_subparsers(dest="update_command", required=True)
    p_update_check = update_sub.add_parser(
        "check",
        help="Report current/latest versions; exit 10 if an update is available.",
    )
    p_update_check.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    p_update_check.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="GitHub request timeout in seconds (default: 5).",
    )
    p_update_check.set_defaults(func=_cmd_update_check)

    p_theory = sub.add_parser(
        "theory",
        help="Analytic theory calculators (JPA, conversion, SQUID, squeezing, "
        "kinetic inductance, Mattis-Bardeen, TLS, materials, TWPA, "
        "transmon series inductance, resonator parasitics, mutual "
        "inductance, wirebond/airbridge).",
    )
    theory_sub = p_theory.add_subparsers(dest="theory_command", required=True)

    def _theory_json(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--json", action="store_true", help="Emit machine-readable JSON."
        )

    p_t_jpa = theory_sub.add_parser(
        "jpa", help="Non-degenerate JPA gain/bandwidth/added noise."
    )
    p_t_jpa.add_argument("--f-ghz", type=float, required=True, help="Signal GHz.")
    p_t_jpa.add_argument(
        "--kappa-ext-mhz", type=float, required=True, help="kappa_ext/2pi in MHz."
    )
    p_t_jpa.add_argument(
        "--kappa-int-mhz", type=float, default=0.0, help="kappa_int/2pi in MHz."
    )
    pump = p_t_jpa.add_mutually_exclusive_group(required=True)
    pump.add_argument("--rho", type=float, help="Pump ratio rho = 2*g_p/kappa_total.")
    pump.add_argument("--g-p-mhz", type=float, help="Pump coupling g_p/2pi in MHz.")
    p_t_jpa.add_argument(
        "--detuning-mhz", type=float, default=0.0, help="Signal detuning in MHz."
    )
    _theory_json(p_t_jpa)
    p_t_jpa.set_defaults(func=_cmd_theory_jpa)

    p_t_convert = theory_sub.add_parser(
        "convert", help="Cooperativity frequency-conversion efficiency."
    )
    p_t_convert.add_argument("--g-mhz", type=float, required=True, help="g/2pi MHz.")
    p_t_convert.add_argument(
        "--kappa-a-mhz", type=float, required=True, help="kappa_a/2pi in MHz."
    )
    p_t_convert.add_argument(
        "--kappa-b-mhz", type=float, required=True, help="kappa_b/2pi in MHz."
    )
    p_t_convert.add_argument("--detuning-a-mhz", type=float, default=0.0)
    p_t_convert.add_argument("--detuning-b-mhz", type=float, default=0.0)
    p_t_convert.add_argument("--extraction-a", type=float, default=1.0)
    p_t_convert.add_argument("--extraction-b", type=float, default=1.0)
    p_t_convert.add_argument("--thermal-occupation", type=float, default=0.0)
    _theory_json(p_t_convert)
    p_t_convert.set_defaults(func=_cmd_theory_convert)

    p_t_squid = theory_sub.add_parser(
        "squid", help="SQUID Ic(Phi), EJ(Phi), transmon f01(Phi), df01/dPhi."
    )
    p_t_squid.add_argument(
        "--ic-ua", type=float, required=True, help="Zero-flux Ic total in uA."
    )
    p_t_squid.add_argument(
        "--ec-mhz", type=float, required=True, help="EC/h in MHz."
    )
    p_t_squid.add_argument(
        "--flux-ratio", type=float, default=0.0, help="Phi/Phi0 (default 0)."
    )
    p_t_squid.add_argument(
        "--asymmetry", type=float, default=0.0, help="d=(Ic1-Ic2)/(Ic1+Ic2)."
    )
    p_t_squid.add_argument(
        "--loop-inductance-ph", type=float, default=0.0,
        help="SQUID loop inductance pH (beta_L gate, ch. 20 S1; default 0).",
    )
    _theory_json(p_t_squid)
    p_t_squid.set_defaults(func=_cmd_theory_squid)

    p_t_squeeze = theory_sub.add_parser(
        "squeeze", help="Squeezing level and Caves added-noise bound."
    )
    squeeze_in = p_t_squeeze.add_mutually_exclusive_group(required=True)
    squeeze_in.add_argument("--r", type=float, help="Squeezing parameter r.")
    squeeze_in.add_argument("--squeezing-db", type=float, help="Squeezing in dB.")
    gain_in = p_t_squeeze.add_mutually_exclusive_group()
    gain_in.add_argument("--gain-linear", type=float, help="Amplifier power gain.")
    gain_in.add_argument("--gain-db", type=float, help="Amplifier power gain in dB.")
    p_t_squeeze.add_argument("--f-ghz", type=float, help="Frequency GHz (for T_N).")
    p_t_squeeze.add_argument(
        "--claimed-n-add", type=float, help="Claimed added noise in photons."
    )
    _theory_json(p_t_squeeze)
    p_t_squeeze.set_defaults(func=_cmd_theory_squeeze)

    p_t_kinetic = theory_sub.add_parser(
        "kinetic",
        help="Film/CPW kinetic inductance, alpha_k, corrected Z0/vp/f.",
    )
    p_t_kinetic.add_argument(
        "--lambda-nm", type=float, required=True, help="Effective penetration depth nm."
    )
    p_t_kinetic.add_argument(
        "--thickness-nm", type=float, required=True, help="Film thickness nm."
    )
    p_t_kinetic.add_argument("--width-um", type=float, help="Centre width um.")
    p_t_kinetic.add_argument(
        "--effective-width-um", type=float, help="Effective width um (default: width)."
    )
    p_t_kinetic.add_argument(
        "--crowding-factor", type=float, default=1.0,
        help="Current-crowding/ground-return multiplier on Lk' (default 1).",
    )
    p_t_kinetic.add_argument(
        "--l-geo-nh-per-m", type=float, help="Geometric inductance nH/m."
    )
    p_t_kinetic.add_argument(
        "--capacitance-pf-per-m", type=float, help="Capacitance pF/m."
    )
    p_t_kinetic.add_argument("--z0-ohm", type=float, help="Geometric Z0 ohm.")
    vp_in = p_t_kinetic.add_mutually_exclusive_group()
    vp_in.add_argument("--vp-m-per-s", type=float, help="Geometric phase velocity m/s.")
    vp_in.add_argument("--epsilon-eff", type=float, help="Effective permittivity.")
    p_t_kinetic.add_argument(
        "--f-geo-ghz", type=float,
        help="Geometric-only design frequency GHz (for the f shift).",
    )
    _theory_json(p_t_kinetic)
    p_t_kinetic.set_defaults(func=_cmd_theory_kinetic)

    p_t_mb = theory_sub.add_parser(
        "mattis-bardeen", help="Low-T Mattis-Bardeen Rs/Xs vs T and f."
    )
    p_t_mb.add_argument("--f-ghz", type=float, required=True, help="Frequency GHz.")
    temp_in = p_t_mb.add_mutually_exclusive_group(required=True)
    temp_in.add_argument("--temperature-k", type=float, help="Temperature K.")
    temp_in.add_argument("--temperature-mk", type=float, help="Temperature mK.")
    p_t_mb.add_argument("--tc-k", type=float, required=True, help="Tc K.")
    p_t_mb.add_argument(
        "--lambda-nm", type=float, required=True, help="lambda(0) nm."
    )
    sigma_in = p_t_mb.add_mutually_exclusive_group(required=True)
    sigma_in.add_argument(
        "--sigma-n", type=float, help="Normal-state conductivity S/m."
    )
    sigma_in.add_argument(
        "--resistivity-uohm-cm", type=float,
        help="Normal-state resistivity uOhm*cm.",
    )
    p_t_mb.add_argument(
        "--delta-uev", type=float,
        help="Gap Delta ueV (default: BCS 1.76*k_B*Tc).",
    )
    _theory_json(p_t_mb)
    p_t_mb.set_defaults(func=_cmd_theory_mattis_bardeen)

    p_t_tls = theory_sub.add_parser(
        "tls", help="TLS dielectric loss budget 1/Q = sum p*tan_delta."
    )
    p_t_tls.add_argument(
        "--channel", action="append", required=True,
        metavar="NAME:P:TAN_DELTA[:LOW:HIGH]",
        help="Loss channel, repeatable: name:participation:tan_delta"
        "[:tan_delta_low:tan_delta_high].",
    )
    p_t_tls.add_argument(
        "--f-ghz", type=float, help="Frequency GHz (for the T1 limit)."
    )
    _theory_json(p_t_tls)
    p_t_tls.set_defaults(func=_cmd_theory_tls)

    p_t_loss = theory_sub.add_parser(
        "loss-budget",
        help="Multi-channel loss budget with ranges: interval + seeded "
        "Monte Carlo Q/T1 (ch. 21).",
    )
    p_t_loss.add_argument(
        "--channel", action="append", default=None,
        metavar="NAME:KIND:TRIPLE[:...]",
        help="Loss channel, repeatable. TLS: "
        "name:tls:p_lo,p_nom,p_hi:td_lo,td_nom,td_hi[:status"
        "[:provenance[:measurement]]]. Rate: "
        "name:rate:invq_lo,invq_nom,invq_hi[:status"
        "[:provenance[:measurement]]]. A high bound of inf means the "
        "loss is unbounded above (no Q floor).",
    )
    p_t_loss.add_argument(
        "--channels-file",
        help="JSON file with a 'channels' list (same fields as "
        "LossChannel) and optional f_ghz / samples / seed.",
    )
    p_t_loss.add_argument(
        "--f-ghz", type=float, help="Frequency GHz (for the T1 range)."
    )
    p_t_loss.add_argument(
        "--samples", type=int,
        help="Monte Carlo draws (default 20000, min 100).",
    )
    p_t_loss.add_argument(
        "--seed", type=int,
        help="Monte Carlo seed (default 20261207).",
    )
    _theory_json(p_t_loss)
    p_t_loss.set_defaults(func=_cmd_theory_loss_budget)


    p_t_material = theory_sub.add_parser(
        "material", help="Superconducting film properties (Al/Nb/Ta/TiN/NbTiN)."
    )
    p_t_material.add_argument(
        "--name", required=True, help="Material name, e.g. Ta, Nb, TiN, NbTiN, Al."
    )
    _theory_json(p_t_material)
    p_t_material.set_defaults(func=_cmd_theory_material)

    p_t_transmon = theory_sub.add_parser(
        "transmon",
        help="Transmon (f01, alpha) with optional junction series "
        "inductance L_s (ch. 20 S1; default L_s = 0, ideal cosine).",
    )
    p_t_transmon.add_argument(
        "--lj-nh", type=float, help="Junction inductance nH (geometry route)."
    )
    p_t_transmon.add_argument(
        "--cross-length-um", type=float, help="Cross arm half-length um."
    )
    p_t_transmon.add_argument(
        "--claw-length-um", type=float, help="Claw length um."
    )
    p_t_transmon.add_argument(
        "--ground-spacing-um", type=float, help="Ground spacing um."
    )
    p_t_transmon.add_argument("--ej-ghz", type=float, help="E_J/h GHz (direct route).")
    p_t_transmon.add_argument("--ec-ghz", type=float, help="E_C/h GHz (direct route).")
    p_t_transmon.add_argument(
        "--ls-ph", type=float, default=0.0, help="Series inductance pH (default 0)."
    )
    p_t_transmon.add_argument(
        "--ls-source", default="none",
        choices=["none", "measured", "magnetostatic", "fitted"],
        help="L_s provenance; required when --ls-ph > 0.",
    )
    p_t_transmon.add_argument(
        "--cj-ff", type=float, default=3.0,
        help="Junction capacitance fF for the adiabatic check (default 3).",
    )
    _theory_json(p_t_transmon)
    p_t_transmon.set_defaults(func=_cmd_theory_transmon)

    p_t_ls_diag = theory_sub.add_parser(
        "ls-diagnosis",
        help="Joint f01/alpha check: can one L_s explain both? (ch. 20 S1).",
    )
    p_t_ls_diag.add_argument("--ej-ghz", type=float, required=True, help="E_J/h GHz.")
    p_t_ls_diag.add_argument("--ec-ghz", type=float, required=True, help="E_C/h GHz.")
    p_t_ls_diag.add_argument(
        "--f01-meas-ghz", type=float, required=True, help="Measured f01 GHz."
    )
    p_t_ls_diag.add_argument(
        "--alpha-meas-mhz", type=float, required=True,
        help="Measured alpha MHz (negative).",
    )
    p_t_ls_diag.add_argument(
        "--cj-ff", type=float, default=3.0,
        help="Junction capacitance fF for the adiabatic check (default 3).",
    )
    _theory_json(p_t_ls_diag)
    p_t_ls_diag.set_defaults(func=_cmd_theory_ls_diagnosis)

    p_t_series_shift = theory_sub.add_parser(
        "series-shift",
        help="Lumped series inductance: resonator df0/f0 and dZ0/Z0 (ch. 20 S2).",
    )
    p_t_series_shift.add_argument(
        "--ls-ph", type=float, required=True, help="Series inductance pH."
    )
    p_t_series_shift.add_argument(
        "--l-tot-nh", type=float, required=True,
        help="Mode total equivalent inductance nH.",
    )
    p_t_series_shift.add_argument("--f-ghz", type=float, help="Resonance GHz.")
    p_t_series_shift.add_argument("--z0-ohm", type=float, help="Line impedance ohm.")
    _theory_json(p_t_series_shift)
    p_t_series_shift.set_defaults(func=_cmd_theory_series_shift)

    p_t_resonator = theory_sub.add_parser(
        "resonator",
        help="Resonator f0/Z0 budget: geometric + kinetic + parasitic "
        "inductance terms (ch. 20 S2).",
    )
    p_t_resonator.add_argument(
        "--f-ghz", type=float, required=True,
        help="Geometric-only design frequency GHz.",
    )
    p_t_resonator.add_argument(
        "--l-geo-nh", type=float, required=True, help="Geometric inductance nH."
    )
    p_t_resonator.add_argument(
        "--l-kinetic-ph", type=float, default=0.0, help="Kinetic inductance pH."
    )
    p_t_resonator.add_argument(
        "--l-parasitic-ph", type=float, default=0.0,
        help="Distributed parasitic inductance pH (stubs/leads on the mode path).",
    )
    p_t_resonator.add_argument(
        "--l-series-ph", type=float, default=0.0,
        help="Lumped series inductance pH.",
    )
    p_t_resonator.add_argument(
        "--z0-ohm", type=float, help="Geometric Z0 ohm."
    )
    _theory_json(p_t_resonator)
    p_t_resonator.set_defaults(func=_cmd_theory_resonator)

    p_t_mutual = theory_sub.add_parser(
        "mutual",
        help="Parallel-wire mutual-inductance upper bound (ch. 20 S3; "
        "NOT a design value).",
    )
    p_t_mutual.add_argument(
        "--length-mm", type=float, required=True, help="Wire length mm."
    )
    p_t_mutual.add_argument(
        "--spacing-um", type=float, required=True, help="Wire spacing um."
    )
    _theory_json(p_t_mutual)
    p_t_mutual.set_defaults(func=_cmd_theory_mutual)

    p_t_wirebond = theory_sub.add_parser(
        "wirebond", help="Wirebond lumped inductance, ~1 nH/mm (ch. 20 S4)."
    )
    p_t_wirebond.add_argument(
        "--length-mm", type=float, required=True, help="Bond length mm."
    )
    p_t_wirebond.add_argument(
        "--n-parallel", type=int, default=1, help="Parallel bonds (default 1)."
    )
    p_t_wirebond.add_argument(
        "--f-ghz", type=float, help="Frequency GHz (for omega*L)."
    )
    p_t_wirebond.add_argument(
        "--near-flux-tunable", action="store_true",
        help="Flag the parasitic RF-SQUID risk near a flux-tunable device.",
    )
    _theory_json(p_t_wirebond)
    p_t_wirebond.set_defaults(func=_cmd_theory_wirebond)

    p_t_airbridge = theory_sub.add_parser(
        "airbridge", help="Airbridge inductance, ~0.5 pH/um (ch. 20 S4)."
    )
    p_t_airbridge.add_argument(
        "--length-um", type=float, required=True, help="Bridge length um."
    )
    p_t_airbridge.add_argument(
        "--width-um", type=float, default=10.0, help="Bridge width um (default 10)."
    )
    p_t_airbridge.add_argument(
        "--f-ghz", type=float, help="Frequency GHz (for omega*L)."
    )
    _theory_json(p_t_airbridge)
    p_t_airbridge.set_defaults(func=_cmd_theory_airbridge)

    p_t_kappa = theory_sub.add_parser(
        "kappa",
        help="Purcell limit and Purcell-filter suppression for a readout "
        "resonator (ch. 22).",
    )
    p_t_kappa.add_argument("--fq-ghz", type=float, required=True, help="Qubit frequency GHz.")
    p_t_kappa.add_argument("--fr-ghz", type=float, required=True, help="Readout resonator frequency GHz.")
    p_t_kappa.add_argument("--kappa-mhz", type=float, required=True, help="Resonator linewidth kappa/2pi MHz.")
    p_t_kappa.add_argument("--g-mhz", type=float, required=True, help="Qubit-resonator coupling g/2pi MHz.")
    p_t_kappa.add_argument("--ff-ghz", type=float, help="Purcell filter frequency GHz (enables suppression).")
    p_t_kappa.add_argument("--kappa-f-mhz", type=float, help="Filter linewidth MHz.")
    p_t_kappa.add_argument("--t1-target-us", type=float, help="T1 target us for the pass/fail check.")
    _theory_json(p_t_kappa)
    p_t_kappa.set_defaults(func=_cmd_theory_kappa)

    p_t_zz = theory_sub.add_parser(
        "zz", help="Static ZZ rate for two coupled transmons (ch. 22)."
    )
    p_t_zz.add_argument("--g-mhz", type=float, required=True, help="Coupling g/2pi MHz.")
    p_t_zz.add_argument("--delta-mhz", type=float, required=True, help="Detuning Delta/2pi MHz (qubit-qubit).")
    p_t_zz.add_argument("--alpha1-mhz", type=float, required=True, help="Qubit 1 anharmonicity MHz.")
    p_t_zz.add_argument("--alpha2-mhz", type=float, required=True, help="Qubit 2 anharmonicity MHz.")
    p_t_zz.add_argument("--zz-limit-khz", type=float, default=50.0, help="ZZ design limit kHz (default 50).")
    _theory_json(p_t_zz)
    p_t_zz.set_defaults(func=_cmd_theory_zz)

    p_t_coupler = theory_sub.add_parser(
        "coupler",
        help="Tunable-coupler effective coupling g-tilde (Yan 2018 Eq. 2) "
        "and optional zero-crossing search (ch. 22).",
    )
    p_t_coupler.add_argument("--g1-mhz", type=float, required=True, help="Qubit 1 - coupler coupling MHz.")
    p_t_coupler.add_argument("--g2-mhz", type=float, required=True, help="Qubit 2 - coupler coupling MHz.")
    p_t_coupler.add_argument("--g12-mhz", type=float, required=True, help="Direct qubit-qubit coupling MHz.")
    p_t_coupler.add_argument("--fq1-ghz", type=float, required=True, help="Qubit 1 frequency GHz.")
    p_t_coupler.add_argument("--fq2-ghz", type=float, required=True, help="Qubit 2 frequency GHz.")
    p_t_coupler.add_argument("--fc-ghz", type=float, required=True, help="Coupler frequency GHz.")
    p_t_coupler.add_argument("--find-off", action="store_true", help="Also search for the g-tilde zero crossing.")
    p_t_coupler.add_argument("--fc-lo-ghz", type=float, default=4.5, help="Zero-crossing search lower bound GHz (above both qubits).")
    p_t_coupler.add_argument("--fc-hi-ghz", type=float, default=8.0, help="Zero-crossing search upper bound GHz.")
    _theory_json(p_t_coupler)
    p_t_coupler.set_defaults(func=_cmd_theory_coupler)

    p_t_coupler_cap = theory_sub.add_parser(
        "coupler-cap",
        help="Coupler couplings from capacitances (Yan 2018 Eqs. 3-5, ch. 22).",
    )
    p_t_coupler_cap.add_argument("--c1-ff", type=float, required=True, help="Qubit 1 total capacitance fF.")
    p_t_coupler_cap.add_argument("--c2-ff", type=float, required=True, help="Qubit 2 total capacitance fF.")
    p_t_coupler_cap.add_argument("--cc-ff", type=float, required=True, help="Coupler total capacitance fF.")
    p_t_coupler_cap.add_argument("--c1c-ff", type=float, required=True, help="Qubit 1 - coupler capacitance fF.")
    p_t_coupler_cap.add_argument("--c2c-ff", type=float, required=True, help="Qubit 2 - coupler capacitance fF.")
    p_t_coupler_cap.add_argument("--c12-ff", type=float, required=True, help="Direct qubit-qubit capacitance fF.")
    p_t_coupler_cap.add_argument("--fq1-ghz", type=float, required=True, help="Qubit 1 frequency GHz.")
    p_t_coupler_cap.add_argument("--fq2-ghz", type=float, required=True, help="Qubit 2 frequency GHz.")
    p_t_coupler_cap.add_argument("--fc-ghz", type=float, required=True, help="Coupler frequency GHz.")
    _theory_json(p_t_coupler_cap)
    p_t_coupler_cap.set_defaults(func=_cmd_theory_coupler_cap)

    p_t_cr = theory_sub.add_parser(
        "cr", help="Cross-resonance rate, gate time and n_crit (ch. 22)."
    )
    p_t_cr.add_argument("--g-mhz", type=float, required=True, help="Coupling g/2pi MHz.")
    p_t_cr.add_argument("--delta-mhz", type=float, required=True, help="Detuning Delta/2pi MHz (control-target).")
    p_t_cr.add_argument("--alpha-mhz", type=float, required=True, help="Target anharmonicity MHz.")
    p_t_cr.add_argument("--drive-mhz", type=float, required=True, help="CR drive amplitude MHz.")
    _theory_json(p_t_cr)
    p_t_cr.set_defaults(func=_cmd_theory_cr)

    def _twpa_cell(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--r", type=float, required=True,
            help="Large/small junction ratio r.",
        )
        parser.add_argument(
            "--flux-ratio", type=float, required=True, help="Phi/Phi0."
        )
        parser.add_argument(
            "--i-ua", type=float, required=True,
            help="Small-junction critical current I_js0 in uA.",
        )
        parser.add_argument(
            "--cgnd-ff", type=float, required=True,
            help="Ground capacitance per cell in fF.",
        )
        parser.add_argument(
            "--cjs-ff", type=float, required=True,
            help="Small-junction capacitance in fF.",
        )
        parser.add_argument(
            "--l-series-ph", type=float, default=0.0,
            help="Per-cell series inductance pH (lead + SNAIL-loop-arm, "
            "ch. 20 S1; default 0).",
        )

    p_t_twpa_kerr = theory_sub.add_parser(
        "twpa-kerr",
        help="Asymmetric-SQUID Kerr coefficients, zero crossing, Z0 tuning.",
    )
    p_t_twpa_kerr.add_argument(
        "--r", type=float, required=True, help="Large/small junction ratio."
    )
    p_t_twpa_kerr.add_argument(
        "--flux-ratio", type=float, required=True, help="Phi/Phi0."
    )
    p_t_twpa_kerr.add_argument(
        "--i-ua", type=float, help="Small-junction Ic in uA (for L_cell/Z0)."
    )
    p_t_twpa_kerr.add_argument(
        "--cgnd-ff", type=float, help="Ground capacitance per cell in fF."
    )
    _theory_json(p_t_twpa_kerr)
    p_t_twpa_kerr.set_defaults(func=_cmd_theory_twpa_kerr)

    p_t_twpa_snail = theory_sub.add_parser(
        "twpa-snail", help="SNAIL steady state, g3/g4 vs flux (Ranadive 2022)."
    )
    p_t_twpa_snail.add_argument(
        "--r", type=float, required=True,
        help="Small/large junction ratio (< 1).",
    )
    p_t_twpa_snail.add_argument(
        "--i0-ua", type=float, required=True,
        help="Large-junction critical current in uA.",
    )
    p_t_twpa_snail.add_argument(
        "--cg-ff", type=float, required=True,
        help="Ground capacitance in fF.",
    )
    p_t_twpa_snail.add_argument(
        "--flux-ratio", type=float, required=True, help="Phi_ext/Phi0."
    )
    _theory_json(p_t_twpa_snail)
    p_t_twpa_snail.set_defaults(func=_cmd_theory_twpa_snail)

    p_t_twpa = theory_sub.add_parser(
        "twpa",
        help="Coupled-mode TWPA gain (dispersion + Kerr + phase mismatch; "
        "gamma-free ratio method).",
    )
    _twpa_cell(p_t_twpa)
    p_t_twpa.add_argument(
        "--f-pump-ghz", type=float, required=True, help="Pump frequency GHz."
    )
    p_t_twpa.add_argument(
        "--f-signal-ghz", type=float, required=True,
        help="Signal frequency GHz.",
    )
    p_t_twpa.add_argument(
        "--n-cells", type=int, required=True, help="Chain length in cells."
    )
    p_t_twpa.add_argument(
        "--cell-length-um", type=float, help="Cell length um (for length_mm)."
    )
    twpa_pump = p_t_twpa.add_mutually_exclusive_group(required=True)
    twpa_pump.add_argument(
        "--alpha-p-per-cell", type=float,
        help="Signed pump SPM coefficient alpha_p in rad/cell "
        "(negative for inverse Kerr).",
    )
    twpa_pump.add_argument(
        "--theta-nl", type=float,
        help="Signed measured nonlinear phase shift theta_NL = "
        "alpha_p*n_cells in rad (negative for inverse Kerr).",
    )
    _theory_json(p_t_twpa)
    p_t_twpa.set_defaults(func=_cmd_theory_twpa)

    p_t_twpa_pm = theory_sub.add_parser(
        "twpa-phase-match",
        help="Signal frequencies where kappa = 0 (inverse-Kerr lobes).",
    )
    _twpa_cell(p_t_twpa_pm)
    p_t_twpa_pm.add_argument(
        "--f-pump-ghz", type=float, required=True, help="Pump frequency GHz."
    )
    p_t_twpa_pm.add_argument(
        "--alpha-p-per-cell", type=float, required=True,
        help="Signed pump SPM coefficient alpha_p in rad/cell.",
    )
    p_t_twpa_pm.add_argument(
        "--n-cells", type=int, required=True, help="Chain length in cells."
    )
    _theory_json(p_t_twpa_pm)
    p_t_twpa_pm.set_defaults(func=_cmd_theory_twpa_phase_match)

    p_t_twpa_bal = theory_sub.add_parser(
        "twpa-balanced",
        help="Balanced-TWPA leakage and ripple suppression vs arm imbalance.",
    )
    bal_in = p_t_twpa_bal.add_mutually_exclusive_group(required=True)
    bal_in.add_argument(
        "--eta", type=float, help="Arm amplitude imbalance eta (r = 1+eta)."
    )
    bal_in.add_argument(
        "--amplitude-imbalance-db", type=float,
        help="Arm amplitude imbalance in dB (20*log10(r)).",
    )
    p_t_twpa_bal.add_argument(
        "--epsilon-deg", type=float, required=True,
        help="Arm phase imbalance epsilon in degrees.",
    )
    _theory_json(p_t_twpa_bal)
    p_t_twpa_bal.set_defaults(func=_cmd_theory_twpa_balanced)

    p_plot = sub.add_parser(
        "plot",
        help="Deterministic plots with raw-data + manifest export "
        "(gain, S-parameters, ringdown, generic x-y).",
    )
    plot_sub = p_plot.add_subparsers(dest="plot_command", required=True)

    def _plot_common(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--out", required=True, help="Output base path (no extension).")
        parser.add_argument(
            "--format",
            action="append",
            default=None,
            choices=["png", "svg", "pdf", "eps"],
            help="Image format, repeatable (default: png).",
        )
        parser.add_argument(
            "--data-out",
            action="append",
            default=None,
            choices=["csv", "json", "npz"],
            help="Raw-data sidecar format, repeatable (default: csv, json, npz).",
        )
        parser.add_argument(
            "--style",
            default="paper",
            choices=["paper", "journal", "dark", "presentation", "minimal"],
            help="Style preset (default: paper).",
        )
        parser.add_argument("--title", help="Figure title.")
        parser.add_argument("--xlabel", help="X-axis label (default: data x label).")
        parser.add_argument("--ylabel", help="Y-axis label (default: data y label).")
        parser.add_argument("--xlim", type=float, nargs=2, metavar=("LO", "HI"))
        parser.add_argument("--ylim", type=float, nargs=2, metavar=("LO", "HI"))
        parser.add_argument("--xscale", default="linear", choices=["linear", "log"])
        parser.add_argument("--yscale", default="linear", choices=["linear", "log"])
        parser.add_argument("--no-grid", action="store_true", help="Hide the grid.")
        parser.add_argument("--no-legend", action="store_true", help="Hide the legend.")
        parser.add_argument("--figsize", type=float, nargs=2, metavar=("W_IN", "H_IN"))
        parser.add_argument("--dpi", type=int, help="Figure DPI (default: style default).")

    p_p_gain = plot_sub.add_parser(
        "gain", help="TWPA gain (dB) vs signal frequency, from theory.twpa_gain."
    )
    _twpa_cell(p_p_gain)
    p_p_gain.add_argument("--f-pump-ghz", type=float, required=True, help="Pump frequency GHz.")
    p_p_gain.add_argument("--f-start-ghz", type=float, required=True, help="Sweep start GHz.")
    p_p_gain.add_argument("--f-stop-ghz", type=float, required=True, help="Sweep stop GHz.")
    p_p_gain.add_argument("--n-points", type=int, default=101, help="Sweep points.")
    p_p_gain.add_argument("--n-cells", type=int, required=True, help="Chain length in cells.")
    p_p_gain.add_argument("--cell-length-um", type=float, help="Cell length um.")
    gain_pump = p_p_gain.add_mutually_exclusive_group(required=True)
    gain_pump.add_argument(
        "--alpha-p-per-cell",
        type=float,
        help="Signed pump SPM coefficient alpha_p in rad/cell.",
    )
    gain_pump.add_argument(
        "--theta-nl",
        type=float,
        help="Signed nonlinear phase shift theta_NL = alpha_p*n_cells in rad.",
    )
    _plot_common(p_p_gain)
    p_p_gain.set_defaults(func=_cmd_plot_gain)

    p_p_sparam = plot_sub.add_parser(
        "sparam", help="Re-plot S-parameters from a .s1p/.s2p Touchstone file."
    )
    p_p_sparam.add_argument("import_file", help="Input .s1p or .s2p file.")
    p_p_sparam.add_argument(
        "--param",
        action="append",
        default=None,
        choices=["S11", "S21", "S12", "S22"],
        help="Parameter to plot, repeatable (default: S21).",
    )
    p_p_sparam.add_argument(
        "--magnitude",
        default="db",
        choices=["db", "linear"],
        help="Plot |S| in dB or linear magnitude (default: db).",
    )
    _plot_common(p_p_sparam)
    p_p_sparam.set_defaults(func=_cmd_plot_sparam)

    p_p_ring = plot_sub.add_parser(
        "ringdown",
        help="Analytic ringdown envelope exp(-pi*f0*t/Q) for a resonator (computed, not measured).",
    )
    p_p_ring.add_argument("--f0-ghz", type=float, required=True, help="Resonator f0 GHz.")
    p_p_ring.add_argument("--q", type=float, required=True, help="Quality factor Q.")
    p_p_ring.add_argument("--t-max-ns", type=float, required=True, help="Time axis end in ns.")
    p_p_ring.add_argument("--n-points", type=int, default=200, help="Envelope points.")
    _plot_common(p_p_ring)
    p_p_ring.set_defaults(func=_cmd_plot_ringdown)

    p_p_xy = plot_sub.add_parser(
        "xy", help="Generic x-y plot from imported CSV, JSON or Touchstone data."
    )
    p_p_xy.add_argument("import_file", help="Input .csv, .json, .s1p or .s2p file.")
    p_p_xy.add_argument("--x-col", help="X column name (CSV) — must match the file.")
    p_p_xy.add_argument(
        "--y-col",
        action="append",
        help="Y column to plot, repeatable (default: all). For Touchstone "
        "input these are S-parameter names (S11/S21/S12/S22).",
    )
    _plot_common(p_p_xy)
    p_p_xy.set_defaults(func=_cmd_plot_xy)

    p_cad = sub.add_parser(
        "cad",
        help="CAD editing documents: create, DRC-check and export drawn layouts.",
    )
    cad_sub = p_cad.add_subparsers(dest="cad_command", required=True)

    p_cad_new = cad_sub.add_parser("new", help="Create an empty CAD document.")
    p_cad_new.add_argument("name", help="Document name (also the Geometry name).")
    p_cad_new.add_argument("--out", required=True, help="Output .json document path.")
    p_cad_new.add_argument("--grid-um", type=float, default=1.0, help="Snap grid in um.")
    p_cad_new.add_argument("--layer", action="append", default=None, help="Extra layer, repeatable.")
    p_cad_new.set_defaults(func=_cmd_cad_new)

    p_cad_drc = cad_sub.add_parser(
        "drc", help="DRC-style checks for a CAD document against a process profile."
    )
    p_cad_drc.add_argument("document", help="CAD document .json path.")
    p_cad_drc.add_argument(
        "--profile", default="P1", help="Process profile P1..P6 (default: P1)."
    )
    p_cad_drc.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_cad_drc.add_argument("--deposition", choices=["evaporation", "sputtering"])
    p_cad_drc.add_argument("--patterning", choices=["lift-off", "wet-etch", "dry-etch"])
    p_cad_drc.add_argument("--film-thickness-um", type=float)
    p_cad_drc.add_argument("--resist-thickness-um", type=float)
    p_cad_drc.add_argument(
        "--chip-bounds-um", type=float, nargs=4, metavar=("XMIN", "YMIN", "XMAX", "YMAX"),
        help="Chip bounds in um, for the F13 dicing keep-out check.",
    )
    p_cad_drc.set_defaults(func=_cmd_cad_drc)

    p_cad_export = cad_sub.add_parser(
        "export", help="Export a CAD document to Geometry JSON or GDSII."
    )
    p_cad_export.add_argument("document", help="CAD document .json path.")
    p_cad_export.add_argument("--out", required=True, help="Output path.")
    p_cad_export.add_argument("--format", default="json", choices=["json", "gds"])
    p_cad_export.add_argument(
        "--profile", default="P1",
        help="Process profile P1..P6 verified before writing (default: P1). "
        "Export is refused when verification fails.",
    )
    p_cad_export.set_defaults(func=_cmd_cad_export)

    def _mesh_args(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--preset",
            default="custom",
            choices=["coarse", "medium", "fine", "custom"],
            help="Mesh preset; presets derive cell sizes from --frequency-ghz and "
            "--smallest-feature-um (default: custom).",
        )
        parser.add_argument("--cell-size-um", type=float, default=None,
                            help="Uniform cell size um (custom preset; overrides a preset's derived cell).")
        parser.add_argument("--cell-size-x-um", type=float, help="Exact cell size on x, um.")
        parser.add_argument("--cell-size-y-um", type=float, help="Exact cell size on y, um.")
        parser.add_argument("--cell-size-z-um", type=float, help="Exact cell size on z, um.")
        parser.add_argument(
            "--element-order", type=int, default=2, choices=[1, 2], help="FEM element order."
        )
        parser.add_argument("--frequency-ghz", type=float, help="Highest frequency, GHz.")
        parser.add_argument("--eps-eff", type=float, default=6.225, help="Effective permittivity.")
        parser.add_argument("--smallest-feature-um", type=float, help="Smallest feature, um.")
        parser.add_argument("--has-jj", action="store_true", help="Device contains Josephson junctions.")

    def _mesh_gci_args(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--gci",
            dest="gci_values",
            help="Three monitored values (fine,medium,coarse) for Richardson GCI.",
        )
        parser.add_argument(
            "--gci-two",
            dest="gci_two_values",
            help="Two monitored values (fine,coarse) for two-point GCI.",
        )
        parser.add_argument("--gci-ratio", type=float, default=1.4, help="Ladder ratio r.")
        parser.add_argument("--assumed-order", type=float, help="Assumed order for --gci-two.")

    p_mesh = sub.add_parser(
        "mesh",
        help="Mesh control: classify, build a convergence ladder, generate a Gmsh mesh.",
    )
    mesh_sub = p_mesh.add_subparsers(dest="mesh_command", required=True)

    p_mesh_classify = mesh_sub.add_parser(
        "classify", help="Classify a mesh spec coarse/medium/fine, with reasons."
    )
    _mesh_args(p_mesh_classify)
    _mesh_gci_args(p_mesh_classify)
    p_mesh_classify.add_argument(
        "--thresholds-json",
        help="JSON object overriding MeshThresholds (live re-classification).",
    )
    p_mesh_classify.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_mesh_classify.set_defaults(func=_cmd_mesh_classify)

    p_mesh_ladder = mesh_sub.add_parser(
        "ladder", help="Build a mesh ladder (coarse -> fine) for a convergence study."
    )
    _mesh_args(p_mesh_ladder)
    p_mesh_ladder.add_argument("--steps", type=int, default=3, help="Ladder levels (>= 2).")
    p_mesh_ladder.add_argument("--ratio", type=float, default=1.4, help="Refinement ratio (>= 1.3).")
    p_mesh_ladder.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_mesh_ladder.set_defaults(func=_cmd_mesh_ladder)

    p_mesh_generate = mesh_sub.add_parser(
        "generate",
        help="Generate a Gmsh mesh from a CAD document with a MeshSpec "
        "(Palace path; openEMS custom mesh is planned).",
    )
    p_mesh_generate.add_argument("--cad", required=True, help="CAD document .json path.")
    p_mesh_generate.add_argument("--out", required=True, help="Output directory.")
    _mesh_args(p_mesh_generate)
    p_mesh_generate.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_mesh_generate.set_defaults(func=_cmd_mesh_generate)

    p_setup = sub.add_parser(
        "setup",
        help="Dependency provisioning: list install routes, install one tool (confirmed).",
    )
    setup_sub = p_setup.add_subparsers(dest="setup_command", required=True)

    p_setup_list = setup_sub.add_parser("list", help="List install routes for known tools.")
    p_setup_list.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_setup_list.set_defaults(func=_cmd_setup_list)

    p_setup_install = setup_sub.add_parser(
        "install", help="Install one tool. Without --confirm it only shows the plan."
    )
    p_setup_install.add_argument("tool", help="Tool key from `textlayout setup list`.")
    p_setup_install.add_argument(
        "--confirm", action="store_true", help="Actually run the install command."
    )
    p_setup_install.add_argument("--log", help="Append the install result to this JSON log.")
    p_setup_install.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_setup_install.set_defaults(func=_cmd_setup_install)

    p_gallery = sub.add_parser(
        "gallery",
        help="Process-aware design gallery: profiles, test structures, premise checks.",
    )
    gallery_sub = p_gallery.add_subparsers(dest="gallery_command", required=True)

    p_g_profiles = gallery_sub.add_parser(
        "profiles", help="List the process profiles P1–P6 with their key ranges."
    )
    p_g_profiles.set_defaults(func=_cmd_gallery_profiles)

    p_g_profile = gallery_sub.add_parser(
        "profile", help="Show one process profile as JSON."
    )
    p_g_profile.add_argument("profile_id", help="Profile id, e.g. P1.")
    p_g_profile.set_defaults(func=_cmd_gallery_profile)

    p_g_ts = gallery_sub.add_parser(
        "test-structure",
        help="Explain (and count the geometry of) a process test structure.",
    )
    p_g_ts.add_argument(
        "--kind",
        required=True,
        choices=["vernier", "dose_matrix", "spacing_sweep", "junction_sweep"],
        help="What the structure measures.",
    )
    p_g_ts.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_g_ts.set_defaults(func=_cmd_gallery_test_structure)

    p_g_check = gallery_sub.add_parser(
        "check",
        help="Run the process-rule calculators for a layout against a profile.",
    )
    p_g_check.add_argument("layout", help="Path to a Layout DSL JSON file.")
    p_g_check.add_argument("--profile", required=True, help="Profile id, e.g. P1.")
    p_g_check.set_defaults(func=_cmd_gallery_check)
    p_jobs = sub.add_parser(
        "jobs",
        help="Start, inspect, collect, cancel, and resume persistent local solver jobs.",
    )
    jobs_sub = p_jobs.add_subparsers(dest="jobs_command", required=True)

    def _add_job_root(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--job-root",
            default="out/jobs",
            help="Directory containing persistent job records.",
        )

    p_jobs_start = jobs_sub.add_parser(
        "start", help="Start a command under job control."
    )
    _add_job_root(p_jobs_start)
    p_jobs_start.add_argument(
        "--cwd", default=".", help="Working directory for the command."
    )
    p_jobs_start.add_argument(
        "--inventory-root",
        default=None,
        help="Directory to hash before and after the job. Default: --cwd.",
    )
    p_jobs_start.add_argument(
        "--env",
        action="append",
        default=[],
        help="Environment override as KEY=VALUE. May be repeated.",
    )
    p_jobs_start.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="Command to execute. Use -- before the command if it starts with an option.",
    )
    p_jobs_start.set_defaults(func=_cmd_jobs_start)

    for name, help_text, func in (
        ("status", "Inspect a job and write a heartbeat sample.", _cmd_jobs_status),
        (
            "collect",
            "Collect return code and solver-owned output inventory.",
            _cmd_jobs_collect,
        ),
        (
            "cancel",
            "Request cancellation and terminate the process group.",
            _cmd_jobs_cancel,
        ),
        (
            "resume",
            "Resume bookkeeping/post-processing without relaunching the solver.",
            _cmd_jobs_resume,
        ),
    ):
        p_job = jobs_sub.add_parser(name, help=help_text)
        _add_job_root(p_job)
        p_job.add_argument("job_id")
        p_job.set_defaults(func=func)

    p_srv = sub.add_parser("serve", help="Run the FastAPI plugin server.")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8000)
    p_srv.set_defaults(func=_cmd_serve)

    p_simulate = sub.add_parser(
        "simulate", help="Run supported external solver benchmarks."
    )
    simulate_sub = p_simulate.add_subparsers(dest="simulate_command", required=True)
    p_palace = simulate_sub.add_parser(
        "palace-resonator",
        help="Run the real 6 GHz quarter-wave Palace eigenmode benchmark.",
    )
    p_palace.add_argument("--out", required=True, help="Benchmark artifact directory.")
    palace_stages = (
        "preflight",
        "base_mesh",
        "base_amr",
        "mode_tracking",
        "numerical_sweeps",
        "physical_sensitivity",
        "evidence_promotion",
        "packet_generation",
    )
    p_palace.add_argument(
        "--status",
        action="store_true",
        help="Inspect persisted Palace stage records and active Palace/MPI processes.",
    )
    p_palace.add_argument(
        "--background",
        action="store_true",
        help="Start the Palace resonator workflow under persistent job control. "
        "The managed command always uses --resume so matching completed stages are reused.",
    )
    p_palace.add_argument(
        "--job-status",
        action="store_true",
        help="Inspect the persistent job record linked to this Palace output directory.",
    )
    p_palace.add_argument(
        "--cancel",
        action="store_true",
        help="Cancel the persistent Palace job linked to this output directory.",
    )
    p_palace.add_argument(
        "--job-root",
        default=None,
        help="Persistent job directory for --background/--job-status/--cancel. "
        "Default: <out>/jobs.",
    )
    p_palace.add_argument(
        "--resume",
        action="store_true",
        help="Reuse completed stages whose output hashes validate; do not rerun base AMR.",
    )
    p_palace.add_argument(
        "--stage",
        choices=palace_stages,
        default=None,
        help="Run only through the named resumable stage.",
    )
    p_palace.add_argument(
        "--from-stage",
        choices=palace_stages,
        default=None,
        help="Resume from the named stage, reusing prior stage artifacts when hashes match.",
    )
    p_palace.add_argument(
        "--processes", type=int, default=4, help="Palace MPI process count."
    )
    p_palace.add_argument(
        "--timeout",
        type=float,
        default=7200.0,
        help="Timeout per Palace solve in seconds.",
    )
    p_palace.add_argument(
        "--mesh-scale",
        type=float,
        default=3.0,
        help="Base-mesh density factor for the validated simplex mesh AMR refines "
        "from. The element count is U-shaped in this factor (fine local "
        "refinement dominates at low values, extreme grading at high values), "
        "with a practical minimum near 3.0 (~1e5 tets); values far from 3 "
        "produce much larger meshes.",
    )
    p_palace.add_argument(
        "--amr-iterations",
        type=int,
        default=5,
        help="Palace AMR MaxIts for the main study; at least 4 accepted iterations "
        "are required by the gates.",
    )
    p_palace.add_argument(
        "--amr-update-fraction",
        type=float,
        default=0.7,
        help="Fraction of the Palace ZZ indicator norm marked per adaptation.",
    )
    p_palace.add_argument(
        "--sweep-amr-iterations",
        type=int,
        default=2,
        help="Palace AMR MaxIts for the domain/physical sweeps. 0 skips the sweeps "
        "entirely (a reduced preflight running only the base AMR study). A lower "
        "positive value keeps the many sweep solves tractable.",
    )
    p_palace.add_argument(
        "--mode-count",
        type=int,
        default=4,
        help="Number of Palace eigenmodes to solve and retain per iteration.",
    )
    p_palace.add_argument(
        "--solved-states",
        type=int,
        default=None,
        help="Enable bounded AMR with this exact number of solved states.",
    )
    p_palace.add_argument(
        "--max-rss-gib",
        type=float,
        default=8.0,
        help="Hard process-group RSS limit for a bounded Palace run.",
    )
    p_palace.add_argument(
        "--max-runtime-seconds",
        type=int,
        default=1200,
        help="Hard solver runtime limit for a bounded Palace run.",
    )
    p_palace.add_argument(
        "--save-final-mesh",
        action="store_true",
        help="Explicitly request adaptation and serialization after the final solved state.",
    )
    p_palace.add_argument(
        "--bounded-validation-profile",
        action="store_true",
        help=(
            "Run the one-rank, two-mode, two-state coarse operational validation "
            "profile with one refinement, no sweeps, and no final mesh serialization."
        ),
    )
    p_palace.set_defaults(func=_cmd_simulate_palace_resonator)

    p_diagnostic = simulate_sub.add_parser(
        "palace-diagnostic",
        help="Run a bounded one-state Palace multimode classification catalog.",
    )
    p_diagnostic.add_argument("--out", required=True)
    p_diagnostic.add_argument("--mesh", required=True)
    p_diagnostic.add_argument("--fem-model", required=True)
    p_diagnostic.add_argument("--mode-count", type=int, default=8, choices=range(6, 11))
    p_diagnostic.add_argument("--timeout", type=float, default=1200.0)
    p_diagnostic.add_argument("--max-rss-gib", type=float, default=7.0)
    p_diagnostic.set_defaults(func=_cmd_simulate_palace_diagnostic)

    p_sqdmetal = simulate_sub.add_parser(
        "sqdmetal-tier1",
        help="Replicate the SQDMetal Tier-1 benchmark (Palace vs HFSS/COMSOL) at a bounded, honestly-labelled scale.",
    )
    p_sqdmetal.add_argument(
        "--out", required=True, help="Benchmark artifact directory."
    )
    p_sqdmetal.add_argument(
        "--structures",
        default="s1_single_cpw,s2_cpw_feedline,s3_transmon_resonator,s4_two_transmons,nb_cpw_anchor",
        help="Comma-separated structures (nb_cpw_anchor expands to nb1-nb5).",
    )
    p_sqdmetal.add_argument(
        "--mesh-scales",
        default="14.0,12.0,10.0",
        help="Comma-separated mesh-scale ladder (larger is coarser).",
    )
    p_sqdmetal.add_argument("--solver-order", type=int, default=2, choices=(1, 2, 3, 4))
    p_sqdmetal.add_argument(
        "--processes", type=int, default=1, help="Palace MPI process count."
    )
    p_sqdmetal.add_argument(
        "--timeout",
        type=float,
        default=1800.0,
        help="Timeout per Palace solve in seconds.",
    )
    p_sqdmetal.add_argument(
        "--max-dofs",
        type=int,
        default=2_000_000,
        help="DoF cap per solve; larger meshes are skipped, not run.",
    )
    p_sqdmetal.add_argument("--max-rss-gib", type=float, default=12.0)
    p_sqdmetal.add_argument(
        "--expected-gmres-systems",
        type=int,
        default=None,
        help=(
            "GMRES-system count a completed solve of the same structure needed "
            "(F6; e.g. 18 for S3 at 606k DoF in Gap-1 run 1). A timed-out run "
            "converging fewer than half of them is retried once with a "
            "different random seed. Unset: ARPACK variance is not assessed."
        ),
    )
    p_sqdmetal.add_argument(
        "--arpack-retry-seed",
        type=int,
        default=20261207,
        help="PETSc -random_seed for the one ARPACK-variance retry (F6).",
    )
    p_sqdmetal.add_argument(
        "--prepare-only",
        action="store_true",
        help="Write meshes and Palace configs plus analytic predictions; attempt no solve.",
    )
    p_sqdmetal.set_defaults(func=_cmd_simulate_sqdmetal_tier1)

    p_yield = sub.add_parser(
        "yield",
        help="JJ critical-current variability / fabrication-yield Monte Carlo. "
        "Drawing one SQUID loop proves geometry, not manufacturability.",
    )
    yield_sub = p_yield.add_subparsers(dest="yield_command", required=True)

    def _add_process_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--jc", type=float, required=True, help="Target Jc (uA/um^2).")
        p.add_argument(
            "--wafer-sigma-pct",
            type=float,
            required=True,
            help="Wafer-to-wafer Jc sigma (%% of mean).",
        )
        p.add_argument(
            "--local-sigma-pct",
            type=float,
            required=True,
            help="Junction-to-junction local Jc sigma (%% of mean).",
        )
        p.add_argument(
            "--cd-sigma-nm",
            type=float,
            default=0.0,
            help="Lithography CD sigma per linear dimension (nm).",
        )
        p.add_argument(
            "--area-bias-um2",
            type=float,
            default=0.0,
            help="Systematic junction-area bias (um^2).",
        )
        p.add_argument(
            "--gradient-pct-per-mm",
            type=float,
            default=0.0,
            help="Optional linear Jc gradient across the chip (%% of mean per mm).",
        )
        p.add_argument(
            "--width-um", type=float, required=True, help="Drawn junction width (um)."
        )
        p.add_argument(
            "--height-um", type=float, required=True, help="Drawn junction height (um)."
        )
        p.add_argument(
            "--shunt-c-pf", type=float, required=True, help="Shunt capacitance (pF)."
        )
        p.add_argument(
            "--target-ghz", type=float, required=True, help="Target frequency (GHz)."
        )
        p.add_argument(
            "--tolerance-mhz",
            type=float,
            required=True,
            help="Acceptance half-window (MHz).",
        )
        p.add_argument(
            "--seed", type=int, default=1234, help="Monte Carlo seed (reproducible)."
        )
        p.add_argument(
            "--out", default=None, help="Directory for the JSON/Markdown yield report."
        )

    p_yield_jj = yield_sub.add_parser(
        "jj", help="Single junction/mode yield: frequency distribution, hit rate, CI95."
    )
    _add_process_args(p_yield_jj)
    p_yield_jj.add_argument(
        "--n-samples", type=int, default=5000, help="Monte Carlo sample count."
    )
    p_yield_jj.set_defaults(func=_cmd_yield_jj)

    p_yield_array = yield_sub.add_parser(
        "qubit-array",
        help="Chip-level yield: probability that ALL qubits on a chip are simultaneously in spec.",
    )
    _add_process_args(p_yield_array)
    p_yield_array.add_argument(
        "--n-qubits",
        type=int,
        required=True,
        help="Qubits per chip that must all pass.",
    )
    p_yield_array.add_argument(
        "--n-chips",
        type=int,
        default=2000,
        help="Simulated chips (Monte Carlo trials).",
    )
    p_yield_array.add_argument(
        "--qubit-pitch-mm",
        type=float,
        default=1.0,
        help="Synthetic qubit placement pitch for the spatial gradient (mm).",
    )
    p_yield_array.set_defaults(func=_cmd_yield_qubit_array)

    p_chip = sub.add_parser(
        "chip",
        help="Multi-qubit chip-level frequency-collision analysis. A single-device "
        "closed loop cannot answer whether a processor works.",
    )
    chip_sub = p_chip.add_subparsers(dest="chip_command", required=True)

    p_chip_analyze = chip_sub.add_parser(
        "analyze",
        help="Deterministic + Monte Carlo collision analysis of a qubit lattice JSON file.",
    )
    p_chip_analyze.add_argument("lattice", help="Path to a QubitLattice JSON file.")
    p_chip_analyze.add_argument(
        "--n-samples", type=int, default=2000, help="Monte Carlo sample count."
    )
    p_chip_analyze.add_argument(
        "--seed", type=int, default=1234, help="Monte Carlo seed."
    )
    p_chip_analyze.add_argument(
        "--out",
        default=None,
        help="Directory for chip_yield_report.json/.md and collision_matrix.csv.",
    )
    p_chip_analyze.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when the nominal (target-frequency) lattice has any collision.",
    )
    p_chip_analyze.set_defaults(func=_cmd_chip_analyze)

    p_chip_optimize = chip_sub.add_parser(
        "optimize",
        help="Greedily retune target frequencies to reduce/eliminate collisions.",
    )
    p_chip_optimize.add_argument("lattice", help="Path to a QubitLattice JSON file.")
    p_chip_optimize.add_argument(
        "--max-retune-mhz",
        type=float,
        default=300.0,
        help="Max allowed retune from each qubit's original target (MHz).",
    )
    p_chip_optimize.add_argument(
        "--step-mhz", type=float, default=5.0, help="Greedy search step size (MHz)."
    )
    p_chip_optimize.add_argument(
        "--out",
        default=None,
        help="Directory for chip_optimize_report.json/.md.",
    )
    p_chip_optimize.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when the optimizer does not reach a collision-free result.",
    )
    p_chip_optimize.set_defaults(func=_cmd_chip_optimize)

    p_chip_yield_curve = chip_sub.add_parser(
        "yield-curve",
        help="Collision-free yield vs per-qubit frequency sigma for a lattice "
        "(sweep of run_chip_collision_yield; ch. 22).",
    )
    p_chip_yield_curve.add_argument("lattice", help="Path to a QubitLattice JSON file.")
    p_chip_yield_curve.add_argument(
        "--sigmas",
        default="0,10,20,30,50,80,120",
        help="Comma-separated per-qubit sigma values in MHz (default 0,10,20,30,50,80,120).",
    )
    p_chip_yield_curve.add_argument(
        "--n-samples", type=int, default=2000, help="Monte Carlo samples per sigma point."
    )
    p_chip_yield_curve.add_argument(
        "--seed", type=int, default=1234, help="Monte Carlo seed (offset per sigma point)."
    )
    p_chip_yield_curve.add_argument(
        "--out",
        default=None,
        help="Directory for yield_curve.json/.csv plot data.",
    )
    p_chip_yield_curve.set_defaults(func=_cmd_chip_yield_curve)

    p_pdk = sub.add_parser(
        "pdk",
        help="Foundry PDK abstraction: list registered technologies or inspect a PDK's "
        "full provenance and process parameters.",
    )
    pdk_sub = p_pdk.add_subparsers(dest="pdk_command", required=True)

    p_pdk_list = pdk_sub.add_parser(
        "list",
        help="List all registered technology names (LayoutSpec.technology values).",
    )
    p_pdk_list.set_defaults(func=_cmd_pdk_list)

    p_pdk_info = pdk_sub.add_parser(
        "info",
        help="Print full PDK metadata (version, foundry_validated, layers, source).",
    )
    p_pdk_info.add_argument(
        "name", help="PDK name, e.g. 'example_superconducting_pdk'."
    )
    p_pdk_info.set_defaults(func=_cmd_pdk_info)

    p_pdk_apply = pdk_sub.add_parser(
        "apply-calibration",
        help="Apply a calibration overlay to a base PDK, writing a NEW calibrated "
        "PDK file (the base is never edited). Synthetic overlays yield an "
        "illustrative-status PDK, never internal/foundry calibrated.",
    )
    p_pdk_apply.add_argument(
        "--base",
        required=True,
        help="Base PDK name or YAML path the overlay was fitted against.",
    )
    p_pdk_apply.add_argument(
        "--overlay", required=True, help="Path to calibrated_pdk_overlay.yaml."
    )
    p_pdk_apply.add_argument(
        "--out",
        required=True,
        help="Output path for the calibrated PDK YAML (must differ from base).",
    )
    p_pdk_apply.set_defaults(func=_cmd_pdk_apply_calibration)

    p_measurement = sub.add_parser(
        "measurement",
        help="Simulation-vs-measurement correlation: the path from illustrative to "
        "fab-calibrated numbers.",
    )
    measurement_sub = p_measurement.add_subparsers(
        dest="measurement_command", required=True
    )

    p_meas_compare = measurement_sub.add_parser(
        "compare",
        help="Residual table: simulated/predicted vs measured, per device per quantity.",
    )
    p_meas_compare.add_argument(
        "--predicted", required=True, help="Path to a JSON list of SimulatedPrediction."
    )
    p_meas_compare.add_argument(
        "--measured",
        required=True,
        help="Path to MeasurementRecord data: JSON list or CSV (columns = field names).",
    )
    p_meas_compare.add_argument(
        "--out",
        default=None,
        help="Directory for measurement_residuals.csv and measurement_comparison_report.json/.md.",
    )
    p_meas_compare.set_defaults(func=_cmd_measurement_compare)

    p_meas_calibrate = measurement_sub.add_parser(
        "calibrate",
        help="Fit capacitance/inductance/loss-tangent/Jc correction factors from measurements.",
    )
    p_meas_calibrate.add_argument(
        "--predicted", required=True, help="Path to a JSON list of SimulatedPrediction."
    )
    p_meas_calibrate.add_argument(
        "--measured",
        required=True,
        help="Path to MeasurementRecord data: JSON list or CSV (columns = field names).",
    )
    p_meas_calibrate.add_argument(
        "--production",
        action="store_true",
        help="Mark the resulting calibration as non-synthetic (real cooldown data "
        "only). Refused when any input record is flagged synthetic.",
    )
    p_meas_calibrate.add_argument(
        "--base-pdk",
        default="generic_2metal",
        help="Registered PDK name or YAML path the overlay binds to (recorded "
        "with sha256; default: generic_2metal).",
    )
    p_meas_calibrate.add_argument(
        "--min-samples",
        type=int,
        default=3,
        help="Minimum matched pairs per factor; below this the factor reports "
        "INSUFFICIENT_MEASUREMENT_DATA instead of a fit.",
    )
    p_meas_calibrate.add_argument(
        "--out",
        default=None,
        help="Directory for calibrated_pdk_overlay.yaml, "
        "measurement_calibration_report.json/.md (plus legacy calibration.yaml).",
    )
    p_meas_calibrate.set_defaults(func=_cmd_measurement_calibrate)

    p_kqc = sub.add_parser(
        "kqcircuits-cpw",
        help="Generate verified straight CPW gap masks via an isolated KQCircuits runtime; no EM simulation.",
    )
    p_kqc.add_argument("request", help="JSON: length_um, width_um, gap_um.")
    p_kqc.add_argument(
        "--python",
        required=True,
        help="Python executable in the pinned external environment.",
    )
    p_kqc.add_argument(
        "--out",
        required=True,
        help="Fresh output directory; existing runs are preserved.",
    )
    p_kqc.set_defaults(func=_cmd_kqcircuits)

    p_qm = sub.add_parser(
        "quantum-metal-mask",
        help="Generate independently checked charge-pad/ground masks; no junction or EM simulation.",
    )
    p_qm.add_argument("request", help="JSON dimensions in micrometres.")
    p_qm.add_argument(
        "--python", required=True, help="Pinned external Python executable."
    )
    p_qm.add_argument("--out", required=True, help="New output directory.")
    p_qm.set_defaults(func=_cmd_quantum_metal_mask)

    p_epr = sub.add_parser(
        "pyepr-circuit",
        help="Run an ideal one-mode circuit with convergence/reference checks; no EM extraction.",
    )
    p_epr.add_argument("request", help="JSON: ej_over_h_hz, ec_over_h_hz.")
    p_epr.add_argument(
        "--python", required=True, help="External pyEPR-quantum 1.0.2 interpreter."
    )
    p_epr.add_argument("--out", required=True, help="Fresh evidence directory.")
    p_epr.set_defaults(func=_cmd_pyepr_circuit)

    p_cq = sub.add_parser(
        "circuitq-lc",
        help="Run ideal LC with fixed grid/domain/reference checks; no EM extraction.",
    )
    p_cq.add_argument("request", help="JSON: capacitance_f, inductance_h.")
    p_cq.add_argument(
        "--python", required=True, help="Audited external CircuitQ 1.2.1 interpreter."
    )
    p_cq.add_argument("--out", required=True, help="Fresh evidence directory.")
    p_cq.set_defaults(func=_cmd_circuitq_lc)

    p_sqc = sub.add_parser(
        "sqcircuit-lc",
        help="Run specified ideal LC with fixed eigenpair/reference checks; no EM extraction.",
    )
    p_sqc.add_argument(
        "request",
        help="JSON SI fields: capacitance_f, inductance_h, branch_capacitance_f (additional parallel capacitance).",
    )
    p_sqc.add_argument(
        "--python",
        required=True,
        help="Audited isolated SQcircuit 1.0.0 Python executable.",
    )
    p_sqc.add_argument(
        "--out",
        required=True,
        help="Fresh evidence directory; existing runs are preserved.",
    )
    p_sqc.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="Finite positive worker timeout in seconds (default: 120); no resume.",
    )
    p_sqc.set_defaults(func=_cmd_sqcircuit_lc)

    p_prior = sub.add_parser(
        "squadds-prior",
        help="Read a pinned offline WM1 frequency prior; no simulation or network.",
    )
    p_prior.add_argument(
        "database", type=Path, help="Local pinned measured_device_database.json."
    )
    p_prior.add_argument(
        "--device",
        required=True,
        choices=[f"qubit_{i}" for i in range(1, 7)],
        help="Exact WM1 device; no inferred geometry mapping.",
    )
    p_prior.set_defaults(func=_cmd_squadds_prior)

    p_metadata = sub.add_parser(
        "squadds-metadata",
        help="Execute pinned local metadata helpers; PRIOR_ONLY, no electrical validation.",
    )
    p_metadata.add_argument(
        "database", type=Path, help="Local pinned measured_device_database.json."
    )
    p_metadata.add_argument(
        "--python",
        required=True,
        help="Audited isolated SQuADDS 0.4.5 Python executable.",
    )
    p_metadata.add_argument(
        "--out",
        required=True,
        help="Fresh evidence directory; existing runs are preserved.",
    )
    p_metadata.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="Finite positive worker timeout in seconds (default: 120); no resume.",
    )
    p_metadata.set_defaults(func=_cmd_squadds_metadata)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result: int = args.func(args)
        return result
    except TextLayoutError as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
