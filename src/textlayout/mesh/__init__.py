"""3-D meshing preparation for optional full-chip solvers.

Names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`) so importing
this package does not load the classification/gmsh modules until one of them
is actually used.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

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

__getattr__ = lazy_getattr(
    {
        "GciResult": ("textlayout.mesh.classification", "GciResult"),
        "MeshClassification": ("textlayout.mesh.classification", "MeshClassification"),
        "MeshLabel": ("textlayout.mesh.classification", "MeshLabel"),
        "MeshSpec": ("textlayout.mesh.classification", "MeshSpec"),
        "MeshThresholds": ("textlayout.mesh.classification", "MeshThresholds"),
        "RegionRefinement": ("textlayout.mesh.classification", "RegionRefinement"),
        "build_ladder": ("textlayout.mesh.classification", "build_ladder"),
        "classify": ("textlayout.mesh.classification", "classify"),
        "richardson_gci": ("textlayout.mesh.classification", "richardson_gci"),
        "two_point_gci": ("textlayout.mesh.classification", "two_point_gci"),
        "export_gmsh_geo": ("textlayout.mesh.gmsh_export", "export_gmsh_geo"),
        "export_smoke_test_gmsh_geo": (
            "textlayout.mesh.gmsh_export",
            "export_smoke_test_gmsh_geo",
        ),
        "EXPECTED_GMSH_VERSION": ("textlayout.mesh.runtime", "EXPECTED_GMSH_VERSION"),
        "gmsh_identity": ("textlayout.mesh.runtime", "gmsh_identity"),
    },
    globals(),
)
