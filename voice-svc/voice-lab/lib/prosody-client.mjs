// 문미 억양 검사 공용 로직 — 파이프라인 게이트와 분석 도구가 함께 쓴다.
// F0 측정은 py/prosody_check.py(Praat), 기대 억양은 원문 종결 형태로 판단한다.
// 규칙의 범위와 임계: voice-lab/docs/emotion/audio-probe.md 부록 A

import { execFile } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

import { ensureDirectory } from "#shared";
import { assertVenvReady, readJsonl, writeJsonl } from "./embedding-client.mjs";

const execFileAsync = promisify(execFile);
const PY_DIR = join(dirname(fileURLToPath(import.meta.url)), "..", "py");

const WH_WORDS = ["뭐", "뭘", "무엇", "어디", "누구", "누가", "왜", "언제", "어떻게", "몇", "어느"];

// 원문 → 기대 억양 카테고리.
//   q-yn              yes/no 의문문 — 상승 기대
//   q-wh              의문사 의문문 — 판정하지 않는다
//   statement         평서문 — 하강 기대
//   statement-lenient -네/-지/-잖아/-나 봐/-자 평서문 — 가벼운 상승까지 허용
//   exclamation       느낌표 — 급상승만 위반
//   ambiguous / other 판정 대상 아님
export function expectationForText(text) {
  const trimmed = String(text ?? "").trim();
  if (/[.…]{3}$|…$/.test(trimmed)) return "ambiguous";
  if (trimmed.endsWith("?")) {
    return WH_WORDS.some((word) => trimmed.includes(word)) ? "q-wh" : "q-yn";
  }
  if (trimmed.endsWith("!")) {
    // 의문사가 섞였거나 의문 어미(-냐/-니/-까/-냐고/-라고/-나)로 끝나는 감탄문은 제외한다.
    if (WH_WORDS.some((word) => trimmed.includes(word))) return "ambiguous";
    if (/(냐|니|까|냐고|라고|나)!$/.test(trimmed)) return "ambiguous";
    return "exclamation";
  }
  if (trimmed.endsWith(".")) {
    // -ㄹ게 / -거든 / -는데·-은데·-인데로 끝나는 평서문은 판정 대상에서 뺀다.
    if (/(게|거든|[는은인]데)\.$/.test(trimmed)) return "ambiguous";
    // -네 / -지 / -잖아 / -나 봐·-가 봐 / -자로 끝나는 평서문은 한 단 완화한다.
    if (/(네|지|잖아|[나가] ?봐|자)\.$/.test(trimmed)) return "statement-lenient";
    return "statement";
  }
  return "other";
}

// 상승 판정에서 violation과 그 아래(soft·ok)를 가르는 세미톤 경계.
export const HARD_RISE_ST = 4.0;

/**
 * 기대 억양과 실측 컨투어 → ok | soft | violation.
 *
 *   q-yn              + fall·flat            → soft
 *   statement         + rise, Δ ≥ 4st        → violation / 그 미만은 soft
 *   statement-lenient + rise, Δ ≥ 4st        → violation / 그 미만은 ok
 *   exclamation       + rise, Δ ≥ 4st        → violation / 그 미만은 ok
 *   나머지                                    → ok
 */
export function judgeContour(expect, contour, deltaSt = null) {
  if (expect === "q-yn" && (contour === "fall" || contour === "flat")) return "soft";
  if (expect === "statement" && contour === "rise") {
    return deltaSt !== null && deltaSt >= HARD_RISE_ST ? "violation" : "soft";
  }
  if (expect === "statement-lenient" && contour === "rise") {
    return deltaSt !== null && deltaSt >= HARD_RISE_ST ? "violation" : "ok";
  }
  if (expect === "exclamation" && contour === "rise") {
    return deltaSt !== null && deltaSt >= HARD_RISE_ST ? "violation" : "ok";
  }
  return "ok";
}

// clips: [{id, wav}] → Map(id → {ok, contour, final_delta_st, ...})
export async function measureContours(clips, workDir, name = "prosody") {
  if (!clips.length) return new Map();
  await ensureDirectory(workDir);
  const inPath = join(workDir, `${name}.wavs.jsonl`);
  const outPath = join(workDir, `${name}.contours.jsonl`);
  await writeJsonl(inPath, clips.map(({ id, wav }) => ({ id, wav })));
  const python = await assertVenvReady();
  await execFileAsync(python, [join(PY_DIR, "prosody_check.py"), "--in", inPath, "--out", outPath], {
    windowsHide: true,
    timeout: 60_000 + 200 * clips.length,
    maxBuffer: 32 * 1024 * 1024,
    env: { ...process.env, PYTHONUTF8: "1" },
  });
  const rows = await readJsonl(outPath);
  return new Map(rows.map((row) => [row.id, row]));
}

/** prosodyGate가 실제로 판정하는 기대 카테고리. 나머지는 그대로 통과한다. */
export const JUDGED_EXPECTATIONS = ["q-yn", "statement", "statement-lenient", "exclamation"];

/**
 * 클립 하나의 억양 게이트. 판정 대상이 아니거나 측정이 실패하면 passed: true로
 * 돌려주고(`note: "unmeasured"`), violation일 때만 passed: false다.
 */

export async function prosodyGate({ id, wav, text }, workDir) {
  const expect = expectationForText(text);
  if (!JUDGED_EXPECTATIONS.includes(expect)) return { passed: true, expect, contour: null };
  const contours = await measureContours([{ id, wav }], workDir, id);
  const contour = contours.get(id);
  if (!contour?.ok) return { passed: true, expect, contour: null, note: "unmeasured" };
  const verdict = judgeContour(expect, contour.contour, contour.final_delta_st);
  return {
    passed: verdict !== "violation",
    expect,
    contour: contour.contour,
    final_delta_st: contour.final_delta_st,
    verdict,
  };
}
