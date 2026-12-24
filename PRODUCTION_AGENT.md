# Proof of Effort production Windows agent

The production agent is the consent-first desktop application in
`agent/windows_app.py`. It is separate from `MockCollector` and the legacy
`poe-data-collector/app.py`.

## Install dependencies

From the repository root:

```powershell
python -m pip install -r requirements.txt
```

## Run from source

### Start the local ledger and dashboard

Install Node dependencies once with `npm ci` in both `blockchain` and
`frontend`. Configure the root `.env` for a local Hardhat test account
authorized on AuditLedger. Keep the signing key out of the frontend.

1. Double-click **Blockchain Manager.pyw** in the project root or run
   `python scripts/blockchain_manager_gui.py`.
2. Select **Start stack**. The manager starts or reuses Hardhat on
   127.0.0.1 port 8545, verifies or deploys AuditLedger, syncs local settings
   and starts Vite on port 5173. **Open dashboard** opens the site.
3. Wait for **Ready to anchor sessions** before recording. Keep the node
   running through the end of recording. Stopping just the dashboard leaves
   the node running.
4. If the tracker reports **PENDING**, restore the stack and select
   **Retry pending**. Confirm the local contract address. The manager checks
   saved reports against their queued hashes and verifies the on-chain
   record before writing a local receipt. Mismatches remain pending.

The manager reads the default tracker queue at
`~/.poe/sessions/pending-submissions.jsonl` and records successful retries in
`retry-receipts.jsonl` alongside it. It preserves the original queue and reports.
Hardhat's local ledger lives in memory. Stopping Hardhat erases its history,
including records already marked as submitted. Local receipts describe past
submissions and do not restore that history. Keep the node running throughout
a demo. **Stop all** only stops processes started by this manager.

### Run the tracker

Windows 10/11 is required for the production collector:

```powershell
python -m agent.windows_app
```

The application requires at least one folder selected through its folder
picker. Monitoring does not start until the user grants consent. The agent
stores normalized JSONL events under `~/.poe/sessions` by default.

Collected data is limited to:

- file create, modify, delete, and rename metadata inside selected folders
- relative file name, extension, language, and file size
- process names without arguments

It does not store file contents, passwords, secrets, process arguments, raw
keyboard contents, clipboard data, or window text.

## Build an executable

Compile AuditLedger first so the contract definition is available to the
packager. From the project root on Windows, run

```powershell
Push-Location blockchain
npx hardhat compile
Pop-Location
Push-Location agent
python -m PyInstaller --clean --noconfirm production-agent.spec
Pop-Location
```

The executable is written to `agent\dist\ProofOfEffortMonitor.exe`.
In this location it uses the project root `.env`. A standalone copy looks for
`.env` beside the executable. The executable never includes signing keys.

Or use the helper script:

```powershell
.\agent\build_windows.ps1 -InstallDependencies
```

The blockchain is optional for local operation. If configuration or RPC
connectivity is unavailable, the report remains local and the result is added
to `pending-submissions.jsonl`; the UI reports the pending state explicitly.

## End-to-end flow

```text
Folder consent
  -> WindowsCollector
  -> authorized file/process events
  -> append-only JSONL
  -> heuristic + ML analysis
  -> deterministic report/hash/Merkle root
  -> blockchain anchoring or explicit pending queue
  -> frontend verification
```

The ML result is behavioral prediction only. A blockchain match proves
cryptographic integrity of the registered artifact, not human identity or
authorship.
