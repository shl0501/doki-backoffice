// WebSocket 세션 훅 — connect/send/expect를 내준다.
// 이벤트는 도착 순서대로 처리한다. 오디오 프레임에는 줄 번호가 없고
// line-start → 바이너리… → line-end 괄호로만 소속이 정해진다.
// 설계: docs/BACKOFFICE-UI.md §4
import { useEffect, useRef } from "react";
import { apiToken } from "../api/client.js";

export function useSocket({ url, onEvent, onBinary }) {
  const socketRef = useRef(null);
  const waitersRef = useRef([]);
  // 핸들러는 렌더마다 갱신한다.
  const onEventRef = useRef(onEvent);
  const onBinaryRef = useRef(onBinary);
  useEffect(() => { onEventRef.current = onEvent; onBinaryRef.current = onBinary; });

  function settle(message, error) {
    const pending = waitersRef.current;
    if (error) {
      waitersRef.current = [];
      for (const waiter of pending) waiter.reject(error);
      return;
    }
    const matched = pending.filter((waiter) => waiter.type === message.type);
    if (!matched.length) return;
    waitersRef.current = pending.filter((waiter) => waiter.type !== message.type);
    for (const waiter of matched) waiter.resolve(message);
  }

  function expect(type, timeoutMs = 90_000) {
    return new Promise((resolve, reject) => {
      const waiter = { type, resolve, reject };
      waitersRef.current.push(waiter);
      setTimeout(() => {
        if (!waitersRef.current.includes(waiter)) return;
        waitersRef.current = waitersRef.current.filter((item) => item !== waiter);
        reject(new Error("서버 응답이 없습니다."));
      }, timeoutMs);
    });
  }

  function onMessage(event) {
    if (event.data instanceof ArrayBuffer) {
      onBinaryRef.current?.(new Uint8Array(event.data));
      return;
    }
    const message = JSON.parse(event.data);
    onEventRef.current?.(message);
    if (message.type === "failed") settle(null, new Error(message.message));
    else settle(message);
  }

  /**
   * 연결 + auth 프레임 왕복까지 끝난 소켓을 돌려준다.
   * auth 프레임은 토큰 검사가 꺼진 서버에도 항상 보낸다.
   */
  async function connect() {
    if (socketRef.current?.readyState === WebSocket.OPEN) return socketRef.current;
    const socket = await new Promise((resolve, reject) => {
      const candidate = new WebSocket(url);
      candidate.binaryType = "arraybuffer";
      candidate.addEventListener("open", () => resolve(candidate));
      candidate.addEventListener("message", onMessage);
      candidate.addEventListener("error", () => reject(new Error("서버에 연결하지 못했습니다.")));
      candidate.addEventListener("close", () => {
        settle(null, new Error("연결이 끊겼습니다."));
        if (socketRef.current === candidate) socketRef.current = null;
      });
    });
    socketRef.current = socket;
    const authed = expect("authed", 10_000);
    socket.send(JSON.stringify({ type: "auth", token: apiToken }));
    await authed;
    return socket;
  }

  function send(payload) {
    if (socketRef.current?.readyState !== WebSocket.OPEN) return false;
    socketRef.current.send(JSON.stringify(payload));
    return true;
  }

  // 화면이 떠날 때 소켓을 닫는다.
  useEffect(() => () => socketRef.current?.close(), []);

  return { connect, send, expect };
}
