// 화면 공통 표기. 서버 시각은 UTC `…Z` 문자열이다(계약 v1) — 초까지만 잘라 보인다.
export const fmtDate = (value) => (value ? String(value).replace("T", " ").slice(0, 19) : "—");
