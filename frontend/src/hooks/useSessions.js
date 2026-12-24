import { useEffect, useState, useCallback } from "react";
import { useBlockchain } from "../context/BlockchainContext";

/** Loads all sessions; optionally appends new ones live from SessionRecorded events. */
export function useSessions({ live = false } = {}) {
  const { service, status, error: connectionError } = useBlockchain();
  const [sessions, setSessions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    let cancelled = false;
    if (status !== "connected") {
      setLoading(status === "connecting");
      setError(status === "error" ? connectionError || "Blockchain connection failed" : null);
      return;
    }
    setLoading(true);
    setError(null);
    service
      .fetchAllSessions()
      .then((list) => {
        if (cancelled) return;
        setSessions(list);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err.message || String(err));
        setLoading(false);
      });
    // The event has no ML fields. Fetch complete rows through the history path.
    const off = live ? service.onSessionRecorded(reload) : () => {};
    return () => {
      cancelled = true;
      off();
    };
  }, [service, status, connectionError, tick, live, reload]);

  return { sessions, loading, error, reload, status };
}
