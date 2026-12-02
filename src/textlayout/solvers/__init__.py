"""Shared external-solver adapter contracts."""

from textlayout.solvers.base import SolverAdapter, SolverExecution, run_subprocess
from textlayout.solvers.josephsoncircuits import JosephsonCircuitsAdapter
from textlayout.solvers.palace import PalaceBackend
from textlayout.solvers.qeda_adapter import QedaAdapter

__all__ = [
    "JosephsonCircuitsAdapter",
    "PalaceBackend",
    "QedaAdapter",
    "SolverAdapter",
    "SolverExecution",
    "run_subprocess",
]
