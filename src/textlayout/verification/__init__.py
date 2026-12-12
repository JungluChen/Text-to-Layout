"""Verification: structured design-rule + geometry checks before export.

The IC-layout safety gate. Mirrors Text-to-CAD's "validate before you trust the
artifact" loop, specialised for design rules.

Names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`) so importing
this package does not load the verifier until it is actually used.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = [
    "Check",
    "CheckStatus",
    "VerificationContext",
    "VerificationReport",
    "Verifier",
    "default_verifier",
]

__getattr__ = lazy_getattr(
    {
        "VerificationContext": (
            "textlayout.verification.context",
            "VerificationContext",
        ),
        "Check": ("textlayout.verification.report", "Check"),
        "CheckStatus": ("textlayout.verification.report", "CheckStatus"),
        "VerificationReport": ("textlayout.verification.report", "VerificationReport"),
        "Verifier": ("textlayout.verification.verifier", "Verifier"),
        "default_verifier": ("textlayout.verification.verifier", "default_verifier"),
    },
    globals(),
)
