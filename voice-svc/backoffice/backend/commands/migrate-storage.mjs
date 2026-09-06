#!/usr/bin/env node
import { pathToFileURL } from "node:url";

// 이전 대상 테이블. 복사는 이 배열 순서대로 돈다(부모 → 자식).
// 절차: docs/STORAGE-MIGRATION.md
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
