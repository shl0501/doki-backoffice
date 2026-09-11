#!/usr/bin/env node
// 제품 API의 backoffice 면(`/api/v1/backoffice`)에 등록된 오디오 삭제 요청을 Voice Lab의 로컬 캐시에 적용한다.
// 요청의 세트·감정축·모델 버전을 로컬 캐시 경로로 해석하고 처리 결과를 같은 면의 작업 큐에 기록한다.
//
// 삭제 범위 (모델 하나당 폴더 둘):
//   runs/stress-<세트>-<축>-v<버전>/          스트레스 음원
//   runs/acceptance-<세트>/<축>-v<버전>/      인수 음원
//
// Generation 런이 소유하는 수집 클립(runs/<런ID>/emotions/…)은 삭제 범위 밖이다.
//
// 사용:
//   node voice-lab/tools/apply-asset-deletions.mjs            # 대기 목록 + 지울 폴더 (읽기만)
//   node voice-lab/tools/apply-asset-deletions.mjs --apply    # 실제 삭제 — 되돌릴 수 없다
//
// 기본 실행은 삭제 계획을 출력하며 `--apply`에서만 파일을 삭제한다.

import { readdir, rm, stat } from "node:fs/promises";
import { join } from "node:path";

import { loadRepoEnv, parseFlags } from "#shared";
import { createProductApi } from "../lib/product-api.mjs";
import { PIPELINE_ROOT } from "../lib/paths.mjs";
import { setNameMap } from "../lib/pipeline-config.mjs";

const RUNS_ROOT = join(PIPELINE_ROOT, "runs");

const exists = async (path) => stat(path).then(() => true, () => false);

/** 요청 하나 → 지울 폴더 목록. 없는 폴더는 빼고 돌려준다(이미 지웠거나 만든 적 없다). */
async function foldersFor(request, setName) {
  const candidates = [];
  if (request.scope === "model") {
    candidates.push(join(RUNS_ROOT, `stress-${setName}-${request.emotion}-v${request.version}`));
    candidates.push(join(RUNS_ROOT, `acceptance-${setName}`, `${request.emotion}-v${request.version}`));
  } else {
    // 성우 단위 요청은 해당 세트의 검증 캐시와 공용 anchor를 함께 대상으로 삼는다.
    for (const entry of await readdir(RUNS_ROOT).catch(() => [])) {
      if (entry === `acceptance-${setName}` || entry.startsWith(`stress-${setName}-`)) {
        candidates.push(join(RUNS_ROOT, entry));
      }
    }
  }
  const found = [];
  for (const path of candidates) if (await exists(path)) found.push(path);
  return found;
}

async function main() {
  loadRepoEnv(join(PIPELINE_ROOT, ".."));
  const flags = parseFlags(process.argv.slice(2));
  const apply = Boolean(flags.apply);

  const api = createProductApi({
    base: process.env.EMOTION_VOICE_SERVER || "http://127.0.0.1:8787",
    token: process.env.API_TOKEN || null,
  });
  const pending = (await api.pendingAssetDeletions()).requests;
  if (!pending.length) {
    console.log("대기 중인 삭제 요청이 없습니다.");
    return;
  }

  const sets = await setNameMap();
  console.log(`대기 중인 삭제 요청 ${pending.length}건${apply ? "" : " (읽기만 — 지우려면 --apply)"}\n`);

  let removedTotal = 0;
  let skipped = 0;
  for (const request of pending) {
    const setName = sets.get(request.voice_actor_name);
    const label = request.scope === "model"
      ? `${request.voice_actor_name} ${request.emotion} v${request.version}`
      : `${request.voice_actor_name} 전체`;

    if (!setName) {
      // 삭제 경로는 성우 이름과 일치하는 설정의 set_name으로 결정한다.
      console.log(`  ⚠ ${label} — 설정에서 세트 이름을 찾지 못해 건너뜁니다 (voice_actor_name 확인)`);
      skipped += 1;
      continue;
    }

    const folders = await foldersFor(request, setName);
    if (!folders.length) {
      console.log(`  · ${label} — 지울 폴더 없음`);
      if (apply) await api.completeAssetDeletion(request.id, []);
      continue;
    }

    console.log(`  ${apply ? "✔" : "·"} ${label}`);
    for (const path of folders) console.log(`      ${path.replace(PIPELINE_ROOT, "voice-lab")}`);
    if (apply) {
      for (const path of folders) await rm(path, { recursive: true, force: true });
      await api.completeAssetDeletion(request.id, folders);
      removedTotal += folders.length;
    }
  }

  console.log(apply
    ? `\n폴더 ${removedTotal}개 삭제. 건너뜀 ${skipped}건.`
    : `\n지울 폴더를 확인했습니다. 실제로 지우려면 --apply. (건너뜀 ${skipped}건)`);
  console.log("수집 클립(runs/<런ID>/emotions/…)은 런의 것이라 여기서 지우지 않습니다 — 사람이 판단합니다.");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
