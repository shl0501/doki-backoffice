import assert from "node:assert/strict";
import path from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { JSDOM } from "jsdom";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { createServer } from "vite";

// jsdom 30.0.1 is intentionally test-only and requires Node ^22.22.2, ^24.15.0, or >=26.
// The production image remains unchanged; this lane is verified with the repository's Node 26 toolchain.
const here = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(here, "../frontend");
let vite;
let Voices;

before(async () => {
  vite = await createServer({
    root: frontendRoot,
    configFile: path.join(frontendRoot, "vite.config.js"),
    server: { middlewareMode: true },
    appType: "custom",
    logLevel: "silent",
  });
  ({ default: Voices } = await vite.ssrLoadModule("/src/views/Voices.jsx"));
});

after(async () => {
  await vite?.close();
});

function voiceDetail({ baselines, models, draft = null }) {
  return {
    id: "voice-1",
    name: "Test Voice",
    publication_status: "created",
    published_version: null,
    published: null,
    baselines,
    emotions: [],
    emotion_models: models,
    draft,
    publications: [],
  };
}

function jsonResponse(body) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

async function waitFor(predicate, message) {
  const deadline = Date.now() + 2_000;
  while (Date.now() < deadline) {
    let result;
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 10));
      result = predicate();
    });
    if (result) return result;
  }
  assert.fail(message);
}

async function renderWithFetch(fakeFetch) {
  const dom = new JSDOM("<!doctype html><html><body><div id=\"root\"></div></body></html>", {
    url: "http://localhost/",
  });
  const replacements = {
    window: dom.window,
    document: dom.window.document,
    navigator: dom.window.navigator,
    HTMLElement: dom.window.HTMLElement,
    Event: dom.window.Event,
    MouseEvent: dom.window.MouseEvent,
    fetch: fakeFetch,
    IS_REACT_ACT_ENVIRONMENT: true,
  };
  const previous = new Map(Object.keys(replacements).map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  for (const [key, value] of Object.entries(replacements)) {
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
  }
  const root = createRoot(dom.window.document.querySelector("#root"));
  await act(async () => root.render(createElement(Voices)));
  return {
    dom,
    async close() {
      await act(async () => root.unmount());
      dom.window.close();
      for (const [key, descriptor] of previous) {
        if (descriptor) Object.defineProperty(globalThis, key, descriptor);
        else delete globalThis[key];
      }
    },
  };
}

function buttonByText(document, text) {
  return [...document.querySelectorAll("button")].find((button) => button.textContent.trim() === text);
}

test("no-draft single-baseline voice selects its baseline and enables safe authoring controls", async () => {
  const baseline = { id: "baseline-1", version: 1, provider_reference_id: "baseline-ref" };
  const candidate = {
    id: "model-1", baseline_id: baseline.id, voice_emotion_id: "emotion-1", emotion: "happy",
    version: 1, candidate_index: 0, review_status: "approved", active: true, retired_at: null,
    provider_reference_id: "candidate-ref",
  };
  const detail = voiceDetail({ baselines: [baseline], models: [candidate] });
  const calls = [];
  const rendered = await renderWithFetch(async (input, init = {}) => {
    const url = new URL(input);
    calls.push({ path: url.pathname, method: init.method ?? "GET", body: init.body ? JSON.parse(init.body) : null });
    if (url.pathname === "/api/v1/voices") return jsonResponse({ voices: [{ id: detail.id, name: detail.name }] });
    if (url.pathname === `/api/v1/voices/${detail.id}` && (init.method ?? "GET") === "GET") return jsonResponse(detail);
    if (url.pathname === `/api/v1/voices/${detail.id}/draft` && init.method === "PUT") return jsonResponse({ revision: 1 });
    throw new Error(`unexpected request: ${init.method ?? "GET"} ${url.pathname}`);
  });

  try {
    const { document } = rendered.dom.window;
    const row = await waitFor(() => document.querySelector("tr.row-link"), "voice list row did not render");
    await act(async () => row.dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => document.body.textContent.includes("candidate-ref"), "candidate for the sole baseline did not render");

    assert.equal(document.querySelector("select").value, baseline.id);
    assert.equal(buttonByText(document, "Baseline 듣기").disabled, false);
    assert.equal(buttonByText(document, "초안 저장").disabled, false);

    await act(async () => buttonByText(document, "초안 저장").dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => calls.some((call) => call.method === "PUT" && call.path.endsWith("/draft")), "draft save was not sent");
    const save = calls.find((call) => call.method === "PUT" && call.path.endsWith("/draft"));
    assert.deepEqual(save.body, { baseline_id: baseline.id, emotion_model_ids: [], expected_revision: null });
    assert.equal(calls.some((call) => call.path.endsWith("/audition")), false, "test must not invoke the paid audition route");
  } finally {
    await rendered.close();
  }
});

test("reload retains a valid baseline selection and replaces a stale selection", async () => {
  const b1 = { id: "baseline-1", version: 1, provider_reference_id: "one" };
  const b2 = { id: "baseline-2", version: 2, provider_reference_id: "two" };
  const b3 = { id: "baseline-3", version: 3, provider_reference_id: "three" };
  const details = [
    voiceDetail({ baselines: [b1, b2], models: [] }),
    voiceDetail({ baselines: [b2, b3], models: [] }),
    voiceDetail({ baselines: [b3], models: [] }),
  ];
  let detailIndex = 0;
  const savedBaselines = [];
  const rendered = await renderWithFetch(async (input, init = {}) => {
    const url = new URL(input);
    if (url.pathname === "/api/v1/voices") return jsonResponse({ voices: [{ id: "voice-1", name: "Test Voice" }] });
    if (url.pathname === "/api/v1/voices/voice-1" && (init.method ?? "GET") === "GET") {
      const result = details[Math.min(detailIndex, details.length - 1)];
      detailIndex += 1;
      return jsonResponse(result);
    }
    if (url.pathname === "/api/v1/voices/voice-1/draft" && init.method === "PUT") {
      savedBaselines.push(JSON.parse(init.body).baseline_id);
      return jsonResponse({ revision: detailIndex });
    }
    throw new Error(`unexpected request: ${init.method ?? "GET"} ${url.pathname}`);
  });

  try {
    const { document } = rendered.dom.window;
    const row = await waitFor(() => document.querySelector("tr.row-link"), "voice list row did not render");
    await act(async () => row.dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    const select = await waitFor(() => document.querySelector("select"), "baseline select did not render");

    select.value = b2.id;
    await act(async () => select.dispatchEvent(new rendered.dom.window.Event("change", { bubbles: true })));
    await act(async () => buttonByText(document, "초안 저장").dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => document.querySelector("select")?.value === b2.id && detailIndex >= 2, "valid selection was not retained");

    await act(async () => buttonByText(document, "초안 저장").dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => document.querySelector("select")?.value === b3.id && detailIndex >= 3, "stale selection was not replaced");
    await act(async () => buttonByText(document, "초안 저장").dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => savedBaselines.length === 3, "third draft save was not sent");
    assert.deepEqual(savedBaselines, [b2.id, b2.id, b3.id]);
  } finally {
    await rendered.close();
  }
});

test("an open draft baseline wins over the previous or first baseline", async () => {
  const b1 = { id: "baseline-1", version: 1, provider_reference_id: "one" };
  const b2 = { id: "baseline-2", version: 2, provider_reference_id: "two" };
  const detail = voiceDetail({
    baselines: [b1, b2],
    models: [],
    draft: { id: "draft-1", baseline_id: b2.id, revision: 4, emotions: [] },
  });
  const rendered = await renderWithFetch(async (input, init = {}) => {
    const url = new URL(input);
    if (url.pathname === "/api/v1/voices") return jsonResponse({ voices: [{ id: "voice-1", name: "Test Voice" }] });
    if (url.pathname === "/api/v1/voices/voice-1" && (init.method ?? "GET") === "GET") return jsonResponse(detail);
    throw new Error(`unexpected request: ${init.method ?? "GET"} ${url.pathname}`);
  });

  try {
    const { document } = rendered.dom.window;
    const row = await waitFor(() => document.querySelector("tr.row-link"), "voice list row did not render");
    await act(async () => row.dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => document.querySelector("select")?.value === b2.id, "draft baseline was not selected");
    assert.equal(document.querySelector("select").value, b2.id);
  } finally {
    await rendered.close();
  }
});

test("unsaved model or baseline selection requires Save before Publish and saved revision is published", async () => {
  const b1 = { id: "baseline-1", version: 1, provider_reference_id: "one" };
  const b2 = { id: "baseline-2", version: 2, provider_reference_id: "two" };
  const m1 = {
    id: "model-1", baseline_id: b1.id, voice_emotion_id: "emotion-1", emotion: "happy",
    version: 1, candidate_index: 0, review_status: "approved", active: true, retired_at: null,
    provider_reference_id: "candidate-one",
  };
  const m2 = {
    id: "model-2", baseline_id: b1.id, voice_emotion_id: "emotion-2", emotion: "calm",
    version: 1, candidate_index: 0, review_status: "approved", active: true, retired_at: null,
    provider_reference_id: "candidate-two",
  };
  const m3 = {
    id: "model-3", baseline_id: b2.id, voice_emotion_id: "emotion-1", emotion: "happy",
    version: 2, candidate_index: 0, review_status: "approved", active: true, retired_at: null,
    provider_reference_id: "candidate-three",
  };
  let detail = voiceDetail({
    baselines: [b1, b2],
    models: [m1, m2, m3],
    draft: {
      id: "draft-1", baseline_id: b1.id, revision: 4,
      emotions: [{ emotion_model_id: m1.id }, { emotion_model_id: m2.id }],
    },
  });
  const calls = [];
  const rendered = await renderWithFetch(async (input, init = {}) => {
    const url = new URL(input);
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body) : null;
    calls.push({ path: url.pathname, method, body });
    if (url.pathname === "/api/v1/voices") return jsonResponse({ voices: [{ id: detail.id, name: detail.name }] });
    if (url.pathname === `/api/v1/voices/${detail.id}` && method === "GET") return jsonResponse(detail);
    if (url.pathname === `/api/v1/voices/${detail.id}/draft` && method === "PUT") {
      detail = voiceDetail({
        baselines: [b1, b2],
        models: [m1, m2, m3],
        draft: { id: "draft-1", baseline_id: body.baseline_id, revision: 5, emotions: body.emotion_model_ids.map((id) => ({ emotion_model_id: id })) },
      });
      return jsonResponse(detail.draft);
    }
    if (url.pathname === `/api/v1/voices/${detail.id}/publish` && method === "POST") {
      return jsonResponse({ publication: { version: 1 }, voice: detail });
    }
    throw new Error(`unexpected request: ${method} ${url.pathname}`);
  });

  try {
    const { document } = rendered.dom.window;
    const row = await waitFor(() => document.querySelector("tr.row-link"), "voice list row did not render");
    await act(async () => row.dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => document.body.textContent.includes("candidate-two"), "draft candidates did not render");
    const publish = buttonByText(document, "Publish");
    assert.equal(publish.disabled, false);

    const modelOne = [...document.querySelectorAll('input[type="checkbox"]')]
      .find((input) => input.closest("tr")?.textContent.includes("candidate-one"));
    await act(async () => modelOne.dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    assert.equal(publish.disabled, true, "changed model set must disable Publish");
    assert.match(document.body.textContent, /초안 저장.*Publish|Publish.*초안 저장/);
    await act(async () => publish.click());
    assert.equal(calls.some((call) => call.path.endsWith("/publish")), false);

    await act(async () => modelOne.dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    assert.equal(publish.disabled, false, "reverting to the persisted model set in a different order must restore Publish");

    const select = document.querySelector("select");
    select.value = b2.id;
    await act(async () => select.dispatchEvent(new rendered.dom.window.Event("change", { bubbles: true })));
    const modelThree = [...document.querySelectorAll('input[type="checkbox"]')]
      .find((input) => input.closest("tr")?.textContent.includes("candidate-three"));
    await act(async () => modelThree.dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    assert.equal(publish.disabled, true, "changed baseline and selection must disable Publish");
    await act(async () => publish.click());
    assert.equal(calls.some((call) => call.path.endsWith("/publish")), false);

    await act(async () => buttonByText(document, "초안 저장").dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => buttonByText(document, "Publish")?.disabled === false, "saved selection did not become publishable");
    const save = calls.find((call) => call.method === "PUT" && call.path.endsWith("/draft"));
    assert.deepEqual(save.body, { baseline_id: b2.id, emotion_model_ids: [m3.id], expected_revision: 4 });

    await act(async () => buttonByText(document, "Publish").dispatchEvent(new rendered.dom.window.MouseEvent("click", { bubbles: true })));
    await waitFor(() => calls.some((call) => call.path.endsWith("/publish")), "publish request was not sent after save");
    const publishCall = calls.find((call) => call.path.endsWith("/publish"));
    assert.deepEqual(publishCall.body, { expected_revision: 5 });
  } finally {
    await rendered.close();
  }
});
