// 백오피스 API(런 카탈로그·생성 잡·Voice 제작 원장·Studio 중계)의 엔드포인트 바인딩.
// 화면이 부르는 백엔드는 이것 하나다 — 제품 API 는 내부 전용이라 Studio 중계(/api/v1/studio/*)를 거친다.
// 계약: backoffice/backend/docs/contract/v1.md
//
// base가 비어 있을 때의 코드 기본값을 이 바인딩만 갖는다.
// 설계: docs/BACKOFFICE-UI.md §1

import { apiToken, createClient } from "./client.js";

const { apiUrl, getJson, postJson, sendJson, fetchBlob, socketUrl } = createClient({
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

  // ── 생성 잡 우편함 (폐기 2026-10-21) ─────────────────────
  // s2.1 감정 클론 생성 방식의 잡. 새 잡·재개는 서버가 410 으로 거절한다 — 옛 잡을 읽고 닫는 면만 남았다.

  /** 생성 프로필 — 옛 잡의 프로필 이름을 라벨로 보이는 데만 쓴다. */
  listGenerationProfiles: () => getJson("/api/v1/generation-profiles"),
  /** 목록 + 러너 하트비트. 목록 응답에는 snapshot.log_tail이 없다. */
  listGenerationJobs: (limit = 50) => getJson(`/api/v1/generation-jobs?limit=${limit}`),
  /** 잡 하나 — snapshot을 자르지 않은 전체 행(log_tail 포함). */
  getGenerationJob: (id) => getJson(`/api/v1/generation-jobs/${id}`),
  /** 옛 잡 닫기. queued·사람 대기·확인 필요는 여기서 끝나고, running이면 러너가 다음 체크포인트에서 접는다. */
  cancelGenerationJob: (id) => postJson(`/api/v1/generation-jobs/${id}/cancel`),

  /** <audio src>용 오브젝트 스트림 URL. 토큰을 쿼리로 붙인다. */
  objectUrl: (key) =>
    apiUrl(`/api/v1/objects?key=${encodeURIComponent(key)}${apiToken ? `&token=${encodeURIComponent(apiToken)}` : ""}`),

  // ── Voice 제작 원장 ─────────────────────────────────────
  // 성우·baseline·감정 정의·후보 검수·draft·publish 는 전부 이 백엔드의 원장이다. 제품 API 에는
  // publish 로 넘긴 발행본만 있다. 설계: docs/BACKOFFICE-UI.md §5

  listVoices: () => getJson("/api/v1/voices"),
  /** 이미 있는 Fish 모델로 새 Voice(baseline v1). language 는 이 Voice 가 읽는 대본 언어(생성 뒤 못 바꿈). 출처는 provenance.source 로 남긴다. */
  createVoice: ({ name, language, providerReferenceId, title = null, displayName = null, description = null }) => postJson("/api/v1/voices", {
    name,
    language,
    display_name: displayName,
    description,
    baseline: { provider: "fish", provider_reference_id: providerReferenceId, title, provenance: { source: "fish_reference" } },
  }),
  getVoice: (id) => getJson(`/api/v1/voices/${id}`),
  /**
   * 우리 서비스가 부르는 이름·묘사. 발행된 Voice 면 제품 API 에도 바로 반영된다(버전 그대로, `product: "updated"`).
   * 빈 값은 비움.
   */
  updateVoiceLabels: (id, { displayName, description }) => sendJson(
    "PATCH", `/api/v1/voices/${id}`, { display_name: displayName, description },
  ),
  /** baseline Fish 모델의 이름·묘사를 Fish 에서 다시 읽는다(과금 없음). 제품에는 다음 발행 때 실린다. */
  refreshProviderLabels: (id, baselineId) => postJson(
    `/api/v1/voices/${id}/baselines/${baselineId}/provider-labels`, {},
  ),
  addVoiceBaseline: (id, providerReferenceId, title = null) => postJson(
    `/api/v1/voices/${id}/baselines`,
    { provider: "fish", provider_reference_id: providerReferenceId, title, provenance: { source: "fish_reference" } },
  ),
  /**
   * 현행 생성 방식(base 하나): baseline 의 Fish 모델을 그대로 승인된 neutral 후보로 올린다. 과금 없음.
   * 이미 있으면 그 후보를 돌려준다(`created: false`).
   */
  makeBaseCandidate: (id, baselineId) => postJson(
    `/api/v1/voices/${id}/baselines/${baselineId}/base-candidate`, {},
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
  /**
   * 하드 삭제 — 제품 발행본(있으면)·원장 전체·제작 S3. active 면 409(먼저 retire). 몸통 없음.
   * purgeRemote 는 이 Voice 만 쥐던 Fish 모델까지 지운다(복구 불가·다시 만들려면 클론 과금).
   */
  deleteVoice: (id, { purgeRemote = false } = {}) => sendJson(
    "DELETE", `/api/v1/voices/${id}${purgeRemote ? "?purge_remote=true" : ""}`,
  ),
  /** 후보·baseline 청취 — Fish TTS 1회 과금. MP3 blob. */
  auditionVoice: (id, payload) => fetchBlob(`/api/v1/voices/${id}/audition`, payload),

  // ── 목소리 디자인 ───────────────────────────────────────
  // 지시문 → Fish voice-design 후보 → 고른 후보를 클론해 baseline. 후보 재생은 objectUrl(object_key).
  // 과금: 세션 열기·라운드 추가 = voice-design 1회, clone = 모델 생성 1회. 설계: docs/BACKOFFICE-UI.md §5

  listVoiceDesigns: ({ voiceId = null, status = null } = {}) => {
    const query = new URLSearchParams();
    if (voiceId) query.set("voice_id", voiceId);
    if (status) query.set("status", status);
    const text = query.toString();
    return getJson(`/api/v1/voice-designs${text ? `?${text}` : ""}`);
  },
  getVoiceDesign: (id) => getJson(`/api/v1/voice-designs/${id}`),
  startVoiceDesign: (body) => postJson("/api/v1/voice-designs", body),
  addVoiceDesignRound: (id) => postJson(`/api/v1/voice-designs/${id}/rounds`),
  /** { round, index, voice?: { name }, title? } — name 이 있으면 새 Voice, 없으면 세션의 Voice 에 새 baseline. */
  cloneVoiceDesign: (id, body) => postJson(`/api/v1/voice-designs/${id}/clone`, body),
  discardVoiceDesign: (id) => postJson(`/api/v1/voice-designs/${id}/discard`),

  // ── 감정 대본 ───────────────────────────────────────────
  // 생성 파이프라인 Stage 3 가 읽는 언어별 대본 줄(감정 줄 + 검증 줄). 파일이 아니라 DB(emotion_script_lines).
  // 줄은 적힌 그대로 TTS 에 간다(cue 태그는 텍스트 맨 앞에 미리). 규칙(길이·태그·중복)은 서버가 400 으로 거절한다.
  // 설계: docs/BACKOFFICE-UI.md §5

  /** 언어별 줄 수, 감정 6축, cue 허용 목록, 길이 규칙. */
  getEmotionScriptCatalog: () => getJson("/api/v1/emotion-scripts/catalog"),
  listEmotionScripts: (language) => getJson(`/api/v1/emotion-scripts?language=${encodeURIComponent(language)}`),
  /** { language, kind: "emotion"|"validation", emotion?, text, position?, enabled? } → { line, warnings }. */
  createEmotionScript: (body) => postJson("/api/v1/emotion-scripts", body),
  /** { text?, position?, enabled? } → { line, warnings }. */
  updateEmotionScript: (id, patch) => sendJson("PATCH", `/api/v1/emotion-scripts/${id}`, patch),
  deleteEmotionScript: (id) => sendJson("DELETE", `/api/v1/emotion-scripts/${id}`),

  // ── Studio 중계 ─────────────────────────────────────────
  // 제품 API 제품 면을 이 백엔드가 대신 부른다. 응답·소켓 프레임은 제품 API 것 그대로다.
  // 설계: docs/BACKOFFICE-UI.md §4

  /** 발행된(active) Voice 만. 발행 전 성우는 listVoices(원장)에 있다. */
  studioVoices: () => getJson("/api/v1/studio/voices"),
  studioTones: () => getJson("/api/v1/studio/tones"),
  studioVoiceCapabilities: () => getJson("/api/v1/studio/voice-capabilities"),
  /** 제작실 소켓. 토큰은 URL 이 아니라 첫 프레임(auth)으로 보낸다 — useSocket 이 한다. */
  studioSocketUrl: () => socketUrl("/api/v1/studio/socket"),
  /** <audio src>용 TTS asset 스트림 URL(제품 API 를 거친 런). 토큰을 쿼리로 붙인다. */
  studioAssetUrl: (id) =>
    apiUrl(`/api/v1/studio/assets/${encodeURIComponent(id)}/content${apiToken ? `?token=${encodeURIComponent(apiToken)}` : ""}`),
};
