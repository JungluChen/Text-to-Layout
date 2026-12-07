from __future__ import annotations

import pytest

from textlayout.mesh.gmsh_pipeline import SubstrateStack
from textlayout.mesh.runtime import EXPECTED_GMSH_VERSION, gmsh_identity


def test_pinned_gmsh_runtime_is_identified() -> None:
    identity = gmsh_identity()
    if identity["version"] is None:
        assert identity["available"] is False
        return
    assert identity["available"] is True
    assert identity["version"] == EXPECTED_GMSH_VERSION == "4.15.2"
    assert len(identity["module_sha256"]) == 64


def _fake_gmsh_module(calls: list[bool]) -> object:
    """A gmsh stand-in that mimics the real signal behaviour.

    The real Gmsh 4.15.2 ``initialize(interruptible=True)`` calls
    ``signal.signal()``, which raises ``ValueError`` outside the main
    thread. The rest of the API is stubbed: the pipeline after
    initialise is not under test here, only the initialise arguments.
    """
    import threading
    import types
    from unittest import mock

    module = types.ModuleType("gmsh")

    def initialize(*args: object, **kwargs: object) -> None:
        interruptible = bool(kwargs.get("interruptible", True))
        calls.append(interruptible)
        if interruptible and threading.current_thread() is not threading.main_thread():
            raise ValueError("signal only works in main thread")

    module.initialize = initialize  # type: ignore[attr-defined]
    module.finalize = lambda: None  # type: ignore[attr-defined]
    module.option = mock.MagicMock()  # type: ignore[attr-defined]
    module.model = mock.MagicMock()  # type: ignore[attr-defined]
    module.write = lambda path: None  # type: ignore[attr-defined]
    return module


def test_gmsh_initialize_is_non_interruptible_off_main_thread(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex review on PR #116 (P1): mesh generation in a worker thread
    # failed because gmsh.initialize() installed signal handlers.
    import sys
    import threading

    from textlayout.cad import CadDocument
    from textlayout.mesh.gmsh_pipeline import _gmsh_interruptible, mesh_geometry

    assert _gmsh_interruptible() is True  # this test runs on the main thread
    doc = CadDocument("worker-gmsh")
    doc.add_shape("cpw", "M1", x0=0.0, x1=100.0, cy=0.0, w=10.0, gap=6.0, ground=20.0)
    geometry = doc.to_geometry()

    calls: list[bool] = []
    monkeypatch.setitem(sys.modules, "gmsh", _fake_gmsh_module(calls))
    results: list[object] = []

    def _run() -> None:
        results.append(mesh_geometry(geometry, SubstrateStack(), tmp_path / "model.msh"))

    thread = threading.Thread(target=_run)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert calls == [False]  # worker thread: no signal handlers
    assert len(results) == 1  # mesh_geometry returned, no ValueError escaped
