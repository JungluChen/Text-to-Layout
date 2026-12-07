"""Reshitnyk et al. 2016 empty-box TE101 rerun with Palace.

Reproduces the *empty* hybrid cavity of Reshitnyk et al., EPJ QT 3, 13
(2016), Fig. 1 / Sec. II: a 30.00 x 4.60 x 27.40 mm rectangular box
(Al 6061 + Cu C10100 insert in the paper) with the chip removed, as a PEC
vacuum box. The paper quotes no HFSS frequency for the empty box — its
HFSS eigenmode run was used for Q only, with a fitted Cu conductivity —
so the comparison is against the paper's *measured* bare-cavity TE101
(7.5905 GHz at ~20 mK) and against the closed-form empty-box value
(7.409 GHz). The 2.4% gap to the measurement is the unmodelled Cu insert
and coupling ports (insert size unpublished), not a solver error: the
solver is validated by the closed form, the measurement by the insert.

Method: structured tetrahedral mesh written by this script (pure Python,
no Gmsh dependency — a box needs no mesher), Palace 0.17 eigenmode,
order 1, three nested levels (h = 5.0 / 2.5 / 1.25 mm), Richardson/GCI
via :func:`textlayout.simulation.convergence_order.estimate_order`.

Run::

    uv run python scripts/run_reshitnyk_box.py --out simulation/gallery-paper-devices/reshitnyk-box

Regenerating is deterministic: meshes are rebuilt from the dimensions in
this file, configs are written next to them, and ``results.json`` records
SHA-256 hashes of every input and output. Meshes are not committed
(they are regenerated); configs, eig CSVs, ``results.json`` and
``summary.md`` are.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Paper geometry: Reshitnyk et al. 2016, Sec. II, hybrid cavity
# 30.00 x 4.60 x 27.40 mm (Al 6061 body + Cu C10100 insert).
A_MM, B_MM, D_MM = 30.00, 4.60, 27.40
# Paper measured bare-cavity TE101 (no chip), ~20 mK.
MEASURED_GHZ = 7.5905
# Nested refinement ladder: (label, nx, ny, nz); h = A/nx mm.
LEVELS: tuple[tuple[str, int, int, int], ...] = (
    ("coarse", 6, 1, 5),
    ("mid", 12, 2, 11),
    ("fine", 24, 4, 22),
)
C_M_S = 299792458.0


def closed_form_te101_ghz(a_mm: float, b_mm: float, d_mm: float) -> float:
    """Empty PEC box TE101: (c/2) * sqrt(1/a^2 + 1/d^2)."""
    return C_M_S / 2.0 * math.sqrt((1 / (a_mm / 1000.0)) ** 2 + (1 / (d_mm / 1000.0)) ** 2) / 1e9


def _triple(p: tuple[float, float, float], q, r, s) -> float:
    u = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
    v = (r[0] - p[0], r[1] - p[1], r[2] - p[2])
    w = (s[0] - p[0], s[1] - p[1], s[2] - p[2])
    return (
        u[0] * (v[1] * w[2] - v[2] * w[1])
        - u[1] * (v[0] * w[2] - v[2] * w[0])
        + u[2] * (v[0] * w[1] - v[1] * w[0])
    ) / 6.0


def build_box_mesh(a: float, b: float, d: float, nx: int, ny: int, nz: int) -> str:
    """Structured tet mesh of a box, MSH 2.2 ASCII (coordinates in mm).

    Volume physical 1 (vacuum), boundary triangles physical 2 (PEC).
    Each cube is split into 6 tets around its main diagonal; every tet
    is asserted to have positive volume.
    """
    nx1, ny1, nz1 = nx + 1, ny + 1, nz + 1

    def nid(i: int, j: int, k: int) -> int:
        return 1 + i + nx1 * j + nx1 * ny1 * k

    nodes = [
        (a * i / nx, b * j / ny, d * k / nz)
        for k in range(nz1)
        for j in range(ny1)
        for i in range(nx1)
    ]
    corner = (
        (0, 0, 0),
        (1, 0, 0),
        (1, 1, 0),
        (0, 1, 0),
        (0, 0, 1),
        (1, 0, 1),
        (1, 1, 1),
        (0, 1, 1),
    )
    cube_tets = ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6))
    tets: list[tuple[int, int, int, int]] = []
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                base = [nid(i + dx, j + dy, k + dz) for dx, dy, dz in corner]
                pts = [nodes[n - 1] for n in base]
                for tet in cube_tets:
                    if _triple(pts[tet[0]], pts[tet[1]], pts[tet[2]], pts[tet[3]]) <= 0:
                        raise ValueError("tet with non-positive volume")
                    tets.append(tuple(base[t] for t in tet))

    tris: list[tuple[int, int, int]] = []
    for j in range(ny):
        for k in range(nz):
            tris.append((nid(0, j, k), nid(0, j, k + 1), nid(0, j + 1, k + 1)))
            tris.append((nid(0, j, k), nid(0, j + 1, k + 1), nid(0, j + 1, k)))
            tris.append((nid(nx, j, k), nid(nx, j + 1, k), nid(nx, j + 1, k + 1)))
            tris.append((nid(nx, j, k), nid(nx, j + 1, k + 1), nid(nx, j, k + 1)))
    for i in range(nx):
        for k in range(nz):
            tris.append((nid(i, 0, k), nid(i + 1, 0, k), nid(i + 1, 0, k + 1)))
            tris.append((nid(i, 0, k), nid(i + 1, 0, k + 1), nid(i, 0, k + 1)))
            tris.append((nid(i, ny, k), nid(i, ny, k + 1), nid(i + 1, ny, k + 1)))
            tris.append((nid(i, ny, k), nid(i + 1, ny, k + 1), nid(i + 1, ny, k)))
    for i in range(nx):
        for j in range(ny):
            tris.append((nid(i, j, 0), nid(i, j + 1, 0), nid(i + 1, j + 1, 0)))
            tris.append((nid(i, j, 0), nid(i + 1, j + 1, 0), nid(i + 1, j, 0)))
            tris.append((nid(i, j, nz), nid(i + 1, j, nz), nid(i + 1, j + 1, nz)))
            tris.append((nid(i, j, nz), nid(i + 1, j + 1, nz), nid(i, j + 1, nz)))

    lines = [
        "$MeshFormat",
        "2.2 0 8",
        "$EndMeshFormat",
        "$PhysicalNames",
        "2",
        '3 1 "vacuum"',
        '2 2 "pec"',
        "$EndPhysicalNames",
        "$Nodes",
        str(len(nodes)),
    ]
    lines += [f"{n + 1} {x:.9g} {y:.9g} {z:.9g}" for n, (x, y, z) in enumerate(nodes)]
    lines += ["$EndNodes", "$Elements", str(len(tets) + len(tris))]
    eid = 0
    for t in tets:
        eid += 1
        lines.append(f"{eid} 4 2 1 1 {' '.join(map(str, t))}")
    for t in tris:
        eid += 1
        lines.append(f"{eid} 2 2 2 2 {' '.join(map(str, t))}")
    lines.append("$EndElements")
    return "\n".join(lines) + "\n"


def palace_config(mesh_name: str, output: str, target_ghz: float) -> dict:
    return {
        "Problem": {"Type": "Eigenmode", "Verbose": 2, "Output": output},
        "Model": {"Mesh": mesh_name, "L0": 1e-3},
        "Domains": {
            "Materials": [{"Attributes": [1], "Permeability": 1.0, "Permittivity": 1.0}],
            "Postprocessing": {"Energy": [{"Index": 1, "Attributes": [1]}]},
        },
        "Boundaries": {"PEC": {"Attributes": [2]}},
        "Solver": {
            "Order": 1,
            "Device": "CPU",
            "Eigenmode": {"N": 2, "Tol": 1e-10, "Target": target_ghz, "Save": 0},
            "Linear": {"Type": "Default", "Tol": 1e-10, "MaxIts": 1000},
        },
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _palace_version() -> str:
    from textlayout.solvers.palace.capability import detect_palace

    capability = detect_palace()
    if not capability.available:
        raise SystemExit(f"Palace unavailable: {capability.unavailable_reason}")
    if capability.version:
        return str(capability.version)
    # Version probe returns None for this install; fall back to the
    # install record written by scripts/external/install_palace.py.
    record = Path.home() / ".cache" / "textlayout-palace" / "install.json"
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
        version = data.get("palace_version")
        commit = data.get("palace_commit")
        if version:
            return f"{version} (commit {commit})" if commit else str(version)
    except (OSError, ValueError):
        pass
    return "unknown"


def main(argv: list[str] | None = None) -> int:
    from textlayout.simulation.convergence_order import GridLevel, estimate_order
    from textlayout.solvers.palace.capability import detect_palace
    from textlayout.solvers.palace.parser import parse_eigenmodes
    from textlayout.solvers.palace.runner import run_palace

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="simulation/gallery-paper-devices/reshitnyk-box")
    parser.add_argument(
        "--levels", default="coarse,mid,fine", help="comma-separated subset of coarse,mid,fine"
    )
    parser.add_argument("--processes", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=1800.0)
    parser.add_argument("--skip-solve", action="store_true", help="write meshes and configs only")
    args = parser.parse_args(argv)

    out = (ROOT / args.out).resolve() if not Path(args.out).is_absolute() else Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    wanted = [item.strip() for item in args.levels.split(",") if item.strip()]
    levels = [item for item in LEVELS if item[0] in wanted]
    if len(levels) != len(wanted):
        print(
            f"unknown level: {sorted(set(wanted) - {item[0] for item in levels})}", file=sys.stderr
        )
        return 2

    closed = closed_form_te101_ghz(A_MM, B_MM, D_MM)
    print(f"closed-form TE101: {closed:.6f} GHz; paper measured: {MEASURED_GHZ} GHz")
    capability = detect_palace()
    if not args.skip_solve and not capability.available:
        print(f"Palace unavailable: {capability.unavailable_reason}", file=sys.stderr)
        return 2
    version = _palace_version() if not args.skip_solve else "not-run"

    results: list[dict] = []
    for label, nx, ny, nz in levels:
        level_dir = out / label
        level_dir.mkdir(parents=True, exist_ok=True)
        mesh_text = build_box_mesh(A_MM, B_MM, D_MM, nx, ny, nz)
        mesh_path = level_dir / f"box_{label}.msh"
        mesh_path.write_text(mesh_text, encoding="utf-8")
        config = palace_config(f"box_{label}.msh", f"reshitnyk_{label}", 7.0)
        config_path = level_dir / f"config_{label}.json"
        config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        record: dict = {
            "level": label,
            "divisions": [nx, ny, nz],
            "h_mm": A_MM / nx,
            "tetrahedra": nx * ny * nz * 6,
            "mesh_sha256": _sha256(mesh_path),
            "config_sha256": _sha256(config_path),
        }
        if args.skip_solve:
            record["status"] = "PREPARED"
            results.append(record)
            print(f"[{label}] prepared only")
            continue
        started = time.perf_counter()
        run = run_palace(
            capability,
            config_path,
            cwd=level_dir,
            timeout_seconds=args.timeout,
            processes=args.processes,
        )
        record["runtime_seconds"] = round(time.perf_counter() - started, 2)
        record["return_code"] = run.return_code
        # Palace writes eig.csv inside the Problem Output directory
        # ("reshitnyk_<label>"), not in the run cwd.
        eig_csv = level_dir / f"reshitnyk_{label}" / "eig.csv"
        if run.return_code != 0 or not eig_csv.is_file():
            record["status"] = "FAILED"
            record["reason"] = (
                f"Palace exit {run.return_code}; eig.csv present: {eig_csv.is_file()}"
            )
            results.append(record)
            print(f"[{label}] FAILED (exit {run.return_code})")
            continue
        modes = parse_eigenmodes(eig_csv)
        (level_dir / f"eig_{label}.csv").write_bytes(eig_csv.read_bytes())
        te101 = modes[0].frequency_ghz
        record["status"] = "COMPLETED"
        record["te101_ghz"] = te101
        record["modes_ghz"] = [m.frequency_ghz for m in modes]
        record["error_vs_closed_form_pct"] = 100.0 * (te101 - closed) / closed
        record["error_vs_measured_pct"] = 100.0 * (te101 - MEASURED_GHZ) / MEASURED_GHZ
        record["eig_csv_sha256"] = _sha256(level_dir / f"eig_{label}.csv")
        results.append(record)
        print(
            f"[{label}] TE101 = {te101:.6f} GHz "
            f"({record['error_vs_closed_form_pct']:+.4f}% vs closed form, "
            f"{record['error_vs_measured_pct']:+.3f}% vs measured)"
        )

    payload = {
        "schema": "textlayout.gallery-paper-device.v1",
        "device": "Reshitnyk et al. 2016 hybrid cavity, empty box (no chip)",
        "geometry_mm": {"a": A_MM, "b": B_MM, "d": D_MM},
        "closed_form_te101_ghz": closed,
        "paper_measured_te101_ghz": MEASURED_GHZ,
        "paper_simulated_te101_ghz": None,
        "paper_simulated_note": (
            "The paper's HFSS eigenmode run was used for Q only (Cu conductivity "
            "fitted to match Q); no HFSS frequency was quoted, so there is no "
            "paper-simulated frequency to compare against."
        ),
        "solver": f"Palace {version}",
        "solver_order": 1,
        "levels": results,
    }
    completed = [r for r in results if r.get("status") == "COMPLETED"]
    if len(completed) >= 3:
        grid = [GridLevel(characteristic_length=r["h_mm"], value=r["te101_ghz"]) for r in completed]
        order = estimate_order(grid, expected_order=2.0)
        payload["convergence"] = {
            "behaviour": order.behaviour,
            "observed_order": order.observed_order,
            "extrapolated_ghz": order.extrapolated_value,
            "gci_percent": order.gci_percent,
            "in_asymptotic_range": order.in_asymptotic_range,
            "richardson_applicable": order.richardson_applicable,
            "notes": order.notes,
        }
        if order.extrapolated_value is not None:
            payload["extrapolated_error_vs_closed_form_pct"] = (
                100.0 * (order.extrapolated_value - closed) / closed
            )
    (out / "results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Reshitnyk et al. 2016 — empty-box TE101 (Palace rerun)",
        "",
        f"- Geometry: {A_MM} x {B_MM} x {D_MM} mm PEC vacuum box (chip removed).",
        f"- Closed-form TE101: **{closed:.6f} GHz**.",
        f"- Paper measured (bare cavity, ~20 mK): **{MEASURED_GHZ} GHz**.",
        "- Paper simulated: none quoted (HFSS used for Q only).",
        "",
        "| Level | h (mm) | Tets | TE101 (GHz) | vs closed form | vs measured |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        if r.get("status") == "COMPLETED":
            lines.append(
                f"| {r['level']} | {r['h_mm']:.2f} | {r['tetrahedra']} | "
                f"{r['te101_ghz']:.6f} | {r['error_vs_closed_form_pct']:+.4f}% | "
                f"{r['error_vs_measured_pct']:+.3f}% |"
            )
        else:
            lines.append(
                f"| {r['level']} | {r['h_mm']:.2f} | {r['tetrahedra']} | "
                f"{r.get('status')} | — | — |"
            )
    conv = payload.get("convergence")
    if conv:
        lines += [
            "",
            f"- Convergence: {conv['behaviour']}, observed order "
            f"{conv['observed_order']}, Richardson "
            f"{conv['extrapolated_ghz']} GHz, GCI {conv['gci_percent']}%."
            if conv["extrapolated_ghz"] is not None
            else f"- Convergence: {conv['behaviour']} (no extrapolation).",
        ]
    lines += [
        "",
        "The ~2.4% gap to the measured value is the unmodelled Cu insert and "
        "coupling ports (insert size unpublished), not a solver error: the "
        "solver is validated by the closed form. Q is not comparable (the "
        "paper's HFSS Q used a fitted conductivity; a PEC eigenmode gives no Q).",
        "",
        "Regenerate: `uv run python scripts/run_reshitnyk_box.py --out "
        "simulation/gallery-paper-devices/reshitnyk-box`.",
        "",
    ]
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out / 'results.json'} and {out / 'summary.md'}")
    return 0 if all(r.get("status") in ("COMPLETED", "PREPARED") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
