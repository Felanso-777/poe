"""Cache only second-of-minute edit masks and navigation/debug activity counts."""
import csv
import hashlib
import io
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

from .fetch_abb import EDITS, SIGNALS, REPO, REV

CACHE = Path(__file__).with_name("minute_cache")


def aggregate(rows):
    minutes = {}
    for row in rows:
        if len(row) != 3:
            continue
        stamp, _, action = row
        if action not in EDITS and action not in SIGNALS:
            continue
        dt = datetime.fromisoformat(stamp)
        pair = minutes.setdefault(dt.replace(second=0, microsecond=0), [0, 0])
        if action in EDITS:
            pair[0] |= 1 << dt.second
        else:
            pair[1] |= 1 << (dt.second // 10)
    return [[mask, signals.bit_count()] for mask, signals in minutes.values() if mask]


def fetch(item):
    dest = CACHE / (item["sha"] + ".json")
    if dest.exists():
        return
    for attempt in range(4):
        try:
            with urlopen(f"https://raw.githubusercontent.com/{REPO}/{REV}/{item['path']}", timeout=60) as f:
                raw = f.read(item["size"] + 1)
            if hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != item["sha"]:
                raise ValueError("Unexpected data file")
            rows = csv.reader(io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", errors="replace"))
            tmp = dest.with_suffix(".tmp")
            tmp.write_text(json.dumps(aggregate(rows)), encoding="utf8")
            tmp.replace(dest)
            return
        except (OSError, ValueError):
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


if __name__ == "__main__":
    CACHE.mkdir(exist_ok=True)
    with urlopen(f"https://api.github.com/repos/{REPO}/git/trees/{REV}", timeout=30) as f:
        files = [i for i in json.load(f)["tree"] if re.fullmatch(r"BlazeData_Dev_\d+\.csv", i["path"])]
    if len(files) != 145:
        raise ValueError("Incomplete ABB snapshot")
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(fetch, files))
    print("Aggregated", len(files), "developer logs")
