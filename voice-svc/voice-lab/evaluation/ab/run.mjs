// A/B 런의 순수 규칙 — 블라인드 배정, 줄별 생성 작업, 평가 CSV.
// baseline(중립 성우 + 원문)과 routed(감정 성우 + cue)를 A/B에 배정해 같은 대본을
// 두 조건으로 만든다. 설계: docs/ARCHITECTURE.md §블라인드 평가

import { randomInt } from "node:crypto";

export function chooseBlindMapping(random = () => randomInt(0, 2)) {
  return random() === 0
    ? { A: "baseline", B: "routed" }
    : { A: "routed", B: "baseline" };
}

// 반복 회차마다 독립적으로 뽑은 매핑 목록. 회차 하나가 `{ repetition, A, B }`다.
export function chooseBlindMappings(repetitions, random = () => randomInt(0, 2)) {
  if (!Number.isInteger(repetitions) || repetitions < 1) {
    throw new Error("반복 횟수는 1 이상의 정수여야 합니다.");
  }
  return Array.from({ length: repetitions }, (_unused, index) => ({
    repetition: index + 1,
    ...chooseBlindMapping(random),
  }));
}

/**
 * 줄 × {A,B} → 생성 작업. 성우는 profile id로만 지정한다.
 * `profileIds`는 `GET /voices` 세트의 프로필 id 목록이고, 분류기가 고른 성우가
 * 그 안에 있는지만 검사한다.
 */
export function buildGenerationJobs(lines, profileIds, baselineProfileId, mapping) {
  const known = new Set(profileIds);
  if (!known.has(baselineProfileId)) throw new Error("baseline profile을 찾을 수 없습니다.");
  if (!mapping || !["baseline", "routed"].includes(mapping.A) || !["baseline", "routed"].includes(mapping.B) || mapping.A === mapping.B) {
    throw new Error("A/B 매핑이 잘못되었습니다.");
  }
  const jobs = [];
  for (const line of lines) {
    if (!known.has(line.selected_profile_id)) throw new Error(`줄 ${line.index}의 routed profile을 찾을 수 없습니다.`);
    for (const letter of ["A", "B"]) {
      const condition = mapping[letter];
      jobs.push({
        letter,
        condition,
        line_index: line.index,
        profile_id: condition === "baseline" ? baselineProfileId : line.selected_profile_id,
        // baseline은 원문과 중립 프로필, routed는 cue 문장과 분류된 감정 프로필을 사용한다.
        text: condition === "baseline" ? line.text : line.annotated_text,
      });
    }
  }
  return jobs;
}

// 채점 양식 CSV. 회차별 A/B 파일명과 5항목 점수 칸만 담고 조건(baseline/routed)은
// 담지 않는다. `mappings`는 받되 출력에 반영하지 않는다.
export function evaluationCsv(mappings, repetitions) {
  const rows = [[
    "repeat", "file_a", "file_b", "emotion_fit_a_1_5", "emotion_fit_b_1_5",
    "same_person_a_1_5", "same_person_b_1_5", "naturalness_a_1_5", "naturalness_b_1_5",
    "pronunciation_a_1_5", "pronunciation_b_1_5", "not_overacted_a_1_5", "not_overacted_b_1_5",
    "overall_preference_a_or_b", "notes",
  ]];
  for (let repetition = 1; repetition <= repetitions; repetition += 1) {
    const suffix = String(repetition).padStart(2, "0");
    rows.push([suffix, `A-${suffix}.mp3`, `B-${suffix}.mp3`, "", "", "", "", "", "", "", "", "", "", "", ""]);
  }
  rows.push([], ["answer_key_location", "answer-key.json"], ["blind_evaluation", "Finish scoring before opening the answer key."]);
  return rows.map((row) => row.map(csvCell).join(",")).join("\n") + "\n";
}

function csvCell(value) {
  const text = String(value ?? "");
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}
