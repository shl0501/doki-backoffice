// Voice 화면들이 같이 쓰는 표시 이름.
export const publicationLabel = { created: "미발행", active: "서비스 중", inactive: "중지" };
export const publicationStatusLabel = { pending: "전송 대기", published: "발행됨", failed: "거절됨", retired: "중지됨" };

/** baseline 이 어디서 왔나 — `provenance.source`. 모르는 값·빈 값은 "—". */
export function provenanceLabel(provenance) {
  const source = provenance?.source;
  if (source === "voice_design") return "목소리 디자인";
  if (source === "fish_reference") return "Fish 모델 ID";
  return source ? String(source) : "—";
}
