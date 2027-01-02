# SPDX-License-Identifier: Apache-2.0
"""Linked external source, reference, patch, and worktree operations for Library."""

from contextlib import contextmanager, suppress
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from research_multiplier.storage import paths
from research_multiplier.storage.managed_workspaces import (
    LibraryError,
    canonical_path,
    read_metadata,
    stored_absolute_path,
    uuid_text,
    workspace_marker,
)
from research_multiplier.workflows import desktop_references, source_run_directory, source_worktree
from research_multiplier.workflows.desktop_source import check_references, source_identity, source_status
from research_multiplier.workflows.desktop_workspace import inspect_folder
from .desktop_library_helpers import (
    _directory,
    _external_source,
    _new_source_binding,
    _read_external_binding,
    _require_source_revision,
    _same_source,
    _separate_source,
    _source_reply,
    _source_revision,
    _sync_file,
    _workspace_path,
)


class LinkedSourceMixin:
    """Mixin implementing linked source folder, reference tracking, and worktree methods on Library."""

    if TYPE_CHECKING:
        anchor: Path
        def _locked(self, *, exclusive: bool = True) -> Any: ...
        def _state(self, *, initialize: bool = False, repair: bool = False) -> Any: ...
        def _reading_state(self) -> Any: ...
        def _project_row(self, data: Any, project_id: str) -> Any: ...
        def _registered_path(self, root: Path, row: Any) -> Path: ...
        def _check_project_binding(self, workspace: Path, row: Any) -> Any: ...
        def _publish_binding(self, catalog: Any, row: Any, binding: Any) -> Any: ...
        def _publish_metadata(self, path: Path, document: Any) -> Any: ...
        def _source_matches(self, root: Path, source: Path) -> Any: ...
        def _write_managed_marker(self, workspace: Path, slot: Any, name: str, *, binding: Any = None, default: bool = False) -> Any: ...

    def attach_source(self, identifier, location, references, *, expected_revision=None):
        """Attach a registered external workspace to verified files on this device."""
        entered = stored_absolute_path(location)
        with self._locked():
            root, data = self._state()
            row = self._project_row(data, uuid_text(identifier))
            if "path" not in row:
                raise LibraryError("storage-project")
            workspace = self._registered_path(root, row)
            self._check_project_binding(workspace, row)
            catalog, binding = _external_source(root, row)
            if expected_revision is not None:
                if binding is None:
                    raise LibraryError("storage-stale")
                _require_source_revision(row["id"], binding, expected_revision)
            try:
                source, existing = inspect_folder(entered)
                if existing is not None or paths._workspace_above(source) is not None:
                    raise ValueError
            except (OSError, ValueError):
                raise LibraryError("storage-destination") from None
            for protected in (self.anchor, root, workspace):
                _separate_source(source, protected)
            identity = source_identity(entered)
            if identity is None or source != entered:
                raise LibraryError("storage-destination")

            if binding is None:
                binding = _new_source_binding(source, identity)
                catalog.parent.mkdir(mode=0o700, exist_ok=True)
                _directory(catalog.parent)
                with TemporaryDirectory(dir=catalog.parent, prefix=".trellin-attach-") as directory:
                    staged = Path(directory)
                    self._publish_binding(staged, row, binding)
                    records = desktop_references.verified_selection(binding, references)
                    self._publish_metadata(staged / desktop_references.REFERENCES_FILE, {"references": records})
                    self._registered_path(root, row)
                    staged.rename(catalog)
                with suppress(OSError):
                    _sync_file(catalog.parent)
            else:
                changed = not _same_source(source, binding["source_root"]) or binding["source_identity"] != identity
                if changed:
                    if expected_revision is None:
                        raise LibraryError("storage-stale")
                    binding = _new_source_binding(source, identity)
                records = desktop_references.verified_selection(binding, references, desktop_references.list_references(catalog))
                if changed:
                    self._registered_path(root, row)
                    self._publish_binding(catalog, row, binding)
            return {"source": _source_reply(row["id"], binding, "available"), "references": records}

    def _source_catalog(self, root, row):
        workspace = self._registered_path(root, row)
        if "path" in row:
            return _external_source(root, row)
        return workspace, workspace_marker(workspace)

    def has_linked_source(self, identifier):
        with self._reading_state() as (root, data):
            _, binding = self._source_catalog(root, self._project_row(data, uuid_text(identifier)))
            return binding is not None and binding["source_root"] is not None

    def _linked_source(self, root, data, identifier):
        row = self._project_row(data, uuid_text(identifier))
        catalog, binding = self._source_catalog(root, row)
        if binding is None or binding["source_root"] is None:
            raise LibraryError("storage-project")
        return catalog, row, binding

    @contextmanager
    def _lease_linked_source(self, identifier, *, exclusive=False):
        with self._locked(exclusive=exclusive):
            root, data = self._state()
            workspace, row, binding = self._linked_source(root, data, identifier)
            yield workspace, row["id"], binding

    def source_info(self, identifier):
        """Read the private binding of a single registered linked project."""
        with self._lease_linked_source(identifier) as (_, project_id, binding):
            status = source_status(binding["source_root"], binding["source_identity"])
            return _source_reply(project_id, binding, status)

    def source_mode(self, project_id, document=None):
        """Store an advisory mode beside managed project metadata, scoped to the current binding."""
        # The open Workbench holds a shared library lease. It pins the source binding;
        # atomic metadata publication orders concurrent preference changes.
        with self._lease_linked_source(project_id) as (catalog, project, binding):
            revision = _source_revision(project, binding)
            if source_status(binding["source_root"], binding["source_identity"]) != "available":
                raise LibraryError("storage-stale")
            path = catalog / ".trellin-source-mode.json"
            if document is not None:
                if (not isinstance(document, dict) or document.keys() != {"source_revision", "source_mode"}
                        or document["source_mode"] not in (None, "direct", "isolated")):
                    raise LibraryError("storage-invalid")
                _require_source_revision(project, binding, document["source_revision"])
                self._publish_metadata(path, document)
                return dict(document)
            try:
                saved = read_metadata(path)
            except FileNotFoundError:
                saved = {}
            if saved and (saved.keys() != {"format_version", "source_revision", "source_mode"}
                          or saved["source_mode"] not in (None, "direct", "isolated")):
                raise LibraryError("storage-invalid")
            return {"source_revision": revision,
                    "source_mode": saved.get("source_mode") if saved.get("source_revision") == revision else None}

    def source_workspace(self, project_id):
        """Return safe, non-path metadata describing the bound folder and preferred mode."""
        with self._lease_linked_source(project_id) as (catalog, project, binding):
            revision = _source_revision(project, binding)
            root = binding["source_root"]
            status = source_status(root, binding["source_identity"])
            is_git = False
            if status == "available":
                try:
                    (root / ".git").lstat()
                    is_git = True
                except OSError:
                    is_git = False
            path = catalog / ".trellin-source-mode.json"
            try:
                saved = read_metadata(path)
            except FileNotFoundError:
                saved = {}
            if saved and (saved.keys() != {"format_version", "source_revision", "source_mode"}
                          or saved["source_mode"] not in (None, "direct", "isolated")):
                raise LibraryError("storage-invalid")
            mode = saved.get("source_mode") if saved.get("source_revision") == revision else None
            return {
                "bound": True,
                "folder_name": root.name,
                "is_git": is_git,
                "isolated_kind": "worktree" if is_git else "copy",
                "source_revision": revision,
                "source_mode": mode,
                "status": status,
            }

    def apply_reviewed_patch(self, project_id, expected_revision, files, replacements, *, allowed_prefixes=()):
        """Conditionally apply verified replacement text to the project's bound folder under an exclusive lease."""
        with self._lease_linked_source(project_id, exclusive=True) as (_, project, binding):
            if _source_revision(project, binding) != expected_revision:
                return {
                    "status": "conflict",
                    "conflicts": [{"reason": "source_revision_changed"}],
                    "applied_files": [],
                }
            return source_run_directory.apply_reviewed_to_source(
                binding, files, replacements, allowed_prefixes=allowed_prefixes,
            )

    def retire_run_directory(self, project_id, run, directory, files, receipt, versions, review, *, confirm):
        with self._lease_linked_source(project_id) as (_, project, binding):
            return source_run_directory.retire(self.anchor, project, run, binding, directory, files, receipt, versions,
                                               review, confirm=confirm)

    def describe_run_directory(self, project_id, mode, revision, files):
        with self._lease_linked_source(project_id) as (_, _, binding):
            return source_run_directory.describe(binding, mode, revision, files)

    def use_run_directory(self, project_id, run, directory, files, previous, **output):
        with self._lease_linked_source(project_id) as (_, project_id, binding):
            return source_run_directory.use(self.anchor, project_id, run, binding, directory, files, previous, **output)

    def list_worktrees(self, project_id):
        with self._lease_linked_source(project_id) as (_, project_id, binding):
            return source_worktree.listing(self.anchor, project_id, binding)

    def manage_worktree(self, project_id, action, worktree_id, expected_revision, label=None):
        """Use the linked folder of the requested project, never a caller-supplied path."""
        if action not in ("create", "inspect", "remove"):
            raise LibraryError("storage-invalid")
        with self._lease_linked_source(project_id, exclusive=action != "inspect") as (_, project_id, binding):
            return source_worktree.manage(
                self.anchor, project_id, binding, action, worktree_id, expected_revision, label,
            )

    def rebind_source(self, identifier, expected_root, destination, *, expected_revision):
        """Update the source only after comparing the previously observed binding."""
        expected = stored_absolute_path(expected_root)
        if not isinstance(destination, str):
            raise LibraryError("storage-invalid")
        with self._locked():
            root, data = self._state()
            workspace, row, binding = self._linked_source(root, data, identifier)
            if "slot" not in row:
                raise LibraryError("storage-project")
            previous = binding["source_root"]
            _require_source_revision(row["id"], binding, expected_revision)
            if previous != expected:
                raise LibraryError("storage-stale")
            try:
                source, existing = inspect_folder(destination)
                if existing is not None or paths._workspace_above(source) is not None:
                    raise ValueError
            except (OSError, ValueError):
                raise LibraryError("storage-destination") from None
            _separate_source(source, self.anchor)
            _separate_source(source, root)
            matches = self._source_matches(root, source)
            if any(path != workspace for path, _ in matches):
                raise LibraryError("storage-destination")
            identity = source_identity(source)
            if identity is None:
                raise LibraryError("storage-destination")
            if matches:
                source = previous
                if identity == binding["source_identity"]:
                    return _source_reply(row["id"], binding, "available")
            binding = _new_source_binding(source, identity)
            self._write_managed_marker(workspace, row["slot"], row["name"], binding=binding)
            return _source_reply(row["id"], binding, "available")

    def check_source(self, identifier, references):
        """Check selected references while the project's root binding is leased."""
        with self._lease_linked_source(identifier) as (_, project_id, binding):
            report = check_references(
                binding["source_root"], references, expected_identity=binding["source_identity"],
            )
            return {"source_id": project_id, **report}

    def list_source_references(self, identifier):
        with self._lease_linked_source(identifier) as (workspace, project_id, binding):
            return {
                "source_id": project_id, "revision": _source_revision(project_id, binding),
                "references": desktop_references.list_references(workspace),
            }

    def track_source_reference(self, identifier, path, *, expected_revision):
        with self._lease_linked_source(identifier, exclusive=True) as (workspace, project_id, binding):
            revision = _require_source_revision(project_id, binding, expected_revision)
            reference = desktop_references.track_reference(workspace, binding, path)
            return {"source_id": project_id, "revision": revision, "reference": reference}

    def check_source_references(self, identifier, reference_ids):
        with self._lease_linked_source(identifier) as (workspace, project_id, binding):
            report = desktop_references.check_tracked_references(workspace, binding, reference_ids)
            return {"source_id": project_id, "revision": _source_revision(project_id, binding), **report}

    def capture_source_inputs(self, identifier, pins, byte_budget):
        with self._lease_linked_source(identifier) as (workspace, project_id, binding):
            if any(pin["source_id"] != project_id for pin in pins):
                raise LibraryError("storage-verification")
            files = desktop_references.capture_tracked_inputs(workspace, binding, pins, byte_budget)
            return {"source_id": project_id, "revision": _source_revision(project_id, binding), "files": files}

    def check_pinned_source(self, identifier, expected_revision, files):
        with self._lease_linked_source(identifier) as (workspace, project_id, binding):
            if _source_revision(project_id, binding) != expected_revision:
                return "changed", [{"reason": "binding_changed"}]
            return desktop_references.check_pinned_locators(workspace, binding, files)

    def observe_source_references(self, identifier, sample):
        """Sample the current source and locator catalog under one short read lease."""
        with self._lease_linked_source(identifier) as (workspace, project_id, binding):
            sample(_source_revision(project_id, binding), binding, desktop_references.list_references(workspace))

    def repair_source_reference(self, identifier, reference_id, path, *, expected_revision, expected_reference_revision):
        with self._lease_linked_source(identifier, exclusive=True) as (workspace, project_id, binding):
            revision = _require_source_revision(project_id, binding, expected_revision)
            reference = desktop_references.repair_reference(workspace, binding, reference_id, expected_reference_revision, path)
            return {"source_id": project_id, "revision": revision, "reference": reference}
