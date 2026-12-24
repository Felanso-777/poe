import { useParams, useNavigate, Link } from "react-router-dom";
import { useEffect, useState } from "react";
import { useBlockchain } from "../context/BlockchainContext";
import Gate from "../components/Gate";
import Fingerprint from "../components/Fingerprint";
import VerificationForm from "../components/VerificationForm";
import { formatOutcome, sessionScore, when } from "../utils/format";

export default function SessionDetails() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { service, demo, status, error: connectionError } = useBlockchain();
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [tick, setTick] = useState(0);

  const sessionId = id ? decodeURIComponent(id) : "";

  useEffect(() => {
    if (!sessionId) {
      navigate("/history");
      return;
    }
    let cancelled = false;
    if (status !== "connected") {
      setLoading(status === "connecting");
      setError(status === "error" ? connectionError || "Blockchain connection failed" : null);
      return;
    }
    setLoading(true);
    setError(null);
    service
      .getSession(sessionId)
      .then((record) => {
        if (cancelled) return;
        setSession(record);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err.message || String(err));
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [service, sessionId, navigate, status, connectionError, tick]);

  const metric = sessionScore(session?.modelVersion, session?.score);
  const rows = session && [
    ["Session id (bytes32)", session.sessionId, true],
    ["Merkle root", session.merkleRoot, true],
    ["Recorded", when(session.timestamp)],
    ["Submitter", session.submitter, true],
    ["Report hash", session.reportHash || "—", true],
    ["Model / features", `${session.modelVersion} / ${session.featureVersion}`],
    ["Activity pattern", formatOutcome(session.classification, session.confidence, session.modelVersion)],
    [metric.label, metric.value],
    ["Data source", demo || session.synthetic ? "Simulated (demo)" : "Live (on-chain)"],
  ];

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <header>
        <Link to="/history" className="text-sm font-medium text-poe-700 hover:underline">Back to history</Link>
        <h1 className="mt-3 text-3xl font-semibold tracking-tight">Session details</h1>
        <p className="mt-2 break-all font-mono text-sm text-slate-600">{sessionId}</p>
      </header>

      <Gate loading={loading} error={error} status={status} onRetry={() => setTick((t) => t + 1)}>
        {session && (
          <>
            <section className="card p-6">
              <div className="flex items-center gap-3">
                <Fingerprint value={session.merkleRoot} cells={16} />
                <h2 className="text-lg font-semibold">On-chain record</h2>
              </div>
              <dl className="mt-4 divide-y divide-slate-100">
                {rows.map(([label, value, mono]) => (
                  <div key={label} className="grid gap-1 py-3 sm:grid-cols-[11rem_1fr] sm:gap-4">
                    <dt className="text-sm text-slate-500">{label}</dt>
                    <dd className={`min-w-0 break-all text-sm ${mono ? "font-mono" : "font-medium"}`}>{value}</dd>
                  </div>
                ))}
              </dl>
            </section>

            <section className="card p-6">
              <h2 className="text-lg font-semibold">Analysis summary</h2>
              <p className="mt-2 text-sm text-slate-600">
                {metric.rules ? "This session used activity rules. No trained classifier was loaded."
                  : session.modelVersion?.startsWith("logistic-baseline-")
                    ? "This older session used hand-set model weights. The dashboard hides the uncalibrated confidence percentage."
                    : "Model scores describe patterns in the recording."}
                {" "}Activity patterns cannot establish who wrote the code or how much AI was used.
              </p>
              {metric.legacy && (
                <p className="mt-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
                  Version 1.1 often gave Windows sessions 65/100 because 35 points depended on
                  line changes and keystrokes the tracker did not collect. Background events could also
                  inflate model confidence. Use Open tracker in Blockchain Manager for new recordings.
                </p>
              )}
              {metric.coverage && (
                <p className="mt-2 text-sm text-slate-600">
                  The Windows tracker scores the percentage of ten-second windows with project writes.
                  Reading, planning and reviewing can happen without any writes.
                </p>
              )}
              {session.classification === "possible_automation" && session.confidence === 0 && (
                <p className="mt-2 text-sm text-slate-600">
                  A timing rule flagged this session without a confidence percentage.
                  Verify the local report to see which pattern triggered the flag.
                </p>
              )}
              <p className="note mt-4">
                Check the matching <code>-report.json</code> below for recorded counts, optional
                device activity and the reason for any flag. The file stays in your browser.
              </p>
            </section>

            <VerificationForm sessionId={sessionId} />
          </>
        )}
      </Gate>
    </div>
  );
}
