// fish-tts-lib 유틸 테스트.
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { parseFlags, pathExists, redactSecrets } from "../lib/fish-tts-lib.mjs";

test("오류 메시지에서 API 키를 제거한다", () => {
  assert.equal(redactSecrets("Bearer secret-key failed", ["secret-key"]), "Bearer [REDACTED] failed");
});

// ── 도구 CLI 공용 헬퍼 ──

test("parseFlags: 값 있는 플래그와 없는 플래그, 하이픈→밑줄", () => {
  assert.deepEqual(parseFlags(["--set=3ai", "--dry-run", "--rebuild-axis=sad,wistful"]), {
    set: "3ai", dry_run: true, rebuild_axis: "sad,wistful",
  });
  assert.deepEqual(parseFlags([]), {});
});

test("parseFlags: 모르는 플래그도 담고 값의 = 는 첫 개만 가른다", () => {
  const parsed = parseFlags(["--unknown", "--out=a=b"]);
  assert.equal(parsed.unknown, true);
  assert.equal(parsed.out, "a");
});

test("pathExists: 있으면 true, 없으면 false (throw 없음)", async (t) => {
  const directory = await mkdtemp(join(tmpdir(), "fish-tts-exists-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const file = join(directory, "there.txt");
  assert.equal(await pathExists(file), false);
  await writeFile(file, "x");
  assert.equal(await pathExists(file), true);
});
