# SPDX-License-Identifier: Apache-2.0
"""Manage user-authored and project-scoped customization files with validation and B7 pinning (#464).

Scope precedence (lowest to highest):
    builtin < user < project

Storage layout (plain JSON files + validated manifest.json):
    <root>/
        manifest.json
        workflow_templates/<id>.json
        plugin_configs/<id>.json
        skills/<id>.json
        prompts/<id>.json

Invariants:
- Malformed user or project files surface actionable validation diagnostics without breaking
  unrelated built-in or valid customizations.
- Editing a customization file after a run never alters historical pinned SHA-256 digests
  recorded in rm.customization_pins (B7).
- Project-level customizations live inside <workspace>/customizations/ and are archived and
  restored cleanly by project_archive.backup / restore; user-level customizations live outside
  any workspace and never leak into project archives.
- Private (`restricted`) customizations are excluded from packs/exports unless explicitly
  authorized (D4).
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
from typing import Any
from uuid import UUID

import jsonschema

from research_multiplier.protocol.serialization import fingerprint, json_text
from research_multiplier.storage import local_settings, paths


KINDS = ("workflow_template", "plugin_config", "skill", "prompt")
SCOPES = ("builtin", "user", "project")
WRITABLE_SCOPES = ("user", "project")
SENSITIVITIES = ("public", "restricted")
KIND_DIRS = {
    "workflow_template": "workflow_templates",
    "plugin_config": "plugin_configs",
    "skill": "skills",
    "prompt": "prompts",
}
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "customization.schema.json"
_SCHEMA_CACHE: dict[str, Any] | None = None


_BUILTINS: tuple[dict[str, Any], ...] = (
    {
        "format_version": 1,
        "kind": "workflow_template",
        "id": "proof-execution-review",
        "schema_version": 1,
        "name": "Proof execution & independent review",
        "summary": "Propose a scoped task, execute proof work, and audit every step before admission.",
        "stages": [
            {"key": "propose", "role": "proposer", "instructions": "Frame exact hypotheses, scope, and checks."},
            {"key": "execute", "role": "executor", "instructions": "Produce verifiable steps and cite exact evidence."},
            {
                "key": "review",
                "role": "reviewer",
                "instructions": "Audit assumptions, quantifier scope, and edge cases.",
            },
        ],
        "roles": {
            "proposer": "Define verifiable acceptance criteria and exact starting scope.",
            "executor": "Separate proved facts from open obligations.",
            "reviewer": "Return any unverified or hand-waved step for rework.",
        },
        "advancement_policy": "human_gate",
        "promotion_policy": "promote_to_library",
        "sensitivity": "public",
    },
    {
        "format_version": 1,
        "kind": "workflow_template",
        "id": "literature-research",
        "schema_version": 1,
        "name": "Parallel literature research & synthesis",
        "summary": "Fan out source retrieval in parallel, synthesize findings, and audit evidence alignment.",
        "stages": [
            {
                "key": "retrieve",
                "role": "executor",
                "parallel": True,
                "instructions": "Collect verifiable source records.",
            },
            {
                "key": "synthesize",
                "role": "executor",
                "parallel": False,
                "instructions": "Align scope, metrics, and deltas.",
            },
            {
                "key": "review",
                "role": "reviewer",
                "parallel": False,
                "instructions": "Verify every citation and claim boundary.",
            },
        ],
        "advancement_policy": "human_gate",
        "promotion_policy": "report_only",
        "sensitivity": "public",
    },
    {
        "format_version": 1,
        "kind": "prompt",
        "id": "rigorous-proof-reviewer",
        "schema_version": 1,
        "name": "Rigorous proof reviewer prompt",
        "role": "reviewer",
        "template": (
            "Audit every step of the candidate proof under the exact frozen scope {{claim_id}}. "
            "Verify hypotheses, quantifier order, edge cases, and dependency freshness."
        ),
        "variables": ["claim_id"],
        "sensitivity": "public",
    },
    {
        "format_version": 1,
        "kind": "skill",
        "id": "counterexample-first",
        "schema_version": 1,
        "name": "Counterexample-first screening",
        "description": "Stress-test conjectures on small and boundary cases before investing in a full proof.",
        "triggers": ["conjecture", "proof_attempt", "boundary_check"],
        "instructions": (
            "Test degenerate, small-parameter, and adversarial regimes first. Report any verified counterexample "
            "or sharpened hypothesis immediately instead of forcing an invalid reduction."
        ),
        "tools": ["finite_screen", "reproducible_computation"],
        "sensitivity": "public",
    },
)


def _schema() -> dict[str, Any]:
    global _SCHEMA_CACHE
    if _SCHEMA_CACHE is None:
        loaded: dict[str, Any] = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
        _SCHEMA_CACHE = loaded
        return loaded
    return _SCHEMA_CACHE


def _validate_id(value: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ValueError("Customization ID must match ^[a-z0-9][a-z0-9._-]{0,79}$.")
    return value


def _validate_kind(value: str) -> str:
    if not isinstance(value, str) or value not in KINDS:
        raise ValueError(f"Unsupported customization kind {value!r}; expected one of {', '.join(KINDS)}.")
    return value


def _validate_scope(value: str, *, writable: bool = False) -> str:
    allowed = WRITABLE_SCOPES if writable else SCOPES
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"Unsupported scope {value!r}; expected one of {', '.join(allowed)}.")
    return value


def validate_document(document: Any, *, expected_kind: str | None = None, expected_id: str | None = None) -> list[str]:
    """Validate a customization JSON document against customization.schema.json, returning error messages."""
    errors: list[str] = []
    if not isinstance(document, dict):
        return ["Customization file must contain a JSON object."]
    kind = document.get("kind")
    if expected_kind is not None and kind != expected_kind:
        errors.append(f"Expected kind {expected_kind!r}, got {kind!r}.")
    if expected_id is not None and document.get("id") != expected_id:
        errors.append(f"Expected id {expected_id!r} matching filename, got {document.get('id')!r}.")
    if kind not in KINDS:
        errors.append(f"Unsupported customization kind {kind!r}.")
        return errors

    schema = _schema()
    subschema = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": f"#/$defs/{kind}",
    }
    validator = jsonschema.Draft202012Validator(subschema)
    for err in sorted(validator.iter_errors(document), key=lambda item: list(item.absolute_path)):
        location = ".".join(str(part) for part in err.absolute_path) or "<root>"
        errors.append(f"{location}: {err.message}")
    return errors


def validate_manifest(document: Any) -> list[str]:
    """Validate a scope's manifest.json index against customization.schema.json#/$defs/manifest."""
    if not isinstance(document, dict):
        return ["Manifest must contain a JSON object."]
    schema = _schema()
    subschema = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": "#/$defs/manifest",
    }
    validator = jsonschema.Draft202012Validator(subschema)
    return [
        f"{'.'.join(str(p) for p in err.absolute_path) or '<root>'}: {err.message}"
        for err in sorted(validator.iter_errors(document), key=lambda item: list(item.absolute_path))
    ]


def user_customizations_dir(user_dir: str | Path | None = None) -> Path:
    """Resolve the device-local user customization root outside any project workspace."""
    if user_dir is not None:
        return Path(user_dir).expanduser().resolve()
    configured = os.environ.get("RM_USER_CUSTOMIZATIONS_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return local_settings.settings_directory() / "customizations"


def project_customizations_dir(workspace: str | Path | None = None) -> Path | None:
    """Resolve the workspace-scoped customization root (<workspace>/customizations)."""
    if workspace is not None:
        return paths.workspace_details(workspace) / "customizations"
    active = paths.active_workspace()
    return (active / "customizations") if active is not None else None


def _scope_root(scope: str, *, workspace: str | Path | None = None, user_dir: str | Path | None = None) -> Path:
    _validate_scope(scope, writable=True)
    if scope == "user":
        return user_customizations_dir(user_dir)
    root = project_customizations_dir(workspace)
    if root is None:
        raise ValueError("Select a research workspace before managing project-level customizations.")
    return root


def _safe_file(root: Path, relative: str) -> Path:
    rel = PurePosixPath(relative)
    if rel.is_absolute() or ".." in rel.parts or "\\" in relative:
        raise ValueError(f"Unsafe customization path: {relative!r}")
    target = (root / rel).resolve()
    resolved_root = root.resolve()
    if not target.is_relative_to(resolved_root):
        raise ValueError(f"Customization path escapes scope root: {relative!r}")
    return target


def _relative_path(kind: str, customization_id: str) -> str:
    return f"{KIND_DIRS[kind]}/{customization_id}.json"


def _read_manifest(root: Path) -> tuple[dict[tuple[str, str], dict[str, Any]], list[dict[str, Any]]]:
    manifest_file = root / "manifest.json"
    if not manifest_file.exists():
        return {}, []
    if manifest_file.is_symlink() or not manifest_file.is_file():
        return {}, [{"path": "manifest.json", "errors": ["manifest.json must be a regular file."]}]
    try:
        raw = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {}, [{"path": "manifest.json", "errors": [f"Invalid JSON: {exc}"]}]
    errs = validate_manifest(raw)
    if errs:
        return {}, [{"path": "manifest.json", "errors": errs}]
    by_key = {(entry["kind"], entry["id"]): entry for entry in raw["entries"]}
    return by_key, []


def _write_manifest(root: Path, entries: dict[tuple[str, str], dict[str, Any]]) -> None:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    ordered = [entries[key] for key in sorted(entries)]
    manifest = {"format_version": 1, "entries": ordered}
    errs = validate_manifest(manifest)
    if errs:
        raise ValueError(f"Internal manifest validation failed: {'; '.join(errs)}")
    target = root / "manifest.json"
    target.write_text(json_text(manifest) + "\n", encoding="utf-8")


def _scan_scope(
    scope: str,
    root: Path | None,
    *,
    kind_filter: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if scope == "builtin":
        items = []
        for raw in _BUILTINS:
            if kind_filter and raw["kind"] != kind_filter:
                continue
            doc = deepcopy(raw)
            items.append(
                {
                    "scope": "builtin",
                    "kind": doc["kind"],
                    "id": doc["id"],
                    "enabled": True,
                    "valid": True,
                    "sensitivity": doc["sensitivity"],
                    "schema_version": doc["schema_version"],
                    "content_sha256": fingerprint(doc),
                    "path": None,
                    "document": doc,
                    "errors": [],
                }
            )
        return items, []

    if root is None or not root.exists():
        return [], []
    if root.is_symlink() or not root.is_dir():
        return [], [
            {"scope": scope, "path": str(root.name), "errors": ["Customization root must be a regular directory."]}
        ]

    manifest_entries, diagnostics = _read_manifest(root)
    for diag in diagnostics:
        diag["scope"] = scope

    items: list[dict[str, Any]] = []
    kinds_to_scan = (kind_filter,) if kind_filter else KINDS
    for kind in kinds_to_scan:
        subdir = root / KIND_DIRS[kind]
        if not subdir.exists():
            continue
        if subdir.is_symlink() or not subdir.is_dir():
            diagnostics.append(
                {
                    "scope": scope,
                    "kind": kind,
                    "path": KIND_DIRS[kind],
                    "errors": [f"{KIND_DIRS[kind]} must be a regular directory, not a symlink."],
                }
            )
            continue
        for file in sorted(subdir.glob("*.json")):
            rel_path = f"{KIND_DIRS[kind]}/{file.name}"
            stem = file.stem
            if file.is_symlink() or not file.is_file():
                err = "Customization file must be a regular file, not a symlink."
                diagnostics.append({"scope": scope, "kind": kind, "id": stem, "path": rel_path, "errors": [err]})
                items.append(
                    {
                        "scope": scope,
                        "kind": kind,
                        "id": stem,
                        "enabled": False,
                        "valid": False,
                        "sensitivity": "restricted",
                        "schema_version": None,
                        "content_sha256": None,
                        "path": rel_path,
                        "document": None,
                        "errors": [err],
                    }
                )
                continue
            try:
                doc = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                err = f"Invalid JSON: {exc}"
                diagnostics.append({"scope": scope, "kind": kind, "id": stem, "path": rel_path, "errors": [err]})
                items.append(
                    {
                        "scope": scope,
                        "kind": kind,
                        "id": stem,
                        "enabled": False,
                        "valid": False,
                        "sensitivity": "restricted",
                        "schema_version": None,
                        "content_sha256": None,
                        "path": rel_path,
                        "document": None,
                        "errors": [err],
                    }
                )
                continue

            errs = validate_document(doc, expected_kind=kind, expected_id=stem)
            manifest_row = manifest_entries.get((kind, stem))
            enabled = bool(manifest_row["enabled"]) if manifest_row is not None else True
            if errs:
                diagnostics.append({"scope": scope, "kind": kind, "id": stem, "path": rel_path, "errors": errs})
                items.append(
                    {
                        "scope": scope,
                        "kind": kind,
                        "id": stem,
                        "enabled": False,
                        "valid": False,
                        "sensitivity": doc.get("sensitivity", "restricted") if isinstance(doc, dict) else "restricted",
                        "schema_version": doc.get("schema_version") if isinstance(doc, dict) else None,
                        "content_sha256": None,
                        "path": rel_path,
                        "document": None,
                        "errors": errs,
                    }
                )
                continue

            digest = fingerprint(doc)
            items.append(
                {
                    "scope": scope,
                    "kind": kind,
                    "id": stem,
                    "enabled": enabled,
                    "valid": True,
                    "sensitivity": doc["sensitivity"],
                    "schema_version": doc["schema_version"],
                    "content_sha256": digest,
                    "path": rel_path,
                    "document": doc,
                    "errors": [],
                    "manifest_synced": manifest_row is not None and manifest_row.get("content_sha256") == digest,
                }
            )
    return items, diagnostics


def list_customizations(
    *,
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
    kind: str | None = None,
    scope: str | None = None,
    plugin_schema_versions: dict[str, int] | None = None,
) -> dict[str, Any]:
    """List effective resolved customizations (builtin < user < project) plus per-scope records and diagnostics."""
    if kind is not None:
        _validate_kind(kind)
    if scope is not None:
        _validate_scope(scope)

    roots = {
        "builtin": None,
        "user": user_customizations_dir(user_dir),
        "project": project_customizations_dir(workspace),
    }
    all_records: list[dict[str, Any]] = []
    all_diagnostics: list[dict[str, Any]] = []
    effective: dict[tuple[str, str], dict[str, Any]] = {}

    for current_scope in SCOPES:
        if scope is not None and current_scope != scope:
            continue
        items, diags = _scan_scope(current_scope, roots[current_scope], kind_filter=kind)
        all_records.extend(items)
        all_diagnostics.extend(diags)
        for item in items:
            if not item["valid"]:
                continue
            key = (item["kind"], item["id"])
            if item["enabled"]:
                effective[key] = item
            elif key in effective and current_scope != "builtin":
                # Explicitly disabling an override in a higher scope suppresses only that scope's override,
                # leaving lower-scope built-ins intact unless overridden.
                continue

    warnings: list[dict[str, Any]] = []
    if plugin_schema_versions:
        for item in all_records:
            if item["valid"] and item["kind"] == "plugin_config" and item["document"]:
                plugin_name = item["document"]["plugin_name"]
                expected_ver = plugin_schema_versions.get(plugin_name)
                if expected_ver is not None and item["schema_version"] != expected_ver:
                    warnings.append(
                        {
                            "scope": item["scope"],
                            "kind": "plugin_config",
                            "id": item["id"],
                            "plugin_name": plugin_name,
                            "configured_schema_version": item["schema_version"],
                            "installed_schema_version": expected_ver,
                            "message": (
                                f"Plugin {plugin_name!r} expects config schema_version={expected_ver}, "
                                f"but {item['scope']} customization {item['id']!r} uses schema_version={item['schema_version']}. "
                                "User file was preserved untouched; review and update when ready."
                            ),
                        }
                    )

    return {
        "precedence": list(SCOPES),
        "effective": [effective[k] for k in sorted(effective)],
        "all": all_records,
        "diagnostics": all_diagnostics,
        "warnings": warnings,
    }


def inspect_customization(
    kind: str,
    customization_id: str,
    *,
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """Return the effective (or scope-specific) valid customization item."""
    _validate_kind(kind)
    _validate_id(customization_id)
    listing = list_customizations(workspace=workspace, user_dir=user_dir, kind=kind, scope=scope)
    pool = listing["all"] if scope is not None else listing["effective"]
    for item in pool:
        if item["kind"] == kind and item["id"] == customization_id:
            if not item["valid"]:
                raise ValueError(
                    f"Customization {kind}/{customization_id} in scope {item['scope']!r} is invalid: "
                    f"{'; '.join(item['errors'])}"
                )
            return item
    raise ValueError(f"Customization {kind}/{customization_id} was not found.")


def save_customization(
    kind: str,
    customization_id: str,
    document: dict[str, Any],
    *,
    scope: str = "project",
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    """Validate and save a plain-file customization in user or project scope and update its manifest."""
    _validate_kind(kind)
    _validate_id(customization_id)
    _validate_scope(scope, writable=True)
    normalized = deepcopy(document)
    if not isinstance(normalized, dict):
        raise ValueError("Customization document must be a JSON object.")
    normalized.setdefault("format_version", 1)
    normalized.setdefault("kind", kind)
    normalized.setdefault("id", customization_id)
    normalized.setdefault("schema_version", 1)
    normalized.setdefault("sensitivity", "restricted")

    errs = validate_document(normalized, expected_kind=kind, expected_id=customization_id)
    if errs:
        raise ValueError(f"Invalid customization {kind}/{customization_id}: {'; '.join(errs)}")

    root = _scope_root(scope, workspace=workspace, user_dir=user_dir)
    rel_path = _relative_path(kind, customization_id)
    target = _safe_file(root, rel_path)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.write_text(json_text(normalized) + "\n", encoding="utf-8")

    digest = fingerprint(normalized)
    entries, _ = _read_manifest(root)
    entries[(kind, customization_id)] = {
        "kind": kind,
        "id": customization_id,
        "path": rel_path,
        "enabled": bool(enabled),
        "sensitivity": normalized["sensitivity"],
        "schema_version": normalized["schema_version"],
        "content_sha256": digest,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    _write_manifest(root, entries)
    return inspect_customization(kind, customization_id, workspace=workspace, user_dir=user_dir, scope=scope)


def duplicate_builtin(
    kind: str,
    builtin_id: str,
    new_id: str,
    *,
    scope: str = "project",
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Copy a packaged built-in default into user or project scope for safe customization."""
    source = inspect_customization(kind, builtin_id, scope="builtin")
    cloned = deepcopy(source["document"])
    cloned["id"] = _validate_id(new_id)
    cloned["source_builtin_id"] = builtin_id
    return save_customization(kind, new_id, cloned, scope=scope, workspace=workspace, user_dir=user_dir, enabled=True)


def set_enabled(
    kind: str,
    customization_id: str,
    enabled: bool,
    *,
    scope: str = "project",
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Enable or disable a user or project customization without deleting its file."""
    _validate_kind(kind)
    _validate_id(customization_id)
    _validate_scope(scope, writable=True)
    root = _scope_root(scope, workspace=workspace, user_dir=user_dir)
    item = inspect_customization(kind, customization_id, workspace=workspace, user_dir=user_dir, scope=scope)
    entries, _ = _read_manifest(root)
    entries[(kind, customization_id)] = {
        "kind": kind,
        "id": customization_id,
        "path": item["path"],
        "enabled": bool(enabled),
        "sensitivity": item["sensitivity"],
        "schema_version": item["schema_version"],
        "content_sha256": item["content_sha256"],
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    _write_manifest(root, entries)
    return inspect_customization(kind, customization_id, workspace=workspace, user_dir=user_dir, scope=scope)


def export_pack(
    destination: str | Path,
    *,
    scope: str = "project",
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
    include_restricted: bool = False,
) -> dict[str, Any]:
    """Export validated customizations as a portable JSON pack respecting D4 sensitivity boundaries."""
    _validate_scope(scope, writable=True)
    listing = list_customizations(workspace=workspace, user_dir=user_dir, scope=scope)
    exported: list[dict[str, Any]] = []
    skipped_restricted: list[str] = []
    for item in listing["all"]:
        if not item["valid"]:
            continue
        if item["sensitivity"] == "restricted" and not include_restricted:
            skipped_restricted.append(f"{item['kind']}/{item['id']}")
            continue
        exported.append(
            {
                "kind": item["kind"],
                "id": item["id"],
                "enabled": item["enabled"],
                "content_sha256": item["content_sha256"],
                "document": item["document"],
            }
        )
    pack = {
        "format_version": 1,
        "source_scope": scope,
        "includes_restricted": bool(include_restricted),
        "items": exported,
    }
    pack_sha = fingerprint(pack)
    dest = Path(destination).expanduser().resolve()
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest.write_text(json_text({**pack, "pack_sha256": pack_sha}) + "\n", encoding="utf-8")
    return {
        "path": str(dest),
        "pack_sha256": pack_sha,
        "exported_count": len(exported),
        "skipped_restricted": skipped_restricted,
    }


def import_pack(
    source: str | Path,
    *,
    scope: str = "project",
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Validate and import a customization pack into user or project scope."""
    _validate_scope(scope, writable=True)
    src = Path(source).expanduser().resolve()
    if src.is_symlink() or not src.is_file():
        raise ValueError("Customization pack source must be a regular JSON file.")
    raw = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("format_version") != 1 or not isinstance(raw.get("items"), list):
        raise ValueError("Expected a version 1 customization pack document.")
    if "pack_sha256" in raw:
        body = {k: v for k, v in raw.items() if k != "pack_sha256"}
        if fingerprint(body) != raw["pack_sha256"]:
            raise ValueError("Customization pack digest does not match its contents.")

    root = _scope_root(scope, workspace=workspace, user_dir=user_dir)
    # Validate all entries up front before writing anything.
    validated: list[tuple[str, str, dict[str, Any], bool]] = []
    for entry in raw["items"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("document"), dict):
            raise ValueError("Each customization pack item must contain a document object.")
        kind = _validate_kind(entry.get("kind", ""))
        cid = _validate_id(entry.get("id", ""))
        doc = entry["document"]
        errs = validate_document(doc, expected_kind=kind, expected_id=cid)
        if errs:
            raise ValueError(f"Pack item {kind}/{cid} failed validation: {'; '.join(errs)}")
        if entry.get("content_sha256") and fingerprint(doc) != entry["content_sha256"]:
            raise ValueError(f"Pack item {kind}/{cid} digest mismatch.")
        target = _safe_file(root, _relative_path(kind, cid))
        if target.exists() and not overwrite:
            raise FileExistsError(f"Customization {kind}/{cid} already exists in scope {scope!r}; pass overwrite=True.")
        validated.append((kind, cid, doc, bool(entry.get("enabled", True))))

    installed = [
        save_customization(kind, cid, doc, scope=scope, workspace=workspace, user_dir=user_dir, enabled=enabled)
        for kind, cid, doc, enabled in validated
    ]
    return {"scope": scope, "imported_count": len(installed), "items": installed}


def pin_for_run(
    store: Any,
    subject_kind: str,
    subject_id: str | UUID,
    *,
    kind: str,
    customization_id: str,
    actor: str,
    workspace: str | Path | None = None,
    user_dir: str | Path | None = None,
    role: str = "human",
) -> dict[str, Any]:
    """Resolve the active customization and pin its immutable content SHA-256 onto a run or delivery (B7)."""
    resolved = inspect_customization(kind, customization_id, workspace=workspace, user_dir=user_dir)
    snapshot = {
        "scope": resolved["scope"],
        "kind": resolved["kind"],
        "id": resolved["id"],
        "schema_version": resolved["schema_version"],
        "sensitivity": resolved["sensitivity"],
        "content_sha256": resolved["content_sha256"],
        "document": resolved["document"],
    }
    [saved] = store.query(
        role,
        "SELECT rm.pin_customization(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) AS record",
        subject_kind,
        UUID(str(subject_id)),
        resolved["scope"],
        resolved["kind"],
        resolved["id"],
        resolved["schema_version"],
        resolved["sensitivity"],
        resolved["content_sha256"],
        store.json(snapshot),
        actor,
    )
    return saved["record"]


def list_pins(
    store: Any,
    subject_kind: str,
    subject_id: str | UUID,
    *,
    role: str = "human",
) -> list[dict[str, Any]]:
    """List immutable customization digest pins recorded for a run, delivery, or claim."""
    [row] = store.query(
        role,
        "SELECT rm.list_customization_pins(%s, %s) AS items",
        subject_kind,
        UUID(str(subject_id)),
    )
    return list(row["items"])
