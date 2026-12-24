"""Production session orchestration using the shared PoE pipeline."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable, Optional

from analysis import build_report
from blockchain.chain import AuditLedgerClient, ChainError
from collector import (
    EventBatcher,
    JSONLStorage,
    SessionManager,
    SessionStatus,
    WindowsCollector,
    merkle_root,
)

from .config import AgentConfig
from .device_activity import DeviceActivity

logger = logging.getLogger(__name__)


class ProductionSessionRunner:
    """Start, stop, analyze, and optionally anchor a real Windows session."""

    def __init__(
        self,
        config: AgentConfig,
        *,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        config.validate()
        self.config = config
        self._on_status = on_status or (lambda message: logger.info(message))
        self.manager = SessionManager(config.output_dir)
        self.session_id: Optional[str] = None
        self.session = None
        self.collector: Optional[WindowsCollector] = None
        self._batcher: Optional[EventBatcher] = None
        self._started = False
        self._device: Optional[DeviceActivity] = None

    def start(self) -> str:
        if self._started:
            raise RuntimeError("A production session is already running.")
        self.session_id = self.manager.create_session(
            synthetic=False,
            collector_name="WindowsCollector",
        )
        self.session = self.manager.start_session(self.session_id)
        self._batcher = EventBatcher(
            max_size=50,
            max_age_seconds=5.0,
            on_flush=lambda batch: self.manager._storage.append_batch(
                batch, self.session.storage_path
            ),
        )
        self.collector = WindowsCollector(
            self.session_id,
            self._batcher,
            self.config.authorized_folders,
            include_processes=self.config.include_processes,
        )
        self.collector.start()
        if self.config.include_device_activity is True:
            self._device = DeviceActivity()
            self._device.start()
        self._started = True
        self._on_status(f"Monitoring started: {self.session_id}")
        return self.session_id

    def stop(self) -> dict:
        if not self._started or self.session is None or self.collector is None:
            raise RuntimeError("No production session is running.")
        # stop() force-flushes through the same storage callback as full batches.
        totals = self._device.stop() if self._device else None
        self._device = None
        self.collector.stop()
        self.manager.stop_session(self.session.session_id, device_activity=totals)
        events = JSONLStorage().read_all(self.session.storage_path)
        root = merkle_root(events)
        report = build_report(
            events,
            merkle_root=root,
            collector=self.collector.metadata,
            lifecycle_status=self.session.status.value,
        )
        report_path = report.save(
            Path(self.config.output_dir).expanduser()
            / f"{self.session.session_id}-report.json"
        )
        result = {
            "session_id": self.session.session_id,
            "event_count": len(events),
            "merkle_root": root,
            "report_hash": report.report_hash,
            "report_path": str(report_path),
            "blockchain_status": "NOT_ATTEMPTED",
            "collector_errors": list(self.collector.errors),
        }
        try:
            client = AuditLedgerClient.from_env()
            receipt = client.submit_session(
                self.session.session_id,
                root,
                report_hash_hex=report.report_hash,
                model_version=report.model_version,
                feature_version=report.feature_version,
                heuristic_score_bps=int(round(report.scoring.score * 100)),
                ml_classification=report.ml.classification,
                ml_confidence_bps=int(round(report.ml.confidence * 10000)),
                synthetic=report.collector.synthetic,
            )
            result.update(
                blockchain_status="ANCHORED",
                tx_hash=receipt.tx_hash,
                block_number=receipt.block_number,
            )
        except ChainError as exc:
            result.update(blockchain_status="PENDING", blockchain_error=str(exc))
            self._save_pending(result)
            self._on_status(f"Session saved locally; blockchain submission pending: {exc}")
        self._started = False
        result["coverage"] = report.scoring.score
        result["ide_activity"] = report.ide_activity
        if report.ide_activity:
            estimate = report.ide_activity
            self._on_status(
                f"Experimental IDE activity estimate {estimate['mean_probability']:.2%} "
                f"across {estimate['eligible_minutes']}/{estimate['complete_minutes']} complete minutes. "
                "Estimates navigation/debugging from write timing. Calibrated only on ABB IDE logs."
            )
        elif report.ml.classification == "possible_automation":
            self._on_status("IDE activity estimate withheld for a possible automation pattern.")
        else:
            self._on_status("No IDE estimate. Requires the model and a complete minute with writes in two separate seconds.")
        result["device_activity_percent"] = report.features.device_activity_percent
        if totals is not None:
            active, total = totals
            self._on_status(
                f"Device input in {active}/{total} sampled intervals ({report.features.device_activity_percent:g}%). "
                "This includes other apps and does not change project coverage."
                if report.features.device_activity_percent is not None else
                "Device activity unavailable. No complete ten-second samples."
            )
        result["outcome"] = {
            "likely_human_driven_activity": "Likely human-driven",
            "possible_automation": "Possible automation",
            "inconclusive": "Inconclusive",
        }[report.ml.classification]
        result["model_version"] = report.ml.model_version
        result["model_scores"] = dict(report.ml.probabilities)
        decision = report.ml.explanation["decision"]
        if decision == "model":
            result["outcome"] += f" ({report.ml.confidence:.2%} model confidence)"
        elif decision in ("separated_project_writes", "incremental_file_edits"):
            result["outcome"] = "Human-like editing pattern (rule)"
            if decision == "incremental_file_edits":
                evidence = report.ml.explanation["evidence"]
                self._on_status(
                    f"Limited evidence. {evidence['size_changes']} gradual size changes on one file "
                    f"over {evidence['span_seconds']:g} seconds. Typing is unknown."
                )
        elif report.ml.inconclusive:
            self._on_status("No reliable prediction. " + " ".join(report.warnings))
        else:
            result["outcome"] += " (timing rule)"
        if report.ml.probabilities and not report.ml.inconclusive and not report.ml.explanation.get("model_abstained"):
            scores = report.ml.probabilities
            self._on_status(
                f"Model scores before timing checks · Human-driven {scores['likely_human_driven_activity']:.2%}"
                f" · Automation {scores['possible_automation']:.2%} · Inconclusive {scores['inconclusive']:.2%}. "
                "These scores are uncalibrated."
            )
        self._on_status(
            f"{result['outcome']} · {report.features.project_write_count} project writes, "
            f"{report.features.project_files_changed} files, {report.features.project_write_bursts} bursts, "
            f"{report.features.project_write_windows}/{report.features.observation_windows} windows "
            f"({report.scoring.score:g}% write coverage)."
        )
        if decision == "shell_file_creation":
            evidence = report.ml.explanation["evidence"]
            self._on_status(
                f"New file after shell activity, {evidence['largest_growth_bytes']} bytes of growth. "
                "Timing flag only. The model had too few edits for a confidence score. "
                "Build tools and templates can also cause this."
            )
        if decision == "periodic_file_writes":
            self._on_status("Regular writes to one file triggered the flag. Autosave can cause this pattern.")
        if decision == "shell_linked_growth":
            evidence = report.ml.explanation["evidence"]
            self._on_status(
                f"{evidence['large_bursts']} separate growth bursts near short shell runs. "
                f"Largest observed increase {evidence['largest_growth_bytes']} bytes. "
                "Builds and generators can also cause this pattern."
            )
        if decision == "shell_write_pattern":
            self._on_status(
                f"{report.features.short_shell_cycles} short shell cycles coincided with "
                f"{report.features.shell_linked_write_bursts} write bursts. "
                "Builds or background jobs can also cause this pattern."
            )
        return result

    def abort(self) -> None:
        if not self._started or self.session is None or self.collector is None:
            return
        if self._device:
            self._device.stop()
            self._device = None
        self.collector.stop()
        self.manager.finish_session(
            self.session.session_id,
            status=SessionStatus.ABORTED,
        )
        self._started = False
        self._on_status("Monitoring aborted; partial data was retained locally.")

    def _save_pending(self, result: dict) -> None:
        output = Path(self.config.output_dir).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        queue = output / "pending-submissions.jsonl"
        with queue.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result, sort_keys=True) + "\n")
