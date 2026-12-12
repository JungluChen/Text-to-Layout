"""textlayout — natural-language-driven IC layout generation.

A clean-architecture framework that turns a typed Layout DSL into validated,
exportable IC geometry. The AI never writes GDS: it emits DSL, and this
deterministic core turns DSL into geometry, runs design-rule validation, and
exports to GDS / SVG / JSON.

This module's :func:`build_default_workflow` is the *composition root* — the one
place that wires concrete adapters to abstract ports via dependency injection.
Everything else receives its collaborators through constructors.

Importing this package is intentionally cheap: the public names below are
resolved lazily (PEP 562, see :mod:`textlayout._lazy`) so that ``import
textlayout`` does not pull in the solver, research, or generator stacks.
Heavy modules load on first use only — the desktop workbench, for example,
only needs the snapshot and the CAD canvas at launch. ``build_default_workflow``
and :func:`build_from_text_workflow` import their collaborators locally for
the same reason.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from textlayout._lazy import lazy_getattr

if TYPE_CHECKING:  # pragma: no cover - annotations only; runtime names are lazy
    from textlayout.generators.registry import GeneratorRegistry
    from textlayout.knowledge.technology_library import TechnologyLibrary
    from textlayout.workflows.from_text import FromTextWorkflow
    from textlayout.workflows.generate import GenerateWorkflow

__all__ = [
    "DSL_VERSION",
    "FromTextResult",
    "FromTextWorkflow",
    "GenerateResult",
    "GenerateWorkflow",
    "GeneratorRegistry",
    "GeometryEngine",
    "LayoutSpec",
    "TechnologyLibrary",
    "VerificationReport",
    "__version__",
    "build_default_workflow",
    "build_from_text_workflow",
]

__getattr__ = lazy_getattr(
    {
        "DSL_VERSION": ("textlayout.schemas.dsl.base", "DSL_VERSION"),
        "FromTextResult": ("textlayout.workflows.from_text", "FromTextResult"),
        "FromTextWorkflow": ("textlayout.workflows.from_text", "FromTextWorkflow"),
        "GenerateResult": ("textlayout.workflows.generate", "GenerateResult"),
        "GenerateWorkflow": ("textlayout.workflows.generate", "GenerateWorkflow"),
        "GeneratorRegistry": ("textlayout.generators.registry", "GeneratorRegistry"),
        "GeometryEngine": ("textlayout.geometry.engine", "GeometryEngine"),
        "LayoutSpec": ("textlayout.schemas.dsl.base", "LayoutSpec"),
        "TechnologyLibrary": (
            "textlayout.knowledge.technology_library",
            "TechnologyLibrary",
        ),
        "VerificationReport": ("textlayout.verification.report", "VerificationReport"),
    },
    globals(),
)


def _distribution_version() -> str:
    """Single source of truth: the installed distribution's own metadata.

    A hardcoded literal here silently drifts from `[project] version` in
    pyproject.toml -- it had, by a full minor release -- and `textlayout
    --version` then misreports the wheel it came from.
    """
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _version

    try:
        return _version("text-to-gds")
    except PackageNotFoundError:  # pragma: no cover - source tree, not installed
        return "0.0.0+unknown"


__version__ = _distribution_version()


def build_default_workflow(
    *,
    registry: GeneratorRegistry | None = None,
    technologies: TechnologyLibrary | None = None,
) -> GenerateWorkflow:
    """Compose a ready-to-use :class:`GenerateWorkflow` from built-in adapters.

    Optional ``registry``/``technologies`` overrides let callers (and tests)
    inject custom generators or PDKs without touching the wiring.
    """
    from textlayout.exporters import default_exporters
    from textlayout.generators.registry import default_registry
    from textlayout.geometry.engine import GeometryEngine
    from textlayout.knowledge.technology_library import default_technology_library
    from textlayout.verification.verifier import default_verifier
    from textlayout.workflows.generate import GenerateWorkflow

    registry = registry or default_registry()
    technologies = technologies or default_technology_library()
    engine = GeometryEngine(registry=registry, technologies=technologies)
    return GenerateWorkflow(
        engine=engine,
        verifier=default_verifier(),
        exporters=default_exporters(),
    )


def build_from_text_workflow(
    *,
    registry: GeneratorRegistry | None = None,
    technologies: TechnologyLibrary | None = None,
) -> FromTextWorkflow:
    """Compose the prompt → closed-loop workflow on top of the default core."""
    from textlayout.workflows.from_text import FromTextWorkflow

    return FromTextWorkflow(build_default_workflow(registry=registry, technologies=technologies))
