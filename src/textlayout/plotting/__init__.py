"""Deterministic, evidence-honest plotting for Text-to-Layout.

Every plot is rendered from an explicit :class:`PlotData` object whose
provenance is recorded, and every export ships the plotted data
(CSV/JSON/NPZ) plus a manifest (source-data hash, plot parameters,
matplotlib version) next to the image, so a figure can be reproduced
exactly from its own sidecar files.

Honesty contract (see ``Design.md``): a plot is a *display* of data, never
a validation. Nothing here claims agreement with experiment unless the
source data is measured data imported with that provenance stated.
"""

from __future__ import annotations

from textlayout.plotting.data import PlotData, PlotSeries, load_plot_data
from textlayout.plotting.render import PlotOptions, export_plot
from textlayout.plotting.sources import ringdown_envelope, twpa_gain_sweep
from textlayout.plotting.styles import STYLES, apply_style

__all__ = [
    "STYLES",
    "PlotData",
    "PlotOptions",
    "PlotSeries",
    "apply_style",
    "export_plot",
    "load_plot_data",
    "ringdown_envelope",
    "twpa_gain_sweep",
]
