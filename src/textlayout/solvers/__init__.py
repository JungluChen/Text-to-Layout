"""Shared external-solver adapter contracts.

Names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`): importing
this package must not load the Palace backend — ``solvers.palace`` imports
``simulation.runners``, which imports ``solvers.base``, so an eager import
here is a circular import waiting for the wrong entry point (it only worked
before because the eager ``simulation`` package happened to initialise
``runners`` first).
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = [
    "JosephsonCircuitsAdapter",
    "PalaceBackend",
    "QedaAdapter",
    "SolverAdapter",
    "SolverExecution",
    "run_subprocess",
]

__getattr__ = lazy_getattr(
    {
        "SolverAdapter": ("textlayout.solvers.base", "SolverAdapter"),
        "SolverExecution": ("textlayout.solvers.base", "SolverExecution"),
        "run_subprocess": ("textlayout.solvers.base", "run_subprocess"),
        "JosephsonCircuitsAdapter": (
            "textlayout.solvers.josephsoncircuits",
            "JosephsonCircuitsAdapter",
        ),
        "PalaceBackend": ("textlayout.solvers.palace", "PalaceBackend"),
        "QedaAdapter": ("textlayout.solvers.qeda_adapter", "QedaAdapter"),
    },
    globals(),
)
