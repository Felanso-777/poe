"""Behavioral regression tests without real monitoring or a live chain."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from analysis import build_report, extract, predict_session
from analysis.ml import FEATURE_COUNT, predict_vector
from collector.schema import PoEEvent
from collector import windows_collector

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def event(kind, t, **metadata):
    return PoEEvent(kind, "test-run", metadata,
                    timestamp=(START + timedelta(seconds=t)).isoformat())


def writes(times, names=("work.py",)):
    return [
        event("SESSION_START", 0),
        *(event("FILE_MODIFIED", t, relative_path=names[i % len(names)])
          for i, t in enumerate(times)),
        event("SESSION_END", times[-1] + 1),
    ]


@pytest.mark.parametrize("period", [.4, .75, 1.2])
def test_timing_rule_is_reported_without_borrowing_model_confidence(period):
    events = writes([i * period + (i % 3) * .01 for i in range(1, 23)])
    report = build_report(events)
    assert report.ml.classification == "possible_automation"
    assert report.ml.explanation["decision"] == "periodic_file_writes"
    assert not report.ml.inconclusive and report.ml.confidence == 0
    assert report.report_hash == build_report(events).report_hash
    synthetic = build_report([replace(e, synthetic=True) for e in events])
    assert synthetic.ml.inconclusive and synthetic.ml.confidence == 0


@pytest.mark.parametrize("times,names", [
    ([1, 2, 4, 4.7, 8, 12, 12.6, 20, 27, 31], ("one.py",)),
    (list(range(5, 65, 5)), ("autosave.py",)),
    ([i * .05 for i in range(40)], ("formatted.py",)),
    (list(range(1, 20)), ("a.py", "b.py")),
])
def test_irregular_edits_slow_autosave_bursts_and_refactors(times, names):
    report = build_report(writes(times, names))
    assert report.features.periodic_write_interval_seconds is None
    assert report.ml.classification != "possible_automation"


def test_ai_assistant_does_not_penalize_activity():
    events = writes(list(range(1, 21))) + [event("KEYSTROKE_COUNT", 3.5, count=10)]
    editor = build_report(events + [event("PROCESS_START", .2, process_name="editor.exe")])
    assert editor.ml.classification == "likely_human_driven_activity"
    for tool in ("Copilot.exe", "Cursor.exe", "Codex.exe", "Claude.exe"):
        assisted = build_report(events + [event("PROCESS_START", .2, process_name=tool)])
        assert assisted.ml == editor.ml
        assert assisted.scoring.score == editor.scoring.score
        assert assisted.features.automation_indicator_count == 0


def test_process_names_use_exact_executable_stem_and_repeated_evidence():
    def process_run(name, count):
        return build_report([event("SESSION_START", 0),
                             *(event("PROCESS_START", i*3, process_name=name)
                               for i in range(1, count+1)), event("SESSION_END", count*3+1)])
    for name in ("AutoHotkey.EXE", "autohotkey", "Playwright.exe", "SELENIUM.exe"):
        assert process_run(name, 1).ml.inconclusive
        report = process_run(name, 30)
        assert report.features.automation_indicator_count == 30
        assert report.ml.classification == "possible_automation"
    for name in ("myrobot.exe", "robot.exe.bak", "python.exe"):
        assert process_run(name, 30).features.automation_indicator_count == 0
    session = writes([1,2,3,5,7,9,13,14,17,20])
    session.append(event("PROCESS_START", 6, process_name="AutoHotkey.exe"))
    assert build_report(session).ml.classification == "likely_human_driven_activity"


def test_abstention_never_exposes_another_labels_confidence():
    f = extract([event("SESSION_START", 0), event("SESSION_END", 1)])
    result = predict_session(f)
    assert result.inconclusive and result.confidence == 0
    assert "too_few_events" in result.explanation["abstention_reasons"]
    vector = [0.] * FEATURE_COUNT
    vector[0], vector[17] = 20, 1
    for bias in ([0, 0, 0], [0, 0, 4]):
        result = predict_vector(vector, False, [], ([[0]*3]*FEATURE_COUNT, bias, None, None), "test")
        assert result.inconclusive and result.classification == "inconclusive"
        assert result.confidence == 0


def test_existing_processes_do_not_count_as_new_launches(monkeypatch):
    collector = object.__new__(windows_collector.WindowsCollector)
    collector._include_processes = collector._running = True
    collector._emit = Mock()
    existing = SimpleNamespace(info={"pid": 1, "name": "AutoHotkey.exe"})
    new = SimpleNamespace(info={"pid": 2, "name": "editor.exe"})
    monkeypatch.setattr(windows_collector.psutil, "process_iter",
                        Mock(side_effect=[[existing], [existing, new]]))
    def finish(_):
        if collector._emit.called:
            collector._running = False
    monkeypatch.setattr(windows_collector.time, "sleep", finish)
    collector._poll_processes(0)
    collector._emit.assert_called_once_with("PROCESS_START", {"process_name": "editor.exe"})


def test_tracker_writes_full_and_partial_batches_once(tmp_path, monkeypatch):
    from agent import runner
    from collector import JSONLStorage, CollectorMetadata

    config = Mock(output_dir=str(tmp_path), authorized_folders=[tmp_path], include_processes=False)
    monitor = runner.ProductionSessionRunner(config)
    collector = Mock(errors=[], metadata=CollectorMetadata(name="test", synthetic=True))
    monkeypatch.setattr(runner, "WindowsCollector", Mock(return_value=collector))
    monkeypatch.setattr(runner.AuditLedgerClient, "from_env", Mock(return_value=Mock()))
    sid = monitor.start()
    collector.stop.side_effect = monitor._batcher.force_flush
    for i in range(54):
        monitor._batcher.add(PoEEvent("FILE_MODIFIED", sid, synthetic=True))
    result = monitor.stop()
    events = JSONLStorage().read_all(tmp_path / f"{sid}.jsonl")
    assert result["event_count"] == len(events) == len({e.event_id for e in events}) == 56
