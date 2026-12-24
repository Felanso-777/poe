export const short = (s, a = 6, b = 4) =>
  !s ? "—" : s.length <= a + b + 1 ? s : `${s.slice(0, a)}…${s.slice(-b)}`;

export const when = (t) => (t ? new Date(t).toLocaleString() : "—");

export function formatOutcome(classification, confidence) {
  if (!classification) return "Unavailable";
  // Older reports may carry pre-abstention confidence.
  if (classification === "inconclusive") return "inconclusive";
  if (classification === "possible_automation" && confidence === 0) {
    return "possible_automation (periodic writes)";
  }
  if (confidence == null) return classification;
  return `${classification} (${(confidence * 100).toFixed(2)}%)`;
}
