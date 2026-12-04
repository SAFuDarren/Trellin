"""Offline tests for guided Lean setup, Mathlib cache preparation, and error translation (#474)."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from research_multiplier.proof import packaged_lean
from research_multiplier.storage import paths
from research_multiplier.workbench.server import WorkbenchServer
from research_multiplier.workflows import doctor, lean_setup


pytestmark = pytest.mark.offline


def _patch_doctor(monkeypatch, *, platform_status=doctor.OK, toolchain_status=doctor.OK, mathlib_status=doctor.WARN):
    def fake_platform(self):
        self.add("lean-platform", "Lean", "Platform", platform_status, "test")

    def fake_toolchain(self):
        self.add("lean-toolchain", "Lean", "Lean 4.19.0", toolchain_status, "test")

    def fake_mathlib(self):
        if self.status("lean-project") != doctor.OK:
            self.add("mathlib", "Lean", "Mathlib build (optional)", doctor.SKIP, "Needs project")
            return
        self.add("mathlib", "Lean", "Mathlib build (optional)", mathlib_status, "test")

    monkeypatch.setattr(doctor.Doctor, "lean_platform", fake_platform)
    monkeypatch.setattr(doctor.Doctor, "lean_toolchain", fake_toolchain)
    monkeypatch.setattr(doctor.Doctor, "mathlib", fake_mathlib)


def test_lean_environment_status_states_and_read_only_guarantee(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    paths.initialize_workspace(workspace)

    _patch_doctor(monkeypatch, platform_status=doctor.FAIL)
    status = lean_setup.lean_environment_status(workspace)
    assert status["state"] == lean_setup.STATUS_UNSUPPORTED_PLATFORM
    assert not status["platform_supported"]
    assert not status["can_prepare"]
    assert list((workspace / "lean-project").iterdir()) == []

    _patch_doctor(monkeypatch, platform_status=doctor.OK, toolchain_status=doctor.FAIL)
    status = lean_setup.lean_environment_status(workspace)
    assert status["state"] == lean_setup.STATUS_MISSING_TOOLCHAIN
    assert not status["toolchain_installed"]
    assert status["can_prepare"]
    assert list((workspace / "lean-project").iterdir()) == []

    _patch_doctor(monkeypatch, platform_status=doctor.OK, toolchain_status=doctor.OK, mathlib_status=doctor.WARN)
    status = lean_setup.lean_environment_status(workspace)
    assert status["state"] == lean_setup.STATUS_NEEDS_PREPARE
    assert status["platform_supported"]
    assert status["toolchain_installed"]
    assert not status["project_prepared"]
    assert status["can_prepare"]
    assert not status["can_fetch_mathlib"]
    assert list((workspace / "lean-project").iterdir()) == []


def test_prepare_lean_environment_prepares_pinned_files_and_optional_mathlib(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    paths.initialize_workspace(workspace)
    mathlib_ready = {"ok": False}

    def fake_mathlib(self):
        if self.status("lean-project") != doctor.OK:
            self.add("mathlib", "Lean", "Mathlib build (optional)", doctor.SKIP, "Needs project")
            return
        self.add("mathlib", "Lean", "Mathlib build (optional)", doctor.OK if mathlib_ready["ok"] else doctor.WARN, "test")

    _patch_doctor(monkeypatch, platform_status=doctor.OK, toolchain_status=doctor.OK, mathlib_status=doctor.WARN)
    monkeypatch.setattr(doctor.Doctor, "mathlib", fake_mathlib)

    with paths.use_workspace(workspace, strict=True):
        first = lean_setup.prepare_lean_environment(workspace)
        assert first["prepared"] is True
        assert first["project_prepared"] is True
        assert first["lean_core_ready"] is True
        assert first["state"] == lean_setup.STATUS_MISSING_MATHLIB
        assert first["can_fetch_mathlib"] is True
        for name in packaged_lean.SETUP_SOURCES:
            assert (workspace / "lean-project" / name).is_file()

        # Idempotent when called again.
        repeat = lean_setup.prepare_lean_environment(workspace)
        assert repeat["prepared"] is True
        assert repeat["state"] == lean_setup.STATUS_MISSING_MATHLIB

        # Failed Mathlib cache fetch returns translated error with raw log preserved.
        failed = lean_setup.prepare_lean_environment(
            workspace,
            fetch_mathlib=True,
            lake_runner=lambda _lake, _cwd: (1, "", "error: lake exe cache get timed out after 600s"),
        )
        assert failed["mathlib_fetched"] is False
        assert failed["error"]["code"] == "timeout"
        assert "timed out" in failed["error"]["raw_log"]

        # Successful Mathlib cache fetch transitions workspace to ready.
        def fake_fetch(_lake, _cwd):
            mathlib_ready["ok"] = True
            return 0, "Decompressed Mathlib cache", ""

        ready = lean_setup.prepare_lean_environment(workspace, fetch_mathlib=True, lake_runner=fake_fetch)
        assert ready["mathlib_fetched"] is True
        assert ready["state"] == lean_setup.STATUS_READY
        assert ready["mathlib_ready"] is True
        assert "error" not in ready


@pytest.mark.parametrize(
    ("raw_log", "expected_code", "expected_detail"),
    [
        ("error: unknown identifier 'MyMissingLemma'", "unknown_identifier", "MyMissingLemma"),
        ("foo.lean:12:4: error: type mismatch\n  h\nhas type Nat but is expected to have type Int", "type_mismatch", "type mismatch"),
        ("foo.lean:20:2: error: unsolved goals\n⊢ a = b", "unsolved_goals", None),
        ("error: unknown package 'Mathlib'", "missing_import", "unknown package 'Mathlib'"),
        ("elan: toolchain 'leanprover/lean4:v4.19.0' is not installed", "missing_toolchain", None),
        ("(deterministic) timeout at `whnf`, maximum number of heartbeats (200000) has been reached", "timeout", None),
        ("foo.lean:3:1: error: unexpected token 'theorem'; expected 'by'", "syntax_error", "unexpected token"),
        ("some unexpected internal trace", "unknown", None),
    ],
)
def test_translate_lean_error_covers_common_failure_modes(raw_log, expected_code, expected_detail):
    translated = lean_setup.translate_lean_error(raw_log)
    assert translated["code"] == expected_code
    assert translated["raw_log"] == raw_log.strip()
    if expected_detail is not None:
        assert translated["detail"] and expected_detail in translated["detail"]


def test_workbench_lean_setup_routes_prepare_workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    paths.initialize_workspace(workspace)
    _patch_doctor(monkeypatch, platform_status=doctor.OK, toolchain_status=doctor.OK, mathlib_status=doctor.WARN)

    server = WorkbenchServer(workspace)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        headers = {"X-RM-Session": server.session, "Origin": server.origin}

        def request(path, *, body=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            req = urllib.request.Request(
                server.origin + path,
                data=data,
                headers={**headers, **({"Content-Type": "application/json"} if data is not None else {})},
                method="POST" if data is not None else "GET",
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))

        status_code, payload = request("/api/lean-setup")
        assert status_code == 200
        assert payload["state"] == lean_setup.STATUS_NEEDS_PREPARE
        assert list((workspace / "lean-project").iterdir()) == []

        # Reject invalid body keys.
        with pytest.raises(urllib.error.HTTPError) as exc:
            request("/api/lean-setup/prepare", body={"fetch_mathlib": "yes"})
        assert exc.value.code == 400

        # Prepare pinned Lean workspace via Workbench HTTP API without manual CLI.
        status_code, prepared = request("/api/lean-setup/prepare", body={})
        assert status_code == 200
        assert prepared["prepared"] is True
        assert prepared["project_prepared"] is True
        assert prepared["state"] == lean_setup.STATUS_MISSING_MATHLIB
        assert (workspace / "lean-project" / "lean-toolchain").is_file()
    finally:
        server.shutdown()
        server.server_close()
