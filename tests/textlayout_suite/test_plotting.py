"""Tests for the deterministic plotting module.

All data here is fixed reference data or computed by the theory
calculators — no solver runs, no fabricated measurements. Export
round-trips check that the files on disk contain exactly the numbers
that were plotted.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np
import pytest

from textlayout.cli import main
from textlayout.plotting import STYLES, PlotData, PlotOptions, PlotSeries
from textlayout.plotting.data import (
    load_csv,
    load_json,
    load_touchstone,
    write_data_files,
)
from textlayout.plotting.render import export_plot, verify_manifest
from textlayout.plotting.sources import (
    TwpaSweepParams,
    ringdown_envelope,
    twpa_gain_sweep,
)
from textlayout.plotting.styles import apply_style, get_style

# Fixed reference data: a small, exact x/y set used by every export test.
REF_X = (1.0, 2.0, 3.0, 4.0)
REF_Y = (0.0, 1.0, 0.0, -1.0)


def ref_data() -> PlotData:
    return PlotData(
        REF_X,
        "x (unit)",
        (PlotSeries(label="sine", values=REF_Y),),
        y_label="y (unit)",
        provenance="fixed reference data for tests",
        source_name="test",
    )


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------


def test_style_presets_all_apply_and_round_trip() -> None:
    for name in STYLES:
        preset = get_style(name)
        assert preset.name == name
        assert apply_style(name) is preset


def test_style_journal_is_paper_alias() -> None:
    assert get_style("journal").rc_params == get_style("paper").rc_params
    assert get_style("journal").figsize_in == get_style("paper").figsize_in


def test_style_unknown_raises() -> None:
    with pytest.raises(ValueError, match="unknown plot style"):
        get_style("neon")


def test_style_does_not_leak_between_exports() -> None:
    # A dark export must not leave dark backgrounds on the next paper
    # export in the same process (Codex review on PR #114).
    apply_style("dark")
    assert get_style("dark").rc_params["axes.facecolor"] == "#121212"
    apply_style("paper")
    import matplotlib

    assert matplotlib.rcParams["axes.facecolor"] == "white"
    assert matplotlib.rcParams["figure.facecolor"] == "white"


def test_exported_png_dpi_matches_requested_dpi(tmp_path: Path) -> None:
    # The paper preset sets savefig.dpi=300; an explicit --dpi must win
    # so the file agrees with the manifest (Codex review on PR #114).
    from PIL import Image

    export_plot(
        ref_data(), PlotOptions(style="paper", dpi=150), kind="xy", out=tmp_path / "ref"
    )
    with Image.open(tmp_path / "ref.png") as image:
        dpi_x, dpi_y = image.info["dpi"]
    assert dpi_x == pytest.approx(150.0, abs=1.0)
    assert dpi_y == pytest.approx(150.0, abs=1.0)
    manifest = json.loads((tmp_path / "ref.manifest.json").read_text(encoding="utf-8"))
    assert manifest["parameters"]["dpi"] == 150


# ---------------------------------------------------------------------------
# PlotData validation
# ---------------------------------------------------------------------------


def test_plot_data_rejects_non_increasing_x() -> None:
    with pytest.raises(ValueError, match="strictly increasing"):
        PlotData((1.0, 1.0), "x", (PlotSeries("y", (0.0, 1.0)),))


def test_plot_data_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="has 1 values for 2 x values"):
        PlotData((1.0, 2.0), "x", (PlotSeries("y", (0.0,)),))


def test_plot_data_rejects_non_finite() -> None:
    with pytest.raises(ValueError, match="non-finite"):
        PlotData((1.0, 2.0), "x", (PlotSeries("y", (0.0, math.inf)),))


# ---------------------------------------------------------------------------
# Export round-trips
# ---------------------------------------------------------------------------


def test_export_writes_image_data_and_manifest(tmp_path: Path) -> None:
    result = export_plot(ref_data(), PlotOptions(title="ref"), kind="xy", out=tmp_path / "ref")
    assert set(result.image_paths) == {"png"}
    assert set(result.data_paths) == {"csv", "json", "npz"}
    assert result.manifest_path is not None and result.manifest_path.exists()
    for path in list(result.image_paths.values()) + list(result.data_paths.values()):
        assert path.stat().st_size > 0
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema"] == "textlayout.plot-manifest.v1"
    assert manifest["kind"] == "xy"
    assert manifest["source_hash"] == ref_data().source_hash()
    assert manifest["provenance"] == "fixed reference data for tests"
    assert manifest["parameters"]["style"] == "paper"
    assert manifest["parameters"]["title"] == "ref"
    assert manifest["matplotlib_version"]
    assert verify_manifest(result.manifest_path, ref_data())


def test_exported_csv_matches_plotted_data_exactly(tmp_path: Path) -> None:
    export_plot(ref_data(), PlotOptions(), kind="xy", out=tmp_path / "ref")
    with (tmp_path / "ref.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["x (unit)", "sine"]
    assert [[float(v) for v in row] for row in rows[1:]] == [
        [1.0, 0.0],
        [2.0, 1.0],
        [3.0, 0.0],
        [4.0, -1.0],
    ]


def test_exported_json_and_npz_match_plotted_data(tmp_path: Path) -> None:
    export_plot(ref_data(), PlotOptions(), kind="xy", out=tmp_path / "ref")
    payload = json.loads((tmp_path / "ref.json").read_text(encoding="utf-8"))
    assert payload["x"] == list(REF_X)
    assert payload["series"] == [{"label": "sine", "values": list(REF_Y)}]
    arrays = np.load(tmp_path / "ref.npz")
    assert np.array_equal(arrays["x"], np.array(REF_X))
    assert np.array_equal(arrays["y0_sine"], np.array(REF_Y))


def test_export_is_deterministic(tmp_path: Path) -> None:
    first = export_plot(ref_data(), PlotOptions(), kind="xy", out=tmp_path / "a")
    second = export_plot(ref_data(), PlotOptions(), kind="xy", out=tmp_path / "b")
    for suffix in (".csv", ".json", ".png"):
        assert (tmp_path / f"a{suffix}").read_bytes() == (tmp_path / f"b{suffix}").read_bytes()
    # The manifest differs only in the output paths it records (a.* vs b.*);
    # everything else — hash, provenance, parameters — must be identical.
    first_manifest = json.loads((tmp_path / "a.manifest.json").read_text())
    second_manifest = json.loads((tmp_path / "b.manifest.json").read_text())
    first_manifest.pop("outputs")
    second_manifest.pop("outputs")
    assert first_manifest == second_manifest
    assert first.manifest is not None and second.manifest is not None
    assert first.manifest.source_hash == second.manifest.source_hash


def test_export_all_image_formats(tmp_path: Path) -> None:
    result = export_plot(
        ref_data(),
        PlotOptions(style="minimal"),
        kind="xy",
        out=tmp_path / "ref",
        image_formats=("png", "svg", "pdf", "eps"),
    )
    assert set(result.image_paths) == {"png", "svg", "pdf", "eps"}
    for path in result.image_paths.values():
        assert path.stat().st_size > 0
    assert (tmp_path / "ref.svg").read_text(encoding="utf-8").lstrip().startswith("<?xml")


def test_export_each_style(tmp_path: Path) -> None:
    for style in STYLES:
        result = export_plot(ref_data(), PlotOptions(style=style), kind="xy", out=tmp_path / style)
        assert result.image_paths["png"].stat().st_size > 0


def test_export_rejects_unknown_format(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unsupported image format"):
        export_plot(
            ref_data(), PlotOptions(), kind="xy", out=tmp_path / "x", image_formats=("tiff",)
        )


def test_plot_options_validation() -> None:
    with pytest.raises(ValueError, match="unknown plot style"):
        PlotOptions(style="neon")
    with pytest.raises(ValueError, match="xlim needs lo < hi"):
        PlotOptions(xlim=(2.0, 1.0))
    with pytest.raises(ValueError, match="axis scales"):
        PlotOptions(xscale="sqrt")


def test_manifest_hash_detects_changed_data(tmp_path: Path) -> None:
    result = export_plot(ref_data(), PlotOptions(), kind="xy", out=tmp_path / "ref")
    assert result.manifest_path is not None
    changed = PlotData(REF_X, "x (unit)", (PlotSeries("sine", (0.0, 1.0, 0.0, 0.0)),))
    assert not verify_manifest(result.manifest_path, changed)


def test_manifest_verifies_after_int_literal_and_csv_round_trips(tmp_path: Path) -> None:
    # Codex review on PR #114: integer literals hashed differently from
    # the floats a reload produces, and the CSV sidecar drops y_label.
    int_data = PlotData(
        (1, 2, 3, 4),
        "x (unit)",
        (PlotSeries("sine", (0, 1, 0, -1)),),
        y_label="y (unit)",
    )
    result = export_plot(int_data, PlotOptions(), kind="xy", out=tmp_path / "ref")
    assert result.manifest_path is not None
    assert verify_manifest(result.manifest_path, load_json(tmp_path / "ref.json"))
    assert verify_manifest(result.manifest_path, load_csv(tmp_path / "ref.csv"))


def test_json_reload_preserves_recorded_provenance(tmp_path: Path) -> None:
    # Codex review on PR #114: re-plotting an exported JSON sidecar used
    # to discard the recorded provenance (e.g. computed-not-measured).
    data = ringdown_envelope(f0_ghz=6.0, q=1_000_000, t_max_ns=1000.0)
    export_plot(data, PlotOptions(), kind="ringdown", out=tmp_path / "ring")
    reloaded = load_json(tmp_path / "ring.json")
    assert "computed, not measured" in reloaded.provenance
    assert "re-plotted from ring.json" in reloaded.provenance


# ---------------------------------------------------------------------------
# Import round-trips
# ---------------------------------------------------------------------------


def test_csv_import_round_trip(tmp_path: Path) -> None:
    base = tmp_path / "ref"
    write_data_files(ref_data(), base, ("csv",))
    loaded = load_csv(base.with_suffix(".csv"))
    assert loaded.x == REF_X
    assert [s.label for s in loaded.series] == ["sine"]
    assert loaded.series[0].values == REF_Y


def test_json_import_round_trip(tmp_path: Path) -> None:
    base = tmp_path / "ref"
    write_data_files(ref_data(), base, ("json",))
    loaded = load_json(base.with_suffix(".json"))
    assert loaded.x == REF_X
    assert loaded.series[0].values == REF_Y


def test_touchstone_import_replot(tmp_path: Path) -> None:
    # Fixed 2-port fixture: S11 = 0.1 @ 0 deg, S21 = 0.9 @ 0 deg (MA, GHz).
    fixture = tmp_path / "amp.s2p"
    fixture.write_text(
        "# GHz S MA R 50\n4.0 0.1 0 0.9 0 0.05 0 0.2 0\n5.0 0.1 0 0.8 0 0.05 0 0.2 0\n",
        encoding="utf-8",
    )
    loaded = load_touchstone(fixture, params=("S11", "S21"))
    assert loaded.x == (4.0, 5.0)
    assert loaded.x_label == "Frequency (GHz)"
    s21 = loaded.series[1]
    assert s21.label == "S21"
    assert s21.values[0] == pytest.approx(20 * math.log10(0.9))
    assert s21.values[1] == pytest.approx(20 * math.log10(0.8))
    assert "amp.s2p" in loaded.provenance


def test_touchstone_import_rejects_missing_param(tmp_path: Path) -> None:
    fixture = tmp_path / "one.s1p"
    fixture.write_text("# GHz S MA R 50\n4.0 0.5 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="S21 not available in a 1-port network"):
        load_touchstone(fixture, params=("S21",))


# ---------------------------------------------------------------------------
# Computed sources
# ---------------------------------------------------------------------------

_BELL2015 = TwpaSweepParams(
    r=6.0,
    flux_ratio=0.45,
    i_js0_ua=1.0,
    c_gnd_ff=50.0,
    c_js_ff=50.0,
    f_pump_ghz=6.5,
    n_cells=600,
    alpha_p_per_cell_rad=-0.00643,
)


def test_twpa_gain_sweep_uses_real_calculator() -> None:
    data = twpa_gain_sweep(_BELL2015, f_start_ghz=3.0, f_stop_ghz=4.0, n_points=11)
    assert data.x[0] == 3.0 and data.x[-1] == 4.0
    assert len(data.series[0].values) == 11
    # Bell 2015 phase-matched lobe: 21.5 dB at exactly 3.6 GHz.
    at_3p6 = data.series[0].values[data.x.index(3.6)]
    assert at_3p6 == pytest.approx(21.5, abs=0.1)
    assert "twpa_gain" in data.provenance


def test_twpa_gain_sweep_forwards_series_inductance() -> None:
    """Codex PR #119: `plot gain --l-series-ph` used to be accepted but
    never forwarded, so the plot silently used L_s = 0. The sweep must
    match `theory twpa` at the same L_s: 7.41 dB at 3.6 GHz for
    L_s = 100 pH/cell, vs 21.5 dB at L_s = 0."""
    import dataclasses

    params = dataclasses.replace(_BELL2015, l_series_ph=100.0)
    data = twpa_gain_sweep(params, f_start_ghz=3.0, f_stop_ghz=4.0, n_points=11)
    at_3p6 = data.series[0].values[data.x.index(3.6)]
    assert at_3p6 == pytest.approx(7.41, abs=0.1)
    assert "l_series_ph=100.0 pH/cell" in data.provenance


def test_twpa_gain_sweep_skips_invalid_points() -> None:
    # Sweep runs past the plasma edge (~12 GHz): those points are skipped.
    data = twpa_gain_sweep(_BELL2015, f_start_ghz=3.0, f_stop_ghz=13.0, n_points=11)
    assert data.x[-1] < 12.0
    assert "skipped as invalid" in data.provenance


def test_twpa_gain_sweep_rejects_bad_range() -> None:
    with pytest.raises(ValueError, match="f_start_ghz < f_stop_ghz"):
        twpa_gain_sweep(_BELL2015, f_start_ghz=4.0, f_stop_ghz=3.0, n_points=5)


def test_ringdown_envelope_is_analytic_not_measured() -> None:
    data = ringdown_envelope(f0_ghz=6.0, q=1_000_000, t_max_ns=1000.0)
    assert data.series[0].values[0] == pytest.approx(1.0)
    assert data.series[0].values[-1] == pytest.approx(math.exp(-math.pi * 6.0 * 1000.0 / 1_000_000))
    assert "computed, not measured" in data.provenance


def test_ringdown_envelope_rejects_bad_q() -> None:
    with pytest.raises(ValueError, match="Q > 0"):
        ringdown_envelope(f0_ghz=6.0, q=0.0, t_max_ns=100.0)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_gain_end_to_end(tmp_path: Path) -> None:
    out = tmp_path / "twpa-gain"
    code = main(
        [
            "plot",
            "gain",
            "--r",
            "6.0",
            "--flux-ratio",
            "0.45",
            "--i-ua",
            "1.0",
            "--cgnd-ff",
            "50",
            "--cjs-ff",
            "50",
            "--f-pump-ghz",
            "6.5",
            "--f-start-ghz",
            "3.0",
            "--f-stop-ghz",
            "4.0",
            "--n-points",
            "11",
            "--n-cells",
            "600",
            "--alpha-p-per-cell",
            "-0.00643",
            "--out",
            str(out),
            "--format",
            "svg",
        ]
    )
    assert code == 0
    assert (tmp_path / "twpa-gain.svg").stat().st_size > 0
    assert (tmp_path / "twpa-gain.csv").exists()
    manifest = json.loads((tmp_path / "twpa-gain.manifest.json").read_text())
    assert manifest["kind"] == "gain"
    assert manifest["parameters"]["style"] == "paper"
    # The manifest hash verifies against the exported data sidecar.
    assert verify_manifest(
        tmp_path / "twpa-gain.manifest.json", load_json(tmp_path / "twpa-gain.json")
    )


def test_cli_sparam_replots_touchstone(tmp_path: Path) -> None:
    fixture = tmp_path / "amp.s2p"
    fixture.write_text(
        "# GHz S MA R 50\n4.0 0.1 0 0.9 0 0.05 0 0.2 0\n5.0 0.1 0 0.8 0 0.05 0 0.2 0\n",
        encoding="utf-8",
    )
    code = main(
        [
            "plot",
            "sparam",
            str(fixture),
            "--param",
            "S21",
            "--out",
            str(tmp_path / "s21"),
            "--style",
            "dark",
        ]
    )
    assert code == 0
    assert (tmp_path / "s21.png").stat().st_size > 0
    assert (tmp_path / "s21.manifest.json").exists()


def test_cli_ringdown_and_xy(tmp_path: Path) -> None:
    assert (
        main(
            [
                "plot",
                "ringdown",
                "--f0-ghz",
                "6.0",
                "--q",
                "1000000",
                "--t-max-ns",
                "1000",
                "--out",
                str(tmp_path / "ring"),
            ]
        )
        == 0
    )
    data_file = tmp_path / "data.csv"
    data_file.write_text("t (ns),amp\n0,1.0\n10,0.9\n20,0.81\n", encoding="utf-8")
    assert (
        main(
            [
                "plot",
                "xy",
                str(data_file),
                "--out",
                str(tmp_path / "xy"),
            ]
        )
        == 0
    )
    assert (tmp_path / "xy.png").exists()


def test_cli_xy_csv_x_column_not_first(tmp_path: Path) -> None:
    # Codex review on PR #114: --x-col was checked after load, never
    # forwarded, so a non-first x column could not be selected.
    data_file = tmp_path / "data.csv"
    data_file.write_text("amp,time\n1.0,0\n0.9,10\n0.81,20\n", encoding="utf-8")
    assert main([
        "plot", "xy", str(data_file), "--x-col", "time", "--y-col", "amp",
        "--out", str(tmp_path / "xy"),
    ]) == 0
    payload = json.loads((tmp_path / "xy.json").read_text(encoding="utf-8"))
    assert payload["x"] == [0.0, 10.0, 20.0]
    assert payload["x_label"] == "time"
    assert [s["label"] for s in payload["series"]] == ["amp"]


def test_cli_xy_touchstone_loads_requested_params(tmp_path: Path) -> None:
    # Codex review on PR #114: plot xy used to load S21 only, so .s1p
    # files (S11 only) and --y-col S11/S12/S22 always failed.
    one_port = tmp_path / "one.s1p"
    one_port.write_text("# GHz S MA R 50\n4.0 0.5 0\n5.0 0.4 0\n", encoding="utf-8")
    assert main([
        "plot", "xy", str(one_port), "--y-col", "S11",
        "--out", str(tmp_path / "one"),
    ]) == 0
    payload = json.loads((tmp_path / "one.json").read_text(encoding="utf-8"))
    assert [s["label"] for s in payload["series"]] == ["S11"]

    two_port = tmp_path / "two.s2p"
    two_port.write_text(
        "# GHz S MA R 50\n4.0 0.1 0 0.9 0 0.05 0 0.2 0\n5.0 0.1 0 0.8 0 0.05 0 0.2 0\n",
        encoding="utf-8",
    )
    assert main([
        "plot", "xy", str(two_port), "--y-col", "S11", "--y-col", "S22",
        "--out", str(tmp_path / "two-sel"),
    ]) == 0
    payload = json.loads((tmp_path / "two-sel.json").read_text(encoding="utf-8"))
    assert [s["label"] for s in payload["series"]] == ["S11", "S22"]
    # No --y-col loads every parameter the network has.
    assert main(["plot", "xy", str(two_port), "--out", str(tmp_path / "two-all")]) == 0
    payload = json.loads((tmp_path / "two-all.json").read_text(encoding="utf-8"))
    assert [s["label"] for s in payload["series"]] == ["S11", "S21", "S12", "S22"]


def test_cli_invalid_input_returns_2(tmp_path: Path) -> None:
    # Bad sweep range is a usage error (exit 2), like theory ValueErrors.
    assert (
        main(
            [
                "plot",
                "gain",
                "--r",
                "6.0",
                "--flux-ratio",
                "0.45",
                "--i-ua",
                "1.0",
                "--cgnd-ff",
                "50",
                "--cjs-ff",
                "50",
                "--f-pump-ghz",
                "6.5",
                "--f-start-ghz",
                "4.0",
                "--f-stop-ghz",
                "3.0",
                "--n-points",
                "5",
                "--n-cells",
                "600",
                "--alpha-p-per-cell",
                "-0.00643",
                "--out",
                str(tmp_path / "bad"),
            ]
        )
        == 2
    )
    # Missing file is a usage error too.
    assert (
        main(
            [
                "plot",
                "xy",
                str(tmp_path / "missing.csv"),
                "--out",
                str(tmp_path / "bad"),
            ]
        )
        == 2
    )
