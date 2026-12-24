"""
validate_training_data.py — Validate training records against the schema.

Checks each JSONL record against analysis/training_data.schema.json rules:
  - feature_version == "2.0"
  - label is one of the 3 valid classes
  - features is a list of exactly 19 numbers
  - source_session_id is a string
  - synthetic is a boolean
  - No NaN / Inf values in features
  - No missing keys

Usage (run from repository root):
    python analysis/training/validate_training_data.py \
        --input analysis/training/training_data.jsonl
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

from collections import Counter
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from analysis.ml import FEATURE_COUNT as EXPECTED_FEATURE_COUNT, LABELS as VALID_LABELS


def _is_finite_number(value: Any) -> bool:
    if not isinstance(value, (int, float)):
        return False
    if isinstance(value, bool):  # bool is subclass of int in Python
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_record(record: dict[str, Any], line_no: int) -> list[str]:
    """Validate a single record. Returns a list of error messages (empty if valid)."""
    errors: list[str] = []

    if not isinstance(record, dict):
        errors.append(f"line {line_no}: record is not a JSON object")
        return errors

    if record.keys() - {"features", "label", "feature_version", "synthetic", "source_session_id"}:
        errors.append(f"line {line_no}: unexpected fields")

    # feature_version
    if record.get("feature_version") != "2.0":
        errors.append(f"line {line_no}: feature_version must be '2.0'")

    # label
    label = record.get("label")
    if label not in VALID_LABELS:
        errors.append(f"line {line_no}: invalid or missing label '{label}'")

    # features
    features = record.get("features")
    if not isinstance(features, list):
        errors.append(f"line {line_no}: features must be a list")
    else:
        if len(features) != EXPECTED_FEATURE_COUNT:
            errors.append(
                f"line {line_no}: features has {len(features)} items, "
                f"expected {EXPECTED_FEATURE_COUNT}"
            )
        bad_indices = [i for i, v in enumerate(features) if not _is_finite_number(v)]
        if bad_indices:
            errors.append(f"line {line_no}: non-finite feature values at indices {bad_indices}")

    # source_session_id
    sid = record.get("source_session_id")
    try:
        if not isinstance(sid, str):
            raise ValueError
        UUID(sid)
    except ValueError:
        errors.append(f"line {line_no}: source_session_id must be a UUID string")

    # synthetic
    synthetic = record.get("synthetic")
    if not isinstance(synthetic, bool):
        errors.append(f"line {line_no}: synthetic must be a boolean")

    return errors


def load_records(path: Path) -> list[dict]:
    records = {}
    with path.expanduser().open(encoding="utf-8-sig") as fh:
        for number, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                raise ValueError(f"line {number}: invalid JSON") from None
            errors = validate_record(record, number)
            if errors:
                raise ValueError(", ".join(errors))
            sid = str(UUID(record["source_session_id"]))
            if sid in records:
                raise ValueError(f"line {number}: duplicate session")
            record["source_session_id"] = sid
            records[sid] = record
    if not records:
        raise ValueError("Empty dataset")
    return [records[key] for key in sorted(records)]


def validate(input_path: Path) -> int:
    try:
        records = load_records(input_path)
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    counts = Counter(r["label"] for r in records)
    print(f"Valid records: {len(records)}, synthetic: {sum(r['synthetic'] for r in records)}")
    for label in VALID_LABELS:
        print(f"{label}: {counts[label]}")
    if max(counts.values()) >= 2 * min(counts[label] for label in VALID_LABELS):
        print("Warning: class imbalance or missing classes")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Validate PoE training data JSONL against schema rules.",
    )
    p.add_argument(
        "--input",
        type=str,
        required=True,
        help="Path to training_data.jsonl to validate.",
    )
    return p


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    sys.exit(validate(Path(args.input)))


if __name__ == "__main__":
    main()
