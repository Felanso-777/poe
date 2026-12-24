import { ethers } from "ethers";
import {
  RPC_URL,
  CONTRACT_ADDRESS,
  CHAIN_ID,
  isConfigured,
} from "../config";
import { AUDIT_LEDGER_ABI } from "../abi";

function isSessionNotFoundError(error) {
  const details = [
    error?.code,
    error?.name,
    error?.shortMessage,
    error?.message,
    error?.info?.error?.message,
    error?.info?.error?.data,
  ]
    .filter(Boolean)
    .join(" ");
  return /SessionNotFound|session not found/i.test(details);
}

/**
 * BlockchainContext provides:
 *   - provider / signer (read-only; no private keys in frontend)
 *   - contract instance
 *   - connection status (connecting, connected, error, disconnected)
 *   - session helpers that mirror the Python pipeline's encoding:
 *       sessionIdBytes32(uuid)   -> ethers keccak256 of UTF-8 UUID
 *   - event listening for SessionRecorded
 */

export class BlockchainService {
  constructor() {
    this.provider = null;
    this.signer = null;
    this.contract = null;
    this.status = "disconnected"; // connecting | connected | error | disconnected
    this.error = null;
    this.network = null;
    this.account = null;
    this.listeners = [];
    this.demo = false;
  }

  async connect() {

    this.status = "connecting";
    this.error = null;

    try {
      if (!isConfigured()) {
        throw new Error(
          "Contract address not configured. Set VITE_POE_CONTRACT_ADDRESS in .env (copy from .env.example)."
        );
      }

      this.provider = new ethers.JsonRpcProvider(RPC_URL, CHAIN_ID);
      this.network = await this.provider.getNetwork();
      this.contract = new ethers.Contract(
        CONTRACT_ADDRESS,
        AUDIT_LEDGER_ABI,
        this.provider
      );
      this.signer = null;
      this.account = null;
      this.status = "connected";
      this.error = null;

      this._startEventListener();
    } catch (err) {
      this.status = "error";
      this.error = err.message || String(err);
      this.provider = null;
      this.contract = null;
      throw err;
    }
  }

  disconnect() {
    this._stopEventListener();
    this.provider = null;
    this.signer = null;
    this.contract = null;
    this.status = "disconnected";
    this.account = null;
    this.network = null;
    this.error = null;
  }

  // ---------- encoding helpers matching the Python pipeline ----------

  sessionIdBytes32(uuidString) {
    if (ethers.isHexString(uuidString, 32)) {
      return ethers.hexlify(uuidString);
    }
    return ethers.keccak256(ethers.toUtf8Bytes(uuidString));
  }

  merkleRootBytes32(root) {
    const value = root.trim();
    const normalized = value.startsWith("0x") ? value : `0x${value}`;
    if (!ethers.isHexString(normalized, 32)) {
      throw new Error(
        "Merkle root must be exactly 64 hexadecimal characters, with or without the 0x prefix."
      );
    }
    return normalized;
  }

  // ---------- read operations ----------

  async sessionExists(uuidString) {
    const bytes32 = this.sessionIdBytes32(uuidString);
    return this.contract.sessionExists(bytes32);
  }

  async getSession(uuidString) {
    const bytes32 = this.sessionIdBytes32(uuidString);
    const result = await this.contract.getSession(bytes32);
    const session =
      result.session ||
      (result.length === 1 && result[0] && typeof result[0] === "object"
        ? result[0]
        : result);
    // ethers v6 returns BigInt for uint256 and bytes32 as hex string
    return {
      sessionId: session.sessionId,
      merkleRoot: session.merkleRoot,
      timestamp: Number(session.timestamp) * 1000,
      submitter: session.submitter,
      reportHash: session.reportHash || "",
      modelVersion: session.modelVersion || "unknown",
      featureVersion: session.featureVersion || "unknown",
      score: session.heuristicScoreBps == null ? null : Number(session.heuristicScoreBps) / 100,
      classification: session.mlClassification || null,
      confidence: session.mlConfidenceBps == null ? null : Number(session.mlConfidenceBps) / 10000,
      synthetic: Boolean(session.synthetic),
    };
  }

  async verifyMerkleRoot(uuidString, merkleRootHex) {
    const normalizedRoot = this.merkleRootBytes32(merkleRootHex);
    const bytes32 = this.sessionIdBytes32(uuidString);
    return this.contract.verifyMerkleRoot(bytes32, normalizedRoot);
  }

  // ---------- sessions list (from events + getSession) ----------

  async fetchAllSessions() {

    if (!this.contract) throw new Error("Contract not connected");

    // Query past SessionRecorded events to discover session ids
    const filter = this.contract.filters.SessionRecorded();
    const events = await this.contract.queryFilter(filter, 0, "latest");

    const sessions = [];
    for (const ev of events) {
      const sessionIdBytes = ev.args.sessionId;
      const merkleRoot = ev.args.merkleRoot;
      const timestamp = Number(ev.args.timestamp) * 1000;
      const submitter = ev.args.submitter;
      const txHash = ev.transactionHash;

      // Fetch full record to confirm and get submitter
      let verified = null;
      let record = null;
      try {
        record = await this.getSession(sessionIdBytes);
        verified = await this.contract.verifyMerkleRoot(
          sessionIdBytes,
          merkleRoot
        );
      } catch (e) {
        // Keep the event visible even if the full record cannot be read.
        console.warn("Unable to load session record", sessionIdBytes, e);
      }

      sessions.push({
        id: sessionIdBytes, // display as hex
        sessionId: sessionIdBytes,
        merkleRoot,
        timestamp,
        submitter,
        txHash,
        verified,
        reportHash: record?.reportHash || "",
        modelVersion: record?.modelVersion || "unknown",
        featureVersion: record?.featureVersion || "unknown",
        // getSession has already converted basis points and normalized the fields.
        score: record?.score ?? null,
        classification: record?.classification ?? null,
        confidence: record?.confidence ?? null,
        synthetic: Boolean(record?.synthetic),
        warnings: [],
        demo: false,
      });
    }

    // Sort newest first
    sessions.sort((a, b) => b.timestamp - a.timestamp);
    return sessions;
  }

  // ---------- report hash verification ----------

  async verifyReportHash(sessionId, localHash) {

    if (!this.contract) throw new Error("Contract not connected");

    // Convert sessionId string (UUID) to bytes32 via keccak256
    const sessionIdBytes = this.sessionIdBytes32(sessionId);

    let record;
    try {
      record = await this.contract.getSession(sessionIdBytes);
    } catch (error) {
      if (isSessionNotFoundError(error)) {
        const notFoundError = new Error(
          "Session not found on the blockchain. Check the session ID."
        );
        notFoundError.code = "SESSION_NOT_FOUND";
        throw notFoundError;
      }
      throw error;
    }
    const onChainHash = record.reportHash; // bytes32 hex from contract

    // Normalize both hashes to 0x-prefixed hex for comparison
    const onChainHashHex = onChainHash.startsWith("0x")
      ? onChainHash
      : "0x" + onChainHash;

    const localHashHex = localHash.startsWith("sha256:")
      ? "0x" + localHash.slice(7)
      : localHash.startsWith("0x")
      ? localHash
      : "0x" + localHash;

    return onChainHashHex.toLowerCase() === localHashHex.toLowerCase();
  }

  // ---------- event listener ----------

  _startEventListener() {
    if (!this.contract || this.demo) return;
    this._stopEventListener();
    const filter = this.contract.filters.SessionRecorded();
    this.contract.on(filter, (sessionId, merkleRoot, submitter, timestamp, event) => {
      this.listeners.forEach((cb) => {
        cb({
          sessionId,
          merkleRoot,
          submitter,
          timestamp: Number(timestamp) * 1000,
          txHash: event.log?.transactionHash ?? event.transactionHash,
        });
      });
    });
  }

  _stopEventListener() {
    if (this.contract) {
      try {
        this.contract.removeAllListeners("SessionRecorded");
      } catch (_) {
        // ignore
      }
    }
  }

  onSessionRecorded(cb) {
    this.listeners.push(cb);
    return () => {
      this.listeners = this.listeners.filter((l) => l !== cb);
    };
  }
}

export const blockchainService = new BlockchainService();
