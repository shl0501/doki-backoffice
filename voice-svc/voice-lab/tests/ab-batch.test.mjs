// 배치 A/B의 순수 부분 — 짝짓기·블라인드 배정·기록 가르기·CLI·대본 생성·합본 인자.

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { promisify } from "node:util";

import {
  buildGenerationJobs,
  chooseBlindMapping,
  chooseBlindMappings,
  evaluationCsv,
} from "../evaluation/ab/run.mjs";
import { numberOption, parseRouterCli, usageText } from "../evaluation/ab/cli.mjs";
import { buildConcatArgs } from "../lib/ffmpeg-client.mjs";
import { MANIFEST_CALL_FIELDS, markdownSummary, splitCallRecord } from "../lib/run-record.mjs";
import {
  buildScriptGenerationRequest,
  requestScriptGeneration,
  SCRIPT_EMOTION_TARGETS,
  validateGeneratedScript,
} from "../lib/script-generation.mjs";

const execFileAsync = promisify(execFile);

// 세트의 프로필 이름들. reference_id는 배치가 다루지 않는다.
const PROFILE_IDS = ["neutral", "happy", "sad", "angry"];

// ── CLI ─────────────────────────────────────────────────────────────────────

test("CLI는 equals와 분리된 옵션을 모두 처리한다", () => {
  const args = parseRouterCli([
    "--set=3-ai",
    "--repeat",
    "2",
    "--dry-run",
    "--classify-only",
    "--generate-script",
  ]);
  assert.equal(args.set, "3-ai");
  assert.equal(args.repeat, "2");
  assert.equal(args["dry-run"], true);
  assert.equal(args["classify-only"], true);
  assert.equal(args["generate-script"], true);
});

test("지원하지 않는 옵션은 명시적인 오류를 반환한다", () => {
  assert.throws(() => parseRouterCli(["--profiles=x.json"]), /--set/);
  assert.throws(() => parseRouterCli(["--config=y.json"]), /백엔드/);
  assert.throws(() => parseRouterCli(["--nope=1"]), /알 수 없는 옵션/);
});

test("지원 중단 실험 플래그는 허용 목록에서 제외된다", () => {
  for (const gone of [
    "--no-cues-for-non-neutral",
    "--bright-as-neutral",
    "--subdued-as-neutral",
    "--subdued-as-intense",
    "--neutral-as-subdued",
    "--slightly-non-neutral-cues",
  ]) {
    assert.throws(() => parseRouterCli([gone]), /알 수 없는 옵션/, gone);
  }
});

test("숫자 옵션은 범위 밖·정수 아님·상한 초과를 거부한다", () => {
  assert.equal(numberOption({}, "repeat", 1, 1, 10, { integer: true }), 1, "없으면 기본값");
  assert.equal(numberOption({ repeat: "3" }, "repeat", 1, 1, 10, { integer: true }), 3, "문자열도 숫자로");

  assert.throws(() => numberOption({ repeat: "0" }, "repeat", 1, 1, 10, { integer: true }), /repeat/);
  assert.throws(() => numberOption({ repeat: "11" }, "repeat", 1, 1, 10, { integer: true }), /repeat/);
  assert.throws(() => numberOption({ repeat: "2.5" }, "repeat", 1, 1, 10, { integer: true }), /repeat/);
  assert.throws(() => numberOption({ repeat: "abc" }, "repeat", 1, 1, 10, { integer: true }), /repeat/);

  // top_p는 0을 경계에서 제외한다.
  assert.equal(numberOption({ "top-p": "0.4" }, "top-p", 0.7, 0, 1, { exclusiveMin: true }), 0.4);
  assert.throws(() => numberOption({ "top-p": "0" }, "top-p", 0.7, 0, 1, { exclusiveMin: true }), /top-p/);
  // temperature는 0을 허용한다 (경계 포함).
  assert.equal(numberOption({ temperature: "0" }, "temperature", 0.7, 0, 1), 0);
});

test("도움말은 제품 API 주소·옵션·이 저장소의 8788 serve와의 구분을 담는다", () => {
  const text = usageText({ defaultServer: "http://127.0.0.1:8787", defaultSet: "1-ai" });
  assert.match(text, /voice-lab\/tools\/run-ab-batch\.mjs/);
  assert.match(text, /pnpm\.cmd serve/, "pnpm.cmd serve가 8788 백오피스 백엔드임을 구분한다");
  assert.match(text, /--set <name>/);
  assert.match(text, /127\.0\.0\.1:8787/);
  assert.doesNotMatch(text, /server\/bin\/run-router\.mjs/);
  assert.doesNotMatch(text, /--profiles|--config/);

  // 평가 TTS는 이 프로세스가 Fish를 직접 부른다 — 키는 이 저장소 .env다.
  assert.match(text, /FISH_AUDIO_API_KEY/);
  assert.match(text, /GET \/tts\/recipe/);
  assert.doesNotMatch(text, /--tts-via/);
  assert.doesNotMatch(text, /this tool holds no Fish key/);
});

test("--tts-via는 더 이상 옵션이 아니다", () => {
  assert.throws(() => parseRouterCli(["--tts-via=direct"]), /알 수 없는 옵션/);
});

// ── A/B 짝짓기 ──────────────────────────────────────────────────────────────

test("A/B 생성 작업은 줄 순서대로 baseline 원문과 routed cue 문장을 사용한다", () => {
  const lines = [
    { index: 0, text: "첫 줄.", annotated_text: "[happy] 첫 줄.", selected_profile_id: "happy" },
    { index: 1, text: "둘째 줄.", annotated_text: "[sad] 둘째 줄.", selected_profile_id: "sad" },
  ];
  const jobs = buildGenerationJobs(lines, PROFILE_IDS, "neutral", { A: "baseline", B: "routed" });
  assert.deepEqual(
    jobs.map(({ letter, line_index, profile_id, text }) => ({ letter, line_index, profile_id, text })),
    [
      { letter: "A", line_index: 0, profile_id: "neutral", text: "첫 줄." },
      { letter: "B", line_index: 0, profile_id: "happy", text: "[happy] 첫 줄." },
      { letter: "A", line_index: 1, profile_id: "neutral", text: "둘째 줄." },
      { letter: "B", line_index: 1, profile_id: "sad", text: "[sad] 둘째 줄." },
    ],
  );
});

test("생성 작업은 성우를 이름으로만 고른다 — reference_id·prosody를 들지 않는다", () => {
  const jobs = buildGenerationJobs(
    [{ index: 0, text: "줄.", annotated_text: "[sad] 줄.", selected_profile_id: "sad" }],
    PROFILE_IDS, "neutral", { A: "baseline", B: "routed" },
  );
  for (const job of jobs) {
    assert.ok(!("reference_id" in job), "reference_id는 실리지 않는다");
    assert.ok(!("prosody" in job), "prosody는 실리지 않는다");
    // 분류 결과에서 파생되는 필드도 싣지 않는다.
    assert.ok(!("classified_profile_id" in job));
    assert.ok(!("cues_applied" in job));
  }
});

test("세트에 없는 성우를 고른 분류 결과는 거부한다", () => {
  assert.throws(
    () => buildGenerationJobs(
      [{ index: 2, text: "줄.", annotated_text: "[x] 줄.", selected_profile_id: "excited" }],
      PROFILE_IDS, "neutral", { A: "baseline", B: "routed" },
    ),
    /줄 2/,
  );
  assert.throws(
    () => buildGenerationJobs([], PROFILE_IDS, "없는-baseline", { A: "baseline", B: "routed" }),
    /baseline/,
  );
});

// ── 블라인드 봉인 ───────────────────────────────────────────────────────────

test("블라인드 매핑과 평가 CSV는 정답을 노출하지 않는다", () => {
  assert.deepEqual(chooseBlindMapping(() => 0), { A: "baseline", B: "routed" });
  assert.deepEqual(chooseBlindMapping(() => 1), { A: "routed", B: "baseline" });
  // 정답 전체를 넘겨줘도 CSV로는 한 글자도 새지 않는다.
  const csv = evaluationCsv(chooseBlindMappings(2, () => 0), 2);
  assert.match(csv, /A-01\.mp3/);
  assert.match(csv, /A-02\.mp3/);
  assert.doesNotMatch(csv, /A_condition|baseline|routed/);
});

test("블라인드 매핑은 반복마다 새로 뽑는다", () => {
  let call = 0;
  const alternating = () => (call++ % 2);
  const mappings = chooseBlindMappings(4, alternating);

  assert.deepEqual(mappings.map((m) => m.repetition), [1, 2, 3, 4]);
  assert.deepEqual(mappings.map((m) => m.A), ["baseline", "routed", "baseline", "routed"]);
  for (const mapping of mappings) {
    assert.notEqual(mapping.A, mapping.B, "한 회차 안에서 A와 B는 달라야 한다");
  }

  // 반복 1회도 매핑 한 건을 반환한다.
  assert.deepEqual(chooseBlindMappings(1, () => 0), [{ repetition: 1, A: "baseline", B: "routed" }]);

  for (const bad of [0, -1, 1.5, "2", undefined]) {
    assert.throws(() => chooseBlindMappings(bad), /반복 횟수/, String(bad));
  }
});

test("반복별 매핑은 그대로 생성 작업의 조건이 된다", () => {
  const lines = [{ index: 0, text: "줄.", annotated_text: "[sad] 줄.", selected_profile_id: "sad" }];
  const mappings = chooseBlindMappings(2, (() => { let n = 0; return () => n++; })());
  const perRepetition = mappings.map((mapping) =>
    buildGenerationJobs(lines, PROFILE_IDS, "neutral", mapping)
      .filter((job) => job.letter === "A")
      .map((job) => job.condition));

  // 1회차 A와 2회차 A는 서로 다른 조건이 된다.
  assert.deepEqual(perRepetition, [["baseline"], ["routed"]]);
});

// ── 런 기록 (계약 8필드) ────────────────────────────────────────────────────

test("호출 기록은 매니페스트 항목과 증거 한 줄로 갈린다", () => {
  const job = { letter: "B", condition: "routed", line_index: 0, profile_id: "sad", text: "[sad] 줄." };
  const { entry, evidence } = splitCallRecord(1, job, {
    status: "passed",
    output: "…/segments/B/01/line-001.mp3",
    started_at: "2026-08-09T00:00:00.000Z",
    request: { text: "[sad] 줄.", set: "1-ai", profile_id: "sad", temperature: 0.3 },
    bytes: 1234,
    sha256: "deadbeef",
    probe: { duration_seconds: 1.5 },
  });

  // 매니페스트에는 채점 도구가 읽는 것만 남는다.
  assert.deepEqual(Object.keys(entry).sort(), [
    "condition", "letter", "line_index", "output", "profile_id", "repetition", "status",
  ]);
  for (const key of Object.keys(entry)) {
    assert.ok(MANIFEST_CALL_FIELDS.includes(key), `${key}는 매니페스트 계약에 없다`);
  }

  // 측정값을 빠뜨리지 않고 증거에 보존한다.
  assert.equal(evidence.request.text, "[sad] 줄.");
  assert.equal(evidence.sha256, "deadbeef");
  assert.deepEqual(evidence.probe, { duration_seconds: 1.5 });
  assert.equal(evidence.started_at, "2026-08-09T00:00:00.000Z");

  // 증거는 매니페스트와 이어붙일 열쇠를 스스로 들고 있다.
  assert.deepEqual(
    { repetition: evidence.repetition, letter: evidence.letter, line_index: evidence.line_index },
    { repetition: 1, letter: "B", line_index: 0 },
  );

  // 조건·성우는 증거로 새지 않는다 — 매니페스트 한 곳에만 있다.
  assert.equal(evidence.condition, undefined);
  assert.equal(evidence.profile_id, undefined);
});

test("실패한 호출도 보낸 요청을 증거로 남긴다", () => {
  const job = { letter: "A", condition: "baseline", line_index: 3, profile_id: "neutral" };
  const { entry, evidence } = splitCallRecord(2, job, {
    status: "failed",
    output: "…/line-004.mp3",
    request: { text: "줄.", set: "1-ai", profile_id: "neutral" },
    error: { name: "Error", message: "502", status: 502 },
  });
  assert.equal(entry.status, "failed");
  assert.deepEqual(entry.error, { name: "Error", message: "502", status: 502 });
  assert.equal(evidence.request.profile_id, "neutral");
  assert.equal(evidence.error, undefined, "error는 매니페스트 쪽에만 남는다");
});

test("요약 문구는 조건에 따라 다음 할 일을 다르게 안내한다", () => {
  const base = {
    started_at: "2026-08-10T00:00:00.000Z",
    lines: [{ index: 0 }, { index: 1 }],
    repetitions: 1,
    planned_fish_calls: 4,
    classifier: { model: "gpt-5.6-luna" },
    results: [{ status: "passed" }, { status: "passed" }, { status: "failed" }],
  };

  const passed = markdownSummary({ ...base, status: "passed" });
  assert.match(passed, /Successful Fish calls: 2/, "실패한 호출은 세지 않는다");
  assert.match(passed, /evaluation\.csv/);
  assert.doesNotMatch(passed, /baseline|routed/, "요약에도 정답이 새지 않는다");

  const classified = markdownSummary({ ...base, status: "classified_only" });
  assert.match(classified, /annotated-script\.txt/, "Fish를 안 돌린 런은 분류 검토를 안내한다");
  assert.doesNotMatch(classified, /evaluation\.csv/);
});

// ── 대본 생성 ───────────────────────────────────────────────────────────────

function validGeneratedScript() {
  return {
    title: "마지막 통화",
    summary: "한 통화 안에서 다양한 감정이 이어지는 장면",
    lines: SCRIPT_EMOTION_TARGETS.map((intended_emotion, index) => ({
      index,
      intended_emotion,
      text: `테스트 대사 ${index + 1}.`,
    })),
  };
}

test("script generation request uses low reasoning and strict structured output", () => {
  const request = buildScriptGenerationRequest("gpt-5.6-luna", "친밀한 통화 장면");
  const input = JSON.parse(request.input);
  assert.equal(request.model, "gpt-5.6-luna");
  assert.deepEqual(request.reasoning, { effort: "low" });
  assert.equal(request.store, false);
  assert.equal(request.text.format.type, "json_schema");
  assert.equal(request.text.format.strict, true);
  assert.equal(request.text.format.schema.properties.lines.minItems, SCRIPT_EMOTION_TARGETS.length);
  assert.equal(input.brief, "친밀한 통화 장면");
  assert.deepEqual(input.targets.map((item) => item.emotion), SCRIPT_EMOTION_TARGETS);
});

test("generated script validation preserves the exact target order and rejects cue tags", () => {
  const valid = validGeneratedScript();
  const result = validateGeneratedScript(valid);
  assert.equal(result.lines.length, SCRIPT_EMOTION_TARGETS.length);
  assert.deepEqual(result.lines.map((line) => line.intended_emotion), SCRIPT_EMOTION_TARGETS);

  const tagged = validGeneratedScript();
  tagged.lines[3].text = "[happy] 태그가 들어간 대사";
  assert.throws(() => validateGeneratedScript(tagged), /3/);

  const wrongEmotion = validGeneratedScript();
  wrongEmotion.lines[5].intended_emotion = "neutral";
  assert.throws(() => validateGeneratedScript(wrongEmotion), /5/);

  const missing = validGeneratedScript();
  missing.lines.pop();
  assert.throws(() => validateGeneratedScript(missing), new RegExp(String(SCRIPT_EMOTION_TARGETS.length)));
});

test("script generation retries one invalid model response", async () => {
  let calls = 0;
  const client = {
    responses: {
      create: async () => {
        calls += 1;
        return {
          id: `generated-${calls}`,
          status: "completed",
          model: "gpt-5.6-luna",
          output_text: calls === 1 ? "not-json" : JSON.stringify(validGeneratedScript()),
          usage: { input_tokens: 20, output_tokens: 40 },
        };
      },
    },
  };
  const result = await requestScriptGeneration({ client, model: "gpt-5.6-luna", brief: "친밀한 통화 장면" });
  assert.equal(calls, 2);
  assert.equal(result.title, "마지막 통화");
  assert.equal(result.lines.length, SCRIPT_EMOTION_TARGETS.length);
});

// ── 합본 ────────────────────────────────────────────────────────────────────

test("FFmpeg 결합 인자는 문장 사이마다 120ms 무음을 추가한다", () => {
  const args = buildConcatArgs(["one.mp3", "two.mp3", "three.mp3"], "out.mp3");
  assert.equal(args.filter((item) => item === "anullsrc=r=44100:cl=mono").length, 2);
  assert.ok(args.some((item) => item.includes("concat=n=5:v=0:a=1[out]")));
  assert.equal(args.at(-1), "out.mp3");
  assert.ok(args.includes("0.12"), "줄 사이 무음은 0.12초다");
});

test("FFmpeg는 두 MP3 사이에 무음을 넣은 결합 파일을 실제로 생성한다", async (t) => {
  const directory = await mkdtemp(join(tmpdir(), "fish-ab-batch-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const first = join(directory, "first.mp3");
  const second = join(directory, "second.mp3");
  const combined = join(directory, "combined.mp3");
  for (const [path, frequency] of [[first, 440], [second, 660]]) {
    await execFileAsync("ffmpeg", [
      "-hide_banner", "-loglevel", "error", "-f", "lavfi",
      "-i", `sine=frequency=${frequency}:duration=0.2`,
      "-ar", "44100", "-ac", "1", "-b:a", "128k", path,
    ], { windowsHide: true });
  }
  await execFileAsync("ffmpeg", buildConcatArgs([first, second], combined), { windowsHide: true });
  const { stdout } = await execFileAsync("ffprobe", [
    "-v", "error", "-show_entries", "format=duration",
    "-of", "default=noprint_wrappers=1:nokey=1", combined,
  ], { encoding: "utf8", windowsHide: true });
  const duration = Number(stdout.trim());
  assert.ok(duration >= 0.5 && duration <= 0.7, `unexpected combined duration: ${duration}`);
});
