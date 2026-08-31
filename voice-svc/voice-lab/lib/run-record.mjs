// 런 기록의 모양 — 매니페스트(계약 필드)와 증거를 가르는 순수 함수.
// 두 층의 구분: docs/DB-SCHEMA.md §1

// 채점 도구(score-router-run · score-prosody-run · eval-battery)가 읽는 필드 목록.
export const MANIFEST_CALL_FIELDS = [
  "repetition", "letter", "condition", "line_index", "profile_id", "status", "output", "audio_asset_id", "error",
];

// 호출 1건의 기록을 매니페스트 항목과 증거 한 줄로 가른다.
// MANIFEST_CALL_FIELDS에 있는 키만 entry로 가고 나머지는 evidence로 간다.
export function splitCallRecord(repetition, job, outcome) {
  if (!job || typeof job !== "object") throw new Error("호출 기록을 가르려면 job이 필요합니다.");
  if (!outcome || typeof outcome !== "object") throw new Error("호출 기록을 가르려면 outcome이 필요합니다.");
  const merged = {
    repetition,
    letter: job.letter,
    condition: job.condition,
    line_index: job.line_index,
    profile_id: job.profile_id,
    ...outcome,
  };
  const entry = {};
  // 증거 쪽에도 매니페스트와 잇는 열쇠 셋을 같이 넣는다.
  const evidence = { repetition, letter: job.letter, line_index: job.line_index };
  for (const [key, value] of Object.entries(merged)) {
    if (value === undefined) continue;
    if (MANIFEST_CALL_FIELDS.includes(key)) entry[key] = value;
    else evidence[key] = value;
  }
  return { entry, evidence };
}

export function markdownSummary(report) {
  return [
    "# Fish Voice Router A/B Validation",
    "",
    `- Started: ${report.started_at}`,
    `- Status: ${report.status}`,
    `- Lines: ${report.lines.length}`,
    `- Repetitions: ${report.repetitions}`,
    `- Planned Fish calls: ${report.planned_fish_calls}`,
    `- Successful Fish calls: ${report.results.filter((item) => item.status === "passed").length}`,
    `- Classifier: ${report.classifier.model}`,
    "",
    report.status === "classified_only"
      ? "Review `annotated-script.txt` and `classification.json` before running Fish TTS."
      : "Listen only to the anonymized A/B files and enter scores in `evaluation.csv` before opening `answer-key.json`.",
    "",
  ].join("\n");
}
