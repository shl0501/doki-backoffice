// DB·S3·네트워크 없이 런 카탈로그의 공개 표면과 필수 설정을 검사한다.

import assert from "node:assert/strict";
import test from "node:test";

import { createPgCatalog } from "../store/pg-catalog.mjs";
import { createPgVoiceLedger } from "../store/pg-voices.mjs";
import { assertStorageConfig, storageEngine } from "../store/catalog.mjs";

// pg 풀도 S3 클라이언트도 첫 사용까지 미뤄지므로 DB 없이 만들어진다.
// `createObjectStore`는 S3_BUCKET만 즉시 검사한다 — 이름 하나만 주고 붙지는 않는다.
test("카탈로그가 run 읽기와 쓰기를 함께 소유한다", () => {
  const pg = createPgCatalog({ S3_BUCKET: "surface-only" });
  const surface = Object.keys(pg).filter((key) => typeof pg[key] === "function").sort();
  assert.deepEqual(surface, [
    "cancelGenerationJob", "claimGenerationJob", "enqueueGenerationJob", "getAnswerKey", "getBlind",
    "getCalls", "getGenerationJob", "getLines", "getOutputs", "getRun", "getScores",
    "listGenerationJobs", "listRuns", "saveBlindMappings", "saveCallAudio", "saveEvaluations", "saveGenerationJobAsset",
    "saveGenerationJobState", "saveOutput", "saveProsodySegments", "saveSpeakerScores",
    "saveStudioSession", "streamObject",
    "upsertCall", "upsertRun",
  ], "카탈로그가 노출하는 함수 목록 — voice-events·model-results 는 Voice 제작 원장(pg-voices)으로 갔다");
  assert.equal(pg.engine, "pg", "engine 문자열은 GET /health의 storage 필드로 나간다");
});

// Voice 제작 원장은 별도 모듈이다 — 풀도 첫 사용까지 미뤄지므로 DB 없이 만들어진다.
test("Voice 원장이 제작·검수·draft·발행 이력의 읽기와 쓰기를 소유한다", () => {
  const ledger = createPgVoiceLedger({});
  const surface = Object.keys(ledger).filter((key) => typeof ledger[key] === "function").sort();
  assert.deepEqual(surface, [
    "addBaseline", "auditionTarget", "beginPublication", "completePublication", "createVoice", "failPublication",
    "getBaseline", "getPublication", "getVoice", "listVoices", "markRetired", "prepareRetirement", "publishedSnapshot",
    "registerCandidates", "retryablePublication", "reviewModel", "saveDraft", "updateModel", "upsertEmotion",
    "withPublicationLock",
  ]);
});

test("저장 엔진은 pg 하나이고, 빠진 설정 이름을 담아 던진다", () => {
  assert.equal(storageEngine(), "pg");
  assert.throws(() => assertStorageConfig({}), /DATABASE_URL, S3_BUCKET/);
  assert.throws(() => assertStorageConfig({ DATABASE_URL: "postgres://x" }), /S3_BUCKET/);
  assert.throws(() => assertStorageConfig({ S3_BUCKET: "b" }), /DATABASE_URL/);
  assert.doesNotThrow(() => assertStorageConfig({ DATABASE_URL: "postgres://x", S3_BUCKET: "b" }));
});
