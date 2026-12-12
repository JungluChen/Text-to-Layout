"""F2: every citation of the SQDMetal / Klimovich / Bell arXiv IDs must carry
the word "preprint" in the same sentence (or the same table row)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _checker():
    spec = importlib.util.spec_from_file_location(
        "check_preprint_labels", ROOT / "scripts" / "check_preprint_labels.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_preprint_labels_pass_on_repo() -> None:
    assert _checker().check(ROOT) == []


def test_bare_sqmetal_citation_fails(tmp_path: Path) -> None:
    _write(tmp_path, "docs/notes.md", "See Sommers et al., arXiv:2511.01220 for the method.\n")
    errors = _checker().check(tmp_path)
    assert len(errors) == 1
    assert "2511.01220" in errors[0]


def test_preprint_in_the_same_sentence_passes(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "docs/notes.md",
        "See Sommers et al., arXiv:2511.01220 (preprint, v2 2025-11-06).\n",
    )
    assert _checker().check(tmp_path) == []


def test_preprint_in_another_sentence_does_not_count(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "docs/notes.md",
        "SQDMetal is a preprint. See Sommers et al., arXiv:2511.01220 for the method.\n",
    )
    errors = _checker().check(tmp_path)
    assert len(errors) == 1
    assert "2511.01220" in errors[0]


def test_table_rows_are_checked_independently(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "docs/table.md",
        "| [sqdmetal_preprint](https://arxiv.org/html/2511.01220v2) | 9.993 |\n"
        "| [other](https://arxiv.org/abs/2610.23810) | 1.0 |\n",
    )
    errors = _checker().check(tmp_path)
    assert len(errors) == 1
    assert "2610.23810" in errors[0]


def test_bell_arxiv_needs_the_label_but_the_journal_citation_does_not(
    tmp_path: Path,
) -> None:
    _write(
        tmp_path,
        "docs/bell.md",
        "Bell, arXiv:2507.17039 (2025); journal version Phys. Rev. Applied 25, 014075 (2026).\n",
    )
    assert len(_checker().check(tmp_path)) == 1
    _write(
        tmp_path,
        "docs/bell.md",
        "Bell, Phys. Rev. Applied 25, 014075 (2026).\n",
    )
    assert _checker().check(tmp_path) == []


def test_archived_progress_logs_are_excluded(tmp_path: Path) -> None:
    """docs/progress/ is a historical record, not a curated citation."""
    _write(
        tmp_path,
        "docs/progress/evidence/2026-09-15-051619/report.md",
        "See Sommers et al., arXiv:2511.01220 for the method.\n",
    )
    assert _checker().check(tmp_path) == []
