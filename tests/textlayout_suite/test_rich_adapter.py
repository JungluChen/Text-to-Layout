"""Rich typed adapter: absent-tool honesty, visualization execution, reference.

The deterministic tests run without Rich installed: they exercise
the missing-module path, the strict Rich text-render parser on
canned strings and the retained real file, the divergence-theorem
volume and triangle-area recomputation, the predeclared geometry
truth, and the adapter's run path behind fake ``rich`` /
``rich.console`` / ``rich.table`` / ``rich.panel`` modules whose
Console renders the retained real text layout. The live test runs
the adapter against the real pinned Rich 15.0.0; it runs whenever
the pinned package is importable and skips (never fails) when it
is absent -- Rich is in the repo's ``viz`` optional extra and
locked at 15.0.0 in ``uv.lock``, so CI installs it via
``uv sync --frozen --dev --all-extras`` and the live test runs
there (unlike Plotly's, which is not in any extra and skips in CI).
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import sys
import types
from dataclasses import replace
from pathlib import Path
from typing import Any, TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    ToolProbeSpec,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.rich_adapter import (
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_BOUNDS_XYZ_UM,
    BOX_N_CELLS,
    BOX_N_POINTS,
    BOX_POINTS,
    BOX_TRIANGLES,
    BOX_VOLUME_UM3,
    COMPONENT_NAME,
    GATE_MAX_REL_BOX_ERROR,
    GATE_MAX_REL_REREAD_ERROR,
    MARKDOWN_IT_VERSION,
    MDURL_VERSION,
    PANEL_SUMMARY,
    PYGMENTS_VERSION,
    RICH_ENV_VAR,
    RICH_PIN,
    RICH_SDIST_SHA256,
    RICH_TARBALL_SHA256,
    RICH_VERSION,
    RICH_WHEEL_SHA256,
    TABLE_LABELS,
    TEXT_FILE,
    RichAdapter,
    assess_rich_run,
    default_input,
    discover_rich,
    gate_results,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_sha,
    mesh_volume_um3,
    parse_rich_text,
    rich_available,
    rich_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-05-060042"
RETAINED_RUN = EVIDENCE_DIR / "rich_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "rich_smoke_input.json"
RETAINED_TEXT = EVIDENCE_DIR / "RichProbe.txt"

REAL_TEXT_SHA256 = "0822a52260ed40093fb2d51c04a1b651e40b4b1183d7544a59b2b0bc6943361a"
REAL_MESH_SHA256 = "d1ac795830612e3ef1ad8967bc0e2cbeca3a7cab12ef4ad88261241f068d26d4"

#: The retained mesh's points and triangles, in file order.
EXPECTED_POINTS = list(BOX_POINTS)
EXPECTED_TRIANGLES = list(BOX_TRIANGLES)

#: Minimal RichProbe text render carrying a tetrahedron's numbers:
#: points (0,0,0), (60,0,0), (0,50,0), (0,0,10). Volume
#: |det|/6 = 5000.0 um^3; faces 1500 + 300 + 250 + 1550 =
#: 3600.0 um^2. The panel summary is the probe's fixed string.
TETRA_TEXT = (
    "                     RichProbe                      \n"
    "┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓\n"
    "┃ Quantity     ┃ Value                             ┃\n"
    "┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩\n"
    "│ Volume (µm³) │ 5000.0                            │\n"
    "│ Area (µm²)   │ 3600.0                            │\n"
    "│ Bounds (µm)  │ (0.0, 60.0, 0.0, 50.0, 0.0, 10.0) │\n"
    "│ Points       │ 4                                 │\n"
    "│ Cells        │ 4                                 │\n"
    "└──────────────┴───────────────────────────────────┘\n"
    "╭───────────────────────────────── RichProbe ──────────────────────────────────╮\n"
    "│ Box (0, 0, 0)–(60, 50, 10) µm; 8 points, 12 triangles                        │\n"
    "╰──────────────────────────────────────────────────────────────────────────────╯\n"
)


def _neutralize_rich_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Rich discovery surface for hermetic tests.

    Rich is discovered from ``TEXTLAYOUT_RICH`` and from the
    importable ``rich`` package. Both are neutralized here; the
    hermetic tests below must not depend on a Rich install that
    happens to be installed on the machine running the suite.
    ``sys.modules["rich"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    The ``rich.console`` / ``rich.table`` / ``rich.panel``
    submodules are neutralized too, so no cached submodule can
    leak into the absent path.
    """

    monkeypatch.delenv(RICH_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "rich", None)
    monkeypatch.setitem(sys.modules, "rich.console", None)
    monkeypatch.setitem(sys.modules, "rich.table", None)
    monkeypatch.setitem(sys.modules, "rich.panel", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``RichAdapter.prepare``."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="RichProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _retained_run_record() -> dict[str, Any]:
    """The retained ``rich_run.json`` record, freshly parsed."""

    return json.loads(RETAINED_RUN.read_text(encoding="utf-8"))


def _gate_kwargs(**overrides: Any) -> dict[str, Any]:
    """Keyword arguments for :func:`gate_results` on the real run."""

    kwargs: dict[str, Any] = {
        "rich_version": "15.0.0",
        "rich_volume_um3": BOX_VOLUME_UM3,
        "rich_area_um2": BOX_AREA_UM2,
        "rich_bounds_um": BOX_BOUNDS_XYZ_UM,
        "rich_n_points": BOX_N_POINTS,
        "rich_n_cells": BOX_N_CELLS,
        "reread_text_volume_um3": BOX_VOLUME_UM3,
        "reread_text_area_um2": BOX_AREA_UM2,
        "reread_text_bounds_um": BOX_BOUNDS_XYZ_UM,
        "reread_text_n_points": BOX_N_POINTS,
        "reread_text_n_cells": BOX_N_CELLS,
        "reread_text_title_present": True,
        "reread_text_panel_present": True,
        "reread_text_panel_summary_present": True,
        "reread_text_row_count": 5,
        "text_bytes": 1431,
    }
    kwargs.update(overrides)
    return kwargs


# --- Fake Rich stack (C4, deterministic, no real Rich) -----------------------

#: Source of the fake ``rich`` package written on disk by
#: :func:`_fake_isolated_rich_package`. The fake mirrors the real
#: 15.0.0 semantics the adapter depends on: ``Console`` records
#: printed tables/panels and ``export_text`` renders them in the
#: same layout shape as the real render (title line, heavy-border
#: header row, light-border data rows, panel with the summary
#: line). When ``_WRONG`` is set, the rendered Volume row reads
#: 1.0 while the recorded table still holds the correct number --
#: the re-read then disagrees with the Rich numbers and the gates
#: fail. The fake package sets ``__version__`` so the adapter's
#: version read succeeds without distribution metadata; the real
#: Rich 15.0.0 defines no ``__version__`` attribute (the adapter
#: reads it from metadata in that case, and honours a present
#: ``__version__`` for older/newer releases and test fakes).
_FAKE_INIT_SRC = '''"""Fake isolated rich package."""

__version__ = "{version}"
'''

_FAKE_TABLE_SRC = '''"""Fake rich.table."""

from __future__ import annotations


class Table:
    """Fake ``rich.table.Table`` recording rows for the fake Console."""

    def __init__(self, title=None, show_header=True, header_style=None, **kwargs):
        _ = (show_header, header_style, kwargs)
        self.title = title
        self.columns = []
        self.rows = []

    def add_column(self, name, **kwargs):
        _ = kwargs
        self.columns.append(name)

    def add_row(self, *cells):
        self.rows.append([str(cell) for cell in cells])
'''

_FAKE_PANEL_SRC = '''"""Fake rich.panel."""

from __future__ import annotations


class Panel:
    """Fake ``rich.panel.Panel`` holding text and a title."""

    def __init__(self, text, title=None, **kwargs):
        _ = kwargs
        self.text = str(text)
        self.title = title
'''

_FAKE_CONSOLE_SRC = '''"""Fake rich.console backed by the recorded table/panel."""

from __future__ import annotations

_WRONG = {wrong!r}


class Console:
    """Fake ``rich.console.Console`` rendering recorded items as text."""

    last_kwargs = {}

    def __init__(self, record=True, width=80, color_system=None, file=None, **kwargs):
        _ = (record, kwargs)
        # Record the call's keyword arguments (notably
        # legacy_windows) so tests can assert what the adapter
        # asked for; the render itself ignores them.
        Console.last_kwargs = dict(kwargs)
        self._width = width
        self._file = file
        self._items = []

    def print(self, item):
        self._items.append(item)

    def export_text(self):
        lines = []
        for item in self._items:
            if item.__class__.__name__ == "Table":
                lines.append(f"{item.title:^{self._width}}")
                lines.append("┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓")
                lines.append("┃ Quantity     ┃ Value                             ┃")
                lines.append("┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩")
                for label, value in item.rows:
                    if _WRONG and label.startswith("Volume"):
                        value = "1.0"
                    lines.append(f"│ {label:<12} │ {value:<33} │")
                lines.append("└──────────────┴───────────────────────────────────┘")
            elif item.__class__.__name__ == "Panel":
                lines.append(f"╭{'─' * 33} {item.title} {'─' * 33}╮")
                lines.append(f"│ {item.text:<76} │")
                lines.append("╰" + "─" * 78 + "╯")
        return "\\n".join(lines) + "\\n"
'''


def _fake_isolated_rich_package(
    root: Path, *, version: str = "15.0.0", wrong: bool = False
) -> Path:
    """Write a fake isolated Rich package on disk under ``root``.

    The fake package implements ``rich.console`` / ``rich.table`` /
    ``rich.panel`` with a ``Console`` that renders the recorded
    table and panel in the same layout shape as the real render.
    When ``wrong`` is set, the rendered Volume row reads 1.0 while
    the recorded table still holds the correct number, so the
    adapter's re-read disagrees with its own Rich numbers.
    """

    pkg_dir = root / "rich"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text(
        _FAKE_INIT_SRC.replace("{version}", version), encoding="utf-8"
    )
    (pkg_dir / "table.py").write_text(_FAKE_TABLE_SRC, encoding="utf-8")
    (pkg_dir / "panel.py").write_text(_FAKE_PANEL_SRC, encoding="utf-8")
    (pkg_dir / "console.py").write_text(
        _FAKE_CONSOLE_SRC.replace("{wrong!r}", repr(wrong)), encoding="utf-8"
    )
    return root


def _install_fake_rich(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> dict[str, types.ModuleType]:
    """Install fake ``rich`` / ``rich.console`` / ``rich.table`` / ``rich.panel``.

    The fake package is written on disk by
    :func:`_fake_isolated_rich_package` (the single implementation
    also used by the P2 on-disk tests) and then loaded into
    ``sys.modules`` from those files, so the C4 and P2 fakes can
    never drift apart.
    """

    root = _fake_isolated_rich_package(tmp_path / "fake-rich", wrong=wrong)
    pkg_dir = root / "rich"
    # The adapter inserts the discovered location on sys.path; keep
    # that mutation test-local by snapshotting the list for
    # monkeypatch to restore. Without this, the on-disk stub package
    # would shadow the real Rich in later tests -- including the
    # live test, which must run the real 15.0.0.
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("rich")
    fake.__version__ = "15.0.0"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "rich", loader=None, origin=str(pkg_dir / "__init__.py")
    )
    fake.__path__ = [str(pkg_dir)]
    fake.__file__ = str(pkg_dir / "__init__.py")
    monkeypatch.setitem(sys.modules, "rich", fake)
    modules: dict[str, types.ModuleType] = {"rich": fake}
    for name in ("console", "table", "panel"):
        spec = importlib.util.spec_from_file_location(f"rich.{name}", pkg_dir / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[f"rich.{name}"] = module
        spec.loader.exec_module(module)
        monkeypatch.setitem(sys.modules, f"rich.{name}", module)
        modules[f"rich.{name}"] = module
    return modules


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_rich_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[96]
    assert spec.modules == ("rich",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 96)
    spec = ToolProbeSpec(target_id=96, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(RICH_ENV_VAR, raising=False)
    _install_fake_rich(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 96)
    probe = probe_target(target, load_probe_specs()[96], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = RichAdapter()
    assert adapter.name == "rich"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_rich_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_rich_discovery(monkeypatch)
    assert discover_rich() is None
    assert rich_version() is None
    assert rich_available() is False
    adapter = RichAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "rich"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "rich_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_rich_version"] == RICH_VERSION
    assert evidence["wheel_sha256"] == RICH_WHEEL_SHA256
    assert evidence["source_pin"] == RICH_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_rich_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = RichAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_rich_discovery(monkeypatch)
    orphan = SimulationResult(status="prepared", solver="rich", readiness_level=2, reason="no dir")
    result = RichAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_with_failing_render_is_failed_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A render that raises must fail gracefully, not crash."""

    monkeypatch.delenv(RICH_ENV_VAR, raising=False)
    fakes = _install_fake_rich(monkeypatch, tmp_path)
    console_cls = fakes["rich.console"].Console

    def _export_text_raises(self: Any) -> str:
        raise RuntimeError("fake render exploded")

    monkeypatch.setattr(console_cls, "export_text", _export_text_raises)
    adapter = RichAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "rich terminal-rendering probe failed" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Exact reference (source-backed geometric comparison) --------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_N_POINTS == 8
    assert BOX_N_CELLS == 12
    assert BOX_VOLUME_UM3 == pytest.approx(30000.0)
    assert BOX_AREA_UM2 == pytest.approx(8200.0)
    assert BOX_BOUNDS_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_BOUNDS_XYZ_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert COMPONENT_NAME == "RichProbe"
    assert TEXT_FILE == "RichProbe.txt"
    assert PANEL_SUMMARY == "Box (0, 0, 0)–(60, 50, 10) µm; 8 points, 12 triangles"
    assert TABLE_LABELS == (
        "Volume (µm³)",
        "Area (µm²)",
        "Bounds (µm)",
        "Points",
        "Cells",
    )
    assert RICH_VERSION == "15.0.0"
    assert RICH_PIN == "6ac483cbea39cab124dfd3483bba70ffafb71050"
    assert RICH_WHEEL_SHA256 == ("33bd4ef74232fb73fe9279a257718407f169c09b78a87ad3d296f548e27de0bb")
    assert RICH_SDIST_SHA256 == ("edd07a4824c6b40189fb7ac9bc4c52536e9780fbbfbddf6f1e2502c31b068c36")
    assert RICH_TARBALL_SHA256 == (
        "5e79a8738b4e4e552291253c69e32c695de38f24400b137b119d54385234526a"
    )
    assert MARKDOWN_IT_VERSION == "4.3.0"
    assert PYGMENTS_VERSION == "2.21.0"
    assert MDURL_VERSION == "0.1.2"
    assert GATE_MAX_REL_BOX_ERROR == 1e-9
    assert GATE_MAX_REL_REREAD_ERROR == 1e-9
    assert mesh_volume_um3(list(BOX_POINTS), list(BOX_TRIANGLES)) == pytest.approx(30000.0)
    assert mesh_area_um2(list(BOX_POINTS), list(BOX_TRIANGLES)) == pytest.approx(8200.0)
    assert mesh_bounds_um(list(BOX_POINTS)) == BOX_BOUNDS_XYZ_UM
    assert mesh_sha(list(BOX_POINTS), list(BOX_TRIANGLES)) == REAL_MESH_SHA256


def test_retained_input_parses_as_default_input() -> None:
    data = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert data == default_input().model_dump(mode="json")


def test_text_parser_reads_retained_text() -> None:
    parsed = parse_rich_text(RETAINED_TEXT.read_text(encoding="utf-8"))
    assert parsed["volume_um3"] == pytest.approx(BOX_VOLUME_UM3)
    assert parsed["area_um2"] == pytest.approx(BOX_AREA_UM2)
    assert tuple(parsed["bounds_um"]) == BOX_BOUNDS_XYZ_UM
    assert parsed["n_points"] == BOX_N_POINTS
    assert parsed["n_cells"] == BOX_N_CELLS
    assert parsed["title_present"] is True
    assert parsed["panel_present"] is True
    assert parsed["panel_summary_present"] is True
    assert parsed["row_count"] == 5


def test_text_parser_reads_tetrahedron_text() -> None:
    parsed = parse_rich_text(TETRA_TEXT)
    assert parsed["volume_um3"] == pytest.approx(5000.0)
    assert parsed["area_um2"] == pytest.approx(3600.0)
    assert tuple(parsed["bounds_um"]) == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert parsed["n_points"] == 4
    assert parsed["n_cells"] == 4


def test_text_parser_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="no RichProbe table title line"):
        parse_rich_text("this is not a rich table\n")


def test_text_parser_rejects_truncated() -> None:
    # Dropping the three panel lines keeps the title and all five
    # table rows but removes the panel summary.
    lines = RETAINED_TEXT.read_text(encoding="utf-8").splitlines(keepends=True)
    with pytest.raises(ValueError, match="no RichProbe panel summary line"):
        parse_rich_text("".join(lines[:-3]))


def test_text_parser_rejects_wrong_title() -> None:
    wrong = RETAINED_TEXT.read_text(encoding="utf-8").replace("RichProbe", "OtherTitle")
    with pytest.raises(ValueError, match="no RichProbe table title line"):
        parse_rich_text(wrong)


def test_text_parser_rejects_missing_row() -> None:
    lines = RETAINED_TEXT.read_text(encoding="utf-8").splitlines(keepends=True)
    missing = "".join(line for line in lines if "Cells" not in line)
    with pytest.raises(ValueError, match="missing table rows"):
        parse_rich_text(missing)


def test_text_parser_rejects_non_finite_values() -> None:
    broken = RETAINED_TEXT.read_text(encoding="utf-8").replace("30000.0", "nan")
    with pytest.raises(ValueError, match="not finite"):
        parse_rich_text(broken)


def test_text_parser_rejects_repeated_row() -> None:
    text = RETAINED_TEXT.read_text(encoding="utf-8")
    volume_line = next(line for line in text.splitlines() if "Volume" in line)
    with pytest.raises(ValueError, match="repeats table row"):
        parse_rich_text(text + volume_line + "\n")


# --- Gates (REAL_GATES) ------------------------------------------------------


def test_gate_results_match_real_run() -> None:
    gates = gate_results(**_gate_kwargs())
    assert len(gates) == 18
    assert all(gates.values())


def test_gate_results_reject_a_wrong_volume() -> None:
    gates = gate_results(**_gate_kwargs(rich_volume_um3=15000.0))
    assert len(gates) == 18
    assert gates["rich_volume_within_1e-9"] is False


def test_gate_results_reject_a_wrong_reread_volume() -> None:
    gates = gate_results(**_gate_kwargs(reread_text_volume_um3=1.0))
    assert gates["reread_text_volume_within_1e-9"] is False
    assert gates["reread_text_matches_rich_volume_within_1e-9"] is False


# --- Fake-module execution (C4) ----------------------------------------------


def test_fake_rich_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(RICH_ENV_VAR, raising=False)
    fakes = _install_fake_rich(monkeypatch, tmp_path)
    adapter = RichAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    # The adapter pins legacy_windows off: on Windows Rich's
    # legacy mode substitutes ASCII box characters for the
    # heavy/rounded ones, so an unpinned render would differ
    # from the canonical artifact.
    assert fakes["rich.console"].Console.last_kwargs.get("legacy_windows") is False
    quantities = result.extracted_quantities
    assert quantities["rich_volume_um3"] == pytest.approx(30000.0)
    assert quantities["rich_area_um2"] == pytest.approx(8200.0)
    assert quantities["rich_n_points"] == 8
    assert quantities["rich_n_cells"] == 12
    assert quantities["reread_text_volume_um3"] == pytest.approx(30000.0)
    assert quantities["reread_text_area_um2"] == pytest.approx(8200.0)
    assert quantities["text_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["text_bytes"] > 0
    assert quantities["text_lines"] == 13
    assert quantities["rich_version"] == "15.0.0"
    assert quantities["all_gates_pass"] is True
    assert result.target_comparison is not None
    assert result.target_comparison["extracted"] == pytest.approx(30000.0)
    assert result.target_comparison["target"] == pytest.approx(30000.0)
    assert result.target_comparison["error_pct"] == pytest.approx(0.0)
    assert result.target_comparison["tolerance_pct"] == pytest.approx(1e-7)
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert result.artifacts["run"] == str(tmp_path / "probe-run" / "rich_run.json")
    assert Path(result.artifacts["run"]).is_file()
    assert Path(result.artifacts["text"]).is_file()
    # The fake-rendered text re-parses to the same numbers.
    text_bytes = (tmp_path / "probe-run" / "RichProbe.txt").read_bytes()
    assert quantities["text_bytes"] == len(text_bytes)
    assert quantities["text_sha256"] == hashlib.sha256(text_bytes).hexdigest()
    # Explicit LF bytes on every platform: Path.write_text would
    # translate "\n" to "\r\n" on Windows and change the artifact.
    assert b"\r" not in text_bytes
    assert parse_rich_text(text_bytes.decode("utf-8"))["volume_um3"] == pytest.approx(30000.0)


def test_fake_rich_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(RICH_ENV_VAR, raising=False)
    _install_fake_rich(monkeypatch, tmp_path, wrong=True)
    adapter = RichAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 3
    assert result.extracted_quantities["rich_volume_um3"] == pytest.approx(30000.0)
    assert result.extracted_quantities["reread_text_volume_um3"] == pytest.approx(1.0)
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_parse_retained_run_matches_truth() -> None:
    assessment = RichAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rich_volume_um3 == pytest.approx(30000.0)
    assert assessment.rich_area_um2 == pytest.approx(8200.0)
    assert assessment.rich_n_points == 8
    assert assessment.rich_n_cells == 12
    assert assessment.reread_text_volume_um3 == pytest.approx(30000.0)
    assert assessment.reread_text_area_um2 == pytest.approx(8200.0)
    assert assessment.text_bytes == 1431
    assert assessment.text_lines == 13
    assert assessment.rel_rich_volume_error == pytest.approx(0.0)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_files_match_run_record() -> None:
    assessment = RichAdapter().parse(RETAINED_RUN)
    assert assessment.text_bytes == RETAINED_TEXT.stat().st_size
    assert hashlib.sha256(RETAINED_TEXT.read_bytes()).hexdigest() == REAL_TEXT_SHA256


def test_assess_ignores_the_record_flag() -> None:
    """The record's own ``all_gates_pass`` flag is recomputed, not trusted."""

    record = _retained_run_record()
    record["all_gates_pass"] = False
    assert assess_rich_run(record).all_gates_pass is True


def test_assess_rejects_tampered_rich_volume() -> None:
    record = _retained_run_record()
    record["rich"]["volume_um3"] = 25000.0
    assert assess_rich_run(record).all_gates_pass is False


def test_assess_rejects_tampered_reread_volume() -> None:
    record = _retained_run_record()
    record["results"]["reread_text_volume_um3"] = 25000.0
    assert assess_rich_run(record).all_gates_pass is False


def test_assess_rejects_tampered_reread_counts() -> None:
    """The readback counts are judged as recorded, not substituted.

    Changing the recorded readback point/cell counts (in both the
    ``results`` block and the ``reread_text`` block) must fail the
    assessment: the gates judge the recorded values, and the
    consistency checks require them to match the recomputed mesh
    counts. Passing the mesh counts to the text gates instead
    would certify this record.
    """

    record = _retained_run_record()
    record["results"]["reread_text_n_points"] = 1
    record["results"]["reread_text_n_cells"] = 1
    record["reread_text"]["n_points"] = 1
    record["reread_text"]["n_cells"] = 1
    assert assess_rich_run(record).all_gates_pass is False

    record = _retained_run_record()
    record["results"]["reread_text_n_points"] = 1
    assert assess_rich_run(record).all_gates_pass is False


def test_assess_rejects_tampered_mesh() -> None:
    record = _retained_run_record()
    record["mesh"]["points"][0] = [1.0, 0.0, 0.0]
    assert assess_rich_run(record).all_gates_pass is False


def test_assess_rejects_tampered_mesh_sha() -> None:
    record = _retained_run_record()
    record["mesh_sha256"] = "0" * 64
    assert assess_rich_run(record).all_gates_pass is False


def test_assess_rejects_tampered_text_mesh_sha() -> None:
    record = _retained_run_record()
    record["text_mesh_sha256"] = "0" * 64
    assert assess_rich_run(record).all_gates_pass is False


def test_assess_rejects_missing_fields() -> None:
    with pytest.raises(ValueError, match="missing required fields"):
        assess_rich_run({})


# --- Live execution (requires real Rich 15.0.0) ------------------------------


@pytest.mark.skipif(
    not rich_available(),
    reason="Rich 15.0.0 is not available (live test runs only against the pinned install)",
)
def test_live_rich_run(tmp_path: Path) -> None:
    adapter = RichAdapter()
    assert adapter.available() is True
    assert rich_version() == "15.0.0"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["rich_volume_um3"] == pytest.approx(30000.0)
    assert quantities["rich_area_um2"] == pytest.approx(8200.0)
    assert quantities["rich_n_points"] == 8
    assert quantities["rich_n_cells"] == 12
    assert quantities["reread_text_volume_um3"] == pytest.approx(30000.0)
    assert quantities["reread_text_area_um2"] == pytest.approx(8200.0)
    assert quantities["text_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["text_sha256"] == REAL_TEXT_SHA256
    assert quantities["text_bytes"] == 1431
    assert quantities["text_lines"] == 13
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    # The live run reproduces the retained bytes exactly.
    text_bytes = (tmp_path / "probe-run" / "RichProbe.txt").read_bytes()
    assert b"\r" not in text_bytes
    assert hashlib.sha256(text_bytes).hexdigest() == REAL_TEXT_SHA256


def test_parsers_reject_truncated_and_garbage() -> None:
    # The parser needs no Rich install; it rejects bad input
    # deterministically wherever it runs.
    lines = RETAINED_TEXT.read_text(encoding="utf-8").splitlines(keepends=True)
    with pytest.raises(ValueError):
        parse_rich_text("".join(lines[:-3]))
    with pytest.raises(ValueError):
        parse_rich_text("<html><body>no rich table here</body></html>")


# --- P1: verify() honesty -----------------------------------------------------


def _executed_fake_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimulationResult:
    """A genuine executed result from the fake Rich stack, in ``tmp_path``."""

    monkeypatch.delenv(RICH_ENV_VAR, raising=False)
    _install_fake_rich(monkeypatch, tmp_path)
    adapter = RichAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    return result


def _evidence_for_rich(result: SimulationResult) -> dict[str, Any]:
    return RichAdapter().to_evidence(result)


def test_p1_verify_detects_deleted_text_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["text"]).unlink()
    assert _evidence_for_rich(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_deleted_run_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["run"]).unlink()
    assert _evidence_for_rich(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_volume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "rich_volume_um3": 25000.0,
        },
    )
    assert _evidence_for_rich(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_nonfinite_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "rich_volume_um3": float("nan"),
        },
    )
    assert _evidence_for_rich(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_bounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "rich_bounds_um": [0.0, 70.0, 0.0, 50.0, 0.0, 10.0],
        },
    )
    assert _evidence_for_rich(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "rich_n_points": 7,
        },
    )
    assert _evidence_for_rich(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_replaced_text_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["text"]).write_text(TETRA_TEXT, encoding="utf-8")
    assert _evidence_for_rich(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_garbage_text_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["text"]).write_text("garbage", encoding="utf-8")
    assert _evidence_for_rich(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_run_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    run_path = Path(result.artifacts["run"])
    record = json.loads(run_path.read_text(encoding="utf-8"))
    record["results"]["reread_text_volume_um3"] = 25000.0
    run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    assert _evidence_for_rich(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_rejects_result_without_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    artifacts = {
        "run": result.artifacts["run"],
    }
    without_text = replace(result, artifacts=artifacts)
    assert _evidence_for_rich(without_text)["status"] == "SIMULATION_INVALID"


def test_p1_to_evidence_includes_validated_quantity_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    evidence = _evidence_for_rich(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    quantity = evidence["quantity_evidence"]
    assert quantity is not None
    assert quantity["status"] == "PHYSICS_VERIFIED"
    assert quantity["extracted_value"] == pytest.approx(30000.0)
    assert quantity["target_value"] == pytest.approx(30000.0)
    assert quantity["error_percent"] == pytest.approx(0.0)
    assert quantity["tolerance_percent"] == pytest.approx(1e-7)
    assert quantity["solver"] == "rich 15.0.0"
    assert quantity["parser"] == "textlayout.solvers.rich_adapter.RichAdapter.parse"
    assert len(quantity["output_files"]) == 2


# --- P2: discovery precedence and cached-submodule eviction -------------------


def test_discovered_isolated_install_is_used_for_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TEXTLAYOUT_RICH points discovery at the isolated install."""

    root = _fake_isolated_rich_package(tmp_path / "isolated")
    monkeypatch.setenv(RICH_ENV_VAR, str(root))
    assert rich_version() == "15.0.0"
    assert rich_available() is True


def test_execute_uses_discovered_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fake_isolated_rich_package(tmp_path / "isolated")
    monkeypatch.setenv(RICH_ENV_VAR, str(root))
    adapter = RichAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    assert result.extracted_quantities["rich_volume_um3"] == pytest.approx(30000.0)
    assert result.extracted_quantities["rich_version"] == "15.0.0"
    assert adapter.verify(result) is True


def test_switching_installations_evicts_cached_submodules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching TEXTLAYOUT_RICH from one install to another changes
    the Rich implementation actually used -- cached ``rich`` /
    ``rich.console`` / ``rich.table`` / ``rich.panel`` submodules
    are evicted instead of re-using the stale import."""

    good = _fake_isolated_rich_package(tmp_path / "good")
    wrong = _fake_isolated_rich_package(tmp_path / "wrong", wrong=True)
    adapter = RichAdapter()

    monkeypatch.setenv(RICH_ENV_VAR, str(good))
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "good-run")
    good_result = adapter.execute(prepared)
    assert good_result.extracted_quantities["rich_volume_um3"] == pytest.approx(30000.0)
    assert good_result.extracted_quantities["reread_text_volume_um3"] == pytest.approx(30000.0)

    monkeypatch.setenv(RICH_ENV_VAR, str(wrong))
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "wrong-run")
    wrong_result = adapter.execute(prepared)
    assert wrong_result.extracted_quantities["rich_volume_um3"] == pytest.approx(30000.0)
    assert wrong_result.extracted_quantities["reread_text_volume_um3"] == pytest.approx(1.0)
    assert adapter.verify(wrong_result) is False


def test_selected_installation_wins_sys_path_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shadowing ``rich`` earlier on ``sys.path`` must not override
    the isolated install the user selected with TEXTLAYOUT_RICH."""

    shadow = tmp_path / "shadow"
    shadow_rich = shadow / "rich"
    shadow_rich.mkdir(parents=True)
    (shadow_rich / "__init__.py").write_text('__version__ = "0.0.1"\n', encoding="utf-8")
    (shadow_rich / "console.py").write_text(
        "raise ImportError('shadow console must not be imported')\n",
        encoding="utf-8",
    )
    root = _fake_isolated_rich_package(tmp_path / "isolated")
    monkeypatch.setenv(RICH_ENV_VAR, str(root))
    monkeypatch.syspath_prepend(str(shadow))
    assert rich_version() == "15.0.0"
    assert rich_available() is True
    adapter = RichAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["rich_volume_um3"] == pytest.approx(30000.0)
