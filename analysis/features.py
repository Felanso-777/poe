"""
analysis/features.py — Behavioral feature extraction from PoE event lists.

Extracts only defensible, observable metrics from the existing PoEEvent schema.
No inferences about code authorship, typing speed, or human vs. AI origin are made.

All fields are computed from data already collected; nothing new is captured here.
Missing or incomplete data is represented as None or 0, never raises.

Public API
----------
    SessionFeatures   (dataclass)
    extract(events)   -> SessionFeatures
    feature_vector(features) -> tuple[float, ...]
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import ceil
from typing import Optional

from collector.schema import EventType, PoEEvent
from collector.project_metadata import AUTOMATION_NAMES, SHELL_NAMES, ignore_path

FEATURE_SCHEMA_VERSION = "2.0"


# ---------------------------------------------------------------------------
# Output dataclass
# ---------------------------------------------------------------------------

@dataclass
class SessionFeatures:
    """
    Behavioral metrics extracted from a list of PoEEvents.

    All numeric fields that cannot be computed from available data are
    set to None (optional) or 0 (counts), never raise.

    Fields
    ------
    session_id : str
        Session identifier taken from the first event.  Empty string if no events.
    event_count : int
        Total number of events in the session (including bookend events).
    duration_seconds : float or None
        Wall-clock duration.  Computed from SESSION_START / SESSION_END timestamps
        if present; falls back to max_ts - min_ts across all events.
        None for empty sessions.
    events_per_minute : float or None
        event_count / (duration_seconds / 60).  None if duration is 0 or None.
    unique_event_types : int
        Number of distinct EventType values observed.
    type_diversity_ratio : float
        unique_event_types / total possible types (9).  Range [0, 1].
    inter_event_gaps_seconds : list[float]
        Time differences (seconds) between consecutive events, sorted by timestamp.
        Empty if fewer than 2 events.
    mean_gap_seconds : float or None
        Arithmetic mean of inter_event_gaps_seconds.  None if no gaps.
    max_gap_seconds : float or None
        Maximum gap.  None if no gaps.
    total_keystrokes : int
        Sum of all KEYSTROKE_COUNT metadata 'count' values.
    total_lines_added : int
        Sum of all FILE_MODIFIED metadata 'lines_added' values.
    total_lines_deleted : int
        Sum of all FILE_MODIFIED metadata 'lines_deleted' values.
    file_types_seen : list[str]
        Unique programming languages from FILE_MODIFIED / FILE_CREATED metadata.
    process_names_seen : list[str]
        Unique process names from PROCESS_START metadata.
    has_session_bookends : bool
        True if both SESSION_START and SESSION_END events are present.
    """

    session_id:                  str            = ""
    event_count:                 int            = 0
    duration_seconds:            Optional[float] = None
    events_per_minute:           Optional[float] = None
    unique_event_types:          int            = 0
    type_diversity_ratio:        float          = 0.0
    inter_event_gaps_seconds:    list           = field(default_factory=list)
    mean_gap_seconds:            Optional[float] = None
    max_gap_seconds:             Optional[float] = None
    total_keystrokes:            int            = 0
    total_lines_added:           int            = 0
    total_lines_deleted:         int            = 0
    file_types_seen:             list           = field(default_factory=list)
    process_names_seen:          list           = field(default_factory=list)
    has_session_bookends:        bool           = False
    feature_schema_version:      str             = FEATURE_SCHEMA_VERSION
    file_event_count:            int             = 0
    window_focus_count:          int             = 0
    process_start_count:         int             = 0
    process_end_count:           int             = 0
    workflow_transition_count:   int             = 0
    interaction_event_count:     int             = 0
    automation_indicator_count:  int             = 0
    # Supplemental timing evidence. The model's 19-column vector stays unchanged.
    periodic_write_interval_seconds: Optional[float] = None
    median_gap_seconds:          Optional[float] = None
    gap_stddev_seconds:          Optional[float] = None
    data_quality_score:           float           = 0.0
    data_quality_warnings:        list            = field(default_factory=list)
    synthetic:                    bool            = False
    project_write_count:          int             = 0
    project_files_changed:        int             = 0
    device_active_windows:        Optional[int]   = None
    device_sampled_windows:       Optional[int]   = None
    device_activity_percent:      Optional[float] = None
    project_write_bursts:         int             = 0
    project_write_windows:        int             = 0
    observation_windows:          int             = 0
    short_shell_cycles:          int             = 0
    shell_linked_write_bursts:    int             = 0
    shell_growth_evidence:        Optional[dict]  = None
    incremental_edit_evidence:    Optional[dict]  = None
    shell_creation_evidence:      Optional[dict]  = None
    ignored_file_events:          int             = 0
    # Only the baseline uses the filtered aggregate vector. Keep the raw
    # features and trained-model input contract intact.
    _activity_vector: Optional[tuple[float, ...]] = field(default=None, repr=False)

    # Total possible event types (used for diversity ratio denominator)
    _TOTAL_EVENT_TYPES: int = field(default=len(EventType), init=False, repr=False, compare=False)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ISO_FORMATS = (
    "%Y-%m-%dT%H:%M:%S.%f%z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%SZ",
)


def _parse_ts(ts_str: str) -> Optional[datetime]:
    """Try several ISO-8601 variants.  Return None on failure."""
    for fmt in _ISO_FORMATS:
        try:
            dt = datetime.strptime(ts_str, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    # Python 3.11+ fromisoformat handles all modern ISO 8601
    try:
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _safe_mean(values: list[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _safe_median(values: list[float]) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _safe_stddev(values: list[float], mean: Optional[float]) -> Optional[float]:
    if not values or mean is None:
        return None
    return (sum((value - mean) ** 2 for value in values) / len(values)) ** 0.5


# ---------------------------------------------------------------------------
# Main extractor
# ---------------------------------------------------------------------------

def _periodic_writes(timed, file_count):
    """Recognize a sustained, fast single-target loop, not general edit volume."""
    if file_count < 8:
        return None
    writes = []
    targets = set()
    for stamp, event in timed:
        if event.event_type not in (EventType.FILE_MODIFIED, EventType.FILE_CREATED):
            continue
        target = event.metadata.get("relative_path") or event.metadata.get("file_name")
        if not isinstance(target, str) or not target:
            return None
        targets.add(target.replace("\\", "/").casefold())
        if len(targets) > 1:
            return None
        if event.event_type == EventType.FILE_MODIFIED:
            writes.append(stamp)
    # Ignore the creation notification and session bookends. A burst from a
    # formatter or a refactor is insufficient evidence of sustained repetition.
    if len(writes) < 8 or (writes[-1] - writes[0]).total_seconds() < 4:
        return None
    intervals = [(b - a).total_seconds() for a, b in zip(writes, writes[1:])]
    cadence = _safe_median(intervals)
    if not 0.2 <= cadence <= 1.5:
        return None
    tolerance = max(0.045, cadence * 0.10)
    regular = sum(abs(gap - cadence) <= tolerance for gap in intervals)
    return round(cadence, 3) if regular >= 0.90 * len(intervals) else None


WINDOW_SECONDS = 10


def _automation_process(event):
    name = event.metadata.get("process_name") or ""
    return str(name).strip().casefold().removesuffix(".exe") in AUTOMATION_NAMES


def _shell_activity(events, origin, duration):
    """Group short runs by shell. Process polls have no PID or writer identity."""
    by_shell = {}
    for ev in events:
        if ev.event_type not in (EventType.PROCESS_START, EventType.PROCESS_END):
            continue
        name = str(ev.metadata.get("process_name") or "").strip().casefold().removesuffix(".exe")
        if name not in SHELL_NAMES:
            continue
        stamp = _parse_ts(ev.timestamp)
        if stamp is not None:
            t = (stamp - origin).total_seconds()
            if 0 <= t <= duration:
                by_shell.setdefault(name, []).append((t, ev))

    for name in sorted(by_shell):
        cycles = []
        start = None
        for t, ev in sorted(by_shell[name], key=lambda item: item[0]):
            if ev.event_type == EventType.PROCESS_START:
                start = (t, ev)
                continue
            # Collapse overlapping starts and tightly clustered launches.
            if (start and 0.1 <= t - start[0] <= 3
                    and (not cycles or start[0] - cycles[-1][0] >= 3)):
                cycles.append((start[0], t, start[1]))
            start = None
        launches = [t for t, ev in by_shell[name] if ev.event_type == EventType.PROCESS_START]
        yield launches, cycles


def _burst_growth(writes, origin, bursts):
    """Largest observed increase per burst. A first modification has no baseline."""
    previous = {}
    growth = {}
    index = 0
    for stamp, target, kind, size in sorted(writes, key=lambda row: row[0]):
        offset = (stamp - origin).total_seconds()
        while index + 1 < len(bursts) and bursts[index + 1] <= offset:
            index += 1
        if not target or type(size) is not int or size < 0:
            previous.pop(target, None)
            continue
        prior = previous.get(target)
        previous[target] = (offset, size)
        if prior is None:
            if kind != EventType.FILE_CREATED:
                continue
            delta = size
        elif offset - prior[0] <= 30:
            delta = size - prior[1]
        else:
            continue
        burst = bursts[index]
        growth[burst] = max(growth.get(burst, 0), delta)
    return growth


def _incremental_edits(writes):
    """Small irregular changes on a single target can support a short recording."""
    ordered = sorted(writes, key=lambda row: row[0])
    if len(ordered) < 5 or not ordered[0][1]:
        return None
    if any(target != ordered[0][1] or type(size) is not int or size < 0
           for _, target, _, size in ordered):
        return None
    span = (ordered[-1][0] - ordered[0][0]).total_seconds()
    gaps, deltas = [], []
    for before, after in zip(ordered, ordered[1:]):
        gap = (after[0] - before[0]).total_seconds()
        delta = abs(after[3] - before[3])
        if after[2] != EventType.FILE_MODIFIED or gap < 2 or not 0 < delta <= 512:
            return None
        gaps.append(gap)
        deltas.append(delta)
    if span < 30 or max(gaps) < 2 * min(gaps) or len(set(deltas)) < 3:
        return None
    return {"size_changes": len(deltas), "span_seconds": round(span, 2),
            "largest_change_bytes": max(deltas)}


def _shell_pattern(activity, bursts, growth):
    if len(bursts) < 2:
        return [], 0, None
    for _, cycles in activity:
        if len(cycles) < 6 or cycles[-1][0] - cycles[0][0] < 20:
            continue

        # Count each cycle and each burst once. Allow two seconds for polling.
        linked = []
        i = 0
        for burst in bursts:
            while i < len(cycles) and cycles[i][1] + 2 < burst:
                i += 1
            if i < len(cycles) and cycles[i][0] <= burst:
                linked.append(burst)
                i += 1
        if len(linked) < 2 or linked[-1] - linked[0] < 10:
            continue
        large = [t for t in linked if growth.get(t, 0) >= 1024]
        if (len(large) >= 2 and large[-1] - large[0] >= 10
                and 3 * len(large) >= 2 * len(bursts)):
            return [ev for _, _, ev in cycles], len(linked), {
                "large_bursts": len(large), "largest_growth_bytes": max(growth[t] for t in large),
                "span_seconds": round(large[-1] - large[0], 2),
            }
        if len(linked) >= 0.8 * len(bursts):
            return [ev for _, _, ev in cycles], len(linked), None
    return [], 0, None


def _creation_pattern(activity, writes, deletions, origin):
    """Require independent process and file evidence for sparse new-file sessions."""
    changes = sorted(writes, key=lambda row: row[0])
    if not changes or changes[0][2] != EventType.FILE_CREATED:
        return None
    stamp, target, _, initial = changes[0]
    if not target or type(initial) is not int or initial <= 0:
        return None
    previous = 0
    growth = 0
    for _, path, _, size in changes:
        if path != target or type(size) is not int or size < 0:
            return None
        growth = max(growth, size - previous)
        previous = size
    if growth < 1024:
        return None
    created = (stamp - origin).total_seconds()
    # A single paste or a formatter alone is insufficient. Require a completed
    # shell run immediately before creation and a separate corroborating pattern.
    if not any(0 <= created - end <= 3 for _, cycles in activity for _, end, _ in cycles):
        return None
    starts = []
    for t in sorted(t for launches, _ in activity for t in launches):
        if not starts or t - starts[-1] >= 3:
            starts.append(t)
    if len(starts) < 3 or starts[-1] - starts[0] < 20:
        return None
    sustained = any(
        len(cycles) >= 6 and cycles[0][0] <= created - 10 and cycles[-1][0] >= created + 10
        for _, cycles in activity
    )
    # A replacement alone may be an editor's atomic save. Look for another
    # shell-associated removal well before that replacement.
    removed = [(dt - origin).total_seconds() for dt in deletions if origin <= dt <= stamp]
    replacement = any(abs(t - created) <= 1 for t in removed) and any(
        0 <= t <= created - 10 and any(0 <= t - launch <= 3 for launch in starts)
        for t in removed
    )
    if not (sustained or replacement):
        return None
    return {
        "shell_launch_groups": len(starts),
        "largest_growth_bytes": growth,
        "corroboration": "sustained_shell_runs" if sustained else "repeated_removals",
    }


def extract(events: list[PoEEvent]) -> SessionFeatures:
    """Preserve the raw audit counts and isolate project evidence for decisions."""
    raw = _extract_raw(events)
    if not events:
        return raw

    evidence = []
    writes = []
    deletions = []
    starts = []
    for ev in events:
        kind = ev.event_type
        if kind in (EventType.PROCESS_START, EventType.PROCESS_END):
            # Process polling is system-wide. An ordinary process cannot be
            # attributed to the authorized workspace, even if it is an IDE.
            if (kind == EventType.PROCESS_START and raw.automation_indicator_count >= 3
                    and _automation_process(ev)):
                evidence.append(ev)
            continue
        if kind in (EventType.FILE_CREATED, EventType.FILE_MODIFIED, EventType.FILE_DELETED):
            path = str(ev.metadata.get("relative_path") or ev.metadata.get("file_name") or "")
            if ignore_path(path):
                raw.ignored_file_events += 1
                continue
            if kind == EventType.FILE_DELETED:
                stamp = _parse_ts(ev.timestamp)
                if path and stamp is not None:
                    deletions.append(stamp)
                raw.ignored_file_events += 1
                continue
            if kind == EventType.FILE_CREATED and ev.metadata.get("file_size_bytes") == 0:
                raw.ignored_file_events += 1
                continue
            stamp = _parse_ts(ev.timestamp)
            if stamp is None:
                raw.ignored_file_events += 1
                continue
            writes.append((stamp, path.replace("\\", "/").casefold(), kind, ev.metadata.get("file_size_bytes")))
        elif kind == EventType.SESSION_END:
            active = ev.metadata.get("device_active_windows")
            total = ev.metadata.get("device_sampled_windows")
            if (type(active) is int and type(total) is int and 0 <= active <= total
                    and total * 10 <= (raw.duration_seconds or 0) + 0.1):
                raw.device_active_windows = active
                raw.device_sampled_windows = total
                raw.device_activity_percent = round(100 * active / total, 2) if total else None
        elif kind == EventType.SESSION_START:
            stamp = _parse_ts(ev.timestamp)
            if stamp is not None:
                starts.append(stamp)
        evidence.append(ev)

    filtered = _extract_raw(evidence)
    raw.periodic_write_interval_seconds = filtered.periodic_write_interval_seconds
    duration = raw.duration_seconds or 0
    if starts and raw.has_session_bookends and duration > 0:
        origin = min(starts)
        raw.observation_windows = ceil(duration / WINDOW_SECONDS)
        changes = [((stamp - origin).total_seconds(), target) for stamp, target, _, _ in writes]
        offsets = sorted(s for s, _ in changes if 0 <= s <= duration)
        raw.project_files_changed = len({target for s, target in changes if target and 0 <= s <= duration})
        raw.project_write_count = len(offsets)
        # Coalesce files touched by the same save/checkout into a single burst.
        # Anchor each burst to its first write, not the previous notification.
        last = -1.0
        windows = set()
        bursts = []
        for seconds in offsets:
            if seconds - last >= 1.0:
                last = seconds
                bursts.append(seconds)
                raw.project_write_bursts += 1
                windows.add(min(int(seconds // WINDOW_SECONDS), raw.observation_windows - 1))
        raw.project_write_windows = len(windows)
        if not (raw.total_keystrokes or raw.window_focus_count or raw.periodic_write_interval_seconds):
            activity = list(_shell_activity(events, origin, duration))
            valid = (not raw.synthetic and len(offsets) == len(writes) and len(starts) == 1
                     and sum(e.event_type == EventType.SESSION_END for e in events) == 1
                     and all(ev.session_id == raw.session_id and (dt := _parse_ts(ev.timestamp)) is not None
                             and 0 <= (dt - origin).total_seconds() <= duration for ev in events))
            growth = _burst_growth(writes, origin, bursts) if valid and activity and bursts else {}
            cycles, linked, growth_evidence = _shell_pattern(activity, bursts, growth)
            if cycles:
                raw.short_shell_cycles = len(cycles)
                raw.shell_linked_write_bursts = linked
                raw.shell_growth_evidence = growth_evidence
                # Only corroborated launches contribute to evidence quality.
                filtered = _extract_raw(evidence + cycles)
            elif valid and activity and 1 <= len(bursts) <= 2 and raw.event_count >= 10:
                raw.shell_creation_evidence = _creation_pattern(activity, writes, deletions, origin)
            elif (valid and filtered.event_count < 10 and raw.project_write_windows >= 3
                  and not deletions and raw.automation_indicator_count == 0
                  and sum(len(launches) for launches, _ in activity) < 3):
                raw.incremental_edit_evidence = _incremental_edits(writes)
    raw._activity_vector = feature_vector(filtered)
    return raw


def _extract_raw(events: list[PoEEvent]) -> SessionFeatures:
    """
    Extract behavioral features from a list of PoEEvents.

    Parameters
    ----------
    events : list[PoEEvent]
        All events for a single session (order is not assumed; sorted internally).

    Returns
    -------
    SessionFeatures
        All available metrics.  Missing / uncomputable fields are None or 0.
    """
    if not events:
        return SessionFeatures(
            data_quality_score=0.0,
            data_quality_warnings=[
                "No events were collected; classification is inconclusive."
            ],
        )

    # --- Parse timestamps --------------------------------------------------
    timed: list[tuple[datetime, PoEEvent]] = []
    for ev in events:
        dt = _parse_ts(ev.timestamp)
        if dt is not None:
            timed.append((dt, ev))

    timed.sort(key=lambda x: x[0])
    sorted_events = [ev for _, ev in timed]

    # --- Basic fields -------------------------------------------------------
    session_id       = sorted_events[0].session_id if sorted_events else (events[0].session_id if events else "")
    event_count      = len(events)
    type_set         = {ev.event_type for ev in events}
    unique_types     = len(type_set)
    diversity_ratio  = unique_types / len(EventType)

    has_start        = any(ev.event_type == EventType.SESSION_START for ev in events)
    has_end          = any(ev.event_type == EventType.SESSION_END   for ev in events)

    # --- Duration -----------------------------------------------------------
    duration: Optional[float] = None
    if timed:
        # Prefer SESSION_START / SESSION_END events for duration
        start_times = [dt for dt, ev in timed if ev.event_type == EventType.SESSION_START]
        end_times   = [dt for dt, ev in timed if ev.event_type == EventType.SESSION_END]

        if start_times and end_times:
            duration = (max(end_times) - min(start_times)).total_seconds()
        else:
            # Fallback: span of all timestamps
            duration = (timed[-1][0] - timed[0][0]).total_seconds()

    # --- Events per minute -------------------------------------------------
    epm: Optional[float] = None
    if duration is not None and duration > 0:
        epm = event_count / (duration / 60.0)

    # --- Inter-event gaps --------------------------------------------------
    gaps: list[float] = []
    if len(timed) >= 2:
        for i in range(1, len(timed)):
            gap = (timed[i][0] - timed[i - 1][0]).total_seconds()
            if gap >= 0:
                gaps.append(gap)

    # --- Aggregate metadata stats ------------------------------------------
    total_keystrokes  = 0
    total_lines_added = 0
    total_lines_del   = 0
    file_types: set[str] = set()
    procs:      set[str] = set()
    file_event_count = 0
    window_focus_count = 0
    process_start_count = 0
    process_end_count = 0
    interaction_event_count = 0
    automation_indicator_count = 0

    for ev in events:
        et = EventType(ev.event_type)

        if et == EventType.KEYSTROKE_COUNT:
            total_keystrokes += int(ev.metadata.get("count", 0))
            interaction_event_count += 1

        elif et in (EventType.FILE_MODIFIED, EventType.FILE_CREATED):
            file_event_count += 1
            interaction_event_count += 1
            lang = ev.metadata.get("language", "")
            if lang:
                file_types.add(lang)
            if et == EventType.FILE_MODIFIED:
                total_lines_added += int(ev.metadata.get("lines_added",   0))
                total_lines_del   += int(ev.metadata.get("lines_deleted", 0))

        elif et == EventType.PROCESS_START:
            process_start_count += 1
            pname = ev.metadata.get("process_name", "")
            if pname:
                procs.add(pname)
            if _automation_process(ev):
                automation_indicator_count += 1
        elif et == EventType.PROCESS_END:
            process_end_count += 1
        elif et == EventType.WINDOW_FOCUS:
            window_focus_count += 1
            interaction_event_count += 1

    mean_gap = _safe_mean(gaps)
    warnings: list[str] = []
    if len(events) < 10:
        warnings.append("Fewer than ten events were recorded. Evidence is limited.")
    if not has_start or not has_end:
        warnings.append("Session bookends are incomplete; duration may be approximate.")
    if not timed:
        warnings.append("Event timestamps could not be parsed.")
    if any(ev.synthetic for ev in events):
        warnings.append("Synthetic collector data is for testing only and is not real evidence.")
    quality = 1.0
    if len(events) < 10:
        quality -= 0.45
    if not has_start or not has_end:
        quality -= 0.2
    if not timed:
        quality -= 0.25
    if any(ev.synthetic for ev in events):
        quality = 0.0

    workflow_transition_count = sum(
        1 for previous, current in zip(sorted_events, sorted_events[1:])
        if previous.event_type != current.event_type
    )

    cadence = None
    if (has_start and has_end and len(timed) == len(events)
            and not total_keystrokes and not window_focus_count
            and EventType.FILE_DELETED not in type_set):
        cadence = _periodic_writes(timed, file_event_count)

    return SessionFeatures(
        session_id               = session_id,
        event_count              = event_count,
        duration_seconds         = duration,
        events_per_minute        = epm,
        unique_event_types       = unique_types,
        type_diversity_ratio     = diversity_ratio,
        inter_event_gaps_seconds = gaps,
        mean_gap_seconds         = mean_gap,
        max_gap_seconds          = max(gaps) if gaps else None,
        median_gap_seconds       = _safe_median(gaps),
        gap_stddev_seconds       = _safe_stddev(gaps, mean_gap),
        total_keystrokes         = total_keystrokes,
        total_lines_added        = total_lines_added,
        total_lines_deleted      = total_lines_del,
        file_types_seen          = sorted(file_types),
        process_names_seen       = sorted(procs),
        has_session_bookends     = has_start and has_end,
        file_event_count         = file_event_count,
        window_focus_count       = window_focus_count,
        process_start_count      = process_start_count,
        process_end_count        = process_end_count,
        workflow_transition_count= workflow_transition_count,
        interaction_event_count  = interaction_event_count,
        automation_indicator_count = automation_indicator_count,
        periodic_write_interval_seconds = cadence,
        data_quality_score       = round(max(0.0, quality), 3),
        data_quality_warnings    = warnings,
        synthetic                = any(ev.synthetic for ev in events),
    )


def feature_vector(features: SessionFeatures) -> tuple[float, ...]:
    """Return the versioned, deterministic numeric vector used by ML inference."""
    return (
        float(features.event_count),
        float(features.duration_seconds or 0.0),
        float(features.events_per_minute or 0.0),
        float(features.unique_event_types),
        float(features.type_diversity_ratio),
        float(features.mean_gap_seconds or 0.0),
        float(features.median_gap_seconds or 0.0),
        float(features.gap_stddev_seconds or 0.0),
        float(features.total_keystrokes),
        float(features.total_lines_added + features.total_lines_deleted),
        float(features.file_event_count),
        float(features.window_focus_count),
        float(features.process_start_count),
        float(features.process_end_count),
        float(features.workflow_transition_count),
        float(features.interaction_event_count),
        float(features.automation_indicator_count),
        float(features.data_quality_score),
        float(features.has_session_bookends),
    )
