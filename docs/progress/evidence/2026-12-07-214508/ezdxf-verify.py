"""Re-read the retained #086 ezdxf evidence and regenerate the comparison.

Stdlib plus ezdxf only: re-opens the retained ``ezdxf_probe.dxf`` and
``ezdxf_probe_mm.dxf`` with a fresh ``ezdxf.readfile`` and with its own
inline stdlib DXF parser, recomputes the shoelace areas from first
principles, re-judges the retained ``ezdxf_run.json`` against the gates,
diffs the canonical um probe file against the retained repeat probe file
classifying every differing line, and writes
``ezdxf-reference-comparison.json``. It deliberately imports nothing
from ``textlayout`` -- the evidence must regenerate in an environment
where only ezdxf is installed, so the fixed smoke case (60x50 um
rectangle on ``metal``, L-shaped hexagon on ``gap``; DXF R2010;
$INSUNITS 13 um / 4 mm) and the gate logic are mirrored here from
first principles. If the smoke case ever changes, this script must
change with it; it validates the record against the pinned constants
and fails loudly otherwise.

The repeat run retained only the um probe file
(``repeat-ezdxf_probe.dxf``); no repeat mm file was retained, so the
canonical-vs-repeat diff is computed for the um file only.

Run from the repository root with the pinned ezdxf 1.4.5 importable:

    python docs/progress/evidence/2026-12-07-214508/ezdxf-verify.py
"""

import hashlib
import json
import math
import re
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent

#: Fixed smoke case, mirrored from the adapter (see
#: ``src/textlayout/solvers/ezdxf_adapter.py``). Pinned: the evidence
#: in this directory is the record of this one case.
EXPECTED = {
    "metal": [(0.0, 0.0), (60.0, 0.0), (60.0, 50.0), (0.0, 50.0)],
    "gap": [
        (100.0, 0.0),
        (140.0, 0.0),
        (140.0, 40.0),
        (120.0, 40.0),
        (120.0, 20.0),
        (100.0, 20.0),
    ],
}
EXPECTED_AREAS = {"metal": 3000.0, "gap": 1200.0}
GATE_MAX_MM_ERROR_UM = 1e-9
GATE_MAX_AREA_ERROR_UM2 = 1e-9
RUN_SCHEMA = "textlayout.ezdxf-run.v1"
EZDXF_VERSION = "1.4.5"

GUID_RE = re.compile(r"^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")
VERSION_TS_RE = re.compile(r"^1\.4\.5 @ \d{4}-\d{2}-\d{2}T")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shoelace(points) -> float:
    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def parse_dxf_groups(path: Path):
    """Return the raw (code, value) group-code pairs of a DXF file."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    pairs = []
    for i in range(0, len(lines) - 1, 2):
        try:
            code = int(lines[i].strip())
        except ValueError:
            continue
        pairs.append((code, lines[i + 1]))
    return pairs


def inline_parse(path: Path):
    """Inline stdlib DXF reader: LWPOLYLINE vertices per layer + $INSUNITS.

    Returns (polygons, insunits) with polygons keyed by layer name.
    """
    pairs = parse_dxf_groups(path)
    insunits = None
    polygons: dict[str, list] = {}
    expect_insunits = False
    expect_section_name = False
    in_entities = False
    current_layer = None
    current_points: list | None = None
    pending_x: float | None = None
    for code, value in pairs:
        if code == 0 and value == "SECTION":
            expect_section_name = True
            continue
        if expect_section_name and code == 2:
            in_entities = value == "ENTITIES"
            expect_section_name = False
            continue
        if code == 0 and value == "ENDSEC":
            in_entities = False
            if current_layer is not None and current_points:
                polygons[current_layer] = current_points
            current_layer = None
            current_points = None
            pending_x = None
            continue
        if not in_entities:
            if code == 9 and value == "$INSUNITS":
                expect_insunits = True
                continue
            if expect_insunits and code == 70:
                insunits = int(value)
                expect_insunits = False
                continue
            continue
        if code == 0 and value == "LWPOLYLINE":
            if current_layer is not None and current_points:
                polygons[current_layer] = current_points
            current_layer = None
            current_points = []
            pending_x = None
            continue
        if current_points is not None:
            if code == 8:
                current_layer = value
            elif code == 10:
                pending_x = float(value)
            elif code == 20 and pending_x is not None:
                current_points.append((pending_x, float(value)))
                pending_x = None
            elif code == 0:
                if current_layer is not None and current_points:
                    polygons[current_layer] = current_points
                current_layer = None
                current_points = None
                pending_x = None
    if current_layer is not None and current_points:
        polygons[current_layer] = current_points
    return polygons, insunits


def ezdxf_parse(path: Path):
    """Re-read with ezdxf: LWPOLYLINE vertices per layer + $INSUNITS."""
    import ezdxf

    doc = ezdxf.readfile(str(path))
    polygons: dict[str, list] = {}
    for entity in doc.modelspace().query("LWPOLYLINE"):
        polygons[entity.dxf.layer] = [
            (float(x), float(y)) for x, y in entity.get_points("xy")
        ]
    return polygons, doc.header.get("$INSUNITS")


def classify_diff_line(canonical: str, repeat: str) -> str:
    """Classify one differing line pair from the canonical/repeat diff."""
    if GUID_RE.match(canonical.strip()) and GUID_RE.match(repeat.strip()):
        return "guid"
    if VERSION_TS_RE.match(canonical.strip()) and VERSION_TS_RE.match(
        repeat.strip()
    ):
        return "version-timestamp"
    try:
        c = float(canonical.strip())
        r = float(repeat.strip())
        if 2400000.0 < c < 2500000.0 and 2400000.0 < r < 2500000.0:
            return "timestamp"
    except ValueError:
        pass
    return "other"


def diff_files(canonical: Path, repeat: Path) -> dict:
    c_lines = canonical.read_text(encoding="utf-8", errors="replace").splitlines()
    r_lines = repeat.read_text(encoding="utf-8", errors="replace").splitlines()
    differing = []
    for idx, (c, r) in enumerate(zip(c_lines, r_lines)):
        if c != r:
            differing.append(
                {
                    "line": idx + 1,
                    "canonical": c,
                    "repeat": r,
                    "class": classify_diff_line(c, r),
                }
            )
    classes: dict[str, int] = {}
    for entry in differing:
        classes[entry["class"]] = classes.get(entry["class"], 0) + 1
    return {
        "canonical": canonical.name,
        "repeat": repeat.name,
        "canonical_lines": len(c_lines),
        "repeat_lines": len(r_lines),
        "differing_lines": len(differing),
        "classes": classes,
        "all_classified_guid_or_timestamp": all(
            entry["class"] in ("guid", "timestamp", "version-timestamp")
            for entry in differing
        ),
        "entries": differing,
    }


def main() -> None:
    run = json.loads((EVIDENCE / "ezdxf_run.json").read_text())
    repeat = json.loads((EVIDENCE / "repeat-ezdxf_run.json").read_text())
    assert run["schema"] == RUN_SCHEMA, run["schema"]
    assert repeat["schema"] == RUN_SCHEMA, repeat["schema"]

    gates: dict[str, bool] = {}
    details: dict[str, object] = {}

    # Fresh ezdxf re-read of both retained probe files.
    um_ezdxf, um_units = ezdxf_parse(EVIDENCE / "ezdxf_probe.dxf")
    mm_ezdxf, mm_units = ezdxf_parse(EVIDENCE / "ezdxf_probe_mm.dxf")
    gates["ezdxf_version_is_1.4.5"] = (
        __import__("ezdxf").__version__ == EZDXF_VERSION
    )
    gates["um_units_13"] = um_units == 13
    gates["mm_units_4"] = mm_units == 4
    gates["um_vertices_exact"] = um_ezdxf == EXPECTED
    mm_um = {
        layer: [(x * 1000.0, y * 1000.0) for x, y in points]
        for layer, points in mm_ezdxf.items()
    }
    mm_error = max(
        abs(a - b)
        for layer in EXPECTED
        for (x1, y1), (x2, y2) in zip(mm_um[layer], EXPECTED[layer])
        for a, b in ((x1, x2), (y1, y2))
    )
    gates["mm_conversion_within_1e-9_um"] = mm_error <= GATE_MAX_MM_ERROR_UM
    details["max_abs_mm_conversion_error_um"] = mm_error

    # Independent inline-parser re-read of both files.
    um_parsed, um_p_units = inline_parse(EVIDENCE / "ezdxf_probe.dxf")
    mm_parsed, mm_p_units = inline_parse(EVIDENCE / "ezdxf_probe_mm.dxf")
    gates["independent_parser_agrees"] = (
        um_parsed == um_ezdxf
        and mm_parsed == mm_ezdxf
        and um_p_units == 13
        and mm_p_units == 4
    )

    # Shoelace areas from the re-read vertices.
    areas = {layer: shoelace(points) for layer, points in um_ezdxf.items()}
    area_error = max(
        abs(areas[layer] - EXPECTED_AREAS[layer]) for layer in EXPECTED_AREAS
    )
    gates["areas_within_1e-9_um2"] = area_error <= GATE_MAX_AREA_ERROR_UM2
    gates["areas_match_record"] = areas == run["areas_um2"]
    details["areas_um2"] = areas
    details["max_abs_area_error_um2"] = area_error
    details["total_area_um2"] = math.fsum(areas.values())

    # Record self-consistency: file hashes and gate flags.
    gates["record_file_hash_matches"] = (
        sha256_file(EVIDENCE / "ezdxf_probe.dxf") == run["probe_sha256"]
        and sha256_file(EVIDENCE / "ezdxf_probe_mm.dxf")
        == run["probe_mm_sha256"]
    )
    gates["record_gates_recomputed"] = all(run["gate_results"].values())
    gates["repeat_numbers_reproduce"] = (
        repeat["all_gates_pass"]
        and repeat["areas_um2"] == run["areas_um2"]
        and repeat["polygons_um"] == run["polygons_um"]
        and repeat["max_abs_mm_conversion_error_um"] == 0.0
        and repeat["max_abs_area_error_um2"] == 0.0
    )

    # Canonical-vs-repeat diff (um file only; no repeat mm file retained).
    diff = diff_files(
        EVIDENCE / "ezdxf_probe.dxf", EVIDENCE / "repeat-ezdxf_probe.dxf"
    )
    gates["repeat_diff_only_guid_or_timestamp"] = (
        diff["all_classified_guid_or_timestamp"]
    )

    all_pass = all(gates.values())
    # Flat h5py-style top-level keys: the comparison file is the
    # reference re-read, so its headline numbers live at the top
    # level (the same shape as h5py-reference-comparison.json);
    # the full recomputed gates and the classified diff are kept
    # alongside for auditability.
    comparison = {
        "schema": "textlayout.ezdxf-reference-comparison.v1",
        "reread_vertices_exact_um": gates["um_vertices_exact"],
        "reread_mm_conversion_max_abs_error_um": details[
            "max_abs_mm_conversion_error_um"
        ],
        "reread_total_area_um2": details["total_area_um2"],
        "parser_agrees": gates["independent_parser_agrees"],
        "run_record_assessment_all_gates_pass": gates[
            "record_gates_recomputed"
        ],
        "file_sha256_matches_run_record": gates["record_file_hash_matches"],
        "repeat_diff_only_guids_and_timestamps": gates[
            "repeat_diff_only_guid_or_timestamp"
        ],
        "gates_recomputed": gates,
        "details": details,
        "canonical_vs_repeat_diff": diff,
        "all_gates_pass": all_pass,
    }
    (EVIDENCE / "ezdxf-reference-comparison.json").write_text(
        json.dumps(comparison, indent=1, sort_keys=True) + "\n"
    )
    print(json.dumps(comparison, indent=1, sort_keys=True))
    if not all_pass:
        raise SystemExit("ezdxf verify FAILED: not all recomputed gates pass")


if __name__ == "__main__":
    main()
