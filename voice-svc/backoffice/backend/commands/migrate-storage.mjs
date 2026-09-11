#!/usr/bin/env node
// 백오피스 DB·S3 이전 도구(pnpm.cmd storage:migrate) — 소스 PostgreSQL·S3 의 백오피스 소유 데이터(TABLES 의
// 행과 runs/*·generation-jobs/* 객체)를 대상 PostgreSQL·S3 로 복사한다. 제품 API 가 소유하는
// audio_asset_id 객체는 대상이 아니다.
//
// 환경변수
//   필수: SOURCE_DATABASE_URL · SOURCE_S3_BUCKET · TARGET_DATABASE_URL · TARGET_S3_BUCKET
//   선택(SOURCE_·TARGET_ 각각): _S3_ENDPOINT · _S3_REGION(기본 us-east-1) · _S3_ACCESS_KEY_ID ·
//     _S3_SECRET_ACCESS_KEY(ACCESS_KEY_ID 를 주면 필수) · _S3_FORCE_PATH_STYLE("true"면 켠다)
//
// 모드
//   (기본)          dry-run. 쓰지 않고 소스 테이블별 행 수와 이전 대상 객체 수를 보고한다.
//   --execute       객체를 복사하고, 테이블을 한 트랜잭션으로 복사한 뒤 검증한다.
//   --verify-only   쓰지 않고 소스·대상의 테이블별 행 수와 대상 객체의 존재·크기를 대조한다.
//   둘을 함께 주면 거부한다. pnpm 으로 넘길 때는 `pnpm.cmd storage:migrate -- --execute`.
//
// 전제
//   - 소스와 대상의 DATABASE_URL 이 달라야 하고, S3 는 엔드포인트와 버킷이 모두 같으면 거부한다.
//   - --execute 는 대상 DB 의 TABLES 가 전부 비어 있어야 한다(행이 하나라도 있으면 거부).
//     대상 스키마는 미리 적용해 둔다(DATABASE_URL 을 대상으로 두고 pnpm.cmd db:apply).
//
// 객체 목록(objectManifest)은 run_calls·run_outputs 의 object_key 행과 소스 버킷의 generation-jobs/
// 접두 열거를 합쳐 키로 중복을 없앤 것이다 — 잡 청취 자산은 DB 행이 없어 접두로 센다. 그래서 보고되는
// objects 는 DB 행 수의 합이 아니다. 같은 키에 크기가 다르게 기록돼 있으면 중단한다.
// 객체 복사는 다시 돌려도 된다 — 대상에 같은 크기로 있으면 건너뛰고, 크기가 다르면 중단한다.
//
// json·jsonb 컬럼은 pg 가 파싱해 돌려준 값이라 그대로 넣으면 JS 배열이 Postgres 배열 리터럴로
// 직렬화된다. 복사 루프가 dataTypeID 로 json 계열만 골라 JSON 문자열로 되돌려 싣는다(encodeColumn).

import { pathToFileURL } from "node:url";

// 이전 대상 테이블. 복사는 이 배열 순서대로 돈다(부모 → 자식).
// 손으로 관리하는 목록이다 — database/schema/ 에 테이블을 더하면 여기도 함께 고친다. 빠진 테이블은
// 오류 없이 남고, 검증도 목록에 없는 테이블은 세지 않는다.
export const TABLES = [
  "runs",
  "run_lines",
  "run_blind_mappings",
  "run_calls",
  "run_outputs",
  "run_evaluations",
  "run_speaker_scores",
  "run_prosody_segments",
  "generation_jobs",
  "generation_runners",
  // Voice 제작 원장 — FK 순서(voices → baselines·emotions → models → drafts → draft_emotions → publications).
  "voices",
  "voice_baselines",
  "voice_emotions",
  "voice_emotion_models",
  "voice_drafts",
  "voice_draft_emotions",
  "voice_publications",
];

// 잡 청취 자산의 키 접두. 이 접두로 버킷을 열거해 이전 대상에 더한다.
export const GENERATION_JOB_PREFIX = "generation-jobs/";

export function migrationMode(argv = process.argv.slice(2)) {
  const flags = new Set(argv);
  if (flags.has("--execute") && flags.has("--verify-only")) {
    throw new Error("--execute와 --verify-only는 함께 사용할 수 없습니다.");
  }
  return flags.has("--execute") ? "execute" : flags.has("--verify-only") ? "verify" : "dry-run";
}

export function mergeObjectRows(rows) {
  const objects = new Map();
  for (const row of rows) {
    if (!row.object_key) continue;
    const bytes = row.bytes == null ? null : Number(row.bytes);
    const previous = objects.get(row.object_key);
    if (previous != null && bytes != null && previous !== bytes) {
      throw new Error(`같은 object_key에 서로 다른 크기가 기록되어 있습니다: ${row.object_key}`);
    }
    objects.set(row.object_key, previous ?? bytes);
  }
  return [...objects].map(([key, bytes]) => ({ key, bytes })).sort((a, b) => a.key.localeCompare(b.key));
}

function required(env, name) {
  const value = env[name];
  if (!value) throw new Error(`${name}이 없습니다.`);
  return value;
}

function storageConfig(env, prefix) {
  const get = (name) => env[`${prefix}_${name}`];
  return {
    bucket: required(env, `${prefix}_S3_BUCKET`),
    region: get("S3_REGION") || "us-east-1",
    endpoint: get("S3_ENDPOINT") || undefined,
    forcePathStyle: get("S3_FORCE_PATH_STYLE") === "true",
    credentials: get("S3_ACCESS_KEY_ID")
      ? { accessKeyId: get("S3_ACCESS_KEY_ID"), secretAccessKey: required(env, `${prefix}_S3_SECRET_ACCESS_KEY`) }
      : undefined,
  };
}

function clientConfig(config) {
  return {
    region: config.region,
    ...(config.endpoint ? { endpoint: config.endpoint } : {}),
    ...(config.forcePathStyle ? { forcePathStyle: true } : {}),
    ...(config.credentials ? { credentials: config.credentials } : {}),
  };
}

// json·jsonb 컬럼의 pg 타입 OID. 이 컬럼만 JSON 문자열로 되돌려 싣는다.
const JSON_TYPE_OIDS = new Set([114, 3802]);

export function encodeColumn(value, isJson) {
  if (value == null || !isJson) return value;
  return JSON.stringify(value);
}

function quoted(identifier) {
  if (!/^[a-z_][a-z0-9_]*$/.test(identifier)) throw new Error(`안전하지 않은 SQL 식별자: ${identifier}`);
  return `"${identifier}"`;
}

async function tableCounts(client) {
  const counts = {};
  for (const table of TABLES) {
    const { rows } = await client.query(`select count(*)::int as count from ${quoted(table)}`);
    counts[table] = rows[0].count;
  }
  return counts;
}

async function listPrefix(sdk, client, bucket, prefix) {
  const rows = [];
  let token;
  do {
    const page = await client.send(new sdk.ListObjectsV2Command({ Bucket: bucket, Prefix: prefix, ContinuationToken: token }));
    for (const item of page.Contents ?? []) rows.push({ object_key: item.Key, bytes: item.Size });
    token = page.IsTruncated ? page.NextContinuationToken : undefined;
  } while (token);
  return rows;
}

async function objectManifest(client, { sdk, sourceClient, bucket }) {
  const { rows } = await client.query(`
    select object_key, bytes from run_calls where object_key is not null
    union all
    select object_key, bytes from run_outputs where object_key is not null
  `);
  const generationAssets = await listPrefix(sdk, sourceClient, bucket, GENERATION_JOB_PREFIX);
  return mergeObjectRows([...rows, ...generationAssets]);
}

async function headObject(sdk, client, bucket, key) {
  try {
    const result = await client.send(new sdk.HeadObjectCommand({ Bucket: bucket, Key: key }));
    return { bytes: Number(result.ContentLength), contentType: result.ContentType || "application/octet-stream" };
  } catch (error) {
    if (error?.name === "NotFound" || error?.$metadata?.httpStatusCode === 404) return null;
    throw error;
  }
}

async function copyObjects({ sdk, sourceClient, targetClient, source, target, objects }) {
  let copied = 0;
  let skipped = 0;
  for (const object of objects) {
    const sourceHead = await headObject(sdk, sourceClient, source.bucket, object.key);
    if (!sourceHead) throw new Error(`소스 객체가 없습니다: ${object.key}`);
    if (object.bytes != null && sourceHead.bytes !== object.bytes) {
      throw new Error(`DB와 S3의 객체 크기가 다릅니다: ${object.key}`);
    }
    const targetHead = await headObject(sdk, targetClient, target.bucket, object.key);
    if (targetHead) {
      if (targetHead.bytes !== sourceHead.bytes) throw new Error(`대상 객체의 크기가 다릅니다: ${object.key}`);
      skipped += 1;
      continue;
    }
    const response = await sourceClient.send(new sdk.GetObjectCommand({ Bucket: source.bucket, Key: object.key }));
    await targetClient.send(new sdk.PutObjectCommand({
      Bucket: target.bucket,
      Key: object.key,
      Body: response.Body,
      ContentLength: sourceHead.bytes,
      ContentType: sourceHead.contentType,
    }));
    copied += 1;
  }
  return { copied, skipped };
}

async function copyTables(source, target) {
  const targetCounts = await tableCounts(target);
  const occupied = Object.entries(targetCounts).filter(([, count]) => count > 0).map(([table]) => table);
  if (occupied.length) throw new Error(`대상 DB가 비어 있지 않습니다: ${occupied.join(", ")}`);

  await source.query("begin isolation level repeatable read read only");
  await target.query("begin");
  try {
    for (const table of TABLES) {
      const { rows, fields } = await source.query(`select * from ${quoted(table)}`);
      if (!rows.length) continue;
      const columns = fields.map((field) => field.name);
      const jsonColumns = new Set(fields.filter((field) => JSON_TYPE_OIDS.has(field.dataTypeID)).map((field) => field.name));
      const sql = `insert into ${quoted(table)} (${columns.map(quoted).join(",")}) values (${columns.map((_, index) => `$${index + 1}`).join(",")})`;
      for (const row of rows) {
        await target.query(sql, columns.map((column) => encodeColumn(row[column], jsonColumns.has(column))));
      }
    }
    await target.query("commit");
    await source.query("commit");
  } catch (error) {
    await Promise.allSettled([target.query("rollback"), source.query("rollback")]);
    throw error;
  }
}

async function verify({ sdk, sourceDb, targetDb, targetClient, target, objects }) {
  const [sourceCounts, targetCounts] = await Promise.all([tableCounts(sourceDb), tableCounts(targetDb)]);
  const tableMismatches = TABLES.filter((table) => sourceCounts[table] !== targetCounts[table]);
  const missingObjects = [];
  const sizeMismatches = [];
  for (const object of objects) {
    const head = await headObject(sdk, targetClient, target.bucket, object.key);
    if (!head) missingObjects.push(object.key);
    else if (object.bytes != null && head.bytes !== object.bytes) sizeMismatches.push(object.key);
  }
  return {
    ok: tableMismatches.length === 0 && missingObjects.length === 0 && sizeMismatches.length === 0,
    sourceCounts,
    targetCounts,
    tableMismatches,
    objects: { expected: objects.length, missing: missingObjects, sizeMismatches },
  };
}

export async function main({ env = process.env, argv = process.argv.slice(2) } = {}) {
  const mode = migrationMode(argv);
  const sourceDatabaseUrl = required(env, "SOURCE_DATABASE_URL");
  const targetDatabaseUrl = required(env, "TARGET_DATABASE_URL");
  if (sourceDatabaseUrl === targetDatabaseUrl) throw new Error("소스와 대상 DATABASE_URL이 같습니다.");
  const sourceStorage = storageConfig(env, "SOURCE");
  const targetStorage = storageConfig(env, "TARGET");
  if ((sourceStorage.endpoint || "") === (targetStorage.endpoint || "") && sourceStorage.bucket === targetStorage.bucket) {
    throw new Error("소스와 대상 S3 버킷이 같습니다.");
  }

  const [{ default: pg }, sdk] = await Promise.all([import("pg"), import("@aws-sdk/client-s3")]);
  const sourcePool = new pg.Pool({ connectionString: sourceDatabaseUrl, max: 1 });
  const targetPool = new pg.Pool({ connectionString: targetDatabaseUrl, max: 1 });
  const sourceClient = new sdk.S3Client(clientConfig(sourceStorage));
  const targetClient = new sdk.S3Client(clientConfig(targetStorage));
  const sourceDb = await sourcePool.connect();
  const targetDb = await targetPool.connect();
  try {
    const objects = await objectManifest(sourceDb, { sdk, sourceClient, bucket: sourceStorage.bucket });
    const sourceCounts = await tableCounts(sourceDb);
    if (mode === "dry-run") {
      return { mode, sourceCounts, objects: objects.length, writes: false };
    }
    let objectCopy = null;
    if (mode === "execute") {
      objectCopy = await copyObjects({ sdk, sourceClient, targetClient, source: sourceStorage, target: targetStorage, objects });
      await copyTables(sourceDb, targetDb);
    }
    const verification = await verify({ sdk, sourceDb, targetDb, targetClient, target: targetStorage, objects });
    if (!verification.ok) throw Object.assign(new Error("마이그레이션 검증에 실패했습니다."), { verification });
    return { mode, objectCopy, ...verification };
  } finally {
    sourceDb.release();
    targetDb.release();
    await Promise.allSettled([sourcePool.end(), targetPool.end(), sourceClient.destroy(), targetClient.destroy()]);
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  main().then(
    (report) => console.log(JSON.stringify(report, null, 2)),
    (error) => {
      console.error(JSON.stringify({ name: error.name, message: error.message, verification: error.verification }, null, 2));
      process.exitCode = 1;
    },
  );
}
