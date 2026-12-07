"""Bell 2025 JTWPA WRspice deck generator + transient gain extraction.

Reproduces the Phase B WRspice attempt in
``examples/theory/twpa-bell2025-jtwpa-a/`` (see README.md there).
This is an *approximate* deck, not Bell's Fig. B.1: each cell is one
asymmetric-SQUID loop (1 small JJ + 2 large JJs in series) in series
along the line, with Cgnd to ground at each node; Bell's unit cell
contains *two* coupled SQUIDs sharing the large-junction backbone
(Fig. 1(b)), and the loop inductance Lc, mutual M, flux current and
pump-current calibration are not tabulated in the paper, so Lc = Lf =
20 pH, K = 0.9 and I_flux = 0.475*Phi0/M are stated assumptions here.

Usage (WRspice 4.3.24 on PATH or TEXTLAYOUT_WRSPICE):

    python wrspice_deck.py 50 40 on      # 50 cells, 40 ns, pump -78 dBm
    python wrspice_deck.py 50 40 pump_off
    python wrspice_deck.py 50 40 lowpump  # pump -110 dBm, linear reference

The script prints the signal/pump node-voltage ratios and the pump
phase shift (out minus in) over the last 10 ns, FFT-extracted at 4 and
6 GHz. It does NOT claim those ratios are S21: see README.md for why
the node-voltage ratio is a standing-wave artefact for short lines.
"""

from __future__ import annotations

import math
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

PHI0 = 2.067833848e-15

# Bell 2025 fitted parameters (Table 1): r=6.2, I0=1.25 uA, C0=45 fF,
# Cgnd=115 fF, a=10 um, flux 0.475 Phi0, pump 6 GHz at -78 dBm (A).
R = 6.2
I0 = 1.25e-6
C0 = 45e-15
CGND = 115e-15
FLUX = 0.475
FP_GHZ = 6.0
FS_GHZ = 4.0
# Assumed, not in the paper: loop / bias-line inductance and coupling.
LC = 20e-12
LF = 20e-12
KCOUP = 0.9
TANDELTA = 0.0027
RGND = 1.0 / (2 * math.pi * FP_GHZ * 1e9 * CGND * TANDELTA)
VP_PK = math.sqrt(2 * 10 ** (-78 / 10) * 1e-3 * 50)  # -78 dBm into 50 ohm
VS_PK = math.sqrt(2 * 10 ** (-110 / 10) * 1e-3 * 50)  # signal -110 dBm


def find_wrspice() -> str | None:
    import os
    import shutil

    for candidate in (
        os.environ.get("TEXTLAYOUT_WRSPICE"),
        shutil.which("wrspice"),
        shutil.which("wrspice64"),
        str(Path.home() / ".cache/textlayout-wrspice/xictools/bin/wrspice"),
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def build_deck(path: Path, n_cells: int, tstop_ns: float, pump_dbm: float | None,
               dt_ps: float = 1.0) -> float:
    """Write the deck; return the flux-bias current in A."""
    m = KCOUP * math.sqrt(LC * LF)
    iflux = FLUX * PHI0 / m
    vp = math.sqrt(2 * 10 ** (pump_dbm / 10) * 1e-3 * 50) if pump_dbm is not None else 0.0
    lines = [
        "* Bell 2025 JTWPA WRspice transient deck (Phase B experiment)",
        "* N-cell coupled asymmetric-SQUID chain, fitted params r=6.2,",
        "* I0=1.25uA, C0=45fF, Cgnd=115fF, flux=0.475 Phi0 via mutual M",
        "* to a per-cell bias-line inductor. Lc/Lf/K assumed (not in paper).",
        ".model JSMALL jj(level=1 rtype=0) icrit=1.25e-6 cap=45e-15 rn=1.0e5",
        f".model JLARGE jj(level=1 rtype=0) icrit={R * I0:.6e} cap={R * C0:.6e} rn=1.0e5",
        f"VPUMP P1 0 SIN(0 {vp:.6e} {FP_GHZ * 1e9:.6e} 0 0)",
        f"VSIG P2 P1 SIN(0 {VS_PK:.6e} {FS_GHZ * 1e9:.6e} 0 0)",
        "RSRC P2 N0 50",
        "CGIN N0 0 115e-15",
        "RGIN N0 0 8.5e4",
    ]
    for i in range(n_cells):
        a, b = f"N{i}", f"N{i + 1}"
        lines.append(f"BS{i} {a} MS{i} PH{i}S JSMALL")
        lines.append(f"LC{i} MS{i} {b} {LC:.6e}")
        lines.append(f"BL{i}A {a} ML{i} PH{i}A JLARGE")
        lines.append(f"BL{i}B ML{i} {b} PH{i}B JLARGE")
        lines.append(f"CG{i} {b} 0 {CGND:.6e}")
        lines.append(f"RG{i} {b} 0 {RGND:.6e}")
        lines.append(f"LF{i} FB{i} FB{i + 1} {LF:.6e}")
        lines.append(f"K{i} LC{i} LF{i} {KCOUP}")
    lines += [
        f"RLOAD N{n_cells} 0 50",
        f"IFLUX 0 FB0 DC {iflux:.6e}",
        f"VFB FB{n_cells} 0 DC 0",
        f".tran {dt_ps * 1e-12:.6e} {tstop_ns * 1e-9:.6e} 0 {dt_ps * 1e-12:.6e} uic",
        ".control",
        "run",
        "set filetype=ascii",
        f"write out.raw v(n0) v(n{n_cells})",
        ".endc",
        ".end",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return iflux


def parse_raw(path: Path) -> dict[str, np.ndarray]:
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    names: list[str] = []
    nvar: int | None = None
    vstart: int | None = None
    in_vars = False
    for idx, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("No. Variables:"):
            nvar = int(line.split(":", 1)[1])
        elif line.startswith("Variables:"):
            in_vars = True
        elif line.startswith("Values:"):
            vstart = idx + 1
            break
        elif in_vars and line:
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit():
                names.append(parts[1])
    if nvar is None or vstart is None:
        raise ValueError("malformed WRspice ASCII rawfile header")
    nums: list[float] = []
    for raw in lines[vstart:]:
        for tok in raw.replace(",", " ").split():
            try:
                nums.append(float(tok))
            except ValueError:
                pass
    stride = nvar + 1
    pts = len(nums) // stride
    cols: list[list[float]] = [[] for _ in range(nvar)]
    for p in range(pts):
        base = p * stride
        for v in range(nvar):
            cols[v].append(nums[base + 1 + v])
    return {"time_s": np.array(cols[0]),
            "signals": dict(zip(names[1:], cols[1:]))}


def fft_bin(w: np.ndarray, t: np.ndarray, f_ghz: float) -> complex:
    dt = t[1] - t[0]
    n = len(w)
    spec = np.fft.rfft(w * np.hanning(n))
    freqs = np.fft.rfftfreq(n, dt)
    idx = int(round(f_ghz * 1e9 / (freqs[1] - freqs[0])))
    return spec[idx] * 2.0 / (n * 0.5)


def main(argv: list[str]) -> int:
    n_cells = int(argv[1]) if len(argv) > 1 else 50
    tstop = float(argv[2]) if len(argv) > 2 else 40.0
    mode = argv[3] if len(argv) > 3 else "on"
    pump_dbm: float | None = {"on": -78.0, "pump_off": None, "lowpump": -110.0}[mode]
    solver = find_wrspice()
    if solver is None:
        print("WRspice executable not found (TEXTLAYOUT_WRSPICE / wrspice on PATH)",
              file=sys.stderr)
        return 2
    work = Path(f"twpa_wr_n{n_cells}_{mode}")
    work.mkdir(parents=True, exist_ok=True)
    deck = work / "jtwpa.cir"
    iflux = build_deck(deck, n_cells, tstop, pump_dbm)
    print(f"deck: {n_cells} cells, mode={mode}, Iflux={iflux * 1e6:.2f} uA")
    t0 = time.time()
    proc = subprocess.run([solver, "-b", deck.name], cwd=work,
                          capture_output=True, text=True, timeout=3600)
    print(f"wrspice rc={proc.returncode} runtime={time.time() - t0:.1f}s")
    (work / "stdout.txt").write_text(proc.stdout)
    (work / "stderr.txt").write_text(proc.stderr)
    if proc.returncode != 0 or "Simulation aborted" in proc.stdout:
        print(proc.stdout[-2000:])
        return 1
    raw = work / "out.raw"
    if not raw.is_file():
        print("no out.raw produced", file=sys.stderr)
        return 1
    data = parse_raw(raw)
    t = data["time_s"]
    mask = t >= (tstop - 10.0) * 1e-9
    tw = t[mask]
    vin = np.array(data["signals"]["v(n0)"])[mask]
    vout = np.array(data["signals"][f"v(n{n_cells})"])[mask]
    vin = vin - vin.mean()
    vout = vout - vout.mean()
    for f_ghz in (FS_GHZ, FP_GHZ):
        ain, aout = abs(fft_bin(vin, tw, f_ghz)), abs(fft_bin(vout, tw, f_ghz))
        print(f"{f_ghz} GHz: |Vin|={ain * 1e6:.3f} uV |Vout|={aout * 1e6:.3f} uV "
              f"ratio={20 * math.log10(aout / ain):.2f} dB")
    ph = (np.angle(fft_bin(vout, tw, FP_GHZ)) - np.angle(fft_bin(vin, tw, FP_GHZ))
          + math.pi) % (2 * math.pi) - math.pi
    print(f"pump phase shift (out-in): {ph:.4f} rad")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
