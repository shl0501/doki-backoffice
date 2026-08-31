#!/usr/bin/env node
import { readFile, readdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { loadRepoEnv } from "../lib/runtime.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const BACKEND_ROOT = resolve(HERE, "..");
const SCHEMA_DIR = join(BACKEND_ROOT, "database", "schema");
loadRepoEnv(resolve(BACKEND_ROOT, "..", ".."));
if (!process.env.DATABASE_URL) throw new Error("DATABASE_URL이 없습니다.");

const priority = ["runs.sql", "run-lines.sql", "run-blind-mappings.sql", "run-calls.sql", "run-outputs.sql"];
const files = (await readdir(SCHEMA_DIR)).filter((name) => name.endsWith(".sql"));
files.sort((a, b) => {
  const ai = priority.indexOf(a); const bi = priority.indexOf(b);
  return (ai < 0 ? 100 : ai) - (bi < 0 ? 100 : bi) || a.localeCompare(b);
});

const { default: pg } = await import("pg");
const client = new pg.Client({ connectionString: process.env.DATABASE_URL });
await client.connect();
try {
  for (const file of files) {
    await client.query(await readFile(join(SCHEMA_DIR, file), "utf8"));
    console.log(`  적용 ${file}`);
  }
} finally {
  await client.end();
}
