// 2단계 발행의 상태 전이. 원장과 voice-svc 는 호출을 기록하는 스텁이다 — 네트워크·DB 없음.
// 고정하는 것: 호출 순서(begin → publish(키=publication.id) → complete), 4xx 는 failed, 5xx·연결 실패는
// pending 유지, retry 는 voice-svc 이력에서 같은 publication_id 를 먼저 찾는다.

import assert from "node:assert/strict";
import test from "node:test";

import { createVoicePublisher } from "../services/voice-publisher.mjs";

const VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111";
const PUBLICATION_ID = "dddddddd-4444-4444-8444-444444444444";
const PAYLOAD = { name: "v", baseline: {}, emotions: [], source: { publication_id: PUBLICATION_ID } };

function ledgerStub(overrides = {}) {
  const calls = [];
  const record = (name, value) => async (...args) => { calls.push([name, ...args]); return typeof value === "function" ? value(...args) : value; };
  const stub = {
    calls,
    beginPublication: record("beginPublication", { publication: { id: PUBLICATION_ID, voice_id: VOICE_ID, status: "pending", payload: PAYLOAD }, payload: PAYLOAD }),
    completePublication: record("completePublication", (id, response) => ({ publication: { id, version: response.version, voice_version_id: response.voice_version_id, published_at: "now" }, voice: { id: VOICE_ID, published_version: response.version } })),
    failPublication: record("failPublication", { id: PUBLICATION_ID, status: "failed" }),
    retryablePublication: record("retryablePublication", { id: PUBLICATION_ID, status: "pending" }),
    getPublication: record("getPublication", { id: PUBLICATION_ID, voice_id: VOICE_ID, status: "pending", payload: PAYLOAD }),
    prepareRetirement: record("prepareRetirement", { id: VOICE_ID, publication_status: "active" }),
    markRetired: record("markRetired", { id: VOICE_ID, publication_status: "inactive" }),
    ...overrides,
  };
  stub.withPublicationLock = overrides.withPublicationLock
    ?? record("withPublicationLock", async (_voiceId, work) => work(stub));
  return stub;
}

function upstreamError(status, body = "nope") {
  const error = new Error(`voice-svc ${status}: ${body}`);
  error.status = 502; error.upstream_status = status; error.upstream_body = body;
  return error;
}

test("성공: begin → publish(같은 키) → complete, 응답의 version 이 기록된다", async () => {
  const ledger = ledgerStub();
  const sent = [];
  const voiceSvc = { publish: async (id, payload, opts) => { sent.push([id, payload, opts]); return { voice_id: id, version: 3, voice_version_id: "vv", replayed: false }; } };
  const result = await createVoicePublisher({ ledger, voiceSvc }).publish(VOICE_ID, { expected_revision: 2, published_by: "me" });
  assert.deepEqual(ledger.calls.map((entry) => entry[0]), ["withPublicationLock", "beginPublication", "completePublication"]);
  assert.deepEqual(ledger.calls[1].slice(1), [VOICE_ID, { expected_revision: 2, published_by: "me" }]);
  assert.deepEqual(sent, [[VOICE_ID, PAYLOAD, { idempotencyKey: PUBLICATION_ID }]]);
  assert.equal(result.publication.version, 3);
  assert.equal(result.publication.replayed, false);
  assert.equal(result.voice.published_version, 3);
});

test("4xx: failed 로 닫고 502 + upstream_status·outcome=failed", async () => {
  const ledger = ledgerStub();
  const voiceSvc = { publish: async () => { throw upstreamError(400, "emotions must be a non-empty array"); } };
  await assert.rejects(createVoicePublisher({ ledger, voiceSvc }).publish(VOICE_ID), (error) => {
    assert.equal(error.status, 502);
    assert.equal(error.upstream_status, 400);
    assert.equal(error.outcome, "failed");
    assert.equal(error.publication_id, PUBLICATION_ID);
    return true;
  });
  assert.deepEqual(ledger.calls.map((entry) => entry[0]), ["withPublicationLock", "beginPublication", "failPublication"]);
});

test("5xx·연결 실패: pending 유지(retryable) 로 남기고 502 + outcome=pending", async () => {
  for (const thrown of [upstreamError(503), Object.assign(new Error("voice-svc unreachable"), { status: 502 })]) {
    const ledger = ledgerStub();
    const voiceSvc = { publish: async () => { throw thrown; } };
    await assert.rejects(createVoicePublisher({ ledger, voiceSvc }).publish(VOICE_ID), (error) => {
      assert.equal(error.status, 502);
      assert.equal(error.outcome, "pending");
      assert.equal(error.publication_id, PUBLICATION_ID);
      return true;
    });
    assert.deepEqual(ledger.calls.map((entry) => entry[0]), ["withPublicationLock", "beginPublication", "retryablePublication"]);
  }
});

test("원격 오류 뒤 원장이 이미 terminal 이면 fail/retry 409를 그대로 전달한다", async () => {
  for (const [thrown, method] of [[upstreamError(400), "failPublication"], [upstreamError(503), "retryablePublication"]]) {
    const conflict = Object.assign(new Error("publication is not pending"), { status: 409 });
    const ledger = ledgerStub({ [method]: async () => { throw conflict; } });
    const voiceSvc = { publish: async () => { throw thrown; } };
    await assert.rejects(createVoicePublisher({ ledger, voiceSvc }).publish(VOICE_ID), (error) => error === conflict);
  }
});

test("retry: voice-svc 이력에 같은 publication_id 가 있으면 원격을 다시 부르지 않고 로컬만 닫는다", async () => {
  const ledger = ledgerStub();
  let published = 0;
  const voiceSvc = {
    published: async () => ({ publication_status: "active", versions: [{ id: "vv-old", version: 1, source: { publication_id: "other" } }, { id: "vv-9", version: 2, source: { publication_id: PUBLICATION_ID } }] }),
    publish: async () => { published += 1; return {}; },
  };
  const result = await createVoicePublisher({ ledger, voiceSvc }).retry(VOICE_ID, PUBLICATION_ID);
  assert.equal(published, 0);
  assert.equal(result.publication.version, 2);
  assert.equal(result.publication.replayed, true);
  assert.deepEqual(ledger.calls.map((entry) => entry[0]), ["withPublicationLock", "getPublication", "completePublication"]);
});

test("retry: 이력에 없으면(404 포함) 같은 payload·키를 다시 보낸다; pending 이 아니면 409", async () => {
  const ledger = ledgerStub();
  const sent = [];
  const voiceSvc = {
    published: async () => { throw upstreamError(404, "voice not found"); },
    publish: async (id, payload, opts) => { sent.push([payload, opts]); return { version: 1, voice_version_id: "vv" }; },
  };
  const publisher = createVoicePublisher({ ledger, voiceSvc });
  const result = await publisher.retry(VOICE_ID, PUBLICATION_ID);
  assert.deepEqual(sent, [[PAYLOAD, { idempotencyKey: PUBLICATION_ID }]]);
  assert.equal(result.publication.version, 1);

  const done = createVoicePublisher({ ledger: ledgerStub({ getPublication: async () => ({ id: PUBLICATION_ID, status: "published" }) }), voiceSvc });
  await assert.rejects(done.retry(VOICE_ID, PUBLICATION_ID), (error) => error.status === 409);
  const missing = createVoicePublisher({ ledger: ledgerStub({ getPublication: async () => null }), voiceSvc });
  await assert.rejects(missing.retry(VOICE_ID, PUBLICATION_ID), (error) => error.status === 404);
});

test("retire: durable preflight 뒤 voice-svc 성공을 로컬에 반영하고, 원격 404는 409", async () => {
  const ledger = ledgerStub();
  const voiceSvc = { retire: async (id) => ({ voice_id: id, publication_status: "inactive" }) };
  const result = await createVoicePublisher({ ledger, voiceSvc }).retire(VOICE_ID);
  assert.equal(result.voice.publication_status, "inactive");
  assert.deepEqual(ledger.calls.map((entry) => entry[0]), ["withPublicationLock", "prepareRetirement", "markRetired"]);

  const never = createVoicePublisher({ ledger: ledgerStub(), voiceSvc: { retire: async () => { throw upstreamError(404); } } });
  await assert.rejects(never.retire(VOICE_ID), (error) => error.status === 409);
});
