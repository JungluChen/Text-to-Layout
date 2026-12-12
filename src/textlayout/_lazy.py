"""Shared lazy-import helper (PEP 562) for package ``__init__`` modules.

``import textlayout`` used to pull the whole solver/research stack into the
interpreter before any window or CLI command could run (~26 s on the
reference VM; see ``docs/`` startup profile, 2026-12-07). The package
``__init__`` modules therefore export their public names lazily: the name
is resolved — and the defining submodule imported — on first attribute
access only. Importing the package itself stays cheap; behaviour for
callers is unchanged (``from textlayout import LayoutSpec`` still works,
it just pays the import cost at that point instead of at package import).

Usage in a package ``__init__.py``::

    from textlayout._lazy import lazy_getattr

    __getattr__ = lazy_getattr(
        {
            "LayoutSpec": ("textlayout.schemas.dsl.base", "LayoutSpec"),
        },
        globals(),
    )

The mapping values are ``(module, attribute)`` pairs. Resolved names are
cached in the package namespace, so the submodule import happens once.
Names that are real functions defined in the ``__init__`` itself (e.g. a
composition-root builder) must do their heavy imports locally instead of
relying on this helper — a bare global reference inside such a function
does *not* go through module ``__getattr__``.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping
from typing import Any


def lazy_getattr(
    mapping: Mapping[str, tuple[str, str]],
    namespace: dict[str, Any],
) -> Callable[[str], Any]:
    """Build a PEP 562 module ``__getattr__`` from a name → module map."""

    def __getattr__(name: str) -> Any:
        target = mapping.get(name)
        if target is None:
            raise AttributeError(
                f"module {namespace.get('__name__', '?')!r} has no attribute {name!r}"
            )
        module = importlib.import_module(target[0])
        value = getattr(module, target[1])
        namespace[name] = value
        return value

    return __getattr__
