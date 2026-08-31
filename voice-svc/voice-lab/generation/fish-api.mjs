// Generation 파이프라인의 Fish Audio 연동 포트.
// TTS는 SDK를 사용하고 voice-design과 클론 생성은 각 API의 JSON·multipart 계약을 사용한다.

import { readFile, writeFile } from "node:fs/promises";
import { dirname } from "node:path";

import { ensureDirectory } from "#shared";

let cachedClient = null;

async function getFishClient(apiKey) {
  if (!cachedClient) {
    const { FishAudioClient } = await import("fish-audio");
    cachedClient = new FishAudioClient({ apiKey });
  }
  return cachedClient;
}

// 인기 보이스 수집. trained 상태만 담고 author 단위로 중복을 제거한다 (최대 5페이지 × 50건).
export async function searchTrainedVoices({ apiKey, language, sortBy = "task_count", limit = 8 }) {
  const client = await getFishClient(apiKey);
  const picked = [];
  const seenAuthors = new Set();
  for (let page = 1; page <= 5 && picked.length < limit; page += 1) {
    const response = await client.voices.search({
      language,
      sort_by: sortBy,
      page_size: 50,
      page_number: page,
    });
    const items = response?.items ?? [];
    for (const item of items) {
      if (item.state !== "trained") continue;
      const authorId = item.author?._id ?? item._id;
      if (seenAuthors.has(authorId)) continue;
      seenAuthors.add(authorId);
      picked.push({
        reference_id: item._id,
        title: item.title,
        languages: item.languages ?? [],
        task_count: item.task_count,
        like_count: item.like_count,
        author_id: authorId,
      });
      if (picked.length >= limit) break;
    }
    if (items.length === 0) break;
  }
  if (picked.length < limit) {
    throw new Error(`trained 보이스가 부족합니다 (${picked.length}/${limit}, language=${language}).`);
  }
  return picked;
}

// Voice Design JSON API. 응답의 후보 오디오와 메타데이터를 호출자에게 반환한다.
export async function requestVoiceDesign({
  endpoint, apiKey, instruction, referenceText, language, n, seed, timeoutMs = 300_000,
}) {
  const body = { instruction, n };
  if (referenceText) body.reference_text = referenceText.slice(0, 150);
  if (language) body.language = language;
  if (seed !== undefined && seed !== null) body.seed = seed;

  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
      model: "voice-design-1",
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!response.ok) {
    const text = await response.text();
    const error = new Error(`voice-design 오류 (${response.status} ${response.statusText})\n${text}`);
    error.status = response.status;
    throw error;
  }
  const payload = await response.json();
  const candidates = payload?.candidates ?? payload;
  if (!Array.isArray(candidates) || candidates.length === 0) {
    throw new Error("voice-design 응답에 candidates가 없습니다.");
  }
  return candidates;
}

// 클론 모델 생성 multipart API. voices와 texts를 같은 인덱스의 반복 필드로 전송하며,
// 응답의 _id를 TTS reference_id로 사용한다.
export async function createCloneModel({ apiKey, title, clips, visibility = "private", coverImagePath, timeoutMs = 240_000 }) {
  const form = new FormData();
  form.append("type", "tts");
  form.append("title", title);
  form.append("train_mode", "fast");
  form.append("visibility", visibility);
  if (coverImagePath) {
    const cover = await readFile(coverImagePath);
    form.append("cover_image", new File([cover], "cover.png", { type: "image/png" }));
  }
  const withTexts = clips.every((clip) => clip.text);
  for (const clip of clips) {
    const buffer = await readFile(clip.path);
    const name = clip.path.split(/[\\/]/).pop();
    form.append("voices", new File([buffer], name, { type: guessMime(clip.path) }));
    if (withTexts) form.append("texts", clip.text);
  }
  const response = await fetch("https://api.fish.audio/model", {
    method: "POST",
    headers: { Authorization: `Bearer ${apiKey}` },
    body: form,
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!response.ok) {
    const text = await response.text();
    const error = new Error(`클론 모델 생성 오류 (${response.status} ${response.statusText})\n${text}`);
    error.status = response.status;
    throw error;
  }
  const model = await response.json();
  if (!model?._id) throw new Error("클론 모델 응답에 _id가 없습니다.");
  return { reference_id: model._id, state: model.state, title: model.title };
}

export async function deleteVoiceModel({ apiKey, referenceId }) {
  const client = await getFishClient(apiKey);
  await client.voices.delete(referenceId);
}

function guessMime(path) {
  if (path.endsWith(".wav")) return "audio/wav";
  if (path.endsWith(".mp3")) return "audio/mpeg";
  return "application/octet-stream";
}

// 인라인 reference audio를 포함하는 msgpack TTS 경로. s2.1 요청 파라미터를 함께 전달한다.
export async function ttsInlineReference({
  apiKey, model, request, referencePath, referenceText, outputPath,
}) {
  const client = await getFishClient(apiKey);
  const buffer = await readFile(referencePath);
  const payload = {
    ...request,
    references: [{
      audio: new File([buffer], referencePath.split(/[\\/]/).pop(), { type: guessMime(referencePath) }),
      text: referenceText,
    }],
  };
  const stream = await client.textToSpeech.convert(payload, model);
  const chunks = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk));
  const audio = Buffer.concat(chunks);
  if (audio.length === 0) throw new Error("인라인 reference TTS가 빈 오디오를 반환했습니다.");
  await ensureDirectory(dirname(outputPath));
  await writeFile(outputPath, audio);
  return { output: outputPath, bytes: audio.length };
}
