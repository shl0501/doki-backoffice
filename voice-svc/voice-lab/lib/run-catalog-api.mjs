const API_PREFIX = "/api/v1";

async function toError(response, url) {
  const body = await response.json().catch(() => ({}));
  const error = new Error(`${url} → ${response.status} ${body.error ?? response.statusText}`);
  error.status = response.status;
  return error;
}

export function createRunCatalogApi({
  base = process.env.RUN_CATALOG_SERVER || "http://127.0.0.1:8788",
  token = process.env.API_TOKEN || null,
  fetchImpl = fetch,
  timeoutMs = 120_000,
} = {}) {
  const root = String(base).replace(/\/+$/, "");
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  async function get(path) {
    const url = `${root}${API_PREFIX}${path}`;
    const response = await fetchImpl(url, { headers, signal: AbortSignal.timeout(timeoutMs) });
    if (!response.ok) throw await toError(response, url);
    return response;
  }
  async function sendJson(method, path, body) {
    const url = `${root}${API_PREFIX}${path}`;
    const response = await fetchImpl(url, {
      method,
      headers: { ...headers, "content-type": "application/json" },
      body: JSON.stringify(body), signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) throw await toError(response, url);
    return response.json();
  }
  async function putBinary(path, body, contentType) {
    const url = `${root}${API_PREFIX}${path}`;
    const response = await fetchImpl(url, {
      method: "PUT",
      headers: { ...headers, "content-type": contentType, "content-length": String(body.length) },
      body, signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) throw await toError(response, url);
    return response.json();
  }
  return {
    base: root,
    exportRun: async (runId) => (await get(`/runs/${encodeURIComponent(runId)}/export`)).json(),
    object: async (key) => Buffer.from(await (await get(`/objects?key=${encodeURIComponent(key)}`)).arrayBuffer()),
    saveRun: (runId, body) => sendJson("PUT", `/runs/${encodeURIComponent(runId)}`, body),
    saveRunCall: (runId, call, evidence = {}) => sendJson(
      "PUT", `/runs/${encodeURIComponent(runId)}/calls/${call.repetition}/${call.letter}/${call.line_index}`,
      { call, evidence },
    ),
    uploadRunOutput: (runId, name, body, contentType) => putBinary(
      `/runs/${encodeURIComponent(runId)}/outputs/${encodeURIComponent(name)}`, body, contentType,
    ),
    // 직접 모드로 만든 줄별 오디오. 서버가 run_calls의 object_key·bytes·sha256을 채운다.
    uploadCallAudio: (runId, { repetition, letter, lineIndex }, body, contentType) => putBinary(
      `/runs/${encodeURIComponent(runId)}/calls/${repetition}/${encodeURIComponent(letter)}/${lineIndex}/audio`,
      body, contentType,
    ),
    saveBlindMappings: (runId, mappings) => sendJson("PUT", `/runs/${encodeURIComponent(runId)}/blind-mappings`, { mappings }),
    saveSpeakerScores: (runId, scores, profileRef) => sendJson(
      "PUT", `/runs/${encodeURIComponent(runId)}/scores/speaker`, { scores, profile_ref: profileRef },
    ),
    saveProsodyScores: (runId, segments) => sendJson(
      "PUT", `/runs/${encodeURIComponent(runId)}/scores/prosody`, { segments },
    ),

    // 생성 잡 메일함 — 러너가 쓰는 경로다.
    // 프로토콜: voice-lab/docs/generation/runner-protocol.md
    listGenerationJobs: async ({ limit = 50 } = {}) => (
      await get(`/generation-jobs?limit=${encodeURIComponent(limit)}`)
    ).json(),
    // 하트비트와 dequeue를 겸한다. 빈 큐는 { job: null }로 돌아온다.
    claimGenerationJob: ({ runner_id: runnerId, config_sets: configSets = null } = {}) => sendJson(
      "POST", "/generation-jobs/claim", { runner_id: runnerId, config_sets: configSets },
    ),
    // state 보고. 응답의 cancel_requested로 취소 요청이 러너에 전달된다.
    saveGenerationJobState: (jobId, body) => sendJson(
      "PUT", `/generation-jobs/${encodeURIComponent(jobId)}/state`, body,
    ),
    // 청취 자산 업로드. 화면은 반환된 object_key를 /objects로 재생한다.
    uploadGenerationJobAsset: (jobId, name, body, contentType) => putBinary(
      `/generation-jobs/${encodeURIComponent(jobId)}/assets/${encodeURIComponent(name)}`, body, contentType,
    ),

    // Voice 제작 원장 — 러너의 사전 점검·후보 등록, registry 의 읽기·프루닝 쓰기.
    // 계약: backoffice/backend/docs/contract/v1.md §Voice 제작 원장
    listVoices: async () => (await get("/voices")).json(),
    voice: async (voiceId) => (await get(`/voices/${encodeURIComponent(voiceId)}`)).json(),
    registerEmotionCandidates: (voiceId, body) => sendJson(
      "POST", `/voices/${encodeURIComponent(voiceId)}/emotion-models/bulk`, body,
    ),
    updateEmotionModel: (modelId, patch) => sendJson(
      "PATCH", `/voice-emotion-models/${encodeURIComponent(modelId)}`, patch,
    ),
  };
}
