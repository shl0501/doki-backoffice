// Web Audio 재생 훅 — 줄 단위 AudioBuffer를 순서대로 이어 재생한다.
// 설계: docs/BACKOFFICE-UI.md §4
import { useEffect, useRef, useState } from "react";

// 줄 사이 무음(ms). 제품 API 합본과 같은 값이다 — 계약: docs/product-api-v1.md §저작 오프닝 자산
const LINE_GAP_MS = 120;

export function useAudioPlayer() {
  const ctxRef = useRef(null);
  const runRef = useRef(null);
  // 화면 갱신용 스냅샷. 재생 제어에 쓰는 상태는 runRef가 든다.
  const [nowPlaying, setNowPlaying] = useState(null); // {order, position}

  function audioContext() {
    if (!ctxRef.current) ctxRef.current = new AudioContext();
    return ctxRef.current;
  }

  /** 받은 pcm 조각들을 하나의 AudioBuffer로. 16bit LE mono 가정(계약 고정). */
  function toAudioBuffer(chunks, sampleRate) {
    const total = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
    const merged = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) { merged.set(chunk, offset); offset += chunk.length; }
    const frames = Math.floor(merged.length / 2);
    const view = new DataView(merged.buffer, 0, frames * 2);
    const buffer = audioContext().createBuffer(1, frames, sampleRate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < frames; i += 1) channel[i] = view.getInt16(i * 2, true) / 32768;
    return buffer;
  }

  function stop() {
    const run = runRef.current;
    if (run?.source) {
      run.source.onended = null;
      try { run.source.stop(); } catch { /* 이미 끝남 */ }
    }
    runRef.current = null;
    setNowPlaying(null);
  }

  /**
   * order의 줄들을 순서대로 잇는다.
   * getBuffer가 null을 주면 그 줄을 건너뛰고 onStall을 부른다.
   */
  function playFrom(order, position = 0, { getBuffer, onStall, onFirstSound } = {}) {
    stop();
    const run = { order, position, source: null, getBuffer, onStall, onFirstSound };
    runRef.current = run;
    step(run);
  }

  function step(run) {
    if (runRef.current !== run) return;
    if (run.position >= run.order.length) { stop(); return; }

    const index = run.order[run.position];
    const buffer = run.getBuffer(index);
    if (!buffer) {
      run.onStall?.(index);
      run.position += 1;
      return step(run);
    }

    const source = audioContext().createBufferSource();
    source.buffer = buffer;
    source.connect(audioContext().destination);
    source.onended = () => {
      if (runRef.current !== run) return;
      run.position += 1;
      setNowPlaying({ order: run.order, position: run.position });
      setTimeout(() => { if (runRef.current === run) step(run); }, LINE_GAP_MS);
    };
    run.source = source;
    setNowPlaying({ order: run.order, position: run.position });
    source.start();
    run.onFirstSound?.();
  }

  useEffect(() => () => { stop(); ctxRef.current?.close(); }, []);

  return { toAudioBuffer, playFrom, stop, nowPlaying, isPlaying: nowPlaying !== null };
}
