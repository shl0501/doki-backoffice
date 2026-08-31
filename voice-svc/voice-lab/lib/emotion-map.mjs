// 7감정축 ↔ Fish S2 감정 cue 매핑과 재시도 래더. 순수 데이터 — 단위테스트 대상.

export const EMOTIONS = [
  {
    id: "neutral",
    label_ko: "중립",
    title_ko: "중립", // 모델 제목 등에 쓰는 파일/제목 안전 표기
    cover_color: "0x8A93A6",
    // 각 단(rung)은 cue 배열. 재시도가 늘면 뒤쪽 단으로 내려간다.
    cue_ladder: [["calm"], [], ["relaxed"], ["soft tone"]],
  },
  {
    id: "sad",
    label_ko: "슬픔",
    title_ko: "슬픔",
    cover_color: "0x4A6FA5",
    cue_ladder: [["sad"], ["lonely"], ["regretful"], ["sad", "sighing"]],
  },
  {
    id: "happy",
    label_ko: "기쁨",
    title_ko: "기쁨",
    cover_color: "0xF2B84B",
    cue_ladder: [["happy"], ["delighted"], ["excited"], ["laughing"]],
  },
  {
    id: "angry",
    label_ko: "화남",
    title_ko: "화남",
    cover_color: "0xC94F4F",
    cue_ladder: [["angry"], ["frustrated"], ["angry", "shouting"]],
  },
  {
    id: "anxious",
    label_ko: "걱정/불안",
    title_ko: "걱정불안",
    cover_color: "0x7E6BC4",
    cue_ladder: [["nervous"], ["worried"], ["scared"], ["anxious"]],
  },
  {
    id: "affectionate",
    label_ko: "애정/친밀",
    title_ko: "애정",
    cover_color: "0xE0759A",
    // 사다리 선택: voice-lab/docs/classification/embedding-design.md §어휘의 정의처
    cue_ladder: [["empathetic"], ["soft tone"], ["empathetic", "soft tone"], ["moved"]],
  },
  {
    id: "wistful",
    label_ko: "아쉬움",
    title_ko: "아쉬움",
    cover_color: "0x6A8CAF",
    // 전해지지 않는 마음·답답함·아쉬움 축.
    cue_ladder: [["disappointed"], ["regretful"], ["upset"], ["sighing"]],
  },
];

export const EMOTION_IDS = EMOTIONS.map((emotion) => emotion.id);

/**
 * 이 실험실이 쓰기로 한 cue 집합. 위 사다리와 `assets/`의 서명·보정 대본이 이 안에서만
 * 태그를 쓰고, 오프라인 테스트가 그 포함 관계를 검사한다. 공식 어휘의 사본은 아니다.
 * 어휘는 제품 API의 `GET /voices` 응답에서 받는다(`lib/vocabulary-client.mjs`).
 */
export const LAB_CUES = [
  "angry", "anxious", "calm", "delighted", "disappointed", "empathetic", "excited",
  "frustrated", "happy", "laughing", "lonely", "moved", "nervous", "regretful",
  "relaxed", "sad", "scared", "shouting", "sighing", "sobbing", "soft tone",
  "upset", "worried",
];

// 슬롯당 재시도 래더. cue_rung은 cue_ladder 인덱스(범위 밖이면 마지막 단 사용),
// next_line=true면 같은 슬롯이라도 다른 대본 줄로 교체한다.
export const RETRY_LADDER = [
  { cue_rung: 0, temperature: 0.7, top_p: 0.7, next_line: false },
  { cue_rung: 0, temperature: 0.5, top_p: 0.6, next_line: false },
  { cue_rung: 1, temperature: 0.7, top_p: 0.7, next_line: false },
  { cue_rung: 2, temperature: 0.5, top_p: 0.6, next_line: true },
];

function emotionById(id) {
  const emotion = EMOTIONS.find((entry) => entry.id === id);
  if (!emotion) throw new Error(`알 수 없는 감정 id: ${id}`);
  return emotion;
}

export function cuesForAttempt(emotionId, attemptIndex) {
  const ladder = emotionById(emotionId).cue_ladder;
  const step = RETRY_LADDER[Math.min(attemptIndex, RETRY_LADDER.length - 1)];
  return ladder[Math.min(step.cue_rung, ladder.length - 1)];
}

export function samplingForAttempt(attemptIndex) {
  const step = RETRY_LADDER[Math.min(attemptIndex, RETRY_LADDER.length - 1)];
  return { temperature: step.temperature, top_p: step.top_p, next_line: step.next_line };
}

/** cue 태그를 `[cue]` 꼴로 문장 앞에 붙인다. cue가 없으면 원문 그대로. */
export function annotate(text, cues) {
  return cues.length ? `${cues.map((cue) => `[${cue}]`).join("")} ${text}` : text;
}
