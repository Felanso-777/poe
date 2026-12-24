"""Fit an experimental sustained IDE activity proxy using disjoint developers."""
import json
import random

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score,
                             precision_recall_fscore_support, roc_auc_score)
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from analysis.activity_proxy import FEATURES, MODEL, inputs, probability
from analysis.training.fetch_abb import CACHE, REPO, REV


def dataset(paths):
    groups, rows = [], []
    for i, path in enumerate(paths):
        group = json.loads(path.read_text(encoding="utf-8"))
        groups.extend([i] * len(group))
        rows.extend(group)
    return (np.array([inputs(*r[:3]) for r in rows]),
            np.array([int(r[3] >= 5) for r in rows]), np.array(groups))


def developer_intervals(y, pred, groups):
    """Resample developers, keeping correlated windows together."""
    counts = np.array([
        np.bincount(2 * y[groups == g] + pred[groups == g], minlength=4)
        for g in np.unique(groups)
    ])
    rng = np.random.default_rng(42)
    samples = counts[rng.integers(len(counts), size=(2000, len(counts)))].sum(axis=1)
    tn, fp, fn, tp = samples.T
    acc = (tn + tp) / samples.sum(axis=1)
    f1 = tn / np.maximum(1, 2 * tn + fp + fn) + tp / np.maximum(1, 2 * tp + fp + fn)
    return {key: np.quantile(values, [.025, .975]).tolist()
            for key, values in (("accuracy", acc), ("macro_f1", f1))}


def metrics(y, pred, groups):
    precision, recall, f1, support = precision_recall_fscore_support(
        y, pred, labels=[0, 1], zero_division=0)
    return {
        "developers": len(np.unique(groups)), "windows": len(y),
        "accuracy": float(accuracy_score(y, pred)),
        "macro_f1": float(np.mean(f1)),
        "developer_bootstrap_95pct": developer_intervals(y, pred, groups),
        "mean_developer_accuracy": float(np.mean([
            np.mean(y[groups == g] == pred[groups == g]) for g in np.unique(groups)
        ])),
        "confusion_matrix": confusion_matrix(y, pred, labels=[0, 1]).tolist(),
        "precision": precision.tolist(), "recall": recall.tolist(),
        "f1": f1.tolist(), "support": support.tolist(),
    }


def choose_model(train, val):
    x, y, groups = train
    vx, vy, _ = val
    best = None
    # Compare equal weight per window with reduced weight for prolific developers.
    for power in (0, .5, 1):
        weights = np.bincount(groups)[groups].astype(float) ** -power
        weights /= weights.mean()
        scaler = StandardScaler().fit(x, sample_weight=weights)
        tx = scaler.transform(x)
        for c in (.01, .1, 1, 10):
            model = LogisticRegression(C=c, solver="lbfgs", class_weight="balanced",
                                       max_iter=5000, random_state=42)
            model.fit(tx, y, sample_weight=weights)
            probs = model.predict_proba(scaler.transform(vx))[:, 1]
            for threshold in (.35, .4, .45, .5, .55, .6, .65):
                score = f1_score(vy, probs >= threshold, average="macro")
                if best is None or score > best[0]:
                    best = (score, scaler, model, threshold, power)
    return best[1:]


def train_proxy(paths):
    paths = sorted(paths)
    random.Random(42).shuffle(paths)
    n = round(len(paths) * .7)
    m = n + round(len(paths) * .15)
    train, val, test = map(dataset, (paths[:n], paths[n:m], paths[m:]))
    with threadpool_limits(limits=1):
        scaler, model, threshold, power = choose_model(train, val)
    export = {
        "model_version": "abb-activity-proxy-1.0",
        "source": f"https://github.com/{REPO}/tree/{REV}",
        "algorithm": "balanced binary logistic regression",
        "features": FEATURES, "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "weights": model.coef_[0].tolist(), "bias": float(model.intercept_[0]),
        "threshold": threshold, "C": model.C, "developer_weight_power": power,
        "target": "Navigation or debugging signals in at least 5 of 10 distinct minutes",
        "limitations": [
            "Research proxy trained on IDE edit commands, unvalidated on PoE filesystem changes.",
            "File writes may be automated. Reading, planning and AI-assisted work can be missed.",
            "Does not establish productivity, idleness, automation, identity or authorship.",
            "Windows with no edits are unscored. Do not use for individual performance decisions.",
        ],
    }
    report = {
        "model_version": export["model_version"], "source": export["source"],
        "target": export["target"], "limitations": export["limitations"],
        "class_order": ["limited evidence", "sustained IDE signals"],
        "split": "developer-disjoint, seed 42", "training_windows": len(train[1]),
        "training_developers": len(np.unique(train[2])),
        "training_positive": int(train[1].sum()),
    }
    for name, (x, y, groups) in (("validation", val), ("test", test)):
        probabilities = np.array([probability(export, row) for row in x])
        np.testing.assert_allclose(probabilities, model.predict_proba(scaler.transform(x))[:, 1],
                                   atol=1e-10)
        report[name] = metrics(y, probabilities >= threshold, groups)
        report[name]["roc_auc"] = float(roc_auc_score(y, probabilities))
    # With one modification per distinct edit second and two bookends the
    # baseline calls every window with >=8 edit seconds active. No process data.
    x, y, groups = test
    counts = np.rint(np.expm1(x[:, 0]))
    report["projected_poe_baseline"] = metrics(y, counts >= 8, groups)
    # Stronger comparison against a count threshold tuned on validation only.
    vc = np.rint(np.expm1(val[0][:, 0]))
    cutoff = max(range(1, 61), key=lambda k: f1_score(val[1], vc >= k, average="macro"))
    report["count_only"] = dict(metrics(y, counts >= cutoff, groups), cutoff=cutoff)
    return export, report


if __name__ == "__main__":
    files = list(CACHE.glob("*.json"))
    if len(files) != 145:
        raise SystemExit(f"Found {len(files)}/145 logs. Run python -m analysis.training.fetch_abb")
    export, report = train_proxy(files)
    for path, data in ((MODEL, export), (MODEL.with_name("abb_evaluation.json"), report)):
        path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
