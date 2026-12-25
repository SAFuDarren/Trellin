# SPDX-License-Identifier: Apache-2.0
"""Subprocess plugin workflow adapter for external writing and stage tools (#463, C1-C3/B2/B7/D4).

Executes external staged workflow/writing plugins (e.g., PaperShaper-compatible evidence maps,
outlines, section drafts, and rebuttal audits) over Plugin Protocol v1:
- Validates rm-plugin.json, plugin-request, and plugin-response using stdlib checks (and
  optional jsonschema Draft 2020-12 cross-checks when installed, keeping the minimal wheel
  dependency-free).
- Exports an immutable, JCS-hashed workspace evidence bundle (claims, verified evidence &
  assurance levels, literature sources, confirmed decisions) bound to workspace_id.
- Enforces D4 workspace permissions (network, external_models, filesystem) and rejects
  sending restricted workspace records to networked/external-model plugins.
- Runs the plugin subprocess in a clean isolated temporary workdir with zero database
  credentials, recomputes raw-byte SHA-256 of every output artifact, verifies used_basis is
  a subset of supplied basis, and archives verified deliverables.
- Records completed deliverables in rm.plugin_workflow_runs as pending_review items surfaced
  in the unified Review Inbox without mutating authoritative claims or manuscripts, supports
  approve/return, routes accepted reverse proposals through rm.offer_research_issue, and pins
  #464 customization digests into rm.customization_pins.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID, uuid4

from research_multiplier.storage import paths
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.workflows import customizations, workbench_research_issues


_NAME_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)+$")
_SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
_STAGE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_OP_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_REL_PATH_RE = re.compile(r"^(?!/)(?!.*\.\./).+$")
_SAFE_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TMP", "SYSTEMROOT", "WINDIR")
_SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"


class PluginWorkflowError(ValueError):
    """Actionable failure during plugin discovery, permission checking, execution, or review."""


def jcs_bytes(value: Any) -> bytes:
    """Serialize JSON in deterministic RFC 8785-compatible canonical form for cross-language hashing."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def jcs_sha256(value: Any) -> str:
    """Compute lowercase SHA-256 over canonical JCS UTF-8 bytes."""
    return hashlib.sha256(jcs_bytes(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cross_check_schema(schema_name: str, document: Any) -> None:
    try:
        import jsonschema
    except ImportError:
        return
    schema = json.loads((_SCHEMA_DIR / schema_name).read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    err = next(validator.iter_errors(document), None)
    if err is not None:
        loc = ".".join(str(p) for p in err.absolute_path) or "<root>"
        raise PluginWorkflowError(f"Schema {schema_name} violation at {loc}: {err.message}")


def _directory_source_sha256(plugin_dir: Path) -> str:
    root = plugin_dir.resolve()
    entries: list[dict[str, str]] = []
    for parent, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in {"__pycache__", ".git", ".venv"})
        parent_path = Path(parent)
        if any((parent_path / d).is_symlink() for d in dirs):
            raise PluginWorkflowError("Plugin directories must not contain symlinked subdirectories.")
        for fname in sorted(files):
            if fname.endswith(".pyc"):
                continue
            fpath = parent_path / fname
            if fpath.is_symlink() or not fpath.is_file():
                raise PluginWorkflowError(f"Plugin file {fname!r} must be a regular file.")
            rel = fpath.relative_to(root).as_posix()
            entries.append({"path": rel, "sha256": _file_sha256(fpath)})
    return jcs_sha256({"files": entries})


def load_plugin_manifest(plugin_dir: str | Path) -> dict[str, Any]:
    """Load, validate, and fingerprint a plugin directory's rm-plugin.json manifest."""
    root = Path(plugin_dir).expanduser().resolve()
    if root.is_symlink() or not root.is_dir():
        raise PluginWorkflowError("Plugin path must name an existing directory.")
    manifest_file = root / "rm-plugin.json"
    if manifest_file.is_symlink() or not manifest_file.is_file():
        raise PluginWorkflowError("Plugin directory is missing rm-plugin.json.")
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PluginWorkflowError(f"Invalid rm-plugin.json: {exc}") from None

    if not isinstance(manifest, dict) or manifest.get("protocol_version") != 1:
        raise PluginWorkflowError("rm-plugin.json must declare protocol_version = 1.")
    name = manifest.get("name")
    version = manifest.get("version")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise PluginWorkflowError("rm-plugin.json has an invalid dotted plugin name.")
    if not isinstance(version, str) or not _SEMVER_RE.fullmatch(version):
        raise PluginWorkflowError("rm-plugin.json requires a valid semver version.")
    if manifest.get("kind") not in {"verifier", "domain", "tool", "source"}:
        raise PluginWorkflowError("rm-plugin.json has an unsupported plugin kind.")
    entry = manifest.get("entry")
    if (
        not isinstance(entry, dict)
        or not isinstance(entry.get("command"), list)
        or not entry["command"]
        or any(not isinstance(part, str) or not part for part in entry["command"])
    ):
        raise PluginWorkflowError("rm-plugin.json entry.command must be a non-empty list of strings.")
    perms = manifest.get("permissions")
    if (
        not isinstance(perms, dict)
        or type(perms.get("network")) is not bool
        or type(perms.get("external_models")) is not bool
        or perms.get("filesystem") not in {"workdir", "workdir_and_cache"}
    ):
        raise PluginWorkflowError("rm-plugin.json permissions must declare network, external_models, and filesystem.")
    limits = manifest.get("limits")
    if (
        not isinstance(limits, dict)
        or type(limits.get("timeout_ms")) is not int
        or limits["timeout_ms"] < 1
        or type(limits.get("memory_mb")) is not int
        or limits["memory_mb"] < 1
    ):
        raise PluginWorkflowError("rm-plugin.json limits must declare positive timeout_ms and memory_mb.")

    _cross_check_schema("plugin-manifest.schema.json", manifest)
    source_sha = _directory_source_sha256(root)
    return {
        "plugin_dir": str(root),
        "manifest": manifest,
        "name": name,
        "version": version,
        "kind": manifest["kind"],
        "source_sha256": source_sha,
        "workflow_stages": list((manifest.get("capabilities") or {}).get("workflow_stages") or []),
        "ui_slot": (manifest.get("capabilities") or {}).get("ui_slot"),
    }


def discover_plugins(plugins_dir: str | Path) -> dict[str, Any]:
    """Discover installed plugins under a directory, surfacing invalid manifests safely without crashing."""
    root = Path(plugins_dir).expanduser().resolve()
    if not root.exists():
        return {"plugins": [], "slots": [], "diagnostics": []}
    if root.is_symlink() or not root.is_dir():
        raise PluginWorkflowError("Plugins directory must be a regular directory.")
    plugins: list[dict[str, Any]] = []
    slots: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        if not (child / "rm-plugin.json").exists():
            continue
        try:
            loaded = load_plugin_manifest(child)
        except PluginWorkflowError as exc:
            diagnostics.append({"directory": child.name, "error": str(exc)})
            continue
        plugins.append(loaded)
        if loaded["ui_slot"] is not None:
            slots.append(
                {
                    "plugin_name": loaded["name"],
                    "plugin_version": loaded["version"],
                    "surface": loaded["ui_slot"]["surface"],
                    "label": loaded["ui_slot"]["label"],
                    "stages": [s["key"] for s in loaded["workflow_stages"]],
                }
            )
    return {"plugins": plugins, "slots": slots, "diagnostics": diagnostics}


def enforce_plugin_permissions(
    manifest: dict[str, Any],
    *,
    sensitivity: str,
    allow_network: bool = False,
    allow_external_models: bool = False,
    config_permissions_override: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Enforce D4 workspace permissions before executing any plugin subprocess."""
    perms = manifest["permissions"]
    override = config_permissions_override or {}
    # Customization overrides can only further restrict permissions, never escalate them.
    if override.get("network") is True and not perms["network"]:
        raise PluginWorkflowError(
            "Customization config cannot grant network access not declared by the plugin manifest."
        )
    if override.get("external_models") is True and not perms["external_models"]:
        raise PluginWorkflowError(
            "Customization config cannot grant external_models access not declared by the plugin manifest."
        )
    effective_network = bool(perms["network"] and override.get("network", True))
    effective_external = bool(perms["external_models"] and override.get("external_models", True))

    if effective_network and not allow_network:
        raise PluginWorkflowError(
            f"Plugin {manifest['name']!r} requires network access; pass allow_network=True to authorize under D4."
        )
    if effective_external and not allow_external_models:
        raise PluginWorkflowError(
            f"Plugin {manifest['name']!r} requires external model calls; "
            "pass allow_external_models=True to authorize under D4."
        )
    if sensitivity == "restricted" and (effective_network or effective_external):
        raise PluginWorkflowError(
            f"Restricted workspace records cannot be sent to plugin {manifest['name']!r} "
            "when network or external_models permissions are enabled (D4)."
        )
    return {
        "network": effective_network,
        "external_models": effective_external,
        "filesystem": perms["filesystem"],
    }


def _assurance_level(ev: dict[str, Any]) -> str:
    if ev.get("needs_recheck"):
        return "stale_recheck_required"
    if ev.get("verdict") == "verified" and ev.get("diff_status") == "exact":
        if ev.get("review_status") == "approved":
            return "verified_approved"
        return "verified_pending_review"
    if ev.get("verdict") == "refuted":
        return "refuted"
    return "unverified"


def export_workspace_bundle(
    store: Any,
    *,
    claim_ids: list[str | UUID] | None = None,
    role: str = "human",
) -> dict[str, Any]:
    """Export an immutable, JCS-hashed snapshot of selected workspace records for a plugin stage."""
    bindings = store.query(role, "SELECT workspace_id, database_id FROM rm.current_workspace_binding()")
    if not bindings or not bindings[0]["workspace_id"]:
        raise PluginWorkflowError("Bind the research workspace to PostgreSQL before running workflow plugins.")
    workspace_id = str(bindings[0]["workspace_id"])

    if claim_ids:
        uuids = [str(UUID(str(cid))) for cid in claim_ids]
        claims = store.query(
            role,
            """
            SELECT id::text AS id, title, domain, sensitivity, statement, contract_sha256, status
            FROM rm.claims
            WHERE id = ANY(%s::uuid[])
            ORDER BY id ASC
            """,
            uuids,
        )
        if len(claims) != len(set(uuids)):
            raise PluginWorkflowError("One or more requested claims do not exist in the bound workspace.")
    else:
        claims = store.query(
            role,
            """
            SELECT id::text AS id, title, domain, sensitivity, statement, contract_sha256, status
            FROM rm.claims
            ORDER BY id ASC
            LIMIT 100
            """,
        )

    selected_ids = [c["id"] for c in claims]
    evidence: list[dict[str, Any]] = []
    literature_rows: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    basis_items: list[dict[str, Any]] = []

    if selected_ids:
        raw_ev = store.query(
            role,
            """
            SELECT id::text AS id, claim_id::text AS claim_id, kind::text AS kind,
                   verdict, diff_status, review_status, needs_recheck, issuance_sha256
            FROM rm.evidence_foundation_status
            WHERE claim_id = ANY(%s::uuid[])
            ORDER BY id ASC
            """,
            selected_ids,
        )
        evidence = [{**row, "assurance_level": _assurance_level(row)} for row in raw_ev]
        literature_rows = store.query(
            role,
            """
            SELECT id::text AS id, claim_id::text AS claim_id, source_sha256,
                   body ->> 'identifier' AS identifier, body ->> 'title' AS title,
                   confirmed_at IS NOT NULL AS confirmed, retired
            FROM rm.literature_source_status
            WHERE claim_id = ANY(%s::uuid[])
            ORDER BY id ASC
            """,
            selected_ids,
        )
        decisions = store.query(
            role,
            """
            SELECT id::text AS id, claim_id::text AS claim_id, evidence_id::text AS evidence_id,
                   action, decided_by, actor_ref, reason, decided_at::text AS decided_at
            FROM rm.decisions
            WHERE claim_id = ANY(%s::uuid[])
            ORDER BY decided_at ASC, id ASC
            """,
            selected_ids,
        )

    raw_basis = store.query(
        role,
        """
        SELECT id::text AS id, version, version_sha256 AS sha256, body ->> 'kind' AS kind, body
        FROM rm.formal_item_status
        WHERE admitted AND NOT needs_recheck
        ORDER BY id ASC
        LIMIT 200
        """,
    )
    basis_items = [
        {
            "id": row["id"],
            "version": int(row["version"]),
            "sha256": row["sha256"],
            "kind": row["kind"] or "basis",
            "body": row["body"],
        }
        for row in raw_basis
    ]

    sensitivity = "restricted" if any(c["sensitivity"] == "restricted" for c in claims) else "public"
    bundle = {
        "format_version": 1,
        "workspace_id": workspace_id,
        "sensitivity": sensitivity,
        "claims": claims,
        "evidence": evidence,
        "literature": literature_rows,
        "decisions": decisions,
        "basis": basis_items,
    }
    return {
        "workspace_id": workspace_id,
        "sensitivity": sensitivity,
        "bundle_sha256": jcs_sha256(bundle),
        "bundle": bundle,
    }


def _validate_and_verify_response(
    raw_response: Any,
    *,
    request_id: str,
    manifest: dict[str, Any],
    allowed_basis_ids: set[str],
    workdir: Path,
) -> dict[str, Any]:
    if not isinstance(raw_response, dict):
        raise PluginWorkflowError("Plugin response must be a JSON object.")
    if raw_response.get("protocol_version") != 1:
        raise PluginWorkflowError("Plugin response must declare protocol_version = 1.")
    if raw_response.get("request_id") != request_id:
        raise PluginWorkflowError("Plugin response request_id does not match the issued request.")
    status = raw_response.get("status")
    if status not in {"completed", "rejected", "failed"}:
        raise PluginWorkflowError(f"Unsupported plugin response status {status!r}.")

    plugin_info = raw_response.get("plugin")
    if (
        not isinstance(plugin_info, dict)
        or plugin_info.get("name") != manifest["name"]
        or plugin_info.get("version") != manifest["version"]
        or not isinstance(plugin_info.get("source_sha256"), str)
        or not _SHA256_RE.fullmatch(plugin_info["source_sha256"])
    ):
        raise PluginWorkflowError("Plugin response plugin identity does not match the manifest.")

    used_basis = raw_response.get("used_basis") or []
    if not isinstance(used_basis, list) or any(not isinstance(b, str) or not _UUID_RE.fullmatch(b) for b in used_basis):
        raise PluginWorkflowError("Plugin response used_basis must be a list of UUID strings.")
    if not set(used_basis) <= allowed_basis_ids:
        raise PluginWorkflowError("Plugin response used_basis references basis IDs not supplied in the request.")

    if status == "completed" and (not raw_response.get("evidence_kind") or "used_basis" not in raw_response):
        raise PluginWorkflowError("Completed plugin response requires evidence_kind and used_basis.")

    _cross_check_schema("plugin-response.schema.json", raw_response)

    # Recompute raw-byte SHA-256 for every artifact and never trust plugin-supplied digests.
    resolved_workdir = workdir.resolve()
    verified_artifacts: dict[str, dict[str, Any]] = {}
    for item in raw_response.get("artifacts") or []:
        rel = item["path"]
        if not _REL_PATH_RE.fullmatch(rel) or "\\" in rel:
            raise PluginWorkflowError(f"Plugin artifact path {rel!r} is invalid.")
        target = (resolved_workdir / PurePosixPath(rel)).resolve()
        if not target.is_relative_to(resolved_workdir) or target.is_symlink() or not target.is_file():
            raise PluginWorkflowError(f"Plugin artifact {rel!r} is missing or escapes workdir.")
        actual_sha = _file_sha256(target)
        if actual_sha != item["sha256"]:
            raise PluginWorkflowError(
                f"Plugin artifact {rel!r} digest mismatch (reported {item['sha256']}, actual {actual_sha})."
            )
        verified_artifacts[rel] = {
            "path": rel,
            "sha256": actual_sha,
            "media_type": item.get("media_type") or "application/octet-stream",
            "role": item.get("role") or "deliverable",
            "bytes": target.read_bytes(),
        }

    deliverables: list[dict[str, Any]] = []
    for deliv in raw_response.get("deliverables") or []:
        apath = deliv["artifact_path"]
        if apath not in verified_artifacts:
            raise PluginWorkflowError(
                f"Deliverable {deliv['title']!r} references artifact_path {apath!r} not present in verified artifacts."
            )
        deliverables.append(
            {
                "kind": deliv["kind"],
                "title": deliv["title"],
                "artifact_path": apath,
                "artifact_sha256": verified_artifacts[apath]["sha256"],
                "media_type": verified_artifacts[apath]["media_type"],
                "summary": deliv["summary"],
                "evidence_refs": list(deliv.get("evidence_refs") or []),
                **({"metadata": deliv["metadata"]} if "metadata" in deliv else {}),
            }
        )

    reverse_proposals = list(raw_response.get("reverse_proposals") or [])
    return {
        "status": status,
        "evidence_kind": raw_response.get("evidence_kind"),
        "used_basis": list(used_basis),
        "artifacts": verified_artifacts,
        "deliverables": deliverables,
        "reverse_proposals": reverse_proposals,
        "messages": list(raw_response.get("messages") or []),
        "result": raw_response.get("result") or {},
        "response_sha256": jcs_sha256(raw_response),
    }


def _stage_spec(loaded: dict[str, Any], stage: str) -> dict[str, Any]:
    if not isinstance(stage, str) or not _STAGE_RE.fullmatch(stage):
        raise PluginWorkflowError(f"Invalid workflow stage name {stage!r}.")
    stages = loaded["workflow_stages"]
    for item in stages:
        if item["key"] == stage:
            return item
    raise PluginWorkflowError(f"Plugin {loaded['name']!r} does not declare workflow stage {stage!r}.")


def run_stage(
    store: Any,
    plugin_dir: str | Path,
    *,
    stage: str,
    actor: str,
    claim_ids: list[str | UUID] | None = None,
    config_id: str | None = None,
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
    allow_network: bool = False,
    allow_external_models: bool = False,
    parameters: dict[str, Any] | None = None,
    role: str = "human",
) -> dict[str, Any]:
    """Run one external workflow plugin stage in an isolated subprocess and record reviewable deliverables."""
    loaded = load_plugin_manifest(plugin_dir)
    manifest = loaded["manifest"]
    stage_spec = _stage_spec(loaded, stage)

    # Resolve optional #464 plugin_config customization and check schema_version compatibility.
    config_item: dict[str, Any] | None = None
    config_warnings: list[dict[str, Any]] = []
    if config_id is not None:
        config_item = customizations.inspect_customization(
            "plugin_config", config_id, workspace=workspace, user_dir=user_dir
        )
        if config_item["document"]["plugin_name"] != loaded["name"]:
            raise PluginWorkflowError(
                f"Customization plugin_config/{config_id} targets {config_item['document']['plugin_name']!r}, "
                f"not {loaded['name']!r}."
            )
        expected_cfg_ver = stage_spec.get("config_schema_version")
        if expected_cfg_ver is not None and config_item["schema_version"] != expected_cfg_ver:
            config_warnings.append(
                {
                    "code": "plugin.config_schema_mismatch",
                    "configured_schema_version": config_item["schema_version"],
                    "expected_schema_version": expected_cfg_ver,
                    "message": (
                        f"Plugin {loaded['name']!r} stage {stage!r} expects config_schema_version={expected_cfg_ver}, "
                        f"got {config_item['schema_version']}."
                    ),
                }
            )

    exported = export_workspace_bundle(store, claim_ids=claim_ids, role=role)
    perms_override = config_item["document"].get("permissions_override") if config_item else None
    effective_perms = enforce_plugin_permissions(
        manifest,
        sensitivity=exported["sensitivity"],
        allow_network=allow_network,
        allow_external_models=allow_external_models,
        config_permissions_override=perms_override,
    )

    request_id = str(uuid4())
    primary_claim_id = (
        str(UUID(str(claim_ids[0])))
        if claim_ids
        else (exported["bundle"]["claims"][0]["id"] if exported["bundle"]["claims"] else str(uuid4()))
    )
    claim_ref_for_db = (
        str(UUID(str(claim_ids[0])))
        if claim_ids
        else (exported["bundle"]["claims"][0]["id"] if exported["bundle"]["claims"] else None)
    )
    operation = manifest["capabilities"]["operations"][0]
    if not _OP_RE.fullmatch(operation):
        raise PluginWorkflowError(f"Unsupported plugin operation name {operation!r}.")

    with TemporaryDirectory(prefix="rm-plugin-stage-") as temp_root:
        workdir = Path(temp_root)
        bundle_file = workdir / "workspace_bundle.json"
        bundle_bytes = jcs_bytes(exported["bundle"])
        bundle_file.write_bytes(bundle_bytes)
        bundle_file_sha = hashlib.sha256(bundle_bytes).hexdigest()

        request_doc: dict[str, Any] = {
            "protocol_version": 1,
            "request_id": request_id,
            "operation": operation,
            "stage": stage,
            "subject": {"claim_id": primary_claim_id},
            "inputs": {
                "artifacts": [
                    {
                        "path": "workspace_bundle.json",
                        "sha256": bundle_file_sha,
                        "media_type": "application/json",
                        "role": "workspace_bundle",
                    }
                ],
                "basis": exported["bundle"]["basis"],
            },
            "workspace_bundle": {
                "bundle_sha256": exported["bundle_sha256"],
                "workspace_id": exported["workspace_id"],
                "sensitivity": exported["sensitivity"],
                "bundle_path": "workspace_bundle.json",
            },
            "parameters": dict(parameters or {}),
            "limits": dict(manifest["limits"]),
        }
        if config_item is not None:
            request_doc["customization"] = {
                "scope": config_item["scope"],
                "kind": config_item["kind"],
                "id": config_item["id"],
                "schema_version": config_item["schema_version"],
                "content_sha256": config_item["content_sha256"],
                "settings": config_item["document"]["settings"],
            }
        _cross_check_schema("plugin-request.schema.json", request_doc)

        request_path = workdir / "request.json"
        response_path = workdir / "response.json"
        request_path.write_bytes(jcs_bytes(request_doc))

        # Minimal isolated environment: zero DB DSNs or workspace secrets enter the subprocess.
        env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
        env.update(
            {
                "RM_PLUGIN_REQUEST": str(request_path),
                "RM_PLUGIN_RESPONSE": str(response_path),
                "RM_PLUGIN_WORKDIR": str(workdir),
                "RM_PLUGIN_DIR": loaded["plugin_dir"],
            }
        )
        timeout_s = max(1.0, manifest["limits"]["timeout_ms"] / 1000.0)
        command = [
            str(Path(loaded["plugin_dir"]) / part)
            if idx > 0 and (Path(loaded["plugin_dir"]) / part).is_file()
            else part
            for idx, part in enumerate(manifest["entry"]["command"])
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=workdir,
                env=env,
                capture_output=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise PluginWorkflowError(f"Plugin {loaded['name']!r} timed out after {timeout_s:.1f}s.") from None
        except OSError as exc:
            raise PluginWorkflowError(f"Failed to launch plugin {loaded['name']!r}: {exc}") from None

        if completed.returncode != 0:
            stderr_tail = completed.stderr.decode("utf-8", errors="replace").strip()[:400]
            raise PluginWorkflowError(
                f"Plugin {loaded['name']!r} exited with code {completed.returncode}: {stderr_tail}"
            )
        if response_path.is_symlink() or not response_path.is_file():
            raise PluginWorkflowError(f"Plugin {loaded['name']!r} did not write response.json.")
        try:
            raw_response = json.loads(response_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise PluginWorkflowError(f"Plugin {loaded['name']!r} wrote invalid response.json: {exc}") from None

        allowed_basis = {item["id"] for item in exported["bundle"]["basis"]}
        verified = _validate_and_verify_response(
            raw_response,
            request_id=request_id,
            manifest=manifest,
            allowed_basis_ids=allowed_basis,
            workdir=workdir,
        )

        # Archive every verified output artifact into the workspace object store.
        archive = Artifacts(paths.object_store(), workspace=False)
        archived_refs: dict[str, Any] = {}
        for rel_path, art in verified["artifacts"].items():
            archived_refs[rel_path] = archive.put_bytes(art["bytes"])
        deliverables_with_uris = [
            {
                **deliv,
                "artifact_uri": archived_refs[deliv["artifact_path"]]["uri"],
            }
            for deliv in verified["deliverables"]
        ]

    plugin_record = {
        "request_id": request_id,
        "operation": operation,
        "evidence_kind": verified["evidence_kind"],
        "used_basis": verified["used_basis"],
        "permissions": effective_perms,
        "messages": verified["messages"],
        "result": verified["result"],
        "warnings": config_warnings,
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    [saved] = store.query(
        role,
        """
        SELECT rm.record_plugin_workflow_run(
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        ) AS record
        """,
        UUID(exported["workspace_id"]),
        UUID(claim_ref_for_db) if claim_ref_for_db else None,
        loaded["name"],
        loaded["version"],
        loaded["source_sha256"],
        stage,
        verified["status"],
        exported["sensitivity"],
        exported["bundle_sha256"],
        config_item["content_sha256"] if config_item else None,
        verified["response_sha256"],
        store.json(deliverables_with_uris),
        store.json(verified["reverse_proposals"]),
        store.json(plugin_record),
        actor,
    )
    run_row = saved["record"]

    # Pin #464 customization digest onto this plugin run when a config customization was used (B7).
    if config_item is not None:
        customizations.pin_for_run(
            store,
            "plugin_run",
            run_row["id"],
            kind="plugin_config",
            customization_id=config_item["id"],
            actor=actor,
            workspace=workspace,
            user_dir=user_dir,
            role=role,
        )

    return run_row


def installed(store: Any, *, role: str = "human") -> bool:
    rows = store.query(role, "SELECT to_regclass('rm.plugin_workflow_runs') IS NOT NULL AS installed")
    return bool(rows and rows[0]["installed"])


def list_runs(
    store: Any,
    *,
    review_status: str | None = None,
    role: str = "human",
) -> list[dict[str, Any]]:
    """List recorded plugin workflow runs for the bound workspace (works even after plugin uninstall)."""
    bindings = store.query(role, "SELECT workspace_id FROM rm.current_workspace_binding()")
    if not bindings or not bindings[0]["workspace_id"]:
        return []
    [row] = store.query(
        role,
        "SELECT rm.list_plugin_workflow_runs(%s, %s) AS items",
        bindings[0]["workspace_id"],
        review_status,
    )
    return list(row["items"])


def pending_inbox_items(store: Any) -> list[dict[str, Any]]:
    """Project pending plugin workflow deliverables into the unified Review Inbox shape."""
    if not installed(store):
        return []
    pending = list_runs(store, review_status="pending_review")
    items: list[dict[str, Any]] = []
    for run in pending:
        recorded_at = run["recorded_at"]
        waiting = (
            datetime.fromisoformat(recorded_at.replace("Z", "+00:00")) if isinstance(recorded_at, str) else recorded_at
        )
        titles = [d["title"] for d in run["deliverables"]][:3]
        summary = ", ".join(titles) if titles else f"{run['plugin_name']} ({run['stage']})"
        items.append(
            {
                "priority": 35,
                "kind": "review_plugin_deliverable",
                "claim_id": UUID(run["claim_id"]) if run.get("claim_id") else None,
                "item_id": UUID(run["id"]),
                "waiting_since": waiting,
                "question": f"Review plugin deliverable from {run['plugin_name']} stage '{run['stage']}': {summary}",
                "detail": {
                    "plugin_name": run["plugin_name"],
                    "plugin_version": run["plugin_version"],
                    "stage": run["stage"],
                    "input_bundle_sha256": run["input_bundle_sha256"],
                    "deliverable_count": len(run["deliverables"]),
                    "reverse_proposal_count": len(run["reverse_proposals"]),
                },
            }
        )
    return items


def review_run(
    store: Any,
    run_id: str | UUID,
    *,
    decision: str,
    actor: str,
    reason: str,
    accept_reverse_proposals: bool = False,
) -> dict[str, Any]:
    """Approve or return a plugin deliverable; optionally route reverse proposals to Research Issue offers."""
    if decision not in {"approve", "return"}:
        raise PluginWorkflowError("Review decision must be 'approve' or 'return'.")
    target_id = UUID(str(run_id))

    offered_ids: list[str] = []
    if decision == "approve" and accept_reverse_proposals:
        runs = list_runs(store)
        matched = next((r for r in runs if r["id"] == str(target_id)), None)
        if matched is None:
            raise PluginWorkflowError("Plugin workflow run was not found in this workspace.")
        for proposal in matched["reverse_proposals"]:
            direction: dict[str, Any] = {
                "title": proposal["title"],
                "question": proposal["question"],
                "deliverable": proposal["deliverable"],
                "acceptance_criteria": proposal["acceptance_criteria"],
                "required_capabilities": proposal["required_capabilities"],
            }
            if proposal.get("claim_id"):
                direction["claim_id"] = proposal["claim_id"]
            offered = workbench_research_issues.offer(
                store,
                {"offer_id": str(uuid4()), "direction": direction, "inputs": []},
                lambda: None,
            )
            offered_ids.append(offered["issue"]["id"])

    [saved] = store.query(
        "human",
        "SELECT rm.review_plugin_workflow_run(%s, %s, %s, %s, %s) AS record",
        target_id,
        decision,
        actor,
        reason,
        store.json(offered_ids),
    )
    return saved["record"]
