// HTTP·WebSocket 호출의 공통 자리. base URL 한 벌마다 클라이언트를 하나 만들고,
// 바인딩 파일(runCatalog.js)이 한 벌을 든다 — 화면이 부르는 백엔드는 백오피스 API 하나다.
// 토큰은 VITE_API_TOKEN 하나이며 백오피스 API 가 검사한다(제품 API 토큰은 브라우저에 없다).
// 설계: docs/BACKOFFICE-UI.md §1

const TOKEN = import.meta.env.VITE_API_TOKEN || "";

function authHeaders() {
  return TOKEN ? { authorization: `Bearer ${TOKEN}` } : {};
}

/**
 * 한 백엔드에 붙는 클라이언트 한 벌.
 *
 * @param base 절대 URL. 비우면 같은 오리진(vite dev 프록시)을 쓴다.
 */
export function createClient({ base }) {
  const BASE = String(base ?? "").replace(/\/+$/, "");

  const apiUrl = (path) => `${BASE}${path}`;

  /** GET + 오류 정규화. 서버는 실패를 { error } 로 돌려준다(계약 v1). */
  async function getJson(path) {
    let response;
    try {
      response = await fetch(apiUrl(path), { headers: authHeaders() });
    } catch {
      throw new Error("서버에 연결하지 못했습니다.");
    }
    let body = null;
    try { body = await response.json(); } catch { /* 본문 없는 오류 */ }
    if (!response.ok) throw new Error(body?.error ?? `HTTP ${response.status}`);
    return body;
  }

  /** 몸통을 싣는 요청(POST·PUT·PATCH·DELETE) + 오류 정규화. 실패는 `{ error }`다(계약 v1). */
  async function sendJson(method, path, payload = null) {
    let response;
    try {
      response = await fetch(apiUrl(path), {
        method,
        headers: { ...(payload ? { "content-type": "application/json" } : {}), ...authHeaders() },
        ...(payload ? { body: JSON.stringify(payload) } : {}),
      });
    } catch {
      throw new Error("서버에 연결하지 못했습니다.");
    }
    let body = null;
    try { body = await response.json(); } catch { /* 본문 없는 오류 */ }
    if (!response.ok) throw new Error(body?.error ?? `HTTP ${response.status}`);
    return body;
  }

  /** 몸통을 싣고 바이너리(오디오)를 받는 요청. 실패는 `{ error }` JSON 이거나 본문 없는 상태코드다. */
  async function fetchBlob(path, payload) {
    let response;
    try {
      response = await fetch(apiUrl(path), {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders() },
        body: JSON.stringify(payload),
      });
    } catch {
      throw new Error("서버에 연결하지 못했습니다.");
    }
    if (!response.ok) {
      let body = null;
      try { body = await response.json(); } catch { /* 오디오/빈 본문 */ }
      throw new Error(body?.error ?? body?.message ?? `HTTP ${response.status}`);
    }
    return response.blob();
  }

  /** WebSocket 주소. BASE가 비어 있으면 같은 오리진(개발 프록시)을 쓴다. */
  function socketUrl(path) {
    if (BASE) {
      const url = new URL(BASE);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      url.pathname = path;
      return url.toString();
    }
    return `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}${path}`;
  }

  return {
    apiUrl,
    getJson,
    sendJson,
    fetchBlob,
    socketUrl,
    postJson: (path, payload) => sendJson("POST", path, payload),
  };
}

/** WebSocket auth 프레임과 쿼리 토큰에 실을 원본 토큰 값. */
export const apiToken = TOKEN;
