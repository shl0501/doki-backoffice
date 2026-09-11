#!/usr/bin/env node
// 고정 UUID seed → 백오피스 Voice 제작 원장. 외부 API 호출 0 · 과금 0.
//
// 제품 저장소의 seed v3 가 제품 API 발행본 원장에 넣는 성우(1-ai·3-ai)를 **같은 UUID** 로 이 원장에도 만든다 —
// 성우·baseline·감정 정의·승인된 감정 모델·발행 기록(version 1). 이게 없으면 그 성우는 화면에 뜨지 않고
// 후보 추가·재발행이 불가하다. 기존 행이 seed 와 다르면 덮어쓰지 않고 전체 롤백한다.
//
// 사용:
//   node backoffice/backend/commands/seed-voices.mjs --dry-run
//   node backoffice/backend/commands/seed-voices.mjs
//   node backoffice/backend/commands/seed-voices.mjs --files=1ai.json
//
// 스키마 먼저: pnpm db:apply

import { readFile, readdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadRepoEnv } from "../lib/runtime.mjs";
import { validateVoiceSeed } from "../lib/voice-seed.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const BACKEND_ROOT = resolve(HERE, "..");
const SEED_DIR = join(BACKEND_ROOT, "database", "seed-data", "voices");
loadRepoEnv(resolve(BACKEND_ROOT, "..", ".."));

const dryRun = process.argv.includes("--dry-run");
const filesArg = process.argv.find((arg) => arg.startsWith("--files="))?.split("=")[1];
const files = filesArg
  ? filesArg.split(",").map((file) => file.trim()).filter(Boolean)
  : (await readdir(SEED_DIR)).filter((file) => file.endsWith(".json")).sort();
if (files.some((file) => !/^[\w.-]+\.json$/.test(file))) {
  throw new Error("--files에는 seed-data/voices 안의 JSON 파일명만 지정할 수 있습니다.");
}

const bundles = [];
const identities = new Map();
function claim(id, owner) {
  const previous = identities.get(id);
  if (previous) throw new Error(`Seed UUID가 중복됩니다: ${id} (${previous}, ${owner})`);
  identities.set(id, owner);
}
for (const file of files) {
  const config = validateVoiceSeed(JSON.parse(await readFile(join(SEED_DIR, file), "utf8")));
  claim(config.voice_id, `${file}:voice`);
  claim(config.baseline.id, `${file}:baseline`);
  claim(config.publication.id, `${file}:publication`);
  claim(config.publication.voice_version_id, `${file}:publication.voice_version_id`);
  for (const entry of config.emotions) {
    claim(entry.id, `${file}:${entry.emotion}:emotion`);
    claim(entry.model.id, `${file}:${entry.emotion}:model`);
  }
  bundles.push({ file, config });
}

console.log(`\n백오피스 Voice 원장 Seed ${dryRun ? "검증 완료 (dry-run — 아무것도 쓰지 않는다)" : "적재 시작"}\n`);
for (const { file, config } of bundles) {
  console.log(`  Voice ${config.name} → ${config.voice_id} (${file})`);
  console.log(`    published v${config.publication.version} → 제품 API voice_version_id ${config.publication.voice_version_id}`);
  console.log(`    감정 ${config.emotions.length}개 — ${config.emotions.map((entry) => entry.emotion).join(", ")}`);
}
console.log(`\n  합계 Voice ${bundles.length} · 감정 ${bundles.reduce((total, bundle) => total + bundle.config.emotions.length, 0)}`);
console.log("  외부 API 호출 0 (Fish·제품 API 를 부르지 않는다 — 제품 API 쪽 발행본은 제품 저장소의 seed 가 만든다)\n");

if (dryRun) process.exit(0);
if (!process.env.DATABASE_URL) {
  console.error("DATABASE_URL이 없습니다. 저장소 루트 .env를 확인하세요.");
  process.exit(1);
}

const { seedVoiceBundles } = await import("../store/pg-voice-seeds.mjs");
const { closePool } = await import("../store/pg-catalog.mjs");
try {
  const results = await seedVoiceBundles(bundles);
  for (const result of results) {
    console.log(`  ${result.created ? "생성" : "검증"} ${result.name} → ${result.id} (published v${result.version}, 감정 ${result.emotions})`);
  }
  console.log("\n완료. 원장 확인: GET /api/v1/voices\n");
} finally {
  await closePool();
}
