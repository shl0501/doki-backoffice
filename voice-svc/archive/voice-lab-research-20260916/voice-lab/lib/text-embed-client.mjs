// 분류 검증용 원격 텍스트 임베딩 어댑터.
// OpenAI와 Gemini의 모델·차원·배치 크기를 하나의 결과 형식으로 정규화한다.
// 호출 결과의 provider·model·dimensions는 학습 헤드와 추론 설정의 호환성 키다.
// SDK는 실제 요청 시점에 로드한다.

import { GEMINI_OPENAI_BASE_URL } from "./chat-request-lib.mjs";

/**
 * 제공자별 기본값. `dimensions`는 Matryoshka 절단 길이이고, 이 모듈은 자르기만 한다
 * (재정규화는 `lib/axis-embed-lib.mjs`의 normalize가 한다).
 */
const EMBEDDING_PROVIDERS = {
  openai: {
    model: "text-embedding-3-large",
    keyEnv: "OPENAI_API_KEY",
    baseURL: null,
    dimensions: 512,
    batchSize: 128,
  },
  gemini: {
    model: "gemini-embedding-001",
    keyEnv: "GEMINI_API_KEY",
    baseURL: GEMINI_OPENAI_BASE_URL,
    dimensions: 512,
    // Gemini API의 배치 상한.
    batchSize: 100,
  },
};

const DEFAULT_EMBEDDING_PROVIDER = "openai";

/** 임베딩 클라이언트가 필요한 환경 설정을 스스로 판별한다. */
export function hasEmbeddingConfig(provider = DEFAULT_EMBEDDING_PROVIDER, env = process.env) {
  const spec = EMBEDDING_PROVIDERS[provider];
  return Boolean(spec && env[spec.keyEnv]);
}

const clients = new Map();

function loadClient(provider, env) {
  if (!clients.has(provider)) {
    const spec = EMBEDDING_PROVIDERS[provider];
    const apiKey = env[spec.keyEnv];
    if (!apiKey) throw new Error(`${spec.keyEnv}가 없습니다. 저장소 루트 .env를 확인하세요.`);
    clients.set(provider, import("openai").then((module) => new module.default({
      apiKey,
      ...(spec.baseURL ? { baseURL: spec.baseURL } : {}),
    })));
  }
  return clients.get(provider);
}

/**
 * 텍스트 배열 → 벡터 배열. 배치로 나눠 부르고 응답의 index로 되정렬해 입력 순서를
 * 보존한다. 반환 벡터는 정규화되어 있지 않다.
 * 설계: voice-lab/docs/classification/embedding-design.md §8-1
 */
export function createTextEmbedder({
  provider = DEFAULT_EMBEDDING_PROVIDER, model, dimensions, env = process.env, batchSize,
} = {}) {
  const spec = EMBEDDING_PROVIDERS[provider];
  if (!spec) {
    throw new Error(`알 수 없는 임베딩 제공자입니다: ${provider} (허용: ${Object.keys(EMBEDDING_PROVIDERS).join(", ")})`);
  }
  const activeModel = model ?? spec.model;
  const activeDim = dimensions ?? spec.dimensions;
  const activeBatch = batchSize ?? spec.batchSize;

  return {
    provider,
    model: activeModel,
    dimensions: activeDim,

    async embed(texts) {
      if (!texts.length) return [];
      const client = await loadClient(provider, env);
      const out = new Array(texts.length);
      for (let start = 0; start < texts.length; start += activeBatch) {
        const slice = texts.slice(start, start + activeBatch);
        const response = await client.embeddings.create({
          model: activeModel,
          input: slice,
          ...(activeDim ? { dimensions: activeDim } : {}),
        });
        if (response.data.length !== slice.length) {
          throw new Error(`임베딩 개수가 다릅니다: 요청 ${slice.length} vs 응답 ${response.data.length}`);
        }
        // Gemini의 OpenAI 호환층은 index가 0일 때 그 필드를 생략한다.
        // 정수 index가 있으면 그 값을, 없으면 배열 위치를 쓴다.
        response.data.forEach((item, position) => {
          out[start + (Number.isInteger(item.index) ? item.index : position)] = item.embedding;
        });
      }
      const missing = out.findIndex((vec) => !vec);
      if (missing >= 0) throw new Error(`임베딩 응답에 ${missing}번 항목이 없습니다.`);
      return out;
    },
  };
}
