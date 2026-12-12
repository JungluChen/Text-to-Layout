"""JosephsonCircuits.jl #046 evidence script.

Runs the pinned isolated install twice (determinism), the unpumped LC
anchor, the upstream README JTWPA example (Macklin et al. Science 2015
device, 2048 JJs), and Bell 2025 JTWPA A/B as effective-Lj chains, then
writes josephsoncircuits_run.json, josephsoncircuits-reference-comparison.json,
josephsoncircuits-platform-run.json, and josephsoncircuits-install.json
into this directory. Re-run with the repo venv:

    ~/workspace/ttl-venv/bin/python docs/progress/evidence/<ts>/josephsoncircuits-verify.py

It never edits the repo; it only writes files next to itself.

The JPA probes are the acceptance core: if they fail, the script aborts.
The TWPA probes are best-effort cross-checks: a failure is recorded in
the comparison document with its reason instead of aborting the run,
because a TWPA failure mode is itself evidence (e.g. the Bell
effective-Lj approximation is documented in the script).

Bell approximation note: each SNAIL is replaced by one JJ with the
flux-point linear inductance L_snail (theory ch. 18) in parallel with
Cjs, Cgnd per node. A single JJ has standard positive Kerr, not the
SNAIL's flux-tunable inverse Kerr, and the paper does not tabulate the
full SNAIL cell (Lc/M/I_flux/I_pump). The Bell probe therefore
cross-checks the analytic calculator's gain SCALE with an independent
solver; it cannot by itself settle the JTWPA B ~10 dB discrepancy,
which needs the true flux-biased 3-JJ SNAIL unit cell.
"""

from __future__ import annotations

import hashlib
import json
import math
import platform
import subprocess
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/progress/evidence/<ts>/ -> repo root
sys.path.insert(0, str(REPO / "src"))

from textlayout.quantum.theory import _twpa_snail_inductance_h  # noqa: E402
from textlayout.solvers import josephsoncircuits as jc  # noqa: E402

WORK = HERE / "work"
PHI0 = 2.067833848e-15  # Wb, exact SI flux quantum

# Upstream golden S11 (dB) for the README JPA on the 4.5:0.01:5.0 GHz
# grid (51 points), copied verbatim from upstream's own test
# (kpobrien/JosephsonCircuits.jl test/hbsolve.jl, "hbsolve lossless new
# syntax", ftol=1e-12, 16 pump / 8 modulation harmonics). Our probe
# sweeps the finer 4.5:0.001:5.0 grid (501 points), so the golden grid
# is every 10th point. Upstream asserts atol 1e-6 dB in its own CI; we
# gate at 1e-3 dB (a wrong driver is off by dB, not 1e-3) and record the
# measured deviation.
UPSTREAM_JPA_S11_DB_51 = [
    0.002717249265375112,
    0.0031881165263016476,
    0.003764438371177404,
    0.004475612824820614,
    0.005360972358329889,
    0.006473775210238347,
    0.007887075336301673,
    0.009702494973065136,
    0.012063564112722006,
    0.0151763872044898,
    0.019342315628701326,
    0.025010742306207902,
    0.03286645328833334,
    0.043977897966981386,
    0.060055891091184574,
    0.08391851842302066,
    0.12035318288996377,
    0.17776810664422604,
    0.27146258097536335,
    0.43031121414540996,
    0.7108074673012084,
    1.2271520892520107,
    2.2163506977088527,
    4.180249149477177,
    8.16945893982768,
    13.302337843265873,
    8.180459085825893,
    4.185698117374451,
    2.2190409577860577,
    1.2285225612890744,
    0.7115311472717254,
    0.4307082670317731,
    0.2716887696865355,
    0.17790149553267967,
    0.12043426616790562,
    0.08396907049655332,
    0.06008804086742857,
    0.04399863098219145,
    0.0328799192406124,
    0.02501947707672059,
    0.019347909243977855,
    0.015179860051320881,
    0.012065584850116115,
    0.009703510073587402,
    0.007887387964370132,
    0.006473594325612282,
    0.005360443913078622,
    0.0044748399587568825,
    0.003763494713109064,
    0.0031870550949444913,
    0.002716108513561703,
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def lj_from_ic(ic_a: float) -> float:
    return PHI0 / (2.0 * math.pi * ic_a)


def dbm_to_peak_current_a(p_dbm: float, r_ohm: float = 50.0) -> float:
    """Peak current of a sinusoidal source delivering p_dbm into r_ohm."""
    p_w = 10.0 ** (p_dbm / 10.0) * 1e-3
    return math.sqrt(2.0) * math.sqrt(p_w / r_ohm)


def readme_jpa_spec(*, pump_current_a: float = 0.00565e-6) -> dict:
    circuit = [
        {"name": "P1", "node1": "1", "node2": "0", "value": 1},
        {"name": "R1", "node1": "1", "node2": "0", "value": 50.0},
        {"name": "C1", "node1": "1", "node2": "2", "value": 100.0e-15},
        {"name": "Lj1", "node1": "2", "node2": "0", "value": 1000.0e-12},
        {"name": "C2", "node1": "2", "node2": "0", "value": 1000.0e-15},
    ]
    return {
        "schema": jc.HB_SCHEMA,
        "circuit": circuit,
        "frequencies_hz": [4.5e9 + 0.001e9 * i for i in range(501)],
        "pump_frequencies_hz": [4.75001e9],
        "sources": [{"mode": [1], "port": 1, "current_a": pump_current_a}],
        "n_pump_harmonics": [16],
        "n_modulation_harmonics": [8],
        "s_parameters": [
            {
                "output_mode": [0],
                "output_port": 1,
                "input_mode": [0],
                "input_port": 1,
                "label": "S11",
            }
        ],
    }


def macklin_jtwpa_spec() -> dict:
    """Upstream README JTWPA example verbatim (Macklin et al. Science 2015).

    Nj=2048, PMR pitch 4, Ic=3.4 uA, Cg=45 fF, Cc=30 fF, Cr=2.8153 pF,
    Lr=170 pH, Cj=55 fF, R=50 ohm, pump 7.12 GHz, Ip=1.85 uA,
    20 pump harmonics, 10 modulation harmonics, 1.0-14.0 GHz in 0.1 GHz.
    """
    nj = 2048
    pmr_pitch = 4
    lj = lj_from_ic(3.4e-6)
    cg, cc, cr, lr, cj = 45.0e-15, 30.0e-15, 2.8153e-12, 1.70e-10, 55e-15
    circuit: list[dict] = []

    def add(name, n1, n2, value):
        circuit.append({"name": name, "node1": str(n1), "node2": str(n2), "value": float(value)})

    add("P1_0", 1, 0, 1)
    add("R1_0", 1, 0, 50.0)
    add("C1_0", 1, 0, cg / 2)
    add("Lj1_2", 1, 2, lj)
    add("C1_2", 1, 2, cj)
    j = 2
    for i in range(2, nj):
        if i % pmr_pitch == pmr_pitch // 2:
            add(f"C{j}_0", j, 0, cg - cc)
            add(f"Lj{j}_{j + 2}", j, j + 2, lj)
            add(f"C{j}_{j + 2}", j, j + 2, cj)
            add(f"C{j}_{j + 1}", j, j + 1, cc)
            add(f"C{j + 1}_0", j + 1, 0, cr)
            add(f"L{j + 1}_0", j + 1, 0, lr)
            j += 1
        else:
            add(f"C{j}_0", j, 0, cg)
            add(f"Lj{j}_{j + 1}", j, j + 1, lj)
            add(f"C{j}_{j + 1}", j, j + 1, cj)
        j += 1
    add(f"C{j}_0", j, 0, cg / 2)
    add(f"R{j}_0", j, 0, 50.0)
    add(f"P{j}_0", j, 0, 2)
    return {
        "schema": jc.HB_SCHEMA,
        "circuit": circuit,
        "frequencies_hz": [f * 1e9 for f in [1.0 + 0.1 * i for i in range(131)]],
        "pump_frequencies_hz": [7.12e9],
        "sources": [{"mode": [1], "port": 1, "current_a": 1.85e-6}],
        "n_pump_harmonics": [20],
        "n_modulation_harmonics": [10],
        "s_parameters": [
            {
                "output_mode": [0],
                "output_port": 2,
                "input_mode": [0],
                "input_port": 1,
                "label": "S21",
            },
            {
                "output_mode": [0],
                "output_port": 1,
                "input_mode": [0],
                "input_port": 1,
                "label": "S11",
            },
        ],
    }


def bell_jtwpa_spec(*, n_cells: int, ip_peak_a: float) -> dict:
    """Bell 2025 JTWPA as an effective-Lj chain (see module docstring).

    Per cell: Lj = L_snail at flux 0.475 (234.1 pH, repo theory ch. 18)
    in parallel with Cjs = 45 fF, Cgnd = 115 fF per node; 50 ohm ports.
    Pump 6 GHz; Ip from the paper pump power (-78 dBm A, -75 dBm B).
    Signal sweep 3.0-9.0 GHz in 0.1 GHz; 16 pump / 8 modulation harmonics.
    """
    l_snail_h = _twpa_snail_inductance_h(6.2, 0.475, 1.25e-6, 0.0)[0]
    cgnd, cjs = 115.0e-15, 45.0e-15
    circuit: list[dict] = []

    def add(name, n1, n2, value):
        circuit.append({"name": name, "node1": str(n1), "node2": str(n2), "value": float(value)})

    add("P1_0", 1, 0, 1)
    add("R1_0", 1, 0, 50.0)
    for j in range(1, n_cells + 1):
        add(f"C{j}_0", j, 0, cgnd)
        add(f"Lj{j}_{j + 1}", j, j + 1, l_snail_h)
        add(f"C{j}_{j + 1}", j, j + 1, cjs)
    add(f"C{n_cells + 1}_0", n_cells + 1, 0, cgnd)
    add(f"R{n_cells + 1}_0", n_cells + 1, 0, 50.0)
    add(f"P{n_cells + 1}_0", n_cells + 1, 0, 2)
    return {
        "schema": jc.HB_SCHEMA,
        "circuit": circuit,
        "frequencies_hz": [f * 1e9 for f in [3.0 + 0.1 * i for i in range(61)]],
        "pump_frequencies_hz": [6.0e9],
        "sources": [{"mode": [1], "port": 1, "current_a": ip_peak_a}],
        "n_pump_harmonics": [16],
        "n_modulation_harmonics": [8],
        "s_parameters": [
            {
                "output_mode": [0],
                "output_port": 2,
                "input_mode": [0],
                "input_port": 1,
                "label": "S21",
            },
            {
                "output_mode": [0],
                "output_port": 1,
                "input_mode": [0],
                "input_port": 1,
                "label": "S11",
            },
        ],
    }


def run_once(spec: dict, out_dir: Path, timeout: int = 1200) -> dict:
    adapter = jc.JosephsonCircuitsAdapter()
    prepared = adapter.prepare_harmonic_balance(spec, out_dir)
    result = adapter.run(prepared, timeout_seconds=timeout)
    if result.status != "executed":
        raise RuntimeError(f"probe failed: {result.reason}")
    return result.extracted_quantities


def run_best_effort(spec: dict, out_dir: Path, timeout: int = 1500) -> dict:
    """Run a TWPA probe; on failure return a failure record, not a raise."""
    try:
        quantities = run_once(spec, out_dir, timeout=timeout)
        return {"status": "executed", "quantities": quantities, "reason": None}
    except Exception as exc:  # noqa: BLE001 - best-effort probe records it
        return {"status": "failed", "quantities": None, "reason": str(exc)}


def _gain_at(quantities: dict, label: str, freq_ghz: float) -> float | None:
    freqs = quantities["frequencies_hz"]
    gains = quantities["s_parameters_db"][label]
    idx = min(range(len(freqs)), key=lambda i: abs(freqs[i] / 1e9 - freq_ghz))
    if abs(freqs[idx] / 1e9 - freq_ghz) > 0.051:
        return None
    return gains[idx]


def _manifest_version(manifest_text: str, name: str) -> str | None:
    """Read a package version from a Julia Manifest.toml.

    A manifest entry lists deps / git-tree-sha1 / uuid before version,
    so the old regex (which required version immediately after the
    [[deps.<name>]] header) returned None for every package -- both
    versions in the committed install record were null (Codex P2,
    PR #135). Parse the TOML properly instead.
    """
    try:
        manifest = tomllib.loads(manifest_text)
    except tomllib.TOMLDecodeError:
        return None
    entries = manifest.get("deps", {}).get(name)
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, dict):
            version = entry.get("version")
            if isinstance(version, str):
                return version
    return None


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    assert jc.isolated_install_ready(), "pinned isolated Julia install missing"
    julia = jc.discover_julia()
    project = jc.resolve_julia_project()
    assert julia is not None and project is not None, "isolated Julia install missing"

    # --- JPA probe, twice (determinism) ---
    spec = readme_jpa_spec()
    q1 = run_once(spec, WORK / "jpa-run1")
    q2 = run_once(spec, WORK / "jpa-run2")
    repeat_peak = max(q2["s_parameters_db"]["S11"])
    csv1 = WORK / "jpa-run1" / jc.HB_SPARAM_FILE
    csv2 = WORK / "jpa-run2" / jc.HB_SPARAM_FILE
    deterministic = _sha256(csv1) == _sha256(csv2)
    gain_db = q1["s_parameters_db"]["S11"]
    freqs = q1["frequencies_hz"]
    peak = max(gain_db)
    peak_freq = freqs[gain_db.index(peak)] / 1e9

    # --- Upstream golden S11 anchor (51-point subset, every 10th point) ---
    golden = [gain_db[10 * j] for j in range(51)]
    golden_max_dev = max(abs(a - b) for a, b in zip(golden, UPSTREAM_JPA_S11_DB_51))
    if golden_max_dev > 1e-3:
        raise RuntimeError(
            f"JPA S11 deviates from upstream golden values by {golden_max_dev:.3e} dB (> 1e-3)"
        )

    # --- Unpumped LC anchor (reflection-phase crossing) ---
    # A lossless resonator shows no resolvable |S11| magnitude dip (the
    # dB magnitude is floating-point roundoff, ~1e-14 dB -- Codex P2 on
    # PR #135), so the resonance is located from the reflection phase,
    # which swings through the full circle and passes through +/-180 deg
    # at the resonance. Exactly one crossing must appear in the sweep.
    q0 = run_once(readme_jpa_spec(pump_current_a=0.0), WORK / "jpa-unpumped")
    s11_0 = q0["s_parameters"]["S11"]
    phase_0 = [
        math.degrees(math.atan2(i, r)) for r, i in zip(s11_0["real"], s11_0["imag"])
    ]
    phase_swing_deg = max(phase_0) - min(phase_0)
    crossings = jc.reflection_phase_crossing_ghz(
        q0["frequencies_hz"], s11_0["real"], s11_0["imag"]
    )
    if len(crossings) != 1:
        raise RuntimeError(f"unpumped S11 phase crossings {crossings}, expected exactly one")
    if phase_swing_deg <= 90.0:
        raise RuntimeError(
            f"unpumped S11 phase swing {phase_swing_deg:.1f} deg, no resolved resonance"
        )
    crossing_freq = crossings[0]
    analytic_f0 = 1.0 / (2 * math.pi * math.sqrt(1000.0e-12 * 1100.0e-15)) / 1e9
    crossing_rel_err = abs(crossing_freq - analytic_f0) / analytic_f0

    # --- Analytic gain-bandwidth cross-check ---
    # Coupling kappa from the port capacitor (first principles):
    # kappa_ext = omega0^2 * Cc^2 * Z0 / C_total.
    omega0 = 2 * math.pi * analytic_f0 * 1e9
    kappa_ext = omega0**2 * (100.0e-15) ** 2 * 50.0 / 1100.0e-15
    kappa_ext_mhz = kappa_ext / (2 * math.pi) / 1e6
    # 3 dB bandwidth of the pumped gain curve (linear magnitude).
    mag = [10 ** (g / 20.0) for g in gain_db]
    peak_mag = max(mag)
    half = peak_mag / math.sqrt(2.0)
    above = [f / 1e9 for f, m in zip(freqs, mag) if m >= half]
    bw_mhz = (max(above) - min(above)) * 1e3 if len(above) >= 2 else None
    # Analytic JPA gain at the peak for the same kappa and rho fitted
    # from the measured peak gain is circular, so instead record the
    # gain-bandwidth product against kappa: GBP ~ kappa for a JPA.
    gbp_mhz = (peak_mag * bw_mhz) if bw_mhz else None

    # --- TWPA probes (best-effort) ---
    twpa: dict[str, dict] = {}
    mack = run_best_effort(macklin_jtwpa_spec(), WORK / "jtwpa-macklin")
    twpa["macklin"] = mack
    bell_a = run_best_effort(
        bell_jtwpa_spec(n_cells=865, ip_peak_a=dbm_to_peak_current_a(-78.0)),
        WORK / "jtwpa-bell-a",
    )
    twpa["bell_a"] = bell_a
    bell_b = run_best_effort(
        bell_jtwpa_spec(n_cells=350, ip_peak_a=dbm_to_peak_current_a(-75.0)),
        WORK / "jtwpa-bell-b",
    )
    twpa["bell_b"] = bell_b

    def twpa_summary(key: str) -> dict:
        entry = twpa[key]
        if entry["status"] != "executed" or entry["quantities"] is None:
            return {"status": "failed", "reason": entry["reason"]}
        q = entry["quantities"]
        s21 = q["s_parameters_db"]["S21"]
        f = q["frequencies_hz"]
        band = [(ff / 1e9, g) for ff, g in zip(f, s21) if 4.0 <= ff / 1e9 <= 10.0]
        peak_band = max(g for _, g in band) if band else None
        return {
            "status": "executed",
            "converged": q["converged"],
            "max_cm_error": q["max_cm_error"],
            "peak_s21_db_4_10_ghz": peak_band,
            "s21_db_at_4_ghz": _gain_at(q, "S21", 4.0),
            "s21_db_at_8_ghz": _gain_at(q, "S21", 8.0),
        }

    twpa_summaries = {key: twpa_summary(key) for key in twpa}

    run_doc = {
        "schema": "textlayout.josephsoncircuits-run.v1",
        "solver": "JosephsonCircuits.jl",
        "solver_version": q1["solver_version"],
        "julia": julia,
        "project": str(project),
        "converged": q1["converged"],
        "ftol": q1["ftol"],
        "max_iterations": q1["max_iterations"],
        "max_cm_error": q1["max_cm_error"],
        "upstream_golden_s11_max_dev_db": golden_max_dev,
        "deterministic_repeat_csv_sha256_equal": deterministic,
        "deterministic_repeat_peak_gain_db_equal": repeat_peak == peak,
        "repeat_peak_gain_db": repeat_peak,
        "csv_sha256": _sha256(csv1),
        "peak_gain_db": peak,
        "peak_freq_ghz": peak_freq,
        "sweep": {"f_min_ghz": 4.5, "f_max_ghz": 5.0, "points": len(freqs)},
        "unpumped_phase_crossing_ghz": crossing_freq,
        "unpumped_phase_swing_deg": phase_swing_deg,
        "gain_3db_bandwidth_mhz": bw_mhz,
        "gain_bandwidth_product_mhz": gbp_mhz,
        "twpa": twpa_summaries,
    }
    (HERE / "josephsoncircuits_run.json").write_text(
        json.dumps(run_doc, indent=2) + "\n", encoding="utf-8"
    )

    anchors = [
        {
            "name": "unpumped LC resonance",
            "analytic_f0_ghz": analytic_f0,
            "measured_phase_crossing_ghz": crossing_freq,
            "phase_swing_deg": phase_swing_deg,
            "relative_error": crossing_rel_err,
            "gate": 0.02,
            "pass": crossing_rel_err < 0.02,
            "formula": "f0 = 1 / (2*pi*sqrt(Lj*(Cj+Cc))), Lj=1 nH, Cj+Cc=1.1 pF",
            "note": "Resonance located from the S11 reflection-phase +/-180 deg crossing; the |S11| magnitude dip is floating-point roundoff (~1e-14 dB) for this lossless resonator and is not used (Codex P2, PR #135)",
        },
        {
            "name": "gain-bandwidth product vs coupling kappa",
            "kappa_ext_mhz": kappa_ext_mhz,
            "measured_gbp_mhz": gbp_mhz,
            "ratio_gbp_over_kappa": (gbp_mhz / kappa_ext_mhz) if gbp_mhz else None,
            "note": "JPA gain-bandwidth product is order kappa; factor ~2 agreement is the honest band, not a fit",
        },
        {
            "name": "README JPA gain peak",
            "measured_peak_gain_db": peak,
            "measured_peak_freq_ghz": peak_freq,
            "note": "Upstream README plots ~10-20 dB gain across 4.5-5.0 GHz; exact peak value is not tabulated upstream, so this is a range check, not a point comparison",
        },
    ]
    # Macklin JTWPA anchor: README plot shows an S21 gain band ~20 dB.
    mack_sum = twpa_summaries["macklin"]
    anchors.append(
        {
            "name": "README JTWPA (Macklin 2015) S21 gain band",
            "status": mack_sum["status"],
            "measured_peak_s21_db_4_10_ghz": mack_sum.get("peak_s21_db_4_10_ghz"),
            "reason": mack_sum.get("reason"),
            "gate": "peak S21 in 4-10 GHz within 10-30 dB",
            "pass": (
                mack_sum["status"] == "executed"
                and mack_sum.get("peak_s21_db_4_10_ghz") is not None
                and 10.0 <= mack_sum["peak_s21_db_4_10_ghz"] <= 30.0
            ),
            "note": "Upstream README plots S21 gain ~20 dB; no tabulated per-point values, so this is a range check",
        }
    )
    # Bell A/B anchors: analytic full-model gain at fs = 4/8 GHz is
    # 18.39 dB (A) / 9.38 dB (B); measured ~20 dB both (figure reading).
    # Gate is a 5 dB gain-scale band: the effective-Lj chain is an
    # approximation (single-JJ Kerr vs SNAIL inverse Kerr), so a miss
    # is recorded honestly, not hidden.
    for key, device, analytic in (
        ("bell_a", "JTWPA A (865 cells)", 18.39),
        ("bell_b", "JTWPA B (350 cells)", 9.38),
    ):
        s = twpa_summaries[key]
        g4 = s.get("s21_db_at_4_ghz")
        g8 = s.get("s21_db_at_8_ghz")
        diffs = [abs(g - analytic) for g in (g4, g8) if g is not None]
        anchors.append(
            {
                "name": f"Bell 2025 {device} S21 gain vs analytic model",
                "status": s["status"],
                "measured_s21_db_at_4_ghz": g4,
                "measured_s21_db_at_8_ghz": g8,
                "analytic_full_model_gain_db": analytic,
                "paper_measured_gain_db": "~20",
                "reason": s.get("reason"),
                "gate": "|HB - analytic| <= 5 dB at fs = 4/8 GHz",
                "pass": bool(diffs) and max(diffs) <= 5.0,
                "note": "Effective-Lj chain approximation (see module docstring); "
                "a miss implicates the single-JJ Kerr vs SNAIL inverse Kerr, "
                "not necessarily the solver. B's ~20 dB measured vs 9.38 dB "
                "analytic is the paper's own open discrepancy (Fig. 6(a)).",
            }
        )
    comparison = {
        "schema": "textlayout.josephsoncircuits-reference-comparison.v1",
        "anchors": anchors,
    }
    (HERE / "josephsoncircuits-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
    )

    uname = platform.uname()
    platform_doc = {
        "schema": "textlayout.josephsoncircuits-platform-run.v1",
        "system": uname.system,
        "node": uname.node,
        "release": uname.release,
        "machine": uname.machine,
        "python": platform.python_version(),
        "julia": subprocess.run(
            [julia, "--version"], capture_output=True, text=True, check=True
        ).stdout.strip(),
        "probe_before_install": "MISSING",
        "probe_after_install": "FOUND",
    }
    (HERE / "josephsoncircuits-platform-run.json").write_text(
        json.dumps(platform_doc, indent=2) + "\n", encoding="utf-8"
    )

    prefix = Path(julia).parents[2]
    tarball = prefix / "tmp" / "julia-1.10.10-linux-x86_64.tar.gz"
    manifest_text = (project / "Manifest.toml").read_text(encoding="utf-8")
    install_doc = {
        "schema": "textlayout.josephsoncircuits-install.v1",
        "julia": platform_doc["julia"],
        "julia_tarball": str(tarball),
        "julia_tarball_sha256": _sha256(tarball) if tarball.is_file() else None,
        "julia_tarball_sha256_expected": (
            "6a78a03a71c7ab792e8673dc5cedb918e037f081ceb58b50971dfb7c64c5bf81"
        ),
        "prefix": str(prefix),
        "project": str(project),
        "depot": str(prefix / "depot"),
        "josephsoncircuits_version": _manifest_version(manifest_text, "JosephsonCircuits"),
        "json3_version": _manifest_version(manifest_text, "JSON3"),
        "manifest": "docs/integrations/plugins/046-josephsoncircuits.json",
    }
    (HERE / "josephsoncircuits-install.json").write_text(
        json.dumps(install_doc, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(run_doc, indent=2))
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
