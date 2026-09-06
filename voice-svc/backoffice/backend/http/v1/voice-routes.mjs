// Voice 제작 원장 라우트 v1 (/api/v1/voices…, /api/v1/voice-emotion-models…). 인증 게이트 뒤에서
// routes.mjs 가 부른다. 처리했으면 true, 내 경로가 아니면 false 를 돌려준다.
// 계약: backoffice/backend/docs/contract/v1.md §Voice 제작 원장

import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

import { readBody, sendJson } from "./respond.mjs";

const PREFIX = "/api/v1";
const VOICES = `${PREFIX}/voices`;
const MODELS = `${PREFIX}/voice-emotion-models`;
const VOICE_ONE = new RegExp(`^${VOICES}/([^/]+)$`);
const VOICE_ACTION = new RegExp(`^${VOICES}/([^/]+)/(baselines|emotion-models/bulk|draft|publish|retire|audition)$`);
const VOICE_EMOTION = new RegExp(`^${VOICES}/([^/]+)/emotions/([^/]+)$`);
const VOICE_RETRY = new RegExp(`^${VOICES}/([^/]+)/publications/([^/]+)/retry$`);
const MODEL_ONE = new RegExp(`^${MODELS}/([^/]+)$`);
const MODEL_REVIEW = new RegExp(`^${MODELS}/([^/]+)/review$`);

const decode = (value) => decodeURIComponent(value);

export function createVoiceRoutes({ ledger, publisher, audition }) {
  const unavailable = (res, what) => { sendJson(res, 501, { error: `${what}이 배선되지 않았습니다.` }); return true; };

  return async function handleVoices(req, res, url, path) {
    if (!path.startsWith(`${VOICES}`) && !path.startsWith(`${MODELS}`)) return false;
    if (!ledger) return unavailable(res, "Voice 원장");

    if (path === VOICES) {
      if (req.method === "GET") { sendJson(res, 200, { voices: await ledger.listVoices() }); return true; }
      if (req.method === "POST") { sendJson(res, 201, await ledger.createVoice(await readBody(req))); return true; }
      return false;
    }

    const retry = path.match(VOICE_RETRY);
    if (retry && req.method === "POST") {
      if (!publisher) return unavailable(res, "발행");
      sendJson(res, 200, await publisher.retry(decode(retry[1]), decode(retry[2]))); return true;
    }

    const emotion = path.match(VOICE_EMOTION);
    if (emotion && req.method === "PUT") {
      sendJson(res, 200, await ledger.upsertEmotion(decode(emotion[1]), decode(emotion[2]), await readBody(req))); return true;
    }

    const action = path.match(VOICE_ACTION);
    if (action && req.method === "POST" && action[2] === "baselines") {
      sendJson(res, 201, await ledger.addBaseline(decode(action[1]), await readBody(req))); return true;
    }
    if (action && req.method === "POST" && action[2] === "emotion-models/bulk") {
      sendJson(res, 200, { models: await ledger.registerCandidates(decode(action[1]), await readBody(req)) }); return true;
    }
    if (action && req.method === "PUT" && action[2] === "draft") {
      sendJson(res, 200, await ledger.saveDraft(decode(action[1]), await readBody(req))); return true;
    }
    if (action && req.method === "POST" && action[2] === "publish") {
      if (!publisher) return unavailable(res, "발행");
      sendJson(res, 200, await publisher.publish(decode(action[1]), await readBody(req))); return true;
    }
    if (action && req.method === "POST" && action[2] === "retire") {
      if (!publisher) return unavailable(res, "발행");
      sendJson(res, 200, await publisher.retire(decode(action[1]))); return true;
    }
    if (action && req.method === "POST" && action[2] === "audition") {
      if (!audition) return unavailable(res, "후보 청취");
      const speech = await audition.speak(decode(action[1]), await readBody(req));
      res.writeHead(200, { "content-type": speech.contentType, ...speech.headers });
      await pipeline(Readable.fromWeb(speech.body), res);
      return true;
    }

    const one = path.match(VOICE_ONE);
    if (one && req.method === "GET") {
      const voice = await ledger.getVoice(decode(one[1]));
      if (!voice) { sendJson(res, 404, { error: "voice not found" }); return true; }
      sendJson(res, 200, voice); return true;
    }

    const review = path.match(MODEL_REVIEW);
    if (review && req.method === "PATCH") {
      const model = await ledger.reviewModel(decode(review[1]), await readBody(req));
      if (!model) { sendJson(res, 404, { error: "emotion model not found" }); return true; }
      sendJson(res, 200, model); return true;
    }
    const model = path.match(MODEL_ONE);
    if (model && req.method === "PATCH") {
      const updated = await ledger.updateModel(decode(model[1]), await readBody(req));
      if (!updated) { sendJson(res, 404, { error: "emotion model not found" }); return true; }
      sendJson(res, 200, updated); return true;
    }

    return false;
  };
}
