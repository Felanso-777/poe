"""Replay verified, locally queued tracker reports on explicit request."""
import hashlib
import json
from pathlib import Path
from uuid import UUID

from blockchain.chain import ChainError


def pending(folder):
    """Use append-only receipts so concurrent tracker writes cannot be lost."""
    queue = folder / "pending-submissions.jsonl"
    receipts = folder / "retry-receipts.jsonl"
    if not queue.is_file():
        return []
    resolved = set()
    result = []
    for path in (receipts, queue):
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    item = json.loads(line)
                    key = (str(UUID(item["session_id"])), item["report_hash"])
                    if key not in resolved:
                        if path == queue:
                            result.append(item)
                        resolved.add(key)
                except (ValueError, KeyError, TypeError, AttributeError):
                    if path == queue:
                        result.append({})
    return result


def retry_one(folder: Path, item, client):
    sid = str(UUID(item["session_id"]))
    report = json.loads((folder / f"{sid}-report.json").read_text(encoding="utf-8"))
    saved_hash = report.pop("report_hash")
    report.pop("generated_at", None)
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    expected = "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
    root = report["merkle_root"]
    if (saved_hash != expected or saved_hash != item["report_hash"]
            or report["session_id"] != sid or root != item["merkle_root"]
            or report["lifecycle_status"] != "completed"):
        raise ValueError("Report mismatch")
    tx = None
    if not client.session_exists(sid):
        ml = report["ml"]
        receipt = client.submit_session(
            sid, root, report_hash_hex=saved_hash, model_version=report["model_version"],
            feature_version=report["feature_version"],
            heuristic_score_bps=round(report["scoring"]["score"] * 100),
            ml_classification=ml["classification"],
            ml_confidence_bps=0 if ml["confidence"] is None else round(ml["confidence"] * 10000),
            synthetic=report["collector"]["synthetic"],
        )
        tx = receipt.tx_hash
    record = client.get_session(sid)
    if record.merkle_root_hex != root or record.report_hash_hex != saved_hash[7:]:
        raise ValueError("Conflicting on-chain entry")
    with (folder / "retry-receipts.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(dict(session_id=sid, report_hash=saved_hash, tx_hash=tx)) + "\n")
    return sid


def retry_pending(folder, client, log):
    for item in pending(folder):
        try:
            sid = retry_one(folder, item, client)
            log(f"Verified on-chain • {sid}")
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            log("Kept a pending entry. Check its local report, hash and ledger record.")
        except ChainError as exc:
            log(f"Retry paused • {str(exc).splitlines()[0]}")
            break
