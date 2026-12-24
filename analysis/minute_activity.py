"""Standard-library inference for the public ABB one-minute timing experiment."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from collector.project_metadata import ignore_path
from collector.schema import EventType

MODEL = Path(__file__).with_name("training") / "minute_activity.json"
VERSION = "abb-minute-1.0"
FEATURES = ["log_seconds", "span", "occupied_ten_second_bins", "largest_gap",
            "adjacent_fraction", "edge_gap", "gap_rms"]


def inputs(seconds):
    times = sorted(set(seconds))
    count = len(times)
    if count < 2 or times[0] < 0 or times[-1] >= 60:
        raise ValueError("Expected at least two distinct seconds in one minute")
    gaps = [b - a for a, b in zip(times, times[1:])]
    return [math.log(count), times[-1] - times[0], len({t // 10 for t in times}),
            max(gaps), gaps.count(1) / len(gaps), max(times[0], 59 - times[-1]),
            math.sqrt(sum(g * g for g in gaps) / len(gaps))]


def probability(model, x):
    z = model["intercept"] + sum(w * v for w, v in zip(model["coefficients"], x, strict=True))
    value = z * model["calibration_slope"] + model["calibration_intercept"]
    if not math.isfinite(value):
        raise ValueError("Invalid model output")
    return 1 / (1 + math.exp(-max(-700, min(700, value))))


def estimate(events, path=MODEL):
    """Score complete trailing minutes using only the authorized project write stream."""
    if not events or any(e.synthetic for e in events) or len({e.session_id for e in events}) != 1:
        return None
    starts = [e.timestamp for e in events if e.event_type == EventType.SESSION_START]
    ends = [e.timestamp for e in events if e.event_type == EventType.SESSION_END]
    if len(starts) != 1 or len(ends) != 1:
        return None
    try:
        start, end = datetime.fromisoformat(starts[0]), datetime.fromisoformat(ends[0])
        duration = (end - start).total_seconds()
        complete = int(duration // 60)
        if complete < 1:
            return None
        bins = defaultdict(set)
        for e in events:
            if e.event_type not in (EventType.FILE_CREATED, EventType.FILE_MODIFIED):
                continue
            if ignore_path(e.metadata.get("relative_path") or e.metadata.get("file_name") or ""):
                continue
            if e.event_type == EventType.FILE_CREATED and e.metadata.get("file_size_bytes") == 0:
                continue
            remaining = (end - datetime.fromisoformat(e.timestamp)).total_seconds()
            if 0 < remaining <= 60 * complete:
                index, backwards = divmod(math.ceil(remaining) - 1, 60)
                bins[index].add(59 - backwards)
        eligible = [times for times in bins.values() if len(times) >= 2]
        if not eligible:
            return None
        model = json.loads(path.read_text(encoding="utf8"))
        if model["model_version"] != VERSION or model["features"] != FEATURES:
            return None
        estimates = [probability(model, inputs(times)) for times in eligible]
    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
        return None
    return {
        "model_version": VERSION,
        "target": "Navigation or debugging in at least three ten-second intervals per minute",
        "mean_probability": round(sum(estimates) / len(estimates), 6),
        "eligible_minutes": len(estimates),
        "complete_minutes": complete,
        "limitations": "Calibrated on ABB IDE edit commands. File saves are a proxy. "
                       "This cannot identify human or agent authorship or measure worked time.",
    }
