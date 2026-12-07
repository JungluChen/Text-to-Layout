"""Figure rendering and export: image + raw data + manifest, one call.

Rendering is deterministic for fixed inputs: the Agg backend, a named
style preset, and explicit figure parameters. The manifest records the
source-data hash and every plot parameter, so the figure can be
reproduced from its sidecar files.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

from textlayout.plotting.data import PlotData, PlotManifest, write_data_files
from textlayout.plotting.styles import STYLES, apply_style, get_style

IMAGE_FORMATS: tuple[str, ...] = ("png", "svg", "pdf", "eps")
DATA_FORMATS: tuple[str, ...] = ("csv", "json", "npz")


@dataclass(frozen=True)
class PlotOptions:
    """Full parameter control for one figure."""

    title: str = ""
    xlabel: str = ""
    ylabel: str = ""
    xlim: tuple[float, float] | None = None
    ylim: tuple[float, float] | None = None
    xscale: str = "linear"
    yscale: str = "linear"
    grid: bool = True
    legend: bool = True
    style: str = "paper"
    figsize: tuple[float, float] | None = None
    dpi: int | None = None

    def __post_init__(self) -> None:
        if self.style not in STYLES:
            raise ValueError(f"unknown plot style {self.style!r}; choose one of {STYLES}")
        if self.xscale not in {"linear", "log"} or self.yscale not in {"linear", "log"}:
            raise ValueError("axis scales must be 'linear' or 'log'")
        if self.xlim is not None and not self.xlim[0] < self.xlim[1]:
            raise ValueError("xlim needs lo < hi")
        if self.ylim is not None and not self.ylim[0] < self.ylim[1]:
            raise ValueError("ylim needs lo < hi")
        if self.dpi is not None and self.dpi <= 0:
            raise ValueError("dpi must be positive")
        if self.figsize is not None and any(v <= 0 for v in self.figsize):
            raise ValueError("figsize entries must be positive")

    def parameters(self) -> dict[str, Any]:
        """JSON-serialisable view, recorded verbatim in the manifest."""
        return {
            "title": self.title,
            "xlabel": self.xlabel,
            "ylabel": self.ylabel,
            "xlim": list(self.xlim) if self.xlim else None,
            "ylim": list(self.ylim) if self.ylim else None,
            "xscale": self.xscale,
            "yscale": self.yscale,
            "grid": self.grid,
            "legend": self.legend,
            "style": self.style,
            "figsize": list(self.figsize) if self.figsize else None,
            "dpi": self.dpi,
        }


def render_figure(data: PlotData, options: PlotOptions, *, kind: str) -> Any:
    """Build a matplotlib figure from plotted data (no file written)."""
    import matplotlib.pyplot as plt

    preset = apply_style(options.style)
    figsize = options.figsize or preset.figsize_in
    dpi = options.dpi or preset.dpi
    fig, ax = plt.subplots(figsize=figsize, dpi=dpi)
    for series in data.series:
        ax.plot(data.x, series.values, label=series.label, linewidth=preset.linewidth)
    ax.set_xlabel(options.xlabel or data.x_label)
    ax.set_ylabel(options.ylabel or data.y_label or "y")
    if options.title:
        ax.set_title(options.title)
    if options.xlim is not None:
        ax.set_xlim(*options.xlim)
    if options.ylim is not None:
        ax.set_ylim(*options.ylim)
    ax.set_xscale(options.xscale)
    ax.set_yscale(options.yscale)
    ax.grid(options.grid)
    if options.legend:
        ax.legend()
    if options.style == "minimal":
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
    fig.tight_layout()
    return fig


@dataclass
class ExportResult:
    """Paths written by one export, plus the manifest record."""

    image_paths: dict[str, Path] = field(default_factory=dict)
    data_paths: dict[str, Path] = field(default_factory=dict)
    manifest_path: Path | None = None
    manifest: PlotManifest | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "images": {k: str(v) for k, v in self.image_paths.items()},
            "data": {k: str(v) for k, v in self.data_paths.items()},
            "manifest": str(self.manifest_path) if self.manifest_path else None,
            "source_hash": self.manifest.source_hash if self.manifest else None,
        }


def export_plot(
    data: PlotData,
    options: PlotOptions,
    *,
    kind: str,
    out: str | Path,
    image_formats: tuple[str, ...] = ("png",),
    data_formats: tuple[str, ...] = ("csv", "json", "npz"),
) -> ExportResult:
    """Render one figure and write image(s), raw data and manifest.

    ``out`` is the output base path without an extension:
    ``out/twpa-gain`` yields ``twpa-gain.png``, ``twpa-gain.csv``,
    ``twpa-gain.json``, ``twpa-gain.npz`` and ``twpa-gain.manifest.json``.
    """
    for fmt in image_formats:
        if fmt not in IMAGE_FORMATS:
            raise ValueError(f"unsupported image format {fmt!r}; choose from {IMAGE_FORMATS}")
    for fmt in data_formats:
        if fmt not in DATA_FORMATS:
            raise ValueError(f"unsupported data format {fmt!r}; choose from {DATA_FORMATS}")
    base = Path(out)
    base.parent.mkdir(parents=True, exist_ok=True)
    fig = render_figure(data, options, kind=kind)
    preset = get_style(options.style)
    dpi = options.dpi or preset.dpi
    result = ExportResult()
    try:
        for fmt in image_formats:
            path = base.with_suffix(f".{fmt}")
            # Pass the resolved DPI explicitly: presets set savefig.dpi
            # (paper: 300), which would otherwise override --dpi and
            # disagree with the manifest.
            fig.savefig(path, format=fmt, dpi=dpi)
            result.image_paths[fmt] = path
    finally:
        import matplotlib.pyplot as plt

        plt.close(fig)
    result.data_paths = write_data_files(data, base, data_formats)
    parameters = options.parameters()
    parameters["figsize"] = list(options.figsize or preset.figsize_in)
    parameters["dpi"] = dpi
    outputs = sorted(
        [str(p) for p in result.image_paths.values()] + [str(p) for p in result.data_paths.values()]
    )
    manifest = PlotManifest(
        kind=kind,
        source_hash=data.source_hash(),
        source_name=data.source_name,
        provenance=data.provenance,
        parameters=parameters,
        matplotlib_version=matplotlib.__version__,
        outputs=tuple(outputs),
    )
    manifest_path = base.with_suffix(".manifest.json")
    manifest.write(manifest_path)
    result.manifest_path = manifest_path
    result.manifest = manifest
    return result


def verify_manifest(manifest_path: str | Path, data: PlotData) -> bool:
    """Check a manifest's source hash against reloaded plotted data."""
    payload = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    return bool(payload.get("source_hash") == data.source_hash())
