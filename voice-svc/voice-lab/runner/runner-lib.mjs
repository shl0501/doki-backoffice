// 러너의 판단 함수들 — 잡 검증, 잡 → argv 변환, 종료 상태 판정, 백오피스 API에 보낼 스냅샷 조립.
// 순수 함수만 둔다 — 디스크·네트워크·자식 프로세스는 serve-runner.mjs가 다룬다.
// 프로토콜: voice-lab/docs/generation/runner-protocol.md

import { redactSecrets } from "#shared";
import { REFERENCE_ID_PATTERN } from "../lib/pipeline-config.mjs";

// 설정 세트 이름이 파일 경로가 된다(`pipeline-config.<세트>.json`).
const CONFIG_SET_PATTERN = /^[A-Za-z0-9_-]+$/;

/**
 * 설정 세트 검증 — 이름 형식과 availableSets 실존을 함께 본다.
 * 통과하면 이름을 그대로 돌려주고, 아니면 잡의 note가 될 문장으로 던진다.
 */
export function validateConfigSet(name, availableSets = []) {
  if (typeof name !== "string" || !CONFIG_SET_PATTERN.test(name)) {
    throw new Error(`config_set 형식이 잘못되었습니다: ${JSON.stringify(name)} (영숫자·하이픈·밑줄만)`);
  }
  if (!availableSets.includes(name)) {
    throw new Error(`이 러너에 없는 설정 세트입니다: ${name} (가진 것: ${availableSets.join(", ") || "없음"})`);
  }
  return name;
}

/**
 * 잡이 실어 보낸 base 오버라이드 flags의 형식 검사.
 * base_reference_id는 REFERENCE_ID_PATTERN, voice_actor_name은 1~100자에 `=` 불가.
 * 값이 없으면 통과하고 null을 담아 돌려준다.
 */
export function validateBaseOverrideFlags(flags = {}) {
  const referenceId = flags?.base_reference_id;
  if (referenceId !== undefined && referenceId !== null
    && (typeof referenceId !== "string" || !REFERENCE_ID_PATTERN.test(referenceId))) {
    throw new Error(`base_reference_id 형식이 잘못되었습니다: ${JSON.stringify(referenceId)} (영숫자·하이픈·밑줄 1~128자)`);
  }
  const actorName = flags?.voice_actor_name;
  if (actorName !== undefined && actorName !== null
    && (typeof actorName !== "string" || !actorName.trim() || actorName.includes("=") || actorName.length > 100)) {
    throw new Error(`voice_actor_name 형식이 잘못되었습니다: ${JSON.stringify(actorName)}`);
  }
  return { referenceId: referenceId ?? null, actorName: actorName ?? null };
}

/**
 * 잡 한 행을 run-pipeline.mjs의 argv로 옮긴다.
 *
 * 새 런은 `--config=<configPath> --run-id=<job.run_id>`, 재개는 `--resume=<run-id>`만 얹는다.
 * 설정 경로는 인자로 받는다 — 이 함수는 디스크를 보지 않는다.
 */
export function buildPipelineArgs(job, configPath, { decisionsPath = null } = {}) {
  const flags = job?.flags ?? {};
  const args = flags.resume
    ? [`--resume=${flags.resume}`]
    : [`--config=${configPath}`, `--run-id=${job?.run_id}`];

  // base 오버라이드 플래그는 새 런에만 얹는다.
  if (!flags.resume) {
    if (flags.base_reference_id) args.push(`--base-reference-id=${flags.base_reference_id}`);
    if (flags.voice_actor_name) args.push(`--voice-actor-name=${flags.voice_actor_name}`);
  }

  // 후보 선택·축 재생성 플래그는 새 런과 재개 양쪽에 얹는다. 잡이 실어 보낸 것만 넘기고,
  // 앞뒤가 안 맞는 조합은 파이프라인이 거절한다.
  if (flags.select_candidate !== undefined && flags.select_candidate !== null) {
    args.push(`--select-candidate=${flags.select_candidate}`);
  }
  if (flags.auto_select) args.push("--auto-select");
  if (flags.rebuild_axis) {
    args.push(`--rebuild-axis=${flags.rebuild_axis}`);
    if (flags.rebuild_mode) args.push(`--rebuild-mode=${flags.rebuild_mode}`);
  }
  // 클립 검토 결정은 껍데기가 파일로 떨궈 두고 그 경로만 넘긴다.
  if (decisionsPath) args.push(`--clip-decisions=${decisionsPath}`);
  return args;
}

/**
 * 자식이 끝난 자리를 잡 상태로 읽는다.
 *
 * 종료코드가 0이 아니면 failed. 0이면 state.status가 done·awaiting_user·needs_attention일
 * 때만 그 값을 쓰고, state가 없거나 모르는 상태면 failed다.
 */
export function mapResultToStatus(state, exitCode) {
  if (exitCode !== 0) return "failed";
  const status = state?.status;
  return ["done", "awaiting_user", "needs_attention"].includes(status) ? status : "failed";
}

/**
 * 백오피스 API에 실어 보낼 스냅샷 `{ state, budget_caps, log_tail }`.
 * state는 받은 그대로 싣고, 로그만 키를 가려(redactSecrets) 한 문자열로 잇는다.
 */
export function buildSnapshot({
  state = null,
  budgetCaps = null,
  logLines = [],
  secrets = [process.env.FISH_AUDIO_API_KEY, process.env.OPENAI_API_KEY],
} = {}) {
  return {
    state,
    budget_caps: budgetCaps,
    log_tail: redactSecrets(logLines.join("\n"), secrets.filter(Boolean)),
  };
}

// ── voice-design 후보의 청취 자산 ────────────────────────────────────────────
//
// 후보 WAV를 잡 자산으로 올리고, 스냅샷 사본의 후보에 object_key를 단다.

/** 자산 이름. 라운드 번호를 섞어 재설계 후 후보와 이름이 겹치지 않게 한다. */
export function candidateAssetName(state, candidate) {
  return `design-round-${state?.design?.rounds ?? 1}-cand-${candidate.index}.wav`;
}

/** 아직 안 올라간 후보들. uploaded는 {자산 이름 → object_key}. */
export function pendingCandidateUploads(state, uploaded = {}) {
  const candidates = state?.design?.candidates;
  if (!Array.isArray(candidates)) return [];
  return candidates
    .filter((candidate) => candidate?.path && candidate?.index !== undefined)
    .map((candidate) => ({ name: candidateAssetName(state, candidate), path: candidate.path }))
    .filter((entry) => !uploaded[entry.name]);
}

// ── 클립 검토의 청취 자산 ────────────────────────────────────────────────────
//
// 감정 루프가 클립 검토(state.review.stage === "clips")로 멈추면 검토 대상 축의
// 통과 클립 mp3를 잡 자산으로 올린다. 후보 오디오와 같은 메커니즘이다.

/** 자산 이름. 클립 id는 축·세대·슬롯·시도를 품고 있어 그대로 쓴다. */
export function clipReviewAssetName(clip) {
  return `clip-${clip.id}.mp3`;
}

/** 검토 대기 중인 축들의 아직 안 올라간 클립. uploaded는 {자산 이름 → object_key}. */
export function pendingClipReviewUploads(state, uploaded = {}) {
  if (state?.review?.stage !== "clips") return [];
  const pending = [];
  for (const axis of state.review.pending ?? []) {
    for (const clip of state.emotions?.[axis]?.passed_clips ?? []) {
      if (!clip?.path || !clip?.id) continue;
      const name = clipReviewAssetName(clip);
      if (!uploaded[name]) pending.push({ name, path: clip.path, type: "audio/mpeg" });
    }
  }
  return pending;
}

/** 스냅샷용 state 사본 — 검토 대기 축의 올라간 클립에만 object_key를 단다. 원본은 그대로다. */
export function withClipReviewAssets(state, uploaded = {}) {
  if (state?.review?.stage !== "clips" || !Object.keys(uploaded).length) return state;
  const pendingAxes = new Set(state.review.pending ?? []);
  let changed = false;
  const emotions = Object.fromEntries(Object.entries(state.emotions ?? {}).map(([axis, record]) => {
    if (!pendingAxes.has(axis) || !Array.isArray(record?.passed_clips)) return [axis, record];
    const clips = record.passed_clips.map((clip) => {
      const key = clip?.id ? uploaded[clipReviewAssetName(clip)] : undefined;
      if (!key) return clip;
      changed = true;
      return { ...clip, object_key: key };
    });
    return [axis, { ...record, passed_clips: clips }];
  }));
  return changed ? { ...state, emotions } : state;
}

/** 스냅샷용 state 사본 — 올라간 후보에만 object_key를 단다. 원본은 그대로다. */
export function withCandidateAssets(state, uploaded = {}) {
  const candidates = state?.design?.candidates;
  if (!Array.isArray(candidates) || !Object.keys(uploaded).length) return state;
  return {
    ...state,
    design: {
      ...state.design,
      candidates: candidates.map((candidate) => {
        const key = uploaded[candidateAssetName(state, candidate)];
        return key ? { ...candidate, object_key: key } : candidate;
      }),
    },
  };
}
