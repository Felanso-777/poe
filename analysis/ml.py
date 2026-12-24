"""
Deterministic, explainable classifier for structured PoE session data.

Supports two weight sources (in priority order):
  1. Trained weights from analysis/training/model_weights.json (if present)
     + scaler params from analysis/training/scaler_params.json (if present)
  2. Hard-coded logistic baseline (fallback, no training required)

The trained model replaces hand-coded weights with scikit-learn-learned
coefficients.  The inference path is dependency-free (pure stdlib) — weights
are loaded once at import time and applied with a dot product + softmax.

Feature order and the MLResult contract are unchanged, so the report builder
and blockchain submission continue to work without modification.

Privacy: only aggregate behavioral features are used. No file contents, no
keystroke text, no window titles, no process arguments.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .features import FEATURE_SCHEMA_VERSION, SessionFeatures, feature_vector

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_WEIGHTS_PATH = Path(__file__).resolve().parent / "training/model_weights.json"


WEIGHTS_PATH = Path(
    os.environ.get("POE_MODEL_WEIGHTS", str(DEFAULT_WEIGHTS_PATH))
).expanduser().resolve()
SCALER_PATH = Path(
    os.environ.get("POE_MODEL_SCALER", str(WEIGHTS_PATH.with_name("scaler_params.json")))
).expanduser().resolve()

# ---------------------------------------------------------------------------
# Labels (must match training_data.schema.json and report contract)
# ---------------------------------------------------------------------------

LABELS = ("likely_human_driven_activity", "possible_automation", "inconclusive")

# ---------------------------------------------------------------------------
# Hard-coded baseline weights (fallback when no trained model is available)
# Coefficients are conservative indicators, not authorship evidence.
# ---------------------------------------------------------------------------

_BASELINE_WEIGHTS = (
    (0.04, 0.001, 0.0), (0.001, 0.0002, 0.0), (0.02, 0.0, 0.0),
    (0.3, -0.1, 0.0), (1.0, -0.3, 0.0), (-0.01, 0.0, 0.0),
    (-0.01, 0.0, 0.0), (-0.01, 0.0, 0.0), (0.0001, 0.0, 0.0),
    (0.001, 0.0, 0.0), (0.05, -0.01, 0.0), (0.02, 0.02, 0.0),
    (0.02, 0.08, 0.0), (0.01, 0.03, 0.0), (0.1, 0.0, 0.0),
    (0.05, 0.03, 0.0), (-0.1, 0.4, 0.0), (1.8, -1.0, 0.0),
    (0.4, -0.1, 0.0),
)
_BASELINE_BIAS = (0.0, -0.2, 0.0)

# ---------------------------------------------------------------------------
# Load trained weights (or fall back to baseline)
# ---------------------------------------------------------------------------

_USED_BASELINE = True
_WEIGHTS = _BASELINE_WEIGHTS
_BIAS = _BASELINE_BIAS
_SCALER_MEAN: list[float] | None = None
_SCALER_SCALE: list[float] | None = None
MODEL_VERSION = "logistic-baseline-1.1"
MODEL_METADATA_VERSION = "1.0"
TRAINING_DATA_SCHEMA_VERSION = "1.0"


FEATURE_COUNT = len(_BASELINE_WEIGHTS)


def _numbers(values, size):
    if not isinstance(values, list) or len(values) != size or any(
        type(v) not in (int, float) or not math.isfinite(v) for v in values
    ):
        raise ValueError("Invalid model dimensions or values")
    return tuple(map(float, values))


def read_parameters(data, scaler=None):
    """Validate the entire export before changing any live inference state."""
    if (data.get("labels", list(LABELS)) != list(LABELS)
            or data.get("feature_version", FEATURE_SCHEMA_VERSION) != FEATURE_SCHEMA_VERSION
            or len(data["weights"]) != FEATURE_COUNT):
        raise ValueError("Model does not match the current feature or label order")
    weights = tuple(_numbers(row, len(LABELS)) for row in data["weights"])
    bias = _numbers(data["bias"], len(LABELS))
    if "scaler_mean" in data or "scaler_scale" in data:
        embedded = {"mean": data["scaler_mean"], "scale": data["scaler_scale"]}
        if scaler is not None and any(scaler[k] != v for k, v in embedded.items()):
            raise ValueError("Scaler does not match weights")
        scaler = embedded
    if scaler is None:
        return weights, bias, None, None
    mean = list(_numbers(scaler["mean"], FEATURE_COUNT))
    scale = list(_numbers(scaler["scale"], FEATURE_COUNT))
    if min(scale) <= 0:
        raise ValueError("Invalid scaler scale")
    return weights, bias, mean, scale


def _load_trained_model() -> None:
    global _USED_BASELINE, _WEIGHTS, _BIAS, _SCALER_MEAN, _SCALER_SCALE
    global MODEL_VERSION, MODEL_METADATA_VERSION
    try:
        data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
        scaler = json.loads(SCALER_PATH.read_text(encoding="utf-8")) if SCALER_PATH.exists() else None
        _WEIGHTS, _BIAS, _SCALER_MEAN, _SCALER_SCALE = read_parameters(data, scaler)
        MODEL_VERSION = str(data.get("model_version", "logistic-trained-1.0"))
        MODEL_METADATA_VERSION = str(data.get("metadata_version", "1.1"))
        _USED_BASELINE = False
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return


# Load at import time
_load_trained_model()


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MLResult:
    classification: str
    confidence: float
    probabilities: dict[str, float]
    model_version: str
    feature_version: str
    explanation: dict[str, Any]
    inconclusive: bool


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------

def model_metadata() -> dict[str, Any]:
    return {
        "metadata_version": MODEL_METADATA_VERSION,
        "model_version": MODEL_VERSION,
        "algorithm": "multiclass logistic regression",
        "feature_version": FEATURE_SCHEMA_VERSION,
        "labels": list(LABELS),
        "training_data_schema_version": TRAINING_DATA_SCHEMA_VERSION,
        "weights": [list(row) for row in _WEIGHTS],
        "bias": list(_BIAS),
        "scaler_mean": _SCALER_MEAN,
        "scaler_scale": _SCALER_SCALE,
        "using_trained_weights": not _USED_BASELINE,
        "limitations": [
            "This model predicts patterns in recorded activity only.",
            "It does not prove human identity, human authorship, or absence of AI assistance.",
            "AI-assisted coding is not penalized.",
            "A high score/confidence confirms recorded activity; it does not verify the value of that activity.",
            "A low score may reflect a short or interrupted recording session, not low effort.",
            "A periodic write pattern can include autosaves. It does not identify an AI tool or reduce the effort score.",
            "Zero confidence denotes an abstention or an unscored rule. Probabilities describe the underlying classifier.",
        ],
    }


def save_model_metadata(path: str | Path) -> Path:
    output = Path(path).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(model_metadata(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return output


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------

def _softmax(scores: list[float]) -> list[float]:
    largest = max(scores)
    values = [math.exp(score - largest) for score in scores]
    total = sum(values)
    return [value / total for value in values]


def predict_vector(vector, synthetic, warnings, parameters, version):
    """Shared inference for session reports and held-out aggregate records."""
    weights, biases, mean, scale = parameters
    if len(vector) != FEATURE_COUNT:
        raise ValueError("Unexpected feature count")
    x = vector if mean is None else [(v - m) / s for v, m, s in zip(vector, mean, scale)]
    # scores[c] = bias[c] + sum(x[f] * weights[f][c])
    scores = [
        bias + sum(value * row[index] for index, value in enumerate(x))
        for bias, row in zip(biases, zip(*weights))
    ]
    probabilities = _softmax(scores)
    ordered = dict(zip(LABELS, (round(value, 6) for value in probabilities)))
    best_index = max(range(len(probabilities)), key=probabilities.__getitem__)
    confidence = probabilities[best_index]

    reasons = []
    if synthetic:
        reasons.append("synthetic")
    if vector[17] < 0.6:
        reasons.append("low_quality")
    if vector[0] < 10:
        reasons.append("too_few_events")
    if confidence < 0.55:
        reasons.append("low_confidence")
    if LABELS[best_index] == "inconclusive":
        reasons.append("model_inconclusive")
    inconclusive = bool(reasons)
    classification = "inconclusive" if inconclusive else LABELS[best_index]

    strongest = sorted(
        zip(x, range(len(x))), key=lambda item: abs(item[0]), reverse=True
    )[:3]
    return MLResult(
        classification=classification,
        confidence=0.0 if inconclusive else ordered[classification],
        probabilities=ordered,
        model_version=version,
        feature_version=FEATURE_SCHEMA_VERSION,
        explanation={
            "method": "weighted feature contributions with softmax probabilities",
            "top_observed_feature_indices": [index for _, index in strongest],
            "warnings": list(warnings),
            "abstention_reasons": reasons,
            "decision": "abstain" if inconclusive else "model",
        },
        inconclusive=inconclusive,
    )


def predict_session(features: SessionFeatures) -> MLResult:
    result = predict_vector(
        feature_vector(features), features.synthetic, features.data_quality_warnings,
        (_WEIGHTS, _BIAS, _SCALER_MEAN, _SCALER_SCALE), MODEL_VERSION,
    )
    if result.inconclusive or features.periodic_write_interval_seconds is None:
        return result
    # A timing rule is not a calibrated probability. Never attach the model's
    # winning confidence to a different label. Keep raw probabilities auditable.
    return replace(
        result, classification="possible_automation", confidence=0.0,
        explanation={
            **result.explanation,
            "decision": "periodic_file_writes",
            "interval_seconds": features.periodic_write_interval_seconds,
            "warnings": [*features.data_quality_warnings,
                         "Regular writes to one file may include autosaves. No authorship inference."],
        },
    )


def is_using_trained_weights() -> bool:
    """Return True if trained weights are loaded (False = baseline fallback)."""
    return not _USED_BASELINE
