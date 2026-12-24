import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "vite";
import { formatOutcome } from "../src/utils/format.js";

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
  assert.equal(formatOutcome("inconclusive", .9884), "inconclusive");
  assert.equal(formatOutcome("possible_automation", 0), "possible_automation (periodic writes)");
  assert.equal(formatOutcome("likely_human_driven_activity", .9995), "likely_human_driven_activity (99.95%)");
});
