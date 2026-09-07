#!/usr/bin/env node
// 백오피스 백엔드 — run 카탈로그·생성 잡·Voice 제작 원장 면을 서빙한다.
// env 로드·인증·CORS·카탈로그·원장·voice-svc 클라이언트·발행·청취를 조립해 백오피스 API 포트
// `--port=`(기본 8788)에 띄우고, SIGINT/SIGTERM에 서버와 DB 풀을 닫는다.
// 설계: docs/ARCHITECTURE.md §실행 경계

import { createServer } from "node:http";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadRepoEnv } from "../lib/runtime.mjs";

import { createAuth } from "../http/auth.mjs";
import { createCors, parseAllowedOrigins } from "../http/cors.mjs";
import { API_VERSION, createHttpHandler } from "../http/v1/routes.mjs";
import { assertStorageConfig, createCatalog, storageEngine } from "../store/catalog.mjs";
import { closePool } from "../store/pg-catalog.mjs";
import { createPgVoiceLedger } from "../store/pg-voices.mjs";
import { createVoiceSvcClient } from "../adapters/voice-svc.mjs";
import { createVoicePublisher } from "../services/voice-publisher.mjs";
import { createVoiceAudition } from "../services/voice-audition.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "..", "..", "..");

// 저장 설정(DATABASE_URL·S3_*)과 API_TOKEN은 저장소 루트 .env에서 읽는다
// (APP_ENV 오버레이 — .env.<profile>이 .env보다 먼저 읽힌다).
loadRepoEnv(REPO_ROOT);

const auth = createAuth(process.env.API_TOKEN);
const allowedOrigins = parseAllowedOrigins(process.env.ALLOWED_ORIGINS ?? "http://localhost:5173");
const cors = createCors(allowedOrigins);
const catalog = createCatalog();
const ledger = createPgVoiceLedger();
// voice-svc 로 publish·retire 를 보내는 토큰. 없으면 API_TOKEN 폴백 — voice-svc 쪽도 BACKOFFICE_TOKEN
// 미설정이면 제품 토큰으로 폴백하므로 이행기에는 통하지만, 분리되는 순간 여기가 401 이 된다.
const voiceSvcToken = process.env.VOICE_SVC_BACKOFFICE_TOKEN || process.env.API_TOKEN || null;
const voiceSvc = createVoiceSvcClient({ token: voiceSvcToken });
const publisher = createVoicePublisher({ ledger, voiceSvc });
const audition = createVoiceAudition({ ledger, voiceSvc, apiKey: process.env.FISH_AUDIO_API_KEY || null });

const server = createServer(createHttpHandler({ cors, auth, catalog, ledger, publisher, audition }));

const port = Number(process.argv.find((arg) => arg.startsWith("--port="))?.split("=")[1]) || 8788;
server.listen(port, () => {
  console.log(`\n  백오피스 백엔드  →  http://localhost:${port}/api/${API_VERSION}`);
  console.log(`  run 카탈로그 · 블라인드 · 채점 · 생성 잡 · Voice 제작 원장`);
  console.log(`  저장 엔진 ${storageEngine()} (DB + S3) · voice-svc ${voiceSvc.base}`);
  console.log(audition.enabled
    ? "  Fish 키 있음 — 과금은 후보 청취(POST /voices/:id/audition) 한 경로뿐입니다"
    : "  Fish 키 없음 — 후보 청취는 503 입니다 (FISH_AUDIO_API_KEY)");
  if (!process.env.VOICE_SVC_BACKOFFICE_TOKEN) {
    console.log("  ⚠  VOICE_SVC_BACKOFFICE_TOKEN 이 없어 API_TOKEN 으로 voice-svc 를 부릅니다 — 토큰이 분리되면 publish 가 401 입니다.");
  }
  console.log(`  허용 오리진 ${allowedOrigins.join(", ") || "(없음)"}`);
  if (!auth.enabled) {
    console.log("\n  ⚠  API_TOKEN이 없어 인증을 끕니다. 이 면은 과금하지 않지만 런 기록·");
    console.log("     정답지·채점 결과를 그대로 내주니 로컬 밖에 열지 마세요.");
  }
  console.log("");
});

let shutdownPromise = null;
function shutdown() {
  shutdownPromise ??= (async () => {
    await new Promise((resolveClose) => server.close(resolveClose));
    await closePool();
  })();
  return shutdownPromise;
}
process.once("SIGINT", () => { void shutdown(); });
process.once("SIGTERM", () => { void shutdown(); });
