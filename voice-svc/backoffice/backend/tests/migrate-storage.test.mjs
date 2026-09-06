import assert from "node:assert/strict";
import test from "node:test";

import { GENERATION_JOB_PREFIX, TABLES, encodeColumn, mergeObjectRows, migrationMode } from "../commands/migrate-storage.mjs";

test("마이그레이션은 기본 dry-run이고 쓰기는 명시해야 한다", () => {
  assert.equal(migrationMode([]), "dry-run");
  assert.equal(migrationMode(["--execute"]), "execute");
  assert.equal(migrationMode(["--verify-only"]), "verify");
  assert.throws(() => migrationMode(["--execute", "--verify-only"]), /함께 사용할 수 없습니다/);
});

test("객체 매니페스트는 키를 중복 제거하고 크기 충돌을 막는다", () => {
  assert.deepEqual(mergeObjectRows([
    { object_key: "runs/b.mp3", bytes: 2 },
    { object_key: "runs/a.mp3", bytes: "1" },
    { object_key: "runs/a.mp3", bytes: 1 },
    { object_key: null, bytes: 3 },
  ]), [
    { key: "runs/a.mp3", bytes: 1 },
    { key: "runs/b.mp3", bytes: 2 },
  ]);
  assert.throws(() => mergeObjectRows([
    { object_key: "runs/a.mp3", bytes: 1 },
    { object_key: "runs/a.mp3", bytes: 2 },
  ]), /서로 다른 크기/);
});

test("이관 테이블 목록은 생성 잡 메일함을 포함한다", () => {
  assert.ok(TABLES.includes("generation_jobs"));
  assert.ok(TABLES.includes("generation_runners"));
  // Voice 제작 원장 — 부모 → 자식 순서라야 FK 를 만족한다.
  const ledger = ["voices", "voice_baselines", "voice_emotions", "voice_emotion_models", "voice_drafts", "voice_draft_emotions", "voice_publications"];
  assert.deepEqual(TABLES.filter((table) => ledger.includes(table)), ledger);
  assert.equal(GENERATION_JOB_PREFIX, "generation-jobs/");
});

test("json 컬럼은 배열도 객체도 JSON 문자열로 되돌려 싣는다", () => {
  assert.equal(encodeColumn(["a", "b"], true), '["a","b"]');
  assert.equal(encodeColumn({ resume: true }, true), '{"resume":true}');
  assert.equal(encodeColumn(null, true), null);
  assert.deepEqual(encodeColumn(["a"], false), ["a"]);
});
