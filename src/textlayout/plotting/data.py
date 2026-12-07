"""Plot data model, importers, data exporters and the plot manifest.

:class:`PlotData` is the single source of truth for a figure: the image,
the CSV/JSON/NPZ sidecars and the manifest hash are all derived from the
same in-memory arrays, so the exported data matches the plotted data
exactly. No data is fabricated here — every constructor records where
the numbers came from in :attr:`PlotData.provenance`.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class PlotSeries:
    """One y-series plotted against the shared x-axis."""

    label: str
    values: tuple[float, ...]

    def __post_init__(self) -> None:
        # Normalize ints to floats: a caller may pass integer literals,
        # but load_json/load_csv always produce floats, and the source
        # hash must not depend on that spelling.
        object.__setattr__(self, "values", tuple(float(v) for v in self.values))
        if not self.label:
            raise ValueError("plot series needs a non-empty label")
        if not self.values:
            raise ValueError(f"plot series {self.label!r} needs at least one value")
        if any(not math.isfinite(v) for v in self.values):
            raise ValueError(f"plot series {self.label!r} contains non-finite values")


@dataclass(frozen=True)
class PlotData:
    """Validated x/y data plus its provenance statement."""

    x: tuple[float, ...]
    x_label: str
    series: tuple[PlotSeries, ...]
    y_label: str = ""
    provenance: str = ""
    source_name: str = ""

    def __post_init__(self) -> None:
        # Same int -> float normalization as PlotSeries (see above).
        object.__setattr__(self, "x", tuple(float(v) for v in self.x))
        if not self.x:
            raise ValueError("plot data needs at least one x value")
        if any(not math.isfinite(v) for v in self.x):
            raise ValueError("plot x values must be finite")
        if any(b <= a for a, b in zip(self.x, self.x[1:])):
            raise ValueError("plot x values must be strictly increasing")
        if not self.series:
            raise ValueError("plot data needs at least one series")
        if not self.x_label:
            raise ValueError("plot data needs an x label")
        for s in self.series:
            if len(s.values) != len(self.x):
                raise ValueError(
                    f"plot series {s.label!r} has {len(s.values)} values for {len(self.x)} x values"
                )

    def canonical_json(self) -> str:
        """Deterministic JSON of the plotted numbers (hash input).

        ``y_label`` is presentation metadata and is deliberately excluded:
        the CSV sidecar cannot carry it, so including it would make a
        CSV round-trip fail hash verification even though every plotted
        number is unchanged.
        """
        payload = {
            "x": list(self.x),
            "x_label": self.x_label,
            "series": [{"label": s.label, "values": list(s.values)} for s in self.series],
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    def source_hash(self) -> str:
        """SHA-256 of the canonical plotted data."""
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        """JSON-serialisable form of the plotted data."""
        return {
            "x": list(self.x),
            "x_label": self.x_label,
            "y_label": self.y_label,
            "series": [{"label": s.label, "values": list(s.values)} for s in self.series],
            "provenance": self.provenance,
            "source_name": self.source_name,
        }


def _floats(values: list[str], *, what: str) -> list[float]:
    try:
        return [float(v) for v in values]
    except ValueError as exc:
        raise ValueError(f"{what}: non-numeric value") from exc


def load_csv(path: str | Path, *, x_column: str | None = None) -> PlotData:
    """Load x/y data from CSV: first row is a header, first column is x.

    ``x_column`` selects the x column by header name; remaining columns
    become series (use ``--y-col`` at the CLI to subset them).
    """
    source = Path(path)
    with source.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    if len(rows) < 2 or len(rows[0]) < 2:
        raise ValueError(f"{source.name}: CSV needs a header plus >=1 data row and >=2 columns")
    header = [h.strip() for h in rows[0]]
    if len(set(header)) != len(header):
        raise ValueError(f"{source.name}: CSV header names must be unique")
    if x_column is not None and x_column not in header:
        raise ValueError(f"{source.name}: no column {x_column!r}")
    x_index = header.index(x_column) if x_column else 0
    x_label = header[x_index]
    x_values = _floats([r[x_index] for r in rows[1:]], what=f"{source.name}: x column")
    series: list[PlotSeries] = []
    for index, label in enumerate(header):
        if index == x_index:
            continue
        series.append(
            PlotSeries(
                label=label,
                values=tuple(_floats([r[index] for r in rows[1:]], what=f"{source.name}: {label}")),
            )
        )
    return PlotData(
        tuple(x_values),
        x_label,
        tuple(series),
        provenance=f"imported CSV {source.name}",
        source_name=source.name,
    )


def load_json(path: str | Path) -> PlotData:
    """Load x/y data from JSON.

    Accepted shapes: ``{"x": [...], "series": [{"label": ..., "values":
    [...]}]}`` or ``{"x": [...], "y": [...]}`` with optional ``label``,
    ``x_label`` and ``y_label`` keys.
    """
    source = Path(path)
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or "x" not in payload:
        raise ValueError(f"{source.name}: JSON plot data needs an 'x' key")
    x_values = tuple(_floats([str(v) for v in payload["x"]], what=f"{source.name}: x"))
    series: list[PlotSeries] = []
    raw_series = payload.get("series")
    if raw_series is not None:
        for entry in raw_series:
            series.append(
                PlotSeries(
                    label=str(entry["label"]),
                    values=tuple(_floats([str(v) for v in entry["values"]], what="series values")),
                )
            )
    elif "y" in payload:
        series.append(
            PlotSeries(
                label=str(payload.get("label", "y")),
                values=tuple(_floats([str(v) for v in payload["y"]], what="y")),
            )
        )
    else:
        raise ValueError(f"{source.name}: JSON plot data needs 'series' or 'y'")
    # Preserve a recorded provenance (e.g. a TWPA sweep or ringdown
    # envelope's computed-not-measured statement) when re-plotting an
    # exported sidecar, instead of replacing it with only the import
    # step — otherwise successive exports lose the origin of the numbers.
    recorded = str(payload.get("provenance", "") or "").strip()
    provenance = (
        f"{recorded} (re-plotted from {source.name})"
        if recorded
        else f"imported JSON {source.name}"
    )
    return PlotData(
        x_values,
        str(payload.get("x_label", "x")),
        tuple(series),
        y_label=str(payload.get("y_label", "")),
        provenance=provenance,
        source_name=source.name,
    )


def load_touchstone(
    path: str | Path, *, params: tuple[str, ...] = ("S21",), magnitude: str = "db"
) -> PlotData:
    """Load S-parameters from a .s1p/.s2p file via the interchange reader.

    x is frequency in GHz; each requested parameter becomes one series in
    dB (``20*log10|S|``) or linear magnitude.
    """
    from textlayout.interchange.touchstone import read_touchstone

    network = read_touchstone(path)
    wanted = tuple(p.upper() for p in params)
    available = ("S11",) if network.port_count == 1 else ("S11", "S21", "S12", "S22")
    for param in wanted:
        if param not in available:
            raise ValueError(
                f"{Path(path).name}: {param} not available in a "
                f"{network.port_count}-port network (have {', '.join(available)})"
            )
    index = {"S11": (0, 0), "S21": (1, 0), "S12": (0, 1), "S22": (1, 1)}
    series: list[PlotSeries] = []
    for param in wanted:
        i, j = index[param]
        values: list[float] = []
        for matrix in network.s_parameters:
            mag = abs(matrix[i][j])
            if magnitude == "db":
                values.append(20.0 * math.log10(mag) if mag > 0 else float("-inf"))
            elif magnitude == "linear":
                values.append(mag)
            else:  # pragma: no cover - CLI restricts choices
                raise ValueError(f"unknown magnitude {magnitude!r}")
        if magnitude == "db" and any(not math.isfinite(v) for v in values):
            raise ValueError(f"{param}: zero magnitude has no finite dB value")
        series.append(PlotSeries(label=param, values=tuple(values)))
    y_label = "|S| (dB)" if magnitude == "db" else "|S| (linear)"
    return PlotData(
        tuple(f / 1e9 for f in network.frequencies_hz),
        "Frequency (GHz)",
        tuple(series),
        y_label=y_label,
        provenance=(
            f"imported Touchstone {Path(path).name} "
            f"({network.port_count}-port, Z0={network.reference_ohm:g} ohm)"
        ),
        source_name=Path(path).name,
    )


def load_plot_data(path: str | Path, **kwargs: Any) -> PlotData:
    """Dispatch importer by file suffix: .csv, .json, .s1p, .s2p."""
    source = Path(path)
    suffix = source.suffix.casefold()
    if suffix == ".csv":
        return load_csv(source)
    if suffix == ".json":
        return load_json(source)
    if suffix in {".s1p", ".s2p"}:
        return load_touchstone(source, **kwargs)
    raise ValueError(f"{source.name}: unsupported plot-data suffix {suffix!r}")


def write_data_files(data: PlotData, base: Path, formats: tuple[str, ...]) -> dict[str, Path]:
    """Write raw-data sidecars next to the image; return format -> path."""
    written: dict[str, Path] = {}
    if "csv" in formats:
        out = base.with_suffix(".csv")
        with out.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow([data.x_label] + [s.label for s in data.series])
            for row in zip(data.x, *(s.values for s in data.series)):
                writer.writerow([repr(v) for v in row])
        written["csv"] = out
    if "json" in formats:
        out = base.with_suffix(".json")
        out.write_text(
            json.dumps(data.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        written["json"] = out
    if "npz" in formats:
        out = base.with_suffix(".npz")
        arrays: dict[str, Any] = {"x": np.array(data.x, dtype=float)}
        for n, s in enumerate(data.series):
            arrays[f"y{n}_{s.label}"] = np.array(s.values, dtype=float)
        np.savez(out, **arrays)
        written["npz"] = out
    return written


@dataclass(frozen=True)
class PlotManifest:
    """Reproducibility record written beside every exported plot."""

    schema: str = "textlayout.plot-manifest.v1"
    kind: str = ""
    source_hash: str = ""
    source_name: str = ""
    provenance: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)
    matplotlib_version: str = ""
    outputs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "kind": self.kind,
            "source_hash": self.source_hash,
            "source_name": self.source_name,
            "provenance": self.provenance,
            "parameters": self.parameters,
            "matplotlib_version": self.matplotlib_version,
            "outputs": list(self.outputs),
        }

    def write(self, path: Path) -> Path:
        path.write_text(
            json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return path
