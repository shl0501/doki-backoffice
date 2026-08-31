import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const THIS_FILE = fileURLToPath(import.meta.url);
async function files(dir) {
  const found = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) found.push(...await files(path));
    else if (entry.name.endsWith(".mjs")) found.push(path);
  }
  return found;
}

test("voice-lab은 server 패키지와 server 디스크를 직접 참조하지 않는다", async () => {
  const offenders = [];
  for (const file of await files(ROOT)) {
    if (file === THIS_FILE) continue;
    const source = await readFile(file, "utf8");
    if (/from\s+["']fish-audio-server|import\(["']fish-audio-server/.test(source)
      || /VOICE_LAB_SERVER_ROOT|SERVER_ROOT/.test(source)) offenders.push(relative(ROOT, file));
  }
  assert.deepEqual(offenders, []);
});

test("voice-lab은 저장소 밖 shared 패키지를 참조하지 않는다", async () => {
  const offenders = [];
  for (const file of await files(ROOT)) {
    if (file === THIS_FILE) continue;
    const source = await readFile(file, "utf8");
    if (/from\s+["']fish-audio-shared|import\(["']fish-audio-shared/.test(source)) {
      offenders.push(relative(ROOT, file));
    }
  }
  assert.deepEqual(offenders, []);
});

test("Evaluation은 Generation 상태와 Fish API를 직접 사용하지 않는다", async () => {
  const offenders = [];
  const root = join(ROOT, "evaluation");
  for (const file of await files(root)) {
    const source = await readFile(file, "utf8");
    if (/from\s+["'][^"']*run-state\.mjs["']/.test(source)
      || /from\s+["'][^"']*fish-api\.mjs["']/.test(source)) offenders.push(relative(ROOT, file));
  }
  assert.deepEqual(offenders, []);
});

test("tools에는 실행 파일만 둔다", async () => {
  const entries = await readdir(join(ROOT, "tools"));
  assert.deepEqual(entries.filter((name) => name.endsWith("-lib.mjs")), []);
});
