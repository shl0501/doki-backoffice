import { join } from "node:path";

import { loadJson, pathExists } from "#shared";

export async function loadEmotionEvidence({ labRoot, runId, axis }) {
  const statePath = join(labRoot, "state", runId, "state.json");
  if (await pathExists(statePath)) {
    const record = (await loadJson(statePath)).emotions?.[axis];
    if (record) return { record, source: "state" };
  }

  const summaryPath = join(labRoot, "runs", runId, "emotions", axis, "summary.json");
  if (await pathExists(summaryPath)) {
    return { record: await loadJson(summaryPath), source: "legacy-summary" };
  }
  return null;
}
