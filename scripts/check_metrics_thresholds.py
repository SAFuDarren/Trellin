# SPDX-License-Identifier: Apache-2.0
"""Evaluate delivery and endpoint latency samples against recorded thresholds (#23)."""

import argparse
import json
import sys
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_THRESHOLDS = ROOT / "scripts" / "metrics-thresholds.json"


def load_thresholds(path=DEFAULT_THRESHOLDS):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("thresholds"), dict):
        raise ValueError("Invalid metrics thresholds document.")
    for name, spec in data["thresholds"].items():
        if not isinstance(spec.get("max"), (int, float)) or not isinstance(spec.get("baseline"), (int, float)):
            raise ValueError(f"Threshold {name!r} must define numeric baseline and max.")
        if spec["max"] < spec["baseline"]:
            raise ValueError(f"Threshold {name!r} max cannot be lower than its baseline.")
    return data["thresholds"]


def evaluate(sample, thresholds, *, require_all=False):
    errors = []
    for name, spec in sorted(thresholds.items()):
        if name not in sample:
            if require_all:
                errors.append(f"Missing metric sample: {name}")
            continue
        value = sample[name]
        if not isinstance(value, (int, float)):
            errors.append(f"Metric {name} must be numeric, got {type(value).__name__}.")
            continue
        limit = spec["max"]
        if value > limit:
            unit = spec.get("unit", "")
            errors.append(
                f"Metric breach: {name}={value}{unit} exceeds threshold {limit}{unit} (baseline {spec['baseline']}{unit})."
            )
    return errors


def median_duration_seconds(runs):
    durations = []
    for run in runs:
        if run.get("conclusion") != "success":
            continue
        created = run.get("created_at")
        updated = run.get("updated_at")
        if created is None or updated is None:
            continue
        durations.append(updated - created)
    return float(median(durations)) if durations else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS)
    parser.add_argument("--sample", type=Path, required=True, help="JSON mapping metric names to numeric values.")
    parser.add_argument("--require-all", action="store_true", help="Fail if any configured metric is absent.")
    args = parser.parse_args(argv)
    thresholds = load_thresholds(args.thresholds)
    sample = json.loads(args.sample.read_text(encoding="utf-8"))
    failures = evaluate(sample, thresholds, require_all=args.require_all)
    if failures:
        sys.exit("\n".join(failures))
    print(f"Checked {len(sample)} metric sample(s); all within threshold.")


if __name__ == "__main__":
    main()
