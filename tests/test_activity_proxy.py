from datetime import datetime, timedelta, timezone

import pytest

from analysis.activity_proxy import FEATURES, assess, timing
from analysis.training.fetch_abb import summarize
from collector.schema import PoEEvent


def test_proxy_uses_distinct_streams_and_seconds():
    rows = [
        ("2013-01-01 12:03:01", "1", "Edit.BreakLine"),
        ("2013-01-01 12:03:01", "1", "Edit.Paste"),
        ("2013-01-01 12:03:02", "1", "View.File"),
        ("2013-01-01 12:03:30", "1", "Debug.StepOver"),
        ("2013-01-01 12:08:10", "1", "Edit.Find"),
        ("2013-01-01 12:10:10", "1", "View.File"),
    ]
    assert list(summarize(rows)) == [[*timing([181]), 2]]
    assert list(summarize(rows[:2])) == [[*timing([181]), 0]]
    assert list(summarize(rows[2:])) == []


def event(kind, seconds, synthetic=False):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)
    return PoEEvent(kind, "session", timestamp=t.isoformat(), synthetic=synthetic)


def test_proxy_skips_empty_partial_and_synthetic_evidence():
    model = {"features": FEATURES, "bias": 0, "weights": [0] * len(FEATURES),
             "mean": [0] * len(FEATURES), "scale": [1] * len(FEATURES),
             "threshold": .5, "model_version": "test", "limitations": []}
    events = [event("SESSION_START", 0), event("SESSION_END", 1230),
              event("FILE_MODIFIED", 1210), event("PROCESS_START", 10)]
    assert assess(events, model) is None
    events.append(event("FILE_CREATED", 600))
    result = assess(events, model)
    assert result["complete_windows"] == 2
    assert result["windows_with_file_changes"] == 1
    assert result["estimated_sustained_windows"] == 1
    assert assess(events[1:], model) is None
    assert assess(events + [event("FILE_MODIFIED", 10, True)], model) is None


@pytest.mark.parametrize("count", [1, 7, 8, 15, 80, 600])
def test_projected_baseline(count):
    from analysis.features import extract, feature_vector
    from analysis.ml import _BASELINE_BIAS, _BASELINE_WEIGHTS, predict_vector

    events = [event("SESSION_START", 0), event("SESSION_END", 600)]
    events.extend(event("FILE_MODIFIED", i) for i in range(count))
    params = (_BASELINE_WEIGHTS, _BASELINE_BIAS, None, None)
    result = predict_vector(feature_vector(extract(events)), False, [], params, "baseline")
    assert (result.classification == "likely_human_driven_activity") == (count >= 8)
