// 런 카탈로그·생성 잡의 PostgreSQL 읽기·쓰기와 S3 산출물 저장. 런·잡 서빙 경로의 SQL은
// 전부 이 모듈에 있고(Voice 제작 원장은 pg-voices.mjs), 스키마 정본은 backoffice/backend/database/schema다.
// 설계: docs/DB-SCHEMA.md

import { createHash } from "node:crypto";

import { createObjectStore } from "./object-store.mjs";

let poolPromise = null;

// call 오디오 키의 확장자. 모르는 타입은 확장자를 붙이지 않는다.
const AUDIO_EXTENSIONS = {
  "audio/mpeg": "mp3", "audio/mp3": "mp3",
  "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav",
  "audio/opus": "opus", "audio/ogg": "ogg", "audio/webm": "webm",
};

export function hasDatabaseConfig(env = process.env) {
  return Boolean(env.DATABASE_URL);
}

// 인스턴스당 연결 2개짜리 지연 생성 풀.
async function pool(env = process.env) {
  if (!poolPromise) {
    poolPromise = import("pg").then(({ default: pg }) => new pg.Pool({
      connectionString: env.DATABASE_URL,
      max: 2,
    }));
  }
  return poolPromise;
}

export async function query(text, params, env = process.env) {
  const db = await pool(env);
  return db.query(text, params);
}

/** 트랜잭션 하나. work(tx) 의 tx 는 같은 연결에서 도는 query 다. 던지면 rollback. */
export async function transaction(work, env = process.env) {
  const db = await pool(env);
  const client = await db.connect();
  try {
    await client.query("begin");
    const result = await work((text, params = []) => client.query(text, params));
    await client.query("commit");
    return result;
  } catch (error) {
    await client.query("rollback").catch(() => {});
    throw error;
  } finally {
    client.release();
  }
}

/**
 * 세션 advisory lock 하나를 잡고 같은 client에서 짧은 트랜잭션들을 실행한다.
 * lock 대기 대신 즉시 false를 돌려 호출자가 409로 닫게 한다. 세션 잠금 해제가
 * 확인되지 않으면 잠긴 client를 풀에 되돌리지 않고 폐기한다.
 */
export async function withSessionAdvisoryLock(lockKey, work, env = process.env) {
  const db = await pool(env);
  const client = await db.connect();
  let locked = false;
  let discard = false;
  let rejectSessionLoss;
  const sessionLost = new Promise((_, reject) => { rejectSessionLoss = reject; });
  sessionLost.catch(() => {});
  const onClientError = (error) => {
    discard = true;
    rejectSessionLoss(error);
  };
  client.on("error", onClientError);
  const scopedQuery = (text, params = []) => client.query(text, params);
  const scopedTransaction = async (transactionWork) => {
    try {
      await client.query("begin");
      const result = await transactionWork(scopedQuery);
      await client.query("commit");
      return result;
    } catch (error) {
      try {
        await client.query("rollback");
      } catch {
        discard = true;
      }
      throw error;
    }
  };

  try {
    const { rows: [row] } = await client.query(
      "select pg_try_advisory_lock(hashtextextended($1, 0)) as locked",
      [lockKey],
    );
    if (!row?.locked) return { locked: false };
    locked = true;
    const value = await Promise.race([
      Promise.resolve().then(() => work({ query: scopedQuery, transaction: scopedTransaction })),
      sessionLost,
    ]);
    return { locked: true, value };
  } finally {
    if (locked) {
      try {
        const { rows: [row] } = await client.query(
          "select pg_advisory_unlock(hashtextextended($1, 0)) as unlocked",
          [lockKey],
        );
        if (!row?.unlocked) discard = true;
      } catch {
        discard = true;
      }
    }
    client.removeListener("error", onClientError);
    client.release(discard);
  }
}

/** 테스트·도구와 정상 종료에서 공유하는 풀 정리. */
export async function closePool() {
  if (!poolPromise) return;
  const db = await poolPromise;
  poolPromise = null;
  await db.end();
}

export function createPgCatalog(env = process.env) {
  const objects = createObjectStore(env);
  const json = (value) => value == null ? null : JSON.stringify(value);

  return {
    engine: "pg",

    async listRuns({ kind, limit = 50 } = {}) {
      const { rows } = await query(
        `select id, kind, status, started_at, finished_at, character_id, model, repetitions, planned_fish_calls
         from runs ${kind ? "where kind = $2" : ""} order by started_at desc limit $1`,
        kind ? [limit, kind] : [limit],
        env,
      );
      return rows;
    },

    async getRun(runId) {
      const { rows } = await query("select * from runs where id = $1", [runId], env);
      return rows[0] ?? null;
    },

    async getLines(runId) {
      const { rows } = await query("select * from run_lines where run_id = $1 order by line_index", [runId], env);
      return rows;
    },

    async getCalls(runId) {
      const { rows } = await query(
        "select * from run_calls where run_id = $1 order by repetition, line_index, letter", [runId], env,
      );
      return rows;
    },

    async getOutputs(runId) {
      const { rows } = await query(
        "select * from run_outputs where run_id = $1 order by name", [runId], env,
      );
      return rows;
    },

    /**
     * 평가자용 클립. `condition`·`profile_id`가 없는 `runs_blind` 뷰만 읽는다.
     * 설계: docs/DB-SCHEMA.md §4
     */
    async getBlind(runId) {
      const { rows } = await query(
        "select * from runs_blind where run_id = $1 order by repetition, line_index, letter", [runId], env,
      );
      return rows;
    },

    async getAnswerKey(runId) {
      const { rows } = await query(
        "select repetition, letter_a, letter_b from run_blind_mappings where run_id = $1 order by repetition", [runId], env,
      );
      return rows.map((row) => ({ repetition: row.repetition, A: row.letter_a, B: row.letter_b }));
    },

    async getScores(runId) {
      const [speaker, prosody] = await Promise.all([
        query("select * from run_speaker_scores where run_id = $1 order by clip_id", [runId], env),
        query("select * from run_prosody_segments where run_id = $1 order by clip_id", [runId], env),
      ]);
      return { speaker: speaker.rows, prosody: prosody.rows };
    },

    /** 블라인드 점수 upsert — 같은 (반복, 문자, 기준) 칸을 다시 채점하면 덮어쓴다. */
    async saveEvaluations(runId, rows) {
      for (const row of rows) {
        await query(
          `insert into run_evaluations (run_id, repetition, letter, criterion, score, notes)
           values ($1,$2,$3,$4,$5,$6)
           on conflict (run_id, repetition, letter, criterion) do update set score = excluded.score, notes = excluded.notes`,
          [runId, row.repetition, row.letter, row.criterion, row.score, row.notes ?? null],
          env,
        );
      }
    },

    async upsertRun(runId, { run, lines = [], voice_snapshot: voiceSnapshot = null }) {
      await query(
        `insert into runs (id,kind,schema_version,started_at,finished_at,status,character_id,profile_file,
                           voice_snapshot,model,temperature,top_p,repetitions,baseline_profile_id,
                           planned_fish_calls,generated_script,script_brief,generator,classifier,voice_matching)
         values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20)
         on conflict (id) do update set finished_at=excluded.finished_at,status=excluded.status,
           voice_snapshot=excluded.voice_snapshot,generator=excluded.generator,
           classifier=excluded.classifier,voice_matching=excluded.voice_matching`,
        [runId, run.kind ?? "batch_ab", run.version ?? run.schema_version ?? 2, run.started_at,
          run.finished_at ?? null, run.status, run.character_id ?? run.voice_set ?? null,
          run.profile_file ?? null, json(voiceSnapshot), run.model, run.temperature ?? null,
          run.top_p ?? null, run.repetitions ?? null, run.baseline_profile_id ?? null,
          run.planned_fish_calls ?? null, run.generated_script ?? false, run.script_brief ?? null,
          json(run.generator), json(run.classifier), json(run.voice_matching)], env,
      );
      for (const line of lines) {
        await query(
          `insert into run_lines (run_id,line_index,text,annotated_text,selected_profile_id,primary_emotion,intensity,cues,reason)
           values ($1,$2,$3,$4,$5,$6,$7,$8,$9)
           on conflict (run_id,line_index) do update set text=excluded.text,annotated_text=excluded.annotated_text,
             selected_profile_id=excluded.selected_profile_id,primary_emotion=excluded.primary_emotion,
             intensity=excluded.intensity,cues=excluded.cues,reason=excluded.reason`,
          [runId, line.index, line.text, line.annotated_text, line.selected_profile_id ?? line.profile_id,
            line.primary_emotion, line.intensity, line.cues, line.reason], env,
        );
      }
      return { run_id: runId, lines: lines.length };
    },

    async upsertCall(runId, key, { call, evidence = {} }) {
      await query(
        `insert into run_calls (run_id,repetition,letter,line_index,condition,profile_id,status,object_key,audio_asset_id,error,
                                started_at,request,bytes,sha256,content_type,headers_ms,first_audio_ms,total_ms,chunk_count,probe)
         values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20)
         on conflict (run_id,repetition,letter,line_index) do update set
           condition=excluded.condition,profile_id=excluded.profile_id,status=excluded.status,
           object_key=coalesce(excluded.object_key,run_calls.object_key),
           audio_asset_id=coalesce(excluded.audio_asset_id,run_calls.audio_asset_id),error=excluded.error,
           started_at=excluded.started_at,request=excluded.request,bytes=coalesce(excluded.bytes,run_calls.bytes),
           sha256=excluded.sha256,content_type=coalesce(excluded.content_type,run_calls.content_type),
           headers_ms=excluded.headers_ms,first_audio_ms=excluded.first_audio_ms,
           total_ms=excluded.total_ms,chunk_count=excluded.chunk_count,probe=excluded.probe`,
        [runId, key.repetition, key.letter, key.lineIndex, call.condition ?? null, call.profile_id ?? null,
          call.status, call.object_key ?? null, call.audio_asset_id ?? evidence.audio_asset_id ?? null,
          json(call.error), evidence.started_at ?? null, json(evidence.request), evidence.bytes ?? null,
          evidence.sha256 ?? null, evidence.content_type ?? null, evidence.headers_ms ?? null,
          evidence.first_audio_ms ?? null, evidence.total_ms ?? null, evidence.chunk_count ?? null,
          json(evidence.probe)], env,
      );
      return { saved: true };
    },

    /**
     * call 오디오를 `runs/<run-id>/calls/<rep>-<letter>-<line>.<ext>`로 올리고 그 행의
     * object_key·bytes·sha256·content_type을 채운다. 행이 없으면 404를 실은 오류를
     * 던지되 **업로드 전에** 확인한다 — 고아 객체를 만들지 않는다.
     * 설계: docs/DB-SCHEMA.md §1
     */
    async saveCallAudio(runId, key, audio, contentType) {
      const where = [runId, key.repetition, key.letter, key.lineIndex];
      const { rows } = await query(
        "select 1 from run_calls where run_id=$1 and repetition=$2 and letter=$3 and line_index=$4", where, env,
      );
      if (!rows.length) {
        const missing = new Error("call not found");
        missing.status = 404;
        throw missing;
      }
      const type = contentType || "application/octet-stream";
      const extension = AUDIO_EXTENSIONS[type.split(";")[0].trim().toLowerCase()];
      const objectKey = `runs/${runId}/calls/${key.repetition}-${key.letter}-${key.lineIndex}`
        + (extension ? `.${extension}` : "");
      const uploaded = await objects.putBuffer(objectKey, audio, type);
      await query(
        `update run_calls set object_key=$5, bytes=$6, sha256=$7, content_type=$8
         where run_id=$1 and repetition=$2 and letter=$3 and line_index=$4`,
        [...where, objectKey, uploaded.bytes, createHash("sha256").update(audio).digest("hex"), type], env,
      );
      return { object_key: objectKey, bytes: uploaded.bytes };
    },

    async saveOutput(runId, name, audio, contentType) {
      const objectKey = `runs/${runId}/outputs/${name}`;
      const uploaded = await objects.putBuffer(objectKey, audio, contentType || "application/octet-stream");
      await query(
        `insert into run_outputs (run_id,name,object_key,bytes) values ($1,$2,$3,$4)
         on conflict (run_id,name) do update set object_key=excluded.object_key,bytes=excluded.bytes`,
        [runId, name, objectKey, uploaded.bytes], env,
      );
      return { object_key: objectKey, bytes: uploaded.bytes };
    },

    async saveBlindMappings(runId, mappings) {
      for (const mapping of mappings) await query(
        `insert into run_blind_mappings (run_id,repetition,letter_a,letter_b) values ($1,$2,$3,$4)
         on conflict (run_id,repetition) do update set letter_a=excluded.letter_a,letter_b=excluded.letter_b`,
        [runId, mapping.repetition, mapping.A, mapping.B], env,
      );
      return { saved: mappings.length };
    },

    async saveSpeakerScores(runId, scores, profileRef) {
      for (const [clipId, cosine] of Object.entries(scores)) await query(
        `insert into run_speaker_scores (run_id,clip_id,cosine,profile_ref) values ($1,$2,$3,$4)
         on conflict (run_id,clip_id) do update set cosine=excluded.cosine,profile_ref=excluded.profile_ref,scored_at=now()`,
        [runId, clipId, cosine, profileRef], env,
      );
      return { saved: Object.keys(scores).length };
    },

    async saveProsodySegments(runId, segments) {
      for (const segment of segments) await query(
        `insert into run_prosody_segments (run_id,clip_id,expect,contour,verdict,delta_st) values ($1,$2,$3,$4,$5,$6)
         on conflict (run_id,clip_id) do update set expect=excluded.expect,contour=excluded.contour,
           verdict=excluded.verdict,delta_st=excluded.delta_st,scored_at=now()`,
        [runId, segment.id, segment.expect ?? null, segment.contour ?? null,
          segment.verdict ?? null, segment.delta_st ?? null], env,
      );
      return { saved: segments.length };
    },

    async saveStudioSession(runId, summary) {
      const routing = summary.routing ?? {};
      await this.upsertRun(runId, {
        run: {
          kind: "realtime", version: summary.version ?? 1,
          started_at: summary.started_at ?? new Date().toISOString(),
          finished_at: new Date().toISOString(),
          status: summary.status === "ready" ? "passed" : summary.status,
          // 8787 은 2026-09 부터 routing.voice_id(Voice UUID)만 보낸다. voice_set 은 outbox 에 남은 옛 요약용 폴백.
          character_id: routing.voice_id ?? routing.voice_set ?? null, model: summary.model ?? "unknown",
          classifier: routing.classifier_model ? {
            model: routing.classifier_model, strategy: routing.classify_strategy,
            usage: routing.classifier_usage,
          } : null,
          // voice_matching 은 더 채우지 않는다 — 8787 이 매핑 경위를 남기지 않는다(voice_id 직접 지정만 받는다).
        },
        lines: routing.lines ?? [],
      });
      for (const stat of routing.line_stats ?? []) {
        await this.upsertCall(runId, { repetition: 1, letter: "studio", lineIndex: stat.index }, {
          call: {
            status: stat.status ?? "passed", profile_id: stat.profile_id,
            audio_asset_id: stat.asset_id ?? null,
          },
          evidence: {
            bytes: stat.bytes, first_audio_ms: stat.first_audio_ms,
            total_ms: stat.total_ms, content_type: "application/octet-stream",
          },
        });
      }
      await query("update runs set metrics=$2,timeline=$3 where id=$1", [runId, json(summary.metrics), json(summary.timeline)], env);
      return { run_id: runId, saved: true };
    },

    // ── 생성 잡 메일함 ────────────────────────────────────────────────────
    // 설계: docs/DB-SCHEMA.md §5

    /**
     * 잡을 넣는다. `on conflict (id) do nothing`이라 같은 id의 두 번째 등록은
     * `enqueued: false`다. 같은 런을 재개(`flags.resume`)하는 잡이 이미
     * `queued`·`running`이면 status 409를 실은 오류를 던진다.
     */
    async enqueueGenerationJob(id, {
      config_set: configSet, voice_id: voiceId, baseline_version_id: baselineVersionId,
      flags = null, review = null,
    } = {}) {
      const resume = flags?.resume ?? null;
      if (resume) {
        const { rows } = await query(
          `select id from generation_jobs
           where status in ('queued','running') and flags->>'resume' = $1 and id <> $2 limit 1`,
          [resume, id], env,
        );
        if (rows.length) {
          const conflict = new Error(`런 ${resume}을 재개하는 잡이 이미 대기·실행 중입니다 (${rows[0].id}).`);
          conflict.status = 409;
          throw conflict;
        }
      }
      const { rows } = await query(
        `insert into generation_jobs (id, config_set, voice_id, baseline_version_id, flags, review)
         values ($1,$2,$3,$4,$5,$6)
         on conflict (id) do nothing returning id`,
        [id, configSet, voiceId, baselineVersionId, json(flags), json(review)], env,
      );
      return { job_id: id, enqueued: rows.length > 0 };
    },

    /** 잡 목록과 러너 하트비트. 잡의 snapshot에서 `log_tail`을 뺀다. */
    async listGenerationJobs({ limit = 50 } = {}) {
      const [jobs, runners] = await Promise.all([
        query(
          `select id, status, config_set, voice_id, baseline_version_id, flags, run_id, runner_id, cancel_requested,
                  snapshot - 'log_tail'::text as snapshot, note,
                  created_at, claimed_at, updated_at, finished_at
           from generation_jobs order by created_at desc limit $1`, [limit], env,
        ),
        query("select id, last_seen_at, config_sets from generation_runners order by id", [], env),
      ]);
      return { jobs: jobs.rows, runners: runners.rows };
    },

    async getGenerationJob(id) {
      const { rows } = await query("select * from generation_jobs where id = $1", [id], env);
      return rows[0] ?? null;
    },

    /**
     * 하트비트 갱신 + dequeue. 러너를 upsert해 `last_seen_at`을 찍고, 가장 오래된
     * `queued` 잡 하나를 `for update skip locked`로 잠가 `running`으로 바꿔 돌려준다.
     * 큐가 비었으면 null.
     */
    async claimGenerationJob({ runner_id: runnerId, config_sets: configSets = null } = {}) {
      await query(
        `insert into generation_runners (id, last_seen_at, config_sets) values ($1, now(), $2)
         on conflict (id) do update set last_seen_at = now(), config_sets = excluded.config_sets`,
        [runnerId, json(configSets)], env,
      );
      const { rows } = await query(
        `update generation_jobs set status='running', runner_id=$1, claimed_at=now(), updated_at=now()
         where id = (select id from generation_jobs where status='queued'
                     order by created_at limit 1 for update skip locked)
         returning *`,
        [runnerId], env,
      );
      return rows[0] ?? null;
    },

    /**
     * 러너의 상태 보고. `status`·`run_id`·`snapshot`은 null이면 이전 값을 지키고
     * `note`는 매번 덮어쓴다. `finished`면 `finished_at`을 찍는다.
     * 그 잡의 현재 `cancel_requested`를 돌려준다.
     */
    async saveGenerationJobState(id, { status = null, run_id: runId = null, snapshot = null, note = null, finished = false } = {}) {
      const { rows } = await query(
        `update generation_jobs set status = coalesce($2, status), run_id = coalesce($3, run_id),
           snapshot = coalesce($4::jsonb, snapshot), note = $5, updated_at = now(),
           finished_at = case when $6::boolean then now() else finished_at end
         where id = $1 returning cancel_requested`,
        [id, status, runId, json(snapshot), note, Boolean(finished)], env,
      );
      return { cancel_requested: rows[0]?.cancel_requested ?? false };
    },

    /**
     * 잡 청취 자산을 `generation-jobs/<job-id>/<name>` 키로 올린다. DB 행은 만들지 않는다.
     * 이름에 경로 문자가 있으면 400, 없는 잡이면 404를 실은 오류를 던진다.
     */
    async saveGenerationJobAsset(jobId, name, audio, contentType) {
      if (!name || /[/\\]|\.\./.test(name)) {
        const invalid = new Error("자산 이름에 경로 문자를 쓸 수 없습니다.");
        invalid.status = 400;
        throw invalid;
      }
      const { rows } = await query("select id from generation_jobs where id = $1", [jobId], env);
      if (!rows.length) {
        const missing = new Error("generation job not found");
        missing.status = 404;
        throw missing;
      }
      const objectKey = `generation-jobs/${jobId}/${name}`;
      const uploaded = await objects.putBuffer(objectKey, audio, contentType || "application/octet-stream");
      return { object_key: objectKey, bytes: uploaded.bytes };
    },

    /**
     * `cancel_requested`를 세운다. `queued`였다면 그 자리에서 `cancelled`로 바꾸고
     * `finished_at`을 찍는다. 그 밖의 상태는 그대로 두고 요청만 남긴다.
     */
    async cancelGenerationJob(id) {
      const { rows } = await query(
        `update generation_jobs set cancel_requested = true, updated_at = now(),
           status = case when status = 'queued' then 'cancelled' else status end,
           finished_at = case when status = 'queued' then now() else finished_at end
         where id = $1 returning status`,
        [id], env,
      );
      return { cancelled: rows.length > 0, status: rows[0]?.status ?? null };
    },

    streamObject: (key, res) => objects.streamTo(key, res),
  };
}
