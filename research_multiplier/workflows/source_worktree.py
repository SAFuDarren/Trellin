"""Manage explicit, device-local Git checkouts for bound research sources."""

import os
from pathlib import Path
import shutil
import stat
import subprocess

from research_multiplier.storage.managed_workspaces import LibraryError, publish_metadata, read_metadata, uuid_text
from research_multiplier.workflows.agent_work_git import (
    isolated_git_environment, require_independent_git_objects, validate_code_revision,
)
from research_multiplier.workflows.desktop_source import source_identity, source_status


_MAX_FILES = 10_000
_MAX_BYTES = 256 * 1024 * 1024
_RECORD_FIELDS = {"format_version", "state", "source_revision", "git_identity", "checkout_identity", "base", "label"}


def _git_directory(path, *, create=False):
    try:
        observed = path.lstat()
    except FileNotFoundError:
        if not create:
            return False
        path.mkdir(mode=0o700, exist_ok=True)
        observed = path.lstat()
    if not stat.S_ISDIR(observed.st_mode) or path.resolve() != path:
        raise LibraryError("worktree-unsafe-path")
    return True


def _repo_identity(binding):
    root = binding["source_root"]
    if source_status(root, binding["source_identity"]) != "available":
        raise LibraryError("worktree-source-changed")
    git_directory = root / ".git"
    config = git_directory / "config"
    try:
        if (not stat.S_ISDIR(git_directory.lstat().st_mode)
                or not stat.S_ISREG(config.lstat().st_mode)
                or (git_directory / "worktrees").is_symlink()):
            raise ValueError
        require_independent_git_objects(git_directory)
    except (FileNotFoundError, ValueError):
        raise LibraryError("worktree-repository") from None
    identity = source_identity(git_directory)
    if identity is None:
        raise LibraryError("worktree-repository")
    return identity


class _Git:
    def __init__(self):
        executable = shutil.which("git")
        if executable is None:
            raise LibraryError("worktree-git-unavailable")
        self.executable: str = executable
        self.environment = {
            **isolated_git_environment(),
            "GIT_OPTIONAL_LOCKS": "0",
        }

    def run(self, root, *args, timeout=10):
        try:
            result = subprocess.run(
                [self.executable, "-c", "core.hooksPath=" + os.devnull,
                 "-c", "core.fsmonitor=false", "-c", "core.filemode=true", "-c", "core.ignoreStat=false",
                 "-c", "submodule.recurse=false",
                 "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
                cwd=root, env=self.environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=True,
            )
        except (OSError, subprocess.SubprocessError):
            raise LibraryError("worktree-git-failed") from None
        return result.stdout

    def check_repository(self, root):
        # Repo includes may be conditional on the checked-out branch or path.
        # Local clean/smudge filters can execute even when no hooks are enabled.
        names = self.run(root, "config", "--local", "--no-includes", "--null", "--name-only", "--list")
        if any(
            name.startswith((b"include.", b"includeif.", b"filter."))
            or name in {b"core.worktree", b"extensions.worktreeconfig", b"extensions.relativeworktrees"}
            for name in names.lower().split(b"\x00")
        ):
            raise LibraryError("worktree-git-config")
        top = self.run(root, "rev-parse", "--show-toplevel").removesuffix(b"\n")
        if Path(os.fsdecode(top)).resolve() != root:
            raise LibraryError("worktree-repository")

    def resolve_head(self, root):
        revision = self.run(root, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
        validate_code_revision(revision)
        return revision

    def registration(self, root, checkout):
        for row in self.run(root, "worktree", "list", "--porcelain", "-z").split(b"\x00\x00"):
            path, *fields = row.split(b"\x00")
            if path == b"worktree " + os.fsencode(checkout):
                return fields
        return None


def _check_base(git, root, base):
    # A worktree with live symlinks or gitlinks would not be confined to the
    # checked-out files. Validate the tree before handing anything to checkout.
    entries = git.run(root, "ls-tree", "-r", "-z", "-l", base).split(b"\x00")[:-1]
    if len(entries) > _MAX_FILES:
        raise LibraryError("worktree-limit")
    total = 0
    for entry in entries:
        fields = entry.partition(b"\t")[0].split()
        if len(fields) != 4 or fields[:2] not in ([b"100644", b"blob"], [b"100755", b"blob"]):
            raise LibraryError("worktree-unsupported-tree")
        total += int(fields[3])
        if total > _MAX_BYTES:
            raise LibraryError("worktree-limit")


def _read_record(path):
    try:
        doc = read_metadata(path)
    except FileNotFoundError:
        return None
    if doc.keys() != _RECORD_FIELDS or doc["state"] not in ("creating", "ready", "removing", "removed"):
        raise LibraryError("storage-invalid")
    uuid_text(doc["source_revision"])
    validate_code_revision(doc["base"])
    _label(doc["label"])
    return {key: value for key, value in doc.items() if key != "format_version"}


def _label(value):
    if not isinstance(value, str) or len(value) > 80 or (value and not value.isprintable()):
        raise LibraryError("storage-invalid")
    return value.strip()


def listing(anchor, project_id, binding):
    """List locally allocated worktrees without opening any checkout."""
    home = anchor / "Worktrees"
    project = home / uuid_text(project_id)
    revision = binding["source_revision"]
    items = []
    if _git_directory(home) and _git_directory(project):
        for namespace in project.iterdir():
            identifier = uuid_text(namespace.name)
            if not _git_directory(namespace):
                continue
            manifest = namespace / "worktree.json"
            record = _read_record(manifest)
            if record is not None and record["state"] != "removed":
                items.append((manifest.stat().st_mtime_ns, {
                    "id": identifier, "label": record["label"],
                    "state": record["state"] if record["source_revision"] == revision else "source-changed",
                }))
    items.sort(key=lambda row: row[0], reverse=True)
    return {"revision": revision, "folder": binding["source_root"].name, "items": [row[1] for row in items]}


def _pointer(file):
    info = file.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
        raise ValueError
    return file.read_bytes().rstrip(b"\r\n")


def _require_managed_registration(root, checkout, *, registered_checkout=None):
    marker = checkout / ".git"
    admin_root = root / ".git" / "worktrees"
    try:
        pointer = _pointer(marker)
        if not pointer.startswith(b"gitdir: "):
            raise ValueError
        admin = Path(os.fsdecode(pointer.removeprefix(b"gitdir: ")))
        if admin.parent != admin_root or not _git_directory(admin):
            raise ValueError
        if _pointer(admin / "commondir") != b"../.." or _pointer(admin / "gitdir") != os.fsencode((registered_checkout or checkout) / ".git"):
            raise ValueError
    except (FileNotFoundError, ValueError):
        raise LibraryError("worktree-needs-recovery") from None


def _state(git, root, checkout, base, expected_identity=None, *, permitted_edits=()):
    registered = git.registration(root, checkout)
    if not _git_directory(checkout):
        if registered is not None:
            raise LibraryError("worktree-needs-recovery")
        return "absent"
    # Verify both the registration and the actual link before inspecting the
    # files. A deleted or substituted directory belongs to manual recovery.
    if registered is None or (expected_identity is not None and source_identity(checkout) != expected_identity):
        raise LibraryError("worktree-needs-recovery")
    _require_managed_registration(root, checkout)
    common = git.run(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir").removesuffix(b"\n")
    top = git.run(checkout, "rev-parse", "--show-toplevel").removesuffix(b"\n")
    if Path(os.fsdecode(common)).resolve() != root / ".git" or Path(os.fsdecode(top)).resolve() != checkout:
        raise LibraryError("worktree-needs-recovery")
    if (b"HEAD " + base.encode("ascii") not in registered or b"detached" not in registered
            or any(field.startswith(b"locked") for field in registered)):
        return "changed"
    entries = git.run(checkout, "ls-files", "-v", "-z").split(b"\x00")
    # Index flags can hide edits from status. Leave the files in place when
    # an external tool marked a path assume-unchanged or skip-worktree.
    if any(entry[:1].islower() or entry.startswith(b"S ") for entry in entries):
        return "changed"
    changes = git.run(checkout, "status", "--porcelain=v1", "--no-renames", "-z", "--untracked-files=normal", "--ignored=matching")
    for entry in changes.split(b"\x00"):
        if entry and (not entry.startswith(b" M ") or os.fsdecode(entry[3:]) not in permitted_edits):
            return "changed"
    return "clean"


def manage(anchor, project_id, binding, action, identifier, expected_revision, label=None, *, pinned_base=None):
    """Create, inspect or retire one checkout under the caller's library lease."""
    if action not in ("create", "inspect", "remove"):
        raise LibraryError("storage-invalid")
    if label is not None and action != "create":
        raise LibraryError("storage-invalid")
    if pinned_base is not None:
        validate_code_revision(pinned_base)
    name = _label(label) if label is not None else None
    identifier, project_id = uuid_text(identifier), uuid_text(project_id)
    if uuid_text(expected_revision) != binding["source_revision"]:
        raise LibraryError("storage-stale")
    namespace = anchor / "Worktrees" / project_id / identifier
    checkout, manifest = namespace / "checkout", namespace / "worktree.json"
    ancestors = (anchor / "Worktrees", namespace.parent, namespace)
    existing_namespace = all(_git_directory(directory) for directory in ancestors)
    record = _read_record(manifest) if existing_namespace else None
    if record is None and action != "create":
        raise LibraryError("worktree-missing")
    if record is not None and (record["source_revision"] != expected_revision
                               or (pinned_base is not None and record["base"] != pinned_base)):
        raise LibraryError("storage-stale")
    if record is not None and record["state"] == "removed":
        if action == "create":
            raise LibraryError("worktree-removed")
        return {"id": identifier, "state": "removed"}

    root = binding["source_root"]
    identity = _repo_identity(binding)

    def check_source():
        if _repo_identity(binding) != identity:
            raise LibraryError("worktree-source-changed")

    if record is not None and record["git_identity"] != identity:
        raise LibraryError("worktree-source-changed")
    git = _Git()
    git.check_repository(root)
    if record is None:
        base = pinned_base or git.resolve_head(root)
        if _state(git, root, checkout, base) != "absent":
            raise LibraryError("worktree-needs-recovery")
        check_source()
        _check_base(git, root, base)
        for directory in ancestors:
            _git_directory(directory, create=True)
        record = {
            "state": "creating", "source_revision": expected_revision, "git_identity": identity,
            "checkout_identity": None, "base": base, "label": name or "",
        }
        publish_metadata(manifest, record)
        state = "absent"
    else:
        if name is not None and record["label"] != name:
            raise LibraryError("storage-stale")
        state = _state(git, root, checkout, record["base"], record["checkout_identity"])

    base = record["base"]
    if action == "create" and record["state"] == "creating":
        if state == "absent":
            # Repeat against the recorded commit even if the source HEAD moved.
            check_source()
            git.run(root, "worktree", "add", "--detach", "--", str(checkout), base, timeout=60)
            check_source()
            state = _state(git, root, checkout, base)
        if state != "clean":
            raise LibraryError("worktree-needs-recovery")
        checkout_identity = source_identity(checkout)
        if checkout_identity is None:
            raise LibraryError("worktree-needs-recovery")
        publish_metadata(manifest, {**record, "state": "ready", "checkout_identity": checkout_identity})
    elif action == "remove":
        if state == "changed":
            raise LibraryError("worktree-has-changes")
        check_source()
        if state == "clean":
            publish_metadata(manifest, {**record, "state": "removing"})
            git.run(root, "worktree", "remove", "--", str(checkout), timeout=30)
            check_source()
            if _state(git, root, checkout, base) != "absent":
                raise LibraryError("worktree-needs-recovery")
        elif record["state"] == "ready":
            raise LibraryError("worktree-needs-recovery")
        publish_metadata(manifest, {**record, "state": "removed"})
        return {"id": identifier, "state": "removed"}
    elif record["state"] != "ready" or state == "absent":
        raise LibraryError("worktree-needs-recovery")

    check_source()
    return {"id": identifier, "state": state, "base": base, "directory": str(checkout)}


def retirement_tree(binding, checkout, base, identity, selected):
    """Allow unstaged edits only to delivery files. Return every expected checkout file."""
    git = _Git()
    root = binding["source_root"]
    git.check_repository(root)
    if _state(git, root, checkout, base, identity, permitted_edits=selected) != "clean":
        raise LibraryError("worktree-has-changes")
    files: dict[str, bool | None] = {".git": None}
    for row in git.run(root, "ls-tree", "-r", "-z", base).split(b"\x00"):
        if row:
            spec, name = row.split(b"\t", 1)
            files[os.fsdecode(name)] = spec.startswith(b"100755 ")
    return files
