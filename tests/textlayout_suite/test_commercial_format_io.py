"""Commercial-format interchange tests: DXF geometry + Touchstone S-parameters."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from textlayout import build_default_workflow
from textlayout.cli import main
from textlayout.exporters import DxfExporter
from textlayout.generators import CPWGenerator
from textlayout.interchange import (
    TouchstoneNetwork,
    parse_dxf,
    parse_touchstone,
    read_dxf,
    read_touchstone,
    render_dxf,
    render_touchstone,
    write_touchstone,
)
from textlayout.knowledge import GENERIC_2METAL
from textlayout.models import Geometry, Polygon
from textlayout.schemas.dsl import CPWSpec, LayoutSpec

ROOT = Path(__file__).resolve().parents[2]


def _cpw_geometry() -> Geometry:
    params = CPWSpec(center_width_um=10, gap_um=6, length_um=1000)
    return CPWGenerator().generate(params, GENERIC_2METAL, origin=(0.0, 0.0))


def test_dxf_round_trip_preserves_polygons_layers_and_units(tmp_path: Path) -> None:
    geometry = Geometry(
        name="two-layer",
        polygons=(
            Polygon("M1", ((0.0, 0.0), (10.5, 0.0), (10.5, 2.25), (0.0, 2.25))),
            Polygon("M2", ((-1.0, -1.0), (3.0, -1.0), (1.0, 4.0))),
        ),
    )
    path = tmp_path / "layout.dxf"
    path.write_text(DxfExporter().render(geometry, GENERIC_2METAL), encoding="utf-8")
    assert "$INSUNITS" in path.read_text(encoding="utf-8")
    assert "AcDbEntity" in path.read_text(encoding="utf-8")
    assert "AcDbPolyline" in path.read_text(encoding="utf-8")
    imported = read_dxf(path)
    assert imported.polygons == geometry.polygons
    assert imported.layers() == ("M1", "M2")
    assert imported.metadata["source_units"] == "um"


def test_dxf_import_converts_declared_units_to_um() -> None:
    dxf = render_dxf(_cpw_geometry()).replace("13\n0\nENDSEC", "4\n0\nENDSEC", 1)
    imported = parse_dxf(dxf)
    assert imported.metadata["source_units"] == "mm"
    assert imported.bbox().width == pytest.approx(122_000.0)


def test_dxf_import_rejects_unsupported_and_open_entities() -> None:
    base = render_dxf(_cpw_geometry())
    with pytest.raises(ValueError, match="not closed"):
        parse_dxf(base.replace("70\n1\n10", "70\n0\n10", 1))
    with pytest.raises(ValueError, match="unsupported DXF entity"):
        parse_dxf(base.replace("LWPOLYLINE", "CIRCLE", 1))
    with pytest.raises(ValueError, match="bulge"):
        parse_dxf(base.replace("20\n0.0\n10", "20\n0.0\n42\n0.5\n10", 1))
    with pytest.raises(ValueError, match="width"):
        parse_dxf(base.replace("70\n1\n10", "70\n1\n43\n2.0\n10", 1))
    with pytest.raises(ValueError, match="extrusion"):
        parse_dxf(base.replace("70\n1\n10", "70\n1\n210\n0.0\n220\n0.0\n230\n-1.0\n10", 1))


def test_dxf_import_rejects_3d_legacy_polyline() -> None:
    legacy = """0
SECTION
2
ENTITIES
0
POLYLINE
8
M1
70
9
0
VERTEX
8
M1
10
0
20
0
30
0
0
VERTEX
8
M1
10
10
20
0
30
8
0
VERTEX
8
M1
10
10
20
10
30
0
0
SEQEND
0
ENDSEC
0
EOF
"""
    with pytest.raises(ValueError, match="mode flags"):
        parse_dxf(legacy)


def test_example_02_cpw_dxf_round_trip(tmp_path: Path) -> None:
    spec = LayoutSpec.model_validate_json(
        (ROOT / "examples/benchmarks/02_cpw_50ohm/layout.json").read_text(encoding="utf-8")
    )
    result = build_default_workflow().run(
        spec, formats=["dxf"], output_dir=tmp_path, stem="02_cpw_50ohm"
    )
    assert result.report.passed
    imported = read_dxf(result.files["dxf"])
    assert imported.polygons == result.geometry.polygons
    assert imported.bbox().width == pytest.approx(122.0)
    assert imported.bbox().height == pytest.approx(1000.0)


def _network() -> TouchstoneNetwork:
    return TouchstoneNetwork(
        frequencies_hz=(1.0e9, 2.5e9, 6.0e9),
        s_parameters=(
            ((0.1 + 0.2j, 0.01 - 0.02j), (0.8 - 0.1j, -0.05 + 0.03j)),
            ((0.01 + 0.0j, 0.5 + 0.5j), (-0.5 + 0.5j, 0.25 - 0.25j)),
            ((-0.3 + 0.4j, 0.125 + 0.0j), (0.0 - 0.75j, 0.6 + 0.8j)),
        ),
        reference_ohm=75.0,
    )


def test_touchstone_ri_round_trip_is_exact(tmp_path: Path) -> None:
    network = _network()
    path = write_touchstone(network, tmp_path / "device.s2p", data_format="RI", unit="MHz")
    assert read_touchstone(path) == network


def test_touchstone_one_port_and_ma_db_formats(tmp_path: Path) -> None:
    one_port = TouchstoneNetwork((5.0e9,), (((0.3 - 0.4j,),),), 50.0)
    path = write_touchstone(one_port, tmp_path / "load.s1p")
    assert read_touchstone(path) == one_port

    network = _network()
    for data_format in ("MA", "DB"):
        text = render_touchstone(network, data_format=data_format, unit="kHz")  # type: ignore[arg-type]
        parsed = parse_touchstone(text, port_count=2)
        assert parsed.frequencies_hz == pytest.approx(network.frequencies_hz)
        assert parsed.reference_ohm == 75.0
        for expected_row, actual_row in zip(network.s_parameters, parsed.s_parameters):
            for expected, actual in zip(
                (value for row in expected_row for value in row),
                (value for row in actual_row for value in row),
            ):
                if expected == 0:
                    assert actual == pytest.approx(0j, abs=1e-12)
                else:
                    assert actual == pytest.approx(expected, rel=1e-12, abs=1e-12)


def test_touchstone_import_defaults_comments_and_multiline_rows() -> None:
    parsed = parse_touchstone(
        "! comment\n1 0.1 90 0.5 0\n0.5 0 0.2 -90 ! trailing\n",
        port_count=2,
    )
    assert parsed.frequencies_hz == (1.0e9,)
    assert parsed.reference_ohm == 50.0
    assert parsed.s_parameters[0][0][0] == pytest.approx(0.1j)
    assert parsed.s_parameters[0][1][0] == pytest.approx(0.5)
    assert parsed.s_parameters[0][0][1] == pytest.approx(0.5)
    assert parsed.s_parameters[0][1][1] == pytest.approx(-0.2j)


def test_touchstone_rejects_unsupported_or_invalid_data(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="only S-parameters"):
        parse_touchstone("# GHz Y RI R 50\n1 0 0\n", port_count=1)
    with pytest.raises(ValueError, match="Touchstone 2.x"):
        parse_touchstone("[Version] 2.0\n", port_count=1)
    with pytest.raises(ValueError, match="complete"):
        parse_touchstone("# GHz S RI R 50\n1 0 0 0\n", port_count=2)
    with pytest.raises(ValueError, match="strictly increasing"):
        TouchstoneNetwork((2.0, 1.0), (((0j,),), ((0j,),)))
    with pytest.raises(ValueError, match="extension"):
        write_touchstone(_network(), tmp_path / "wrong.s1p")
    zero = TouchstoneNetwork((1.0e9,), (((0j,),),))
    with pytest.raises(ValueError, match="exact zero"):
        render_touchstone(zero, data_format="DB")


def test_interchange_cli_dxf_and_touchstone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dxf = tmp_path / "02_cpw_50ohm.dxf"
    assert (
        main(
            [
                "interchange",
                "export-dxf",
                str(ROOT / "examples/benchmarks/02_cpw_50ohm/layout.json"),
                "--out",
                str(dxf),
            ]
        )
        == 0
    )
    exported = json.loads(capsys.readouterr().out)
    assert exported["exported"] is True
    assert exported["polygon_count"] == 3

    geometry_json = tmp_path / "geometry.json"
    assert main(["interchange", "import-dxf", str(dxf), "--out", str(geometry_json)]) == 0
    capsys.readouterr()
    payload = json.loads(geometry_json.read_text(encoding="utf-8"))
    assert payload["units"] == "um"
    assert len(payload["polygons"]) == 3

    source = write_touchstone(_network(), tmp_path / "in.s2p")
    converted = tmp_path / "out.s2p"
    assert (
        main(
            [
                "interchange",
                "convert-touchstone",
                str(source),
                "--out",
                str(converted),
                "--format",
                "MA",
                "--unit",
                "Hz",
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["sample_count"] == 3
    assert read_touchstone(converted).frequencies_hz == _network().frequencies_hz
    assert math.isfinite(read_touchstone(converted).s_parameters[0][0][0].real)
