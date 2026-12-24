import json
import os
import subprocess
import sys

import pytest

from analysis.ml import LABELS, predict_vector, read_parameters
from analysis.training.collect_training_data import collect
from analysis.training.generate_demo import generate
from analysis.training.validate_training_data import load_records, validate_record


def test_collection_and_validation(tmp_path):
    generate(tmp_path, 1)
    path = tmp_path / "records.jsonl"
    args = tmp_path / "sessions", tmp_path / "labels.csv", path
    with pytest.raises(ValueError, match="No matching"):
        collect(*args)
    assert collect(*args, include_synthetic=True) == 3
    row = load_records(path)[0]
    assert len(row["features"]) == 19 and row["synthetic"]
    assert validate_record(dict(row, metadata={}), 1)
    for value in (False, float("inf"), float("nan")):
        assert validate_record(dict(row, features=[value] * 19), 1)
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")
    with pytest.raises(ValueError, match="duplicate"):
        load_records(path)


def test_export_and_holdout(tmp_path):
    pytest.importorskip("sklearn")
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from analysis.training.train_model import train, split_sessions
    from analysis.training.evaluate_model import evaluate

    generate(tmp_path, 20)
    path = tmp_path / "records.jsonl"
    collect(tmp_path / "sessions", tmp_path / "labels.csv", path, True)
    weights = tmp_path / "model_weights.json"
    scaler = tmp_path / "scaler_params.json"
    metrics = train(path, weights, scaler, tmp_path / "metadata.json",
                    tmp_path / "metrics.json", "test-export", 42)
    records = load_records(path)
    training, validation, test = split_sessions(records, 42)
    assert [len(training), len(validation), len(test)] == [42, 9, 9]
    assert len({r["source_session_id"] for r in training + validation + test}) == 60
    standard = StandardScaler()
    x = standard.fit_transform([r["features"] for r in training])
    model = LogisticRegression(class_weight="balanced", max_iter=5000, random_state=42)
    model.fit(x, [r["label"] for r in training])
    data = json.loads(weights.read_text())
    params = read_parameters(data, json.loads(scaler.read_text()))
    assert params[2] == pytest.approx(standard.mean_)
    for row in test:
        probs = model.predict_proba(standard.transform([row["features"]]))[0]
        result = predict_vector(row["features"], True, [], params, "test-export")
        assert result.probabilities == pytest.approx(dict(zip(model.classes_, probs)), abs=1e-6)
        assert result.classification == "inconclusive" and result.confidence == 0
    report = evaluate(weights, scaler, path)
    assert report["n_samples"] == 9
    assert report["confusion_matrix"] == metrics["confusion_matrix"]
    path.write_text("\n".join(map(json.dumps, training)))
    with pytest.raises(ValueError, match="held-out"):
        evaluate(weights, scaler, path)
    with pytest.raises(ValueError, match="Scaler"):
        read_parameters(data, {"mean": [0] * 19, "scale": [1] * 19})

    subprocess.run([sys.executable, "-c", """
from pathlib import Path
from analysis.report import build_report
from collector.storage import JSONLStorage
import sys
events = JSONLStorage().read_all(next(Path(sys.argv[1]).glob('*.jsonl')))
report = build_report(events)
assert report.ml.model_version == 'test-export'
assert report.report_hash == build_report(events).report_hash
assert len(report.ml.probabilities) == 3
""", str(tmp_path / "sessions")], check=True,
                   env={**os.environ, "POE_MODEL_WEIGHTS": str(weights),
                        "POE_MODEL_SCALER": str(scaler)})
