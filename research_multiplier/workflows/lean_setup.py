"""Guided Lean 4.19.0 setup, Mathlib cache preparation, and readable error translation."""

from pathlib import Path
import re
import shutil
import subprocess

from research_multiplier.proof import packaged_lean
from research_multiplier.storage import paths
from research_multiplier.workflows import doctor


PINNED_LEAN_TOOLCHAIN = doctor.LEAN_TOOLCHAIN
STATUS_READY = "ready"
STATUS_NEEDS_PREPARE = "needs_prepare"
STATUS_MISSING_TOOLCHAIN = "missing_toolchain"
STATUS_MISSING_MATHLIB = "missing_mathlib"
STATUS_UNSUPPORTED_PLATFORM = "unsupported_platform"

_MATHLIB_TIMEOUT_SECONDS = 600
_MAX_RAW_LOG_CHARS = 8000
_MAX_DETAIL_CHARS = 160

_ERROR_PATTERNS = (
    (
        "missing_toolchain",
        re.compile(
            r"(?:neither elan nor lean|no default toolchain|toolchain\s+\S+\s+is not installed"
            r"|elan:.*not found|lean:.*not found|lake:.*not found|command not found.*(?:lean|lake|elan))",
            re.IGNORECASE,
        ),
    ),
    (
        "timeout",
        re.compile(
            r"(?:deterministic\s+timeout|maximum\s+recursion\s+depth|exceeded.*heartbeats"
            r"|timed?\s*out|timeout\s+expired)",
            re.IGNORECASE,
        ),
    ),
    (
        "missing_import",
        re.compile(
            r"(?:unknown\s+(?:package|module\s+prefix)|object\s+file\s+.*of\s+module\s+.*does\s+not\s+exist"
            r"|invalid\s+import|failed\s+to\s+read\s+.*Mathlib|no\s+such\s+file\s+or\s+directory.*Mathlib)",
            re.IGNORECASE,
        ),
    ),
    (
        "unknown_identifier",
        re.compile(r"unknown\s+(?:identifier|constant)\s+['‘`]?([^\s'’`\n:]+)['’`]?", re.IGNORECASE),
    ),
    (
        "type_mismatch",
        re.compile(
            r"(?:application\s+type\s+mismatch|type\s+mismatch|failed\s+to\s+synthesize)",
            re.IGNORECASE,
        ),
    ),
    (
        "unsolved_goals",
        re.compile(r"(?:unsolved\s+goals|declaration\s+uses\s+'sorry')", re.IGNORECASE),
    ),
    (
        "syntax_error",
        re.compile(
            r"(?:expected\s+token|unexpected\s+token|unexpected\s+end\s+of\s+input|invalid\s+syntax)",
            re.IGNORECASE,
        ),
    ),
)


class LeanSetupError(ValueError):
    """A fixed error code safe for the workbench HTTP API."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _trim(text, limit):
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def translate_lean_error(raw_log):
    """Map a raw Lean/Lake/elan diagnostic onto a stable code while keeping the raw log."""
    text = raw_log if isinstance(raw_log, str) else str(raw_log or "")
    normalized = _trim(text, _MAX_RAW_LOG_CHARS)
    if not normalized:
        return {"code": "unknown", "detail": None, "raw_log": ""}
    for code, pattern in _ERROR_PATTERNS:
        match = pattern.search(normalized)
        if not match:
            continue
        detail = None
        if match.lastindex:
            detail = _trim(match.group(1), _MAX_DETAIL_CHARS) or None
        elif code in {"missing_import", "type_mismatch", "syntax_error"}:
            first_line = next((line.strip() for line in normalized.splitlines() if pattern.search(line)), "")
            detail = _trim(first_line, _MAX_DETAIL_CHARS) or None
        return {"code": code, "detail": detail, "raw_log": normalized}
    return {"code": "unknown", "detail": None, "raw_log": normalized}


def _resolve_workspace(workspace):
    target = Path(workspace) if workspace is not None else paths.active_workspace()
    if target is None or not target.is_dir():
        raise LeanSetupError("lean_setup.invalid")
    return target.resolve()


def lean_environment_status(workspace=None):
    """Read-only inspection of platform, pinned project files, Lean 4.19.0, and Mathlib cache."""
    resolved = _resolve_workspace(workspace)
    check = doctor.Doctor()
    check.workspace = resolved
    check.lean_platform()
    check.lean_project()
    check.lean_toolchain()
    check.mathlib()

    platform_ok = check.status("lean-platform") == doctor.OK
    project_ok = check.status("lean-project") == doctor.OK
    toolchain_status = check.status("lean-toolchain")
    toolchain_installed = toolchain_status in (doctor.OK, doctor.WARN)
    toolchain_default = toolchain_status == doctor.OK
    mathlib_ready = check.status("mathlib") == doctor.OK

    if not platform_ok:
        state = STATUS_UNSUPPORTED_PLATFORM
    elif not toolchain_installed:
        state = STATUS_MISSING_TOOLCHAIN
    elif not project_ok:
        state = STATUS_NEEDS_PREPARE
    elif not mathlib_ready:
        state = STATUS_MISSING_MATHLIB
    else:
        state = STATUS_READY

    return {
        "state": state,
        "toolchain": PINNED_LEAN_TOOLCHAIN,
        "platform_supported": platform_ok,
        "project_prepared": project_ok,
        "toolchain_installed": toolchain_installed,
        "toolchain_default": toolchain_default,
        "mathlib_ready": mathlib_ready,
        "lean_core_ready": platform_ok and project_ok and toolchain_installed,
        "can_prepare": platform_ok and not project_ok,
        "can_fetch_mathlib": platform_ok and project_ok and toolchain_installed and not mathlib_ready,
    }


def _run_lake_cache(lake_executable, project_dir):
    try:
        completed = subprocess.run(
            [lake_executable, "exe", "cache", "get"],
            cwd=project_dir,
            capture_output=True,
            text=True,
            timeout=_MATHLIB_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "", "lake exe cache get timed out."
    except OSError as error:
        return 127, "", str(error)
    return completed.returncode, completed.stdout, completed.stderr


def prepare_lean_environment(workspace=None, *, fetch_mathlib=False, lake_runner=None):
    """Prepare the pinned Lean project directory and optionally fetch the Mathlib cache."""
    if type(fetch_mathlib) is not bool:
        raise LeanSetupError("lean_setup.invalid")
    resolved = _resolve_workspace(workspace)
    status = lean_environment_status(resolved)
    if not status["platform_supported"]:
        raise LeanSetupError("lean_setup.unsupported_platform")

    project_dir = resolved / "lean-project"
    prepared_now = False
    if not status["project_prepared"]:
        try:
            packaged_lean.prepare(None, project_dir)
            prepared_now = True
        except (OSError, ValueError) as error:
            updated = lean_environment_status(resolved)
            return {
                **updated,
                "prepared": False,
                "mathlib_fetched": False,
                "error": translate_lean_error(str(error)),
            }

    mathlib_fetched = False
    diagnostic = None
    if fetch_mathlib:
        refreshed = lean_environment_status(resolved)
        if not refreshed["toolchain_installed"]:
            raise LeanSetupError("lean_setup.missing_toolchain")
        lake = shutil.which("lake") if lake_runner is None else "lake"
        if not lake:
            raise LeanSetupError("lean_setup.missing_toolchain")
        runner = lake_runner or _run_lake_cache
        returncode, stdout, stderr = runner(lake, project_dir)
        if returncode == 0:
            mathlib_fetched = True
        else:
            combined = "\n".join(part for part in (stderr, stdout) if part and part.strip())
            diagnostic = translate_lean_error(combined or "lake exe cache get failed.")

    final_status = lean_environment_status(resolved)
    result = {
        **final_status,
        "prepared": prepared_now or final_status["project_prepared"],
        "mathlib_fetched": mathlib_fetched,
    }
    if diagnostic is not None:
        result["error"] = diagnostic
    return result
