// 감정 대본, 서명, held-out, 인수 대본의 순수 불변식 검사.
// 호출자가 파일 내용과 cue·감정 어휘를 주입한다. 운율 스트레스 대본은 짧고 판정
// 가능한 어미를 요구하는 별도 자산 계약을 사용한다.
// 임계의 출처: voice-lab/docs/generation/pipeline-design.md §8

export const SEC_PER_CHAR = 0.12;   // 초/글자 추정치
export const MARGINAL_CHARS = 45;   // 경고선(글자 수)

/** 대괄호 태그 제거 + trim. */
export function plainText(text) {
  return String(text ?? "").replaceAll(/\[[^\]]*\]/g, "").trim();
}

/** 발화 글자수 — 태그 제외, 공백 포함. 길이 임계값도 이 단위를 쓴다. */
export function speechCharCount(text) {
  return plainText(text).length;
}

export function estimateSeconds(text, secPerChar = SEC_PER_CHAR) {
  return speechCharCount(text) * secPerChar;
}

/** 대괄호 안 토큰들. `[a][b]텍스트` → ["a","b"]. */
export function extractCueTags(text) {
  return [...String(text ?? "").matchAll(/\[([^\]]*)\]/g)].map((match) => match[1].trim());
}

/** 비교용 정규화 — 태그·문장부호·공백 제거. */
export function normalizeForCompare(text) {
  return plainText(text).replaceAll(/[^\p{L}\p{N}]/gu, "");
}

export function commonPrefixChars(a, b) {
  const na = normalizeForCompare(a);
  const nb = normalizeForCompare(b);
  let index = 0;
  while (index < na.length && index < nb.length && na[index] === nb[index]) index += 1;
  return index;
}

/** 문자 2-gram Dice 계수 (0~1). */
export function bigramDice(a, b) {
  const grams = (text) => {
    const normalized = normalizeForCompare(text);
    const set = new Set();
    for (let index = 0; index < normalized.length - 1; index += 1) set.add(normalized.slice(index, index + 2));
    return set;
  };
  const setA = grams(a);
  const setB = grams(b);
  if (!setA.size || !setB.size) return 0;
  let shared = 0;
  for (const gram of setA) if (setB.has(gram)) shared += 1;
  return (2 * shared) / (setA.size + setB.size);
}

/**
 * 근접 중복 스캔. entries: [{ source, axis, index, text }]
 * source: "script" | "signature" | "held-out"
 * 완전 동일이거나 정규화 공통 접두 > maxPrefixChars이거나 Dice ≥ maxDice인 쌍만 낸다.
 * held-out끼리는 비교하지 않는다.
 */
function findNearDuplicates(entries, { maxPrefixChars = 4, maxDice = 0.35 } = {}) {
  const findings = [];
  for (let i = 0; i < entries.length; i += 1) {
    for (let j = i + 1; j < entries.length; j += 1) {
      const a = entries[i];
      const b = entries[j];
      if (a.source === "held-out" && b.source === "held-out") continue;
      const exact = normalizeForCompare(a.text) === normalizeForCompare(b.text)
        && normalizeForCompare(a.text).length > 0;
      const prefix = commonPrefixChars(a.text, b.text);
      const dice = bigramDice(a.text, b.text);
      if (!exact && prefix <= maxPrefixChars && dice < maxDice) continue;
      findings.push({
        a: { source: a.source, axis: a.axis, index: a.index, text: a.text },
        b: { source: b.source, axis: b.axis, index: b.index, text: b.text },
        exact, prefix_chars: prefix, dice: Number(dice.toFixed(3)),
      });
    }
  }
  return findings;
}

/** 규칙 목록 — 테스트가 "알려진 경고 종류"를 이 표에서 읽는다. */
export const LINT_RULES = {
  "axis-set":                  { severity: "error",   desc: "대본의 축 목록이 감정 7축과 정확히 일치해야 한다" },
  "line-count":                { severity: "error",   desc: "축마다 정확히 정해진 줄 수(기본 8)여야 한다" },
  "line-too-short":            { severity: "error",   desc: "추정 발화가 최소 클립 길이(5초=42자)에 못 미친다" },
  "line-length-marginal":      { severity: "warning", desc: "45자 미만 — 경고선 아래" },
  "embedded-cue-in-line":      { severity: "error",   desc: "대본 줄에 대괄호 태그" },
  "signature-too-short":       { severity: "error",   desc: "서명 추정 발화가 완화 하한(3초=25자) 미만" },
  "signature-embedded-cue":    { severity: "warning", desc: "서명에 태그가 내장돼 있다" },
  "unknown-cue-tag":           { severity: "error",   desc: "태그가 cue allowlist 밖" },
  "unbalanced-bracket":        { severity: "error",   desc: "대괄호 짝 불일치" },
  "duplicate-line":            { severity: "error",   desc: "정규화 후 완전 동일한 줄" },
  "held-out-overlap":          { severity: "error",   desc: "held-out 검증 대본과 겹침" },
  "near-duplicate-cross-axis": { severity: "warning", desc: "축이 다른 두 줄이 근접 중복" },
  "near-duplicate-same-axis":  { severity: "warning", desc: "같은 축 안에서 근접 중복" },
  "near-duplicate-signature":  { severity: "warning", desc: "서명과 대본 줄이 근접 중복" },
};

function finding(rule, where, detail) {
  return { rule, severity: LINT_RULES[rule].severity, ...where, detail };
}

function bracketBalanced(text) {
  let depth = 0;
  for (const char of String(text ?? "")) {
    if (char === "[") depth += 1;
    if (char === "]") { depth -= 1; if (depth < 0) return false; }
  }
  return depth === 0;
}

/**
 * 감정 루프 재료 일괄 검사.
 *
 * @param assets { script: {lines:{axis:[…]}}, signatures: {axis: 문자열|배열}|null, heldOut: [문자열] }
 * @param options 어휘·임계 주입 — emotionIds·cueAllowlist는 호출자가 준다
 * @returns { errors, warnings, stats }
 */
export function lintEmotionLoopAssets({ script, signatures, heldOut }, {
  emotionIds, cueAllowlist = [], minClipSeconds = 5, signatureMinSeconds = 3,
  expectedLines = 8, maxPrefixChars = 4, maxDice = 0.35,
  secPerChar = SEC_PER_CHAR, marginalChars = MARGINAL_CHARS,
} = {}) {
  if (!Array.isArray(emotionIds) || !emotionIds.length) throw new Error("emotionIds를 주입해야 합니다.");
  const findings = [];
  const lines = script?.lines ?? {};

  // 축 집합
  const got = Object.keys(lines).sort();
  const want = [...emotionIds].sort();
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    findings.push(finding("axis-set", {}, `대본 축 [${got.join(",")}] ≠ 기대 [${want.join(",")}]`));
  }

  const entries = [];
  for (const axis of Object.keys(lines)) {
    const axisLines = lines[axis] ?? [];
    if (axisLines.length !== expectedLines) {
      findings.push(finding("line-count", { axis }, `${axisLines.length}줄 (기대 ${expectedLines})`));
    }
    axisLines.forEach((text, index) => {
      entries.push({ source: "script", axis, index, text });
      const chars = speechCharCount(text);
      const seconds = chars * secPerChar;
      if (seconds < minClipSeconds) {
        findings.push(finding("line-too-short", { axis, index, text },
          `${chars}자 ≈ ${seconds.toFixed(1)}초 < 하한 ${minClipSeconds}초 (${Math.ceil(minClipSeconds / secPerChar)}자 필요)`));
      } else if (chars < marginalChars) {
        findings.push(finding("line-length-marginal", { axis, index, text },
          `${chars}자 — ${marginalChars}자 미만 대역에서 5초 미달이 실측됨`));
      }
      if (/[[\]]/.test(text)) {
        findings.push(finding("embedded-cue-in-line", { axis, index, text }, "대본 줄에 대괄호"));
      }
    });
  }

  for (const [axis, signature] of Object.entries(signatures ?? {})) {
    if (!signature) continue;
    const text = Array.isArray(signature) ? signature.join(" ") : signature;
    entries.push({ source: "signature", axis, index: 0, text });
    if (!bracketBalanced(text)) {
      findings.push(finding("unbalanced-bracket", { axis, text }, "서명의 대괄호 짝 불일치"));
    }
    const tags = extractCueTags(text);
    if (tags.length) {
      findings.push(finding("signature-embedded-cue", { axis, text }, `내장 태그: ${tags.join(", ")}`));
      for (const tag of tags) {
        if (cueAllowlist.length && !cueAllowlist.includes(tag)) {
          findings.push(finding("unknown-cue-tag", { axis, text }, `allowlist 밖 태그: ${tag}`));
        }
      }
    }
    const chars = speechCharCount(text);
    if (chars * secPerChar < signatureMinSeconds) {
      findings.push(finding("signature-too-short", { axis, text },
        `${chars}자 ≈ ${(chars * secPerChar).toFixed(1)}초 < 서명 완화 하한 ${signatureMinSeconds}초`));
    }
  }

  for (const [index, text] of (heldOut ?? []).entries()) {
    entries.push({ source: "held-out", axis: null, index, text });
  }

  for (const pair of findNearDuplicates(entries, { maxPrefixChars, maxDice })) {
    const sources = [pair.a.source, pair.b.source];
    const where = { a: pair.a, b: pair.b };
    const detail = `접두 ${pair.prefix_chars}자 · Dice ${pair.dice}${pair.exact ? " · 완전 동일" : ""}`;
    // 규칙 이름은 이 순서로 정한다: held-out 겹침 > 완전 중복 > 서명 > 같은 축 > 다른 축.
    if (sources.includes("held-out")) findings.push(finding("held-out-overlap", where, detail));
    else if (pair.exact) findings.push(finding("duplicate-line", where, detail));
    else if (sources.includes("signature")) findings.push(finding("near-duplicate-signature", where, detail));
    else if (pair.a.axis === pair.b.axis) findings.push(finding("near-duplicate-same-axis", where, detail));
    else findings.push(finding("near-duplicate-cross-axis", where, detail));
  }

  const scriptChars = entries.filter((entry) => entry.source === "script")
    .map((entry) => speechCharCount(entry.text)).sort((a, b) => a - b);
  return {
    errors: findings.filter((item) => item.severity === "error"),
    warnings: findings.filter((item) => item.severity === "warning"),
    stats: {
      axes: Object.keys(lines).length,
      script_lines: scriptChars.length,
      chars_min: scriptChars[0] ?? null,
      chars_max: scriptChars[scriptChars.length - 1] ?? null,
    },
  };
}

/**
 * 인수 대본(12문장) 검사 — 문장 수, 글자 수 범위, 대괄호 금지, 감정 어휘 금지,
 * 기존 대본과의 겹침.
 *
 * @param lines 문자열 배열
 * @param options.lexicon 금지할 감정 어휘 목록. 호출자가 주입한다
 *                        (`evaluation/analysis/axis-validation.mjs`의 `EMOTION_LEXICON`)
 * @param options.existingTexts 기존 대본 전부(겹침 검사 대상)
 */
export function lintAcceptanceScript(lines, {
  lexicon = [], existingTexts = [], expectedCount = 12,
  minChars = MARGINAL_CHARS, maxChars = 70, maxPrefixChars = 4, maxDice = 0.35,
} = {}) {
  const findings = [];
  if ((lines ?? []).length !== expectedCount) {
    findings.push({ rule: "count", severity: "error", detail: `${lines?.length ?? 0}문장 (기대 ${expectedCount})` });
  }
  const entries = (lines ?? []).map((text, index) => ({ source: "script", axis: "acceptance", index, text }));
  entries.forEach(({ text, index }) => {
    const chars = speechCharCount(text);
    if (chars < minChars || chars > maxChars) {
      findings.push({ rule: "length", severity: "error", index, text, detail: `${chars}자 (허용 ${minChars}~${maxChars})` });
    }
    if (/[[\]]/.test(text)) {
      findings.push({ rule: "bracket", severity: "error", index, text, detail: "대괄호 금지" });
    }
    const lowered = String(text).toLowerCase();
    const leaked = lexicon.filter((word) => lowered.includes(word));
    if (leaked.length) {
      findings.push({ rule: "emotion-lexicon", severity: "error", index, text, detail: `감정 어휘: ${leaked.join(", ")}` });
    }
  });
  const external = existingTexts.map((text, index) => ({ source: "held-out", axis: null, index, text }));
  for (const pair of findNearDuplicates([...entries, ...external], { maxPrefixChars, maxDice })) {
    findings.push({
      rule: pair.b.source === "held-out" || pair.a.source === "held-out" ? "overlap-existing" : "near-duplicate",
      severity: "error", a: pair.a, b: pair.b,
      detail: `접두 ${pair.prefix_chars}자 · Dice ${pair.dice}`,
    });
  }
  return { errors: findings.filter((item) => item.severity === "error"), warnings: [] };
}
