// 축 재생성의 순수 로직 검사 — 네트워크·파일 없이 돈다.
//
// 지키는 불변식: **재생성은 아무것도 지우지 않는다**. 아카이브가 기록을
// 통째로 보존하는지, 세대가 폴더·클립 id를 갈라 다른 세대 산출물·측정 캐시와 충돌하지
// 않는지를 고정한다.

import test from "node:test";
import assert from "node:assert/strict";
import { join, sep } from "node:path";

import { archiveEmotionRecord, emotionClipId, emotionStageDir, prepareReclone } from "../generation/rebuild.mjs";
import { resolveConfigPath } from "../generation/run-state.mjs";

// ── 세대 폴더·클립 id ──────────────────────────────────────────────────────

test("1세대는 접미 없는 기존 레이아웃을 쓴다", () => {
  assert.equal(emotionStageDir("/runs/r1", "sad"), ["", "runs", "r1", "emotions", "sad"].join(sep));
  assert.equal(emotionClipId("sad", 1, 0, 2), "sad-s0-a2");
});

test("2세대부터 폴더와 클립 id가 갈라진다", () => {
  assert.equal(
    emotionStageDir("/runs/r1", "sad", 2),
    ["", "runs", "r1", "emotions", "sad", "g2"].join(sep),
  );
  assert.equal(emotionClipId("sad", 2, 0, 2), "sad-g2-s0-a2");
  assert.notEqual(emotionClipId("sad", 2, 0, 2), emotionClipId("sad", 1, 0, 2));
});

// ── 아카이브 (재수집 ②) ────────────────────────────────────────────────────

function stateWith(record) {
  return { emotions: { sad: record } };
}

test("아카이브: 기존 기록이 사유·시각과 함께 history로 통째 보존되고 세대가 오른다", () => {
  const state = stateWith({
    passed_clips: [{ id: "sad-s0-a0" }], attempts: [{ clip: "sad-s0-a0" }],
    tts_used: 40, reference_id: "ref-old", final_gate: { passed: true },
  });
  const { generation, archived } = archiveEmotionRecord(state, "sad", "사람 재생성 지시");
  assert.equal(archived, true);
  assert.equal(generation, 2);

  const archivedRecord = state.emotions_history.sad[0];
  assert.equal(archivedRecord.reference_id, "ref-old", "기록이 사라지지 않는다");
  assert.equal(archivedRecord.generation, 1);
  assert.equal(archivedRecord.archive_reason, "사람 재생성 지시");
  assert.ok(archivedRecord.archived_at);

  const fresh = state.emotions.sad;
  assert.equal(fresh.generation, 2);
  assert.equal(fresh.reference_id, null);
  assert.deepEqual(fresh.passed_clips, []);
  assert.equal(fresh.tts_used, 0, "축별 TTS 예산은 세대마다 새로 센다");
});

test("아카이브 반복: 세대가 계속 오르고 history가 쌓인다", () => {
  const state = stateWith({ passed_clips: [], attempts: [], tts_used: 1, reference_id: "r1", final_gate: null });
  archiveEmotionRecord(state, "sad", "1차");
  state.emotions.sad.reference_id = "r2";
  const { generation } = archiveEmotionRecord(state, "sad", "2차");
  assert.equal(generation, 3);
  assert.equal(state.emotions_history.sad.length, 2);
  assert.deepEqual(state.emotions_history.sad.map((r) => r.reference_id), ["r1", "r2"]);
});

test("아카이브: 빈 축(기록 없음)은 아카이브 없이 1세대 빈 판만 놓는다", () => {
  const state = stateWith(null);
  const { generation, archived } = archiveEmotionRecord(state, "sad", "이유");
  assert.equal(archived, false);
  assert.equal(generation, 1);
  assert.equal(state.emotions_history?.sad, undefined);
});

// ── 재클론 준비 (사다리 ①) ─────────────────────────────────────────────────

function recordWithFlat() {
  return {
    passed_clips: [{ id: "c0" }, { id: "c1" }, { id: "c2" }, { id: "c3" }],
    attempts: [
      { clip: "c0", passed: true, emotion: "ok" },
      { clip: "c1", passed: true, emotion: "flat" },   // flat이지만 통과한 클립
      { clip: "c2", passed: true, emotion: "flat" },
      { clip: "c3", passed: true, emotion: "ok" },
      { clip: "x9", passed: false, emotion: "flat" },  // 애초에 탈락한 클립 — 제외 대상 아님
    ],
    tts_used: 30, reference_id: "ref-old", final_gate: { passed: false },
    pending_version: 3, reclone_left: 0, excluded: [],
  };
}

test("재클론: flat 통과 클립만 제외하고 클론·게이트를 되돌린다 — 재료는 유지", () => {
  const record = recordWithFlat();
  const result = prepareReclone(record);
  assert.equal(result.ok, true);
  assert.deepEqual(result.excluded, ["c1", "c2"]);
  assert.equal(result.remaining, 2);
  assert.deepEqual(record.excluded, ["c1", "c2"]);
  assert.equal(record.reference_id, null);
  assert.equal(record.final_gate, null);
  assert.equal("pending_version" in record, false, "새 클론은 새 버전을 받는다");
  assert.equal("reclone_left" in record, false, "사람이 연 새 사이클 — 재시도 예산 리프레시");
  assert.deepEqual(record.passed_clips.map((c) => c.id), ["c0", "c1", "c2", "c3"], "창고는 그대로 — 제외 목록으로만 거른다");
});

test("재클론: 제외할 flat 클립이 없으면 거부하고 재수집을 안내한다", () => {
  const record = recordWithFlat();
  record.attempts = record.attempts.map((a) => ({ ...a, emotion: "ok" }));
  const result = prepareReclone(record);
  assert.equal(result.ok, false);
  assert.match(result.reason, /재수집/);
  assert.equal(record.reference_id, "ref-old", "거부 시 기록을 건드리지 않는다");
});

test("재클론: flat 제외 후 남는 재료가 2개 미만이면 거부한다", () => {
  const record = recordWithFlat();
  record.attempts = record.attempts.map((a) =>
    a.clip === "c0" || a.clip === "c1" || a.clip === "c2" ? { ...a, emotion: "flat" } : a);
  const result = prepareReclone(record);
  assert.equal(result.ok, false);
  assert.match(result.reason, /남는 클립 1개/);
});

test("재클론: 이미 제외된 클립은 다시 세지 않는다 — 같은 명령 반복이 안전하다", () => {
  const record = recordWithFlat();
  prepareReclone(record);
  const again = prepareReclone(record);
  assert.equal(again.ok, false, "새로 제외할 것이 없으니 거부");
  assert.deepEqual(record.excluded, ["c1", "c2"], "제외 목록이 불어나지 않는다");
});

test("재클론: 기록이 없는 축은 거부한다", () => {
  assert.equal(prepareReclone(null).ok, false);
});

// ── 설정 경로 결정 ──────────────────────────────────────────────────────────

test("재개(--resume)는 --config가 없으면 그 런이 시작한 설정을 쓴다", async () => {
  const loadStateFn = async (runId) => {
    assert.equal(runId, "r-3ai");
    const configRoot = sep === "/" ? "/repo/voice-lab" : "C:\\repo\\voice-lab";
    return { config_path: join(configRoot, "pipeline-config.3ai.json") };
  };
  const configRoot = sep === "/" ? "/repo/voice-lab" : "C:\\repo\\voice-lab";
  const defaultPath = join(configRoot, "generation", "config", "pipeline-config.1ai.json");
  const path = await resolveConfigPath({ resume: "r-3ai" }, { loadStateFn, defaultPath, configRoot });
  assert.equal(path, join(configRoot, "generation", "config", "pipeline-config.3ai.json"));
});

test("명시적 --config는 재개여도 그대로 존중한다", async () => {
  const loadStateFn = async () => { throw new Error("state를 읽으면 안 된다"); };
  const cwd = sep === "/" ? "/repo" : "C:\\repo";
  const configRoot = join(cwd, "voice-lab");
  const path = await resolveConfigPath(
    { resume: "r-3ai", config: join("voice-lab", "pipeline-config.3ai.json") },
    { loadStateFn, cwd, configRoot },
  );
  assert.equal(path, join(configRoot, "generation", "config", "pipeline-config.3ai.json"));
});

test("config_path가 없는 state는 기본 설정 경로를 사용한다", async () => {
  assert.equal(await resolveConfigPath({}, { defaultPath: "/d/pipeline-config.1ai.json" }), "/d/pipeline-config.1ai.json");
  assert.equal(
    await resolveConfigPath({ resume: "r-old" }, { loadStateFn: async () => ({}), defaultPath: "/d/pipeline-config.1ai.json" }),
    "/d/pipeline-config.1ai.json",
  );
});
