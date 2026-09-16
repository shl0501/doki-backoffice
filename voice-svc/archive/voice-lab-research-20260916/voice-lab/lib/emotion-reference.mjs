// 외부 감정 음성 코퍼스에서 기준 수치를 뽑는 순수 함수들 — 파일 이름 파싱,
// 짝 만들기, 기술통계, 짝 차이 집계. 파일 읽기·음향 측정은 호출자가 한다.
// 방법론과 결과 표: voice-lab/docs/emotion/reference.md

/**
 * 코퍼스 어댑터는 파일 이름 하나를 공통 메타데이터로 바꾼다.
 *
 *   { speaker, emotion, intensity, text_id, take }
 *
 * `text_id`가 같은 항목끼리 같은 대사로 보고 짝을 맺는다.
 */

/** RAVDESS 감정 코드. 03=happy처럼 파일 이름 세 번째 칸에 박혀 있다. */
const RAVDESS_EMOTIONS = {
  "01": "neutral", "02": "calm", "03": "happy", "04": "sad",
  "05": "angry", "06": "fearful", "07": "disgust", "08": "surprised",
};

const RAVDESS_INTENSITY = { "01": "normal", "02": "strong" };

/**
 * RAVDESS 파일 이름 → 메타데이터.
 * `03-01-06-01-02-01-12.wav`
 *  │  │  │  │  │  │  └ 배우 01~24 (홀수 남 / 짝수 여)
 *  │  │  │  │  │  └ 반복 01~02
 *  │  │  │  │  └ 문장 01~02 (배우 전원이 같은 두 문장을 읽는다)
 *  │  │  │  └ 강도 01 보통 / 02 강함 (neutral은 01뿐)
 *  │  │  └ 감정
 *  │  └ 발화 채널 01=speech
 *  └ 양식 03=audio-only
 * 규칙에 맞지 않는 이름은 null을 돌려준다.
 */
export function parseRavdessFilename(filename) {
  const base = String(filename).replace(/\.wav$/i, "");
  const parts = base.split("-");
  if (parts.length !== 7) return null;
  const [modality, channel, emotion, intensity, statement, repetition, actor] = parts;
  if (modality !== "03" || channel !== "01") return null;      // 음성만. 영상·노래는 안 쓴다
  if (!RAVDESS_EMOTIONS[emotion] || !RAVDESS_INTENSITY[intensity]) return null;
  return {
    speaker: `actor${actor}`,
    emotion: RAVDESS_EMOTIONS[emotion],
    intensity: RAVDESS_INTENSITY[intensity],
    text_id: `s${statement}`,
    take: repetition,
    gender: Number(actor) % 2 === 1 ? "M" : "F",
  };
}

/**
 * 코퍼스 등록부. `neutral_label`은 중립 짝의 기준이 되는 감정 이름이고,
 * 이 값이 없는 코퍼스는 중립 기준 짝 차이를 만들 수 없다.
 */
export const CORPUS_ADAPTERS = {
  ravdess: {
    id: "ravdess",
    language: "en",
    parse: parseRavdessFilename,
    neutral_label: "neutral",
    license: "CC BY-NC-SA 4.0",
    source: "https://zenodo.org/records/1188976",
    note: "배우 24명이 고정된 두 문장을 8감정 2강도로 연기. 병렬 수록.",
  },
};

/** 측정에 쓰는 음향 지표. prosody_check.py의 출력 필드 이름을 그대로 쓴다. */
export const REFERENCE_FEATURES = [
  "f0_median_hz",       // 각성의 대표 지표
  "f0_std_st",          // 억양 기복
  "f0_range_st",
  "intensity_mean_db",  // 라우드니스
  "intensity_range_db",
  "hnr_mean_db",        // 목소리의 거칢
  "voiced_rate_hz",     // 발화 속도 근사
  "jitter_local_pct",   // 주기 간 F0 흔들림 (%)
  "shimmer_local_pct",  // 주기 간 진폭 흔들림 (%)
  "alpha_ratio_db",     // 고/저주파 에너지비 — 음(−)일수록 어두운 음색
  "hammarberg_db",      // Ltas 최대준위 차 — 양(+)일수록 어두운 음색
];

/** 각성 판정에 쓰는 세 지표 — emotion-gate.mjs의 AROUSAL_CUES와 같은 필드다. */
export const AROUSAL_FEATURES = ["f0_median_hz", "intensity_mean_db", "voiced_rate_hz"];

// ─────────────────────────────────────────────────────────────── 짝 만들기

/**
 * 같은 화자·같은 대사·같은 회차에서 중립 ↔ 감정 짝을 맺는다.
 *
 * @param entries [{ id, ...메타데이터 }]
 * @returns { pairs, unpaired, neutral_count }
 *   pairs: [{ emotion, intensity, key, neutral_id, target_id }]
 *
 * pairKeys가 같은 중립이 없는 항목은 짝을 만들지 않고 unpaired로 뺀다.
 */
export function buildNeutralPairs(entries, { neutralLabel = "neutral", pairKeys = ["speaker", "text_id", "take"] } = {}) {
  const keyOf = (entry) => pairKeys.map((k) => entry[k]).join("|");
  const neutrals = new Map();
  for (const entry of entries) {
    if (entry.emotion === neutralLabel) neutrals.set(keyOf(entry), entry);
  }
  const pairs = [];
  const unpaired = [];
  for (const entry of entries) {
    if (entry.emotion === neutralLabel) continue;
    const key = keyOf(entry);
    const neutral = neutrals.get(key);
    if (!neutral) { unpaired.push({ id: entry.id, key, reason: "짝이 될 중립이 없다" }); continue; }
    pairs.push({
      emotion: entry.emotion, intensity: entry.intensity ?? null,
      key, neutral_id: neutral.id, target_id: entry.id,
    });
  }
  return { pairs, unpaired, neutral_count: neutrals.size };
}

/**
 * 반복 녹음짝 — pairKeys(기본: 화자·감정·강도·문장)가 같은 항목끼리 take 순으로
 * 정렬해 인접한 둘씩 묶는다. 홀수로 남은 하나는 unpaired로 뺀다.
 *
 * @returns { pairs: [{emotion, intensity, key, a_id, b_id}], unpaired }
 */
export function buildRepetitionPairs(entries, { pairKeys = ["speaker", "emotion", "intensity", "text_id"] } = {}) {
  const keyOf = (entry) => pairKeys.map((k) => entry[k]).join("|");
  const groups = new Map();
  for (const entry of entries) {
    const key = keyOf(entry);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(entry);
  }
  const pairs = [];
  const unpaired = [];
  for (const [key, group] of groups) {
    if (group.length < 2) { unpaired.push({ key, ids: group.map((g) => g.id) }); continue; }
    const sorted = [...group].sort((a, b) => String(a.take).localeCompare(String(b.take)));
    for (let index = 0; index + 1 < sorted.length; index += 2) {
      pairs.push({
        emotion: sorted[index].emotion, intensity: sorted[index].intensity ?? null,
        key, a_id: sorted[index].id, b_id: sorted[index + 1].id,
      });
    }
    if (sorted.length % 2 === 1) unpaired.push({ key, ids: [sorted[sorted.length - 1].id] });
  }
  return { pairs, unpaired };
}

/**
 * 반복짝의 |차이| 분포를 지표별로 요약한다. 두 측정 중 하나라도 ok가 아니면 건너뛴다.
 *
 * @param pairs        buildRepetitionPairs 출력
 * @param measurements Map(id → prosody_check 행)
 * @returns { [feature]: { n, median_abs, p75_abs, mad } }
 */
export function repetitionNoiseFloor(pairs, measurements, features = REFERENCE_FEATURES) {
  const absDiffs = {};
  for (const pair of pairs) {
    const a = measurements.get(pair.a_id);
    const b = measurements.get(pair.b_id);
    if (!a?.ok || !b?.ok) continue;
    for (const feature of features) {
      if (!Number.isFinite(a[feature]) || !Number.isFinite(b[feature])) continue;
      (absDiffs[feature] ??= []).push(Math.abs(a[feature] - b[feature]));
    }
  }
  const floor = {};
  for (const feature of features) {
    const values = absDiffs[feature] ?? [];
    floor[feature] = values.length ? {
      n: values.length,
      median_abs: round(median(values)),
      p75_abs: round(quantile(values, 0.75)),
      mad: round(mad(values)),
    } : { n: 0 };
  }
  return floor;
}

// ─────────────────────────────────────────────────────────────── 기술통계

export function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = sorted.length >> 1;
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export function quantile(values, p) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const pos = (sorted.length - 1) * p;
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  return lo === hi ? sorted[lo] : sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}

/** 중앙값 절대편차 — median(|v − median(values)|). */
export function mad(values) {
  const m = median(values);
  if (m === null) return null;
  return median(values.map((v) => Math.abs(v - m)));
}

/**
 * 두쪽 정확 부호검정 — 차이의 부호가 반반인지 검정한다. 0인 차이는 세지 않는다.
 * n이 약 1,000을 넘으면 0.5^n이 배정도에서 언더플로한다.
 *
 * @returns { p, n, positive }
 */
export function signTestP(differences) {
  const nonzero = differences.filter((d) => Number.isFinite(d) && d !== 0);
  const n = nonzero.length;
  if (!n) return { p: 1, n: 0, positive: 0 };
  const positive = nonzero.filter((d) => d > 0).length;
  const k = Math.min(positive, n - positive);
  // P(X ≤ k)를 직접 더하고 두쪽이므로 ×2, 1에서 자른다.
  let term = Math.pow(0.5, n);   // pmf(0)
  let tail = term;
  for (let i = 1; i <= k; i += 1) {
    term = term * (n - i + 1) / i;
    tail += term;
  }
  return { p: Math.min(1, 2 * tail), n, positive };
}

// ────────────────────────────────────────────────────────── 짝 차이 집계

/**
 * 짝마다 (감정 − 중립)을 지표별로 빼고 감정·강도별로 모은다.
 *
 * @param pairs        buildNeutralPairs의 출력
 * @param measurements Map(id → prosody_check 행) — 호출자가 채운다
 * @param features     볼 지표 목록
 * @returns Map("<emotion>|<intensity>" → { emotion, intensity, diffs, pairs })
 *
 * 값이 유한하지 않은 짝은 그 지표에서만 빠지므로 지표마다 n이 다를 수 있다.
 */
export function pairedDifferences(pairs, measurements, features = REFERENCE_FEATURES) {
  const buckets = new Map();
  for (const pair of pairs) {
    const target = measurements.get(pair.target_id);
    const neutral = measurements.get(pair.neutral_id);
    if (!target?.ok || !neutral?.ok) continue;
    const bucketKey = `${pair.emotion}|${pair.intensity ?? "-"}`;
    if (!buckets.has(bucketKey)) {
      buckets.set(bucketKey, { emotion: pair.emotion, intensity: pair.intensity ?? null, diffs: {}, pairs: 0 });
    }
    const bucket = buckets.get(bucketKey);
    bucket.pairs += 1;
    for (const feature of features) {
      const a = target[feature];
      const b = neutral[feature];
      if (!Number.isFinite(a) || !Number.isFinite(b)) continue;
      (bucket.diffs[feature] ??= []).push(a - b);
    }
  }
  return buckets;
}

/**
 * 버킷 하나를 지표별로 요약한다 — n·중앙값·q25·q75·MAD·부호 일치율·부호 방향·p값.
 */
export function summarizeBucket(bucket, features = REFERENCE_FEATURES) {
  const perFeature = {};
  for (const feature of features) {
    const diffs = bucket.diffs[feature] ?? [];
    if (!diffs.length) { perFeature[feature] = { n: 0 }; continue; }
    const test = signTestP(diffs);
    perFeature[feature] = {
      n: diffs.length,
      median: round(median(diffs)),
      q25: round(quantile(diffs, 0.25)),
      q75: round(quantile(diffs, 0.75)),
      mad: round(mad(diffs)),
      // 다수 부호 쪽으로 움직인 짝의 비율(0.5~1). 0인 차이는 분모에서 빠진다.
      sign_rate: round(test.n ? Math.max(test.positive, test.n - test.positive) / test.n : null, 3),
      sign_direction: test.positive * 2 > test.n ? 1 : test.positive * 2 < test.n ? -1 : 0,
      p_sign: round(test.p, 6),
    };
  }
  return { emotion: bucket.emotion, intensity: bucket.intensity, pairs: bucket.pairs, per_feature: perFeature };
}

function round(value, digits = 3) {
  return Number.isFinite(value) ? Number(value.toFixed(digits)) : null;
}

/**
 * 7축 ↔ 코퍼스 감정 이름. 대응이 없는 축은 null이고 대리 감정으로 채우지 않는다.
 * 빈자리의 취급: voice-lab/docs/emotion/reference.md
 */
export const AXIS_TO_CORPUS_EMOTION = {
  ravdess: {
    neutral: "neutral",
    happy: "happy",
    sad: "sad",
    angry: "angry",
    anxious: "fearful",
    affectionate: null,
    wistful: null,
  },
};

/** 대응 감정이 null인 축 목록. 리포트가 이 목록을 그대로 싣는다. */
export function axesWithoutReference(corpusId) {
  const map = AXIS_TO_CORPUS_EMOTION[corpusId] ?? {};
  return Object.entries(map).filter(([, value]) => !value).map(([axis]) => axis);
}
