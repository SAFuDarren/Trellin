"""Validate a scoped Agent's output and replay code patches against pinned inputs."""

import difflib
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from research_multiplier.storage.managed_workspaces import uuid_text
from research_multiplier.workflows.agent_work_git import (
    isolated_git_environment,
    validate_code_path,
    validate_code_revision,
)


MAX_PATCH_FILES = 12
_MAX_TEXT_BYTES = 100 * 1024
_MAX_FILE_LINES = 10_000
_MAX_PATCH_BYTES = 256 * 1024


def _text(value, limit, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value or (not empty and not value.strip()):
        raise ValueError("The work result must contain bounded UTF-8 text.")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        raise ValueError("The work result must contain bounded UTF-8 text.") from None
    if size > limit:
        raise ValueError("The work result must contain bounded UTF-8 text.")
    return value, size


def _validate_originals(originals):
    if not isinstance(originals, dict) or not 1 <= len(originals) <= MAX_PATCH_FILES:
        raise ValueError("Implementation requires a bounded set of pinned files.")
    remaining = _MAX_TEXT_BYTES
    for name, content in originals.items():
        validate_code_path(name)
        _, size = _text(content, remaining, empty=True)
        if content.count("\n") > _MAX_FILE_LINES:
            raise ValueError("The code input exceeds the patch line limit.")
        remaining -= size


def _replacements(originals, changes):
    if not isinstance(changes, list) or not 1 <= len(changes) <= len(originals):
        raise ValueError("Implementation must replace at least one pinned file.")
    replacements = {}
    remaining = _MAX_TEXT_BYTES
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"path", "content"}:
            raise ValueError("Each change must name one pinned file and its replacement text.")
        name = change["path"]
        validate_code_path(name)
        if name not in originals or name in replacements:
            raise ValueError("Each changed path must be an approved pinned file listed once.")
        content, size = _text(change["content"], remaining, empty=True)
        if content == originals[name]:
            raise ValueError("Each replacement must change its pinned file.")
        if content.count("\n") > _MAX_FILE_LINES:
            raise ValueError("The replacement exceeds the patch line limit.")
        remaining -= size
        replacements[name] = content
    return replacements


def _git_path(name):
    escaped = []
    for byte in name.encode("utf-8"):
        if byte in {34, 92}:
            escaped.append("\\" + chr(byte))
        elif 32 <= byte < 127:
            escaped.append(chr(byte))
        else:
            escaped.append(f"\\{byte:03o}")
    return '"' + "".join(escaped) + '"'


def _lines(text):
    lines = text.split("\n")
    output = [line + "\n" for line in lines[:-1]]
    if lines[-1]:
        output.append(lines[-1])
    return output


def _patch(originals, replacements):
    patch = []
    for name, content in sorted(replacements.items()):
        before, after = _git_path("a/" + name), _git_path("b/" + name)
        patch.append(f"diff --git {before} {after}\n")
        for line in difflib.unified_diff(_lines(originals[name]), _lines(content), fromfile=before, tofile=after):
            patch.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(patch)


def _check_patch(originals, replacements, patch):
    git = shutil.which("git")
    if git is None:
        raise ValueError("Git is required to verify a proposed patch.")
    encoded = patch.encode("utf-8")
    if len(encoded) > _MAX_PATCH_BYTES:
        raise ValueError("The proposed patch exceeds the delivery size limit.")
    try:
        with TemporaryDirectory(prefix="rm-agent-patch-") as directory:
            root = Path(directory).resolve()
            materialized = {}
            for name in replacements:
                parts = validate_code_path(name).parts
                if os.name == "nt" and any(
                    part.endswith((" ", ".")) or Path(part).is_reserved() or any(char in part for char in ':<>"|?*')
                    for part in parts
                ):
                    raise ValueError("The proposed patch contains a file path that is unsupported on this machine.")
                target = root.joinpath(*parts)
                if not target.resolve().is_relative_to(root):
                    raise ValueError("The proposed patch contains a file path outside its verification directory.")
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(originals[name].encode("utf-8"))
                materialized[name] = target
            subprocess.run(
                [git, "apply", "--whitespace=nowarn", "-"],
                cwd=root,
                env={**isolated_git_environment(), "GIT_CEILING_DIRECTORIES": str(root.parent)},
                input=encoded,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=True,
            )
            if any(path.read_bytes() != replacements[name].encode("utf-8") for name, path in materialized.items()):
                raise ValueError("The proposed patch did not replay to the expected text.")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        raise ValueError("The proposed patch could not be verified against its pinned inputs.") from None


def _result_summary(result, field):
    if not isinstance(result, dict) or set(result) != {"summary", field}:
        raise ValueError("The work result did not match its expected fields.")
    summary, _ = _text(result["summary"], 400)
    if not summary.isprintable():
        raise ValueError("The work result summary must fit on one line.")
    return summary.strip()


def _patch_delivery(summary, originals, replacements):
    body = _patch(originals, replacements)
    _check_patch(originals, replacements, body)
    return {"kind": "patch", "summary": summary, "body": body, "checks": ["patch_applies"]}


def validate_source_patch_base(source_files):
    """Validate and index a patch-ready source snapshot without running Git."""
    if not isinstance(source_files, list) or not 1 <= len(source_files) <= MAX_PATCH_FILES:
        raise ValueError("Implementation requires a bounded set of pinned files.")
    originals, references = {}, {}
    for row in source_files:
        if not isinstance(row, dict) or row.keys() != {"reference_id", "sha256", "text", "path", "reference_revision"}:
            raise ValueError("Implementation requires a complete source snapshot.")
        name, reference_id = row["path"], uuid_text(row["reference_id"])
        uuid_text(row["reference_revision"])
        if not isinstance(name, str) or name in originals or reference_id in references:
            raise ValueError("Each pinned file and its reference must appear once.")
        originals[name] = row["text"]
        references[reference_id] = row
    _validate_originals(originals)
    if any(sha256(row["text"].encode("utf-8")).hexdigest() != row["sha256"] for row in references.values()):
        raise ValueError("The approved source snapshot does not match its digest.")
    return originals, references


def build_source_patch(source_files, output):
    """Build a replayed patch from approved linked-file text and locators."""
    summary = _result_summary(output, "changes")
    originals, references = validate_source_patch_base(source_files)
    if not isinstance(output["changes"], list) or not 1 <= len(output["changes"]) <= len(originals):
        raise ValueError("Implementation must replace at least one pinned file.")
    changes = []
    for change in output["changes"]:
        if not isinstance(change, dict) or change.keys() != {"reference_id", "content"}:
            raise ValueError("Each change must name one pinned reference and its replacement text.")
        reference_id = change["reference_id"]
        if not isinstance(reference_id, str) or reference_id not in references:
            raise ValueError("Each change must refer to an approved pinned file.")
        changes.append({"path": references[reference_id]["path"], "content": change["content"]})
    replacements = _replacements(originals, changes)
    base_files = [
        {key: value for key, value in row.items() if key != "text"}
        for row in sorted(references.values(), key=lambda row: row["path"])
        if row["path"] in replacements
    ]
    return {**_patch_delivery(summary, originals, replacements), "base_files": base_files}


def replay_source_patch(source_files, base_files, patch_body):
    """Replay an accepted unified patch against pinned snapshot text in an isolated temp dir."""
    originals, references = validate_source_patch_base(source_files)
    if not isinstance(patch_body, str) or not patch_body:
        raise ValueError("The reviewed patch body is empty.")
    encoded = patch_body.encode("utf-8")
    if len(encoded) > _MAX_PATCH_BYTES:
        raise ValueError("The reviewed patch exceeds the delivery size limit.")
    if not isinstance(base_files, list) or not 1 <= len(base_files) <= len(originals):
        raise ValueError("The reviewed patch does not identify its base files.")
    target_paths = []
    seen = set()
    for row in base_files:
        if not isinstance(row, dict):
            raise ValueError("Invalid reviewed patch base file entry.")
        ref_id = row.get("reference_id")
        if not isinstance(ref_id, str) or ref_id not in references or ref_id in seen:
            raise ValueError("Reviewed patch base file does not match the approved snapshot.")
        expected = {k: v for k, v in references[ref_id].items() if k != "text"}
        if row != expected:
            raise ValueError("Reviewed patch base file metadata does not match the approved snapshot.")
        seen.add(ref_id)
        target_paths.append(expected["path"])
    git = shutil.which("git")
    if git is None:
        raise ValueError("Git is unavailable to replay the reviewed patch.")
    try:
        with TemporaryDirectory(prefix="rm-patch-replay-") as directory:
            root = Path(directory).resolve()
            materialized = {}
            for name in target_paths:
                parts = validate_code_path(name).parts
                target = root.joinpath(*parts)
                if not target.resolve().is_relative_to(root):
                    raise ValueError("Reviewed patch contains a file path outside its verification directory.")
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(originals[name].encode("utf-8"))
                materialized[name] = target
            subprocess.run(
                [git, "apply", "--whitespace=nowarn", "-"],
                cwd=root,
                env={**isolated_git_environment(), "GIT_CEILING_DIRECTORIES": str(root.parent)},
                input=encoded,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=True,
            )
            remaining = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() or p.is_symlink()}
            if remaining != set(target_paths):
                raise ValueError("Reviewed patch touched unexpected files.")
            replacements = {}
            for name, target in materialized.items():
                if target.is_symlink() or not target.is_file():
                    raise ValueError("Reviewed patch produced a non-regular file.")
                replacements[name] = target.read_bytes().decode("utf-8")
            return replacements
    except (OSError, RuntimeError, UnicodeDecodeError, subprocess.SubprocessError):
        raise ValueError("The reviewed patch could not be replayed against its pinned base.") from None


def build_delivery(mode, inputs, result):
    """Return a bounded delivery for a typed model result.

    Implementation replaces selected UTF-8 files in a transient verification directory.
    The returned Git patch and replay check describe the pinned input snapshot.
    """
    if mode == "implement":
        field = "changes"
    elif mode in ("review", "draft"):
        field = "body"
    else:
        raise ValueError("The work result mode is unavailable.")
    summary = _result_summary(result, field)
    if mode == "implement":
        if not isinstance(inputs, dict) or set(inputs) != {"revision", "files"}:
            raise ValueError("Implementation requires an exact code input snapshot.")
        validate_code_revision(inputs["revision"])
        originals = inputs["files"]
        _validate_originals(originals)
        return _patch_delivery(summary, originals, _replacements(originals, result[field]))
    body, _ = _text(result[field], 16_000)
    return {"kind": mode, "summary": summary, "body": body, "checks": []}
