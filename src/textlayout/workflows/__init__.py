"""Application-layer workflows (use cases).

Workflow names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`):
importing this package must not pull in the simulation stack — the
``from_text`` workflow is what drags in ``simulation`` → ``solvers.palace``,
and most callers only need one workflow at a time.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = ["FromTextResult", "FromTextWorkflow", "GenerateResult", "GenerateWorkflow"]

__getattr__ = lazy_getattr(
    {
        "FromTextResult": ("textlayout.workflows.from_text", "FromTextResult"),
        "FromTextWorkflow": ("textlayout.workflows.from_text", "FromTextWorkflow"),
        "GenerateResult": ("textlayout.workflows.generate", "GenerateResult"),
        "GenerateWorkflow": ("textlayout.workflows.generate", "GenerateWorkflow"),
    },
    globals(),
)
