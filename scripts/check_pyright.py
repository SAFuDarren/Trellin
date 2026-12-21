# SPDX-License-Identifier: Apache-2.0
"""Check pyright diagnostics against a shrinking per-file, per-rule baseline."""

import json
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts" / "pyright-baseline.json"
PYRIGHT_PACKAGE = "pyright@1.1.414"


def load_baseline(path=BASELINE):
    return json.loads(path.read_text(encoding="utf-8"))


def summarize(diagnostics, root=ROOT):
    root_resolved = Path(root).resolve()
    counts = defaultdict(Counter)
    for item in diagnostics:
        if item.get("severity") != "error":
            continue
        file_path = Path(item["file"]).resolve()
        try:
            rel = file_path.relative_to(root_resolved).as_posix()
        except ValueError:
            rel = file_path.as_posix()
        rule = item.get("rule") or "general"
        counts[rel][rule] += 1
    return {rel: dict(sorted(rules.items())) for rel, rules in sorted(counts.items())}


def run_pyright(root=ROOT, pythonpath=sys.executable):
    npx = shutil.which("npx")
    if not npx:
        raise RuntimeError("npx is required to run pinned pyright.")
    cmd = [npx, "--yes", PYRIGHT_PACKAGE, "--pythonpath", pythonpath, "--outputjson"]
    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, check=False)
    if proc.returncode not in (0, 1):
        raise RuntimeError(proc.stderr.strip() or f"pyright failed with exit {proc.returncode}")
    payload = json.loads(proc.stdout)
    return summarize(payload.get("generalDiagnostics", []), root=root)


def differences(current, baseline):
    errors = []
    all_files = sorted(set(current) | set(baseline))
    for path in all_files:
        cur_rules = current.get(path, {})
        base_rules = baseline.get(path, {})
        for rule in sorted(set(cur_rules) | set(base_rules)):
            cur = cur_rules.get(rule, 0)
            base = base_rules.get(rule, 0)
            if cur > base:
                errors.append(
                    f"New pyright error(s) in {path} [{rule}]: {cur} found, baseline allows {base}. Fix the type error instead of expanding scripts/pyright-baseline.json."
                )
            elif cur < base:
                errors.append(
                    f"Shrink scripts/pyright-baseline.json for {path} [{rule}]: {cur} found, baseline lists {base}."
                )
    return errors


def check(root=ROOT):
    return differences(run_pyright(root), load_baseline(root / "scripts" / "pyright-baseline.json"))


if __name__ == "__main__":
    failures = check()
    if failures:
        sys.exit("\n".join(failures))
