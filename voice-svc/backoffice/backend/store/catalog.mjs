// 카탈로그 조립 — PostgreSQL 메타데이터와 S3 산출물을 한 객체로 묶어 내준다.

import { createPgCatalog, hasDatabaseConfig } from "./pg-catalog.mjs";
import { hasObjectStoreConfig } from "./object-store.mjs";

/** `/health` 계약에 노출하는 저장 엔진 이름. */
export function storageEngine() {
  return "pg";
}

/** DATABASE_URL·S3_BUCKET이 모두 있는지 검사한다. 하나라도 없으면 던진다. */
export function assertStorageConfig(env = process.env) {
  const missing = [
    ...(hasDatabaseConfig(env) ? [] : ["DATABASE_URL"]),
    ...(hasObjectStoreConfig(env) ? [] : ["S3_BUCKET"]),
  ];
  if (missing.length) {
    throw new Error(
      `저장 설정이 없습니다: ${missing.join(", ")}. `
      + "로컬은 `docker compose up -d`로 Postgres·MinIO를 띄우고 APP_ENV=local로 실행합니다.",
    );
  }
}

export function createCatalog(env = process.env) {
  assertStorageConfig(env);
  return createPgCatalog(env);
}
