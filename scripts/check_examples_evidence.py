"""Re-verify the examples evidence index against the committed artifacts.

``examples/EVIDENCE.md`` + ``examples/evidence_manifest.json`` claim, for
every example, what is proven and how strongly. This gate makes that index
falsifiable: it fails if an example directory has no manifest entry (or vice
versa), if evidence files vanish, if a recorded result drifts from the
solver/canonical record it cites, if a PASS verdict rests on prepared-only
proof, or if a withdrawn value reappears as an active result in the
showcase index. Stdlib only; no solver is executed.

F1 error taxonomy (schema v2): every manifest result must name its
``error_class`` (solver | modelling | geometry | unknown) and either a
justified ``error_bound_pct`` or a null bound with an ``error_bound_reason``.
A result with ``error_class`` unknown and no bound cannot be promoted above
``SIMULATION_EXECUTED``: for showcase/solver_benchmark entries its canonical
record must not carry a verified status, and no entry may pair that
combination with a PASS verdict on executed-solver proof.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "examples" / "evidence_manifest.json"
INDEX_MD = ROOT / "examples" / "EVIDENCE.md"
CATEGORIES = ("benchmarks", "showcase", "acceptance", "solver_benchmarks")
# Directories under a category that are not examples.
NON_EXAMPLE_DIRS = {"evidence", "extraction", "simulation"}
VERDICTS = {"PASS", "PARTIAL", "UNPROVEN"}
PROOF_LEVELS = {"a", "b", "c", "d"}
ERROR_CLASSES = {"solver", "modelling", "geometry", "unknown"}
#: Canonical statuses that assert the value agreed with its target inside
#: tolerance -- i.e. promoted above SIMULATION_EXECUTED. Mirrors
#: textlayout.evidence.contract.VERIFIED_STATUSES; this script is stdlib-only
#: and must not import the package to read it.
VERIFIED_STATUSES = {"PHYSICS_VERIFIED", "REFERENCE_AGREED", "MEASUREMENT_CORRELATED"}


def _load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _discover(root: Path) -> set[str]:
    found: set[str] = set()
    for category in CATEGORIES:
        base = root / "examples" / category
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if child.is_dir() and child.name not in NON_EXAMPLE_DIRS:
                found.add(f"{category}/{child.name}")
    return found


def _close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    # Purely relative: an absolute floor would overwhelm small quantities
    # such as the 1.013e-15 s^2 LC product.
    return abs(a - b) <= abs(b) * 1e-6


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    manifest_path = root / "examples" / "evidence_manifest.json"
    index_md_path = root / "examples" / "EVIDENCE.md"
    if not manifest_path.is_file():
        return [f"missing {manifest_path.relative_to(root)}"]
    manifest = _load(manifest_path)
    if manifest.get("schema") != "textlayout.examples-evidence.v2":
        errors.append("evidence_manifest.json: unexpected schema (want v2 with F1 error taxonomy)")
    entries = manifest.get("entries", [])
    by_id: dict[str, dict[str, Any]] = {}
    for entry in entries:
        eid = entry.get("id")
        if eid in by_id:
            errors.append(f"duplicate manifest entry {eid}")
        by_id[eid] = entry

    discovered = _discover(root)
    for missing in sorted(discovered - set(by_id)):
        errors.append(f"{missing}: example directory has no evidence manifest entry")
    for extra in sorted(set(by_id) - discovered):
        errors.append(f"{extra}: manifest entry has no example directory")

    index_text = index_md_path.read_text(encoding="utf-8") if index_md_path.is_file() else ""
    if not index_text:
        errors.append("missing examples/EVIDENCE.md")

    showcase_index_path = root / "examples" / "showcase" / "index.json"
    showcase_index = _load(showcase_index_path) if showcase_index_path.is_file() else {}
    index_limitations = {
        e["id"]: e.get("limitation", "")
        for e in showcase_index.get("examples", []) + showcase_index.get("archived_examples", [])
    }

    for eid, entry in sorted(by_id.items()):
        verdict = entry.get("verdict")
        levels = set(entry.get("proof_levels", []))
        if verdict not in VERDICTS:
            errors.append(f"{eid}: invalid verdict {verdict!r}")
        if not levels or not levels <= PROOF_LEVELS:
            errors.append(f"{eid}: invalid proof_levels {sorted(levels)}")
        if verdict == "PASS" and levels <= {"d"}:
            errors.append(f"{eid}: PASS verdict rests on prepared-only proof")
        if "b" in levels and not entry.get("solver_executed"):
            errors.append(f"{eid}: proof level (b) claimed but solver_executed is false")
        if entry.get("solver_executed") and "b" not in levels:
            errors.append(f"{eid}: solver_executed true but proof level (b) not claimed")

        # F1 error taxonomy: mandatory on every numeric result.
        result = entry.get("result") or {}
        error_class = result.get("error_class")
        if error_class not in ERROR_CLASSES:
            errors.append(
                f"{eid}: missing or invalid error_class {error_class!r} "
                f"(want one of {sorted(ERROR_CLASSES)})"
            )
        if "error_bound_pct" not in result:
            errors.append(f"{eid}: missing error_bound_pct")
        else:
            bound = result["error_bound_pct"]
            if bound is not None and (
                isinstance(bound, bool) or not isinstance(bound, (int, float)) or bound < 0
            ):
                errors.append(
                    f"{eid}: error_bound_pct must be a number >= 0 or null, got {bound!r}"
                )
            if bound is None and not (result.get("error_bound_reason") or "").strip():
                errors.append(
                    f"{eid}: error_bound_pct null requires a non-empty error_bound_reason"
                )
            if (
                result.get("error_bound_reason") is not None
                and not isinstance(result["error_bound_reason"], str)
            ):
                errors.append(f"{eid}: error_bound_reason must be a string")
        # Promotion gate: unknown + unbounded cannot sit above
        # SIMULATION_EXECUTED. The canonical-status half is enforced in the
        # showcase/solver_benchmarks branches below; the manifest half is
        # that such a result may not carry a PASS on executed-solver proof.
        if error_class == "unknown" and result.get("error_bound_pct") is None:
            if verdict == "PASS" and "b" in levels:
                errors.append(
                    f"{eid}: error_class unknown with no error bound cannot be "
                    "promoted above SIMULATION_EXECUTED (PASS on solver proof)"
                )
        for rel in entry.get("evidence_files", []):
            if not (root / rel).is_file():
                errors.append(f"{eid}: evidence file missing: {rel}")
        rows = [line for line in index_text.splitlines() if f"`{eid}`" in line]
        if not rows:
            errors.append(f"{eid}: not listed in examples/EVIDENCE.md")
        elif not any(f"**{verdict}**" in row for row in rows):
            errors.append(f"{eid}: EVIDENCE.md row verdict does not match manifest {verdict}")

        result_value_md = (entry.get("result") or {}).get("value")
        if result_value_md is not None and rows:
            numbers = [
                float(token)
                for row in rows
                for token in re.findall(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", row)
            ]
            if not any(abs(n - result_value_md) <= abs(result_value_md) * 2e-3 for n in numbers):
                errors.append(
                    f"{eid}: EVIDENCE.md row does not contain manifest result {result_value_md}"
                )

        folder = root / "examples" / eid
        layout = folder / "layout.json"
        if layout.is_file():
            spec = _load(layout)
            for key, value in (spec.get("target") or {}).items():
                if not isinstance(value, (int, float)):
                    errors.append(
                        f"{eid}: layout.json target.{key} is not numeric "
                        f"({value!r}); LayoutSpec targets must be numbers"
                    )

        category = eid.split("/", 1)[0]
        result_value = (entry.get("result") or {}).get("value")
        if category == "showcase":
            simulation = _load(folder / "simulation.json")
            canonical = _load(folder / "evidence" / "canonical.json")
            if bool(simulation.get("solver_executed")) != bool(entry.get("solver_executed")):
                errors.append(f"{eid}: solver_executed disagrees with simulation.json")
            if not _close(result_value, simulation.get("extracted_value")):
                errors.append(
                    f"{eid}: manifest result {result_value} != simulation.json "
                    f"extracted_value {simulation.get('extracted_value')}"
                )
            if not _close(result_value, canonical.get("extracted_value")):
                errors.append(
                    f"{eid}: manifest result {result_value} != canonical.json "
                    f"extracted_value {canonical.get('extracted_value')}"
                )
            if verdict == "PASS" and canonical.get("target_tolerance_passed") is not True:
                errors.append(f"{eid}: PASS but canonical target_tolerance_passed is not true")
            if canonical.get("error_class") != result.get("error_class"):
                errors.append(
                    f"{eid}: manifest error_class {result.get('error_class')!r} != "
                    f"canonical.json {canonical.get('error_class')!r}"
                )
            if not _close(result.get("error_bound_pct"), canonical.get("error_bound_pct")):
                errors.append(
                    f"{eid}: manifest error_bound_pct {result.get('error_bound_pct')!r} != "
                    f"canonical.json {canonical.get('error_bound_pct')!r}"
                )
            if (
                result.get("error_class") == "unknown"
                and result.get("error_bound_pct") is None
                and canonical.get("status") in VERIFIED_STATUSES
            ):
                errors.append(
                    f"{eid}: error_class unknown with no error bound but canonical "
                    f"status is {canonical.get('status')!r}, promoted above "
                    "SIMULATION_EXECUTED"
                )
            superseded = canonical.get("superseded") or {}
            withdrawn = superseded.get("extracted_value")
            limitation = index_limitations.get(eid.split("/", 1)[1], "")
            if withdrawn is not None and f"{withdrawn:.3f}" in limitation:
                errors.append(
                    f"{eid}: showcase index limitation cites withdrawn value "
                    f"{withdrawn:.3f} as an active result"
                )
        elif category == "acceptance":
            record = _load(folder / "result.json")
            expected = {"INFEASIBLE": "PASS", "GEOMETRY_PASS": "PARTIAL"}.get(
                str(record.get("verdict"))
            )
            if expected is not None and verdict != expected:
                errors.append(
                    f"{eid}: manifest verdict {verdict} != acceptance verdict "
                    f"{record.get('verdict')} (expected {expected})"
                )
            if bool(record.get("solver_executed")) != bool(entry.get("solver_executed")):
                errors.append(f"{eid}: solver_executed disagrees with result.json")
            quantity = (entry.get("result") or {}).get("quantity")
            analytical = record.get("analytical_estimate") or {}
            recorded = analytical.get(str(quantity))
            if recorded is None:
                errors.append(f"{eid}: no analytical record for {quantity} in result.json")
            elif not _close(result_value, float(recorded)):
                errors.append(
                    f"{eid}: manifest result {result_value} != result.json "
                    f"analytical_estimate.{quantity} {recorded}"
                )
        elif category == "solver_benchmarks":
            canonical = _load(folder / "evidence" / "frequency_canonical.json")
            if not _close(result_value, canonical.get("extracted_value")):
                errors.append(
                    f"{eid}: manifest result {result_value} != frequency_canonical.json "
                    f"extracted_value {canonical.get('extracted_value')}"
                )
            if canonical.get("error_class") != result.get("error_class"):
                errors.append(
                    f"{eid}: manifest error_class {result.get('error_class')!r} != "
                    f"frequency_canonical.json {canonical.get('error_class')!r}"
                )
            if not _close(result.get("error_bound_pct"), canonical.get("error_bound_pct")):
                errors.append(
                    f"{eid}: manifest error_bound_pct {result.get('error_bound_pct')!r} != "
                    f"frequency_canonical.json {canonical.get('error_bound_pct')!r}"
                )
            if (
                result.get("error_class") == "unknown"
                and result.get("error_bound_pct") is None
                and canonical.get("status") in VERIFIED_STATUSES
            ):
                errors.append(
                    f"{eid}: error_class unknown with no error bound but canonical "
                    f"status is {canonical.get('status')!r}, promoted above "
                    "SIMULATION_EXECUTED"
                )
            target_value = (entry.get("target") or {}).get("value")
            if not _close(target_value, canonical.get("target_value")):
                errors.append(
                    f"{eid}: manifest target {target_value} != frequency_canonical.json "
                    f"target_value {canonical.get('target_value')}"
                )
            if verdict == "PASS" and canonical.get("status") != "PHYSICS_VERIFIED":
                errors.append(
                    f"{eid}: PASS but canonical status is {canonical.get('status')!r}, "
                    "not PHYSICS_VERIFIED"
                )
        elif category == "benchmarks":
            verification = _load(folder / "verification.json")
            if verdict == "PASS" and verification.get("status") not in {"pass", "infeasible"}:
                errors.append(
                    f"{eid}: PASS but verification.json status is {verification.get('status')!r}"
                )

            quantity = (entry.get("result") or {}).get("quantity")
            estimate_keys = {
                "capacitance_pf": "estimated_capacitance_pf",
                "impedance_ohm": "estimated_z0_ohm",
                "inductance_nh": "estimated_inductance_nh",
                "quarter_wave_length_um": "quarter_wave_length_um",
                "field_modulation_period_uT": "field_modulation_period_uT",
                "required_lc_product_s2": "required_lc_product_s2",
            }
            estimate_key = estimate_keys.get(str(quantity))
            if estimate_key is not None:
                analytical = verification.get("analytical_evidence") or {}
                estimates = analytical.get("estimates") or {}
                recorded = estimates.get(estimate_key, analytical.get(estimate_key))
                if recorded is None:
                    estimate_md = folder / "analytical_estimate.md"
                    if estimate_md.is_file():
                        match = re.search(
                            rf"`{re.escape(estimate_key)}`:\s*`([0-9.eE+-]+)`",
                            estimate_md.read_text(encoding="utf-8"),
                        )
                        recorded = float(match.group(1)) if match else None
                if recorded is None:
                    errors.append(
                        f"{eid}: no analytical record for {estimate_key} to verify against"
                    )
                elif not _close(result_value, float(recorded)):
                    errors.append(
                        f"{eid}: manifest result {result_value} != analytical "
                        f"{estimate_key} {recorded}"
                    )
            sim_manifest = folder / "simulation" / "simulation_manifest.json"
            if sim_manifest.is_file():
                record = _load(sim_manifest)
                if bool(record.get("solver_executed")) != bool(entry.get("solver_executed")):
                    errors.append(f"{eid}: solver_executed disagrees with simulation_manifest.json")
    return errors


def main() -> int:
    errors = check()
    if errors:
        print("Examples evidence audit FAILED:")
        for error in errors:
            print(f"  - {error}")
        return 1
    count = len(_load(MANIFEST)["entries"])
    print(f"Examples evidence audit passed: {count} examples indexed and verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
