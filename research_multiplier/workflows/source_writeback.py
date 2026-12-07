"""Project writeback settings and historical receipts kept in workspace metadata.

Reviewed linked-file deliveries are exported by workbench_squad_runs. Its live
source check is a point-in-time observation. A later rename cannot condition
replacement on the observed target version or on the current root binding.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import stat

from research_multiplier.storage import paths
from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.workflows import desktop_source


CONSENT_FILENAME = "source-writeback-consent.json"
RECEIPTS_FILENAME = "source-writeback-receipts.json"
MAX_ALLOWED_PREFIXES = 32


class WritebackError(ValueError):
    """A fixed error code safe for the workbench HTTP API."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _validate_workspace(workspace) -> Path:
    try:
        return paths.workspace_details(workspace)
    except (OSError, TypeError, ValueError):
        raise WritebackError("writeback.invalid") from None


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


def path_allowed(rel_path: str, allowed_prefixes) -> bool:
    """Return True when a validated relative path falls inside the allowed prefix list."""
    try:
        normalized = desktop_source.validate_reference_path(rel_path).as_posix()
    except LibraryError:
        return False
    if not allowed_prefixes:
        return True
    for raw in allowed_prefixes:
        try:
            prefix = desktop_source.validate_reference_path(raw).as_posix()
        except LibraryError:
            continue
        if normalized == prefix or normalized.startswith(prefix + "/"):
            return True
    return False


class WritebackReceiptStore:
    """Read and record verified writeback receipts by request ID in workspace metadata."""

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

    def record(self, receipt: dict) -> dict:
        if not isinstance(receipt, dict) or not isinstance(receipt.get("request_id"), str) or not receipt["request_id"]:
            raise WritebackError("writeback.invalid")
        doc = self._load()
        request_id = receipt["request_id"]
        existing = doc["receipts"].get(request_id)
        if existing is not None:
            return existing
        entry = {**receipt, "applied_at": receipt.get("applied_at") or _utc_now()}
        doc["receipts"][request_id] = entry
        _write_private_json(self._path, doc)
        return entry

    def list(self) -> list[dict]:
        receipts = list(self._load()["receipts"].values())
        return sorted(receipts, key=lambda item: item.get("applied_at") or "", reverse=True)
