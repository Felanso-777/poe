"""Generate deterministic test fixtures. Scenario labels exercise all three
classifier outputs. The application must abstain on every synthetic session.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import random
from uuid import UUID

from analysis.ml import LABELS
from collector.schema import PoEEvent
from collector.storage import JSONLStorage


def generate(directory: Path, per_class=40):
    sessions = directory / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    labels = ["session_id,label"]
    for label in LABELS:
        for _ in range(per_class):
            sid = str(UUID(int=rng.getrandbits(128), version=4))
            labels.append(f"{sid},{label}")
            at = datetime(2026, 1, 1, tzinfo=timezone.utc)
            events = []
            repetitive = label == "possible_automation"
            count = rng.randint(1, 7) if label == "inconclusive" else rng.randint(12, 90)
            gap = rng.uniform(.2, 2)
            for i in range(count + 2):
                if i == 0:
                    kind = "SESSION_START"
                elif i == count + 1:
                    kind = "SESSION_END"
                elif repetitive:
                    kind = "PROCESS_START" if i == 1 else "FILE_MODIFIED"
                else:
                    kind = rng.choice(["FILE_MODIFIED", "KEYSTROKE_COUNT", "WINDOW_FOCUS"])
                meta = {"PROCESS_START": {"process_name": "robot"},
                        "KEYSTROKE_COUNT": {"count": rng.randint(1, 30)},
                        "WINDOW_FOCUS": {"app_name": "editor"}}.get(kind, {})
                events.append(PoEEvent(kind, sid, meta, timestamp=at.isoformat(),
                                       event_id=str(UUID(int=rng.getrandbits(128), version=4)),
                                       synthetic=True))
                at += timedelta(seconds=gap if repetitive else rng.uniform(1, 25))
            path = sessions / f"{sid}.jsonl"
            if path.exists():
                if JSONLStorage().read_all(path) != events:
                    raise ValueError("Refusing to overwrite changed demo session")
            else:
                JSONLStorage().append_batch(events, path)
    (directory / "labels.csv").write_text("\n".join(labels) + "\n", encoding="utf-8")


if __name__ == "__main__":
    generate(Path(__file__).parent / "demo")
