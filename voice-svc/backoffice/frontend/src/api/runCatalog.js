// 백오피스 API(8788, 런 카탈로그 백엔드)의 엔드포인트 바인딩.
// 계약: backoffice/backend/docs/contract/v1.md
//
// base가 비어 있을 때의 코드 기본값을 이 바인딩만 갖는다.
// 설계: docs/BACKOFFICE-UI.md §1

import { apiToken, createClient } from "./client.js";

const { apiUrl, getJson, postJson, sendJson } = createClient({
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
};
