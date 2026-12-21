# SPDX-License-Identifier: Apache-2.0
"""Check ruff formatting against a shrinking baseline of legacy files."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts" / "ruff-format-baseline.txt"


def load_baseline(path=BASELINE):
    lines = path.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def unformatted_files(root=ROOT):
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "format", "--check", "--output-format", "concise", "."],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError(proc.stderr.strip() or f"ruff format failed with exit {proc.returncode}")
    files = set()
    for line in proc.stdout.splitlines():
        entry = line.strip()
        if entry.startswith("Would reformat: "):
            files.add(Path(entry.removeprefix("Would reformat: ").strip()).as_posix())
        elif ": unformatted:" in entry:
            path = entry.split(":", 1)[0].strip()
            if path:
                files.add(Path(path).as_posix())
    return files


def differences(current, baseline):
    errors = []
    for path in sorted(current - baseline):
        errors.append(
            f"Unformatted file outside baseline: {path}. Run `ruff format {path}` instead of expanding the baseline."
        )
    for path in sorted(baseline - current):
        errors.append(f"Remove formatted or deleted file from scripts/ruff-format-baseline.txt: {path}")
    return errors


def check(root=ROOT):
    return differences(unformatted_files(root), load_baseline(root / "scripts" / "ruff-format-baseline.txt"))


if __name__ == "__main__":
    failures = check()
    if failures:
        sys.exit("\n".join(failures))
