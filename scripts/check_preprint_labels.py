"""Fail on a bare preprint citation in the curated docs.

SQDMetal (arXiv:2511.01220) and Klimovich et al. (arXiv:2610.23810) are
preprints: any citation of either ID must carry the word "preprint" within
the same sentence (or the same table row). Bell 2025 (arXiv:2507.17039) has
a journal version (*Phys. Rev. Applied* 25, 014075 (2026)): cite the journal
version, and flag the arXiv ID as preprint whenever it is cited. A sentence
that cites only the journal version, with no arXiv ID, needs no label.

Scope: root ``*.md`` plus ``docs/``, ``examples/``, ``simulation/`` and
``benchmarks/`` (``*.md`` only). ``docs/progress/`` is excluded: it holds
archived run logs, a historical record rather than curated citations, and
rewriting history to satisfy a label rule would falsify the log. Stdlib
only; no solver is executed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: arXiv IDs whose every citation must carry the word "preprint" nearby.
ARXIV_IDS = ("2511.01220", "2610.23810", "2507.17039")
_ID_PATTERN = re.compile(r"(2511\.01220|2610\.23810|2507\.17039)")

_SCAN_DIRS = ("docs", "examples", "simulation", "benchmarks")
#: Archived run logs, not curated citations (see module docstring).
_EXCLUDED_PREFIXES = (("docs", "progress"),)


def _markdown_files(root: Path) -> list[Path]:
    files = sorted(root.glob("*.md"))
    for base in _SCAN_DIRS:
        files.extend(sorted((root / base).rglob("*.md")))
    kept: list[Path] = []
    for path in files:
        rel = path.relative_to(root)
        if any(rel.parts[: len(prefix)] == prefix for prefix in _EXCLUDED_PREFIXES):
            continue
        kept.append(path)
    return kept


def _split_sentences(paragraph: str) -> list[str]:
    """Split on a sentence terminator followed by whitespace.

    The period inside an arXiv ID ("2511.01220") is never followed by
    whitespace, so it cannot split the citation's own sentence.
    """
    return [part for part in re.split(r"(?<=[.!?])\s+", paragraph) if part.strip()]


def _units(text: str) -> list[tuple[int, str]]:
    """(line_number, unit) pairs: a table row is its own unit; otherwise the
    sentences of each paragraph (consecutive non-empty lines)."""
    units: list[tuple[int, str]] = []
    paragraph: list[tuple[int, str]] = []

    def flush() -> None:
        nonlocal paragraph
        if not paragraph:
            return
        joined = " ".join(line for _, line in paragraph)
        first_line = paragraph[0][0]
        for sentence in _split_sentences(joined):
            units.append((first_line, sentence))
        paragraph = []

    for number, line in enumerate(text.split("\n"), start=1):
        stripped = line.strip()
        if not stripped:
            flush()
        elif stripped.startswith("|"):
            flush()
            units.append((number, line))
        else:
            paragraph.append((number, line))
    flush()
    return units


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for path in _markdown_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            errors.append(f"{path.relative_to(root)}: unreadable ({exc})")
            continue
        for line_number, unit in _units(text):
            for match in _ID_PATTERN.finditer(unit):
                if "preprint" not in unit.lower():
                    snippet = unit.strip()
                    if len(snippet) > 160:
                        snippet = snippet[:157] + "..."
                    errors.append(
                        f"{path.relative_to(root)}:{line_number}: bare citation of "
                        f"arXiv:{match.group(1)} without 'preprint' in the same "
                        f"sentence/row: {snippet}"
                    )
    return errors


def main() -> int:
    errors = check()
    if errors:
        print("Preprint-label audit FAILED:")
        for error in errors:
            print(f"::error::{error}")
        return 1
    count = len(_markdown_files(ROOT))
    print(f"Preprint-label audit passed: {count} Markdown files scanned.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
