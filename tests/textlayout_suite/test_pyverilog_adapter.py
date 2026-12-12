"""Pyverilog typed adapter: absent-tool honesty, parse execution, reference.

The deterministic tests run without Pyverilog installed: they exercise
the missing-module path, the analytic notch reference derived from the
parsed parameters, the retained real run/source, and the adapter's run
path behind a fake ``pyverilog`` module whose parser returns a
structured AST with the exact node-type census. The live test runs the
adapter against the real pinned Pyverilog 1.3.0; it skips (never
fails) when the pinned package is absent.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.machinery
import json
import sys
import types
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
from textlayout.solvers.pyverilog_adapter import (
    AST_NODE_COUNT,
    BANDWIDTH_MHZ,
    F0_GHZ,
    LOCALPARAMS,
    NODE_TYPE_COUNTS,
    PARAMETERS,
    PORTS,
    PYVERILOG_ENV_VAR,
    PYVERILOG_PIN,
    PYVERILOG_SDIST_SHA256,
    PYVERILOG_VERSION,
    SOURCE_FILE,
    SOURCE_SHA256,
    VERILOG_SOURCE,
    PyverilogAdapter,
    PyverilogInput,
    analytic_s21_db,
    assess_pyverilog_run,
    default_input,
    discover_pyverilog,
    gate_results,
    pyverilog_available,
    pyverilog_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-12-123934"
RETAINED_RUN = EVIDENCE_DIR / "pyverilog_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "pyverilog_smoke_input.json"
RETAINED_SOURCE = EVIDENCE_DIR / SOURCE_FILE


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PyverilogProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _neutralize_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PYVERILOG_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "pyverilog", None)


# --- Fake pyverilog module (structured AST with the exact census) ------------


class _FakeNode:
    def __init__(
        self,
        name: str = "",
        value: Any = None,
        children: list["_FakeNode"] | None = None,
    ) -> None:
        self.name = name
        self.value = value
        self._children = children or []

    def children(self) -> list["_FakeNode"]:
        return list(self._children)


def _node_type(name: str) -> type[_FakeNode]:
    return type(name, (_FakeNode,), {})


def _fake_ast(*, wrong: bool = False) -> _FakeNode:
    types_by_name = {name: _node_type(name) for name in NODE_TYPE_COUNTS}
    counts: dict[str, int] = {}

    def make(kind: str, **kwargs: Any) -> _FakeNode:
        counts[kind] = counts.get(kind, 0) + 1
        return types_by_name[kind](**kwargs)

    def decl_param(kind: str, pname: str, value: int) -> _FakeNode:
        return make(
            "Decl",
            children=[
                make(
                    kind,
                    name=pname,
                    children=[make("Rvalue", children=[make("IntConst", value=str(value))])],
                )
            ],
        )

    params = dict(PARAMETERS)
    if wrong:
        params["F0_MHZ"] = 5000
    paramlist = make(
        "Paramlist",
        children=[decl_param("Parameter", k, v) for k, v in params.items()],
    )
    portlist = make(
        "Portlist",
        children=[
            make(
                "Ioport",
                children=[make("Input" if direction == "input" else "Output", name=pname)],
            )
            for pname, direction in PORTS
        ],
    )
    localparam = decl_param("Localparam", "MAX_COUNT", LOCALPARAMS["MAX_COUNT"])
    module = make(
        "ModuleDef",
        name="notch_probe",
        children=[paramlist, portlist, localparam],
    )
    # Top up every remaining node type to the exact census with
    # filler leaves under the module definition.
    for name, total in NODE_TYPE_COUNTS.items():
        for _ in range(total - counts.get(name, 0)):
            if name in ("Source", "Description", "ModuleDef"):
                continue
            module._children.append(make(name))
    description = make("Description", children=[module])
    return make("Source", children=[description])


def _install_fake_pyverilog(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> types.ModuleType:
    pkg_dir = tmp_path / "pyverilog"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake pyverilog package."""\n', encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("pyverilog")
    fake.__version__ = PYVERILOG_VERSION
    fake.__spec__ = importlib.machinery.ModuleSpec("pyverilog", loader=None, origin=str(pkg_init))
    fake.__path__ = [str(pkg_dir)]

    class _FakeParser:
        def __init__(self, outputdir: str = ".", debug: bool = False) -> None:
            self.outputdir = outputdir

        def parse(self, text: str) -> _FakeNode:
            assert text == VERILOG_SOURCE
            return _fake_ast(wrong=wrong)

    parser_mod = types.ModuleType("pyverilog.vparser.parser")
    parser_mod.VerilogParser = _FakeParser  # type: ignore[attr-defined]
    vparser_mod = types.ModuleType("pyverilog.vparser")
    vparser_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "pyverilog", fake)
    monkeypatch.setitem(sys.modules, "pyverilog.vparser", vparser_mod)
    monkeypatch.setitem(sys.modules, "pyverilog.vparser.parser", parser_mod)
    monkeypatch.delenv(PYVERILOG_ENV_VAR, raising=False)
    return fake


# --- Probe registration -----------------------------------------------------


def test_probe_spec_for_pyverilog_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[83]
    assert spec.modules == ("pyverilog",)
    assert spec.executables == ()
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 83)
    spec = ToolProbeSpec(target_id=83, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_pyverilog(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 83)
    probe = probe_target(target, load_probe_specs()[83], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty --------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PyverilogAdapter()
    assert adapter.name == "pyverilog"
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


def test_absent_pyverilog_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    assert discover_pyverilog() is None
    assert pyverilog_version() is None
    assert pyverilog_available() is False
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert (tmp_path / "probe-run" / "pyverilog_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / SOURCE_FILE).read_text() == VERILOG_SOURCE
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pyverilog_version"] == PYVERILOG_VERSION
    assert evidence["sdist_sha256"] == PYVERILOG_SDIST_SHA256
    assert evidence["source_pin"] == PYVERILOG_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PyverilogAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _neutralize_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="pyverilog", readiness_level=2, reason="no dir"
    )
    result = PyverilogAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_rejects_tampered_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pyverilog(monkeypatch, tmp_path)
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_text())
    payload["ast_node_count"] = 1
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload))
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "not the fixed smoke case" in result.reason


def test_execute_rejects_tampered_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pyverilog(monkeypatch, tmp_path)
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    Path(prepared.artifacts["source"]).write_text(
        VERILOG_SOURCE.replace("6000", "5000"), encoding="utf-8"
    )
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "not the fixed smoke case" in result.reason


# --- Exact analytic reference (no Pyverilog needed) --------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert F0_GHZ == 6.0
    assert BANDWIDTH_MHZ == 0.6
    assert AST_NODE_COUNT == 108
    assert sum(NODE_TYPE_COUNTS.values()) == 108
    assert LOCALPARAMS["MAX_COUNT"] == 2 ** PARAMETERS["WIDTH"] - 1
    assert abs(analytic_s21_db(6.0, PARAMETERS) - (-20.0)) <= 1e-12
    assert analytic_s21_db(6.0003, PARAMETERS) == pytest.approx(-2.9670862188107043, abs=1e-12)
    assert hashlib.sha256(VERILOG_SOURCE.encode()).hexdigest() == SOURCE_SHA256


def test_retained_input_parses_as_default_input() -> None:
    retained = PyverilogInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert retained == default_input()


def test_retained_source_matches_fixed_source() -> None:
    data = RETAINED_SOURCE.read_bytes()
    assert hashlib.sha256(data).hexdigest() == SOURCE_SHA256
    assert data.decode("utf-8") == VERILOG_SOURCE


def test_gate_results_match_real_run() -> None:
    run = json.loads(RETAINED_RUN.read_text())
    gates = gate_results(
        version=PYVERILOG_VERSION,
        module_name=run["module_name"],
        parameters={k: int(v) for k, v in run["parameters"].items()},
        localparams={k: int(v) for k, v in run["localparams"].items()},
        ports=[(p["name"], p["direction"]) for p in run["ports"]],
        ast_node_count=int(run["ast_node_count"]),
        node_type_counts={k: int(v) for k, v in run["node_type_counts"].items()},
        source_sha256=run["source_sha256"],
        s21_at_f0_db=float(run["s21_at_f0_db"]),
        s21_at_half_bandwidth_db=float(run["s21_at_half_bandwidth_db"]),
    )
    assert len(gates) == 12
    assert all(gates.values())
    assert gates == run["gates"]


# --- Fake-module execute path ------------------------------------------------


def test_fake_pyverilog_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_pyverilog(monkeypatch, tmp_path)
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ast_node_count"] == 108
    assert result.extracted_quantities["f0_ghz"] == 6.0
    assert result.extracted_quantities["max_abs_s21_error_db"] == 0.0
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["extracted_value"] == 6.0


def test_fake_pyverilog_wrong_parameter_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_pyverilog(monkeypatch, tmp_path, wrong=True)
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["f0_ghz"] == 5.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Retained evidence and tamper controls -----------------------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PyverilogAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.ast_node_count == 108
    assert assessment.f0_ghz == 6.0
    assert assessment.bandwidth_mhz == 0.6
    # Platform libm may differ in the last ULP from the retained
    # Linux record; compare against the 1e-12 dB gate.
    assert assessment.max_abs_s21_error_db <= 1e-12
    assert len(assessment.gates) == 12


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(all_gates_pass=False),
        lambda r: r["parameters"].__setitem__("F0_MHZ", 5000),
        lambda r: r["parameters"].__setitem__("F0_MHZ", 6000.9),
        lambda r: r.update(ast_node_count=107),
        lambda r: r["node_type_counts"].__setitem__("Identifier", 17),
        lambda r: r.update(s21_at_f0_db=-3.0),
        lambda r: r.update(max_abs_s21_error_db="NaN"),
        lambda r: r.update(s21_at_f0_db="Infinity"),
        lambda r: r.update(source_sha256="0" * 64),
        lambda r: r.update(schema="textlayout.other.v1"),
        lambda r: r["ports"].__setitem__(0, {"name": "clock", "direction": "input"}),
    ],
)
def test_assess_rejects_tampered_record(mutate: Any) -> None:
    run = copy.deepcopy(json.loads(RETAINED_RUN.read_text()))
    mutate(run)
    with pytest.raises(ValueError):
        assess_pyverilog_run(run)


def test_verify_rejects_deleted_source_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_pyverilog(monkeypatch, tmp_path)
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    Path(result.artifacts["source"]).unlink()
    assert adapter.verify(result) is False


def test_verify_rejects_replaced_source_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_pyverilog(monkeypatch, tmp_path)
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    Path(result.artifacts["source"]).write_text(
        VERILOG_SOURCE.replace("6000", "5000"), encoding="utf-8"
    )
    assert adapter.verify(result) is False


# --- Live pinned Pyverilog ----------------------------------------------------


def test_live_pyverilog_run(tmp_path: Path) -> None:
    if not pyverilog_available():
        pytest.skip("pinned Pyverilog 1.3.0 not installed")
    adapter = PyverilogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ast_node_count"] == 108
    assert result.extracted_quantities["f0_ghz"] == 6.0
    assert adapter.verify(result) is True


def test_selected_installation_is_promoted_on_sys_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching selections must import the selected copy.

    Two fake installations with different versions; selecting B, then
    A, then B again must report B/A/B -- the selected parent is
    promoted to the front of sys.path even when already present
    behind the competing installation.
    """

    monkeypatch.setattr(sys, "path", list(sys.path))
    for name in [n for n in sys.modules if n == "pyverilog" or n.startswith("pyverilog.")]:
        monkeypatch.delitem(sys.modules, name, raising=False)
    roots = []
    for label, version in (("a", "0.0.1"), ("b", PYVERILOG_VERSION)):
        root = tmp_path / label
        package = root / "pyverilog"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        roots.append(root)
    # Competing installation A sits ahead of B on sys.path.
    sys.path.insert(0, str(roots[1]))
    sys.path.insert(0, str(roots[0]))
    try:
        assert pyverilog_version(str(roots[1])) == PYVERILOG_VERSION
        assert pyverilog_version(str(roots[0])) == "0.0.1"
        assert pyverilog_version(str(roots[1])) == PYVERILOG_VERSION
    finally:
        for name in [n for n in sys.modules if n == "pyverilog" or n.startswith("pyverilog.")]:
            sys.modules.pop(name, None)
