import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "vite";
import { describeTiming, formatOutcome, reportBreakdown, sessionScore } from "../src/utils/format.js";

test("history uses the same normalized record as details", async () => {
  const vite = await createServer({
    configFile: false,
    server: { middlewareMode: true, hmr: false },
    optimizeDeps: { noDiscovery: true },
  });
  try {
    const { BlockchainService } = await vite.ssrLoadModule("/src/context/BlockchainService.js");
    const service = new BlockchainService();
    service.demo = false;
    const id = service.sessionIdBytes32("history-test");
    const root = "0x" + "ab".repeat(32);
    const args = { sessionId: id, merkleRoot: root, timestamp: 1n, submitter: "test" };
    service.contract = {
      filters: { SessionRecorded: () => ({}) },
      queryFilter: async () => [{ args, transactionHash: "test" }],
      verifyMerkleRoot: async (key, hash) => key === id && hash === root,
    };
    for (const [classification, bps, score] of [
      ["likely_human_driven_activity", 9995n, 5000n],
      ["possible_automation", 0n, 5000n],
      ["inconclusive", 0n, 1500n],
    ]) {
      service.contract.getSession = async () => ({
        ...args, mlClassification: classification, mlConfidenceBps: bps, heuristicScoreBps: score,
      });
      const [card] = await service.fetchAllSessions();
      assert.equal(card.classification, classification);
      assert.equal(card.confidence, Number(bps) / 10000);
      assert.equal(card.score, Number(score) / 100);
      assert.equal(card.verified, true);
    }
  } finally {
    await vite.close();
  }
});

test("hide stale abstention confidence and identify unscored timing decisions", () => {
  assert.equal(formatOutcome("inconclusive", .9884), "Inconclusive · insufficient evidence");
  assert.equal(formatOutcome("possible_automation", 0), "Possible automation (timing pattern)");
  assert.match(describeTiming("shell_write_pattern"), /background jobs/);
  assert.match(describeTiming("periodic_file_writes"), /Autosave/);
  assert.equal(describeTiming("model"), null);
  assert.match(formatOutcome("likely_human_driven_activity", .9995), /99.95% model confidence/);
  assert.equal(formatOutcome("possible_automation", .7423), "Possible automation · 74.23% model confidence");
  for (const version of ["logistic-baseline-1.1", "logistic-baseline-1.2", "logistic-baseline-1.3"]) {
    assert.doesNotMatch(formatOutcome("likely_human_driven_activity", 1, version), /%/);
  }
});

test("keep legacy points separate from Windows write coverage", () => {
  assert.equal(sessionScore("logistic-baseline-1.1", 65).value, "65 / 100");
  assert.equal(sessionScore("logistic-baseline-1.3", 66.67).value, "66.67%");
  assert.equal(sessionScore("logistic-baseline-1.3", 0).value, "0%");
  assert.equal(sessionScore("logistic-baseline-1.4", 18.18).value, "18.18%");
  assert.equal(sessionScore("windows-rules-1.0", 8.33).value, "8.33%");
  assert.doesNotMatch(formatOutcome("likely_human_driven_activity", 0, "windows-rules-1.0"), /%/);
});

test("ABB estimates stay distinct from classification confidence", () => {
  const ide_activity = { model_version: "abb-minute-1.0", mean_probability: .4321,
    eligible_minutes: 1, complete_minutes: 3 };
  const detail = reportBreakdown({ide_activity, model_version: "windows-rules-1.0"});
  assert.match(detail.ide, /43.21%/);
  assert.equal(detail.scores, null);
  assert.equal(reportBreakdown({}).ide, null);
  assert.equal(reportBreakdown({ide_activity: {...ide_activity, mean_probability: 2}}).ide, null);
});

test("show the reason for size-based decisions without assigning a probability", () => {
  assert.match(describeTiming("shell_linked_growth"), /large file increases/);
  assert.match(describeTiming("incremental_file_edits"), /Limited evidence/);
  assert.equal(sessionScore("windows-rules-1.1", 17.65).value, "17.65%");
  assert.doesNotMatch(formatOutcome("possible_automation", 0, "windows-rules-1.1"), /%/);
});

test("read all class scores directly and suppress unreliable or missing values", () => {
  const ml = { classification: "possible_automation", probabilities: {
    likely_human_driven_activity: .612, possible_automation: .302, inconclusive: .086,
  }, explanation: { decision: "shell_write_pattern" } };
  const features = { project_write_count: 4, project_write_bursts: 2,
    project_write_windows: 2, observation_windows: 10 };
  const detail = reportBreakdown({ml, features});
  assert.deepEqual(detail.scores, ["61.20%", "30.20%", "8.60%"]);
  assert.match(detail.activity, /2 of 10/);
  assert.equal(detail.device, null);
  assert.match(reportBreakdown({features: {device_active_windows: 2, device_sampled_windows: 5}}).device, /40.00%/);
  assert.match(reportBreakdown({features: {device_active_windows: 0, device_sampled_windows: 5}}).device, /0.00%/);
  assert.equal(reportBreakdown({features: {device_active_windows: 0, device_sampled_windows: 0}}).device, null);
  assert.match(detail.reason, /shell/);
  assert.equal(reportBreakdown({ml: {...ml, inconclusive: true}}).scores, null);
  assert.equal(reportBreakdown({ml, model_version: "logistic-baseline-1.4"}).scores, null);
  const sparse = reportBreakdown({ml: {...ml, explanation: {
    decision: "shell_file_creation", model_abstained: true,
  }}});
  assert.equal(sparse.scores, null);
  assert.match(sparse.reason, /too few edits/);
  assert.equal(reportBreakdown({ml: {confidence: .8}}).scores, null);
});
