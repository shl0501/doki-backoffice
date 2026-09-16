// 축 검증셋(20대본 × 7줄) 초안 제작의 순수 규칙 — 시드·셔플·프롬프트·검사·집계.
// 초안 생성 CLI는 tools/build-axis-validation-set.mjs.
// 설계: voice-lab/docs/classification/embedding-design.md §5-0

import { GEMINI_CHAT_ENDPOINT, OPENAI_RESPONSES_ENDPOINT } from "../../lib/chat-request-lib.mjs";

// 시드 목록의 판 번호. 산출물에 기록되어 어떤 생성 규칙으로 만든 셋인지 식별한다.
export const SEED_VERSION = 2;

/**
 * 대본 20편의 시드 — 장면 하나 + 화자 카드 하나(이름·나이·역할·성격·말투).
 * 하드코딩이고, 장면 종류와 말투가 대본마다 다르다.
 */
export const SCRIPT_SEEDS = [
  { scene: "이사 전날 밤, 오래 산 집에서 짐을 싸는 중", speaker: {
    name: "정민", age: "34", role: "혼자 사는 프리랜서 디자이너, 상대 없이 혼잣말",
    personality: "정리벽이 있고 감정을 잘 드러내지 않는다", speech: "반말 혼잣말. 문장이 짧고 툭툭 끊긴다" } },
  { scene: "병원 대기실에서 가족의 검사 결과를 기다리는 오후", speaker: {
    name: "수현", age: "28", role: "함께 온 동생에게 말한다",
    personality: "불안하면 말이 많아진다", speech: "반말. 질문을 자주 던지고 말이 빠르다" } },
  { scene: "마감 직전 사무실, 동료의 실수가 드러난 자리", speaker: {
    name: "한 팀장", age: "41", role: "실수한 후배에게 말한다",
    personality: "화를 눌러 담는다", speech: "존댓말. 문장이 길고 끝을 정중하게 맺는다" } },
  { scene: "유학 가는 친구를 배웅하는 공항 출국장", speaker: {
    name: "지우", age: "22", role: "떠나는 친구에게",
    personality: "장난으로 감정을 덮는다", speech: "반말. 감탄사가 잦고 말끝을 늘인다" } },
  { scene: "오래 준비한 시험 결과가 나온 날 밤, 친구와의 통화", speaker: {
    name: "예린", age: "26", role: "전화 너머 친구에게",
    personality: "자조적이고 스스로를 낮춘다", speech: "반말. 담담하고 문장이 평서형으로 끝난다" } },
  { scene: "명절 전날 부엌, 오랜만에 모인 가족 사이", speaker: {
    name: "영자", age: "55", role: "자식들에게",
    personality: "잔소리로 애정을 표현한다", speech: "반말. 명령형·청유형이 많고 말을 겹쳐 쓴다" } },
  { scene: "첫 자취방에 처음 짐을 들인 날 저녁", speaker: {
    name: "도윤", age: "20", role: "전화로 부모에게, 중간중간 혼잣말",
    personality: "들떠 있고 겁도 많다", speech: "반말. 감탄사로 시작하는 짧은 문장" } },
  { scene: "동아리 마지막 공연이 끝난 뒤 무대 뒤편", speaker: {
    name: "태경", age: "24", role: "후배들 앞에서",
    personality: "씩씩하게 굴지만 속이 약하다", speech: "반말. 목소리가 크고 문장이 단정적이다" } },
  { scene: "지갑이 없어진 것을 알고 벌어진 실랑이", speaker: {
    name: "상혁", age: "30", role: "같이 있던 사람에게 따진다",
    personality: "의심이 앞선다", speech: "반말. 문장이 아주 짧고 되묻는 형태가 많다" } },
  { scene: "오래 다닌 단골 식당의 마지막 영업일", speaker: {
    name: "경숙", age: "48", role: "가게 주인에게",
    personality: "정이 많고 말을 아끼지 못한다", speech: "존댓말. 문장이 완만하고 어미가 부드럽다" } },
  { scene: "팀이 해체된다는 공지를 들은 오후의 탕비실", speaker: {
    name: "민재", age: "33", role: "옆자리 동료에게",
    personality: "냉소로 방어한다", speech: "반말. 말끝을 흐리고 비꼬는 반문이 섞인다" } },
  { scene: "어린 조카에게 자전거를 가르치는 공원", speaker: {
    name: "성우", age: "38", role: "일곱 살 조카에게",
    personality: "다정하고 설명이 길다", speech: "반말. 아이에게 하듯 쉬운 말, 부르는 말이 자주 붙는다" } },
  { scene: "새벽 기차역 대합실, 첫차를 기다리며", speaker: {
    name: "동철", age: "45", role: "배웅 나온 사람에게",
    personality: "말수가 적다", speech: "반말. 한 문장이 아주 짧고 서술어로 끝난다" } },
  { scene: "부모님 집 다락에서 옛 상자를 정리하다가", speaker: {
    name: "하늘", age: "29", role: "같이 올라온 형제에게",
    personality: "물건 하나하나에 의미를 붙인다", speech: "반말. 사물을 짚으며 말하고 지시어가 많다" } },
  { scene: "여행 계획을 짜다 말다툼이 붙은 밤", speaker: {
    name: "유진", age: "27", role: "연인에게",
    personality: "지지 않으려 한다", speech: "반말. 톡 쏘는 짧은 문장과 반문" } },
  { scene: "반려동물을 데려간 동물병원 진료실 앞", speaker: {
    name: "선아", age: "35", role: "품에 안은 개에게 말을 건다",
    personality: "겁이 많지만 티를 안 내려 한다", speech: "반말. 개에게 말 걸듯 부드럽고 부르는 말이 붙는다" } },
  { scene: "이직 면접을 마치고 나온 건물 로비", speaker: {
    name: "규현", age: "31", role: "혼잣말, 가끔 친구에게 문자하듯",
    personality: "자기 검열이 심하다", speech: "반말. 문장이 늘어지고 스스로 되묻는다" } },
  { scene: "오랜만에 연락이 닿은 옛 친구와의 늦은 통화", speaker: {
    name: "보라", age: "36", role: "십 년 만에 연락된 친구에게",
    personality: "조심스럽다", speech: "존댓말로 시작해 반말로 풀리고, 말끝을 조심스럽게 맺는다" } },
  { scene: "동생의 결혼식 전날, 함께 쓰던 방에서", speaker: {
    name: "재훈", age: "32", role: "결혼하는 동생에게",
    personality: "무뚝뚝한데 속정이 있다", speech: "반말. 퉁명스럽고 문장이 짧다" } },
  { scene: "눈이 많이 온 아침, 차가 나가지 않는 주차장", speaker: {
    name: "명숙", age: "43", role: "혼잣말, 지나가는 이웃에게 한마디",
    personality: "투덜대면서도 잘 챙긴다", speech: "반말 혼잣말. 투덜거리는 감탄사가 앞에 붙는다" } },
];

/** 장면 문자열만 뽑은 목록. */
export const SCENE_SEEDS = SCRIPT_SEEDS.map((seed) => seed.scene);

// ── 결정적 셔플 ────────────────────────────────────────────────────────────
//
// 대본마다 축 순서를 바꾼다. 시드를 받고, 같은 시드는 항상 같은 순서를 낸다.

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function seededShuffle(items, seed) {
  if (!Array.isArray(items)) throw new Error("셔플할 배열이 필요합니다.");
  const out = [...items];
  const rand = mulberry32(seed);
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

// ── 감정 어휘 누출 ─────────────────────────────────────────────────────────

/**
 * 감정을 직접 이름 부르는 한국어 어휘. 활용형까지 걸리도록 어간으로 적는다
 * (`슬프`·`슬퍼`·`슬펐`·`슬픔`). 행동·신체 묘사(`눈물`·`떨리`·`한숨`)와
 * 발화 행위(`미안`·`고맙`)는 들어 있지 않다.
 * 목록의 근거: voice-lab/docs/classification/embedding-design.md §5-0
 */
export const EMOTION_LEXICON = [
  "슬프", "슬퍼", "슬펐", "슬픔", "우울", "외로", "외롭", "쓸쓸", "서럽", "서러", "울적", "비참",
  "기쁘", "기뻐", "기뻤", "기쁨", "행복", "즐겁", "즐거", "신나", "설레", "설렘", "들뜨", "뿌듯", "흐뭇",
  "화나", "화가 나", "분노", "짜증", "열받", "성질내", "억울", "분하",
  "불안", "걱정", "두렵", "두려", "무섭", "무서", "초조", "긴장", "당황", "겁나", "겁이",
  "사랑", "애틋", "다정", "애정", "소중", "애처",
  "그립", "그리워", "그리움", "미련", "아쉽", "아쉬", "후회", "허전", "씁쓸", "서운", "안타깝", "안타까",
  "감정",
];

/** 금지어 = 한국어 감정 어휘 + 프로필의 영문 labels + 축 id (소문자). */
export function buildLexicon(profiles) {
  const english = profiles.flatMap((profile) => [profile.id, ...(profile.labels ?? [])]);
  return [...new Set([...EMOTION_LEXICON, ...english.map((word) => word.toLowerCase())])];
}

/**
 * 한 줄의 누출 검사. 걸린 금지어와 대괄호 유무를 표시만 하고 문장은 고치지 않는다.
 */
export function checkLeakage(text, lexicon) {
  const lowered = String(text).toLowerCase();
  return {
    lexicon: lexicon.filter((word) => lowered.includes(word)),
    // 대괄호는 Fish 감정 태그 누출로 센다.
    bracket: /[[\]]/.test(text),
  };
}

// ── 구조 검사 ──────────────────────────────────────────────────────────────

/**
 * 대본 하나의 구조 검사 — 줄 수 = 축 수, 7축 완비, index·축 중복 없음, 빈 대사 없음.
 *
 * @returns {string[]} 문제 목록. 빈 배열이면 통과.
 */
export function checkStructure(script, axisIds) {
  const problems = [];
  const lines = script?.lines;
  if (!Array.isArray(lines)) return ["lines가 배열이 아닙니다."];
  if (lines.length !== axisIds.length) problems.push(`줄 수가 ${lines.length}입니다 (${axisIds.length}이어야 함).`);

  const seenIndex = new Set();
  const seenAxis = new Set();
  for (const [position, line] of lines.entries()) {
    if (!Number.isInteger(line?.index) || seenIndex.has(line.index)) {
      problems.push(`${position}번째 줄의 index가 잘못되었거나 중복입니다: ${line?.index}`);
    } else seenIndex.add(line.index);

    if (!axisIds.includes(line?.intended_axis)) {
      problems.push(`${position}번째 줄의 축이 7축에 없습니다: ${line?.intended_axis}`);
    } else if (seenAxis.has(line.intended_axis)) {
      problems.push(`축이 한 대본에 두 번 나왔습니다: ${line.intended_axis}`);
    } else seenAxis.add(line.intended_axis);

    if (typeof line?.text !== "string" || !line.text.trim()) {
      problems.push(`${position}번째 줄의 대사가 비어 있습니다.`);
    }
  }
  const missing = axisIds.filter((axis) => !seenAxis.has(axis));
  if (missing.length) problems.push(`빠진 축: ${missing.join(", ")}`);
  return problems;
}

// ── 표면 중복 ──────────────────────────────────────────────────────────────

/** 공백·문장부호를 뺀 문자 n-gram 집합. */
export function charNgrams(text, n = 3) {
  const flat = String(text).replace(/[\s.,!?~…"'’”“·-]/g, "");
  const grams = new Set();
  for (let i = 0; i + n <= flat.length; i += 1) grams.add(flat.slice(i, i + n));
  return grams;
}

/**
 * 표면이 겹치는 줄 쌍. 점수는 overlap 계수(교집합 / 짧은 쪽 n-gram 집합)이고,
 * 임계 이상인 쌍을 점수 순으로 상위 topN까지 돌려준다. 표면 반복만 잡는다 —
 * 의미가 충돌하는 쌍은 도구의 `--similarity`(임베딩) 패스가 올린다.
 * 척도 선택의 근거: voice-lab/docs/classification/embedding-design.md §5-0
 */
export function nearDuplicates(items, { threshold = 0.5, topN = 20, n = 3 } = {}) {
  const grams = items.map((item) => charNgrams(item.text, n));
  const pairs = [];
  for (let i = 0; i < items.length; i += 1) {
    for (let j = i + 1; j < items.length; j += 1) {
      const [a, b] = [grams[i], grams[j]];
      const smaller = a.size <= b.size ? a : b;
      const larger = a.size <= b.size ? b : a;
      if (!smaller.size) continue;
      let shared = 0;
      for (const gram of smaller) if (larger.has(gram)) shared += 1;
      const score = shared / smaller.size;
      if (score >= threshold) pairs.push({ a: items[i], b: items[j], score });
    }
  }
  return pairs.sort((x, y) => y.score - x.score).slice(0, topN);
}

// ── 프롬프트 ───────────────────────────────────────────────────────────────

/**
 * 대본 1편 요청의 `{ instructions, input }`. 지시문은 영어이고 출력 대사는 한국어다.
 */
export function buildDraftPrompt({ scene, speaker, axisOrder, profiles }) {
  const byId = new Map(profiles.map((profile) => [profile.id, profile]));
  const targets = axisOrder.map((axis, index) => {
    const profile = byId.get(axis);
    if (!profile) throw new Error(`프로필에 없는 축입니다: ${axis}`);
    return { index, axis, description: profile.voice_description, best_for: profile.best_for };
  });
  return {
    instructions: [
      "Write one continuous Korean single-speaker scene for emotion-classification evaluation.",
      "Speak as the given character. Their speech style governs every line: keep the politeness level,",
      "sentence length, and verbal habits stated in `speaker.speech` consistent across all seven lines.",
      "Return exactly one spoken line per supplied target, in the supplied order.",
      "The seven lines must read as one connected scene, not as unrelated sample sentences.",
      "CRITICAL: never name an emotion. Do not use Korean words that label a feeling.",
      "Convey the target only through situation, concrete action, physical detail, and sentence rhythm.",
      "A line that states its own emotion is a failed line and makes the evaluation set easier than real use.",
      "Distinguish sad from wistful sharply: sad is a loss happening now with present weight;",
      "wistful looks back at something already gone, coloured by fondness rather than pain.",
      "For the wistful line, do NOT end with the reminiscence endings 「~했었는데 / ~그랬는데 / ~았었는데」.",
      "Reach the past through a present object, a question, or a plain statement instead.",
      "Vary sentence endings across the seven lines: no ending form may repeat more than twice.",
      "No square brackets, tags, speaker names, numbering, quotation marks, or stage directions.",
      "Each line is one natural spoken utterance, roughly 10 to 45 Korean characters.",
    ].join("\n"),
    input: JSON.stringify({ scene, speaker, targets }),
  };
}

export function draftJsonSchema(axisIds) {
  return {
    type: "object",
    additionalProperties: false,
    required: ["scene_title", "lines"],
    properties: {
      scene_title: { type: "string", minLength: 1 },
      lines: {
        type: "array",
        minItems: axisIds.length,
        maxItems: axisIds.length,
        items: {
          type: "object",
          additionalProperties: false,
          required: ["index", "intended_axis", "text"],
          properties: {
            index: { type: "integer", minimum: 0 },
            intended_axis: { type: "string", enum: axisIds },
            text: { type: "string", minLength: 1 },
          },
        },
      },
    },
  };
}

/**
 * Responses 모양의 요청 객체. Gemini로 보낼 때는 호출부가 `buildChatRequest`로
 * 변환한다.
 */
export function buildDraftRequest({ model, scene, speaker, axisOrder, profiles, serviceTier = null }) {
  const axisIds = profiles.map((profile) => profile.id);
  const prompt = buildDraftPrompt({ scene, speaker, axisOrder, profiles });
  return {
    model,
    ...(serviceTier ? { service_tier: serviceTier } : {}),
    reasoning: { effort: "low" },
    store: false,
    instructions: prompt.instructions,
    input: prompt.input,
    text: {
      format: {
        type: "json_schema",
        name: "fish_tts_axis_validation_draft",
        description: "One connected Korean scene with one line per emotion axis, without naming any emotion.",
        strict: true,
        schema: draftJsonSchema(axisIds),
      },
    },
  };
}

/** 스키마 통과 뒤의 2차 검증 — 제목, 구조, 그리고 줄별 축이 요청한 순서와 같은지. */
export function validateDraft(payload, { axisOrder }) {
  if (!payload?.scene_title?.trim()) throw new Error("대본 제목이 비어 있습니다.");
  const problems = checkStructure(payload, axisOrder);
  if (problems.length) throw new Error(problems.join(" / "));
  const byIndex = new Map(payload.lines.map((line) => [line.index, line]));
  const lines = axisOrder.map((axis, index) => {
    const line = byIndex.get(index);
    if (!line) throw new Error(`${index}번 줄이 없습니다.`);
    if (line.intended_axis !== axis) {
      throw new Error(`${index}번 줄의 축이 요청과 다릅니다: ${line.intended_axis} ≠ ${axis}`);
    }
    return { index, intended_axis: axis, text: line.text.trim() };
  });
  return { scene_title: payload.scene_title.trim(), lines };
}

// ── 어미 쏠림 ──────────────────────────────────────────────────────────────
//
// 회상형 어미로 끝난 줄을 축별로 세어 분포를 낸다.
// 설계: voice-lab/docs/classification/embedding-design.md §5-0

const RETROSPECT_MARKERS = ["는데", "던데", "았었", "었었", "그랬", "곤 했"];

/** 문장 끝(부호를 뺀 마지막 6자)에 회상형 어미가 있는가. */
export function endsRetrospective(text) {
  const tail = String(text).replace(/[\s.,!?~…"'’”“]+$/, "").slice(-6);
  return RETROSPECT_MARKERS.some((marker) => tail.includes(marker));
}

/** 축별 `{ total, hits }` — 회상형 어미로 끝난 줄 수. 표만 내고 판정하지 않는다. */
export function retrospectByAxis(flat, axisIds) {
  return Object.fromEntries(axisIds.map((axis) => {
    const lines = flat.filter((item) => item.axis === axis);
    const hits = lines.filter((item) => endsRetrospective(item.text)).length;
    return [axis, { total: lines.length, hits }];
  }));
}

// ── 집계 ───────────────────────────────────────────────────────────────────

/** 검사 결과를 사람이 볼 표로 접는다. 판정하지 않고 세기만 한다. */
export function summarizeDraft(scripts, lexicon, axisIds) {
  const flat = scripts.flatMap((script) => script.lines.map((line) => ({
    id: `${script.id}:${line.index}`, axis: line.intended_axis, text: line.text, script: script.id,
  })));
  const byAxis = Object.fromEntries(axisIds.map((axis) => [axis, 0]));
  const leaks = [];
  for (const item of flat) {
    byAxis[item.axis] = (byAxis[item.axis] ?? 0) + 1;
    const flags = checkLeakage(item.text, lexicon);
    if (flags.lexicon.length || flags.bracket) leaks.push({ ...item, flags });
  }
  const lengths = flat.map((item) => item.text.length);
  return {
    scripts: scripts.length,
    lines: flat.length,
    by_axis: byAxis,
    leaks,
    retrospect: retrospectByAxis(flat, axisIds),
    duplicates: nearDuplicates(flat),
    length: lengths.length
      ? { min: Math.min(...lengths), max: Math.max(...lengths), mean: lengths.reduce((a, b) => a + b, 0) / lengths.length }
      : null,
    flat,
  };
}

export const DRAFT_ENDPOINTS = { openai: OPENAI_RESPONSES_ENDPOINT, gemini: GEMINI_CHAT_ENDPOINT };
