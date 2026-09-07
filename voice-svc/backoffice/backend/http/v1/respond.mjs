// 응답·본문 읽기 헬퍼. routes.mjs 와 voice-routes.mjs 가 같은 껍데기를 쓴다.

export function sendJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, { "content-type": "application/json; charset=utf-8", "content-length": Buffer.byteLength(body) });
  res.end(body);
}

export async function readBody(req, limit = 1024 * 1024) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > limit) throw new Error("요청 본문이 너무 큽니다.");
    chunks.push(chunk);
  }
  if (!chunks.length) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

export async function readBinary(req, limit = 64 * 1024 * 1024) {
  const declared = Number(req.headers["content-length"]);
  if (!Number.isFinite(declared) || declared < 1 || declared > limit) throw new Error("올바른 Content-Length가 필요합니다.");
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > limit) throw new Error("업로드는 64MiB를 넘을 수 없습니다.");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

/** status 를 실은 Error — 라우터가 그 코드로 답한다. */
export function httpError(status, message, extra = {}) {
  const error = new Error(message);
  error.status = status;
  Object.assign(error, extra);
  return error;
}
