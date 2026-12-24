"""Windows scoring is based on workspace changes, independent of automation flags."""
from datetime import datetime, timedelta, timezone

import pytest

from analysis import build_report
from collector import CollectorMetadata
from collector.schema import PoEEvent


def event(t, kind="FILE_MODIFIED", **data):
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=t)
    return PoEEvent(kind, "evidence", data, timestamp=stamp.isoformat())


def windows(events):
    return build_report(
        [event(0, "SESSION_START"), *events, event(100, "SESSION_END")],
        collector=CollectorMetadata(name="WindowsCollector", authorized=True),
    )


def noise():
    return [
        *[event(i / 100, relative_path=r"repo\.git\objects\abc") for i in range(85)],
        *[event(i, "PROCESS_START", process_name="powershell.exe") for i in range(60)],
        *[event(i, "PROCESS_END", process_name="powershell.exe") for i in range(60)],
        event(61, relative_path="node_modules/pkg/index.js"),
        event(62, relative_path="app/.venv/bin/script.py"),
        event(63, relative_path="index.lock"),
    ]


def test_process_and_repository_noise_cannot_earn_activity():
    result = windows(noise())
    assert result.features.event_count > 200
    assert result.features.ignored_file_events == 88
    assert result.scoring.score == 0
    assert result.ml.inconclusive and result.ml.confidence == 0
    assert result.ml.explanation["eligible_event_count"] == 2
    assert "_activity_vector" not in result.to_json()


def test_separated_edits_are_invariant_to_process_churn_and_git():
    edits = [event(t, relative_path="src/main.py") for t in (3, 7, 11, 22, 36, 47, 64, 78, 86)]
    result = windows(edits)
    other = windows(noise() + edits)
    assert other.ml == result.ml
    assert other.scoring.score == result.scoring.score == 80
    assert result.ml.classification == "likely_human_driven_activity"
    assert result.ml.probabilities == {}
    assert result.ml.explanation["confidence_available"] is False
    assert result.ml.explanation["decision"] == "separated_project_writes"


def test_bulk_write_and_one_later_save_are_two_bursts():
    events = [event(15, "FILE_CREATED", relative_path="empty.py", file_size_bytes=0)]
    events.extend(event(38+i/100, relative_path=f"src/{i}.js") for i in range(40))
    result = windows(events + [event(68, relative_path="work.py")] + noise())
    assert result.features.project_write_bursts == 2
    assert result.scoring.score == 20
    assert result.ml.inconclusive
    assert "isolated_write_bursts" in result.ml.explanation["abstention_reasons"]


def test_report_does_not_accept_a_self_selected_mode():
    with pytest.raises(TypeError, match="declared_work_mode"):
        build_report([], declared_work_mode="Manual")


def test_tracker_percentages_come_from_counts_without_baseline_weights(monkeypatch):
    from analysis import ml
    monkeypatch.setattr(ml, "_USED_BASELINE", True)
    monkeypatch.setattr(ml, "predict_vector", lambda *args, **kwargs: pytest.fail("used baseline"))
    for times, expected in [([2, 3, 5, 7, 9, 11, 14, 16], 20),
                            ([2, 13, 25, 37, 49, 51, 64, 86], 80)]:
        report = windows([event(t, file_name="file-1") for t in times])
        assert report.scoring.score == expected
        assert report.to_dict()["ml"]["confidence"] is None
        assert report.ml.probabilities == {}


def test_periodic_project_writes_still_detected_amid_git_noise():
    result = windows([event(i * .5, relative_path="generated.txt") for i in range(1, 30)] + noise())
    assert result.ml.classification == "possible_automation"
    assert result.ml.explanation["decision"] == "periodic_file_writes"


def shells(times=(4, 9, 15, 22, 33, 48), name="PwSh.EXE"):
    return [event(t + delta, kind, process_name=name) for t in times
            for delta, kind in [(0, "PROCESS_START"), (1, "PROCESS_END")]]


def test_repeated_shell_timing_is_a_warning_only():
    from dataclasses import replace
    from analysis import predict_session

    edits = [event(t, relative_path="app.js") for t in (6, 34)]
    no_shells = windows(edits)
    assert no_shells.ml.inconclusive
    assert any("Shell timing unavailable" in w for w in no_shells.warnings)
    events = edits + shells()
    result = windows(events[::-1])
    assert result.ml == windows(events).ml
    assert result.ml.classification == "possible_automation"
    assert result.ml.confidence == 0
    assert result.ml.explanation["decision"] == "shell_write_pattern"
    assert result.features.short_shell_cycles == 6
    assert result.features.shell_linked_write_bursts == 2
    assert result.scoring.score == no_shells.scoring.score == 20
    assert predict_session(replace(result.features, data_quality_score=.3)).inconclusive
    assert windows([replace(e, synthetic=True) for e in events]).ml.inconclusive


@pytest.mark.parametrize("processes", [
    shells(name="Copilot.exe"), shells(name="Codex.exe"),
    shells((4, 4, 4, 33, 33, 33)), shells((4, 9, 15, 22, 33)),
    shells((52, 58, 63, 74, 81, 92)), shells((-30, -20, 4, 33, 102, 114)),
])
def test_unrelated_or_insufficient_cycles_stay_inconclusive(processes):
    result = windows(processes + [event(t, relative_path="app.js") for t in (6, 34)])
    assert result.ml.inconclusive
    assert not result.features.shell_linked_write_bursts


def test_assisted_refactor_and_ordinary_editing_with_terminal_activity():
    refactor = [event(6+i/100, relative_path=f"{i}.js") for i in range(30)]
    tools = shells() + shells(name="Cursor.exe")
    assert windows(tools + refactor).ml.inconclusive
    edits = refactor + [event(t, relative_path="main.js") for t in (13, 28, 34, 49, 67, 81)]
    result = windows(edits + tools)
    assert result.ml.classification == "likely_human_driven_activity"
    assert result.ml == windows(edits).ml
    assert result.scoring == windows(edits).scoring


def created(t=35, size=2048):
    return event(t, "FILE_CREATED", file_name="file-3", file_size_bytes=size)


def test_sparse_creation_review_requires_separate_corroboration():
    from dataclasses import replace
    from analysis import predict_session

    edits = [created(), event(35.1, file_name="file-3", file_size_bytes=2048)]
    result = windows(shells() + edits)
    assert result.ml.classification == "possible_automation"
    assert result.ml.confidence == 0
    assert result.ml.explanation["decision"] == "shell_file_creation"
    assert result.ml.explanation["model_abstained"]
    assert result.ml.explanation["evidence"]["corroboration"] == "sustained_shell_runs"
    assert result.scoring.score == windows(edits).scoring.score
    assert predict_session(replace(result.features, data_quality_score=.2)).inconclusive
    assert windows([replace(ev, synthetic=True) for ev in shells() + edits]).ml.inconclusive


def test_sparse_replacement_needs_prior_removal_and_same_file_growth():
    runs = shells((4, 16, 33))
    removed = [event(5, "FILE_DELETED", file_name="old"), event(34.9, "FILE_DELETED", file_name="tmp")]
    changes = [created(size=40), event(70, file_name="file-3", file_size_bytes=4096)]
    result = windows(runs + removed + changes)
    assert result.ml.explanation["evidence"]["corroboration"] == "repeated_removals"
    assert result.ml.explanation["evidence"]["largest_growth_bytes"] == 4056
    assert result.ml.classification == "possible_automation"
    assert windows(runs + removed[1:] + changes).ml.inconclusive
    assert windows(runs + removed[:1] + changes).ml.inconclusive
    assert windows(runs + removed + changes[:1] + [event(70, file_name="other", file_size_bytes=4096)]).ml.inconclusive


@pytest.mark.parametrize("events", [
    [created()],  # paste
    shells(name="Cursor.exe") + [created()],
    shells((33,)) + [created()],
    shells() + [created(t=75)],  # shell activity unrelated to creation
    shells() + [created(size=100)],
    shells() + [event(35, file_name="file-3", file_size_bytes=4000)],
    shells() + [created(), event(38, file_name="file-3"), event(55, file_name="file-3")],
    shells() + [created(), event(50, "KEYSTROKE_COUNT", count=4)],
    shells() + [created(), event(48, "WINDOW_FOCUS", app_name="editor")],
])
def test_sparse_negative_controls(events):
    assert windows(events).ml.classification != "possible_automation"


def test_large_separate_shell_linked_creations_with_an_unrelated_save():
    edits = [event(6, "FILE_CREATED", file_name="a", file_size_bytes=1800),
             event(6.01, file_name="a", file_size_bytes=1800),
             created(35, 2300), event(35.01, file_name="file-3", file_size_bytes=2300),
             event(35.02, file_name="existing", file_size_bytes=90000),
             event(70, file_name="other", file_size_bytes=70000)]
    result = windows(shells() + edits)
    assert result.ml == windows((shells() + edits)[::-1]).ml
    assert result.ml.classification == "possible_automation"
    assert result.ml.explanation["decision"] == "shell_linked_growth"
    evidence = result.ml.explanation["evidence"]
    assert evidence["large_bursts"] == 2 and evidence["largest_growth_bytes"] == 2300
    assert result.scoring.score == windows(edits).scoring.score == 30
    assert windows(edits).ml.classification != "possible_automation"
    assert windows(shells() + edits + [event(83, file_name="other")]).ml.classification != "possible_automation"


def test_growth_on_an_existing_file_needs_observed_deltas():
    edits = [event(t, file_name="existing", file_size_bytes=size)
             for t, size in [(1, 50000), (6, 52000), (35, 55000)]]
    result = windows(shells() + edits)
    assert result.ml.explanation["decision"] == "shell_linked_growth"
    assert result.features.shell_growth_evidence["largest_growth_bytes"] == 3000


@pytest.mark.parametrize("first", [
    event(6, file_name="existing", file_size_bytes=100000),
    event(6, "FILE_CREATED", file_name="small", file_size_bytes=48),
    event(6, "FILE_CREATED", file_name="missing"),
])
def test_one_bulk_paste_and_one_unproven_increase_do_not_trigger(first):
    result = windows(shells() + [first, created(35), event(35.01, file_name="file-3", file_size_bytes=2048),
                                 event(73, file_name="other", file_size_bytes=100)])
    assert result.ml.inconclusive
    assert result.features.shell_growth_evidence is None


def gradual(times=(2, 12, 17, 31, 64), sizes=(8, 21, 33, 67, 120)):
    return [event(t, file_name="work", file_size_bytes=size) for t, size in zip(times, sizes)]


def test_gradual_edits_have_limited_support_without_keyboard_telemetry():
    from dataclasses import replace
    from analysis import predict_session

    result = windows(gradual()[::-1])
    assert result.ml.classification == "likely_human_driven_activity"
    assert result.ml.explanation["decision"] == "incremental_file_edits"
    assert result.ml.explanation["evidence"]["size_changes"] == 4
    assert result.to_dict()["ml"]["confidence"] is None
    assert result.features.device_activity_percent is None
    assert predict_session(replace(result.features, data_quality_score=.2), windows_tracker=True).inconclusive
    assert windows([replace(e, synthetic=True) for e in gradual()]).ml.inconclusive
    assert windows(gradual() + shells()).ml.classification != "likely_human_driven_activity"


@pytest.mark.parametrize("edits", [
    gradual()[:4], gradual(times=(2, 12, 22, 32, 42)), gradual(times=(1, 2, 3, 4, 5)),
    gradual(sizes=(1, 2, 3, 4, 5)), gradual(sizes=(8, 21, 33, 67, 8100)),
    gradual(sizes=(8, 21, 33, 33, 120)), gradual(sizes=(8, 21, 33, None, 120)),
    gradual()[:-1] + [event(64, file_name="different", file_size_bytes=120)],
])
def test_insufficient_or_mechanical_saves_still_abstain(edits):
    assert windows(edits).ml.inconclusive
