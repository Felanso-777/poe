export const short = (s, a = 6, b = 4) =>
  !s ? "—" : s.length <= a + b + 1 ? s : `${s.slice(0, a)}…${s.slice(-b)}`;

export const when = (t) => (t ? new Date(t).toLocaleString() : "—");

export function formatOutcome(classification, confidence, version) {
  if (!classification) return "Unavailable";
  if (classification === "inconclusive") return "Inconclusive · insufficient evidence";
  if (classification === "possible_automation" && confidence === 0) {
    return "Possible automation (timing pattern)";
  }
  const label = classification === "likely_human_driven_activity" ? "Likely human-driven activity"
    : classification === "possible_automation" ? "Possible automation" : classification;
  if (version?.startsWith("windows-rules-")) {
    return classification === "likely_human_driven_activity" ? "Human-like editing pattern (rule)" : label;
  }
  if (version?.startsWith("logistic-baseline-")) return label + " (legacy heuristic)";
  if (!Number.isFinite(confidence) || confidence <= 0 || confidence > 1) return label;
  return `${label} · ${(confidence * 100).toFixed(2)}% model confidence`;
}

export function sessionScore(version, score) {
  const legacy = version === "logistic-baseline-1.1";
  const rules = version?.startsWith("windows-rules-");
  const coverage = rules || ["logistic-baseline-1.2", "logistic-baseline-1.3", "logistic-baseline-1.4"].includes(version);
  return {
    legacy, coverage, rules,
    label: legacy ? "Legacy heuristic score" : coverage ? "Write coverage (Windows)" : "Activity score",
    value: score == null ? "—" : `${score}${coverage ? "%" : " / 100"}`,
  };
}

export function reportBreakdown(report) {
  const f = report?.features;
  const ml = report?.ml;
  const values = ["likely_human_driven_activity", "possible_automation", "inconclusive"]
    .map(key => ml?.probabilities?.[key]);
  const version = report?.model_version ?? ml?.model_version;
  const scores = !version?.startsWith("logistic-baseline-") && !version?.startsWith("windows-rules-")
    && !ml?.inconclusive && !ml?.explanation?.model_abstained && ml?.classification !== "inconclusive"
    && values.every(v => Number.isFinite(v) && v >= 0 && v <= 1)
    && Math.abs(values.reduce((sum, v) => sum + v, 0) - 1) < 0.00001
    ? values.map(v => (100 * v).toFixed(2) + "%") : null;
  const counts = [f?.project_write_count, f?.project_write_bursts, f?.project_write_windows, f?.observation_windows];
  const activity = counts.every(v => Number.isSafeInteger(v) && v >= 0) && counts[3] > 0
    ? `${counts[0]} project writes in ${counts[1]} bursts · ${counts[2]} of ${counts[3]} ten-second windows` : null;
  const sampled = f?.device_sampled_windows;
  const active = f?.device_active_windows;
  const device = Number.isSafeInteger(sampled) && sampled > 0
    && Number.isSafeInteger(active) && active >= 0 && active <= sampled
    ? `Device activity ${(100 * active / sampled).toFixed(2)}% · ${active} of ${sampled} sampled intervals across all apps`
    : null;
  const files = Number.isSafeInteger(f?.project_files_changed) ? f.project_files_changed : null;
  const estimate = report?.ide_activity;
  const p = estimate?.mean_probability;
  const ide = estimate?.model_version === "abb-minute-1.0" && Number.isFinite(p) && p >= 0 && p <= 1
    && Number.isSafeInteger(estimate.eligible_minutes) && estimate.eligible_minutes > 0
    && Number.isSafeInteger(estimate.complete_minutes) && estimate.complete_minutes >= estimate.eligible_minutes
    ? `${(100 * p).toFixed(2)}% · ${estimate.eligible_minutes} of ${estimate.complete_minutes} complete minutes scored`
    : null;
  return { scores, activity, device, files, ide, reason: describeTiming(ml?.explanation?.decision) };
}

export function describeTiming(decision) {
  if (decision === "incremental_file_edits") {
    return "Limited evidence. Gradual size changes on one file at irregular intervals fit interactive editing. Typing and authorship are unknown.";
  }
  if (decision === "shell_linked_growth") {
    return "Repeated large file increases coincided with separate short shell runs. Builds, templates and code generators can also cause this pattern.";
  }
  if (decision === "separated_project_writes") {
    return "Separated project edits met the activity rule. This cannot establish authorship.";
  }
  if (decision === "shell_file_creation") {
    return "A short shell run preceded a new file with substantial growth. Additional shell or file removal patterns triggered review. The model had too few edits to estimate confidence. Builds and templates can also cause this.";
  }
  if (decision === "shell_write_pattern") {
    return "Repeated short shell runs coincided with separate project changes. Builds and background jobs can also cause this pattern.";
  }
  if (decision === "periodic_file_writes") {
    return "Repeated writes to one file followed a regular interval. Autosave can also cause this pattern.";
  }
  return null;
}
