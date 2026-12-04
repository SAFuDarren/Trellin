# SPDX-License-Identifier: Apache-2.0
"""Validate PR change files (`changes/<issue>.md`) and merge-time release stamps."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PACKAGE_FILE = "pyproject.toml"
COMPAT_MARKER = "tests/compat_validation/PACKAGE_VERSION"
CHANGELOG_FILE = "CHANGELOG.md"
CHANGES_DIR = "changes"
BUMP_CHOICES = ("patch", "minor", "major")

VERSION_PATTERN = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
CHANGE_FILE_PATTERN = re.compile(r"^changes/([1-9][0-9]*)\.md$")
STAMP_TRAILER = re.compile(r"(?m)^Trellin-Release-Stamp:\s*((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))\s*$")
BUMP_TRAILER = re.compile(r"(?m)^Trellin-Release-Bump:\s*(patch|minor|major)\s*$")
PR_FIX_HINT = (
    "Add exactly one release note file at changes/<issue>.md (optional YAML front matter: "
    "'bump: minor' or 'bump: major') and do not edit pyproject.toml version, "
    "tests/compat_validation/PACKAGE_VERSION, or CHANGELOG.md directly; the owner stamps the "
    "release version at merge time with scripts/review_merge.py --stamp."
)


def git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(result.stderr.strip() or f"git {args[0]} failed.")
    return result.stdout


def commit_at(ref: str, *, cwd: Path | None = None) -> str:
    try:
        return git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}", cwd=cwd).strip()
    except SystemExit as exc:
        extra = " Fetch origin main before checking." if ref == "origin/main" else ""
        raise SystemExit(f"Could not resolve {ref} to a Git commit.{extra}") from exc


def parse_pyproject_version(content: str, *, label: str = PACKAGE_FILE) -> tuple[int, int, int]:
    project = re.search(r"(?m)^[ \t]*\[project\][ \t]*(?:#[^\n]*)?$", content)
    if project:
        section = re.split(r"(?m)^[ \t]*\[", content[project.end():], maxsplit=1)[0]
        version = re.search(
            r"""(?m)^[ \t]*version[ \t]*=[ \t]*(["'])([^"'\n]+)\1[ \t]*(?:#[^\n]*)?$""", section,
        )
        match = VERSION_PATTERN.fullmatch(version[2]) if version else None
        if match:
            major, minor, patch = match.groups()
            return int(major), int(minor), int(patch)
    raise SystemExit(f"{label} needs a static [project] version in MAJOR.MINOR.PATCH form.")


def package_version(commit: str, *, cwd: Path | None = None) -> tuple[int, int, int]:
    content = git("show", f"{commit}:{PACKAGE_FILE}", cwd=cwd)
    return parse_pyproject_version(content, label=f"{commit[:12]}:{PACKAGE_FILE}")


def set_pyproject_version(content: str, version: str) -> str:
    if not VERSION_PATTERN.fullmatch(version):
        raise SystemExit(f"Invalid semantic version {version!r}.")
    project = re.search(r"(?m)^[ \t]*\[project\][ \t]*(?:#[^\n]*)?$", content)
    if not project:
        raise SystemExit(f"{PACKAGE_FILE} is missing a [project] section.")
    rest = content[project.end():]
    next_section = re.search(r"(?m)^[ \t]*\[", rest)
    section_end = project.end() + (next_section.start() if next_section else len(rest))
    section = content[project.end():section_end]
    pattern = re.compile(r"""(?m)^([ \t]*version[ \t]*=[ \t]*["'])([^"'\n]+)(["'][ \t]*(?:#[^\n]*)?)$""")
    updated, count = pattern.subn(rf"\g<1>{version}\g<3>", section, count=1)
    if count != 1:
        raise SystemExit(f"{PACKAGE_FILE} is missing a static [project] version line.")
    return content[:project.end()] + updated + content[section_end:]


def increment(version: tuple[int, int, int], bump: str) -> str:
    major, minor, patch = version
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def parse_change_file(text: str, *, path: str = "changes/<issue>.md") -> tuple[str, str]:
    """Parse optional YAML front matter (`bump: patch|minor|major`) and changelog body."""
    bump = "patch"
    lines = text.splitlines()
    body_start = 0
    if lines and lines[0].strip() == "---":
        closing = next((idx for idx in range(1, len(lines)) if lines[idx].strip() == "---"), None)
        if closing is None:
            raise SystemExit(f"{path}: unterminated YAML front matter. Close it with '---'.")
        for raw_line in lines[1:closing]:
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            key, sep, value = stripped.partition(":")
            if not sep or key.strip() != "bump":
                raise SystemExit(f"{path}: unsupported front matter line {raw_line!r}. Only 'bump: patch|minor|major' is allowed.")
            candidate_bump = value.strip().strip("'\"")
            if candidate_bump not in BUMP_CHOICES:
                raise SystemExit(f"{path}: invalid bump {candidate_bump!r}. Use patch, minor, or major.")
            bump = candidate_bump
        body_start = closing + 1

    body = "\n".join(lines[body_start:]).strip()
    if not body:
        raise SystemExit(f"{path}: add a non-empty changelog entry describing the change.")
    normalized_lines = body.splitlines()
    if not normalized_lines[0].lstrip().startswith("- "):
        normalized_lines[0] = f"- {normalized_lines[0].lstrip()}"
    return bump, "\n".join(normalized_lines)


def format_changelog_section(existing: str, version: str, body: str) -> str:
    if re.search(rf"(?m)^## {re.escape(version)}\s*$", existing):
        raise SystemExit(f"{CHANGELOG_FILE} already contains a section for {version}.")
    header = re.match(r"^# Changes\r?\n+", existing)
    section = f"## {version}\n\n{body.strip()}\n"
    if header:
        rest = existing[header.end():].lstrip("\r\n")
        return f"# Changes\n\n{section}\n{rest}" if rest else f"# Changes\n\n{section}"
    rest = existing.lstrip("\r\n")
    return f"# Changes\n\n{section}\n{rest}" if rest else f"# Changes\n\n{section}"


def change_files_in_tree(commit: str, *, cwd: Path | None = None) -> list[str]:
    output = git("ls-tree", "-r", "--name-only", commit, "--", CHANGES_DIR, cwd=cwd)
    return [line.strip() for line in output.splitlines() if line.strip()]


def is_release_stamp_commit(commit: str, *, cwd: Path | None = None) -> tuple[str, str] | None:
    """Return `(version, bump)` if `commit` is a clean release-stamp commit."""
    message = git("show", "-s", "--format=%B", commit, cwd=cwd)
    stamp = STAMP_TRAILER.search(message)
    if not stamp:
        return None
    parent_check = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{commit}^1"],
        cwd=cwd, capture_output=True, text=True,
    )
    if parent_check.returncode != 0:
        return None
    parent = parent_check.stdout.strip()
    status_lines = git("diff", "--name-status", parent, commit, cwd=cwd).splitlines()
    if not status_lines:
        return None
    deleted_changes: list[str] = []
    for line in status_lines:
        parts = line.split("\t")
        status, path = parts[0], parts[-1]
        if path in {PACKAGE_FILE, COMPAT_MARKER, CHANGELOG_FILE}:
            continue
        if status.startswith("D") and CHANGE_FILE_PATTERN.fullmatch(path):
            deleted_changes.append(path)
            continue
        return None
    bump_match = BUMP_TRAILER.search(message)
    bump = bump_match.group(1) if bump_match else "patch"
    if len(deleted_changes) == 1:
        file_bump, _ = parse_change_file(git("show", f"{parent}:{deleted_changes[0]}", cwd=cwd), path=deleted_changes[0])
        if bump_match and file_bump != bump:
            raise SystemExit(
                f"Stamp trailer bump {bump!r} does not match {deleted_changes[0]} front matter {file_bump!r}."
            )
        bump = file_bump
    return stamp.group(1), bump


def _require_ancestor(base: str, candidate: str, *, base_label: str, candidate_label: str, cwd: Path | None = None) -> None:
    ancestry = subprocess.run(
        ["git", "merge-base", "--is-ancestor", base, candidate],
        cwd=cwd, capture_output=True, text=True,
    )
    if ancestry.returncode == 1:
        raise SystemExit(f"{candidate_label} does not include {base_label}. Rebase or merge {base_label} before stamping/merging.")
    if ancestry.returncode:
        raise SystemExit(ancestry.stderr.strip() or "Could not compare Git commit ancestry.")


def validate_unstamped_pr(
    base: str,
    candidate: str,
    *,
    issue: int | None = None,
    bump: str | None = None,
    cwd: Path | None = None,
) -> tuple[str, int, str]:
    merge_base = git("merge-base", base, candidate, cwd=cwd).strip()
    changed = [line.strip() for line in git("diff", "--name-only", merge_base, candidate, cwd=cwd).splitlines() if line.strip()]

    forbidden: list[str] = []
    if COMPAT_MARKER in changed:
        forbidden.append(COMPAT_MARKER)
    if CHANGELOG_FILE in changed:
        forbidden.append(CHANGELOG_FILE)
    if PACKAGE_FILE in changed and package_version(candidate, cwd=cwd) != package_version(merge_base, cwd=cwd):
        forbidden.append(f"{PACKAGE_FILE} version")
    if forbidden:
        raise SystemExit(f"Direct release metadata edit is not allowed ({', '.join(forbidden)}). {PR_FIX_HINT}")

    change_files = change_files_in_tree(candidate, cwd=cwd)
    bad_names = [path for path in change_files if not CHANGE_FILE_PATTERN.fullmatch(path)]
    if bad_names:
        raise SystemExit(f"Invalid file(s) under {CHANGES_DIR}/: {', '.join(bad_names)}. {PR_FIX_HINT}")
    if len(change_files) != 1:
        found = ", ".join(change_files) if change_files else "none"
        raise SystemExit(f"Expected exactly one change file under {CHANGES_DIR}/, found {found}. {PR_FIX_HINT}")

    change_path = change_files[0]
    match = CHANGE_FILE_PATTERN.fullmatch(change_path)
    assert match is not None
    change_issue = int(match.group(1))
    if issue is not None and change_issue != issue:
        raise SystemExit(
            f"Change file {change_path} does not match linked issue #{issue}. Rename it to changes/{issue}.md."
        )

    file_bump, _ = parse_change_file(git("show", f"{candidate}:{change_path}", cwd=cwd), path=change_path)
    if bump is not None and bump != file_bump:
        raise SystemExit(
            f"Requested --bump {bump} does not match {change_path} (which declares {file_bump}). "
            f"Set 'bump: {bump}' in {change_path} front matter or omit --bump."
        )
    return file_bump, change_issue, change_path


def validate_stamped_candidate(
    base: str,
    candidate: str,
    *,
    bump: str = "patch",
    base_label: str = "origin/main",
    candidate_label: str = "HEAD",
    cwd: Path | None = None,
) -> str:
    _require_ancestor(base, candidate, base_label=base_label, candidate_label=candidate_label, cwd=cwd)
    leftover = change_files_in_tree(candidate, cwd=cwd)
    if leftover:
        raise SystemExit(
            f"Stamped release candidate still contains change file(s): {', '.join(leftover)}. "
            "Run scripts/review_merge.py --stamp to fold them into CHANGELOG.md and remove them."
        )

    base_version = package_version(base, cwd=cwd)
    candidate_version = ".".join(map(str, package_version(candidate, cwd=cwd)))
    expected = increment(base_version, bump)
    if candidate_version != expected:
        raise SystemExit(
            f"Expected {bump} version {expected} from {base_label}, found {candidate_version} on {candidate_label}. "
            "Run scripts/review_merge.py --stamp to stamp the next version from main."
        )
    marker = git("show", f"{candidate}:{COMPAT_MARKER}", cwd=cwd).strip()
    if marker != candidate_version:
        raise SystemExit(f"{COMPAT_MARKER} on {candidate_label} must match package version {candidate_version}.")

    changelog = git("show", f"{candidate}:{CHANGELOG_FILE}", cwd=cwd)
    heading = re.search(rf"(?m)^## {re.escape(candidate_version)}\s*$", changelog)
    if not heading:
        raise SystemExit(f"{CHANGELOG_FILE} on {candidate_label} must include a '## {candidate_version}' section.")
    top_heading = re.search(r"(?m)^## (.+)$", changelog)
    if not top_heading or top_heading.group(1).strip() != candidate_version:
        raise SystemExit(f"{CHANGELOG_FILE} on {candidate_label} must place '## {candidate_version}' at the top.")
    return candidate_version


def stamp_worktree(
    repo_root: Path,
    base: str,
    head: str,
    *,
    issue: int | None = None,
    bump: str | None = None,
    git_config: tuple[tuple[str, str], ...] = (),
) -> tuple[str, str, str]:
    """Fold `changes/<issue>.md` into release metadata in a clean temporary worktree.

    Returns `(stamped_sha, next_version, resolved_bump)`.
    """
    resolved_bump, _, change_path = validate_unstamped_pr(base, head, issue=issue, bump=bump, cwd=repo_root)
    change_text = git("show", f"{head}:{change_path}", cwd=repo_root)
    _, body = parse_change_file(change_text, path=change_path)
    next_version = increment(package_version(base, cwd=repo_root), resolved_bump)

    config_args: list[str] = []
    for key, value in git_config:
        config_args.extend(["-c", f"{key}={value}"])

    with tempfile.TemporaryDirectory(prefix="trellin-stamp-") as folder:
        worktree = Path(folder) / "tree"
        git("worktree", "add", "--detach", str(worktree), head, cwd=repo_root)
        try:
            ancestry = subprocess.run(
                ["git", "merge-base", "--is-ancestor", base, "HEAD"],
                cwd=worktree, capture_output=True, text=True,
            )
            if ancestry.returncode == 1:
                merge = subprocess.run(
                    ["git", *config_args, "merge", "--no-edit", "--no-ff", base],
                    cwd=worktree, capture_output=True, text=True,
                )
                if merge.returncode != 0:
                    raise SystemExit(
                        f"Could not merge current main ({base[:12]}) cleanly into PR head ({head[:12]}): "
                        f"{merge.stderr.strip() or merge.stdout.strip()}"
                    )
            elif ancestry.returncode != 0:
                raise SystemExit(ancestry.stderr.strip() or "Could not compare ancestry while stamping.")

            pyproject_path = worktree / PACKAGE_FILE
            pyproject_path.write_text(
                set_pyproject_version(pyproject_path.read_text(encoding="utf-8"), next_version),
                encoding="utf-8",
            )
            (worktree / COMPAT_MARKER).write_text(f"{next_version}\n", encoding="ascii")
            changelog_path = worktree / CHANGELOG_FILE
            changelog_path.write_text(
                format_changelog_section(changelog_path.read_text(encoding="utf-8"), next_version, body),
                encoding="utf-8",
            )
            (worktree / change_path).unlink()

            git("add", PACKAGE_FILE, COMPAT_MARKER, CHANGELOG_FILE, change_path, cwd=worktree)
            message = (
                f"chore(release): stamp {next_version}\n\n"
                f"Trellin-Release-Stamp: {next_version}\n"
                f"Trellin-Release-Bump: {resolved_bump}"
            )
            git(*config_args, "commit", "-s", "-m", message, cwd=worktree)
            stamped_sha = git("rev-parse", "HEAD", cwd=worktree).strip()
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], cwd=repo_root, capture_output=True, text=True)

    validate_stamped_candidate(base, stamped_sha, bump=resolved_bump, base_label=base[:12], candidate_label=stamped_sha[:12], cwd=repo_root)
    return stamped_sha, next_version, resolved_bump


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main", help="Latest fetched main ref (default: origin/main).")
    parser.add_argument("--candidate", default="HEAD", help="Committed candidate ref (default: HEAD).")
    parser.add_argument(
        "--mode",
        choices=("pr", "stamped"),
        default="pr",
        help="pr: validate unstamped changes/<issue>.md or a stamped release commit; stamped: require stamped release metadata.",
    )
    parser.add_argument("--issue", type=int, help="Expected issue number for changes/<issue>.md.")
    parser.add_argument("--bump", choices=BUMP_CHOICES, default=None)
    args = parser.parse_args(argv)

    base = commit_at(args.base)
    candidate = commit_at(args.candidate)

    if args.mode == "stamped":
        stamp_info = is_release_stamp_commit(candidate)
        resolved_bump = args.bump or (stamp_info[1] if stamp_info else "patch")
        if stamp_info and args.bump and args.bump != stamp_info[1]:
            raise SystemExit(f"Requested --bump {args.bump} does not match stamped bump {stamp_info[1]}.")
        version = validate_stamped_candidate(
            base, candidate, bump=resolved_bump, base_label=args.base, candidate_label=args.candidate,
        )
        print(f"{args.candidate} is stamped at {version} ({resolved_bump} from {args.base}).")
        return 0

    stamp_info = is_release_stamp_commit(candidate)
    if stamp_info is not None:
        stamped_version, stamped_bump = stamp_info
        if args.bump and args.bump != stamped_bump:
            raise SystemExit(f"Requested --bump {args.bump} does not match stamped bump {stamped_bump}.")
        version = validate_stamped_candidate(
            base, candidate, bump=stamped_bump, base_label=args.base, candidate_label=args.candidate,
        )
        if version != stamped_version:
            raise SystemExit(f"Stamp trailer {stamped_version} differs from package version {version}.")
        print(f"{args.candidate} is stamped at {version} ({stamped_bump} from {args.base}).")
        return 0

    resolved_bump, change_issue, change_path = validate_unstamped_pr(
        base, candidate, issue=args.issue, bump=args.bump,
    )
    print(f"{args.candidate} carries valid {resolved_bump} change file {change_path} (#{change_issue}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
