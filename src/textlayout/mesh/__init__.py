"""3-D meshing preparation for optional full-chip solvers."""

from textlayout.mesh.classification import (
    GciResult,
    MeshClassification,
    MeshLabel,
    MeshSpec,
    MeshThresholds,
    RegionRefinement,
    build_ladder,
    classify,
    richardson_gci,
    two_point_gci,
)
from textlayout.mesh.gmsh_export import export_gmsh_geo, export_smoke_test_gmsh_geo
from textlayout.mesh.runtime import EXPECTED_GMSH_VERSION, gmsh_identity

__all__ = [
    "EXPECTED_GMSH_VERSION",
    "GciResult",
    "MeshClassification",
    "MeshLabel",
    "MeshSpec",
    "MeshThresholds",
    "RegionRefinement",
    "build_ladder",
    "classify",
    "export_gmsh_geo",
    "export_smoke_test_gmsh_geo",
    "gmsh_identity",
    "richardson_gci",
    "two_point_gci",
]
