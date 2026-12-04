"""Read-only, native pre-project inspection and preview of a selected source."""

from collections import deque
from contextlib import contextmanager
from errno import ELOOP, ENOENT, ENOTDIR
from itertools import islice
import os
from pathlib import PurePosixPath
import stat

from research_multiplier.storage import paths
from research_multiplier.storage.managed_workspaces import (
    MANAGED_FILE, LibraryError, _stored_source_identity, stored_absolute_path,
)
from research_multiplier.workflows import desktop_pdf, desktop_source as source
from research_multiplier.workflows.desktop_workspace import WorkspaceCreationError, resolve_selected_folder
from research_multiplier.workflows.intake import MAX_MODEL_NOTES_BYTES


_CANDIDATE_DEPTH = 2
_CANDIDATE_ENTRIES = 512
_CANDIDATE_LIMIT = 32
# Probe these exact names if the directory is too wide to sort within the scan budget.
_COMMON_DOCUMENTS = ("main.tex", "notes.md", "paper.tex", "README.md", "README.txt")


def _mode(parent, name):
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return None


def _has_marker(descriptor):
    mode = _mode(descriptor, paths.WORKSPACE_FILE)
    if mode is None:
        return False
    if not stat.S_ISREG(mode):
        raise LibraryError("workspace-occupied")
    return True


def _workspace(root, descriptor):
    # Reopening does the normal marker-content and database validation. Intake
    # only needs to recognize an occupied location, without reading the marker.
    if _has_marker(descriptor):
        return str(root)
    child = _mode(descriptor, "Trellin")
    if child is not None and stat.S_ISLNK(child):
        raise LibraryError("workspace-occupied")
    if child is not None and stat.S_ISDIR(child):
        with source._directory("Trellin", (), parent=descriptor) as legacy:
            if _has_marker(legacy):
                return str(root / "Trellin")
    return None


@contextmanager
def _selected_root(root, *, expected=None, picked=None):
    try:
        with source._source_directory(root) as descriptor:
            identity = source._identity(descriptor)
            if identity is None:
                raise LibraryError("intake-unavailable")
            if (expected is not None and expected != identity
                    or picked is not None and not os.path.samestat(picked, os.fstat(descriptor))):
                raise LibraryError("intake-changed")
            workspace = _workspace(root, descriptor)
            yield descriptor, identity, workspace
            if _workspace(root, descriptor) != workspace or source.source_status(root, identity) != "available":
                raise LibraryError("intake-changed")
    except OSError:
        raise LibraryError("intake-unavailable") from None


def inspect(location):
    if not isinstance(location, str) or not location.isprintable():
        raise LibraryError("storage-invalid")
    try:
        root, picked = resolve_selected_folder(location)
        with _selected_root(root, picked=picked) as (_, identity, workspace):
            if not os.path.samestat(picked, os.stat(location)):
                raise LibraryError("intake-changed")
            return {"root": str(root), "identity": identity, "workspace": workspace}
    except WorkspaceCreationError as error:
        raise LibraryError(error.args[0]) from None


def _intake_root(location, identity):
    if not isinstance(location, str) or not location.isprintable():
        raise LibraryError("storage-invalid")
    return stored_absolute_path(location), _stored_source_identity(identity)


def _candidate_boundary(directory, relative):
    if _mode(directory, MANAGED_FILE) is not None:
        return True
    if not relative.parts:
        return False  # The selected root may itself be a checkout.
    if any(_mode(directory, marker) is not None for marker in (".git", ".hg", ".svn")):
        return True
    try:
        return _workspace(relative, directory) is not None
    except LibraryError:
        # A malformed workspace marker also fences off the nested project.
        return True


@contextmanager
def _candidate_directory(root, relative, expected):
    try:
        with source._directory(".", relative.parts, parent=root) as descriptor:
            if not os.path.samestat(expected, os.fstat(descriptor)):
                raise LibraryError("intake-changed")
            yield descriptor
    except OSError as error:
        if error.errno in {ENOENT, ENOTDIR, ELOOP}:
            raise LibraryError("intake-changed") from None
        raise


def candidates(location, identity, *, linked_project=None):
    """Suggest regular source files using only names and descriptor-relative metadata."""
    root, identity = _intake_root(location, identity)
    with _selected_root(root, expected=identity) as (descriptor, _, workspace):
        if workspace is not None or _mode(descriptor, MANAGED_FILE) is not None:
            raise LibraryError("workspace-occupied")
        project = linked_project(root) if linked_project is not None else None
        if project is not None:
            return {"candidates": [], "truncated": False, "project": project}
        result = _candidate_listing(descriptor)
        if _mode(descriptor, MANAGED_FILE) is not None:
            raise LibraryError("intake-changed")
        return result


def _candidate_names(directory, remaining):
    with os.scandir(directory) as entries:
        names = [entry.name for entry in islice(entries, remaining + 1)]
    if len(names) > remaining:
        # A partial readdir stream depends on filesystem order.
        return _COMMON_DOCUMENTS, 0, True
    return sorted(names, key=lambda name: (name.casefold(), name)), remaining - len(names), False


def _candidate_listing(root):
    pending = deque([(PurePosixPath(), os.fstat(root))])
    remaining = _CANDIDATE_ENTRIES
    visited = []
    result = []
    truncated = False
    while pending:
        relative, expected = pending.popleft()
        try:
            with _candidate_directory(root, relative, expected) as directory:
                if _candidate_boundary(directory, relative):
                    continue
                names, remaining, too_wide = _candidate_names(directory, remaining)
                truncated |= too_wide
                selected = []
                visited.append((relative, expected, selected))
                for name in names:
                    if name.startswith("."):
                        continue
                    try:
                        path = source.validate_reference_path((relative / name).as_posix())
                    except LibraryError:
                        continue
                    try:
                        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if not too_wide and len(relative.parts) < _CANDIDATE_DEPTH:
                            pending.append((path, info))
                        else:
                            truncated = True
                    elif stat.S_ISREG(info.st_mode) and path.suffix.casefold() in source.PREVIEW_SUFFIXES:
                        if len(result) == _CANDIDATE_LIMIT:
                            truncated = True
                            pending.clear()
                            break
                        result.append({"path": path.as_posix()})
                        selected.append((name, info))
                if too_wide:
                    break
        except PermissionError:
            if not relative.parts:
                raise
            truncated = True

    # Recheck names through the original root. A directory may have moved,
    # become a nested checkout, or been replaced while a later one was listed.
    for relative, expected, selected in visited:
        with _candidate_directory(root, relative, expected) as directory:
            if _candidate_boundary(directory, relative):
                raise LibraryError("intake-changed")
            for name, info in selected:
                current = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if not stat.S_ISREG(current.st_mode) or not os.path.samestat(info, current):
                    raise LibraryError("intake-changed")
    return {"candidates": result, "truncated": truncated}


def preview(location, identity, references, *, pdf_worker=None):
    root, identity = _intake_root(location, identity)
    selected = source.validate_references(references)
    with _selected_root(root, expected=identity) as (descriptor, _, workspace):
        if workspace is not None:
            raise LibraryError("workspace-occupied")
        if pdf_worker is None and any(path.suffix.casefold() == ".pdf" for path, _ in selected):
            pdf_worker = desktop_pdf.bundled_extractor()
        return source.preview_files(descriptor, selected, MAX_MODEL_NOTES_BYTES, pdf_worker=pdf_worker)
