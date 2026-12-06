# Commercial-format interchange

Text-to-Layout exchanges planar geometry and S-parameters with commercial
EDA tools through two documented, tested formats. GDSII remains the foundry
layout format; DXF and Touchstone are interchange formats, not evidence of
fabrication readiness or solver execution.

## DXF geometry

Supported subset:

- Export: closed straight-segment `LWPOLYLINE` polygons, one DXF layer per
  Geometry IR layer, ASCII DXF R2000 subset, `$INSUNITS = 13`
  (micrometres), exact `repr` coordinates.
- Import: closed `LWPOLYLINE` and legacy `POLYLINE`/`VERTEX` polygons.
  Declared DXF units are converted to micrometres. A unitless file uses the
  caller's `--assume-unit` value (default `um`) and records the source unit
  in geometry metadata.
- Rejected honestly: open polylines, arc bulges, vertex widths, splines,
  blocks, text, circles and every other entity type. Unsupported content is
  an error, never silently dropped or approximated.

This is the polygon subset read by HFSS, CST, COMSOL, ADS and AutoCAD for
planar layout exchange. Ports, stackup, materials and 3-D extrusion are not
carried by this DXF subset.

```bash
textlayout interchange export-dxf examples/benchmarks/02_cpw_50ohm/layout.json \
  --out out/02_cpw_50ohm.dxf
textlayout interchange import-dxf out/02_cpw_50ohm.dxf \
  --out out/02_cpw_50ohm.geometry.json
```

DSL specs may also request `"dxf": true` in `outputs`; the generate workflow
exports it only after verification passes, like every other geometry format.

## Touchstone S-parameters

Supported subset:

- `.s1p` and `.s2p` Touchstone 1.x, full S-parameter matrix preserved
  (2-port order S11, S21, S12, S22).
- Frequency units Hz/kHz/MHz/GHz, RI/MA/DB data formats, reference
  impedance, comments and multi-line rows.
- RI write/read round trip is exact (`repr` floats). MA/DB round-trip to
  floating-point precision; DB cannot represent an exact zero magnitude and
  raises instead of inventing a floor.
- Rejected honestly: Touchstone 2.x keyword files, non-S parameter types,
  incomplete rows and noise-parameter rows. Use the optional scikit-rf
  (`rf` extra) route for those.

```bash
textlayout interchange convert-touchstone device.s2p \
  --out device-ma.s2p --format MA --unit GHz
```

## Not supported

STEP/IGES (3-D CAD solids), Gerber and ODB++ (PCB fabrication) are not
implemented. The Geometry IR is a 2-D polygon model without solid/stackup
semantics, so writing STEP/IGES would require an explicit extrusion and
material model first; Gerber/ODB++ target PCB manufacturing data that this
superconducting-layout flow does not produce. No support is claimed for
them. The path, if needed, is: add a typed stackup/extrusion model, then a
STEP writer behind the same round-trip test discipline used here.
