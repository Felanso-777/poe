"""Local-only Hardhat and Vite lifecycle. No UI or Tk operations in workers."""
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dotenv import dotenv_values

from blockchain.chain import AuditLedgerClient

ROOT = Path(__file__).resolve().parents[1]
CHAIN = ROOT / "blockchain"
WEB = ROOT / "frontend"
ENV = ROOT / ".env"
WEB_ENV = WEB / ".env"
ARTIFACT = CHAIN / "artifacts/contracts/AuditLedger.sol/AuditLedger.json"
RPC = "http://127.0.0.1:8545"
URL = "http://127.0.0.1:5173"
HARDHAT = "node_modules/hardhat/internal/cli/bootstrap.js"
VITE = "node_modules/vite/bin/vite.js"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def rpc(method, params=()):
    body = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)).encode()
    req = Request(RPC, body, {"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=2) as response:
            return json.load(response)["result"]
    except (HTTPError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("Port 8545 is not serving a compatible Hardhat node.") from exc


def node_id():
    meta = rpc("hardhat_metadata")
    if meta.get("chainId") != 31337 or meta.get("forkedNetwork"):
        raise RuntimeError("Expected a local, unforked Hardhat chain 31337.")
    return meta["instanceId"]


def frontend_online():
    try:
        with urlopen(URL, timeout=8) as response:
            return b"Proof of Effort" in response.read(16384)
    except OSError:
        return False


def update_env(path, changes):
    """Replace only managed values. Keep comments, unrelated settings and credentials."""
    old = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    lines = old.splitlines()
    remaining = changes.copy()
    for i, line in enumerate(lines):
        key = line.partition("=")[0].strip().removeprefix("export ").strip()
        if key in changes:
            lines[i] = f"{key}={changes[key]}"
            remaining.pop(key, None)
    lines.extend(f"{k}={v}" for k, v in remaining.items())
    new = "\n".join(lines) + "\n"
    if new == old:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w",
                                     encoding="utf-8", prefix=".env.", suffix=".local") as f:
        temp = Path(f.name)
        f.write(new)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def contract_code(address):
    if not re.fullmatch(r"0x[a-fA-F0-9]{40}", address or ""):
        return False
    code = rpc("eth_getCode", [address, "latest"])
    if code == "0x":
        return False
    if not ARTIFACT.exists():
        raise RuntimeError("Compile AuditLedger in blockchain/ with npx hardhat compile.")
    if code.lower() != json.loads(ARTIFACT.read_text(encoding="utf-8"))["deployedBytecode"].lower():
        raise RuntimeError("Contract differs from the compiled AuditLedger. Check the address and build.")
    return True


def ready_client():
    settings = dotenv_values(ENV)
    if settings.get("POE_RPC_URL") != RPC or settings.get("POE_CHAIN_ID") != "31337":
        raise RuntimeError("Use Start stack to sync the local network settings.")
    if not contract_code(settings.get("POE_CONTRACT_ADDRESS")):
        raise RuntimeError("No ledger deployed. Use Start stack.")
    client = AuditLedgerClient.from_env()
    client.check_submitter()
    return client


def wait_until(probe, proc, service, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{service} exited. Check its port and run npm ci in the service folder.")
        try:
            if probe():
                return
        except OSError:
            pass
        time.sleep(.25)
    raise RuntimeError(f"{service} did not become ready in {timeout}s.")


class LocalStack:
    def __init__(self, log):
        self.log = log
        self.processes = {}

    def start(self, name, cwd, args):
        if not (cwd / args[0]).is_file():
            raise RuntimeError(f"Missing dependencies. Run npm ci in {cwd.name}.")
        if self.owns(name):
            raise RuntimeError(f"{name} is still starting or unresponsive. Stop it and retry.")
        # Direct Node children avoid orphaned npm/cmd wrappers. Hardhat stdout
        # contains test keys, so it must never be forwarded to the activity log.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("POE_", "VITE_POE_", "VITE_DEMO_MODE"))}
        env["BROWSER"] = "none"
        proc = subprocess.Popen(["node", *args], cwd=cwd, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=FLAGS)
        self.processes[name] = proc
        return proc

    def owns(self, name):
        proc = self.processes.get(name)
        return proc is not None and proc.poll() is None

    def stop(self, name):
        if self.owns(name):
            proc = self.processes[name]
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            self.log(f"Stopped {name}.")

    def stop_all(self):
        self.stop("Dashboard")
        self.stop("Hardhat")

    def ensure_node(self):
        try:
            node_id()
        except OSError:
            self.log("Starting Hardhat on loopback…")
            proc = self.start("Hardhat", CHAIN, [HARDHAT, "node", "--hostname", "127.0.0.1"])
            wait_until(node_id, proc, "Hardhat", timeout=90)
        self.log("Hardhat is responding on chain 31337.")

    def ensure_ledger(self):
        self.ensure_node()
        settings = dotenv_values(ENV)
        if settings.get("POE_CHAIN_ID") not in (None, "", "31337") or settings.get("POE_RPC_URL") not in (
            None, "", RPC, "http://localhost:8545"
        ):
            raise RuntimeError("The root .env targets another network. Local setup left it unchanged.")
        address = settings.get("POE_CONTRACT_ADDRESS")
        if not contract_code(address):
            self.log("Deploying AuditLedger to the local node…")
            result = subprocess.run(
                ["node", HARDHAT, "run", "scripts/deploy.js", "--network", "localhost"],
                cwd=CHAIN, capture_output=True, encoding="utf-8", errors="replace",
                timeout=120, creationflags=FLAGS,
            )
            match = re.search(r"deployed at:\s*(0x[a-fA-F0-9]{40})", result.stdout)
            if result.returncode or not match or not contract_code(match[1]):
                reason = re.search(r"HH\d+", result.stderr)
                raise RuntimeError("Deployment failed. Check Hardhat compilation in blockchain/."
                                   + (f" ({reason[0]})" if reason else ""))
            address = match[1]
        else:
            self.log("Reusing the verified ledger and its existing records.")
        config = {"POE_CHAIN_ID": "31337", "POE_RPC_URL": RPC, "POE_CONTRACT_ADDRESS": address}
        update_env(ENV, config)
        update_env(WEB_ENV, {**{"VITE_" + k: v for k, v in config.items()}, "VITE_DEMO_MODE": "false"})
        ready_client()
        self.log(f"Verified contract, signer permissions and funds • {address}")

    def start_all(self):
        self.ensure_ledger()
        if not frontend_online():
            self.log("Starting the dashboard…")
            proc = self.start("Dashboard", WEB, [VITE, "--host", "127.0.0.1", "--port", "5173", "--strictPort"])
            wait_until(frontend_online, proc, "Dashboard", timeout=90)
        self.log(f"Dashboard available at {URL}")

    def status(self):
        state = dict(node="Offline", ledger="Waiting for node", web="Offline", ready=False,
                     dashboard=False, address="", instance="")
        try:
            state["instance"] = node_id()
            state["node"] = "Connected"
            state["address"] = dotenv_values(ENV).get("POE_CONTRACT_ADDRESS") or ""
            ready_client()
            state.update(ready=True, ledger="Ready")
        except OSError:
            pass
        except RuntimeError as exc:
            state["ledger"] = str(exc).splitlines()[0]
        state["dashboard"] = frontend_online()
        if state["dashboard"]:
            state["web"] = "Online"
        return state
