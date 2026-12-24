"""Stream public ABB IDE metadata into anonymous, per-developer timing summaries."""
import csv
import hashlib
import io
import json
import random
import re
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

from analysis.activity_proxy import timing

REV = "66ec72511c4ea55f2184b058b77d220f1769d772"
REPO = "abb-iss/DeveloperInteractionLogs"
CACHE = Path(__file__).with_name("abb_cache")
EDITS = {"Edit.BreakLine", "Edit.Paste", "Edit.Delete", "Edit.InsertTab",
         "Edit.Cut", "Edit.Undo", "Edit.Redo", "Edit.DeleteBackwards"}
SIGNALS = {"View.OnChangeCaretLine", "View.OnChangeScrollInfo", "View.File",
           "Debug.StepOver", "Debug.StepInto", "Edit.GoToDefinition", "Edit.Find",
           "Edit.LineUp", "Edit.LineDown", "Debug.Start", "Debug.ToggleBreakpoint"}


def summarize(rows):
    # Evidence for the target is disjoint from the input event stream.
    bins = defaultdict(lambda: [set(), set()])
    for row in rows:
        if len(row) != 3:
            continue
        stamp, _, action = row
        if action not in EDITS and action not in SIGNALS:
            continue
        dt = datetime.fromisoformat(stamp)
        edits, minutes = bins[(dt.date(), dt.hour, dt.minute // 10)]
        if action in EDITS:
            edits.add(dt.minute % 10 * 60 + dt.second)
        else:
            minutes.add(dt.minute)
    for edits, minutes in bins.values():
        if not edits:
            continue
        yield [*timing(edits), len(minutes)]


def fetch(item):
    path = item["path"]
    dest = CACHE / (item["sha"] + ".json")
    if dest.exists():
        return
    for attempt in range(3):
        try:
            with urlopen(f"https://raw.githubusercontent.com/{REPO}/{REV}/{path}", timeout=40) as f:
                raw = f.read(item["size"] + 1)
            digest = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            if digest != item["sha"]:
                raise ValueError("Unexpected data file")
            rows = csv.reader(io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", errors="replace"))
            result = list(summarize(rows))
            dest.write_text(json.dumps(result), encoding="utf-8")
            return
        except (OSError, ValueError) as exc:
            if attempt == 2:
                raise
            print("Retrying", type(exc).__name__, flush=True)
            time.sleep(2)


def main():
    CACHE.mkdir(exist_ok=True)
    with urlopen(f"https://api.github.com/repos/{REPO}/git/trees/{REV}", timeout=30) as f:
        files = [i for i in json.load(f)["tree"]
                 if re.fullmatch(r"BlazeData_Dev_\d+\.csv", i["path"])]
    random.Random(42).shuffle(files)
    for n, item in enumerate(files, 1):
        fetch(item)
        if n % 5 == 0:
            print(f"{n}/{len(files)} developer logs aggregated", flush=True)


if __name__ == "__main__":
    main()
