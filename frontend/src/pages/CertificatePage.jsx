import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useBlockchain } from "../context/BlockchainContext";
import LoadingSpinner from "../components/LoadingSpinner";
import Certificate from "../components/Certificate";

/**
 * CertificatePage — Public page to view and download a session certificate.
 * Accessible without login so judges/verifiers can open any session link.
 */

export default function CertificatePage() {
  const { id } = useParams();
  const { service, status } = useBlockchain();
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const sessionId = id ? decodeURIComponent(id) : "";

  useEffect(() => {
    if (!sessionId) {
      setError("No session ID provided.");
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    if (status === "connected" && service) {
      service
        .getSession(sessionId)
        .then((record) => {
          if (cancelled) return;
          // Keep the human-readable session UUID for display and the PDF filename.
          setSession({ ...record, id: sessionId });
          setLoading(false);
        })
        .catch(() => {
          if (cancelled) return;
          setError("Session not found on the blockchain.");
          setLoading(false);
        });
    } else {
      setError("Blockchain not connected. Start the frontend with a configured contract address.");
      setLoading(false);
    }

    return () => {
      cancelled = true;
    };
  }, [service, sessionId, status]);

  if (loading) return <LoadingSpinner />;
  if (error) {
    return (
      <div className="max-w-2xl mx-auto py-20 text-center">
        <h2 className="text-2xl font-bold text-ink mb-2">Certificate Not Found</h2>
        <p className="text-slate-500">{error}</p>
      </div>
    );
  }
  if (!session) return null;

  return <Certificate session={session} />;
}
