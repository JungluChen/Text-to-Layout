#!/usr/bin/env python3
"""Independent ATLC #030 verification (stdlib only, no repository code).

Reproduces the pinned ATLC 4.6.1 coax smoke case from the upstream man
page (create_bmp_for_circ_in_circ(1), example 1) with the isolated
install at $HOME/.cache/textlayout-atlc, and writes the evidence pack
for docs/progress/evidence/2026-12-03-091900/:

  coaxial_1.bmp                    upstream generator output (24-bit BMP)
  create_bmp.stderr.txt            generator -v diagnostics (theoretical Zo)
  atlc.stdout.txt / atlc.stderr.txt  solver-owned output (one result line)
  atlc_smoke_input.json            adapter-schema input record
  atlc_run.json                    adapter-schema run record (textlayout.atlc-coax-run.v1)
  atlc-reference-comparison.json   independent re-read + first-principles comparison
  atlc-platform-run.json           platform record (Linux run, repeat runs)
  atlc-install.json                isolated install step record
  atlc-probe.json                  doctor-probe simulation: MISSING -> FOUND

The run record uses exactly the schema
``textlayout.solvers.atlc_adapter.AtlcAdapter`` writes (see the adapter
module); the adapter's ``parse``/``assess_atlc_run`` validate this file
in CI tests. This script is the producer because the worker contract
forbids executing repository code locally; the adapter path itself is
covered by stub-execution tests plus a live test gated on
TEXTLAYOUT_ATLC_LIVE=1.
"""

from __future__ import annotations

import collections
import hashlib
import json
import math
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

EVIDENCE_TS = "2026-12-03-091900"
ATLC_VERSION = "4.6.1"
TARBALL_SHA256 = "0ad8f9bb2a9c59ed452ffd8fdbad85a53d0c3022e69d479caa4ab9c0a6841321"
TARBALL_URL = (
    "https://downloads.sourceforge.net/project/atlc/atlc/atlc-4.6.1/"
    "atlc-4.6.1.tar.bz2"
)
CACHE = Path.home() / ".cache" / "textlayout-atlc"
ATLC_BIN = CACHE / "bin" / "atlc"
GEN_BIN = CACHE / "bin" / "create_bmp_for_circ_in_circ"
OUT = Path(__file__).resolve().parent  # staging dir; files copied to the evidence dir

# Fixed smoke case: upstream man-page example 1.
D_OUTER = 12.0
D_INNER = 3.9
OFFSET = 0.0
ER = 1.0
BITMAP = "coaxial_1.bmp"

# First principles: coaxial Zo = (eta0 / 2*pi) * ln(D/d), eta0 = mu0 * c.
MU0 = 4.0 * math.pi * 1e-7
C_LIGHT = 299792458.0
ETA0 = MU0 * C_LIGHT
EPS0 = 8.8541878128e-12  # CODATA 2018 vacuum permittivity, F/m
EXACT_ZO = ETA0 / (2.0 * math.pi) * math.log(D_OUTER / D_INNER)
EXACT_C_PF_M = 2.0 * math.pi * EPS0 / math.log(D_OUTER / D_INNER) * 1e12
EXACT_L_NH_M = MU0 / (2.0 * math.pi) * math.log(D_OUTER / D_INNER) * 1e9

# Gates (also declared in the adapter module).
GATE_MAX_REL_ZO_ERROR = 0.01
GATE_MAX_REL_CONSISTENCY_ERROR = 0.01
GATE_MAX_REL_THEORY_ERROR = 1e-6
GATE_INNER_DIA_PX = (128.0, 132.0)
GATE_OUTER_DIA_PX = (398.0, 402.0)

ATLC_LINE_RE = re.compile(
    r"^(\S+) 2 Er=\s*([\d.]+) Zo=\s*([\d.]+) Ohms C=\s*([\d.]+) pF/m "
    r"L=\s*([\d.]+) nH/m v=\s*([\d.eE+-]+) m/s v_f=\s*([\d.]+) VERSION=\s*(\S+)$"
)
THEORY_RE = re.compile(r"Zo is theoretically ([\d.]+) Ohms")
VERSION_RE = re.compile(r"atlc (\d+\.\d+\.\d+)")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def read_bmp_geometry(path: Path) -> dict:
    """Independent stdlib readback of a 24-bit BMP: header + colour census."""
    data = path.read_bytes()
    if data[:2] != b"BM":
        raise ValueError("not a BMP file")
    size, = struct.unpack_from("<I", data, 2)
    off, = struct.unpack_from("<I", data, 10)
    header, = struct.unpack_from("<I", data, 14)
    width, height = struct.unpack_from("<ii", data, 18)
    planes, bpp = struct.unpack_from("<HH", data, 26)
    row = ((width * 3 + 3) // 4) * 4
    counts: collections.Counter = collections.Counter()
    for y in range(height):
        base = off + y * row
        for x in range(width):
            b, g, r = data[base + 3 * x: base + 3 * x + 3]
            counts[(r, g, b)] += 1
    red = counts[(255, 0, 0)]
    green = counts[(0, 255, 0)]
    white = counts[(255, 255, 255)]
    inner_dia = 2.0 * math.sqrt(red / math.pi)
    outer_dia = 2.0 * math.sqrt((red + white) / math.pi)
    return {
        "file_size_bytes": size,
        "data_offset": off,
        "header_size": header,
        "width_px": width,
        "height_px": height,
        "planes": planes,
        "bits_per_pixel": bpp,
        "distinct_colours": len(counts),
        "colours": {
            f"#{r:02X}{g:02X}{b:02X}": n for (r, g, b), n in counts.most_common()
        },
        "red_live_px": red,
        "green_ground_px": green,
        "white_vacuum_px": white,
        "inner_diameter_px": inner_dia,
        "outer_diameter_px": outer_dia,
        "inner_diameter_units": inner_dia * 0.03,
        "outer_diameter_units": outer_dia * 0.03,
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def probe_search(env_home: Path, env_path: str, env_var: str | None) -> dict:
    """Replicate inventory._locate_executable search order (stdlib only).

    Order: TEXTLAYOUT_ATLC env var, PATH, then cache roots
    $HOME/.cache/textlayout-* with the glob patterns name, */name,
    */bin/name, */*/name. Never executes anything.
    """
    if env_var:
        candidate = Path(env_var).expanduser()
        if candidate.is_file():
            return {"status": "FOUND", "path": str(candidate), "via": "TEXTLAYOUT_ATLC"}
        resolved = shutil.which(env_var, path=env_path)
        if resolved:
            return {"status": "FOUND", "path": resolved, "via": "TEXTLAYOUT_ATLC"}
        return {"status": "BROKEN", "path": None,
                "detail": f"TEXTLAYOUT_ATLC={env_var!r} does not resolve"}
    for name in ("atlc",):
        resolved = shutil.which(name, path=env_path)
        if resolved:
            return {"status": "FOUND", "path": resolved, "via": "PATH"}
    cache_home = env_home / ".cache"
    roots = sorted(p for p in cache_home.glob("textlayout-*") if p.is_dir()) \
        if cache_home.is_dir() else []
    for root in roots:
        for pattern in ("atlc", "*/atlc", "*/bin/atlc", "*/*/atlc"):
            for candidate in sorted(root.glob(pattern)):
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return {"status": "FOUND", "path": str(candidate),
                            "via": f"cache root {root}"}
    return {"status": "MISSING", "path": None,
            "detail": "not located on PATH, .tools, or $HOME/.cache/textlayout-*"}


def main() -> int:
    work = OUT / "work"
    work.mkdir(parents=True, exist_ok=True)

    # --- install record (already installed; re-verify every pinned fact) ---
    tarball = CACHE / "tmp" / "atlc-4.6.1.tar.bz2"
    install = {
        "schema": "textlayout.atlc-install.v1",
        "atlc_version": ATLC_VERSION,
        "source": "https://sourceforge.net/projects/atlc/",
        "tarball_url": TARBALL_URL,
        "tarball_sha256": sha256(tarball),
        "tarball_sha256_expected": TARBALL_SHA256,
        "tarball_sha256_match": sha256(tarball) == TARBALL_SHA256,
        "tarball_bytes": tarball.stat().st_size,
        "license": "GPL-2.0-or-later",
        "license_evidence": "tarball COPYING is the GPLv2 text; "
            "src/print_copyright.c states 'either version 2 of the License, "
            "or (at your option) any later version'",
        "prefix": str(CACHE),
        "configure": "./configure --prefix=$HOME/.cache/textlayout-atlc "
            "(CFLAGS='-g -O2 -fcommon')",
        "build_note": "Upstream 4.6.1 predates the gcc >= 10 -fno-common "
            "default: the tentative definition of 'oddity' in atlc.c and "
            "swap_conductor_voltages.c fails to link without -fcommon. "
            "No upstream source was patched; -fcommon only restores the "
            "pre-gcc-10 common-symbol behaviour. First build without it "
            "failed at the atlc link step (multiple definition of 'oddity').",
        "atlc_binary": str(ATLC_BIN),
        "atlc_binary_sha256": sha256(ATLC_BIN),
        "atlc_binary_bytes": ATLC_BIN.stat().st_size,
        "generator_binary": str(GEN_BIN),
        "generator_binary_sha256": sha256(GEN_BIN),
        "generator_binary_bytes": GEN_BIN.stat().st_size,
        "isolation": "$HOME/.cache/textlayout-atlc/{bin,share,tmp,work}; "
            "no system paths modified; no global install; base install unchanged",
        "toolchain": {
            "os": "Ubuntu 24.04.5 LTS",
            "kernel": platform.uname().release,
            "arch": platform.machine(),
            "gcc": subprocess.run(["gcc", "--version"], capture_output=True,
                                  text=True, check=True).stdout.splitlines()[0],
            "python": sys.version.split()[0],
        },
    }
    (OUT / "atlc-install.json").write_text(json.dumps(install, indent=2) + "\n")

    # --- version probe: bare `atlc` prints "atlc 4.6.1: options are:" on stderr ---
    proc = subprocess.run([str(ATLC_BIN)], capture_output=True, text=True, timeout=60)
    version_match = VERSION_RE.search(proc.stderr)
    version = version_match.group(1) if version_match else None

    # --- doctor-probe simulation: MISSING (clean synthetic env) -> FOUND ---
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        empty_home = Path(tmp) / "home"
        empty_home.mkdir()
        missing = probe_search(empty_home, str(Path(tmp)), None)
        missing["note"] = ("synthetic clean environment: empty HOME/.cache, "
                           "empty PATH dir, TEXTLAYOUT_ATLC unset")
    found = probe_search(Path.home(), os.environ.get("PATH", ""), None)
    probe = {
        "schema": "textlayout.atlc-probe.v1",
        "target_id": 30,
        "probe": {"executables": ["atlc"], "env_var": "TEXTLAYOUT_ATLC",
                  "kind": "executable"},
        "before_install": missing,
        "after_install": found,
        "version_probe": {
            "command": "atlc (no arguments)",
            "return_code": proc.returncode,
            "stderr_first_line": proc.stderr.splitlines()[0] if proc.stderr else "",
            "version": version,
            "version_matches_pin": version == ATLC_VERSION,
        },
    }
    (OUT / "atlc-probe.json").write_text(json.dumps(probe, indent=2) + "\n")
    assert missing["status"] == "MISSING", missing
    assert found["status"] == "FOUND", found
    assert version == ATLC_VERSION, version

    # --- smoke run: upstream man-page example 1, verbatim ---
    gen_started = time.perf_counter()
    gen = subprocess.run(
        [str(GEN_BIN), "-v", "12", "3.9", "0", "1.0", BITMAP],
        cwd=work, capture_output=True, text=True, timeout=300)
    gen_runtime = time.perf_counter() - gen_started
    assert gen.returncode == 0, gen.stderr
    (OUT / "create_bmp.stderr.txt").write_text(gen.stderr)
    theory_match = THEORY_RE.search(gen.stdout)
    assert theory_match, "generator stdout has no theoretical Zo"
    theory_zo = float(theory_match.group(1))

    bitmap_path = work / BITMAP
    geometry = read_bmp_geometry(bitmap_path)
    (OUT / "coaxial_1.bmp").write_bytes(bitmap_path.read_bytes())

    run_started = time.perf_counter()
    run = subprocess.run(
        [str(ATLC_BIN), "-s", "-S", BITMAP],
        cwd=work, capture_output=True, text=True, timeout=600)
    run_runtime = time.perf_counter() - run_started
    assert run.returncode == 0, run.stderr
    (OUT / "atlc.stdout.txt").write_text(run.stdout)
    (OUT / "atlc.stderr.txt").write_text(
        run.stderr if run.stderr else
        "[textlayout] solver emitted no stderr output.\n")
    line = run.stdout.strip().splitlines()
    assert len(line) == 1, run.stdout
    match = ATLC_LINE_RE.match(line[0])
    assert match, f"unparsable atlc output line: {line[0]!r}"
    (_, er_s, zo_s, c_s, l_s, v_s, vf_s, ver_s) = match.groups()
    zo, cap_pf, ind_nh, vel, vf = (float(zo_s), float(c_s), float(l_s),
                                   float(v_s), float(vf_s))
    assert ver_s == ATLC_VERSION, ver_s
    assert float(er_s) == 1.0, er_s

    # --- comparisons ---
    rel_zo = rel_err(zo, EXACT_ZO)
    sqrt_lc = math.sqrt(ind_nh * 1e-9 / (cap_pf * 1e-12))
    rel_sqrt_lc = rel_err(sqrt_lc, zo)
    rel_v = rel_err(vel, C_LIGHT)
    rel_c = rel_err(cap_pf, EXACT_C_PF_M)
    rel_l = rel_err(ind_nh, EXACT_L_NH_M)
    rel_theory = rel_err(theory_zo, EXACT_ZO)
    gates = {
        "zo_within_1pct_of_exact": rel_zo <= GATE_MAX_REL_ZO_ERROR,
        "sqrt_lc_within_1pct_of_zo": rel_sqrt_lc <= GATE_MAX_REL_CONSISTENCY_ERROR,
        "v_within_1pct_of_c": rel_v <= GATE_MAX_REL_CONSISTENCY_ERROR,
        "c_within_1pct_of_analytic": rel_c <= GATE_MAX_REL_CONSISTENCY_ERROR,
        "l_within_1pct_of_analytic": rel_l <= GATE_MAX_REL_CONSISTENCY_ERROR,
        "generator_theory_within_1e-6_of_exact": rel_theory <= GATE_MAX_REL_THEORY_ERROR,
        "inner_diameter_px_in_gate": GATE_INNER_DIA_PX[0] <= geometry["inner_diameter_px"] <= GATE_INNER_DIA_PX[1],
        "outer_diameter_px_in_gate": GATE_OUTER_DIA_PX[0] <= geometry["outer_diameter_px"] <= GATE_OUTER_DIA_PX[1],
        "bitmap_is_410x410_24bit_3colour": (
            geometry["width_px"] == 410 and geometry["height_px"] == 410
            and geometry["bits_per_pixel"] == 24 and geometry["distinct_colours"] == 3),
        "version_is_4_6_1": ver_s == ATLC_VERSION,
        "return_code_is_0": run.returncode == 0,
    }
    all_pass = all(gates.values())

    # --- adapter-schema input + run records ---
    smoke_input = {
        # No "schema" key: this file must parse as AtlcInput and match
        # the adapter's prepare() serialization byte for byte.
        "atlc_version": ATLC_VERSION,
        "tarball_sha256": TARBALL_SHA256,
        "input_file": BITMAP,
        "outer_diameter": D_OUTER,
        "inner_diameter": D_INNER,
        "offset": OFFSET,
        "er": ER,
        "bitmapsize": 4,
        "exact_zo_ohm": EXACT_ZO,
        "exact_c_pf_per_m": EXACT_C_PF_M,
        "exact_l_nh_per_m": EXACT_L_NH_M,
        "generator_command": "create_bmp_for_circ_in_circ -v 12 3.9 0 1.0 coaxial_1.bmp",
        "atlc_command": "atlc -s -S coaxial_1.bmp",
    }
    (OUT / "atlc_smoke_input.json").write_text(
        json.dumps(smoke_input, indent=2) + "\n")

    run_record = {
        "schema": "textlayout.atlc-coax-run.v1",
        "engine": ("atlc -s -S coaxial_1.bmp (coaxial line, D = 12, d = 3.9, "
                   "offset 0, Er = 1.0; bitmap from create_bmp_for_circ_in_circ "
                   "-v 12 3.9 0 1.0 coaxial_1.bmp)"),
        "producer": ("independent stdlib verification script "
                     "atlc-verify.py (no repository code); the adapter's "
                     "parse/assess_atlc_run validate this exact schema in CI"),
        "atlc_version": ATLC_VERSION,
        "tarball_sha256": TARBALL_SHA256,
        "atlc": str(ATLC_BIN),
        "atlc_sha256": sha256(ATLC_BIN),
        "generator_binary": str(GEN_BIN),
        "generator_binary_sha256": sha256(GEN_BIN),
        "truth": {
            "outer_diameter": D_OUTER,
            "inner_diameter": D_INNER,
            "offset": OFFSET,
            "er": ER,
            "exact_zo_ohm": EXACT_ZO,
            "exact_c_pf_per_m": EXACT_C_PF_M,
            "exact_l_nh_per_m": EXACT_L_NH_M,
            "eta0_ohm": ETA0,
            "c_light_m_per_s": C_LIGHT,
            "man_page_documented_atlc_zo_ohm": 67.3667,
            "man_page_documented_exact_zo_ohm": 67.4358,
        },
        "solver_options": {
            "generator_command": "create_bmp_for_circ_in_circ -v 12 3.9 0 1.0 coaxial_1.bmp",
            "atlc_command": "atlc -s -S coaxial_1.bmp",
            "source": ("create_bmp_for_circ_in_circ(1) man page, example 1 "
                       "(Debian unstable manpages): D = 12, d = 3.9, offset 0, "
                       "Er = 1.0; atlc reports 67.3667 Ohms there, exact 67.4358 Ohms"),
            "timeout_seconds": 600,
        },
        "bitmap": geometry,
        "generator": {
            "return_code": gen.returncode,
            "runtime_seconds": gen_runtime,
            "theoretical_zo_ohm": theory_zo,
            "stdout": gen.stdout,
        },
        "atlc_output_line": line[0],
        "results": {
            "er": float(er_s),
            "zo_ohm": zo,
            "c_pf_per_m": cap_pf,
            "l_nh_per_m": ind_nh,
            "v_m_per_s": vel,
            "v_f": vf,
            "version": ver_s,
            "sqrt_l_over_c_ohm": sqrt_lc,
            "rel_zo_error": rel_zo,
            "rel_sqrt_lc_error": rel_sqrt_lc,
            "rel_v_error": rel_v,
            "rel_c_error": rel_c,
            "rel_l_error": rel_l,
            "rel_theory_error": rel_theory,
            "return_code": run.returncode,
            "solver_success": run.returncode == 0,
            "runtime_seconds": run_runtime,
        },
        "gates": {
            "max_rel_zo_error": GATE_MAX_REL_ZO_ERROR,
            "max_rel_consistency_error": GATE_MAX_REL_CONSISTENCY_ERROR,
            "max_rel_theory_error": GATE_MAX_REL_THEORY_ERROR,
            "inner_diameter_px": list(GATE_INNER_DIA_PX),
            "outer_diameter_px": list(GATE_OUTER_DIA_PX),
        },
        "gate_results": gates,
        "all_gates_pass": all_pass,
        "input_file_hashes": {
            BITMAP: geometry["sha256"],
            "atlc_smoke_input.json": sha256(OUT / "atlc_smoke_input.json"),
        },
        "output_file_hashes": {
            "atlc.stdout.txt": sha256(OUT / "atlc.stdout.txt"),
        },
    }
    (OUT / "atlc_run.json").write_text(json.dumps(run_record, indent=2) + "\n")

    # --- repeat determinism: two more atlc runs, stdout must be identical ---
    repeats = []
    for _ in range(2):
        started = time.perf_counter()
        again = subprocess.run([str(ATLC_BIN), "-s", "-S", BITMAP], cwd=work,
                               capture_output=True, text=True, timeout=600)
        repeats.append({
            "return_code": again.returncode,
            "stdout_sha256": hashlib.sha256(again.stdout.encode()).hexdigest(),
            "stdout_identical_to_primary": again.stdout == run.stdout,
            "runtime_seconds": time.perf_counter() - started,
        })
    assert all(r["stdout_identical_to_primary"] for r in repeats)

    comparison = {
        "schema": "textlayout.atlc-reference-comparison.v1",
        "method": ("independent stdlib-only re-read of the retained "
                   "atlc.stdout.txt, atlc_run.json (which carries the "
                   "generator stdout line with its theoretical Zo) and "
                   "coaxial_1.bmp; exact values recomputed from first "
                   "principles; no repository code was executed"),
        "stdout_line": line[0],
        "parsed": {"er": float(er_s), "zo_ohm": zo, "c_pf_per_m": cap_pf,
                   "l_nh_per_m": ind_nh, "v_m_per_s": vel, "v_f": vf,
                   "version": ver_s},
        "exact": {"zo_ohm": EXACT_ZO, "c_pf_per_m": EXACT_C_PF_M,
                  "l_nh_per_m": EXACT_L_NH_M,
                  "formula_zo": "(mu0*c/(2*pi))*ln(D/d), mu0 = 4*pi*1e-7, c = 299792458",
                  "formula_c": "2*pi*eps0/ln(D/d), eps0 = 8.8541878128e-12 (CODATA 2018)",
                  "formula_l": "(mu0/(2*pi))*ln(D/d)"},
        "generator_theoretical_zo_ohm": theory_zo,
        "relative_errors": {
            "zo_vs_exact": rel_zo,
            "sqrt_l_over_c_vs_zo": rel_sqrt_lc,
            "v_vs_c": rel_v,
            "c_vs_analytic": rel_c,
            "l_vs_analytic": rel_l,
            "generator_theory_vs_exact": rel_theory,
        },
        "gates": run_record["gates"],
        "gate_results": gates,
        "all_gates_pass": all_pass,
        "bitmap_geometry": geometry,
        "man_page_cross_check": {
            "documented_atlc_zo_ohm": 67.3667,
            "documented_exact_zo_ohm": 67.4358,
            "this_run_zo_ohm": zo,
            "rel_diff_this_run_vs_documented_atlc": rel_err(zo, 67.3667),
            "rel_diff_documented_exact_vs_first_principles_exact": rel_err(67.4358, EXACT_ZO),
            "note": ("the man page's documented exact value 67.4358 is "
                     "60*ln(D/d), the textbook approximation eta0/(2*pi) ~= 60; "
                     "the first-principles exact value uses eta0 = mu0*c = "
                     "376.73031346177066 ohm, hence 67.389153. The man page's "
                     "documented atlc value 67.3667 is from an older atlc "
                     "release; the 4.6.1 value 67.390 differs by 0.035% and is "
                     "compared here for information only, not gated."),
        },
        "repeat_runs": repeats,
        "repeat_stdout_identical": True,
    }
    (OUT / "atlc-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n")

    platform_record = {
        "schema": "textlayout.atlc-platform-run.v1",
        "platform": {
            "os": "Linux",
            "distro": "Ubuntu 24.04.5 LTS",
            "kernel": platform.uname().release,
            "arch": platform.machine(),
            "python": sys.version.split()[0],
            "gcc": install["toolchain"]["gcc"],
            "cpus": os.cpu_count(),
        },
        "tool": {"atlc_version": ATLC_VERSION, "atlc": str(ATLC_BIN),
                 "atlc_sha256": sha256(ATLC_BIN),
                 "install_prefix": str(CACHE)},
        "run": {"return_code": run.returncode,
                "runtime_seconds": run_runtime,
                "generator_runtime_seconds": gen_runtime,
                "zo_ohm": zo, "exact_zo_ohm": EXACT_ZO,
                "rel_zo_error": rel_zo, "all_gates_pass": all_pass},
        "repeat_runs": repeats,
        "platforms_not_run": ["macOS", "Windows"],
        "note": ("only Linux was run on this machine; macOS and Windows are "
                 "in remaining_scope and are not claimed"),
    }
    (OUT / "atlc-platform-run.json").write_text(
        json.dumps(platform_record, indent=2) + "\n")

    # Copy this script itself into the evidence set for reproducibility
    # (no-op when already running from the evidence directory).
    if Path(__file__).resolve() != (OUT / "atlc-verify.py").resolve():
        shutil.copyfile(Path(__file__), OUT / "atlc-verify.py")
    print(f"all_gates_pass={all_pass}")
    print(f"zo={zo} exact={EXACT_ZO} rel_zo_error={rel_zo:.3e}")
    print(f"theory={theory_zo} rel_theory_error={rel_theory:.3e}")
    print(f"inner_dia={geometry['inner_diameter_px']:.2f} "
          f"outer_dia={geometry['outer_diameter_px']:.2f}")
    print(f"repeat stdout identical: {all(r['stdout_identical_to_primary'] for r in repeats)}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
