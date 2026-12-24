from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from agent import device_activity
from agent.config import AgentConfig
from analysis import build_report
from collector import CollectorMetadata, EventType, JSONLStorage, PoEEvent, SessionManager
from collector import windows_collector


def test_run_python_file_imports_from_outside_project(tmp_path):
    path = Path(__file__).resolve().parents[1] / "agent" / "windows_app.py"
    subprocess.run([sys.executable, "-I", "-c",
                    "import runpy,sys; assert 'MonitoringApp' in runpy.run_path(sys.argv[1])",
                    str(path)], cwd=tmp_path, check=True)


def test_collector_minimizes_paths_and_processes(tmp_path, monkeypatch):
    monkeypatch.setattr(windows_collector.platform, "system", lambda: "Windows")
    monkeypatch.setattr(windows_collector, "Observer", Mock())
    batch = Mock()
    collector = windows_collector.WindowsCollector("sample", batch, [tmp_path], debounce_seconds=0)
    collector._running = True
    for name in ("private.py", "private.py", "other.py", ".git/ignored", "index.lock"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("private text")
        collector._file_event(EventType.FILE_MODIFIED, str(path))
    for process in ("mail.exe", "PowerShell.exe", "AutoHotkey.exe"):
        collector._emit(EventType.PROCESS_START, {"process_name": process})
    rows = [call.args[0].metadata for call in batch.add.call_args_list]
    assert [row["file_name"] for row in rows[:3]] == ["file-1", "file-1", "file-2"]
    assert rows[3:] == [{"process_name": "powershell"}, {"process_name": "autohotkey"}]
    assert "private" not in str(rows) and "relative_path" not in str(rows)


def test_activity_optional_and_skips_failed_samples(monkeypatch):
    assert AgentConfig().include_device_activity is False
    counter = device_activity.DeviceActivity()
    counter._done.wait = Mock(side_effect=[False, False, False, True])
    monkeypatch.setattr(device_activity, "_recent_input", Mock(side_effect=[True, OSError(), False]))
    counter.start()
    counter._thread.join()
    assert counter.stop() == (1, 2)


def test_only_totals_in_session_end(tmp_path):
    manager = SessionManager(tmp_path)
    sid = manager.create_session(synthetic=False, collector_name="WindowsCollector")
    session = manager.start_session(sid)
    manager.stop_session(sid, device_activity=(0, 0))
    end = JSONLStorage().read_all(session.storage_path)[-1]
    assert set(end.metadata) == {"device_active_windows", "device_sampled_windows", "duration_seconds"}


@pytest.mark.parametrize("active,total,percent", [(3, 5, 60), (0, 4, 0), (0, 0, None),
                                                  (8, 5, None), (7, 99, None)])
def test_device_activity_does_not_buy_score_or_change_decision(active, total, percent):
    def ev(t, kind, **values):
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=t)
        return PoEEvent(kind, "test", values, timestamp=stamp.isoformat())

    def report(**totals):
        events = [ev(0, "SESSION_START")]
        events.extend(ev(t, "FILE_MODIFIED", file_name=f"file-{t % 2}") for t in (2, 3, 8, 11, 18, 22, 33, 44))
        return build_report(events + [ev(50, "SESSION_END", **totals)],
                            collector=CollectorMetadata(name="WindowsCollector"))

    base = report()
    other = report(device_active_windows=active, device_sampled_windows=total)
    assert other.features.device_activity_percent == percent
    assert other.features.project_files_changed == 2
    assert other.scoring.score == base.scoring.score
    assert other.ml == base.ml
    if percent is not None:
        assert other.report_hash != base.report_hash
