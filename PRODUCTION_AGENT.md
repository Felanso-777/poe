# Proof of Effort production Windows agent

Use `agent/windows_app.py` for every Windows recording. In VS Code choose
**Python: Select Interpreter** and select the project virtual environment
(in this checkout, `../venv/Scripts/python.exe` from the repository root).
Open `agent/windows_app.py` and click **Run Python File**. Blockchain Manager
launches this same module. Restart the tracker after changing its source.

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
3. Wait for **Ready to anchor sessions**, then click **Open tracker**.
   This launches the current project source. Check the model version under
   the tracker title before recording. Close any older tracker first. Keep the node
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

### Read the activity results

The tracker also runs the [ABB minute model](analysis/training/README.md)
on eligible completed sessions. The experimental IDE estimate appears in
the activity log, the local report and the dashboard after report hash
verification. It estimates navigation or debugging from write timing.
Only full minutes with writes in at least two distinct seconds qualify.
Automation flags suppress this estimate. The report hash binds the estimate
without using the contract's classification confidence field.

With no trained authorship classifier installed the tracker uses `windows-rules-1.1`.
It bypasses the hand-weighted logistic baseline. The usual rule for human-like
editing requires at least ten eligible events, at least three separated
project write bursts, valid session boundaries and sufficient data quality.
It abstains on ambiguous repeated automation tool activity. Rule thresholds
are design choices. They do not measure authorship or predict a probability.

A short recording can also show limited evidence of incremental editing.
This requires five or more writes on a single file across at least three
windows spanning at least 30 seconds. Each size change must be 1–512 bytes
with at least three distinct change magnitudes. Saves must be at least two
seconds apart, with the longest gap at least twice the shortest. The rule
excludes deletions, repeated shell activity, known automation indicators,
incomplete timelines and synthetic data. A save is not a keystroke.

The tracker automatically checks timing metadata. There is no manual or
agent mode selector. An open assistant, a pasted edit or a bulk refactor
alone cannot trigger the shell timing rule. With process monitoring off,
shell timing is unavailable. File timing checks still run.

The repeated-write rule looks for at least six short start/end pairs for the same
shell over at least 20 seconds. Pairs must last 0.1 to 3 seconds and their
starts must be at least 3 seconds apart. Normally at least 80% of project write
bursts must begin during separate cycles or within two seconds after them.
At least two matches must span ten seconds or more. The rule excludes
sessions with recorded keystrokes or focus events and respects quality and
synthetic-data checks. Verify the report on the dashboard to see the reason.

The same shell pattern also triggers review if at least two thirds of all
bursts each coincide with a separate cycle and show an increase of at least
1 KiB. These large bursts must span at least ten seconds. A new file counts
at its initial size. For an existing file the tracker needs a prior size
within 30 seconds. It takes the largest increase per burst so duplicate
notifications cannot add up to a large edit. A build can also produce this
pattern. Missing device samples never imply that nobody was typing.

For a sparse recording the model may have too few eligible edits. The tracker
uses a separate review flag for one or two bursts on a single new file.
It requires a nonempty creation within three seconds after a short shell run,
growth of at least 1 KiB in one step (including the initial creation), and
at least three groups of shell launches spanning 20 seconds or more. It
also requires one of the following patterns.

- Six or more short cycles of the same shell spanning at least ten seconds
  on each side of creation.
- A removal within one second before creation and another removal at least
  ten seconds earlier within three seconds of a shell launch.

The review flag uses the existing **Possible automation** ledger category
with zero as the unscored sentinel. The report preserves the classifier's
abstention reasons and marks `model_abstained` as true. File removals do
not earn coverage. A missing device activity sample is never evidence of
automation. These thresholds were developed using a small labeled example
set. They have no independent accuracy estimate.

This is a heuristic. System-wide polling cannot tie a process to a specific
write. Builds, background tasks and interactive terminal work can trigger a
flag, and agents that edit directly can go undetected. Never use this flag
as proof of authorship. It has no effect on the Windows coverage score.

Starting with baseline 1.2, the default Windows score measures project write
coverage. Each ten-second window, including a partial last window, counts
once if a project write burst begins in it. Writes within one second of the
start of a burst are grouped. The score is the percentage of windows covered.
Short sessions can have high coverage and still have insufficient evidence
for classification. This metric does not measure productivity or worked time.
Reading and planning leave no file writes. Autosave and builds can write files.

The session report includes the counts behind the measured percentages.
Rule-only reports contain an empty probability map, null confidence and an
explanation. The ledger requires an integer and uses zero for unavailable
confidence. The dashboard hides historical hand-weighted percentages.
A compatible trained model can still provide separate model scores.
The shared research and evaluation code retains the original baseline for
comparisons outside Windows tracking.

Version 1.1 often gave Windows recordings 65/100 because its other 35 points
required typing and line counts. Older on-chain scores remain unchanged.

### Privacy and optional device activity

New Windows event logs use recording-local file IDs, language, file size and
event time. The file ID mapping stays in memory. The consent configuration
stores selected folders locally. The tracker skips common repository caches
and lock files. Shell monitoring uses system-wide process snapshots and
only records matching shell and automation tool names without arguments.

**Device activity across apps** defaults to off for each recording. When
enabled, the tracker asks Windows every ten seconds whether any input
occurred in the preceding ten seconds. Only the number of successful
samples and the number with activity are saved in the session end event.
Partial or failed samples are excluded. A session with no samples has no
device percentage. No key values, click coordinates, screenshots, clipboard
data, window titles or input timestamps are saved.

The report shows the percentage of samples with device input alongside
project write coverage, changed file count and model output. Reading,
background automation and activity in unrelated apps can affect these
signals differently. Device input never changes project scores or the
classification. Verify the matching local report to see the totals on
the dashboard. Only the report commitment and the existing session
summary fields are anchored.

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
