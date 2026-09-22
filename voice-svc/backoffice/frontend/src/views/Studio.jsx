// 제작자용 화면 — 대본을 쓰면 줄별 카드가 되고, 줄마다 감정을 바꾸고 들어본다.
// 엔지니어링 지표는 "진단" 패널에 접어 둔다.
// WS 세션과 Web Audio 스케줄링은 훅 둘(useSocket·useAudioPlayer)이 맡는다.
// 설계: docs/BACKOFFICE-UI.md §4
import { useEffect, useMemo, useRef, useState } from "react";
import { runCatalog } from "../api/runCatalog.js";
import { useAudioPlayer } from "../hooks/useAudioPlayer.js";
import { useSocket } from "../hooks/useSocket.js";

const fmtSec = (seconds) => (seconds == null ? "—" : `${seconds.toFixed(1)}초`);

// ── 최근 세션 — 이 브라우저에만 남는다 ──
// 서버는 제작실 세션을 어디에도 기록하지 않는다(런 카탈로그에도). 세션이 끝나면 `done` 요약의 요점만
// localStorage 에 최근 N건으로 남겨, 방금 들은 것이 어떤 설정이었는지 되짚을 수 있게 한다.
const SESSIONS_KEY = "studio.sessions";
const SESSIONS_MAX = 20;

function loadRecentSessions() {
  try {
    const parsed = JSON.parse(localStorage.getItem(SESSIONS_KEY) ?? "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function rememberSession(summary) {
  const entry = {
    session_id: summary.session_id ?? null,
    at: new Date().toISOString(),
    status: summary.status ?? null,
    voice_id: summary.routing?.voice_id ?? null,
    model: summary.model ?? null,
    line_count: summary.routing?.lines?.length ?? 0,
    first_audio_ms: summary.metrics?.first_audio_ms ?? null,
    audio_seconds: summary.metrics?.audio_seconds ?? null,
  };
  const next = [entry, ...loadRecentSessions().filter((row) => row.session_id !== entry.session_id)].slice(0, SESSIONS_MAX);
  try { localStorage.setItem(SESSIONS_KEY, JSON.stringify(next)); } catch { /* 저장 공간·프라이빗 창 — 화면만 갱신 */ }
  return next;
}

export default function Studio() {
  // ── 서버가 알려주는 것 ──
  const [voiceData, setVoiceData] = useState(null); // models·sets·키 유무
  const [tones, setTones] = useState({});
  const [profiles, setProfiles] = useState([]);     // 분류 후: {id, label}

  // ── 대본과 줄 ──
  const [stage, setStage] = useState("write");
  const [scriptText, setScriptText] = useState("");
  const [lines, setLines] = useState([]);           // {index,text,profile_id,cues,reason}
  const [picked, setPicked] = useState(() => new Set());

  // ── 오디오 테이크 — index → {takes:[{chunks,buffer,stats}], selected, stale} ──
  // 다시 뽑은 테이크는 덮지 않고 쌓인다. AudioBuffer는 ref에 두고 tick으로 리렌더한다.
  const audioRef = useRef(new Map());
  const [, setTick] = useState(0);
  const bump = () => setTick((t) => t + 1);

  // ── 진행 상태 ──
  const [status, setStatusState] = useState({ text: "대본을 입력하세요", tone: "" });
  const [busy, setBusy] = useState(false);
  const [pendingLine, setPendingLine] = useState(null);
  const [toastMsg, setToastMsg] = useState(null);
  const toastTimer = useRef(null);

  // ── 진단 — 초기값 null은 "아직 재지 않음"이고 0과 구분된다 ──
  const [applied, setApplied] = useState(null);     // 서버가 정규화한 실제 적용값
  const [diag, setDiag] = useState({ classifyMs: null, sessionId: null, summary: null });
  const [audibleAt, setAudibleAt] = useState(null);
  const [stalls, setStalls] = useState(null);
  const [timeline, setTimeline] = useState([]);
  const [diagOpen, setDiagOpen] = useState(() => localStorage.getItem("diag") === "1");
  const [recentSessions, setRecentSessions] = useState(loadRecentSessions);
  const playStartRef = useRef(null);

  // ── 설정 폼 ──
  const [form, setForm] = useState({
    set: "", model: "", classifier: "", tier: "", strategy: "", speed: "1", latency: "balanced", sample_rate: "44100",
    chunk_length: "100", temperature: "0.3", top_p: "0.4",
  });
  const [settingsOpen, setSettingsOpen] = useState(false);

  const configRef = useRef(null);                   // plan이 준 적용값 (sample_rate 등)
  const receivingRef = useRef(null);
  const incomingRef = useRef(null);
  const autoPlayRef = useRef(false);
  const timelineRef = useRef(null);

  const player = useAudioPlayer();

  function setStatus(text, tone = "") { setStatusState({ text, tone }); }

  function toast(message) {
    setToastMsg(message);
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToastMsg(null), 2600);
  }

  function log(kind, text, at = null) {
    setTimeline((rows) => [...rows, { kind, text, at }]);
  }
  useEffect(() => {
    timelineRef.current?.scrollTo({ top: timelineRef.current.scrollHeight });
  }, [timeline]);

  /** 그 줄의 현재 테이크. 재생·내려받기·지표는 전부 이걸 본다. */
  function activeTake(index) {
    const entry = audioRef.current.get(index);
    if (!entry?.takes.length) return null;
    return entry.takes[entry.selected] ?? null;
  }
  const isReady = (index) => Boolean(activeTake(index)?.buffer) && !audioRef.current.get(index)?.stale;

  // ── 서버 이벤트 ──
  function onEvent(message) {
    switch (message.type) {
      case "timeline": {
        const entry = message.entry;
        log(entry.type, entry.message ?? (entry.index !== undefined ? `#${entry.index + 1} ${entry.profile ?? ""}` : entry.model ?? ""), entry.at);
        break;
      }
      case "classifying":
        setStatus(`${message.lines}줄 감정 분석 중… (OpenAI ${message.calls ?? 1}회)`, "busy");
        break;
      // 스트리밍 미리보기 — 줄이 분류되는 즉시 카드를 띄운다. 같은 줄이 다시 올 수
      // 있어 index로 갈아 끼우고, 뒤에 오는 classified가 전량을 덮는다.
      // 체감 지연 실측: archive/voice-lab-research-20260916/voice-lab/docs/classification/latency-bench.md §화면에 인용된 실측치 (보관)
      case "classified-line":
        setLines((all) => {
          const line = message.line;
          const next = all.filter((item) => item.index !== line.index);
          next.push({ index: line.index, text: line.text, profile_id: line.emotion, cues: line.cues, reason: line.reason });
          next.sort((a, b) => a.index - b.index);
          return next;
        });
        setStatus(`감정 분석 중… ${message.count}/${message.total}`, "busy");
        break;
      case "classified":
        setDiag((d) => ({ ...d, classifyMs: message.classify_ms, firstLineMs: message.first_line_ms, classifier: message.model, tier: message.tier, strategy: message.strategy }));
        break;
      case "plan":
        configRef.current = message.config;
        setApplied(message.config);
        setDiag((d) => ({ ...d, sessionId: message.session_id }));
        if (message.reused?.length) log("cache", `${message.reused.length}줄 재사용`);
        break;
      case "line-start":
        receivingRef.current = message.index;
        incomingRef.current = [];
        setPendingLine(message.index);
        setStatus(`${message.index + 1}번째 줄 만드는 중…`, "busy");
        break;
      case "line-end":
        finishLine(message.index, message.stats, message.take);
        break;
      case "take-selected":
        bump();
        break;
      case "line-all-cached":
        setStatus("이미 만들어져 있어요");
        break;
      case "failed":
        setStatus(message.message, "error");
        log("error", message.message);
        toast(message.message);
        break;
      case "done":
        setDiag((d) => ({ ...d, summary: message.summary }));
        setRecentSessions(rememberSession(message.summary));
        setStatus(lines.length ? "재생 준비됨" : "완료");
        log("done", message.summary.status);
        break;
      default:
        break;
    }
  }

  function onBinary(chunk) {
    if (receivingRef.current === null) return;
    incomingRef.current?.push(chunk);
  }

  const socket = useSocket({ url: runCatalog.studioSocketUrl(), onEvent, onBinary });

  function finishLine(index, stats, takeInfo) {
    const chunks = incomingRef.current ?? [];
    receivingRef.current = null;
    incomingRef.current = null;
    setPendingLine(null);

    const take = { chunks, stats, buffer: player.toAudioBuffer(chunks, configRef.current.sample_rate) };

    // 테이크 위치는 서버가 알려준다. 0이면 목록을 새로 시작한다.
    const entry = audioRef.current.get(index);
    if (!entry || takeInfo?.position === 0) audioRef.current.set(index, { takes: [take], selected: 0, stale: false });
    else {
      entry.takes.push(take);
      entry.selected = entry.takes.length - 1;
      entry.stale = false;
    }
    bump();

    // 자동 재생이 예약돼 있으면 첫 줄이 준비되는 즉시 재생을 시작한다.
    if (!player.isPlaying && autoPlayRef.current) {
      autoPlayRef.current = false;
      startPlayback(linesRef.current.map((line) => line.index), linesRef.current.findIndex((line) => line.index === index));
    }
  }

  // 이벤트 핸들러가 읽는 최신 줄 목록.
  const linesRef = useRef(lines);
  useEffect(() => { linesRef.current = lines; }, [lines]);

  // ── 재생 ──
  function startPlayback(order, position = 0) {
    if (stalls === null) setStalls(0);
    player.playFrom(order, position, {
      getBuffer: (index) => activeTake(index)?.buffer ?? null,
      onStall: () => setStalls((s) => (s ?? 0) + 1),
      onFirstSound: () => {
        // 첫 소리까지의 시간. 기준점은 [만들기]를 누른 시각(playStartRef)이다.
        if (audibleAt === null && playStartRef.current !== null) {
          setAudibleAt(Math.round(performance.now() - playStartRef.current));
        }
      },
    });
  }

  // ── 흐름 ──
  async function analyze() {
    const text = scriptText.trim();
    if (!text) { toast("대본을 먼저 입력해 주세요."); return; }
    setBusy(true);
    setStatus("감정 분석 중…", "busy");
    // 성우 목록을 부팅 때 받은 세트 정보로 먼저 채운다. classified가 오면 덮는다.
    const activeSet = voiceData?.voices.find((voice) => voice.id === form.set);
    if (activeSet) setProfiles(activeSet.emotions.map((entry) => ({ id: entry.emotion, label: entry.display_name ?? entry.emotion })));
    setLines([]);
    audioRef.current.clear();
    setPicked(new Set());
    setStage("script");
    try {
      await socket.connect();
      socket.send({
        type: "classify", text, voice_id: form.set, config: readConfig(),
        ...(form.classifier ? { classifier_model: form.classifier } : {}),
        ...(form.tier ? { service_tier: form.tier } : {}),
        ...(form.strategy ? { classify_strategy: form.strategy } : {}),
      });
      const result = await socket.expect("classified");
      // 미리보기로 채워 둔 성우·줄 목록을 최종 결과로 덮는다.
      setProfiles(result.profiles.map((profile) => ({ id: profile.id, label: profile.short_label ?? profile.id })));
      setLines(result.lines.map((line) => ({
        index: line.index, text: line.text, profile_id: line.emotion, cues: line.cues, reason: line.reason,
      })));
      setStatus("감정을 확인하고 만들어 보세요");
    } catch (error) {
      setStatus(error.message, "error");
      toast(error.message);
      setStage("write"); // 분류 실패 시 대본 화면으로 되돌린다
    } finally {
      setBusy(false);
    }
  }

  function backToWrite() {
    player.stop();
    setScriptText(lines.map((line) => line.text).join("\n"));
    setStage("write");
    setStatus("대본을 입력하세요");
  }

  function readConfig() {
    return {
      model: form.model,
      sample_rate: Number(form.sample_rate),
      latency: form.latency,
      chunk_length: Number(form.chunk_length),
      temperature: Number(form.temperature),
      top_p: Number(form.top_p),
      speed: Number(form.speed),
    };
  }

  /**
   * 줄을 생성한다. `only`가 null이면 전량, 배열이면 그 index들만.
   * `force = true`면 캐시를 쓰지 않고 테이크를 새로 뽑는다.
   */
  async function synthesize(only = null, force = false) {
    // 판정(primary_emotion·intensity·reason)은 싣지 않는다 — 서버 보관본을 쓴다.
    const payload = linesRef.current.map((line) => ({
      index: line.index, text: line.text, emotion: line.profile_id, cues: line.cues,
    }));
    playStartRef.current = performance.now();
    setAudibleAt(null);
    setStalls(null);
    setBusy(true);
    autoPlayRef.current = only === null || only.length === linesRef.current.length; // 전량 생성이면 자동 재생
    try {
      await socket.connect();
      socket.send({ type: "synthesize", lines: payload, only, force, config: readConfig() });
      // 종료 이벤트는 done, 전부 캐시면 line-all-cached만 온다.
      await Promise.race([socket.expect("done", 180_000), socket.expect("line-all-cached", 180_000)]);
    } catch (error) {
      setStatus(error.message, "error");
      toast(error.message);
    } finally {
      setBusy(false);
    }
  }

  function onSynthesizeClick() {
    if (!lines.length) return;
    // [전체 만들기]는 언제나 전량 force 생성이다.
    synthesize(lines.map((line) => line.index), true);
  }

  function stepTake(index, delta) {
    const entry = audioRef.current.get(index);
    if (!entry) return;
    const next = entry.selected + delta;
    if (next < 0 || next >= entry.takes.length) return;
    entry.selected = next;
    bump();
    socket.send({ type: "select-take", index, take: next });
  }

  /** 그 줄의 기존 테이크를 stale로 표시한다(대사·감정·생성 설정이 바뀔 때). */
  function markStale(index) {
    const entry = audioRef.current.get(index);
    if (entry) entry.stale = true;
    bump();
  }

  function markAllStale(label) {
    if (!linesRef.current.length) return;
    for (const line of linesRef.current) markStale(line.index);
    toast(`${label}을(를) 바꿨습니다. 다시 만들어야 반영됩니다.`);
  }

  function download() {
    const ready = lines.map((line) => activeTake(line.index)).filter((take) => take?.chunks?.length);
    if (!ready.length) return;
    const rate = configRef.current.sample_rate;
    const parts = [];
    const gap = new Uint8Array(Math.round(rate * 0.12) * 2);
    ready.forEach((take, position) => {
      if (position) parts.push(gap);
      parts.push(...take.chunks);
    });
    const dataLength = parts.reduce((sum, part) => sum + part.length, 0);
    const header = new DataView(new ArrayBuffer(44));
    const ascii = (offset, text) => { for (let i = 0; i < text.length; i += 1) header.setUint8(offset + i, text.charCodeAt(i)); };
    ascii(0, "RIFF"); header.setUint32(4, 36 + dataLength, true); ascii(8, "WAVE");
    ascii(12, "fmt "); header.setUint32(16, 16, true); header.setUint16(20, 1, true); header.setUint16(22, 1, true);
    header.setUint32(24, rate, true); header.setUint32(28, rate * 2, true); header.setUint16(32, 2, true); header.setUint16(34, 16, true);
    ascii(36, "data"); header.setUint32(40, dataLength, true);
    const blob = new Blob([header.buffer, ...parts], { type: "audio/wav" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `voice-${Date.now()}.wav`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // ── 부팅: 세트·톤 로드, 테마·진단 상태 ──
  useEffect(() => {
    Promise.all([runCatalog.studioVoices(), runCatalog.studioVoiceCapabilities(), runCatalog.studioTones()])
      .then(([catalog, capabilities, tonesData]) => {
        const voices = { ...capabilities, ...catalog };
        setVoiceData(voices);
        setTones(tonesData.tones);
        setForm((f) => ({
          ...f,
          model: voices.model,
          classifier: voices.classifier_model ?? "",
          tier: voices.service_tier ?? "",
          strategy: voices.classify_strategy ?? "",
          set: voices.voices[0]?.id ?? "",
        }));
        const missing = [];
        if (!voices.has_key) missing.push("FISH_AUDIO_API_KEY");
        if (!voices.has_openai_key) missing.push("OPENAI_API_KEY");
        if (missing.length) setStatus(`${missing.join(", ")}가 없습니다`, "error");
      })
      .catch((error) => setStatus(error.message === "invalid or missing token" ? "API 토큰이 맞지 않습니다 (backoffice/.env 확인)" : "서버에서 Voice 목록을 읽지 못했습니다", "error"));
  }, []);

  useEffect(() => { document.body.dataset.stage = stage; }, [stage]);
  useEffect(() => { document.body.classList.toggle("diag", diagOpen); localStorage.setItem("diag", diagOpen ? "1" : "0"); }, [diagOpen]);

  // 설정 팝오버 — 바깥 클릭·Esc로 닫힌다
  useEffect(() => {
    if (!settingsOpen) return;
    const close = () => setSettingsOpen(false);
    const onKey = (event) => { if (event.key === "Escape") close(); };
    document.addEventListener("click", close);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("click", close); document.removeEventListener("keydown", onKey); };
  }, [settingsOpen]);

  function toggleTheme() {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
  }

  // ── 파생값 ──
  const readyCount = lines.filter((line) => isReady(line.index)).length;
  const staleCount = lines.length - readyCount;
  const playableOrder = lines.filter((line) => activeTake(line.index)?.buffer).map((line) => line.index);
  const playingIndex = player.nowPlaying && player.nowPlaying.position < player.nowPlaying.order.length
    ? player.nowPlaying.order[player.nowPlaying.position] : null;
  const synthLabel = readyCount === 0
    ? `전체 만들기 (Fish ${lines.length}회)`
    : `전체 다시 뽑기 (Fish ${lines.length}회)`;
  const summaryText = lines.length
    ? (staleCount === 0 ? `${lines.length}줄 모두 준비됨` : `${lines.length}줄 · ${staleCount}줄 만들어야 함`)
    : "";
  // 감정 분석 OpenAI 호출 수 — full은 1회, accum-last는 줄마다 1회다.
  // 분석 결과가 아직 없으면 대본의 빈 줄을 뺀 줄 수로 센다.
  const scriptLineCount = lines.length || scriptText.split(/\r?\n/).filter((text) => text.trim()).length;
  const analyzeCalls = form.strategy === "accum-last" ? scriptLineCount : 1;
  const strategyLabel = (value) => (value === "accum-last"
    ? `줄별 문맥 (OpenAI ${scriptLineCount || "줄 수"}회)`
    : "전체 한 번에 (OpenAI 1회)");
  const metrics = diag.summary?.metrics;
  const keyMissing = voiceData && [
    ...(!voiceData.has_key ? ["FISH_AUDIO_API_KEY"] : []),
    ...(!voiceData.has_openai_key ? ["OPENAI_API_KEY"] : []),
  ];

  // 생성 결과를 바꾸는 컨트롤의 onChange — 값을 넣고 모든 줄을 stale로 표시한다.
  const genControl = (key, label) => (event) => {
    setForm((f) => ({ ...f, [key]: event.target.value }));
    markAllStale(label);
  };

  return (
    <>
      <header className="topbar">
        <div className="topbar-left">
          <h1>보이스 미리듣기</h1>
          <div className="controls">
            <label className="field inline">
              <span className="field-label">목소리(Voice)</span>
              <select value={form.set} aria-label="목소리(Voice)"
                onChange={(event) => { setForm((f) => ({ ...f, set: event.target.value })); if (lines.length) toast("목소리를 바꾸면 감정 분석부터 다시 해야 합니다."); }}>
                {(voiceData?.voices ?? []).map((voice) => <option key={voice.id} value={voice.id}>{voice.name}</option>)}
              </select>
            </label>
            <label className="field inline">
              <span className="field-label">모델</span>
              <select value={form.model} aria-label="음성 모델" onChange={genControl("model", "모델")}>
                {(voiceData?.models ?? []).map((model) => <option key={model} value={model}>{model}</option>)}
              </select>
            </label>
            <label className="field inline">
              <span className="field-label">분류기</span>
              {/* 분류기 선택. 기존 테이크를 stale로 만들지 않고 다음 [감정 분석]부터
                  반영된다. 목록은 서버의 voices 응답이 준다. */}
              <select value={form.classifier} aria-label="감정 분류기 모델"
                onChange={(event) => { setForm((f) => ({ ...f, classifier: event.target.value })); if (lines.length) toast("분류기를 바꿨습니다 — 다음 감정 분석부터 적용됩니다."); }}>
                {(voiceData?.classifier_models ?? (voiceData?.classifier_model ? [voiceData.classifier_model] : [])).map((model) => (
                  <option key={model} value={model}>{model}</option>
                ))}
              </select>
            </label>
            <label className="field inline">
              <span className="field-label">처리</span>
              {/* OpenAI 처리 큐(service_tier) 선택. 다음 [감정 분석]부터 적용된다. */}
              <select value={form.tier} aria-label="OpenAI 처리 모드"
                onChange={(event) => { setForm((f) => ({ ...f, tier: event.target.value })); if (lines.length) toast("처리 모드를 바꿨습니다 — 다음 감정 분석부터 적용됩니다."); }}>
                {(voiceData?.service_tiers ?? (voiceData?.service_tier ? [voiceData.service_tier] : [])).map((tier) => (
                  <option key={tier} value={tier}>{tier === "fast" ? "패스트 (프리미엄)" : "표준"}</option>
                ))}
              </select>
            </label>
            <label className="field inline">
              <span className="field-label">문맥</span>
              {/* 분류 입력 전략(classify_strategy) 선택. full은 OpenAI 1회,
                  accum-last는 줄마다 1회를 부르고 라벨이 그 수를 표시한다.
                  전략 비교 실측: archive/voice-lab-research-20260916/voice-lab/docs/classification/latency-bench.md §화면에 인용된 실측치 (보관) */}
              <select value={form.strategy} aria-label="분류 입력 전략"
                onChange={(event) => {
                  const next = event.target.value;
                  setForm((f) => ({ ...f, strategy: next }));
                  toast(next === "accum-last"
                    ? `줄별 문맥으로 바꿨습니다 — 다음 감정 분석은 OpenAI ${scriptLineCount || "줄 수"}회입니다.`
                    : "전체 문맥으로 바꿨습니다 — 다음 감정 분석부터 적용됩니다.");
                }}>
                {(voiceData?.classify_strategies ?? (voiceData?.classify_strategy ? [voiceData.classify_strategy] : [])).map((value) => (
                  <option key={value} value={value}>{strategyLabel(value)}</option>
                ))}
              </select>
            </label>
            <label className="field inline">
              <span className="field-label">속도</span>
              <select value={form.speed} aria-label="말하기 속도" onChange={genControl("speed", "속도")}>
                <option value="0.85">느리게</option>
                <option value="1">보통</option>
                <option value="1.15">빠르게</option>
              </select>
            </label>

            <div className="popover-wrap">
              <button className="ghost-button" type="button" aria-expanded={settingsOpen}
                onClick={(event) => { event.stopPropagation(); setSettingsOpen((open) => !open); }}>설정</button>
              {settingsOpen && (
                <div className="popover" role="dialog" aria-label="생성 설정" onClick={(event) => event.stopPropagation()}>
                  <h2>생성 설정</h2>
                  <div className="field-grid">
                    <label className="field"><span className="field-label">latency</span>
                      <select value={form.latency} onChange={genControl("latency", "latency")}>
                        <option value="balanced">balanced</option><option value="normal">normal</option>
                      </select>
                    </label>
                    <label className="field"><span className="field-label">sample_rate</span>
                      <select value={form.sample_rate} onChange={genControl("sample_rate", "sample_rate")}>
                        <option value="44100">44100</option><option value="24000">24000</option><option value="16000">16000</option>
                      </select>
                    </label>
                    <label className="field"><span className="field-label">chunk_length</span>
                      <input type="number" value={form.chunk_length} min="30" max="300" step="10" onChange={genControl("chunk_length", "chunk_length")} />
                    </label>
                    <label className="field"><span className="field-label">temperature</span>
                      <input type="number" value={form.temperature} min="0" max="1" step="0.1" onChange={genControl("temperature", "temperature")} />
                    </label>
                    <label className="field"><span className="field-label">top_p</span>
                      <input type="number" value={form.top_p} min="0.01" max="1" step="0.1" onChange={genControl("top_p", "top_p")} />
                    </label>
                  </div>
                  <p className="assist">바꾸면 이미 만든 줄도 다시 만들어야 반영됩니다.</p>
                </div>
              )}
            </div>
          </div>
        </div>
        <div className="topbar-right">
          <span className="status" role="status" aria-live="polite" data-tone={status.tone}>{status.text}</span>
          <button className="icon-button" type="button" aria-label="밝은 화면과 어두운 화면 전환" title="테마 전환" onClick={toggleTheme}>◐</button>
          <button className="ghost-button" type="button" aria-pressed={diagOpen} onClick={() => setDiagOpen((open) => !open)}>진단</button>
        </div>
      </header>

      <main>
        {stage === "write" && (
          <section className="stage">
            <label className="sr-only" htmlFor="script">대본</label>
            <textarea id="script" rows={12} spellCheck={false} value={scriptText}
              placeholder={"한 줄에 한 마디씩 적어주세요.\n\n오빠가 방에서 뒹굴고 싶다고 하니까, 나도 모르게 오빠 방 풍경을 상상한 거지.\n내가 너무 앞서갔나? 헤헤.\n솔직히 말해 봐."}
              onChange={(event) => setScriptText(event.target.value)} />
            <div className="stage-actions">
              {/* 버튼 라벨이 이번 분석의 OpenAI 호출 수를 표시한다. */}
              <button className="primary-button" type="button" disabled={busy} onClick={analyze}>감정 분석 (OpenAI {analyzeCalls}회)</button>
              <p className="assist">각 줄에 어울리는 감정을 AI가 골라줍니다. 그다음 직접 바꿀 수 있어요.</p>
            </div>
          </section>
        )}

        {stage === "script" && (
          <section className="stage">
            <div className="script-head">
              <button className="ghost-button" type="button" onClick={backToWrite}>← 대본 고치기</button>
              <div className="script-head-right">
                <span className="assist">{summaryText}</span>
                <button className="primary-button" type="button" disabled={busy} onClick={onSynthesizeClick}>{synthLabel}</button>
              </div>
            </div>
            <ol className="lines">
              {lines.map((line) => (
                <LineCard key={line.index} line={line} profiles={profiles} tones={tones}
                  entry={audioRef.current.get(line.index)} take={activeTake(line.index)}
                  picked={picked.has(line.index)} busy={busy}
                  state={playingIndex === line.index ? "playing" : pendingLine === line.index ? "pending" : null}
                  onPick={(checked) => setPicked((set) => { const next = new Set(set); if (checked) next.add(line.index); else next.delete(line.index); return next; })}
                  onPlay={() => startPlayback([line.index])}
                  onText={(value) => { setLines((all) => all.map((item) => item.index === line.index ? { ...item, text: value } : item)); markStale(line.index); }}
                  onTone={(value) => { setLines((all) => all.map((item) => item.index === line.index ? { ...item, profile_id: value } : item)); markStale(line.index); }}
                  onReroll={() => synthesize([line.index], true)}
                  onStepTake={(delta) => stepTake(line.index, delta)} />
              ))}
            </ol>
          </section>
        )}
      </main>

      {picked.size > 0 && (
        <div className="selection-bar" role="region" aria-label="선택한 줄">
          <span>{picked.size}줄 선택됨</span>
          <button className="primary-button small" type="button" disabled={busy}
            onClick={() => synthesize([...picked].sort((a, b) => a - b), true)}>
            선택한 줄 다시 뽑기 (Fish {picked.size}회)
          </button>
          <button className="ghost-button" type="button" onClick={() => setPicked(new Set())}>선택 해제</button>
        </div>
      )}

      {stage === "script" && (
        <div className="player" role="region" aria-label="재생">
          <button className="play-button" type="button" aria-label={player.isPlaying ? "일시정지" : "재생"}
            onClick={() => {
              if (player.isPlaying) { player.stop(); return; }
              if (!playableOrder.length) { toast("먼저 음성을 만들어 주세요."); return; }
              startPlayback(playableOrder);
            }}>
            {player.isPlaying ? "❚❚" : "▶"}
          </button>
          <div className="player-body">
            <div className="player-line">
              <span>
                {playingIndex !== null
                  ? `${playingIndex + 1}. ${lines.find((line) => line.index === playingIndex)?.text ?? ""}`
                  : playableOrder.length ? "재생 준비됨" : "—"}
              </span>
            </div>
            <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100}
              aria-valuenow={player.nowPlaying ? Math.round((player.nowPlaying.position / player.nowPlaying.order.length) * 100) : 0}>
              <div className="progress-fill" style={{ width: `${player.nowPlaying ? Math.round((player.nowPlaying.position / player.nowPlaying.order.length) * 100) : 0}%` }} />
            </div>
          </div>
          <span className="player-count">{playableOrder.length} / {lines.length}</span>
          <button className="ghost-button" type="button" disabled={!playableOrder.length} onClick={download}>내려받기</button>
        </div>
      )}

      {diagOpen && (
        <aside className="diagnostics" aria-label="진단 정보">
          <div className="diag-grid">
            <section>
              <h2>이번 세션</h2>
              <dl className="metrics">
                <div><dt>분류</dt><dd>{diag.classifyMs === null ? "—" : `${diag.classifyMs}ms`}</dd></div>
                <div><dt>분류 첫 줄</dt><dd>{diag.firstLineMs == null ? "—" : `${diag.firstLineMs}ms`}</dd></div>
                <div><dt>첫 오디오 도착</dt><dd>{metrics?.first_audio_ms ? `${metrics.first_audio_ms}ms` : "—"}</dd></div>
                <div><dt>첫 소리 재생</dt><dd>{audibleAt === null ? "—" : `${audibleAt}ms`}</dd></div>
                <div><dt>생성 / 오디오</dt><dd>{metrics?.audio_seconds ? `${(metrics.total_ms / 1000).toFixed(1)}초 → ${metrics.audio_seconds.toFixed(1)}초 (${metrics.realtime_factor}×)` : "—"}</dd></div>
                <div><dt>수신</dt><dd>{metrics ? `${(metrics.audio_bytes / 1024).toFixed(0)} KB · ${metrics.audio_chunks} 청크` : "—"}</dd></div>
                <div><dt>재생 대기</dt><dd>{stalls === null ? "—" : String(stalls)}</dd></div>
                <div><dt>세션</dt><dd>{diag.sessionId ?? "—"}</dd></div>
              </dl>
            </section>

            <section>
              <h2>최근 세션 (이 브라우저)</h2>
              {recentSessions.length === 0 ? (
                <p className="assist">아직 끝난 세션이 없습니다. 서버는 제작실 세션을 기록하지 않습니다.</p>
              ) : (
                <table className="table">
                  <thead><tr><th>시각</th><th>상태</th><th>Voice</th><th>모델</th><th>줄</th><th>첫 오디오</th><th>길이</th></tr></thead>
                  <tbody>
                    {recentSessions.map((row) => (
                      <tr key={row.session_id ?? row.at}>
                        <td>{row.at.replace("T", " ").slice(5, 19)}</td>
                        <td>{row.status ?? "—"}</td>
                        <td className="cell-text">{row.voice_id ? row.voice_id.slice(0, 8) : "—"}</td>
                        <td>{row.model ?? "—"}</td>
                        <td>{row.line_count}</td>
                        <td>{row.first_audio_ms == null ? "—" : `${row.first_audio_ms}ms`}</td>
                        <td>{fmtSec(row.audio_seconds)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>

            <section>
              <h2>적용된 설정</h2>
              <dl className="metrics">
                <div><dt>모델</dt><dd>{applied?.model ?? "—"}</dd></div>
                <div><dt>sample_rate</dt><dd>{applied ? `${applied.sample_rate}Hz` : "—"}</dd></div>
                <div><dt>latency</dt><dd>{applied?.latency ?? "—"}</dd></div>
                <div><dt>chunk_length</dt><dd>{applied?.chunk_length ?? "—"}</dd></div>
                <div><dt>temperature / top_p</dt><dd>{applied ? `${applied.temperature} / ${applied.top_p}` : "—"}</dd></div>
                <div><dt>speed</dt><dd>{applied ? `${applied.speed ?? 1}×` : "—"}</dd></div>
                <div><dt>분류기</dt><dd>{diag.classifier ?? form.classifier ?? "—"}</dd></div>
                <div><dt>처리 모드</dt><dd>{diag.tier ?? form.tier ?? "—"}</dd></div>
                <div><dt>입력 전략</dt><dd>{diag.strategy ?? form.strategy ?? "—"}</dd></div>
              </dl>
              <p className="assist">
                {voiceData
                  ? (keyMissing.length ? `${keyMissing.join(", ")} 없음 — 저장소 루트 .env 확인` : "키 감지됨")
                  : ""}
              </p>
            </section>

            <section className="diag-log">
              <h2>이벤트</h2>
              <div className="timeline" ref={timelineRef}>
                {timeline.map((row, position) => (
                  <div key={position} className={`row-log kind-${row.kind}`}>
                    <span className="at">{row.at === null ? "" : `${Math.round(row.at)}ms`}</span>
                    <span className="kind">{row.kind}</span>
                    <span className="text">{row.text}</span>
                  </div>
                ))}
              </div>
            </section>
          </div>
        </aside>
      )}

      {toastMsg && <div className="toast" role="alert">{toastMsg}</div>}
    </>
  );
}

function LineCard({ line, profiles, tones, entry, take, picked, busy, state, onPick, onPlay, onText, onTone, onReroll, onStepTake }) {
  const textRef = useRef(null);
  useEffect(() => {
    const node = textRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${node.scrollHeight}px`;
  }, [line.text]);

  const tone = tones[line.profile_id] ?? { hue: "slate" };
  const total = entry?.takes.length ?? 0;
  const num = line.index + 1;

  return (
    <li className="line" data-index={line.index} data-picked={String(picked)} {...(state ? { "data-state": state } : {})}>
      <input type="checkbox" className="line-pick" aria-label={`${num}번째 줄 선택`}
        checked={picked} onChange={(event) => onPick(event.target.checked)} />
      <button type="button" className="line-play" aria-label={`${num}번째 줄 듣기`}
        disabled={!take?.buffer} onClick={onPlay}>▶</button>

      <div className="line-main">
        <textarea ref={textRef} className="line-text" rows={1} value={line.text}
          aria-label={`${num}번째 대사`} onChange={(event) => onText(event.target.value)} />
        <div className="line-meta">
          <select className="tone" aria-label={`${num}번째 줄 감정`} value={line.profile_id}
            style={{ "--tone-fg": `var(--tone-${tone.hue})`, "--tone-bg": `var(--tone-${tone.hue}-bg)` }}
            onChange={(event) => onTone(event.target.value)}>
            {profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.label}</option>)}
          </select>
          <span className="cues">{line.cues.map((cue) => `[${cue}]`).join("")}</span>
          {total >= 2 && (
            <span className="takes">
              <button type="button" aria-label={`${num}번째 줄 이전 테이크`} disabled={entry.selected === 0} onClick={() => onStepTake(-1)}>‹</button>
              <span className="count">{entry.selected + 1}/{total}</span>
              <button type="button" aria-label={`${num}번째 줄 다음 테이크`} disabled={entry.selected === total - 1} onClick={() => onStepTake(1)}>›</button>
            </span>
          )}
          {entry?.stale && <span className="badge stale">다시 만들어야 함</span>}
          <span className="reason">{line.reason ?? ""}</span>
        </div>
      </div>

      <div className="line-side">
        <button type="button" className="line-reroll" title="이 줄만 다시 뽑기 (Fish 1회)"
          aria-label={`${num}번째 줄 다시 뽑기`} disabled={busy} onClick={onReroll}>↻</button>
        <span className="line-dur">{take ? fmtSec(take.stats.seconds) : ""}</span>
        <span className="line-diag">
          {take ? `open ${take.stats.open_ms}ms · TTFB ${take.stats.first_audio_ms}ms · ${(take.stats.bytes / 1024).toFixed(0)}KB${total > 1 ? ` · take ${entry.selected + 1}/${total}` : ""}` : ""}
        </span>
      </div>
    </li>
  );
}
