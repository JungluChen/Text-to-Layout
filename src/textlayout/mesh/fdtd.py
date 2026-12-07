"""MeshSpec -> openEMS FDTD grid translation.

The desktop Mesh panel and the CLI ``mesh`` commands let the user pick a
coarse/medium/fine preset or an exact cell size; until this module existed
that choice only drove the Gmsh (Palace) path, while the openEMS Octave
driver built its FDTD grid from geometry-derived rules and never saw the
spec. :func:`fdtd_grid_from_spec` is the single translation both paths
share, so the grid a simulation runs on is a pure function of the spec
the user set — traceable from the panel, through the prepared
``openems_model.json`` (which records spec + grid + classification),
into the ``SmoothMeshLines`` calls in ``openems_model.m``.

Rules (theory chapter 19; the spec is adopted, never silently repaired):

- The spec's uniform cell size governs the fine region (near metal /
  feature, where the field lives). A spec that is coarser than the
  geometry edge rule (gap/3, width/4) meshes as specified — coarse —
  and :func:`~textlayout.mesh.classify` labels it so, with a warning
  here saying the edge will be under-resolved. Silently refining it
  would run a different mesh than the one the user asked for.
- Coarse and air regions never use a cell finer than the fine region:
  ``coarse = max(coarse_default, cell)``, ``air = max(air_default,
  cell)``. A fine spec therefore refines only the fine region instead
  of exploding the cell count across the whole domain.
- Anisotropic per-axis sizes are rejected, exactly as
  :meth:`~textlayout.mesh.MeshSpec.to_controls` rejects them for Gmsh:
  the FDTD grid here is scalar per region, so discarding an axis size
  would mesh something other than what was requested.
- Cells below 0.5 um are adopted as specified but warned about: at that
  size the CFL timestep is femtoseconds and a converged run is hours
  long. The warning is recorded, not a silent clamp.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from textlayout.mesh.classification import MeshSpec

MIN_CELL_WARNING_UM = 0.5
"""Below this cell size a warning is recorded (CFL timestep cost)."""


class FdtdGrid(BaseModel):
    """FDTD grid resolutions (um) derived from one :class:`MeshSpec`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fine_um: float = Field(gt=0)
    """Cell size in the fine region (near metal / feature). Equals the spec cell."""
    coarse_um: float = Field(gt=0)
    """Cell size away from the feature; never finer than ``fine_um``."""
    air_um: float = Field(gt=0)
    """Cell size in the air / far region; never finer than ``fine_um``."""
    edge_rule_um: float | None = Field(default=None, gt=0)
    """Geometry edge-resolution rule (gap/3, width/4) the spec was compared against."""
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return self.model_dump(mode="json")


def cpw_fdtd_defaults(
    width_um: float, gap_um: float, length_um: float
) -> tuple[float, float, float]:
    """Geometry-derived grid defaults for the CPW openEMS renderer.

    Returns ``(edge_rule_um, coarse_default_um, air_default_um)`` using
    the exact formulas the renderer used before MeshSpec existed, so a
    run prepared without a spec renders byte-identical output:

    - edge rule: ``max(0.5, min(gap/3, width/4))`` (edge singularity)
    - coarse: ``max(10, min(40, length/20))`` (along the line)
    - air: 300 um (wavelength-scale far region)
    """
    edge_rule = max(0.5, min(gap_um / 3.0, width_um / 4.0))
    coarse_default = max(10.0, min(40.0, length_um / 20.0))
    return edge_rule, coarse_default, 300.0


def fdtd_grid_from_spec(
    spec: MeshSpec,
    *,
    coarse_default_um: float,
    air_default_um: float,
    edge_rule_um: float | None = None,
) -> FdtdGrid:
    """Translate a :class:`MeshSpec` into FDTD grid resolutions (um).

    ``coarse_default_um`` / ``air_default_um`` are the component's
    geometry-derived defaults for the regions away from the feature;
    ``edge_rule_um`` is the geometry edge-resolution rule the spec's
    cell is compared against (for the warning only).
    """
    for axis, size in (
        ("x", spec.cell_size_x_um),
        ("y", spec.cell_size_y_um),
        ("z", spec.cell_size_z_um),
    ):
        if size is not None and abs(size - spec.cell_size_um) > 1e-9:
            raise ValueError(
                f"Anisotropic mesh: cell_size_{axis}_um={size:g} um differs "
                f"from the uniform cell {spec.cell_size_um:g} um. The FDTD "
                "grid takes scalar sizes per region; set the per-axis sizes "
                "equal to the uniform cell or leave them unset."
            )
    if coarse_default_um <= 0 or air_default_um <= 0:
        raise ValueError("FDTD grid defaults must be positive")
    fine = spec.cell_size_um
    warnings: list[str] = []
    if edge_rule_um is not None and fine > edge_rule_um:
        warnings.append(
            f"Cell {fine:g} um is coarser than the geometry edge rule "
            f"({edge_rule_um:g} um = min(gap/3, width/4)): the FDTD edge "
            "will be under-resolved — classification caps at coarse."
        )
    if fine < MIN_CELL_WARNING_UM:
        warnings.append(
            f"Cell {fine:g} um is below {MIN_CELL_WARNING_UM:g} um: the CFL "
            "timestep is femtoseconds and a converged run will be very long."
        )
    return FdtdGrid(
        fine_um=fine,
        coarse_um=max(coarse_default_um, fine),
        air_um=max(air_default_um, fine),
        edge_rule_um=edge_rule_um,
        warnings=tuple(warnings),
    )


__all__ = ["FdtdGrid", "MIN_CELL_WARNING_UM", "cpw_fdtd_defaults", "fdtd_grid_from_spec"]
