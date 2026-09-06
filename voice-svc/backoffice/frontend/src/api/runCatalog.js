// 백오피스 API(8788, 런 카탈로그·생성 잡·Voice 제작 원장 백엔드)의 엔드포인트 바인딩.
// 계약: backoffice/backend/docs/contract/v1.md
//
// base가 비어 있을 때의 코드 기본값을 이 바인딩만 갖는다.
// 설계: docs/BACKOFFICE-UI.md §1

import { apiToken, createClient } from "./client.js";

const { apiUrl, getJson, postJson, sendJson, fetchBlob } = createClient({
  base: import.meta.env.VITE_RUN_CATALOG_BASE || "http://localhost:8788",
});

export const runCatalog = {
  health: () => getJson("/api/v1/health"),

  listRuns: (kind) => getJson(`/api/v1/runs${kind ? `?kind=${kind}` : ""}`),
  getRun: (id) => getJson(`/api/v1/runs/${id}`),
  getBlind: (id) => getJson(`/api/v1/runs/${id}/blind`),
  getAnswerKey: (id) => getJson(`/api/v1/runs/${id}/answer-key`),
  getScores: (id) => getJson(`/api/v1/runs/${id}/scores`),
  saveEvaluation: (id, rows) => postJson(`/api/v1/runs/${id}/evaluation`, { rows }),

  // ── 생성 잡 우편함 ───────────────────────────────────────
  // 잡을 대기열에 넣고 상태를 읽는 면. 실행은 운영자 기계의 러너가 한다.

  /** 목록 + 러너 하트비트. 목록 응답에는 snapshot.log_tail이 없다. */
  listGenerationJobs: (limit = 50) => getJson(`/api/v1/generation-jobs?limit=${limit}`),
  /** 잡 하나 — snapshot을 자르지 않은 전체 행(log_tail 포함). */
  getGenerationJob: (id) => getJson(`/api/v1/generation-jobs/${id}`),
  /**
   * 잡 넣기(멱등 PUT). `id`는 부르는 쪽이 만든 UUID다.
   * 같은 런을 재개하는 잡이 이미 대기·실행 중이면 409로 거절된다.
   * `review`는 클립 검토 결정으로, 재개 잡에만 실린다.
   */
  enqueueGenerationJob: (id, { config_set, voice_id, baseline_version_id, flags, review }) =>
    sendJson("PUT", `/api/v1/generation-jobs/${id}`, {
      config_set, voice_id, baseline_version_id,
      flags: flags ?? null, ...(review ? { review } : {}),
    }),
  /** 취소 요청. queued면 여기서 끝나고, running이면 러너가 다음 체크포인트에서 접는다. */
  cancelGenerationJob: (id) => postJson(`/api/v1/generation-jobs/${id}/cancel`),

  /** <audio src>용 오브젝트 스트림 URL. 토큰을 쿼리로 붙인다. */
  objectUrl: (key) =>
    apiUrl(`/api/v1/objects?key=${encodeURIComponent(key)}${apiToken ? `&token=${encodeURIComponent(apiToken)}` : ""}`),

  // ── Voice 제작 원장 ─────────────────────────────────────
  // 성우·baseline·감정 정의·후보 검수·draft·publish 는 전부 이 백엔드의 원장이다. 제품 API(8787)에는
  // publish 로 넘긴 발행본만 있다. 설계: docs/BACKOFFICE-UI.md §5

  listVoices: () => getJson("/api/v1/voices"),
  createVoice: ({ name, providerReferenceId, title = null }) => postJson("/api/v1/voices", {
    name, baseline: { provider: "fish", provider_reference_id: providerReferenceId, title },
  }),
  getVoice: (id) => getJson(`/api/v1/voices/${id}`),
  addVoiceBaseline: (id, providerReferenceId, title = null) => postJson(
    `/api/v1/voices/${id}/baselines`, { provider: "fish", provider_reference_id: providerReferenceId, title },
  ),
  /** 분류 근거(voice_description·labels·best_for·avoid_for·default_cues)가 비면 publish 가 400 이다. */
  upsertVoiceEmotion: (id, emotion, metadata) => sendJson(
    "PUT", `/api/v1/voices/${id}/emotions/${encodeURIComponent(emotion)}`, metadata,
  ),
  reviewEmotionModel: (modelId, reviewStatus, rejectionReason = null) => sendJson(
    "PATCH", `/api/v1/voice-emotion-models/${modelId}/review`,
    { review_status: reviewStatus, rejection_reason: rejectionReason },
  ),
  /** 활성 토글·메모. 프루닝 CLI 도 같은 경로를 쓴다. */
  updateEmotionModel: (modelId, patch) => sendJson("PATCH", `/api/v1/voice-emotion-models/${modelId}`, patch),
  saveVoiceDraft: (id, { baselineId, emotionModelIds, expectedRevision = null }) => sendJson(
    "PUT", `/api/v1/voices/${id}/draft`,
    { baseline_id: baselineId, emotion_model_ids: emotionModelIds, expected_revision: expectedRevision },
  ),
  /** 2단계 발행 — 로컬 pending 행 → 제품 API publish. 502 면 발행 이력에서 재시도한다. */
  publishVoice: (id, expectedRevision = null) => postJson(`/api/v1/voices/${id}/publish`, { expected_revision: expectedRevision }),
  retryPublication: (id, publicationId) => postJson(`/api/v1/voices/${id}/publications/${publicationId}/retry`),
  retireVoice: (id) => postJson(`/api/v1/voices/${id}/retire`),
  /** 후보·baseline 청취 — 이 백엔드의 유일한 과금 경로(Fish 1회). MP3 blob. */
  auditionVoice: (id, payload) => fetchBlob(`/api/v1/voices/${id}/audition`, payload),
};
