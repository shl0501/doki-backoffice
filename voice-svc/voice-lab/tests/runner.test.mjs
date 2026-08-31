// 러너의 판단만 시험한다 — 자식도 네트워크도 뜨지 않는다.
// 프로토콜: voice-lab/docs/generation/runner-protocol.md

import assert from "node:assert/strict";
import test from "node:test";

import {
  buildPipelineArgs, buildSnapshot, candidateAssetName, clipReviewAssetName,
  mapResultToStatus, pendingCandidateUploads, pendingClipReviewUploads,
  validateBaseOverrideFlags, validateConfigSet, withCandidateAssets, withClipReviewAssets,
} from "../runner/runner-lib.mjs";

const SETS = ["1ai", "3ai", "smoke"];

test("설정 세트 검증: 경로 조작·공백·모르는 세트를 자식이 뜨기 전에 막는다", () => {
  assert.equal(validateConfigSet("1ai", SETS), "1ai");
  assert.equal(validateConfigSet("smoke", SETS), "smoke");

  // 설정 세트 이름은 파일 경로가 되는 자리라 형식 검사가 먼저 돈다.
  assert.throws(() => validateConfigSet("../evil", SETS), /형식/);
  assert.throws(() => validateConfigSet("a b", SETS), /형식/);
  assert.throws(() => validateConfigSet("1ai/../../etc", SETS), /형식/);
  assert.throws(() => validateConfigSet("", SETS), /형식/);
  assert.throws(() => validateConfigSet(null, SETS), /형식/);

  // 형식은 맞지만 이 기계에 없는 세트.
  assert.throws(() => validateConfigSet("9ai", SETS), /없는 설정 세트/);
  assert.throws(() => validateConfigSet("1ai", []), /없는 설정 세트/);
});

test("새 런은 --config과 러너가 정한 --run-id로 돈다", () => {
  assert.deepEqual(
    buildPipelineArgs({ config_set: "1ai", flags: null, run_id: "20260819-101010" }, "/cfg/pipeline-config.1ai.json"),
    ["--config=/cfg/pipeline-config.1ai.json", "--run-id=20260819-101010"],
  );
});

test("재개는 --resume만 준다 — 설정은 그 런의 state가 들고 있다", () => {
  assert.deepEqual(
    buildPipelineArgs({ config_set: "1ai", flags: { resume: "20260818-090000" }, run_id: "20260818-090000" }, "/cfg/x.json"),
    ["--resume=20260818-090000"],
  );
});

test("후보 선택 플래그가 그대로 옮겨진다 — 0도 살아 있다", () => {
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1", select_candidate: 2 } }, "/cfg/x.json"),
    ["--resume=r1", "--select-candidate=2"],
  );
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1", select_candidate: 0 } }, "/cfg/x.json"),
    ["--resume=r1", "--select-candidate=0"],
  );
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1", auto_select: true } }, "/cfg/x.json"),
    ["--resume=r1", "--auto-select"],
  );
  // null·false는 "안 보냈다"는 뜻이다 — 플래그를 만들지 않는다.
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1", select_candidate: null, auto_select: false, rebuild_axis: null } }, "/cfg/x.json"),
    ["--resume=r1"],
  );
});

test("축 재생성은 모드가 있을 때만 --rebuild-mode를 얹는다", () => {
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1", rebuild_axis: "wistful,sad", rebuild_mode: "reclone" } }, "/cfg/x.json"),
    ["--resume=r1", "--rebuild-axis=wistful,sad", "--rebuild-mode=reclone"],
  );
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1", rebuild_axis: "sad" } }, "/cfg/x.json"),
    ["--resume=r1", "--rebuild-axis=sad"],
  );
});

test("새 런에도 --auto-select는 함께 간다 (Stage 2 후보 선택)", () => {
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: null, auto_select: true }, run_id: "20260819-101010" }, "/cfg/c.json"),
    ["--config=/cfg/c.json", "--run-id=20260819-101010", "--auto-select"],
  );
});

test("base 오버라이드는 새 런에만 argv로 옮겨진다 — 재개는 state가 재적용한다", () => {
  assert.deepEqual(
    buildPipelineArgs({
      config_set: "anyvoice", run_id: "20260820-101010",
      flags: { base_reference_id: "abc123DEF", voice_actor_name: "새성우" },
    }, "/cfg/pipeline-config.anyvoice.json"),
    [
      "--config=/cfg/pipeline-config.anyvoice.json", "--run-id=20260820-101010",
      "--base-reference-id=abc123DEF", "--voice-actor-name=새성우",
    ],
  );
  // 재개 잡에 같은 flags가 남아 있어도 argv에는 붙지 않는다.
  assert.deepEqual(
    buildPipelineArgs({
      flags: { resume: "20260820-101010", base_reference_id: "abc123DEF", voice_actor_name: "새성우" },
    }, "/cfg/x.json"),
    ["--resume=20260820-101010"],
  );
});

test("base 오버라이드 flags의 형식 검사 — 자식이 뜨기 전에 접는다", () => {
  assert.deepEqual(validateBaseOverrideFlags({}), { referenceId: null, actorName: null });
  assert.deepEqual(validateBaseOverrideFlags(null), { referenceId: null, actorName: null });
  assert.deepEqual(
    validateBaseOverrideFlags({ base_reference_id: "abc-123_DEF", voice_actor_name: "3-ai" }),
    { referenceId: "abc-123_DEF", actorName: "3-ai" },
  );
  assert.throws(() => validateBaseOverrideFlags({ base_reference_id: "한글" }), /base_reference_id/);
  assert.throws(() => validateBaseOverrideFlags({ base_reference_id: "a b" }), /base_reference_id/);
  assert.throws(() => validateBaseOverrideFlags({ base_reference_id: "a".repeat(129) }), /base_reference_id/);
  assert.throws(() => validateBaseOverrideFlags({ base_reference_id: 42 }), /base_reference_id/);
  assert.throws(() => validateBaseOverrideFlags({ voice_actor_name: "a=b" }), /voice_actor_name/);
  assert.throws(() => validateBaseOverrideFlags({ voice_actor_name: "  " }), /voice_actor_name/);
});

test("클립 결정 경로는 옵션으로만 argv에 붙는다", () => {
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1" } }, "/cfg/x.json", { decisionsPath: "/state/r1/clip-decisions.json" }),
    ["--resume=r1", "--clip-decisions=/state/r1/clip-decisions.json"],
  );
  assert.deepEqual(
    buildPipelineArgs({ flags: { resume: "r1" } }, "/cfg/x.json", { decisionsPath: null }),
    ["--resume=r1"],
  );
});

test("종료 상태: state.json이 진실이고 종료코드는 거부권이다", () => {
  assert.equal(mapResultToStatus({ status: "done" }, 0), "done");
  assert.equal(mapResultToStatus({ status: "awaiting_user" }, 0), "awaiting_user");
  assert.equal(mapResultToStatus({ status: "needs_attention" }, 0), "needs_attention");

  // 0으로 끝났어도 상태가 없거나 모르는 값이면 failed다.
  assert.equal(mapResultToStatus(null, 0), "failed");
  assert.equal(mapResultToStatus(undefined, 0), "failed");
  assert.equal(mapResultToStatus({}, 0), "failed");
  assert.equal(mapResultToStatus({ status: "running" }, 0), "failed");
  assert.equal(mapResultToStatus({ status: "cancelled" }, 0), "failed");

  // 종료코드가 0이 아니면 state가 뭐라 하든 실패다.
  assert.equal(mapResultToStatus({ status: "done" }, 1), "failed");
  assert.equal(mapResultToStatus({ status: "awaiting_user" }, 137), "failed");
  assert.equal(mapResultToStatus(null, 1), "failed");
});

test("스냅샷: state는 그대로 싣고 로그에서 키만 지운다", () => {
  const state = { run_id: "20260819-101010", status: "running", budget: { tts_calls: 3 } };
  const snapshot = buildSnapshot({
    state,
    budgetCaps: { tts_calls: 400, voice_design_requests: 6, model_creates: 20 },
    logLines: [
      "[calibration] TTS 3회",
      "Authorization: Bearer fake-fish-key-0001",
      "openai 키는 fake-openai-key-0002 였다",
    ],
    secrets: ["fake-fish-key-0001", "fake-openai-key-0002"],
  });

  assert.deepEqual(snapshot.state, state, "state는 손대지 않는다");
  assert.deepEqual(snapshot.budget_caps, { tts_calls: 400, voice_design_requests: 6, model_creates: 20 });
  assert.ok(!snapshot.log_tail.includes("fake-fish-key-0001"), "Fish 키가 DB로 새면 안 된다");
  assert.ok(!snapshot.log_tail.includes("fake-openai-key-0002"), "OpenAI 키도 마찬가지다");
  assert.equal(snapshot.log_tail.split("\n").length, 3, "줄 수는 보존된다");
  assert.ok(snapshot.log_tail.includes("[calibration] TTS 3회"));
  assert.ok(snapshot.log_tail.includes("[REDACTED]"));
});

test("스냅샷 기본값: 아직 state가 없어도 계약 모양은 유지된다", () => {
  assert.deepEqual(buildSnapshot({ secrets: [] }), { state: null, budget_caps: null, log_tail: "" });
});

// ── 후보 청취 자산 ──────────────────────────────────────────────────────────

const AWAITING = {
  run_id: "20260819-101010", status: "awaiting_user",
  design: {
    rounds: 2,
    candidates: [
      { index: 0, path: "D:\runs\r\design\candidates\round-2\cand-0.wav" },
      { index: 1, path: "D:\runs\r\design\candidates\round-2\cand-1.wav" },
    ],
  },
};

test("후보 자산 이름에 라운드 번호가 들어간다", () => {
  assert.equal(candidateAssetName(AWAITING, { index: 1 }), "design-round-2-cand-1.wav");
  assert.equal(candidateAssetName({}, { index: 0 }), "design-round-1-cand-0.wav");
});

test("올릴 후보: path 있는 후보만, 이미 올린 것은 뺀다", () => {
  assert.deepEqual(pendingCandidateUploads(AWAITING), [
    { name: "design-round-2-cand-0.wav", path: AWAITING.design.candidates[0].path },
    { name: "design-round-2-cand-1.wav", path: AWAITING.design.candidates[1].path },
  ]);
  const uploaded = { "design-round-2-cand-0.wav": "generation-jobs/j/design-round-2-cand-0.wav" };
  assert.deepEqual(pendingCandidateUploads(AWAITING, uploaded).map((entry) => entry.name),
    ["design-round-2-cand-1.wav"]);
  assert.deepEqual(pendingCandidateUploads(null), [], "state가 없으면 올릴 것도 없다");
  assert.deepEqual(pendingCandidateUploads({ design: { candidates: [{ index: 0 }] } }), [],
    "path 없는 후보는 못 올린다");
});

test("스냅샷용 state 사본: 올라간 후보에만 object_key가 달리고 원본은 그대로다", () => {
  const uploaded = { "design-round-2-cand-1.wav": "generation-jobs/j/design-round-2-cand-1.wav" };
  const augmented = withCandidateAssets(AWAITING, uploaded);
  assert.equal(augmented.design.candidates[0].object_key, undefined, "안 올라간 후보는 키가 없다");
  assert.equal(augmented.design.candidates[1].object_key, "generation-jobs/j/design-round-2-cand-1.wav");
  assert.equal(AWAITING.design.candidates[1].object_key, undefined, "원본 state는 변형하지 않는다");
  assert.equal(augmented.status, "awaiting_user", "나머지 필드는 보존된다");
  assert.equal(withCandidateAssets(AWAITING, {}), AWAITING, "올린 게 없으면 원본 그대로");
  assert.equal(withCandidateAssets(null, uploaded), null, "state 없음도 그대로 통과");
});

// ── 클립 리뷰 청취 자산 ─────────────────────────────────────────────────────

const REVIEWING = {
  run_id: "20260820-101010", status: "awaiting_user",
  review: { stage: "clips", pending: ["sad"] },
  emotions: {
    sad: {
      passed_clips: [
        { id: "sad-s0-a0", path: "D:\\runs\\r\\emotions\\sad\\clips\\sad-s0-a0.mp3", cosine: 0.8 },
        { id: "sad-s1-a1", path: "D:\\runs\\r\\emotions\\sad\\clips\\sad-s1-a1.mp3", cosine: 0.75 },
      ],
    },
    happy: { passed_clips: [{ id: "happy-s0-a0", path: "D:\\x\\happy-s0-a0.mp3" }] },
  },
};

test("클립 자산: 검토 대기 축의 클립만, mp3 타입으로, 이미 올린 것은 뺀다", () => {
  assert.equal(clipReviewAssetName({ id: "sad-s0-a0" }), "clip-sad-s0-a0.mp3");
  assert.deepEqual(pendingClipReviewUploads(REVIEWING), [
    { name: "clip-sad-s0-a0.mp3", path: REVIEWING.emotions.sad.passed_clips[0].path, type: "audio/mpeg" },
    { name: "clip-sad-s1-a1.mp3", path: REVIEWING.emotions.sad.passed_clips[1].path, type: "audio/mpeg" },
  ], "happy는 pending에 없으니 올리지 않는다");
  const uploaded = { "clip-sad-s0-a0.mp3": "generation-jobs/j/clip-sad-s0-a0.mp3" };
  assert.deepEqual(pendingClipReviewUploads(REVIEWING, uploaded).map((entry) => entry.name),
    ["clip-sad-s1-a1.mp3"]);
  assert.deepEqual(pendingClipReviewUploads({ status: "running" }), [], "검토 멈춤이 아니면 올릴 것도 없다");
  assert.deepEqual(pendingClipReviewUploads(null), []);
});

test("클립 자산 스냅샷 사본: 검토 축의 올라간 클립에만 object_key, 원본 불변", () => {
  const uploaded = { "clip-sad-s1-a1.mp3": "generation-jobs/j/clip-sad-s1-a1.mp3" };
  const augmented = withClipReviewAssets(REVIEWING, uploaded);
  assert.equal(augmented.emotions.sad.passed_clips[0].object_key, undefined);
  assert.equal(augmented.emotions.sad.passed_clips[1].object_key, "generation-jobs/j/clip-sad-s1-a1.mp3");
  assert.equal(augmented.emotions.happy, REVIEWING.emotions.happy, "pending 밖 축은 참조 그대로");
  assert.equal(REVIEWING.emotions.sad.passed_clips[1].object_key, undefined, "원본 불변");
  assert.equal(withClipReviewAssets(REVIEWING, {}), REVIEWING, "올린 게 없으면 원본 그대로");
  assert.equal(withClipReviewAssets({ status: "running" }, uploaded).status, "running", "검토 멈춤이 아니면 그대로");
});
