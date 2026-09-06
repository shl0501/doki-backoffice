// CORS. 허용 오리진은 `ALLOWED_ORIGINS` 목록으로 받고 그 목록에 있는 오리진에만
// 헤더를 얹는다. 설계: docs/ARCHITECTURE.md §실행 경계

export function parseAllowedOrigins(raw) {
  return String(raw ?? "")
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
}

export function createCors(allowedOrigins) {
  const allowed = new Set(allowedOrigins);

  /** 응답에 CORS 헤더를 얹는다. 허용되지 않은 오리진이면 아무것도 얹지 않는다. */
  function apply(req, res) {
    const origin = req.headers.origin;
    if (!origin) return; // 같은 오리진이거나 브라우저가 아닌 호출
    if (!allowed.has(origin)) return;
    res.setHeader("access-control-allow-origin", origin);
    res.setHeader("vary", "origin");
    res.setHeader("access-control-allow-headers", "authorization, content-type, idempotency-key");
    res.setHeader("access-control-allow-methods", "GET, POST, PUT, PATCH, OPTIONS");
    res.setHeader("access-control-max-age", "600");
  }

  /** preflight면 여기서 끝낸다. true를 돌려주면 호출부는 더 진행하지 않는다. */
  function handlePreflight(req, res) {
    if (req.method !== "OPTIONS") return false;
    apply(req, res);
    res.writeHead(204);
    res.end();
    return true;
  }

  return { apply, handlePreflight, allows: (origin) => allowed.has(origin) };
}
