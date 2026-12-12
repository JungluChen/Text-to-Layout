"""Lazy-import regression tests.

``import textlayout`` used to pull the whole solver/research stack into the
interpreter (~26 s on the reference VM; desktop startup profile 2026-12-07).
The package ``__init__`` modules now resolve their public names lazily
(PEP 562, see ``textlayout._lazy``), so importing the package — and running
``textlayout --help`` — stays cheap, and heavy modules load on first use
only. These tests pin that behaviour:

* importing the package leaves the heavy modules unloaded and stays fast;
* every name the old eager ``__init__`` modules exported still resolves;
* every CLI subcommand module still imports and its ``--help`` still works;
* the cheap read-only subcommands (``setup list``, ``update check``) still run;
* the PyInstaller desktop spec lists every lazy module the workbench needs
  (Codex review on PR #131: string-based lazy targets are invisible to
  PyInstaller's static analysis, so a missing entry breaks the frozen app).
"""

from __future__ import annotations

import ast
import importlib
import importlib.metadata
import os
import subprocess
import sys
from pathlib import Path

import pytest

from textlayout import __version__

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"

# Modules that must NOT be loaded by a bare `import textlayout`. KLayout and
# the Palace solver chain are the expensive ones; the rest are the import
# graph that used to drag them in.
HEAVY_MODULES = [
    "textlayout.workflows",
    "textlayout.workflows.from_text",
    "textlayout.workflows.generate",
    "textlayout.simulation",
    "textlayout.simulation.adapters",
    "textlayout.solvers",
    "textlayout.solvers.palace",
    "textlayout.research.engine",
    "textlayout.generators.cpw",
    "textlayout.generators.idc",
    "textlayout.generators.resonator",
    "textlayout.generators.spiral",
    "textlayout.generators.squid",
    "textlayout.schemas.dsl.base",
    "textlayout.evidence",
    "textlayout.prompt",
    "textlayout.optimization",
    "klayout.db",
    "klayout.dbcore",
]

# Every name the eager package __init__ modules used to export. Each must
# still resolve to the same object it did before the lazy change.
LAZY_NAMES = {
    "textlayout": [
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
        "build_default_workflow",
        "build_from_text_workflow",
    ],
    "textlayout.schemas.dsl": [
        "DSL_VERSION",
        "CPWEulerBendSpec",
        "CPWSpec",
        "GalleryCellSpec",
        "IDCSpec",
        "JosephsonJunctionSpec",
        "KeepOutRect",
        "LayoutSpec",
        "PerforationSpec",
        "ProcessTestStructureSpec",
        "QuarterWaveResonatorSpec",
        "SQUIDSpec",
        "SpiralInductorSpec",
    ],
    "textlayout.generators": [
        "CPWGenerator",
        "IDCGenerator",
        "QuarterWaveResonatorGenerator",
        "SpiralInductorGenerator",
        "SQUIDGenerator",
        "GeneratorRegistry",
        "default_registry",
    ],
    "textlayout.exporters": [
        "DxfExporter",
        "GdsExporter",
        "JsonExporter",
        "PngExporter",
        "SvgExporter",
        "default_exporters",
    ],
    "textlayout.geometry": ["BuildResult", "GeometryEngine"],
    "textlayout.knowledge": [
        "GENERIC_2METAL",
        "TechnologyLibrary",
        "default_technology_library",
    ],
    "textlayout.verification": [
        "Check",
        "CheckStatus",
        "VerificationContext",
        "VerificationReport",
        "Verifier",
        "default_verifier",
    ],
    "textlayout.workflows": [
        "FromTextResult",
        "FromTextWorkflow",
        "GenerateResult",
        "GenerateWorkflow",
    ],
    "textlayout.research": [
        "Equation",
        "Reference",
        "ResearchReport",
        "has_research",
        "research",
        "research_components",
    ],
    "textlayout.simulation": [
        "SimulationResult",
        "simulate_layout",
        "FasterCapAdapter",
        "OpenEMSAdapter",
        "adapter_for",
    ],
    "textlayout.solvers": [
        "SolverAdapter",
        "SolverExecution",
        "run_subprocess",
        "JosephsonCircuitsAdapter",
        "PalaceBackend",
        "QedaAdapter",
    ],
    "textlayout.mesh": [
        "MeshSpec",
        "classify",
        "build_ladder",
        "gmsh_identity",
        "export_gmsh_geo",
    ],
    "textlayout.cad": [
        "CadDocument",
        "CadLayer",
        "get_profile",
        "list_profiles",
        "run_drc",
    ],
}

# One module path per CLI subcommand group: importing each must work.
CLI_MODULE_PATHS = [
    "textlayout.cli",
    "textlayout.quantum.theory",
    "textlayout.cad",
    "textlayout.cad.document",
    "textlayout.mesh",
    "textlayout.mesh.classification",
    "textlayout.plotting.render",
    "textlayout.plotting.sources",
    "textlayout.plotting.data",
    "textlayout.process_gallery",
    "textlayout.setup",
    "textlayout.updates",
    "textlayout.doctor",
    "textlayout.evidence",
    "textlayout.pdk",
]


def _fresh_python_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(SRC_DIR), env.get("PYTHONPATH", "")])
    env["QT_QPA_PLATFORM"] = "offscreen"
    return env


def test_import_textlayout_stays_light() -> None:
    """Bare `import textlayout` loads no heavy module and stays fast.

    Run in a fresh interpreter: the pytest process itself already imports
    half the package, so only a subprocess proves the import graph is lazy.
    The 10 s bound is deliberately loose (the old eager import took 26 s+
    on the reference VM and 40 s+ on a loaded one); the module-absence
    assertions are the strict check, the timing bound catches a regression
    to the old eager graph.
    """
    probe = (
        "import sys, time\n"
        "t0 = time.perf_counter()\n"
        "import textlayout\n"
        "elapsed = time.perf_counter() - t0\n"
        "heavy = [m for m in " + repr(HEAVY_MODULES) + " if m in sys.modules]\n"
        "print(f'elapsed={elapsed:.2f} heavy={heavy} version={textlayout.__version__}')\n"
        "assert not heavy, f'heavy modules loaded by bare import: {heavy}'\n"
        "assert elapsed < 10.0, f'import textlayout took {elapsed:.2f}s'\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        env=_fresh_python_env(),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_lazy_names_still_resolve() -> None:
    """Every previously exported name still resolves via module __getattr__."""
    for package, names in LAZY_NAMES.items():
        module = importlib.import_module(package)
        for name in names:
            value = getattr(module, name)
            assert value is not None, f"{package}.{name} resolved to None"
        # Resolved names are cached in the package namespace afterwards.
        for name in names:
            assert name in vars(module), f"{package}.{name} was not cached"


def test_lazy_unknown_attribute_still_raises() -> None:
    import textlayout

    with pytest.raises(AttributeError, match="has no attribute"):
        textlayout.no_such_attribute  # type: ignore[attr-defined]


def test_no_circular_import_via_palace_backend() -> None:
    """`simulation.palace_backend` imports cleanly from a fresh interpreter.

    Regression test: the lazy ``simulation`` package exposed a latent
    ``simulation.runners`` ↔ ``solvers.palace.capability`` circular import
    (previously masked by the eager ``simulation`` import order). It broke
    ``scripts/check_palace_amr_benchmark.py`` and the Palace evidence tests
    in CI. Importing the backend must work on its own, without any other
    ``textlayout`` module loaded first.
    """
    probe = (
        "from textlayout.simulation.palace_backend import parse_eigenmodes\n"
        "assert callable(parse_eigenmodes)\n"
        "print('palace_backend imports OK')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        env=_fresh_python_env(),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_version_is_cheap_and_correct() -> None:
    assert isinstance(__version__, str) and __version__
    try:
        installed = importlib.metadata.version("text-to-gds")
    except importlib.metadata.PackageNotFoundError:  # source tree, not installed
        assert __version__ == "0.0.0+unknown"
    else:
        assert __version__ == installed


@pytest.mark.parametrize("module_path", CLI_MODULE_PATHS)
def test_cli_module_paths_import(module_path: str) -> None:
    """Each module behind a CLI subcommand still imports cleanly."""
    module = importlib.import_module(module_path)
    assert module.__name__ == module_path


def _run_cli(argv: list[str]) -> int:
    from textlayout.cli import main

    return main(argv)


@pytest.mark.parametrize(
    "argv",
    [
        ["--help"],
        ["theory", "--help"],
        ["cad", "--help"],
        ["mesh", "--help"],
        ["plot", "--help"],
        ["gallery", "--help"],
        ["setup", "--help"],
        ["update", "--help"],
    ],
)
def test_cli_help_subcommands(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """`--help` works for the CLI and every smoked subcommand group."""
    with pytest.raises(SystemExit) as excinfo:
        _run_cli(argv)
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "textlayout" in out


def test_cli_setup_list(capsys: pytest.CaptureFixture[str]) -> None:
    """`textlayout setup list` runs and lists install routes (read-only)."""
    assert _run_cli(["setup", "list"]) == 0
    out = capsys.readouterr().out
    assert "tool" in out


def test_cli_update_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`textlayout update check` runs without touching real user state.

    Exit 0 = up to date, 10 = newer release available, 1 = check unavailable
    (e.g. no network). All three are honest outcomes of a working command;
    only a crash or a bad exit code fails the smoke test. State is redirected
    to a temp file so the run never writes to the user's real state path.
    """
    monkeypatch.setenv("TEXTLAYOUT_UPDATE_STATE_FILE", str(tmp_path / "update-state.json"))
    rc = _run_cli(["update", "check", "--timeout", "5"])
    assert rc in (0, 1, 10), f"unexpected exit code {rc}"
    out = capsys.readouterr().out
    assert "Current version:" in out


# Lazy modules the desktop workbench reaches only through PEP 562 string
# targets: PyInstaller's static analysis cannot see them, so the frozen app
# fails with ModuleNotFoundError unless the spec lists them explicitly.
DESKTOP_LAZY_MODULES = [
    "textlayout.cad.document",
    "textlayout.cad.drc",
    "textlayout.cad.profiles",
    "textlayout.knowledge.technology_library",
]


def _spec_hiddenimports() -> list[str]:
    """Parse the hiddenimports list out of the PyInstaller desktop spec."""
    tree = ast.parse((REPO_ROOT / "packaging" / "textlayout-desktop.spec").read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.keyword) or node.arg != "hiddenimports":
            continue
        assert isinstance(node.value, ast.List)
        return [elt.value for elt in node.value.elts if isinstance(elt, ast.Constant)]
    raise AssertionError("no hiddenimports list found in textlayout-desktop.spec")


def test_desktop_spec_lists_lazy_modules() -> None:
    """Every lazy module the workbench needs is a PyInstaller hidden import."""
    hidden = _spec_hiddenimports()
    missing = [m for m in DESKTOP_LAZY_MODULES if m not in hidden]
    assert not missing, (
        f"desktop spec is missing lazy hidden imports: {missing} "
        "(the frozen app would raise ModuleNotFoundError at launch)"
    )
    # And each listed module actually exists and imports.
    for module_path in DESKTOP_LAZY_MODULES:
        assert importlib.import_module(module_path) is not None
