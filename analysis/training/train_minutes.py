"""Fit a timing model, calibrate scores and evaluate on disjoint ABB developers."""
import json
import random

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score, roc_curve
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from analysis.minute_activity import FEATURES, MODEL, VERSION, inputs, probability
from .fetch_abb import REPO, REV
from .fetch_minutes import CACHE
from .train_abb import metrics


def data(paths):
    x, y, groups = [], [], []
    for group, path in enumerate(paths):
        for mask, count in json.loads(path.read_text(encoding="utf8")):
            if mask.bit_count() < 2:
                continue
            x.append(inputs(i for i in range(60) if mask & (1 << i)))
            y.append(int(count >= 3))
            groups.append(group)
    return np.array(x), np.array(y), np.array(groups)


def reliability(y, p):
    bins = []
    indices = np.minimum(9, (p * 10).astype(int))
    for k in range(10):
        selected = indices == k
        if selected.any():
            bins.append(dict(n=int(selected.sum()), predicted=float(p[selected].mean()),
                             observed=float(y[selected].mean())))
    return {
        "brier": float(brier_score_loss(y, p)), "log_loss": float(log_loss(y, p)),
        "ece_10": sum(row["n"] * abs(row["predicted"] - row["observed"]) for row in bins) / len(y),
        "reliability": bins,
    }


def fit(paths):
    paths = sorted(paths)
    if len(paths) != 145 or len(set(paths)) != 145:
        raise ValueError("Expected 145 distinct developer logs. Run analysis.training.fetch_minutes")
    random.Random(42).shuffle(paths)
    training, calibration, test = paths[:102], paths[102:124], paths[124:]
    x, y, _ = data(training)
    cx, cy, _ = data(calibration)
    tx, ty, groups = data(test)
    scaler = StandardScaler().fit(x)
    classifier = LogisticRegression(max_iter=2000).fit(scaler.transform(x), y)
    logits = classifier.decision_function(scaler.transform(cx))
    calibrator = LogisticRegression(max_iter=2000).fit(logits[:, None], cy)
    coefficients = classifier.coef_[0] / scaler.scale_
    export = {
        "model_version": VERSION,
        "source": f"https://github.com/{REPO}/tree/{REV}",
        "features": FEATURES, "coefficients": coefficients.tolist(),
        "intercept": float(classifier.intercept_[0] - coefficients @ scaler.mean_),
        "calibration_slope": float(calibrator.coef_[0, 0]),
        "calibration_intercept": float(calibrator.intercept_[0]),
    }
    probabilities = np.array([probability(export, row) for row in tx])
    # Diagnostic operating point from calibration developers only. No cutoff
    # is used for decisions in the tracker.
    cp = calibrator.predict_proba(logits[:, None])[:, 1]
    fpr, tpr, thresholds = roc_curve(cy, cp)
    cutoff = float(thresholds[np.argmax(tpr - fpr)])
    test_logits = classifier.decision_function(scaler.transform(tx))
    np.testing.assert_allclose(probabilities, calibrator.predict_proba(test_logits[:, None])[:, 1], atol=1e-10)
    report = {
        "model_version": VERSION, "source": export["source"],
        "method": "Standardized logistic regression with separate sigmoid calibration",
        "target": "Navigation or debugging in >=3 of 6 ten-second bins given >=2 edit seconds",
        "split": "Developer-disjoint 102/22/21, sorted blob IDs shuffled with seed 42",
        "train_minutes": len(y), "calibration_minutes": len(cy), "test_minutes": len(ty),
        "test_positive_rate": float(ty.mean()),
        "baseline_training_prevalence": reliability(ty, np.full(len(ty), y.mean())),
        "uncalibrated": reliability(ty, classifier.predict_proba(scaler.transform(tx))[:, 1]),
        "calibrated": reliability(ty, probabilities),
        "roc_auc": float(roc_auc_score(ty, probabilities)),
        "at_probability_half": metrics(ty, probabilities >= .5, groups),
        "diagnostic_balanced_cutoff": cutoff,
        "at_calibration_cutoff": metrics(ty, probabilities >= cutoff, groups),
        "scope": "Tested on ABB edit commands only. No validation of Windows saves, human identity or agent detection.",
    }
    return export, report


if __name__ == "__main__":
    with threadpool_limits(limits=1):
        export, report = fit(CACHE.glob("*.json"))
    for path, obj in [(MODEL, export), (MODEL.with_name("minute_evaluation.json"), report)]:
        path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf8")
    print(report["test_minutes"], report["roc_auc"], report["calibrated"])
