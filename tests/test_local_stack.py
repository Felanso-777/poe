import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from analysis import build_report
from blockchain.chain import RPCError
from collector import merkle_root
from collector.schema import PoEEvent
from scripts import local_stack as local
from scripts.pending_sessions import pending, retry_pending


def test_dashboard_stop_is_scoped():
    stack = local.LocalStack(Mock())
    dashboard = Mock()
    dashboard.poll.return_value = None
    node = Mock()
    stack.processes.update(Dashboard=dashboard, Hardhat=node)
    stack.stop("Dashboard")
    dashboard.terminate.assert_called_once()
    node.terminate.assert_not_called()
    node.kill.assert_not_called()


def test_readiness_waits_for_rpc(monkeypatch):
    probe = Mock(side_effect=[OSError(), False, "node-id"])
    proc = Mock()
    proc.poll.return_value = None
    monkeypatch.setattr(local.time, "sleep", Mock())
    local.wait_until(probe, proc, "node")
    assert probe.call_count == 3
    proc.poll.return_value = 1
    with pytest.raises(RuntimeError, match="exited"):
        local.wait_until(probe, proc, "node")


def test_deploy_reuses_code_and_preserves_env(monkeypatch, tmp_path):
    env, web = tmp_path / "root", tmp_path / "web"
    address = "0x" + "a" * 40
    env.write_text(f"# saved\nPOE_PRIVATE_KEY=placeholder\nPOE_CONTRACT_ADDRESS={address}\n")
    web.write_text("VITE_DEMO_MODE=true\nOTHER=preserved\n")
    monkeypatch.setattr(local, "ENV", env)
    monkeypatch.setattr(local, "WEB_ENV", web)
    monkeypatch.setattr(local, "node_id", lambda: "local")
    monkeypatch.setattr(local, "contract_code", lambda a: a == address)
    deploy = Mock()
    monkeypatch.setattr(local.subprocess, "run", deploy)
    check = Mock()
    monkeypatch.setattr(local, "ready_client", check)
    stack = local.LocalStack(Mock())
    stack.ensure_ledger()
    deploy.assert_not_called()
    check.assert_called_once()
    assert "# saved\nPOE_PRIVATE_KEY=placeholder" in env.read_text()
    assert "PRIVATE_KEY" not in web.read_text()
    assert "OTHER=preserved" in web.read_text()
    assert "VITE_DEMO_MODE=false" in web.read_text()
    assert f"VITE_POE_CONTRACT_ADDRESS={address}" in web.read_text()


def test_failed_ledger_prevents_dashboard_start(monkeypatch):
    stack = local.LocalStack(Mock())
    monkeypatch.setattr(stack, "ensure_ledger", Mock(side_effect=RPCError("offline")))
    monkeypatch.setattr(stack, "start", Mock())
    with pytest.raises(RPCError):
        stack.start_all()
    stack.start.assert_not_called()


@pytest.fixture(params=[False, True])
def queued(tmp_path, request):
    from collector import CollectorMetadata
    sid = str(uuid4())
    events = [PoEEvent(kind, sid, synthetic=True) for kind in ("SESSION_START", "SESSION_END")]
    metadata = CollectorMetadata(name="WindowsCollector", synthetic=True) if request.param else None
    report = build_report(events, merkle_root=merkle_root(events), collector=metadata)
    report.save(tmp_path / f"{sid}-report.json")
    item = dict(session_id=sid, report_hash=report.report_hash, merkle_root=report.merkle_root)
    (tmp_path / "pending-submissions.jsonl").write_text(json.dumps(item) + "\n")
    client = Mock()
    client.session_exists.return_value = False
    client.submit_session.return_value.tx_hash = "test"
    client.get_session.return_value = SimpleNamespace(
        merkle_root_hex=report.merkle_root, report_hash_hex=report.report_hash[7:])
    return report, client


@pytest.mark.parametrize("existing", [False, True])
def test_retry_verifies_before_resolving(queued, tmp_path, existing):
    report, client = queued
    client.session_exists.return_value = existing
    retry_pending(tmp_path, client, Mock())
    retry_pending(tmp_path, client, Mock())
    assert pending(tmp_path) == []
    if existing:
        client.submit_session.assert_not_called()
    else:
        client.submit_session.assert_called_once()
        args = client.submit_session.call_args.kwargs
        assert args["synthetic"] and args["report_hash_hex"] == report.report_hash
        assert args["ml_classification"] == report.ml.classification
        if report.collector.name == "WindowsCollector":
            assert report.to_dict()["ml"]["confidence"] is None
            assert args["ml_confidence_bps"] == 0


def test_tamper_and_conflict_stay_pending(queued, tmp_path):
    report, client = queued
    client.session_exists.return_value = True
    client.get_session.return_value.report_hash_hex = "f" * 64
    retry_pending(tmp_path, client, Mock())
    assert len(pending(tmp_path)) == 1
    client.session_exists.return_value = False
    path = tmp_path / f"{report.session_id}-report.json"
    doc = json.loads(path.read_text())
    doc["scoring"]["score"] = 999
    path.write_text(json.dumps(doc))
    retry_pending(tmp_path, client, Mock())
    client.submit_session.assert_not_called()
    assert len(pending(tmp_path)) == 1
