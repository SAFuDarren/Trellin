"""Authorized conditional atomic writeback to a bound local research source folder (#377)."""

from contextlib import ExitStack
from datetime import datetime, timezone
from errno import EEXIST, ELOOP, ENOENT, ENOTDIR
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
from uuid import UUID

from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.workflows import desktop_source


CONSENT_FILENAME = "source-writeback-consent.json"
RECEIPTS_FILENAME = "source-writeback-receipts.json"
MAX_CHANGES = desktop_source.MAX_FILE_CHECKS
MAX_CHANGE_BYTES = desktop_source._MAX_FILE_BYTES
MAX_ALLOWED_PREFIXES = 32
_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class WritebackError(ValueError):
    """A fixed error code safe for the workbench HTTP API."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_workspace(workspace) -> Path:
    resolved = Path(workspace).resolve()
    if not resolved.is_dir():
        raise WritebackError("writeback.invalid")
    return resolved


def _read_private_json(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise WritebackError("writeback.unavailable") from None
    if not stat.S_ISREG(info.st_mode):
        raise WritebackError("writeback.unavailable")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise WritebackError("writeback.unavailable") from None


def _write_private_json(path: Path, payload: dict):
    encoded = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    parent = path.parent
    tmp_name = f".{path.name}.{secrets.token_hex(8)}.tmp"
    tmp_path = parent / tmp_name
    fd = None
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        view = memoryview(encoded)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(tmp_path, path)
    except OSError:
        if fd is not None:
            os.close(fd)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise WritebackError("writeback.unavailable") from None


def _validate_prefixes(raw_prefixes):
    if not isinstance(raw_prefixes, list) or len(raw_prefixes) > MAX_ALLOWED_PREFIXES:
        raise WritebackError("writeback.invalid")
    normalized = []
    seen = set()
    for entry in raw_prefixes:
        try:
            rel = desktop_source.validate_reference_path(entry).as_posix()
        except LibraryError:
            raise WritebackError("writeback.invalid") from None
        if rel not in seen:
            seen.add(rel)
            normalized.append(rel)
    return normalized


class WritebackConsentStore:
    """Project-level writeback consent stored strictly inside Trellin workspace metadata."""

    def __init__(self, workspace):
        self._workspace = _validate_workspace(workspace)
        self._path = self._workspace / CONSENT_FILENAME

    def read(self) -> dict:
        doc = _read_private_json(self._path)
        if doc is None:
            return {
                "format_version": 1,
                "consented": False,
                "enabled": False,
                "allowed_prefixes": [],
                "updated_at": None,
            }
        if (
            not isinstance(doc, dict)
            or doc.get("format_version") != 1
            or type(doc.get("consented")) is not bool
            or type(doc.get("enabled")) is not bool
            or not isinstance(doc.get("allowed_prefixes"), list)
        ):
            raise WritebackError("writeback.unavailable")
        prefixes = _validate_prefixes(doc["allowed_prefixes"])
        enabled = doc["enabled"] if doc["consented"] else False
        return {
            "format_version": 1,
            "consented": doc["consented"],
            "enabled": enabled,
            "allowed_prefixes": prefixes,
            "updated_at": doc.get("updated_at") if isinstance(doc.get("updated_at"), str) else None,
        }

    def update(self, *, consented=None, enabled=None, allowed_prefixes=None) -> dict:
        current = self.read()
        if consented is not None and type(consented) is not bool:
            raise WritebackError("writeback.invalid")
        if enabled is not None and type(enabled) is not bool:
            raise WritebackError("writeback.invalid")

        next_consented = current["consented"] if consented is None else consented
        if next_consented:
            if enabled is not None:
                next_enabled = enabled
            elif consented is True and not current["consented"]:
                # Default-on once the researcher explicitly consents.
                next_enabled = True
            else:
                next_enabled = current["enabled"]
        else:
            next_enabled = False

        next_prefixes = (
            current["allowed_prefixes"] if allowed_prefixes is None else _validate_prefixes(allowed_prefixes)
        )
        updated = {
            "format_version": 1,
            "consented": next_consented,
            "enabled": next_enabled,
            "allowed_prefixes": next_prefixes,
            "updated_at": _utc_now(),
        }
        _write_private_json(self._path, updated)
        return updated


class WritebackReceiptStore:
    """Durable attributable receipts keyed by request_id for idempotent retry recovery."""

    def __init__(self, workspace):
        self._workspace = _validate_workspace(workspace)
        self._path = self._workspace / RECEIPTS_FILENAME

    def _load(self) -> dict:
        doc = _read_private_json(self._path)
        if doc is None:
            return {"format_version": 1, "receipts": {}}
        if not isinstance(doc, dict) or doc.get("format_version") != 1 or not isinstance(doc.get("receipts"), dict):
            raise WritebackError("writeback.unavailable")
        return doc

    def get(self, request_id: str) -> dict | None:
        return self._load()["receipts"].get(request_id)

    def list(self) -> list[dict]:
        receipts = list(self._load()["receipts"].values())
        return sorted(receipts, key=lambda item: item.get("applied_at") or "", reverse=True)

    def record(self, receipt: dict) -> dict:
        doc = self._load()
        doc["receipts"][receipt["request_id"]] = receipt
        _write_private_json(self._path, doc)
        return receipt


def _path_allowed(rel_path: PurePosixPath, allowed_prefixes: list[str]) -> bool:
    if not allowed_prefixes:
        return True
    posix = rel_path.as_posix()
    for prefix in allowed_prefixes:
        if posix == prefix or posix.startswith(prefix + "/"):
            return True
    return False


def _validate_changes(changes):
    if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_CHANGES:
        raise WritebackError("writeback.invalid")
    seen = set()
    parsed = []
    for entry in changes:
        if not isinstance(entry, dict) or not {"path", "content"} <= entry.keys():
            raise WritebackError("writeback.invalid")
        if entry.keys() - {"path", "base_sha256", "content", "allow_create"}:
            raise WritebackError("writeback.invalid")
        try:
            rel_path = desktop_source.validate_reference_path(entry["path"])
        except LibraryError:
            raise WritebackError("writeback.invalid") from None
        if rel_path in seen:
            raise WritebackError("writeback.invalid")
        seen.add(rel_path)

        base_sha256 = entry.get("base_sha256")
        allow_create = entry.get("allow_create", False)
        if type(allow_create) is not bool:
            raise WritebackError("writeback.invalid")
        if base_sha256 is None:
            if not allow_create:
                raise WritebackError("writeback.invalid")
        else:
            try:
                base_sha256 = desktop_source.validate_reference_sha256(base_sha256)
            except LibraryError:
                raise WritebackError("writeback.invalid") from None

        raw_content = entry["content"]
        if isinstance(raw_content, str):
            content_bytes = raw_content.encode("utf-8")
        elif isinstance(raw_content, (bytes, bytearray)):
            content_bytes = bytes(raw_content)
        else:
            raise WritebackError("writeback.invalid")
        if len(content_bytes) > MAX_CHANGE_BYTES:
            raise WritebackError("writeback.too_large")

        parsed.append({
            "rel_path": rel_path,
            "path": rel_path.as_posix(),
            "base_sha256": base_sha256,
            "allow_create": allow_create,
            "content": content_bytes,
            "applied_sha256": _sha256_bytes(content_bytes),
        })
    return parsed


def _payload_digest(changes) -> str:
    canonical = [
        {"path": item["path"], "base_sha256": item["base_sha256"], "applied_sha256": item["applied_sha256"]}
        for item in sorted(changes, key=lambda row: row["path"])
    ]
    return _sha256_bytes(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _inspect_target(root_fd: int, item: dict):
    rel_path = item["rel_path"]
    expected_base = item["base_sha256"]
    try:
        with desktop_source._regular_file(root_fd, rel_path) as (fd, info):
            if expected_base is None:
                return None, {"path": item["path"], "reason": "file_already_exists"}
            if info.st_size > MAX_CHANGE_BYTES:
                return None, {"path": item["path"], "reason": "too_large"}
            actual_sha256 = desktop_source._hash_file(fd, info.st_size)
            if desktop_source._version(os.fstat(fd)) != desktop_source._version(info):
                return None, {"path": item["path"], "reason": "unstable"}
            if actual_sha256 != expected_base:
                return None, {
                    "path": item["path"],
                    "reason": "base_mismatch",
                    "expected_sha256": expected_base,
                    "actual_sha256": actual_sha256,
                }
            return {"version": desktop_source._version(info), "mode": stat.S_IMODE(info.st_mode)}, None
    except FileNotFoundError:
        if expected_base is None and item["allow_create"]:
            return {"version": None, "mode": 0o644}, None
        return None, {"path": item["path"], "reason": "missing", "expected_sha256": expected_base}
    except desktop_source._ObservationError as error:
        reason = "path_escape_or_symlink" if str(error) == "unsupported" else str(error)
        return None, {"path": item["path"], "reason": reason}
    except OSError as error:
        if error.errno in {ELOOP, ENOTDIR}:
            return None, {"path": item["path"], "reason": "path_escape_or_symlink"}
        if error.errno == ENOENT:
            if expected_base is None and item["allow_create"]:
                return {"version": None, "mode": 0o644}, None
            return None, {"path": item["path"], "reason": "missing", "expected_sha256": expected_base}
        return None, {"path": item["path"], "reason": "inaccessible"}


def _open_parent_dir(root_fd: int, rel_path: PurePosixPath) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(".", flags, dir_fd=root_fd)
    try:
        for part in rel_path.parts[:-1]:
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except OSError:
        os.close(descriptor)
        raise


def _conflict_response(reason: str, conflicts: list[dict], *, request_id: str) -> dict:
    return {
        "status": "conflict",
        "reason": reason,
        "conflicts": conflicts,
        "preserved_user_file": True,
        "fallback": "export_patch",
        "request_id": request_id,
    }


def apply_reviewed_changes(
    workspace,
    root: Path,
    expected_identity: dict | None,
    changes: list[dict],
    *,
    request_id: str,
    delivery_receipt_sha256: str | None = None,
    review_receipt_sha256: str | None = None,
    fault_hook=None,
) -> dict:
    """Conditionally and atomically apply reviewed file changes to a consented original folder."""
    try:
        normalized_request_id = str(UUID(str(request_id)))
    except (AttributeError, TypeError, ValueError):
        raise WritebackError("writeback.invalid") from None

    parsed = _validate_changes(changes)
    request_digest = _payload_digest(parsed)
    receipts = WritebackReceiptStore(workspace)
    existing_receipt = receipts.get(normalized_request_id)
    if existing_receipt is not None:
        if existing_receipt.get("payload_sha256") != request_digest:
            raise WritebackError("writeback.idempotency_conflict")
        return {"status": "already_applied", "receipt": existing_receipt}

    consent = WritebackConsentStore(workspace).read()
    if not consent["consented"] or not consent["enabled"]:
        return {
            "status": "consent_required",
            "reason": "writeback_not_enabled",
            "preserved_user_file": True,
            "fallback": "export_patch",
            "request_id": normalized_request_id,
        }

    disallowed = [
        {"path": item["path"], "reason": "outside_allowed_scope"}
        for item in parsed
        if not _path_allowed(item["rel_path"], consent["allowed_prefixes"])
    ]
    if disallowed:
        return _conflict_response("outside_allowed_scope", disallowed, request_id=normalized_request_id)

    if not desktop_source._DESCRIPTOR_IO:
        return {
            "status": "unsupported_platform",
            "reason": "no_safe_conditional_apply",
            "preserved_user_file": True,
            "fallback": "export_patch",
            "request_id": normalized_request_id,
        }

    if fault_hook is not None:
        fault_hook("before_validate", None)

    resolved_root = Path(root)
    staged = []
    try:
        with desktop_source._source_directory(resolved_root) as root_fd:
            root_state = desktop_source._descriptor_status(root_fd, expected_identity)
            if root_state != "available":
                return {
                    "status": "root_unavailable",
                    "reason": root_state,
                    "preserved_user_file": True,
                    "fallback": "export_patch",
                    "request_id": normalized_request_id,
                }

            inspected = {}
            conflicts = []
            for item in parsed:
                state, conflict = _inspect_target(root_fd, item)
                if conflict is not None:
                    conflicts.append(conflict)
                else:
                    inspected[item["path"]] = state
            if conflicts:
                return _conflict_response(conflicts[0]["reason"], conflicts, request_id=normalized_request_id)

            if fault_hook is not None:
                fault_hook("after_validate", None)

            with ExitStack() as stack:
                try:
                    # Stage all temporary files inside their target parent dir_fds first.
                    for item in parsed:
                        try:
                            parent_fd = _open_parent_dir(root_fd, item["rel_path"])
                        except OSError as error:
                            reason = "path_escape_or_symlink" if error.errno in {ELOOP, ENOTDIR} else "missing_parent"
                            return _conflict_response(
                                reason,
                                [{"path": item["path"], "reason": reason}],
                                request_id=normalized_request_id,
                            )
                        stack.callback(os.close, parent_fd)
                        tmp_name = f".trellin-writeback-{secrets.token_hex(8)}.tmp"
                        mode = inspected[item["path"]]["mode"]
                        tmp_fd = os.open(
                            tmp_name,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                            0o600,
                            dir_fd=parent_fd,
                        )
                        staged.append((parent_fd, tmp_name))
                        try:
                            view = memoryview(item["content"])
                            while view:
                                written = os.write(tmp_fd, view)
                                view = view[written:]
                            os.fchmod(tmp_fd, mode)
                            os.fsync(tmp_fd)
                        finally:
                            os.close(tmp_fd)

                    if fault_hook is not None:
                        fault_hook("before_commit", parsed[0]["path"])

                    # Final pre-commit recheck of root identity AND every target file via O_NOFOLLOW.
                    if desktop_source.source_status(resolved_root, expected_identity) != "available":
                        return {
                            "status": "root_unavailable",
                            "reason": "identity_changed",
                            "preserved_user_file": True,
                            "fallback": "export_patch",
                            "request_id": normalized_request_id,
                        }

                    recheck_conflicts = []
                    for item in parsed:
                        state, conflict = _inspect_target(root_fd, item)
                        if conflict is not None:
                            recheck_conflicts.append(conflict)
                        elif state["version"] != inspected[item["path"]]["version"]:
                            recheck_conflicts.append({"path": item["path"], "reason": "concurrent_modification"})
                    if recheck_conflicts:
                        return _conflict_response(
                            recheck_conflicts[0]["reason"],
                            recheck_conflicts,
                            request_id=normalized_request_id,
                        )

                    # Atomic rename per staged file.
                    for item, (parent_fd, tmp_name) in zip(parsed, staged, strict=True):
                        if item["base_sha256"] is None and item["allow_create"]:
                            try:
                                os.link(tmp_name, item["rel_path"].name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                            except OSError as error:
                                if error.errno == EEXIST:
                                    return _conflict_response(
                                        "file_already_exists",
                                        [{"path": item["path"], "reason": "file_already_exists"}],
                                        request_id=normalized_request_id,
                                    )
                                raise
                            os.unlink(tmp_name, dir_fd=parent_fd)
                        else:
                            os.replace(tmp_name, item["rel_path"].name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                        try:
                            os.fsync(parent_fd)
                        except OSError:
                            pass
                    staged.clear()
                finally:
                    # Clean up any uncommitted staged temp files while parent_fds are still open.
                    for parent_fd, tmp_name in staged:
                        try:
                            os.unlink(tmp_name, dir_fd=parent_fd)
                        except OSError:
                            pass
                    staged.clear()
    except OSError as error:
        if error.errno in {ELOOP, ENOTDIR}:
            return _conflict_response(
                "path_escape_or_symlink",
                [{"path": parsed[0]["path"], "reason": "path_escape_or_symlink"}],
                request_id=normalized_request_id,
            )
        return {
            "status": "root_unavailable",
            "reason": "unavailable",
            "preserved_user_file": True,
            "fallback": "export_patch",
            "request_id": normalized_request_id,
        }

    receipt = {
        "request_id": normalized_request_id,
        "applied_at": _utc_now(),
        "payload_sha256": request_digest,
        "source_identity": expected_identity,
        "delivery_receipt_sha256": delivery_receipt_sha256,
        "review_receipt_sha256": review_receipt_sha256,
        "files": [
            {
                "path": item["path"],
                "base_sha256": item["base_sha256"],
                "applied_sha256": item["applied_sha256"],
            }
            for item in parsed
        ],
    }
    receipts.record(receipt)
    return {"status": "applied", "receipt": receipt}


def _strip_diff_prefix(raw_header_path: str) -> str:
    cleaned = raw_header_path.split("\t", 1)[0].strip()
    if cleaned.startswith(("a/", "b/")):
        return cleaned[2:]
    return cleaned


def _parse_unified_diff(patch_body: str) -> dict[str, list[list[str]]]:
    """Parse a standard unified diff into per-file hunk lists."""
    lines = patch_body.splitlines(keepends=True)
    files: dict[str, list[list[str]]] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("--- ") and index + 1 < len(lines) and lines[index + 1].startswith("+++ "):
            old_path = _strip_diff_prefix(line[4:])
            new_path = _strip_diff_prefix(lines[index + 1][4:])
            target = new_path if new_path != "/dev/null" else old_path
            index += 2
            hunks: list[list[str]] = []
            while index < len(lines) and not (
                lines[index].startswith("--- ")
                and index + 1 < len(lines)
                and lines[index + 1].startswith("+++ ")
            ):
                if lines[index].startswith("@@ "):
                    hunk = [lines[index]]
                    index += 1
                    while index < len(lines) and not lines[index].startswith(("@@ ", "--- ", "diff --git ")):
                        hunk.append(lines[index])
                        index += 1
                    hunks.append(hunk)
                else:
                    index += 1
            if not hunks:
                raise WritebackError("writeback.patch_invalid")
            files[target] = hunks
            continue
        index += 1
    if not files:
        raise WritebackError("writeback.patch_invalid")
    return files


def apply_unified_diff_text(original_text: str, hunks: list[list[str]]) -> str:
    """Strictly apply unified diff hunks to original_text without fuzzy matching."""
    original_lines = original_text.splitlines(keepends=True)
    result: list[str] = []
    cursor = 0
    for hunk in hunks:
        header = _HUNK_HEADER.match(hunk[0])
        if not header:
            raise WritebackError("writeback.patch_invalid")
        old_start = int(header.group(1))
        target_index = max(old_start - 1, 0)
        if target_index < cursor or target_index > len(original_lines):
            raise WritebackError("writeback.patch_mismatch")
        result.extend(original_lines[cursor:target_index])
        cursor = target_index

        for idx, entry in enumerate(hunk[1:], start=1):
            if entry.startswith("\\ No newline at end of file"):
                continue
            next_no_nl = idx + 1 < len(hunk) and hunk[idx + 1].startswith("\\ No newline at end of file")
            if not entry:
                raise WritebackError("writeback.patch_invalid")
            marker, content = entry[0], entry[1:]
            if next_no_nl and content.endswith("\n"):
                content = content[:-1]
            if marker == " ":
                if cursor >= len(original_lines) or original_lines[cursor] != content:
                    raise WritebackError("writeback.patch_mismatch")
                result.append(original_lines[cursor])
                cursor += 1
            elif marker == "-":
                if cursor >= len(original_lines) or original_lines[cursor] != content:
                    raise WritebackError("writeback.patch_mismatch")
                cursor += 1
            elif marker == "+":
                result.append(content)
            else:
                raise WritebackError("writeback.patch_invalid")
    result.extend(original_lines[cursor:])
    return "".join(result)


def apply_reviewed_patch(
    workspace,
    root: Path,
    expected_identity: dict | None,
    *,
    base_files: list[dict],
    patch_body: str,
    request_id: str,
    delivery_receipt_sha256: str | None = None,
    review_receipt_sha256: str | None = None,
    fault_hook=None,
) -> dict:
    """Apply a reviewed unified diff atomically when every pinned base file hash still matches."""
    if not isinstance(patch_body, str) or not patch_body.strip():
        raise WritebackError("writeback.patch_invalid")
    parsed_hunks = _parse_unified_diff(patch_body)
    by_path = {}
    for row in base_files:
        if not isinstance(row, dict) or not {"path", "sha256"} <= row.keys():
            raise WritebackError("writeback.invalid")
        by_path[row["path"]] = row["sha256"]

    if any(path not in by_path for path in parsed_hunks):
        return _conflict_response(
            "outside_pinned_base",
            [{"path": path, "reason": "outside_pinned_base"} for path in parsed_hunks if path not in by_path],
            request_id=str(request_id),
        )

    # Read current files from the bound root (strictly checking expected_identity and base_sha256).
    requests = [{"path": path, "sha256": by_path[path]} for path in parsed_hunks]
    try:
        captured = desktop_source.capture_text_files(Path(root), requests, expected_identity, MAX_CHANGE_BYTES * len(requests))
    except LibraryError:
        return {
            "status": "root_unavailable",
            "reason": "unavailable",
            "preserved_user_file": True,
            "fallback": "export_patch",
            "request_id": str(request_id),
        }

    changes = []
    conflicts = []
    for row in captured:
        if row.get("status") != "available":
            conflicts.append({"path": row["path"], "reason": "base_mismatch" if row.get("status") == "changed" else row.get("status", "unavailable")})
            continue
        try:
            updated_text = apply_unified_diff_text(row["text"], parsed_hunks[row["path"]])
        except WritebackError as error:
            conflicts.append({"path": row["path"], "reason": error.code})
            continue
        changes.append({
            "path": row["path"],
            "base_sha256": by_path[row["path"]],
            "content": updated_text,
        })
    if conflicts:
        return _conflict_response(conflicts[0]["reason"], conflicts, request_id=str(request_id))

    return apply_reviewed_changes(
        workspace,
        root,
        expected_identity,
        changes,
        request_id=request_id,
        delivery_receipt_sha256=delivery_receipt_sha256,
        review_receipt_sha256=review_receipt_sha256,
        fault_hook=fault_hook,
    )
