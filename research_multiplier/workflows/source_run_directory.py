"""Resolve a Squad's authorized source and materialize only its approved patch files."""

from contextlib import ExitStack, contextmanager, suppress
from hashlib import sha256
import os
from pathlib import Path
import secrets
import stat

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.managed_workspaces import LibraryError, library_lock, publish_metadata, read_metadata, uuid_text

from . import desktop_source as source, source_worktree as worktree, source_writeback
from .agent_work_git import read_code_inputs
from .agent_work_runner import validate_source_patch_base


def describe(binding, mode, revision, files):
    if mode not in ("direct", "isolated") or binding["source_revision"] != revision:
        raise LibraryError("storage-stale")
    root = binding["source_root"]
    if source.source_status(root, binding["source_identity"]) != "available":
        raise LibraryError("storage-stale")
    directory = {"version": 1, "mode": mode, "source_revision": revision, "kind": "folder"}
    if mode == "direct":
        return directory
    try:
        (root / ".git").lstat()
    except FileNotFoundError:
        return {**directory, "kind": "copy"}
    identity = worktree._repo_identity(binding)
    git = worktree._Git()
    git.check_repository(root)
    base = git.resolve_head(root)
    worktree._check_base(git, root, base)
    originals, _ = validate_source_patch_base(files)
    committed = read_code_inputs(root, base, originals, byte_limit=sum(len(t.encode("utf-8")) for t in originals.values()))
    if committed["files"] != originals:
        raise LibraryError("storage-stale")
    return {**directory, "kind": "worktree", "base": base, "repository": fingerprint(identity)}


def _require_files(checkout, identity, hashes):
    checked = source.check_references(checkout, [{"path": key, "sha256": value} for key, value in hashes.items()],
                                      expected_identity=identity)
    if checked["status"] != "available" or any(file["status"] != "unchanged" for file in checked["files"]):
        raise LibraryError("storage-stale")


def delivery_file_versions(files, changes):
    """Hash the complete, bounded output tree so its receipt independently verifies disk."""
    replacements = {item["reference_id"]: item["content"] for item in changes}
    return {row["path"]: (sha256(replacements[row["reference_id"]].encode("utf-8")).hexdigest()
                          if row["reference_id"] in replacements else row["sha256"]) for row in files}


@contextmanager
def _staged_text(parent, data):
    name = ".trellin-new-" + secrets.token_hex(16)
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        yield name
    finally:
        with suppress(FileNotFoundError):
            os.unlink(name, dir_fd=parent)


def _populate(staged, identity, originals):
    with source._source_directory(staged) as root:
        if source._descriptor_status(root, identity) != "available":
            raise LibraryError("storage-stale")
        for name, text in originals.items():
            path = source.validate_reference_path(name)
            with ExitStack() as stack:
                parent = root
                for part in path.parts[:-1]:
                    try:
                        os.mkdir(part, 0o700, dir_fd=parent)
                    except FileExistsError:
                        pass
                    parent = stack.enter_context(source._directory(part, (), parent=parent))
                expected = text.encode("utf-8")
                with _staged_text(parent, expected) as temp:
                    try:
                        os.link(temp, path.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                    except FileExistsError:
                        # Resume a previously published file only if it is the exact approved version.
                        with source._regular_file(parent, Path(path.name)) as (file, info):
                            if info.st_size != len(expected) or source._hash_file(file, info.st_size) != sha256(expected).hexdigest():
                                raise LibraryError("storage-stale")


def _create_copy(namespace, checkout, originals, *, existing):
    # Publish a complete tree at once. The identity in the pending record distinguishes
    # a crash after publication from a replacement planted at the same name.
    marker, staged = namespace / "copy.json", namespace / "creating"
    try:
        record = read_metadata(marker)
        if (record.keys() != {"format_version", "state", "identity"} or not isinstance(record["identity"], dict)
                or record["state"] not in ("creating", "ready")):
            raise LibraryError("storage-stale")
    except FileNotFoundError:
        record = None
    if worktree._git_directory(checkout):
        if record is None or source.source_identity(checkout) != record["identity"]:
            raise LibraryError("storage-stale")
        if record["state"] == "creating":
            publish_metadata(marker, {**record, "state": "ready"})
        return record["identity"]
    if existing or (record is not None and record["state"] == "ready"):
        raise LibraryError("worktree-needs-recovery")
    if record is None:
        if worktree._git_directory(staged):
            raise LibraryError("worktree-needs-recovery")
        staged.mkdir(mode=0o700)
        record = {"state": "creating", "identity": source.source_identity(staged)}
        publish_metadata(marker, record)
    if source.source_identity(staged) != record["identity"]:
        raise LibraryError("worktree-needs-recovery")
    try:
        _populate(staged, record["identity"], originals)
    except source._ObservationError:
        raise LibraryError("storage-stale") from None
    staged.rename(checkout)
    publish_metadata(marker, {**record, "state": "ready"})
    return record["identity"]


def _checkout(anchor, project, run, binding, directory, originals, *, existing):
    home = anchor / "SquadDirectories"
    if not worktree._git_directory(home, create=not existing):
        raise LibraryError("storage-stale")
    if directory["kind"] == "worktree":
        if fingerprint(worktree._repo_identity(binding)) != directory["repository"]:
            raise LibraryError("storage-stale")
        result = worktree.manage(home, project, binding, "inspect" if existing else "create", run, directory["source_revision"],
                                 pinned_base=directory["base"])
        if result["state"] == "removed":
            raise LibraryError("storage-stale")
        checkout = Path(result["directory"])
        registration = worktree._Git().registration(binding["source_root"], checkout)
        if (not registration or b"detached" not in registration or b"HEAD " + directory["base"].encode() not in registration
                or any(field.startswith(b"locked") for field in registration)):
            raise LibraryError("storage-stale")
        return checkout, source.source_identity(checkout)
    if directory["kind"] != "copy" or os.path.lexists(binding["source_root"] / ".git"):
        raise LibraryError("storage-stale")
    namespace = home / "Copies" / project / run
    for parent in (home / "Copies", namespace.parent, namespace):
        if not worktree._git_directory(parent, create=not existing):
            raise LibraryError("storage-stale")
    checkout = namespace / "checkout"
    return checkout, _create_copy(namespace, checkout, originals, existing=existing)


def _replace_selected(checkout, identity, expected, replacements):
    # Move aside the named existing file before publishing with link-if-absent.
    # Keep the displaced version if another writer acquires its name.
    with source._source_directory(checkout) as root:
        if source._descriptor_status(root, identity) != "available":
            raise LibraryError("storage-stale")
        for name, text in replacements.items():
            path = source.validate_reference_path(name)
            with source._directory(".", path.parts[:-1], parent=root) as parent:
                saved = ".trellin-previous-" + secrets.token_hex(16)
                with _staged_text(parent, text.encode("utf-8")) as temp:
                    os.rename(path.name, saved, src_dir_fd=parent, dst_dir_fd=parent)
                    restored = False
                    try:
                        with source._regular_file(parent, Path(saved)) as (old, info):
                            if (info.st_size > source._MAX_FILE_BYTES or source._hash_file(old, info.st_size) != expected[name]
                                    or source._version(os.fstat(old)) != source._version(info)):
                                raise LibraryError("storage-stale")
                            os.chmod(temp, stat.S_IMODE(info.st_mode) & 0o777, dir_fd=parent)
                        os.link(temp, path.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                        restored = True
                    finally:
                        if not restored:
                            try:
                                os.link(saved, path.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                                restored = True
                            except OSError:
                                pass  # A concurrent writer owns the name. Keep the displaced file.
                        if restored:
                            os.unlink(saved, dir_fd=parent)


def use(anchor, project, run, binding, directory, files, previous, **output):
    """Serialize this run while the Workbench holds its shared desktop library lease."""
    project, run = uuid_text(project), uuid_text(run)
    if directory["mode"] == "isolated":
        if directory["kind"] not in ("worktree", "copy"):
            raise LibraryError("storage-invalid")
        namespace = anchor
        for component in ("SquadDirectories", "Worktrees" if directory["kind"] == "worktree" else "Copies", project, run):
            namespace = namespace / component
            if not worktree._git_directory(namespace, create=previous is None):
                raise LibraryError("storage-stale")
        with library_lock(namespace, exclusive=True):
            try:
                if "retirement" in read_metadata(namespace / "delivery.json"):
                    raise LibraryError("storage-stale")
            except FileNotFoundError:
                pass
            return _use(anchor, project, run, binding, directory, files, previous, **output)
    return _use(anchor, project, run, binding, directory, files, previous, **output)


def _use(anchor, project, run, binding, directory, files, previous, *, expected_versions=None, result=None, changes=None):
    if (directory["version"] != 1 or binding["source_revision"] != directory["source_revision"]
            or source.source_status(binding["source_root"], binding["source_identity"]) != "available"):
        raise LibraryError("storage-stale")
    originals, references = validate_source_patch_base(files)
    base = {row["path"]: row["sha256"] for row in files}

    def read_inputs(root, identity):
        rows = source.capture_text_files(root, [{"path": key, "sha256": val} for key, val in base.items()],
                                         identity, sum(len(text.encode("utf-8")) for text in originals.values()))
        if any(row["status"] != "available" for row in rows):
            raise LibraryError("storage-stale")
        return [{**approved, "text": row["text"]} for approved, row in zip(files, rows, strict=True)]

    if directory["mode"] == "direct":
        if directory["kind"] != "folder" or result is not None:
            raise LibraryError("storage-invalid")
        if previous is None:
            return read_inputs(binding["source_root"], binding["source_identity"])
        return files
    if directory["mode"] != "isolated":
        raise LibraryError("storage-invalid")
    checkout, identity = _checkout(anchor, project, run, binding, directory, originals, existing=previous is not None)
    record = checkout.parent / "delivery.json"
    binding_hash = fingerprint({"directory": directory, "files": base, "project": project, "run": run})
    try:
        current = read_metadata(record)
    except FileNotFoundError:
        if previous is not None:
            raise LibraryError("storage-stale") from None
        current = {"binding": binding_hash, "checkout": identity, "receipt": None, "files": base}
        _require_files(checkout, identity, base)
        publish_metadata(record, current)
    if (current.get("binding") != binding_hash or current.get("checkout") != identity
            or not isinstance(current.get("files"), dict) or current["files"].keys() != base.keys()
            or current.get("receipt") != previous
            or (previous is not None and fingerprint(current["files"]) != expected_versions)
            or (previous is None and current["files"] != base)):
        raise LibraryError("storage-stale")
    _require_files(checkout, identity, current["files"])
    if result is None:
        return read_inputs(checkout, identity) if previous is None else files
    if changes is None:
        raise LibraryError("storage-invalid")
    # Each rework replaces the original pinned version, so omitted files revert to
    # their approved original in this managed checkout only.
    desired = {**originals, **{references[row["reference_id"]]["path"]: row["content"] for row in changes}}
    hashes = delivery_file_versions(files, changes)
    updates = {name: text for name, text in desired.items() if hashes[name] != current["files"][name]}
    try:
        _replace_selected(checkout, identity, current["files"], updates)
    except source._ObservationError:
        raise LibraryError("storage-stale") from None
    _require_files(checkout, identity, hashes)
    publish_metadata(record, {**current, "receipt": result, "files": hashes})


def _retirement_tree(checkout, identity, files):
    """Bound the traversal to the expected directory tree, including empty foreign directories."""
    children = {}
    for name in files:
        path = Path(name)
        for child in (path, *path.parents):
            if child.parts:
                children.setdefault(child.parent, set()).add(child.name)
    with source._source_directory(checkout) as root:
        if source._descriptor_status(root, identity) != "available":
            raise LibraryError("storage-stale")
        for parent, expected in children.items():
            with source._directory(".", parent.parts, parent=root) as fd, os.scandir(fd) as entries:
                seen = set()
                for entry in entries:
                    if entry.name not in expected:
                        raise LibraryError("worktree-has-changes")
                    seen.add(entry.name)
                    path = parent / entry.name
                    info = entry.stat(follow_symlinks=False)
                    if path in children:
                        valid = stat.S_ISDIR(info.st_mode)
                    else:
                        executable = files[str(path)]
                        valid = stat.S_ISREG(info.st_mode) and (
                            executable is None or bool(info.st_mode & stat.S_IXUSR) == executable
                        )
                    if not valid:
                        raise LibraryError("worktree-has-changes")
                if seen != expected:
                    raise LibraryError("worktree-has-changes")


def _preserve_copy(checkout, destination):
    # A concurrent empty directory at the destination belongs to its creator too.
    # Use the kernel's no-replace move, and fail closed on unsupported platforms.
    import ctypes
    import sys

    libc = ctypes.CDLL(None, use_errno=True)
    old, new = os.fsencode(checkout), os.fsencode(destination)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(old, new, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, old, -100, new, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise LibraryError("worktree-needs-recovery")
    if result != 0:
        raise LibraryError("worktree-needs-recovery")


def retire(anchor, project, run, binding, directory, files, receipt, versions, review, *, confirm):
    """Retire the active location, retaining its complete contents and immutable shipment."""
    project, run = uuid_text(project), uuid_text(run)
    kind = directory["kind"]
    if (directory.get("version") != 1 or directory.get("mode") != "isolated" or kind not in ("worktree", "copy")
            or binding["source_revision"] != directory["source_revision"]
            or source.source_status(binding["source_root"], binding["source_identity"]) != "available"):
        raise LibraryError("storage-stale")
    namespace = anchor
    for component in ("SquadDirectories", "Worktrees" if kind == "worktree" else "Copies", project, run):
        namespace /= component
        if not worktree._git_directory(namespace):
            raise LibraryError("storage-stale")
    with library_lock(namespace, exclusive=confirm):
        base = {row["path"]: row["sha256"] for row in files}
        marker = namespace / "delivery.json"
        delivery = read_metadata(marker)
        binding_hash = fingerprint({"directory": directory, "files": base, "project": project, "run": run})
        if (delivery.get("binding") != binding_hash or delivery.get("receipt") != receipt
                or not isinstance(delivery.get("files"), dict) or delivery["files"].keys() != base.keys()
                or fingerprint(delivery["files"]) != versions):
            raise LibraryError("storage-stale")
        identity = delivery.get("checkout")
        if not isinstance(identity, dict):
            raise LibraryError("storage-stale")
        checkout, preserved = namespace / "checkout", namespace / "retired-checkout"
        retirement = delivery.get("retirement", {})
        if retirement and (retirement.get("review") != review or retirement.get("state") not in ("retiring", "retired")):
            raise LibraryError("storage-stale")
        if kind == "worktree":
            allocation = worktree._read_record(namespace / "worktree.json")
            repo = worktree._repo_identity(binding)
            if (not allocation or allocation["state"] != "ready" or allocation["checkout_identity"] != identity
                    or allocation["source_revision"] != directory["source_revision"]
                    or allocation["base"] != directory["base"] or allocation["git_identity"] != repo
                    or fingerprint(repo) != directory["repository"]):
                raise LibraryError("storage-stale")
        else:
            allocation = read_metadata(namespace / "copy.json")
            if (allocation.get("state") != "ready" or allocation.get("identity") != identity
                    or os.path.lexists(binding["source_root"] / ".git")):
                raise LibraryError("storage-stale")
        if worktree._git_directory(preserved):
            if (not retirement or os.path.lexists(checkout) or source.source_identity(preserved) != identity):
                raise LibraryError("worktree-needs-recovery")
            if kind == "worktree" and worktree._Git().registration(binding["source_root"], preserved) is None:
                # Git can stop after renaming the directory but before writing its backlink.
                # Undo only that verified rename, then retry through native Git after validation.
                if retirement["state"] != "retiring" or not worktree._Git().registration(binding["source_root"], checkout):
                    raise LibraryError("worktree-needs-recovery")
                worktree._require_managed_registration(binding["source_root"], preserved, registered_checkout=checkout)
                if not confirm:
                    return "retiring"
                _preserve_copy(preserved, checkout)
            else:
                if kind == "worktree":
                    worktree._require_managed_registration(binding["source_root"], preserved)
                if confirm and retirement["state"] == "retiring":
                    publish_metadata(marker, {**delivery, "retirement": {"review": review, "state": "retired"}})
                return "retired_preserved"
        if retirement.get("state") == "retired" or source.source_identity(checkout) != identity:
            raise LibraryError("worktree-needs-recovery")
        expected = (worktree.retirement_tree(binding, checkout, directory["base"], identity, base)
                    if kind == "worktree" else dict.fromkeys(base, False))
        _retirement_tree(checkout, identity, expected)
        _require_files(checkout, identity, delivery["files"])
        if not confirm:
            return "ready"
        publish_metadata(marker, {**delivery, "retirement": {"review": review, "state": "retiring"}})
        if (os.path.lexists(preserved) or source.source_identity(checkout) != identity
                or source.source_status(binding["source_root"], binding["source_identity"]) != "available"):
            raise LibraryError("worktree-needs-recovery")
        if kind == "worktree":
            if worktree._repo_identity(binding) != repo:
                raise LibraryError("storage-stale")
            worktree._Git().run(binding["source_root"], "worktree", "move", "--", str(checkout), str(preserved))
            worktree._require_managed_registration(binding["source_root"], preserved)
        else:
            _preserve_copy(checkout, preserved)
        if os.path.lexists(checkout) or source.source_identity(preserved) != identity:
            raise LibraryError("worktree-needs-recovery")
        publish_metadata(marker, {**delivery, "retirement": {"review": review, "state": "retired"}})
        return "retired_preserved"


def apply_reviewed_to_source(binding, files, replacements, *, allowed_prefixes=()):
    """Conditionally apply verified replacement text into the bound original folder.

    Verifies the root directory identity, allowed prefix policy, symlink-free paths,
    and exact pinned base hashes before mutating any file, then performs a POSIX
    move-aside + re-hash + link-if-absent replacement so concurrent external edits
    are never overwritten.
    """
    if not source._DESCRIPTOR_IO:
        return {"status": "conflict", "conflicts": [{"reason": "source_unavailable"}], "applied_files": []}
    originals, _ = validate_source_patch_base(files)
    by_path = {row["path"]: row for row in files}
    if (
        not isinstance(replacements, dict)
        or not replacements
        or any(name not in originals or not isinstance(text, str) for name, text in replacements.items())
    ):
        raise LibraryError("storage-invalid")

    ordered = sorted(replacements)
    if allowed_prefixes:
        disallowed = [
            {"reason": "prefix_not_allowed", "path": name, "reference_id": by_path[name]["reference_id"]}
            for name in ordered
            if not source_writeback.path_allowed(name, allowed_prefixes)
        ]
        if disallowed:
            return {"status": "conflict", "conflicts": disallowed, "applied_files": []}

    try:
        with source._source_directory(binding["source_root"]) as root:
            status = source._descriptor_status(root, binding["source_identity"])
            if status != "available":
                reason = "source_identity_changed" if status == "identity_changed" else "source_unavailable"
                return {"status": "conflict", "conflicts": [{"reason": reason}], "applied_files": []}

            conflicts = []
            for name in ordered:
                row = by_path[name]
                path = source.validate_reference_path(name)
                try:
                    with source._regular_file(root, path) as (file_fd, info):
                        if info.st_size > source._MAX_FILE_BYTES or source._hash_file(file_fd, info.st_size) != row["sha256"]:
                            conflicts.append(
                                {"reason": "file_changed", "path": name, "reference_id": row["reference_id"]}
                            )
                except FileNotFoundError:
                    conflicts.append({"reason": "file_missing", "path": name, "reference_id": row["reference_id"]})
                except (source._ObservationError, OSError):
                    conflicts.append({"reason": "file_unsupported", "path": name, "reference_id": row["reference_id"]})
            if conflicts:
                return {"status": "conflict", "conflicts": conflicts, "applied_files": []}

            applied = []
            for name in ordered:
                if source._descriptor_status(root, binding["source_identity"]) != "available":
                    return {
                        "status": "conflict",
                        "conflicts": [{"reason": "source_identity_changed"}],
                        "applied_files": applied,
                    }
                row = by_path[name]
                path = source.validate_reference_path(name)
                new_bytes = replacements[name].encode("utf-8")
                try:
                    with source._directory(".", path.parts[:-1], parent=root) as parent:
                        pre = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                        if not stat.S_ISREG(pre.st_mode):
                            return {
                                "status": "conflict",
                                "conflicts": [
                                    {"reason": "file_unsupported", "path": name, "reference_id": row["reference_id"]}
                                ],
                                "applied_files": applied,
                            }
                        saved = ".trellin-previous-" + secrets.token_hex(16)
                        with _staged_text(parent, new_bytes) as temp:
                            os.rename(path.name, saved, src_dir_fd=parent, dst_dir_fd=parent)
                            restored = False
                            try:
                                with source._regular_file(parent, Path(saved)) as (old, info):
                                    if (
                                        info.st_size > source._MAX_FILE_BYTES
                                        or source._hash_file(old, info.st_size) != row["sha256"]
                                        or source._version(os.fstat(old)) != source._version(info)
                                    ):
                                        raise LibraryError("storage-stale")
                                    os.chmod(temp, stat.S_IMODE(info.st_mode) & 0o777, dir_fd=parent)
                                os.link(temp, path.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                                restored = True
                            finally:
                                if not restored:
                                    try:
                                        os.link(
                                            saved, path.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False
                                        )
                                        restored = True
                                    except OSError:
                                        pass
                                if restored:
                                    os.unlink(saved, dir_fd=parent)
                except (LibraryError, source._ObservationError, OSError):
                    return {
                        "status": "conflict",
                        "conflicts": [{"reason": "file_changed", "path": name, "reference_id": row["reference_id"]}],
                        "applied_files": applied,
                    }
                applied.append({
                    "path": name,
                    "reference_id": row["reference_id"],
                    "base_sha256": row["sha256"],
                    "new_sha256": sha256(new_bytes).hexdigest(),
                })
            return {"status": "applied", "conflicts": [], "applied_files": applied}
    except OSError:
        return {"status": "conflict", "conflicts": [{"reason": "source_unavailable"}], "applied_files": []}
