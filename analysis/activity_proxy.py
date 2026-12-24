"""Experimental edit-timing model, separate from the three-class PoE report."""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from collector.schema import EventType
from collector.storage import JSONLStorage

MODEL = Path(__file__).with_name("training") / "abb_activity.json"
FEATURES = ["log_edit_seconds", "log_median_gap", "log_gap_std",
            "gap_coefficient_of_variation", "relative_median_gap"]


def timing(seconds):
    times = [0, *sorted(set(seconds)), 600]
    gaps = [b - a for a, b in zip(times, times[1:])]
    return len(times) - 2, statistics.median(gaps), statistics.pstdev(gaps)


def inputs(count, median, std):
    mean = 600 / (count + 1)
    return [math.log1p(count), math.log1p(median), math.log1p(std), std / mean, median / mean]


def probability(model, values):
    if model["features"] != FEATURES:
        raise ValueError("Unknown activity model features")
    score = model["bias"] + sum(
        w * (v - m) / s for w, v, m, s in zip(
            model["weights"], values, model["mean"], model["scale"], strict=True
        )
    )
    return 1 / (1 + math.exp(-max(-700, min(700, score))))


def assess(events, model):
    """Use only complete ten-minute intervals and distinct file-change seconds."""
    if any(e.synthetic for e in events) or len({e.session_id for e in events}) != 1:
        return None
    starts = [e for e in events if e.event_type == EventType.SESSION_START]
    ends = [e for e in events if e.event_type == EventType.SESSION_END]
    if len(starts) != 1 or len(ends) != 1:
        return None
    start = datetime.fromisoformat(starts[0].timestamp)
    duration = (datetime.fromisoformat(ends[0].timestamp) - start).total_seconds()
    complete = int(duration // 600)
    bins = defaultdict(set)
    for event in events:
        if event.event_type in (EventType.FILE_CREATED, EventType.FILE_MODIFIED):
            elapsed = (datetime.fromisoformat(event.timestamp) - start).total_seconds()
            if 0 <= elapsed < complete * 600:
                index, second = divmod(int(elapsed), 600)
                bins[index].add(second)
    if not bins:
        return None
    scores = [probability(model, inputs(*timing(seconds))) for seconds in bins.values()]
    return {
        "model_version": model["model_version"],
        "complete_windows": complete,
        "windows_with_file_changes": len(scores),
        "windows_without_file_changes": complete - len(scores),
        "estimated_sustained_windows": sum(p >= model["threshold"] for p in scores),
        "limitations": model["limitations"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    result = assess(JSONLStorage().read_all(args.session.expanduser()),
                    json.loads(MODEL.read_text(encoding="utf-8")))
    print(json.dumps(result, indent=2) if result else "Inconclusive: no eligible windows.")
