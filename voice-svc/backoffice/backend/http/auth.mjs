// API_TOKEN 검사. 토큰이 설정되지 않으면 검사를 끈다.
// 설계: docs/ARCHITECTURE.md §실행 경계

import { timingSafeEqual } from "node:crypto";

function safeEqual(a, b) {
  const left = Buffer.from(String(a ?? ""));
  const right = Buffer.from(String(b ?? ""));
  if (left.length !== right.length) return false;
  return timingSafeEqual(left, right);
}

export function createAuth(token) {
  const enabled = Boolean(token);

  /** HTTP: Authorization: Bearer <token>. 통과하면 null, 막히면 사유를 돌려준다. */
  function checkRequest(req) {
    if (!enabled) return null;
    const header = req.headers.authorization ?? "";
    const [scheme, value] = header.split(" ");
    if (scheme !== "Bearer" || !safeEqual(value, token)) return "invalid or missing token";
    return null;
  }

  /** 토큰 값 하나를 직접 비교한다 (`GET /objects`의 `?token=` 쿼리용). 통과하면 null. */
  function checkToken(value) {
    if (!enabled) return null;
    if (!safeEqual(value, token)) return "invalid token";
    return null;
  }

  return { enabled, checkRequest, checkToken };
}
