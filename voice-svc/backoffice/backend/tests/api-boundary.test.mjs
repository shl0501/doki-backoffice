// 백오피스의 정적 import 그래프를 훑어 프론트(frontend/)와 백엔드(backend/)의
// 경계, 그리고 제품 저장소 코드 미참조를 검사한다.
// 동적 import(`await import("pg")`)는 이 방식으로 잡히지 않는다.
// 설계: docs/ARCHITECTURE.md §코드 경계

import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const HERE = dirname(fileURLToPath(import.meta.url));
const BACKOFFICE = resolve(HERE, "..", "..");

const SOURCE_EXTENSIONS = new Set([".mjs", ".js", ".jsx"]);

/** 디렉터리 아래 소스 파일을 전부 모은다. node_modules·dist는 건너뛴다. */
async function sourceFiles(root) {
  const found = [];
  async function walk(directory) {
    let entries = [];
    try { entries = await readdir(directory, { withFileTypes: true }); } catch { return; }
    for (const entry of entries) {
      if (entry.name === "node_modules" || entry.name === "dist") continue;
      const path = join(directory, entry.name);
      if (entry.isDirectory()) await walk(path);
      else if (SOURCE_EXTENSIONS.has(extname(entry.name))) found.push(path);
    }
  }
  await walk(root);
  return found;
}

/** 행 시작 위치의 정적 import 문에서 대상 specifier만 뽑는다. */
async function importsOf(path) {
  const source = await readFile(path, "utf8");
  return [...source.matchAll(/^import\s[^"']*["']([^"']+)["']/gm)].map((match) => match[1]);
}

async function offenders(root, isForbidden) {
  const bad = [];
  for (const path of await sourceFiles(root)) {
    for (const specifier of await importsOf(path)) {
      if (isForbidden(specifier)) bad.push(`${path.slice(BACKOFFICE.length + 1)} → ${specifier}`);
    }
  }
  return bad.sort();
}

// ── 프론트는 서버 것을 모른다 ───────────────────────────────────────────────

// 검사 범위는 번들에 실리는 frontend/src다. vite.config.js는 아래 테스트가 따로 고정한다.
test("화면은 드라이버도 node: 내장도 import하지 않는다", async () => {
  const bad = await offenders(join(BACKOFFICE, "frontend", "src"), (specifier) =>
    specifier === "pg"
    || specifier.startsWith("@aws-sdk/")
    || specifier.startsWith("node:")
    || specifier.includes("/backend/")
    || specifier === "fish-audio-server"
    || specifier.startsWith("fish-audio-server/"));
  assert.deepEqual(bad, [], "frontend/src에는 드라이버도 node: 내장도 없다");
});

// frontend/ 전체에서 node:를 쓰는 파일 목록을 고정한다.
test("frontend에서 node:를 쓰는 것은 빌드 설정뿐이다", async () => {
  const users = [];
  for (const path of await sourceFiles(join(BACKOFFICE, "frontend"))) {
    const specifiers = await importsOf(path);
    if (specifiers.some((specifier) => specifier.startsWith("node:"))) {
      users.push(path.slice(BACKOFFICE.length + 1).replaceAll("\\", "/"));
    }
  }
  assert.deepEqual(users, ["frontend/vite.config.js"]);
});

// ── 백엔드는 화면 것을 모른다 ───────────────────────────────────────────────

test("백엔드는 화면 의존성도 화면 코드도 import하지 않는다", async () => {
  const bad = await offenders(join(BACKOFFICE, "backend"), (specifier) =>
    specifier === "react"
    || specifier.startsWith("react/")
    || specifier === "react-dom"
    || specifier.startsWith("react-dom/")
    || specifier === "recharts"
    || specifier === "vite"
    || specifier.includes("/frontend/")
    || specifier.includes("../frontend")
    // voice-lab 은 다른 패키지다 — 이미지가 backend/ 만 담으므로 import 하면 컨테이너에서 깨진다.
    || specifier.includes("voice-lab"));
  assert.deepEqual(bad, [], "backend에는 react·recharts·vite도 frontend/·voice-lab 경로도 없다");
});

// 백오피스는 제품 저장소와 HTTP로만 연결된다 — 제품 저장소 패키지와 server/ 경로를 import하지 않는다.
test("백오피스는 제품 저장소 코드를 import하지 않는다", async () => {
  const bad = await offenders(BACKOFFICE, (specifier) =>
    specifier === "fish-audio-server"
    || specifier.startsWith("fish-audio-server/")
    || specifier.includes("../server/")
    || specifier.includes("/server/store/")
    || specifier.includes("/server/http/"));
  assert.deepEqual(bad, [], "제품 저장소 패키지도 server/ 경로도 참조하지 않는다");
});

// ── 백엔드가 정적으로 쓰는 외부 의존 ───────────────────────────────────────

test("백엔드는 정적 import로 외부 패키지를 쓰지 않는다", async () => {
  const external = new Set();
  for (const path of await sourceFiles(join(BACKOFFICE, "backend"))) {
    for (const specifier of await importsOf(path)) {
      if (specifier.startsWith(".") || specifier.startsWith("node:")) continue;
      external.add(specifier);
    }
  }
  assert.deepEqual([...external].sort(), [],
    "정적 import는 상대 경로와 node: 내장뿐이다 (pg·@aws-sdk는 동적 import다)");
});
