// 런 카탈로그·생성 잡 HTTP 라우트 v1. 주입받은 catalog를 부르는 얇은 어댑터이며
// `/api/v1/…` 밖의 경로는 전부 404다(정적 파일을 서빙하지 않는다).
// 계약: backoffice/backend/docs/contract/v1.md

import { serializeError } from "../../lib/runtime.mjs";

export const API_VERSION = "v1";
const PREFIX = `/api/${API_VERSION}`;

function sendJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, { "content-type": "application/json; charset=utf-8", "content-length": Buffer.byteLength(body) });
  res.end(body);
}

async function readBody(req, limit = 1024 * 1024) {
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

async function readBinary(req, limit = 64 * 1024 * 1024) {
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

export function createHttpHandler({ cors, auth, catalog }) {
  return async function handle(req, res) {
    const url = new URL(req.url, "http://localhost");
    const path = url.pathname;
    try {
      if (cors.handlePreflight(req, res)) return;
      cors.apply(req, res);

      if (!path.startsWith(`${PREFIX}/`)) {
        return sendJson(res, 404, { error: "not found", hint: `이 서버는 API 전용입니다. ${PREFIX}/… 를 쓰세요.` });
      }

      // health는 인증 게이트 앞에 선다.
      if (req.method === "GET" && path === `${PREFIX}/health`) {
        return sendJson(res, 200, { status: "ok", api: API_VERSION, auth: auth.enabled, storage: catalog.engine });
      }

      // objects는 공통 게이트보다 위에 서고, 헤더 토큰과 `?token=` 쿼리 토큰을 모두 받는다.
      // 둘 다 실패해야 401이다.
      if (req.method === "GET" && path === `${PREFIX}/objects`) {
        const headerDenied = auth.checkRequest(req);
        const queryDenied = auth.checkToken(url.searchParams.get("token"));
        if (headerDenied && queryDenied) return sendJson(res, 401, { error: headerDenied });
        const key = url.searchParams.get("key");
        if (!key) return sendJson(res, 400, { error: "key가 필요합니다." });
        return await catalog.streamObject(key, res);
      }

      const denied = auth.checkRequest(req);
      if (denied) return sendJson(res, 401, { error: denied });

      if (req.method === "POST" && path === `${PREFIX}/voice-events`) {
        const body = await readBody(req);
        if (!body?.id || !body?.topic || !body?.payload) {
          return sendJson(res, 400, { error: "id, topic, payload가 필요합니다." });
        }
        return sendJson(res, 202, await catalog.saveVoiceEvent(body));
      }

      // run 쓰기는 전부 멱등 PUT이다.
      const runWrite = path.match(new RegExp(`^${PREFIX}/runs/([\\w-]+)$`));
      if (runWrite && req.method === "PUT") {
        const body = await readBody(req);
        if (!body?.run || !Array.isArray(body.lines)) return sendJson(res, 400, { error: "run과 lines가 필요합니다." });
        return sendJson(res, 200, await catalog.upsertRun(runWrite[1], body));
      }
      const callWrite = path.match(new RegExp(`^${PREFIX}/runs/([\\w-]+)/calls/(\\d+)/([\\w-]+)/(\\d+)$`));
      if (callWrite && req.method === "PUT") {
        const body = await readBody(req);
        if (!body?.call) return sendJson(res, 400, { error: "call이 필요합니다." });
        return sendJson(res, 200, await catalog.upsertCall(callWrite[1], {
          repetition: Number(callWrite[2]), letter: callWrite[3], lineIndex: Number(callWrite[4]),
        }, body));
      }
      // call 오디오 — 위 call JSON 쓰기가 만든 행의 object_key·bytes·sha256·content_type을 채운다.
      const callAudio = path.match(new RegExp(`^${PREFIX}/runs/([\\w-]+)/calls/(\\d+)/([\\w-]+)/(\\d+)/audio$`));
      if (callAudio && req.method === "PUT") {
        return sendJson(res, 200, await catalog.saveCallAudio(callAudio[1], {
          repetition: Number(callAudio[2]), letter: callAudio[3], lineIndex: Number(callAudio[4]),
        }, await readBinary(req), req.headers["content-type"]));
      }
      const outputWrite = path.match(new RegExp(`^${PREFIX}/runs/([\\w-]+)/outputs/([^/]+)$`));
      if (outputWrite && req.method === "PUT") {
        return sendJson(res, 200, await catalog.saveOutput(
          outputWrite[1], decodeURIComponent(outputWrite[2]), await readBinary(req), req.headers["content-type"],
        ));
      }
      const runAction = path.match(new RegExp(`^${PREFIX}/runs/([\\w-]+)/(blind-mappings|scores/speaker|scores/prosody)$`));
      if (runAction && req.method === "PUT") {
        const body = await readBody(req);
        const result = runAction[2] === "blind-mappings" ? await catalog.saveBlindMappings(runAction[1], body.mappings ?? [])
          : runAction[2] === "scores/speaker" ? await catalog.saveSpeakerScores(runAction[1], body.scores ?? {}, body.profile_ref ?? null)
            : await catalog.saveProsodySegments(runAction[1], body.segments ?? []);
        return sendJson(res, 200, result);
      }
      const studioWrite = path.match(new RegExp(`^${PREFIX}/runs/([\\w-]+)/studio-session$`));
      if (studioWrite && req.method === "PUT") {
        const body = await readBody(req);
        if (!body?.summary) return sendJson(res, 400, { error: "summary가 필요합니다." });
        return sendJson(res, 200, await catalog.saveStudioSession(studioWrite[1], body.summary));
      }

      if (req.method === "GET" && path === `${PREFIX}/runs`) {
        const kind = url.searchParams.get("kind") ?? undefined;
        const limit = Number(url.searchParams.get("limit")) || 50;
        return sendJson(res, 200, { runs: await catalog.listRuns({ kind, limit }) });
      }

      const runMatch = path.match(new RegExp(`^${PREFIX}/runs/([\\w-]+)(/([\\w-]+))?$`));
      if (runMatch) {
        const [, runId, , section] = runMatch;

        if (req.method === "GET" && !section) {
          const run = await catalog.getRun(runId);
          if (!run) return sendJson(res, 404, { error: "run not found" });
          return sendJson(res, 200, { run, lines: await catalog.getLines(runId) });
        }

        // Voice Lab 복원용 비블라인드 묶음 — run·lines·calls·outputs.
        if (req.method === "GET" && section === "export") {
          const run = await catalog.getRun(runId);
          if (!run) return sendJson(res, 404, { error: "run not found" });
          const [lines, calls, outputs] = await Promise.all([
            catalog.getLines(runId), catalog.getCalls(runId), catalog.getOutputs(runId),
          ]);
          return sendJson(res, 200, { run, lines, calls, outputs });
        }

        // 평가자용. 응답에 condition·profile_id가 없다.
        if (req.method === "GET" && section === "blind") {
          return sendJson(res, 200, { clips: await catalog.getBlind(runId) });
        }

        if (req.method === "GET" && section === "answer-key") {
          const mappings = await catalog.getAnswerKey(runId);
          if (!mappings.length) return sendJson(res, 404, { error: "answer key not found" });
          return sendJson(res, 200, { mappings, warning: "Open only after blind evaluation." });
        }

        // 카탈로그의 { speaker, prosody }를 감싸지 않고 그대로 내보낸다.
        if (req.method === "GET" && section === "scores") {
          return sendJson(res, 200, await catalog.getScores(runId));
        }

        if (req.method === "POST" && section === "evaluation") {
          const body = await readBody(req);
          if (!Array.isArray(body.rows) || !body.rows.length) return sendJson(res, 400, { error: "rows 배열이 필요합니다." });
          await catalog.saveEvaluations(runId, body.rows);
          return sendJson(res, 200, { saved: body.rows.length });
        }
      }

      // 생성 잡 메일함 — 저장·중계만 한다.
      if (req.method === "POST" && path === `${PREFIX}/generation-jobs/claim`) {
        const body = await readBody(req);
        if (!body?.runner_id) return sendJson(res, 400, { error: "runner_id가 필요합니다." });
        return sendJson(res, 200, {
          job: await catalog.claimGenerationJob({ runner_id: body.runner_id, config_sets: body.config_sets ?? null }),
        });
      }
      if (req.method === "GET" && path === `${PREFIX}/generation-jobs`) {
        const limit = Number(url.searchParams.get("limit")) || 50;
        return sendJson(res, 200, await catalog.listGenerationJobs({ limit }));
      }
      // 잡 자산(후보 오디오·검토 클립) — outputs와 같은 binary PUT 규약.
      const jobAsset = path.match(new RegExp(`^${PREFIX}/generation-jobs/([\\w-]+)/assets/([^/]+)$`));
      if (jobAsset && req.method === "PUT") {
        return sendJson(res, 200, await catalog.saveGenerationJobAsset(
          jobAsset[1], decodeURIComponent(jobAsset[2]), await readBinary(req), req.headers["content-type"],
        ));
      }
      const jobMatch = path.match(new RegExp(`^${PREFIX}/generation-jobs/([\\w-]+)(/(state|cancel))?$`));
      if (jobMatch) {
        const [, jobId, , action] = jobMatch;

        // :id는 클라이언트가 만든 UUID이고 등록은 멱등이다.
        if (req.method === "PUT" && !action) {
          const body = await readBody(req);
          if (!body?.config_set) return sendJson(res, 400, { error: "config_set이 필요합니다." });
          if (!body?.voice_id) return sendJson(res, 400, { error: "voice_id가 필요합니다." });
          if (!body?.baseline_version_id) return sendJson(res, 400, { error: "baseline_version_id가 필요합니다." });
          return sendJson(res, 200, await catalog.enqueueGenerationJob(jobId, {
            // flags·review는 해석 없이 그대로 넘긴다.
            config_set: body.config_set, voice_id: body.voice_id,
            baseline_version_id: body.baseline_version_id,
            flags: body.flags ?? null, review: body.review ?? null,
          }));
        }

        if (req.method === "GET" && !action) {
          const job = await catalog.getGenerationJob(jobId);
          if (!job) return sendJson(res, 404, { error: "generation job not found" });
          return sendJson(res, 200, { job });
        }

        // 러너의 상태 보고. 응답에 cancel_requested를 함께 싣는다.
        if (req.method === "PUT" && action === "state") {
          const body = await readBody(req);
          const saved = await catalog.saveGenerationJobState(jobId, body);
          return sendJson(res, 200, { saved: true, cancel_requested: saved.cancel_requested });
        }

        if (req.method === "POST" && action === "cancel") {
          const result = await catalog.cancelGenerationJob(jobId);
          if (!result.cancelled) return sendJson(res, 404, { error: "generation job not found" });
          return sendJson(res, 200, result);
        }
      }

      const jobResults = path.match(new RegExp(`^${PREFIX}/generation-jobs/([\\w-]+)/model-results$`));
      if (jobResults && req.method === "PUT") {
        const body = await readBody(req);
        if (!Array.isArray(body?.results) || !body.results.length) {
          return sendJson(res, 400, { error: "results 배열이 필요합니다." });
        }
        return sendJson(res, 200, {
          results: await catalog.saveGenerationJobModelResults(jobResults[1], body.results),
        });
      }

      return sendJson(res, 404, { error: "not found" });
    } catch (error) {
      // 헤더를 이미 보냈으면 오류 JSON을 덧쓰지 않고 연결을 끊는다.
      if (res.headersSent) {
        res.destroy();
        return;
      }
      // 카탈로그가 실어 던진 status(400~599)를 그대로 쓰고, 없으면 500이다.
      const status = Number.isInteger(error?.status) && error.status >= 400 && error.status < 600 ? error.status : 500;
      return sendJson(res, status, serializeError(error));
    }
  };
}
