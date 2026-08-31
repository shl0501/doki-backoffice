#!/usr/bin/env node
// A/B 배치 런의 세그먼트를 화자 임베딩으로 채점한다.
// 각 세그먼트를 base centroid와 코사인 비교해 조건(baseline/routed)·프로필별로 집계하고,
// 리포트를 런 폴더에 쓴다.
//
// 사용: node voice-lab/tools/score-router-run.mjs --run-id=<ts>
//        node voice-lab/tools/score-router-run.mjs --run-dir=voice-lab/results/<ts>
//        [--profile=<centroid.json>] (기본: eval 런의 1-평소 centroid)
//
// --run-id는 로컬에 없으면 DB·S3에서 런을 복원한다(pg 엔진).

import { writeFile } from "node:fs/promises";
import { basename, join, resolve } from "node:path";

import { ensureDirectory, serializeError, writeJson, loadRepoEnv, parseFlags, loadJson } from "#shared";
import { prepareForEmbedding } from "../lib/ffmpeg-client.mjs";
import { embedClips, scoreAgainstProfile } from "../lib/embedding-client.mjs";
import { PIPELINE_ROOT } from "../lib/paths.mjs";
import { materializeRunDir } from "../lib/run-restore.mjs";
import { createRunCatalogApi } from "../lib/run-catalog-api.mjs";

const ROOT = join(PIPELINE_ROOT, "..");
loadRepoEnv(ROOT);

const args = parseFlags(process.argv.slice(2));

const DEFAULT_PROFILE = join(PIPELINE_ROOT, "runs", "eval-20260807-014918", "base-centroid", "base-centroid.json");

async function main() {
  if (!args.run_dir && !args.run_id) throw new Error("--run-id=<ts> 또는 --run-dir=voice-lab/results/<ts> 가 필요합니다.");
  const source = args.run_id
    ? await materializeRunDir(String(args.run_id))
    // --run-dir로 준 경로는 engine을 null로 두어 API 기록 단계를 건너뛴다.
    : { runDir: resolve(ROOT, String(args.run_dir)), engine: null };
  const runDir = source.runDir;
  const runId = basename(runDir);
  const profilePath = args.profile ? resolve(ROOT, String(args.profile)) : DEFAULT_PROFILE;
  const manifest = await loadJson(join(runDir, "manifest.json"));

  const segments = (manifest.results ?? []).filter((entry) => entry.status === "passed");
  if (!segments.length) throw new Error("manifest에 통과한 세그먼트가 없습니다.");

  const workDir = await ensureDirectory(join(runDir, "speaker-scores"));
  // 세그먼트 경로는 entry.output이 아니라 런 필드에서 재구성한다.
  const segmentPath = (entry) => join(
    runDir, "segments", entry.letter,
    String(entry.repetition).padStart(2, "0"),
    `line-${String(entry.line_index + 1).padStart(3, "0")}.mp3`,
  );
  const clips = segments.map((entry) => ({
    id: `${entry.letter}-r${entry.repetition}-l${String(entry.line_index).padStart(3, "0")}`,
    source: segmentPath(entry),
    condition: entry.condition,
    profile_id: entry.profile_id,
  }));

  const { prepared, skipped } = await prepareForEmbedding(clips, join(workDir, "wav"), { minSeconds: 1.5 });
  const { path: embPath } = await embedClips(prepared, workDir, "segments");
  const { scores } = await scoreAgainstProfile(embPath, profilePath, join(workDir, "segments.scores.json"));

  const byId = new Map(clips.map((clip) => [clip.id, clip]));
  const groups = {};
  for (const [id, cosine] of Object.entries(scores)) {
    const clip = byId.get(id);
    for (const key of [`condition:${clip.condition}`, `profile:${clip.profile_id}`, `both:${clip.condition}/${clip.profile_id}`]) {
      (groups[key] ??= []).push(cosine);
    }
  }
  const summary = Object.fromEntries(Object.entries(groups).map(([key, values]) => {
    const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
    return [key, { count: values.length, mean: Number(mean.toFixed(4)), min: Number(Math.min(...values).toFixed(4)) }];
  }));

  const report = { run_dir: runDir, profile: profilePath, skipped, scores, summary };
  await writeJson(join(workDir, "speaker-score-report.json"), report);

  // pg 런은 점수를 run_speaker_scores에 기록하고 로컬 리포트도 남긴다. 런 기록은 백오피스 API(8788)다.
  if (source.engine === "pg") {
    const api = createRunCatalogApi();
    await api.saveSpeakerScores(runId, scores, profilePath);
    console.log(`API 기록: run_speaker_scores ${Object.keys(scores).length}행 (run ${runId})`);
  }

  const rows = Object.entries(summary).sort(([a], [b]) => a.localeCompare(b));
  const md = [
    `# 라우터 런 화자 점수 (${manifest.profile_file?.split(/[\\/]/).pop() ?? ""})`,
    "",
    `- 기준 프로필: ${profilePath}`,
    `- 세그먼트 ${prepared.length}개 채점 (${skipped.length}개 길이 미달 제외)`,
    "",
    "| 그룹 | n | mean | min |",
    "|---|---|---|---|",
    ...rows.map(([key, stat]) => `| ${key} | ${stat.count} | ${stat.mean.toFixed(4)} | ${stat.min.toFixed(4)} |`),
    "",
  ].join("\n");
  await writeFile(join(workDir, "speaker-score-report.md"), md);
  console.log(md);
}

main().catch((error) => {
  console.error(serializeError(error).message);
  process.exitCode = 1;
});
