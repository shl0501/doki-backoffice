import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let server;
before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    server: { middlewareMode: true, watch: null },
    appType: "custom",
  });
});
after(async () => { await server?.close(); });

test("새 Voice 폼과 디자인 폼에서 힌디어를 선택할 수 있습니다.", async () => {
  const { default: VoicesHub } = await server.ssrLoadModule("/src/views/voices/VoicesHub.jsx");
  const { default: VoiceDesign } = await server.ssrLoadModule("/src/views/voices/VoiceDesign.jsx");
  for (const view of [
    React.createElement(VoicesHub, { view: { create: true }, go: () => {} }),
    React.createElement(VoiceDesign, { onDone: () => {} }),
  ]) {
    const html = renderToStaticMarkup(view);
    assert.match(html, /<option value="hi">힌디어<\/option>/);
  }
});

test("힌디어 감정 대본 화면은 hi 선택을 유지합니다.", async () => {
  const { default: EmotionScripts } = await server.ssrLoadModule("/src/views/voices/EmotionScripts.jsx");
  const html = renderToStaticMarkup(React.createElement(EmotionScripts, { language: "hi", go: () => {} }));
  assert.match(html, /<option value="hi" selected="">힌디어 \(hi\)<\/option>/);
});

test("알 수 없는 언어 태그는 기존 원문으로 표시합니다.", async () => {
  const { languageLabel } = await server.ssrLoadModule("/src/views/voices/labels.js");
  assert.equal(languageLabel("hi"), "힌디어 (hi)");
  assert.equal(languageLabel("fr"), "fr");
});
