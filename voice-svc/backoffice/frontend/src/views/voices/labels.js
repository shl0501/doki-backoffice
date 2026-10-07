// Voice 화면들이 같이 쓰는 표시 이름.
export const publicationLabel = { created: "미발행", active: "서비스 중", inactive: "중지" };
export const publicationStatusLabel = { pending: "전송 대기", published: "발행됨", failed: "거절됨", retired: "중지됨" };

/**
 * baseline 한 줄 표기 — 이름 · 버전 · Fish ID. 사람이 붙인 이름이 먼저고 ID 는 맨 뒤(구분용)다.
 * 이름은 원장의 `title` 컬럼이다(디자인이면 기본 "디자인 r1 #3"). 지시문은 이름이 아니다 —
 * provenance.instruction 에 있고 개요 표의 "지시문" 칸에 따로 보인다.
 * 이름이 없으면 "이름 없음". ID 는 32자라 앞 8자만 보이고, 전체는 개요 표에 있다.
 */
export function baselineLabel(baseline, { fullId = false } = {}) {
  if (!baseline) return "—";
  const id = String(baseline.provider_reference_id ?? "");
  return `${baseline.title || "이름 없음"} · v${baseline.version} · ${fullId ? id : `${id.slice(0, 8)}…`}`;
}

/** baseline 이 어디서 왔나 — `provenance.source`. 모르는 값·빈 값은 "—". */
export function provenanceLabel(provenance) {
  const source = provenance?.source;
  if (source === "voice_design") return "목소리 디자인";
  if (source === "fish_reference") return "Fish 모델 ID";
  return source ? String(source) : "—";
}

/** Voice 의 언어(voices.language) — 화면 셀렉트가 드는 허용 목록. 원장은 문법만 검사한다. */
export const VOICE_LANGUAGES = [["ko", "한국어"], ["en", "영어"], ["ja", "일본어"], ["hi", "힌디어"]];

export function languageLabel(tag) {
  const found = VOICE_LANGUAGES.find(([known]) => known === tag);
  return found ? `${found[1]} (${tag})` : tag;
}
