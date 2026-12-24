from datetime import datetime, timedelta, timezone
import json

import pytest

from analysis import build_report
from analysis.minute_activity import MODEL, estimate, inputs, probability
from analysis.training.fetch_minutes import aggregate
from collector import CollectorMetadata, PoEEvent


def ev(t, kind="FILE_MODIFIED", **data):
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=t)
    return PoEEvent(kind, "minute", data, timestamp=stamp.isoformat())


def recording(*times, duration=60):
    return [ev(0, "SESSION_START"), *(ev(t, file_name="file-1") for t in times),
            ev(duration, "SESSION_END")]


def test_training_streams_disjoint_and_duplicate_seconds_collapsed():
    rows = [(f"2026-01-01 00:00:{t:02d}", "x", action)
            for t, action in [(1, "Edit.Paste"), (1, "Edit.Delete"), (4, "Edit.BreakLine"),
                              (5, "View.File"), (7, "View.File"), (21, "Debug.StepInto")]]
    assert aggregate(rows) == [[(1 << 1) | (1 << 4), 2]]


def test_trailing_minutes_match_export_and_ignore_partial_start():
    events = recording(0, 3, 5, 10, 10.1, 12, 55, 70, 100, 130, duration=130)
    model = json.loads(MODEL.read_text())
    expected = [probability(model, inputs(row)) for row in ([0, 2, 45], [0, 30])]
    result = estimate(events[::-1])
    assert result["eligible_minutes"] == result["complete_minutes"] == 2
    assert result["mean_probability"] == pytest.approx(sum(expected) / 2, abs=1e-6)
    assert expected[0] != expected[1]


def test_abstains_on_sparse_partial_and_invalid_data(tmp_path):
    assert estimate(recording(1, 5, duration=59)) is None
    assert estimate(recording(1, 1.1) + [ev(12, relative_path=".git/index"),
                    ev(23, "FILE_CREATED", file_size_bytes=0)]) is None
    assert estimate(recording(1, 3), tmp_path / "absent.json") is None
    path = tmp_path / "invalid.json"
    path.write_text("{}")
    assert estimate(recording(1, 3), path) is None


def test_session_integration_keeps_output_separate_from_automation():
    meta = CollectorMetadata(name="WindowsCollector")
    events = recording(3, 7, 14, 17, 19, 36, 54, 56)
    report = build_report(events, collector=meta)
    assert report.ide_activity == estimate(events)
    assert report.to_dict()["ml"]["confidence"] is None
    assert build_report(events, collector=meta, lifecycle_status="aborted").ide_activity is None
    assert build_report(events, collector=CollectorMetadata(name=meta.name, synthetic=True)).ide_activity is None
    automated = build_report(recording(*range(1, 18)), collector=meta)
    assert automated.ml.classification == "possible_automation"
    assert automated.ide_activity is None
