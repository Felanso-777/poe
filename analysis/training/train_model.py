"""Train a CPU-only multinomial logistic regression and export PoE artifacts."""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from analysis.ml import LABELS, FEATURE_COUNT, model_metadata, read_parameters
from analysis.training.validate_training_data import load_records
from analysis.training.evaluate_model import fingerprint, score


def split_sessions(records, seed):
    """One validated row per UUID. Reserve both holdouts within each class."""
    rng = random.Random(seed)
    train, val, test = [], [], []
    for label in LABELS:
        group = [r for r in records if r["label"] == label]
        if len(group) < 3:
            raise ValueError(f"Need at least 3 distinct sessions for {label}")
        rng.shuffle(group)
        n_test = max(1, round(len(group) * .15))
        n_holdout = max(n_test + 1, round(len(group) * .30))
        test.extend(group[:n_test])
        val.extend(group[n_test:n_holdout])
        train.extend(group[n_holdout:])
    return train, val, test


def train(input_path: Path, weights_out: Path, scaler_out: Path, metadata_out: Path,
          eval_out: Path, model_version: str, seed: int):
    records = load_records(input_path)
    training, validation, test = split_sessions(records, seed)
    print(f"Train / validation / test: {len(training)} / {len(validation)} / {len(test)}")
    scaler = StandardScaler()
    # lbfgs uses multinomial loss for three classes. sklearn 1.8 removed
    # multi_class and deprecated n_jobs, so limit native threads directly.
    with threadpool_limits(limits=1):
        x = scaler.fit_transform([r["features"] for r in training])
        model = LogisticRegression(solver="lbfgs", class_weight="balanced",
                                   max_iter=5000, random_state=seed)
        model.fit(x, [r["label"] for r in training])

    order = [list(model.classes_).index(label) for label in LABELS]
    params = {"feature_count": FEATURE_COUNT, "mean": scaler.mean_.tolist(),
              "scale": scaler.scale_.tolist()}
    weights = {
        "model_version": model_version,
        "feature_version": model_metadata()["feature_version"],
        "feature_count": FEATURE_COUNT,
        "labels": list(LABELS),
        "weights": model.coef_[order].T.tolist(),
        "bias": model.intercept_[order].tolist(),
        "scaler_mean": params["mean"],
        "scaler_scale": params["scale"],
        "training_sessions": len(training),
        "validation_sessions": len(validation),
        "test_sessions": len(test),
        "synthetic_sessions": sum(r["synthetic"] for r in records),
        "test_fingerprints": [fingerprint(r) for r in test],
        "seed": seed,
    }
    parameters = read_parameters(weights, params)
    print("Validation")
    val = score(validation, parameters, model_version)
    print("Held-out test")
    metrics = score(test, parameters, model_version)
    metrics.update(
        validation_accuracy=val["test_accuracy"], validation_f1_macro=val["test_f1_macro"],
        class_distribution=dict(Counter(r["label"] for r in records)),
        n_train_sessions=len(training), n_val_sessions=len(validation),
        n_test_sessions=len(test), seed=seed,
    )
    metadata = {
        **model_metadata(), **weights,
        "algorithm": "multinomial logistic regression (lbfgs)",
        "metadata_version": "1.1", "using_trained_weights": True,
        "training_metrics": metrics,
    }
    del metadata["test_fingerprints"]
    if weights["synthetic_sessions"]:
        metadata["limitations"].append("Includes synthetic data. For testing only.")
    for path, payload in ((weights_out, weights), (scaler_out, params),
                          (metadata_out, metadata), (eval_out, metrics)):
        path = path.expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return metrics


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Train PoE session classification model (lightweight, laptop-friendly).",
    )
    p.add_argument(
        "--input",
        type=str,
        required=True,
        help="Path to training_data.jsonl.",
    )
    p.add_argument(
        "--weights-out",
        type=str,
        default="analysis/training/model_weights.json",
        help="Output weights JSON (ml.py-compatible).",
    )
    p.add_argument(
        "--scaler-out",
        type=str,
        default="analysis/training/scaler_params.json",
        help="Output scaler parameters JSON.",
    )
    p.add_argument(
        "--metadata-out",
        type=str,
        default="analysis/model_metadata.json",
        help="Output model_metadata.json.",
    )
    p.add_argument(
        "--eval-out",
        type=str,
        default="analysis/training/evaluation_metrics.json",
        help="Output evaluation metrics JSON.",
    )
    p.add_argument(
        "--model-version",
        type=str,
        default="logistic-trained-1.0",
        help="Model version string.",
    )
    p.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducibility.",
    )
    return p


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    train(
        input_path=Path(args.input),
        weights_out=Path(args.weights_out),
        scaler_out=Path(args.scaler_out),
        metadata_out=Path(args.metadata_out),
        eval_out=Path(args.eval_out),
        model_version=args.model_version,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
