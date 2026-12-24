"""
collect_training_data.py — Build labeled training records from saved PoE sessions.

Reads saved session JSONL files,
extracts the 19 behavioral features, applies a user-supplied label, and
writes one JSONL record per session conforming to
analysis/training_data.schema.json.

Usage (run from repository root):
    python analysis/training/collect_training_data.py \
        --sessions-dir ~/.poe/sessions \
        --labels-file labels.csv \
        --output analysis/training/training_data.jsonl

Labels CSV format (header optional, one row per session):
    session_id,label
    <uuid>,likely_human_driven_activity
    <uuid>,possible_automation
    <uuid>,inconclusive

Privacy: only aggregate behavioral features are written. No file contents,
no keystroke text, no window titles, no process arguments.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from uuid import UUID

# Allow running as a script from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from analysis.features import extract, feature_vector  # noqa: E402
from collector.storage import JSONLStorage
from analysis.ml import LABELS, FEATURE_SCHEMA_VERSION
from analysis.training.validate_training_data import validate_record


def _load_labels(labels_path: Path) -> dict[str, str]:
    labels = {}
    with labels_path.expanduser().open(encoding="utf-8-sig", newline="") as fh:
        for line, row in enumerate(csv.reader(fh), 1):
            row = [v.strip() for v in row]
            if not row or (line == 1 and row == ["session_id", "label"]):
                continue
            if len(row) != 2 or row[1] not in LABELS:
                raise ValueError(f"Invalid label row {line}")
            sid = str(UUID(row[0]))
            if sid in labels:
                raise ValueError(f"Duplicate session at label row {line}")
            labels[sid] = row[1]
    return labels


def collect(
    sessions_dir: Path,
    labels_path: Path,
    output_path: Path,
    include_synthetic: bool = False,
) -> int:
    """Collect labeled training records. Returns number of records written."""
    labels = _load_labels(labels_path)
    storage = JSONLStorage()

    sessions_dir = sessions_dir.expanduser().resolve()
    output_path = output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    jsonl_files = sorted(sessions_dir.glob("*.jsonl"))
    print(f"  Found {len(jsonl_files)} session JSONL files in {sessions_dir}")
    print(f"  Loaded {len(labels)} labels from {labels_path}")

    records = {}
    for path in jsonl_files:
        if path.resolve() == output_path:
            raise ValueError("Output cannot overwrite a session")
        try:
            sid = str(UUID(path.stem))
        except ValueError:
            continue  # e.g. pending-submissions.jsonl
        if sid not in labels:
            continue
        events = storage.read_all(path)
        if not events:
            continue
        if sid in records or any(str(UUID(e.session_id)) != sid for e in events):
            raise ValueError("Duplicate or mismatched session ID")
        features = extract(events)
        if features.synthetic and not include_synthetic:
            continue
        record = {
            "feature_version": FEATURE_SCHEMA_VERSION,
            "label": labels[sid],
            "features": list(feature_vector(features)),
            "source_session_id": sid,
            "synthetic": features.synthetic,
        }
        errors = validate_record(record, len(records) + 1)
        if errors:
            raise ValueError(", ".join(errors))
        records[sid] = record
    if not records:
        raise ValueError("No matching eligible labeled sessions")
    with output_path.open("w", encoding="utf-8") as out:
        for record in records.values():
            out.write(json.dumps(record, allow_nan=False) + "\n")
    print(f"Records written: {len(records)}, unused labels: {len(labels) - len(records)}")
    return len(records)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Collect labeled PoE training records from saved sessions.",
    )
    p.add_argument(
        "--sessions-dir",
        type=str,
        default="~/.poe/sessions",
        help="Directory containing *.jsonl session files (default: ~/.poe/sessions).",
    )
    p.add_argument(
        "--labels-file",
        type=str,
        required=True,
        help="CSV file mapping session_id -> label.",
    )
    p.add_argument(
        "--output",
        type=str,
        default="analysis/training/training_data.jsonl",
        help="Output JSONL path (default: analysis/training/training_data.jsonl).",
    )
    p.add_argument(
        "--include-synthetic",
        action="store_true",
        help="Include synthetic (MockCollector) sessions in training data.",
    )
    return p


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    collect(
        sessions_dir=Path(args.sessions_dir),
        labels_path=Path(args.labels_file),
        output_path=Path(args.output),
        include_synthetic=args.include_synthetic,
    )


if __name__ == "__main__":
    main()
