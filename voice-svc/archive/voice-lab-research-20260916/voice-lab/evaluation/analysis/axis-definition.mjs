// 축 정의 워크시트와 로컬 듣기 페이지의 순수 집계·렌더 함수.
// 프로필 설명·투입 클립·사람 라벨·청취 자료를 한 문서로 접고, 정의를 적을 빈칸을 남긴다.
// 설계: voice-lab/docs/emotion/audio-probe.md 부록 C

/** 태그를 뺀 대사와 붙은 태그를 나눈다. */
export function splitTags(text) {
  const tags = String(text).match(/\[[^\]]+\]/g) ?? [];
  return { tags, plain: String(text).replace(/\[[^\]]+\]/g, "").trim() };
}

const round = (value, digits = 3) => (Number.isFinite(value) ? Number(value.toFixed(digits)) : null);

/**
 * 클론에 투입된 통과 클립을 대사별로 접는다.
 * 클립 수·통과율과 함께 대사 종수, 대사별 반복 횟수·코사인 범위, 상위 2개 대사의
 * 점유율, 최저 코사인 클립을 낸다.
 */
export function passedClipDigest(summary) {
  const clips = summary?.passed_clips ?? [];
  const ttsUsed = summary?.tts_used ?? null;
  const byText = new Map();
  let lowest = null;

  for (const clip of clips) {
    const { tags, plain } = splitTags(clip.text ?? "");
    const key = plain || clip.plain_text || clip.id;
    const bucket = byText.get(key) ?? { text: key, tags: new Set(), count: 0, cosMin: Infinity, cosMax: -Infinity };
    for (const tag of tags) bucket.tags.add(tag);
    bucket.count += 1;
    if (Number.isFinite(clip.cosine)) {
      bucket.cosMin = Math.min(bucket.cosMin, clip.cosine);
      bucket.cosMax = Math.max(bucket.cosMax, clip.cosine);
    }
    byText.set(key, bucket);
    if (Number.isFinite(clip.cosine) && (!lowest || clip.cosine < lowest.cosine)) {
      lowest = { id: clip.id, text: key, tags, cosine: clip.cosine };
    }
  }

  const texts = [...byText.values()]
    .map((bucket) => ({
      text: bucket.text,
      tags: [...bucket.tags],
      count: bucket.count,
      cos_min: round(bucket.cosMin),
      cos_max: round(bucket.cosMax),
    }))
    .sort((a, b) => b.count - a.count || a.text.localeCompare(b.text));

  return {
    clips: clips.length,
    tts_used: ttsUsed,
    pass_rate: ttsUsed ? clips.length / ttsUsed : null,
    distinct_texts: texts.length,
    // 상위 두 대사가 전체 클립에서 차지하는 비율.
    top2_share: clips.length ? texts.slice(0, 2).reduce((sum, t) => sum + t.count, 0) / clips.length : null,
    texts,
    lowest: lowest ? { ...lowest, cosine: round(lowest.cosine) } : null,
  };
}

/**
 * 사람 라벨이 이 축을 어떻게 처리했나.
 *   out — 이 축으로 쓴 줄이 사람 눈에는 어디로 갔나
 *   in  — 다른 축으로 쓴 줄이 이 축으로 들어온 것
 *   final — 최종적으로 이 축 라벨이 붙은 줄 수
 */
export function confusionFor(axis, draft, labelDoc) {
  const intentById = new Map();
  for (const script of draft?.scripts ?? []) {
    for (const line of script.lines ?? []) intentById.set(`${script.id}:${line.index}`, line.intended_axis);
  }
  const out = {};
  const inbound = {};
  let intended = 0;
  let kept = 0;
  let final = 0;
  let excluded = 0;

  for (const [id, entry] of Object.entries(labelDoc?.labels ?? {})) {
    const intent = intentById.get(id);
    if (intent === axis && entry.excluded) { intended += 1; excluded += 1; continue; }
    if (entry.excluded) continue;
    if (intent === axis) {
      intended += 1;
      if (entry.axis === axis) kept += 1;
      else out[entry.axis] = (out[entry.axis] ?? 0) + 1;
    } else if (entry.axis === axis) {
      inbound[intent] = (inbound[intent] ?? 0) + 1;
    }
    if (entry.axis === axis) final += 1;
  }
  return { intended, kept, excluded, out, in: inbound, final };
}

/**
 * `<prefix><축>-v<N>` 꼴 디렉터리 중 버전 번호가 가장 큰 것.
 * 맞는 이름이 없으면 null.
 */
export function latestStressRun(axis, dirNames, prefix = "stress-3ai-") {
  const pattern = new RegExp(`^${prefix}${axis}-v(\\d+)$`);
  let best = null;
  for (const name of dirNames) {
    const match = pattern.exec(name);
    if (!match) continue;
    const version = Number(match[1]);
    if (!best || version > best.version) best = { name, version };
  }
  return best;
}

const pct = (value) => (Number.isFinite(value) ? `${Math.round(value * 100)}%` : "—");
const fmtCounts = (counts) => {
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  return rows.length ? rows.map(([key, n]) => `${key} ${n}`).join(" · ") : "없음";
};

/** 축 하나의 워크시트 절 — 설정·재료·사람 라벨·들을 것, 그리고 사람이 채울 빈칸. */
export function renderAxisSection(section) {
  const { axis, label_ko, display_name, profile, signature, cue_ladder, digest, confusion, listen } = section;
  const out = [];
  out.push(`## ${axis} — 현재 "${label_ko ?? display_name ?? axis}"`);
  out.push("");

  out.push("### 지금 설정에 적힌 것");
  if (profile) {
    out.push("");
    out.push(`- \`labels\` — ${profile.labels.join(" · ")}`);
    out.push(`- \`voice_description\` — ${profile.voice_description}`);
    out.push(`- \`best_for\` — ${profile.best_for.join(" · ")}`);
    out.push(`- \`avoid_for\` — ${profile.avoid_for.join(" · ")}`);
    out.push(`- \`default_cues\` — ${profile.default_cues.join(" · ")}`);
  } else out.push("", "**자료 없음** — 프로필에 이 축이 없다.");
  out.push("");

  out.push("### 실제로 만들어진 재료");
  out.push("");
  if (signature) out.push(`- 서명 대사 — \`${signature}\``);
  if (cue_ladder) out.push(`- cue 사다리 — ${cue_ladder.map((rung) => rung.join("+") || "(없음)").join(" → ")}`);
  if (digest) {
    out.push(`- 투입 클립 **${digest.clips}개** / 생성 시도 ${digest.tts_used ?? "?"}회 (통과율 **${pct(digest.pass_rate)}**)`);
    out.push(`- 서로 다른 대사 **${digest.distinct_texts}종** · 상위 2개가 전체의 ${pct(digest.top2_share)}`);
    out.push("");
    out.push("| 횟수 | 태그 | 대사 | 코사인 |");
    out.push("|---:|---|---|---|");
    for (const row of digest.texts) {
      out.push(`| ×${row.count} | ${row.tags.join("") || "—"} | ${row.text} | ${row.cos_min}~${row.cos_max} |`);
    }
    if (digest.lowest) {
      out.push("");
      out.push(`> 화자 유사도 최하위: \`${digest.lowest.id}\` **${digest.lowest.cosine}** — ${digest.lowest.tags.join("")} ${digest.lowest.text}`);
    }
  } else out.push("**자료 없음** — 이 축의 런 산출물을 찾지 못했다.");
  out.push("");

  out.push("### 사람이 붙인 라벨 (140줄 블라인드)");
  out.push("");
  if (confusion) {
    out.push(`- 이 축으로 쓴 ${confusion.intended}줄 → **${confusion.kept}줄 유지**` +
      (confusion.excluded ? ` · 뺀 줄 ${confusion.excluded}` : "") +
      `, 나머지: ${fmtCounts(confusion.out)}`);
    out.push(`- 다른 축에서 들어온 것: ${fmtCounts(confusion.in)}`);
    out.push(`- **최종 ${confusion.final}줄**`);
  } else out.push("**자료 없음**");
  out.push("");

  out.push("### 들을 것");
  out.push("");
  if (listen?.files?.length) {
    // 음원 목록과 함께 생성에 붙은 cue(사다리 첫 단)를 적는다.
    out.push(`\`voice-lab/runs/${listen.run}/mp3/\` — 줄당 첫 테이크 ${listen.files.length}개`);
    out.push(`- **생성에 붙은 태그: ${listen.applied_cue?.map((cue) => `\`[${cue}]\``).join("") ?? "—"}**` +
      ` (사다리 첫 단 = 프로필 \`default_cues\` ${profile ? profile.default_cues.join(" · ") : "—"})`);
    out.push("- 태그 없는 맨 문장이 아니라 **실제 라우팅될 때와 같은 조건**의 소리다.");
    out.push("");
    for (const file of listen.files) out.push(`- \`${file.name}\` — ${file.text}`);
  } else out.push("**자료 없음** — 이 축의 스트레스 런을 찾지 못했다.");
  out.push("");

  out.push("### ── 듣고 적는 칸 ──");
  out.push("");
  out.push("```");
  out.push("이 성우는 (한 줄로):");
  out.push("");
  out.push("담당해야 할 것:");
  out.push("");
  out.push("담당하면 안 되는 것:");
  out.push("");
  out.push("지금 설정과 다른 점:");
  out.push("");
  out.push("```");
  out.push("");
  return out.join("\n");
}

export function renderWorksheet({ sections, generatedAt, sourceRun, stressSet }) {
  const head = [
    "# 7축 정의 워크시트 — 실제 소리를 듣고 다시 쓴다",
    "",
    `자동 생성: \`voice-lab/tools/axis-definition-kit.mjs\` · ${generatedAt} · 재료 런 \`${sourceRun}\` · 들을 음원 \`${stressSet}\``,
    "",
    "**이 문서는 정의를 담고 있지 않다. 정의를 쓰기 위한 근거와 빈칸이다.**",
    "소리를 판단할 수 있는 것은 사람뿐이라, 도구는 여기까지만 한다.",
    "",
    "## 왜 다시 쓰는가",
    "",
    "설정의 설명 5필드가 **완성된 성우가 실제로 내는 소리와 어긋난다.**",
    "",
    "표준 음향 지표로 재면(같은 문장을 중립 성우와 비교) **저활성이어야 할 세 축이 전부 각성을 올린다.**",
    "",
    "| 축 | 설정이 말하는 것 | 기대 | 실측 통과율 |",
    "|---|---|---|---:|",
    "| `sad` | 슬픔 · **외로움** · 후회 · 조용한 고백 | 각성 ↓ | **25%** |",
    "| `affectionate` | 애정 표현 · 친밀한 고백 · 다정한 위로 | 각성 ↓ | **35%** |",
    "| `wistful` | 아쉬움 · 서운함 · 미련 | 각성 ↓ | **22%** |",
    "",
    "> ⚠ **아래 \"실제로 만들어진 재료\" 절의 cue 태그는 참고 자료지 판단 근거가 아니다.** 태그는 원하는 발성을 끌어내려고 붙인 수단이고, 결과물이 어떤 감정인지를 말해 주지 않는다. **판단은 소리를 듣고 한다.**",
    "",
    "그 어긋남이 실측으로도 터졌다.",
    "",
    "- 사람 블라인드 라벨 140줄에서 **sad 의도 20줄 중 3줄만 유지**, 8줄이 wistful로 6줄이 anxious로. 최종 sad 5줄.",
    "- `wistful → affectionate` 10줄. 옅은 감정끼리 붙는다.",
    "- 임베딩 프로브도 같은 자리를 지목했었다 — 양 제공자 모두 sad가 최악(25%)이고 가장 붙은 쌍이 sad↔wistful(0.713·0.853). **사람도 같은 방향으로 갈렸다.**",
    "",
    "> 정의문을 고쳐도 **소리는 바뀌지 않는다.** `reference_id`가 그대로이기 때문이다. 바뀌는 것은 어떤 줄이 어느 성우로 가는가(라우팅)뿐이고, 되돌리기 쉽다.",
    "",
    "## 어떻게 채우나",
    "",
    "1. `voice-lab/runs/axis-listening/index.html`을 브라우저로 연다 (같이 생성된다).",
    "2. 축마다 12줄을 듣는다. 같은 성우가 **같은 종류의 문장**을 읽은 것이라 성격이 드러난다.",
    "3. 아래 각 축의 빈칸을 채운다. 설정에 적힌 말을 옮기지 말고 **들은 대로** 적는다.",
    "",
    "---",
    "",
  ].join("\n");

  return `${head}${sections.map(renderAxisSection).join("\n")}\n`;
}

/**
 * 로컬 듣기 페이지(HTML). `voice-lab/runs/axis-listening/`에 두는 것을 전제로
 * 음원을 상대경로로 참조한다. 설계: voice-lab/docs/emotion/audio-probe.md 부록 C
 */
export function renderListeningPage({ sections, generatedAt, stressSet }) {
  const esc = (text) => String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const blocks = sections.map((section) => {
    const rows = (section.listen?.files ?? []).map((file) => `
      <li><audio controls preload="none" src="../${esc(section.listen.run)}/mp3/${esc(file.name)}"></audio>
          <span>${esc(file.text)}</span></li>`).join("");
    // 전담/중립 짝이 있으면 본문에 세우고, 스트레스 샘플은 <details>로 접는다.
    const stressList = rows ? `<ul>${rows}</ul>` : "<p><em>들을 음원을 찾지 못했다.</em></p>";
    const compare = section.compare;
    const pairRows = (compare?.rows ?? []).map((row) => `
      <li><span class="kind">${esc(row.kind)}</span>
          <audio controls preload="none" src="${esc(row.target)}"></audio>
          <audio controls preload="none" src="${esc(row.anchor)}"></audio>
          <span class="text">${esc(row.text)}</span></li>`).join("");
    const body = compare ? `
    <p class="cue">같은 문장을 같은 태그 <b>${(compare.cues ?? []).map((cue) => esc(`[${cue}]`)).join("")}</b>로 —
       왼쪽 = <b>전담 성우</b> v${esc(compare.target_version)} · 오른쪽 = <b>중립 성우</b> v${esc(compare.anchor_version)}.
       태그가 시키는 연기는 양쪽에 똑같이 들어 있다. <b>둘의 차이가 전담 성우의 추가 기여</b>다.</p>
    <ul class="pairs">
      <li class="head"><span class="kind"></span><span>전담 성우</span><span>중립 성우</span><span class="text"></span></li>
      ${pairRows}
    </ul>
    <details class="more"><summary>전담 성우 추가 샘플 — 스트레스 대본 ${section.listen?.files?.length ?? 0}줄 (비교 짝 없음)</summary>${stressList}</details>`
      : stressList;
    return `
  <section>
    <h2>${esc(section.axis)} — ${esc(section.label_ko ?? section.axis)}</h2>
    <p class="def">${section.profile ? esc(section.profile.voice_description) : "자료 없음"}</p>
    <p class="meta">지금 담당: ${section.profile ? esc(section.profile.best_for.join(" · ")) : "—"}
       <br>피하라고 적힌 것: ${section.profile ? esc(section.profile.avoid_for.join(" · ")) : "—"}
       <br>만든 재료: ${section.digest ? `클립 ${section.digest.clips}개 · 대사 ${section.digest.distinct_texts}종 · 통과율 ${pct(section.digest.pass_rate)}` : "자료 없음"}</p>
    ${compare ? "" : `<p class="cue">음성에 붙은 태그: <b>${(section.listen?.applied_cue ?? []).map((cue) => esc(`[${cue}]`)).join("") || "—"}</b>
       — 태그 없는 맨 문장이 아니라 실제 라우팅될 때와 같은 조건이다.</p>`}
    ${body}
  </section>`;
  }).join("");

  return `<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<title>7축 듣기 — 정의를 다시 쓰기 위한 자료</title>
<style>
  :root { color-scheme: light dark; }
  body { font: 15px/1.6 system-ui, sans-serif; max-width: 68rem; margin: 2rem auto; padding: 0 1rem; }
  h1 { font-size: 1.4rem; }
  section { border-top: 1px solid currentColor; padding-top: 1rem; margin-top: 2rem; opacity: .95; }
  h2 { font-size: 1.15rem; margin-bottom: .3rem; }
  .def { margin: .2rem 0; font-weight: 600; }
  .meta { margin: .2rem 0 .4rem; font-size: .86rem; opacity: .75; }
  .cue { margin: 0 0 1rem; font-size: .86rem; }
  ul { list-style: none; padding: 0; margin: 0; }
  li { display: flex; align-items: center; gap: .8rem; padding: .25rem 0; flex-wrap: wrap; }
  audio { height: 2rem; flex: 0 0 16rem; max-width: 100%; }
  li span { flex: 1 1 12rem; font-size: .92rem; }
  .pairs li { display: grid; grid-template-columns: 4.4rem 15rem 15rem 1fr; gap: .2rem .8rem; align-items: center; padding: .3rem 0; }
  .pairs li.head { font-size: .8rem; opacity: .65; padding: 0; }
  .pairs audio { width: 15rem; }
  .pairs .kind { font-size: .78rem; opacity: .6; }
  .pairs .text { font-size: .9rem; }
  @media (max-width: 64rem) {
    .pairs li { grid-template-columns: 1fr 1fr; }
    .pairs .kind, .pairs .text { grid-column: 1 / -1; }
    .pairs audio { width: 100%; }
  }
  details.more { margin: 1rem 0 0; }
  details.more summary { cursor: pointer; font-size: .9rem; opacity: .8; }
</style></head><body>
<h1>7축 듣기 — 정의를 다시 쓰기 위한 자료</h1>
<p>${esc(generatedAt)} · 음원 ${esc(stressSet)} · 축마다 같은 성우가 같은 종류의 문장 12줄을 읽는다.</p>
<p><strong>설정에 적힌 말을 옮기지 말고 들은 대로 판단한다.</strong>
   이 페이지는 로컬 전용이다 — 복제 음성이라 바깥으로 올리지 않는다.</p>
${blocks}
</body></html>
`;
}
