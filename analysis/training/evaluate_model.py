"""Evaluate only the original held-out records using exported PoE parameters."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from sklearn.metrics import accuracy_score, confusion_matrix, f1_score

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from analysis.ml import LABELS, predict_vector, read_parameters
from analysis.training.validate_training_data import load_records


def fingerprint(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def evaluate(weights_path: Path, scaler_path: Path, test_path: Path,
             report_out: Path | None = None) -> dict[str, Any]:
    data = json.loads(weights_path.expanduser().read_text(encoding="utf-8"))
    scaler = json.loads(scaler_path.expanduser().read_text(encoding="utf-8"))
    parameters = read_parameters(data, scaler)
    expected = set(data["test_fingerprints"])
    records = [r for r in load_records(test_path) if fingerprint(r) in expected]
    if not expected or len(records) != data["test_sessions"]:
        raise ValueError("Missing or changed held-out sessions")
    metrics = score(records, parameters, data["model_version"])
    if report_out:
        report_out = report_out.expanduser()
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    return metrics


def score(records, parameters, version):
    results = [predict_vector(r["features"], r["synthetic"], [], parameters, version)
               for r in records]
    y_true = [r["label"] for r in records]
    y_pred = [result.classification for result in results]
    confidences = [result.confidence for result in results]
    raw = [max(result.probabilities, key=result.probabilities.get) for result in results]
    per_class_total = Counter(y_true)
    per_class_correct = Counter(t for t, p in zip(y_true, y_pred) if t == p)

    acc = accuracy_score(y_true, y_pred)
    f1_macro = f1_score(y_true, y_pred, average="macro", labels=LABELS, zero_division=0)
    f1_per_class = f1_score(y_true, y_pred, average=None, zero_division=0, labels=list(LABELS))
    cm = confusion_matrix(y_true, y_pred, labels=list(LABELS))

    print(f"\n  Application accuracy: {acc:.4f}")
    print(f"  Macro F1: {f1_macro:.4f}")
    print(f"  Per-class F1 (order {list(LABELS)}): {[round(float(f), 4) for f in f1_per_class]}")
    print(f"  Mean confidence: {sum(confidences) / len(confidences):.4f}")
    print(f"  Min confidence: {min(confidences):.4f}")
    print(f"  Max confidence: {max(confidences):.4f}")

    print("\n  Confusion matrix (rows=true, cols=pred):")
    print("         " + " ".join(f"{l[:12]:>12}" for l in LABELS))
    for i, label in enumerate(LABELS):
        row = " ".join(f"{v:>12}" for v in cm[i])
        print(f"  {label[:12]:<12} {row}")

    # Per-class accuracy
    print("\n  Per-class accuracy:")
    for label in LABELS:
        tot = per_class_total[label]
        cor = per_class_correct[label]
        print(f"    {label}: {cor}/{tot} = {cor / tot:.4f}" if tot else f"    {label}: 0 samples")

    # Calibration: bin by confidence
    n_bins = 10
    bin_edges = [i / n_bins for i in range(n_bins + 1)]
    calibration = []
    for b in range(n_bins):
        lo, hi = bin_edges[b], bin_edges[b + 1]
        bin_items = [
            (t, p, c)
            for t, p, c in zip(y_true, y_pred, confidences)
            if lo <= c < hi or (b == n_bins - 1 and c == 1.0)
        ]
        if bin_items:
            bin_acc = sum(1 for t, p, _ in bin_items if t == p) / len(bin_items)
            bin_conf = sum(c for _, _, c in bin_items) / len(bin_items)
            calibration.append(
                {
                    "bin": f"{lo:.1f}-{hi:.1f}",
                    "n": len(bin_items),
                    "accuracy": round(bin_acc, 4),
                    "avg_confidence": round(bin_conf, 4),
                }
            )

    print("\n  Calibration (confidence bins):")
    for cal in calibration:
        print(f"    {cal['bin']}: n={cal['n']}, acc={cal['accuracy']}, avg_conf={cal['avg_confidence']}")

    metrics = {
        "model_version": version,
        "synthetic_sessions": sum(r["synthetic"] for r in records),
        "raw_classifier": {
            "accuracy": float(accuracy_score(y_true, raw)),
            "macro_f1": float(f1_score(y_true, raw, labels=LABELS, average="macro", zero_division=0)),
        },
        "test_accuracy": round(acc, 6),
        "test_f1_macro": round(f1_macro, 6),
        "test_f1_per_class": {label: round(f, 6) for label, f in zip(LABELS, f1_per_class)},
        "confusion_matrix": {
            "labels": list(LABELS),
            "matrix": [[int(v) for v in row] for row in cm.tolist()],
        },
        "mean_confidence": round(sum(confidences) / len(confidences), 6),
        "per_class_accuracy": {
            label: round(per_class_correct[label] / per_class_total[label], 6)
            if per_class_total[label] else 0.0
            for label in LABELS
        },
        "calibration": calibration,
        "n_samples": len(y_true),
    }

    print("  Raw classifier before inconclusive rules:", metrics["raw_classifier"])
    return metrics


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Evaluate trained PoE model on held-out data (laptop-friendly).",
    )
    p.add_argument(
        "--weights",
        type=str,
        required=True,
        help="Path to model_weights.json.",
    )
    p.add_argument(
        "--scaler",
        type=str,
        required=True,
        help="Path to scaler_params.json.",
    )
    p.add_argument(
        "--test-data",
        type=str,
        required=True,
        help="Original dataset or held-out subset. Only matching test records are scored.",
    )
    p.add_argument(
        "--report-out",
        type=str,
        default="analysis/training/evaluation_report.json",
        help="Output evaluation report JSON.",
    )
    return p


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    evaluate(
        weights_path=Path(args.weights),
        scaler_path=Path(args.scaler),
        test_path=Path(args.test_data),
        report_out=Path(args.report_out),
    )


if __name__ == "__main__":
    main()
