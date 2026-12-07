"""Style presets for deterministic plots.

Each preset is a fixed ``matplotlib`` rcParams override plus figure
defaults. Presets are data, not code paths, so the same plot call renders
identically on every machine with the same matplotlib version.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast


@dataclass(frozen=True)
class StylePreset:
    """One named visual style."""

    name: str
    description: str
    rc_params: dict[str, Any]
    figsize_in: tuple[float, float]
    dpi: int
    linewidth: float


_STYLES: dict[str, StylePreset] = {
    "paper": StylePreset(
        name="paper",
        description="Journal figure: serif, 10 pt, 3.5x2.6 in at 300 dpi.",
        rc_params={
            "font.family": "serif",
            "font.size": 10.0,
            "axes.labelsize": 10.0,
            "axes.titlesize": 10.0,
            "xtick.labelsize": 9.0,
            "ytick.labelsize": 9.0,
            "legend.fontsize": 9.0,
            "axes.linewidth": 0.8,
            "axes.grid": True,
            "grid.linewidth": 0.5,
            "grid.alpha": 0.4,
            "figure.dpi": 300,
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
        },
        figsize_in=(3.5, 2.6),
        dpi=300,
        linewidth=1.2,
    ),
    "journal": StylePreset(
        name="journal",
        description="Alias of paper (journal figure style).",
        rc_params={},
        figsize_in=(3.5, 2.6),
        dpi=300,
        linewidth=1.2,
    ),
    "dark": StylePreset(
        name="dark",
        description="Dark background for slides/terminals.",
        rc_params={
            "font.family": "sans-serif",
            "font.size": 11.0,
            "axes.labelsize": 11.0,
            "axes.titlesize": 11.0,
            "figure.facecolor": "#121212",
            "axes.facecolor": "#121212",
            "axes.edgecolor": "#bbbbbb",
            "axes.labelcolor": "#eeeeee",
            "text.color": "#eeeeee",
            "xtick.color": "#cccccc",
            "ytick.color": "#cccccc",
            "axes.grid": True,
            "grid.color": "#444444",
            "grid.linewidth": 0.5,
            "grid.alpha": 0.6,
            "legend.facecolor": "#1e1e1e",
            "legend.edgecolor": "#555555",
            "savefig.facecolor": "#121212",
            "savefig.bbox": "tight",
        },
        figsize_in=(6.4, 4.0),
        dpi=150,
        linewidth=1.6,
    ),
    "presentation": StylePreset(
        name="presentation",
        description="Large fonts and thick lines for slides.",
        rc_params={
            "font.family": "sans-serif",
            "font.size": 14.0,
            "axes.labelsize": 14.0,
            "axes.titlesize": 15.0,
            "xtick.labelsize": 12.0,
            "ytick.labelsize": 12.0,
            "legend.fontsize": 12.0,
            "axes.linewidth": 1.2,
            "axes.grid": True,
            "grid.linewidth": 0.7,
            "grid.alpha": 0.4,
            "savefig.bbox": "tight",
        },
        figsize_in=(8.0, 5.0),
        dpi=150,
        linewidth=2.0,
    ),
    "minimal": StylePreset(
        name="minimal",
        description="No grid, no top/right spines, light axes.",
        rc_params={
            "font.family": "sans-serif",
            "font.size": 10.0,
            "axes.labelsize": 10.0,
            "axes.titlesize": 10.0,
            "axes.linewidth": 0.8,
            "axes.grid": False,
            "xtick.labelsize": 9.0,
            "ytick.labelsize": 9.0,
            "legend.fontsize": 9.0,
            "legend.frameon": False,
            "savefig.bbox": "tight",
        },
        figsize_in=(5.0, 3.2),
        dpi=200,
        linewidth=1.2,
    ),
}

# "journal" is an alias, not a second preset: resolve it to "paper".
_STYLES["journal"] = StylePreset(
    name="journal",
    description="Alias of paper (journal figure style).",
    rc_params=dict(_STYLES["paper"].rc_params),
    figsize_in=_STYLES["paper"].figsize_in,
    dpi=_STYLES["paper"].dpi,
    linewidth=_STYLES["paper"].linewidth,
)

#: Public preset names, in display order.
STYLES: tuple[str, ...] = ("paper", "journal", "dark", "presentation", "minimal")


def get_style(name: str) -> StylePreset:
    """Return the preset for ``name`` or raise ``ValueError``."""
    try:
        return _STYLES[name]
    except KeyError as exc:
        raise ValueError(f"unknown plot style {name!r}; choose one of {', '.join(STYLES)}") from exc


def apply_style(name: str) -> StylePreset:
    """Apply a preset to the global ``matplotlib`` rcParams and return it.

    Each preset is applied against a clean baseline (``rcdefaults``) so a
    setting a preset omits cannot leak in from an earlier export in the
    same process — e.g. a ``dark`` export must not leave dark backgrounds
    on the next ``paper`` export.
    """
    import matplotlib

    preset = get_style(name)
    matplotlib.rcdefaults()
    matplotlib.rcParams.update(cast(Any, preset.rc_params))
    return preset
