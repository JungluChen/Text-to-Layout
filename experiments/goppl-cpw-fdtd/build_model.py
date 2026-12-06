"""Generate the openEMS model for a Goppl-2008-style lambda/2 CPW resonator.

Design point (Goppl et al., J. Appl. Phys. 104, 113904 (2008), Table 1,
gap-coupling row wg = 10 um): length l = 11.380 mm -> f0 = 5.8491 GHz
(measured). Geometry: centre conductor w = 10 um, gaps s = 6.6 um to lateral
ground planes, on Si (eps = 11.9, same substrate model as the validated 05
resonator; the 550 nm thermal oxide of the paper is NOT modelled -- this is
a documented approximation, and the FDTD eps_eff will be compared with the
paper's fitted eps_eff = 5.05).

Methodology mirrors the validated 05 quarter-wave resonator
(exp/05-h2-pec-drive, run 47269412171): PEC x6 boundaries, H2-style mesh
(min cell 2 um), direct drive at one end, res_ut voltage probe at the far
end (voltage antinode of the lambda/2 mode), endCriteria=1e-200,
TimeStepMethod="1". No ports, no lumped elements, no feed lines: pure
ring-down, exactly like the 05 direct-drive config.
"""
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent
L_UM = 11380.0          # resonator length (um), Goppl Table 1
F0_GHZ = 5.8491         # measured f0 for this length (GHz)
W_HALF = 5.0            # centre conductor half-width (um)
GAP_INNER = 11.6        # ground-plane inner edge: 5 + 6.6 um gap
GND_OUTER = 61.0
X_MIN, X_MAX = -450.0, 450.0
Y_MIN, Y_MAX = -200.0, L_UM + 270.0
Z_MIN, Z_MAX = -200.0, 100.0
NSTEPS = 1_500_000


def fmt(v):
    return f"{v:.6f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def poly(parent, verts):
    pg = ET.SubElement(parent, "Polygon", {"Priority": "10", "Elevation": "0",
                                           "NormDir": "2"})
    for x1, x2 in verts:
        v = ET.SubElement(pg, "Vertex", {"X1": fmt(x1), "X2": fmt(x2)})
    return pg


def box(parent, tag, attrs, p1, p2):
    el = ET.SubElement(parent, tag, attrs)
    pr = ET.SubElement(el, "Primitives")
    b = ET.SubElement(pr, "Box", {"Priority": "999"})
    ET.SubElement(b, "P1", {"X": fmt(p1[0]), "Y": fmt(p1[1]), "Z": fmt(p1[2])})
    ET.SubElement(b, "P2", {"X": fmt(p2[0]), "Y": fmt(p2[1]), "Z": fmt(p2[2])})
    return el


root = ET.Element("openEMS")
fdtd = ET.SubElement(root, "FDTD", {
    "NumberOfTimesteps": str(NSTEPS), "endCriteria": "1e-200",
    "f_max": "9000000000", "TimeStepMethod": "1"})
ET.SubElement(fdtd, "Excitation", {"Type": "0",
                                    "f0": f"{F0_GHZ}e9".replace("e9", "000000000"),
                                    "fc": "3000000000"})
ET.SubElement(fdtd, "BoundaryCond", {"xmin": "PEC", "xmax": "PEC",
                                     "ymin": "PEC", "ymax": "PEC",
                                     "zmin": "PEC", "zmax": "PEC"})
cs = ET.SubElement(root, "ContinuousStructure", {"CoordSystem": "0"})
props = ET.SubElement(cs, "Properties")

# substrate: Si eps=11.9. NOTE: in CSXCAD XML, <Primitives> is a SIBLING
# of <Property> under <Material>, not a child of <Property> (nesting it
# inside <Property> yields "No primitives found in property: substrate!").
mat = ET.SubElement(props, "Material", {"Name": "substrate"})
ET.SubElement(mat, "Property", {"Epsilon": "11.9"})
prims = ET.SubElement(mat, "Primitives")
b = ET.SubElement(prims, "Box", {"Priority": "0"})
ET.SubElement(b, "P1", {"X": fmt(X_MIN), "Y": fmt(Y_MIN), "Z": fmt(Z_MIN)})
ET.SubElement(b, "P2", {"X": fmt(X_MAX), "Y": fmt(L_UM), "Z": "0"})

# metal: centre strip + two ground planes, all at z=0
metal = ET.SubElement(props, "Metal", {"Name": "metal"})
prims = ET.SubElement(metal, "Primitives")
poly(prims, [(-W_HALF, 0.0), (W_HALF, 0.0), (W_HALF, L_UM), (-W_HALF, L_UM)])
poly(prims, [(-GND_OUTER, 0.0), (-GAP_INNER, 0.0), (-GAP_INNER, L_UM),
             (-GND_OUTER, L_UM)])
poly(prims, [(GAP_INNER, 0.0), (GND_OUTER, 0.0), (GND_OUTER, L_UM),
             (GAP_INNER, L_UM)])
# Drive-end transverse bar (X -250..250, Y -14..-4): mirrors the validated
# 05 model, where the excitation sat in the 4 um gap between the strip end
# and this bar. The bar sits OUTSIDE the strip end (Y<0); it must not
# overlap the strip/grounds (Y>=0). The first full run (killed at
# 562,095/1,500,000 steps by a runtime restart) showed the bare-end drive
# couples ~17x weaker than the 05's gap drive (near-end max 3.9e-06 V vs
# 05's 6.75e-05 V at 150k steps) and no sustained ringdown (tail RMS
# ~1e-10 V at both probes, FFT SNR 2.0x, no f0 measurable). The bar is
# floating (no ports): it provides the return plate for the gap field,
# nothing else.
poly(prims, [(-250.0, -14.0), (250.0, -14.0), (250.0, -4.0), (-250.0, -4.0)])

# direct drive at the y=0 end (mirror of 05 res_excite_1: E-field -Y in the
# 4 um gap just past the strip end, at the strip edge x=-5). Box edges must
# coincide with mesh lines; the gap is Y=-4..0 (strip ends at Y=0, bar at
# Y=-14..-4). A box spanning Y=-4..0 needs -4 as a mesh line (added below).
box(props, "Excitation",
    {"Name": "res_excite_1", "Type": "0", "Excite": "-0,-1,-0"},
    (-W_HALF, -4.0, 0.0), (-W_HALF, 0.0, 0.0))
# far-end voltage probe (lambda/2 antinode)
box(props, "ProbeBox", {"Name": "res_ut", "Type": "0", "Weight": "-1"},
    (0.0, L_UM, 0.0), (0.0, L_UM + 4.0, 0.0))
# near-end control probe (same gap as the drive, like 05 res_ut)
box(props, "ProbeBox", {"Name": "res_ut_drive", "Type": "0", "Weight": "-1"},
    (0.0, -4.0, 0.0), (0.0, 0.0, 0.0))

# --- mesh: H2-style, min cell 2 um ---
x_lines = [-450, -430.963344, -411.926688, -392.890032, -373.853376,
           -354.81672, -335.780064, -316.743408, -297.706752, -282.64768,
           -271.8912, -264.208, -258.72, -254.8, -252, -250, -248, -245.2,
           -241.28, -235.792, -228.1088, -217.35232, -202.293248, -184.631592,
           -166.969936, -149.30828, -131.646624, -113.984968, -96.323312,
           -78.661656, -61, -46.08, -31.16, -19.4, -11.6, -5, 5, 11.6, 19.4,
           31.16, 46.08, 61, 78.661656, 96.323312, 113.984968, 131.646624,
           149.30828, 166.969936, 184.631592, 202.293248, 217.35232, 228.1088,
           235.792, 241.28, 245.2, 248, 250, 252, 254.8, 258.72, 264.208,
           271.8912, 282.64768, 297.706752, 316.743408, 335.780064, 354.81672,
           373.853376, 392.890032, 411.926688, 430.963344, 450]

y_lines = [-200, -181.511111111111, -163.022222222222, -144.533333333333,
           -126.044444444444, -107.555555555556, -89.0666666666667,
           -70.5777777777778, -52.0888888888889, -33.6, -14, -12, -10, -8,
           -6, -4, -2, 0, 2, 4, 6, 8, 10, 24, 43.6]
y = 63.5291950413223
while y < L_UM - 60:
    y_lines.append(round(y, 6))
    y += 19.9291950413223
# fine lines near the far end (mirror of the 05 end refinement)
y_lines += [L_UM - 40, L_UM - 20, L_UM - 10, L_UM - 4, L_UM - 2, L_UM,
            L_UM + 2, L_UM + 4, L_UM + 6, L_UM + 10, L_UM + 20, L_UM + 40,
            L_UM + 60, L_UM + 90, L_UM + 130, L_UM + 180, L_UM + 230,
            L_UM + 270]
y_lines = sorted(set(round(v, 6) for v in y_lines))

z_lines = [-200, -180.529536, -161.059072, -141.588608, -122.118144,
           -102.64768, -83.177216, -63.706752, -48.64768, -37.8912, -30.208,
           -24.72, -20.8, -18, -16, -14, -12, -10, -8, -6, -4, -2, 0, 2, 4, 6,
           8, 10, 12, 14, 16, 18, 20.8, 24.72, 30.208, 37.8912, 48.64768,
           63.706752, 81.853376, 100]

grid = ET.SubElement(cs, "RectilinearGrid",
                     {"DeltaUnit": "1e-06", "CoordSystem": "0"})
for tag, lines in (("XLines", x_lines), ("YLines", y_lines),
                   ("ZLines", z_lines)):
    el = ET.SubElement(grid, tag)
    el.text = ",".join(fmt(v) for v in lines)

ET.indent(root, space="  ")
tree = ET.ElementTree(root)
tree.write(OUT / "model-goppl-cpw.xml", encoding="utf-8",
           xml_declaration=True)
nx, ny, nz = len(x_lines), len(y_lines), len(z_lines)
print(f"wrote {OUT / 'model-goppl-cpw.xml'}")
print(f"mesh lines X={nx} Y={ny} Z={nz} -> cells={(nx-1)*(ny-1)*(nz-1):,}")
print(f"min cell 2 um; timesteps={NSTEPS}; f0={F0_GHZ} GHz")
