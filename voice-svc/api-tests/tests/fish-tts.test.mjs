import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createServer } from "node:http";
import { COMMANDS, buildTimeline, createSseParser, getNextNumberedOutput, parseCli, requestTimestampStream, splitTextChunks, validateConfig } from "../fish-tts-probe-lib.mjs";
import config from "../fish-tts-tests.json" with { type: "json" };

test("명령을 생략한 호출은 single로 해석한다", () => {
  const parsed = parseCli(["--reference-id=voice", "--text", "안녕하세요"]);
  assert.equal(parsed.command, "single");
  assert.equal(parsed.args["reference-id"], "voice");
  assert.equal(parsed.args.text, "안녕하세요");
});

test("알 수 없는 서브커맨드는 받아들이지 않는다", () => {
  assert.deepEqual([...COMMANDS], ["single", "stream-sse", "stream-ws"]);
  for (const gone of ["determinism", "sampling", "emotion", "prosody", "all"]) {
    assert.throws(() => parseCli([gone, "--reference-id=x"]), /알 수 없는|Unknown|지원하지/, gone);
  }
});

test("서브커맨드와 두 가지 옵션 표기법을 지원한다", () => {
  const parsed = parseCli(["stream-sse", "--reference-id", "voice", "--config=custom.json", "--dry-run"]);
  assert.equal(parsed.command, "stream-sse");
  assert.equal(parsed.args["reference-id"], "voice");
  assert.equal(parsed.args.config, "custom.json");
  assert.equal(parsed.args["dry-run"], true);
});

test("단일 호출 반복 횟수 인자를 해석한다", () => {
  const parsed = parseCli(["--reference-id=voice", "--repeat=3"]);
  assert.equal(parsed.args.repeat, "3");
});

test("기본 테스트 설정이 유효하다", () => {
  assert.deepEqual(validateConfig(structuredClone(config)), config);
});

test("top_p=0인 설정을 검증 단계에서 거부한다", () => {
  const invalid = structuredClone(config);
  invalid.defaults.top_p = 0;
  assert.throws(() => validateConfig(invalid), /top_p/);
});

test("SSE 이벤트를 임의의 바이트 경계에서도 파싱한다", () => {
  const events = [];
  const parser = createSseParser((event) => events.push(event));
  const source = Buffer.from('event: message\r\ndata: {"chunk_seq":0}\r\n\r\ndata: second\n\n', "utf8");
  for (const byte of source) parser.feed(Uint8Array.of(byte));
  parser.end();
  assert.deepEqual(events, [
    { event: "message", data: '{"chunk_seq":0}' },
    { event: "message", data: "second" },
  ]);
});

test("alignment를 전역 시간으로 변환하고 잘못된 구간을 경고한다", () => {
  const timeline = buildTimeline(new Map([[1, {
    content: "테스트",
    chunk_audio_offset_sec: 2,
    alignment: {
      segments: [
        { text: "테", start: 0, end: 0.2 },
        { text: "오류", start: 0.3, end: 0.1 },
      ],
    },
  }]]).entries());
  assert.deepEqual(timeline.segments[0], { chunk_seq: 1, text: "테", start: 2, end: 2.2 });
  assert.equal(timeline.warnings.length, 1);
});

test("텍스트를 지정한 단어 수 단위로 나눈다", () => {
  assert.deepEqual(splitTextChunks("하나 둘 셋 넷 다섯", 2), ["하나 둘 ", "셋 넷 ", "다섯"]);
});

test("넘버링은 이미 존재하는 파일 다음 번호를 선택한다", async (t) => {
  const directory = await mkdtemp(join(tmpdir(), "fish-tts-test-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const prefix = join(directory, "output");
  await writeFile(`${prefix}-001.mp3`, "fixture");
  assert.equal(await getNextNumberedOutput(prefix, "mp3"), `${prefix}-002.mp3`);
});

// 회귀: 스트림 끝까지 가서 타임라인 기록·probe까지 도달한다 (한때 writeJson·probeAudio import 누락으로 ReferenceError).
test("requestTimestampStream: 로컬 SSE 서버의 오디오·정렬을 파일과 타임라인으로 남긴다", async () => {
  const audio = Buffer.from([1, 2, 3, 4]);
  const server = createServer((req, res) => {
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(`data: ${JSON.stringify({ audio_base64: audio.toString("base64") })}\n\n`);
    res.write(`data: ${JSON.stringify({
      chunk_seq: 0, content: "안녕", chunk_audio_offset_sec: 0,
      alignment: { segments: [{ text: "안녕", start: 0, end: 0.5 }] },
    })}\n\n`);
    res.end("data: [DONE]\n\n");
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const dir = await mkdtemp(join(tmpdir(), "fish-sse-"));
  try {
    const outputPath = join(dir, "out.pcm"); // .pcm은 ffprobe 없이 probe를 건너뛴다
    const timelinePath = join(dir, "timeline.json");
    const result = await requestTimestampStream({
      endpoint: `http://127.0.0.1:${server.address().port}/v1/tts`,
      apiKey: "test", model: "s1", request: { text: "안녕" }, outputPath, timelinePath,
    });
    assert.equal(result.status, "passed");
    assert.equal(result.bytes, 4);
    assert.equal(result.alignment_segment_count, 1);
    assert.equal(result.probe.available, false);
    assert.deepEqual(await readFile(outputPath), audio);
    assert.equal(JSON.parse(await readFile(timelinePath, "utf8")).segments[0].text, "안녕");
  } finally {
    await rm(dir, { recursive: true, force: true });
    await new Promise((resolve) => server.close(resolve));
  }
});
