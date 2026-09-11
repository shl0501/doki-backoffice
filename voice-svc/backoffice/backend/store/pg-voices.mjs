// Voice 제작 원장의 PostgreSQL 읽기·쓰기. 스키마 정본은 database/schema/voice-ledger.sql,
// 설계는 docs/DB-SCHEMA.md §6. 오류는 `status` 를 실어 던진다(400·404·409) — 라우터가 그 코드로 답한다.
//
// publish 는 두 단계다(services/voice-publisher.mjs): 여기서는 pending 행을 만들고(beginPublication),
// 원격 결과를 받아 닫는다(completePublication / failPublication / retryablePublication).
// 트랜잭션 안에서 네트워크를 부르지 않는다.

import { randomUUID } from "node:crypto";
import { isDeepStrictEqual } from "node:util";

import { query, transaction, withSessionAdvisoryLock } from "./pg-catalog.mjs";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const REVIEW_STATUSES = new Set(["pending", "approved", "rejected"]);

function fail(status, message, extra = {}) {
  const error = new Error(message);
  error.status = status;
  Object.assign(error, extra);
  return error;
}

function uuid(value, field) {
  if (typeof value !== "string" || !UUID.test(value)) throw fail(400, `${field} must be a UUID`);
  return value.toLowerCase();
}

function requiredText(value, field, max = 256) {
  if (typeof value !== "string" || !value.trim() || value.trim().length > max) {
    throw fail(400, `${field} must be a non-empty string up to ${max} characters`);
  }
  return value.trim();
}

function stringArray(value, field) {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) throw fail(400, `${field} must be a string array`);
  return value;
}

const json = (value) => (value == null ? null : JSON.stringify(value));
const normalizedJson = (value) => (value == null ? null : JSON.parse(JSON.stringify(value)));

/** publish 몸통 — 제품 API backoffice 면 계약(docs/backoffice-api-v1.md)의 모양. payload 가 곧 발행본 스냅샷이다. */
function buildPayload({ voice, baseline, emotions, publicationId, draft, publishedBy }) {
  return {
    name: voice.name,
    baseline: {
      id: baseline.id, version: baseline.version,
      provider: baseline.provider, provider_reference_id: baseline.provider_reference_id,
    },
    emotions: emotions.map((row) => ({
      emotion: row.emotion,
      display_name: row.display_name,
      voice_description: row.voice_description,
      labels: row.labels ?? [],
      best_for: row.best_for ?? [],
      avoid_for: row.avoid_for ?? [],
      default_cues: row.default_cues ?? [],
      ...(row.prosody ? { prosody: row.prosody } : {}),
      model: {
        id: row.model_id, version: row.model_version,
        provider: row.model_provider, provider_reference_id: row.model_reference_id,
      },
    })),
    source: { publication_id: publicationId, draft_id: draft.id, draft_revision: draft.revision },
    ...(publishedBy ? { published_by: publishedBy } : {}),
  };
}

export function createPgVoiceLedger(env = process.env, executor = null) {
  const q = executor?.query ?? ((text, params = []) => query(text, params, env));
  const transact = executor?.transaction ?? ((work) => transaction(work, env));

  async function lockVoice(tx, voiceId) {
    const { rows } = await tx("select * from voices where id=$1 for update", [voiceId]);
    if (!rows.length) throw fail(404, "voice not found");
    return rows[0];
  }

  return {
    async withPublicationLock(rawVoiceId, work) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      const result = await withSessionAdvisoryLock(
        `voice-publication:${voiceId}`,
        (scoped) => work(createPgVoiceLedger(env, scoped)),
        env,
      );
      if (!result.locked) throw fail(409, "another publication operation is in progress for this voice");
      return result.value;
    },

    async createVoice({ name, baseline, provenance = null, created_by: createdBy = null } = {}) {
      const voiceName = requiredText(name, "name", 64);
      if (!baseline || typeof baseline !== "object") throw fail(400, "baseline is required");
      const referenceId = requiredText(baseline.provider_reference_id, "baseline.provider_reference_id", 128);
      const id = randomUUID();
      try {
        return await transact(async (tx) => {
          const { rows: voices } = await tx(
            `insert into voices (id,name,publication_status,provenance,created_by) values ($1,$2,'created',$3,$4) returning *`,
            [id, voiceName, json(provenance), createdBy],
          );
          const { rows: baselines } = await tx(
            `insert into voice_baselines (voice_id,version,provider,provider_reference_id,title,provenance,registered_by)
             values ($1,1,$2,$3,$4,$5,$6) returning *`,
            [id, baseline.provider ?? "fish", referenceId, baseline.title ?? null, json(baseline.provenance ?? {}) ?? "{}", createdBy],
          );
          return { voice: voices[0], baseline: baselines[0] };
        });
      } catch (error) {
        if (error?.code === "23505") throw fail(409, `voice name already exists: ${voiceName}`);
        throw error;
      }
    },

    async listVoices() {
      const { rows } = await q(
        `select v.id, v.name, v.publication_status, v.published_version, v.published_voice_version_id, v.published_at,
                v.created_at, v.updated_at,
                (select count(*)::int from voice_baselines b where b.voice_id=v.id) baseline_count,
                (select count(*)::int from voice_emotion_models m where m.voice_id=v.id) model_count,
                (select d.revision from voice_drafts d where d.voice_id=v.id and d.status='open') draft_revision,
                (select p.id from voice_publications p where p.voice_id=v.id and p.status='pending') pending_publication_id
           from voices v order by v.created_at desc`,
      );
      return rows;
    },

    async getVoice(rawVoiceId) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      const [voice, baselines, emotions, models, drafts, draftEmotions, publications] = await Promise.all([
        q("select * from voices where id=$1", [voiceId]),
        q("select * from voice_baselines where voice_id=$1 order by version desc", [voiceId]),
        q("select * from voice_emotions where voice_id=$1 order by emotion", [voiceId]),
        q(
          `select m.*, e.emotion, b.version as baseline_version
             from voice_emotion_models m
             join voice_emotions e on e.id=m.voice_emotion_id
             join voice_baselines b on b.id=m.baseline_id
            where m.voice_id=$1 order by e.emotion, m.version desc`,
          [voiceId],
        ),
        q("select * from voice_drafts where voice_id=$1 and status='open'", [voiceId]),
        q(
          `select de.draft_id, de.voice_emotion_id, e.emotion, de.emotion_model_id
             from voice_draft_emotions de join voice_emotions e on e.id=de.voice_emotion_id
            where de.voice_id=$1 order by e.emotion`,
          [voiceId],
        ),
        q(
          `select id, status, version, voice_version_id, baseline_id, draft_id, attempts, last_error, published_by,
                  requested_at, published_at, retired_at, payload
             from voice_publications where voice_id=$1 order by requested_at desc`,
          [voiceId],
        ),
      ]);
      if (!voice.rows[0]) return null;
      const draft = drafts.rows[0]
        ? { ...drafts.rows[0], emotions: draftEmotions.rows.filter((row) => row.draft_id === drafts.rows[0].id).map(({ draft_id: _draftId, ...row }) => row) }
        : null;
      const latestPublished = publications.rows.find((row) => row.status === "published") ?? null;
      const published = latestPublished ? {
        publication_id: latestPublished.id,
        version: latestPublished.version,
        voice_version_id: latestPublished.voice_version_id,
        published_at: latestPublished.published_at,
        baseline_id: latestPublished.baseline_id,
        emotions: (latestPublished.payload?.emotions ?? []).map((entry) => ({
          emotion: entry.emotion, emotion_model_id: entry.model?.id ?? null,
          provider_reference_id: entry.model?.provider_reference_id ?? null,
        })),
      } : null;
      return {
        ...voice.rows[0],
        baselines: baselines.rows,
        emotions: emotions.rows,
        emotion_models: models.rows,
        draft,
        published,
        publications: publications.rows.map(({ payload: _payload, ...row }) => row),
      };
    },

    async getBaseline(rawVoiceId, rawBaselineId) {
      if (!UUID.test(String(rawVoiceId)) || !UUID.test(String(rawBaselineId))) return null;
      const { rows } = await q(
        "select b.*, v.name as voice_name from voice_baselines b join voices v on v.id=b.voice_id where b.voice_id=$1 and b.id=$2",
        [rawVoiceId, rawBaselineId],
      );
      return rows[0] ?? null;
    },

    async addBaseline(rawVoiceId, { provider = "fish", provider_reference_id: providerReferenceId, title = null, provenance = null, registered_by: registeredBy = null } = {}) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      const referenceId = requiredText(providerReferenceId, "provider_reference_id", 128);
      return transact(async (tx) => {
        await lockVoice(tx, voiceId);
        const { rows } = await tx(
          `insert into voice_baselines (voice_id,version,provider,provider_reference_id,title,provenance,registered_by)
           select $1,coalesce(max(version),0)+1,$2,$3,$4,$5,$6 from voice_baselines where voice_id=$1 returning *`,
          [voiceId, provider, referenceId, title, json(provenance ?? {}), registeredBy],
        );
        return rows[0];
      });
    },

    async upsertEmotion(rawVoiceId, rawEmotion, body = {}) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      const emotion = requiredText(rawEmotion, "emotion", 64);
      if (!/^[a-z0-9][a-z0-9_-]*$/i.test(emotion)) throw fail(400, "emotion must match [a-z0-9][a-z0-9_-]*");
      const { rows: exists } = await q("select 1 from voices where id=$1", [voiceId]);
      if (!exists.length) throw fail(404, "voice not found");
      const { rows } = await q(
        `insert into voice_emotions
           (voice_id,emotion,display_name,voice_description,labels,best_for,avoid_for,default_cues,prosody)
         values ($1,$2,$3,$4,$5,$6,$7,$8,$9)
         on conflict (voice_id,emotion) do update set
           display_name=excluded.display_name,voice_description=excluded.voice_description,
           labels=excluded.labels,best_for=excluded.best_for,avoid_for=excluded.avoid_for,
           default_cues=excluded.default_cues,prosody=excluded.prosody,updated_at=now()
         returning *`,
        [voiceId, emotion,
          requiredText(body.display_name ?? emotion, "display_name", 128),
          requiredText(body.voice_description ?? emotion, "voice_description", 1000),
          stringArray(body.labels, "labels"), stringArray(body.best_for, "best_for"),
          stringArray(body.avoid_for, "avoid_for"), stringArray(body.default_cues, "default_cues"),
          json(body.prosody ?? null)],
      );
      return rows[0];
    },

    /**
     * 러너의 후보 등록. `(generation_job_id, emotion, candidate_index)` 가 멱등 키다.
     * 같은 키는 내용까지 같은 재전송만 허용하고, 달라진 후보는 새 index로 검수부터 다시 시작한다.
     * 감정 정의가 없으면 이름만으로 만든다 — 분류 근거(voice_description 등)는 화면에서 채우고,
     * 비어 있으면 publish 가 400 으로 막는다.
     */
    async registerCandidates(rawVoiceId, { baseline_id: rawBaselineId, generation_job_id: generationJobId, candidates } = {}) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      const baselineId = uuid(rawBaselineId, "baseline_id");
      const jobId = requiredText(generationJobId, "generation_job_id");
      if (!Array.isArray(candidates) || !candidates.length) throw fail(400, "candidates is required");
      const normalized = candidates.map((candidate, index) => {
        const field = `candidates[${index}]`;
        if (!Number.isInteger(candidate?.candidate_index) || candidate.candidate_index < 0) throw fail(400, `${field}.candidate_index must be a non-negative integer`);
        return {
          emotion: requiredText(candidate.emotion, `${field}.emotion`, 64),
          candidateIndex: candidate.candidate_index,
          provider: String(candidate.provider ?? "fish"),
          providerReferenceId: requiredText(candidate.provider_reference_id, `${field}.provider_reference_id`, 128),
          title: candidate.title == null ? null : String(candidate.title),
          gate: normalizedJson(candidate.gate), stress: normalizedJson(candidate.stress),
          acceptance: normalizedJson(candidate.acceptance), provenance: normalizedJson(candidate.provenance ?? {}),
        };
      });
      return transact(async (tx) => {
        await lockVoice(tx, voiceId);
        const { rows: baseline } = await tx("select id from voice_baselines where id=$1 and voice_id=$2", [baselineId, voiceId]);
        if (!baseline.length) throw fail(400, "baseline_id does not belong to voice_id");
        const saved = [];
        for (const candidate of normalized) {
          await tx(
            `insert into voice_emotions (voice_id,emotion,display_name,voice_description) values ($1,$2,$2,$2)
             on conflict (voice_id,emotion) do nothing`,
            [voiceId, candidate.emotion],
          );
          const { rows: emotions } = await tx("select id from voice_emotions where voice_id=$1 and emotion=$2", [voiceId, candidate.emotion]);
          const { rows: replay } = await tx(
            `select * from voice_emotion_models
              where generation_job_id=$1 and voice_emotion_id=$2 and candidate_index=$3`,
            [jobId, emotions[0].id, candidate.candidateIndex],
          );
          if (replay.length) {
            const existing = replay[0];
            const scalarMatches = existing.baseline_id === baselineId
              && existing.provider === candidate.provider
              && existing.provider_reference_id === candidate.providerReferenceId
              && existing.title === candidate.title;
            const evidenceMatches = isDeepStrictEqual(existing.gate, candidate.gate)
              && isDeepStrictEqual(existing.stress, candidate.stress)
              && isDeepStrictEqual(existing.acceptance, candidate.acceptance)
              && isDeepStrictEqual(existing.provenance, candidate.provenance);
            if (!scalarMatches || !evidenceMatches) {
              throw fail(409, "candidate replay conflicts with immutable registered content", {
                generation_job_id: jobId,
                emotion: candidate.emotion,
                candidate_index: candidate.candidateIndex,
                emotion_model_id: existing.id,
              });
            }
            saved.push({ ...existing, emotion: candidate.emotion });
            continue;
          }
          const { rows } = await tx(
            `insert into voice_emotion_models
               (voice_id,voice_emotion_id,baseline_id,version,generation_job_id,candidate_index,
                provider,provider_reference_id,title,gate,stress,acceptance,provenance)
             select $1,$2,$3,coalesce(max(version),0)+1,$4,$5,$6,$7,$8,$9,$10,$11,$12
               from voice_emotion_models where voice_emotion_id=$2
             returning *`,
            [voiceId, emotions[0].id, baselineId, jobId, candidate.candidateIndex, candidate.provider,
              candidate.providerReferenceId, candidate.title, json(candidate.gate), json(candidate.stress),
              json(candidate.acceptance), json(candidate.provenance)],
          );
          saved.push({ ...rows[0], emotion: candidate.emotion });
        }
        return saved;
      });
    },

    async reviewModel(rawModelId, { review_status: reviewStatus, reviewed_by: reviewedBy = null, rejection_reason: rejectionReason = null } = {}) {
      const modelId = uuid(rawModelId, "emotion_model_id");
      if (!REVIEW_STATUSES.has(reviewStatus)) throw fail(400, "review_status must be pending, approved, or rejected");
      if (reviewStatus === "rejected" && !rejectionReason) throw fail(400, "rejection_reason is required when rejected");
      const { rows } = await q(
        `update voice_emotion_models set review_status=$2,reviewed_by=$3,reviewed_at=now(),rejection_reason=$4
          where id=$1 returning *`,
        [modelId, reviewStatus, reviewedBy, rejectionReason],
      );
      return rows[0] ?? null;
    },

    /** 프루닝·증거 쓰기. `active:false` 는 retired_at 을 찍고 사유를 notes 에 덧붙인다. */
    async updateModel(rawModelId, { active, reason = null, notes, gate, stress, battery, acceptance } = {}) {
      const modelId = uuid(rawModelId, "emotion_model_id");
      if (active !== undefined && typeof active !== "boolean") throw fail(400, "active must be a boolean");
      const { rows } = await q(
        `update voice_emotion_models set
           active = coalesce($2, active),
           retired_at = case when $2 is false then coalesce(retired_at, now()) when $2 is true then null else retired_at end,
           notes = case when $3::text is not null then $3
                        when $2 is false and $4::text is not null then concat_ws(' | ', notes, $4) else notes end,
           gate = coalesce($5::jsonb, gate), stress = coalesce($6::jsonb, stress),
           battery = coalesce($7::jsonb, battery), acceptance = coalesce($8::jsonb, acceptance)
          where id=$1 returning *`,
        [modelId, active ?? null, notes ?? null, reason, json(gate), json(stress), json(battery), json(acceptance)],
      );
      return rows[0] ?? null;
    },

    async saveDraft(rawVoiceId, { baseline_id: rawBaselineId, emotion_model_ids: modelIds, expected_revision: expectedRevision = null, actor = null } = {}) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      const baselineId = uuid(rawBaselineId, "baseline_id");
      if (!Array.isArray(modelIds)) throw fail(400, "emotion_model_ids must be an array");
      const emotionModelIds = modelIds.map((id) => uuid(id, "emotion_model_ids"));
      return transact(async (tx) => {
        await lockVoice(tx, voiceId);
        const { rows: pending } = await tx("select id from voice_publications where voice_id=$1 and status='pending'", [voiceId]);
        if (pending.length) {
          throw fail(409, "draft cannot change while a publication is pending", { publication_id: pending[0].id });
        }
        const { rows: baselines } = await tx("select id from voice_baselines where id=$1 and voice_id=$2 and status<>'retired'", [baselineId, voiceId]);
        if (!baselines.length) throw fail(400, "baseline_id does not belong to voice_id");
        const { rows: existing } = await tx("select * from voice_drafts where voice_id=$1 and status='open' for update", [voiceId]);
        if (expectedRevision !== null && existing[0]?.revision !== expectedRevision) {
          throw fail(409, "draft revision conflict", { revision: existing[0]?.revision ?? null });
        }
        let draft;
        if (existing.length) {
          // 감정 행이 (voice_id, baseline_id, draft_id) 복합 FK 로 초안을 잡고 있어 baseline 을 바꾸기 전에 비운다.
          await tx("delete from voice_draft_emotions where draft_id=$1", [existing[0].id]);
          const { rows } = await tx("update voice_drafts set baseline_id=$2,revision=revision+1,updated_at=now() where id=$1 returning *", [existing[0].id, baselineId]);
          draft = rows[0];
        } else {
          const { rows } = await tx("insert into voice_drafts (voice_id,baseline_id,created_by) values ($1,$2,$3) returning *", [voiceId, baselineId, actor]);
          draft = rows[0];
        }
        const seen = new Set();
        for (const modelId of emotionModelIds) {
          const { rows: models } = await tx(
            "select id,voice_emotion_id from voice_emotion_models where id=$1 and voice_id=$2 and baseline_id=$3",
            [modelId, voiceId, baselineId],
          );
          if (!models.length) throw fail(400, `emotion model cannot be mixed into this baseline: ${modelId}`);
          if (seen.has(models[0].voice_emotion_id)) throw fail(400, "one model per emotion in a draft");
          seen.add(models[0].voice_emotion_id);
          await tx(
            `insert into voice_draft_emotions (voice_id,baseline_id,draft_id,voice_emotion_id,emotion_model_id) values ($1,$2,$3,$4,$5)`,
            [voiceId, baselineId, draft.id, models[0].voice_emotion_id, modelId],
          );
        }
        return { ...draft, emotion_model_ids: emotionModelIds };
      });
    },

    /**
     * publish 1단계 — 로컬 검증 뒤 pending 행을 만든다. 네트워크 호출은 밖(publisher)에서 한다.
     * 던지는 것: 404 voice 없음 · 400 draft 없음/미승인/모델 0 · 409 revision 충돌·pending 있음.
     */
    async beginPublication(rawVoiceId, { expected_revision: expectedRevision = null, published_by: publishedBy = null } = {}) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      return transact(async (tx) => {
        const voice = await lockVoice(tx, voiceId);
        const { rows: drafts } = await tx("select * from voice_drafts where voice_id=$1 and status='open' for update", [voiceId]);
        const draft = drafts[0];
        if (!draft) throw fail(400, "draft does not exist");
        if (expectedRevision !== null && draft.revision !== expectedRevision) throw fail(409, "draft revision conflict", { revision: draft.revision });
        const { rows: pending } = await tx("select id from voice_publications where voice_id=$1 and status='pending'", [voiceId]);
        if (pending.length) throw fail(409, "a publication is already pending — retry it or wait", { publication_id: pending[0].id });
        const { rows: invalid } = await tx(
          `select m.id from voice_draft_emotions de join voice_emotion_models m on m.id=de.emotion_model_id
            where de.draft_id=$1 and
              (m.review_status<>'approved' or not m.active or m.retired_at is not null or m.baseline_id<>$2)`,
          [draft.id, draft.baseline_id],
        );
        if (invalid.length) throw fail(400, "draft contains an unapproved, inactive, or mixed-baseline model");
        const { rows: emotions } = await tx(
          `select e.emotion, e.display_name, e.voice_description, e.labels, e.best_for, e.avoid_for, e.default_cues, e.prosody,
                  m.id as model_id, m.version as model_version, m.provider as model_provider, m.provider_reference_id as model_reference_id
             from voice_draft_emotions de
             join voice_emotions e on e.id=de.voice_emotion_id
             join voice_emotion_models m on m.id=de.emotion_model_id
            where de.draft_id=$1 order by e.emotion`,
          [draft.id],
        );
        if (!emotions.length) throw fail(400, "publish requires at least one approved emotion model");
        const { rows: baselines } = await tx("select * from voice_baselines where id=$1", [draft.baseline_id]);
        const publicationId = randomUUID();
        const payload = buildPayload({ voice, baseline: baselines[0], emotions, publicationId, draft, publishedBy });
        const { rows } = await tx(
          `insert into voice_publications (id,voice_id,draft_id,baseline_id,status,payload,published_by)
           values ($1,$2,$3,$4,'pending',$5,$6) returning *`,
          [publicationId, voiceId, draft.id, draft.baseline_id, json(payload), publishedBy],
        );
        return { publication: rows[0], payload };
      });
    },

    async getPublication(rawVoiceId, rawPublicationId) {
      const { rows } = await q(
        "select * from voice_publications where voice_id=$1 and id=$2",
        [uuid(rawVoiceId, "voice_id"), uuid(rawPublicationId, "publication_id")],
      );
      return rows[0] ?? null;
    },

    /** publish 3단계(성공) — 응답의 version 을 기록하고 voice 미러·draft 를 닫는다. */
    async completePublication(publicationId, response) {
      if (!new Set(["active", "inactive"]).has(response?.publication_status)) {
        throw fail(502, "product API returned an unknown publication status");
      }
      const remotelyInactive = response.publication_status === "inactive";
      return transact(async (tx) => {
        const { rows } = await tx(
          `update voice_publications set status=$5, version=$2, voice_version_id=$3, response=$4,
             published_at=now(), retired_at=case when $5='retired' then now() else null end, last_error=null
            where id=$1 and status='pending' returning *`,
          [publicationId, response.version, response.voice_version_id, json(response), remotelyInactive ? "retired" : "published"],
        );
        const publication = rows[0];
        if (!publication) throw fail(409, "publication is not pending");
        if (remotelyInactive) {
          await tx(
            "update voice_publications set status='retired', retired_at=coalesce(retired_at,now()) where voice_id=$1 and status='published'",
            [publication.voice_id],
          );
        }
        const { rows: voices } = await tx(
          `update voices set published_version=$2, published_voice_version_id=$3, publication_status=$4,
             published_at=now(), updated_at=now() where id=$1 returning *`,
          [publication.voice_id, response.version, response.voice_version_id, remotelyInactive ? "inactive" : "active"],
        );
        if (publication.draft_id) await tx("update voice_drafts set status='published', updated_at=now() where id=$1 and status='open'", [publication.draft_id]);
        return { publication, voice: voices[0] };
      });
    },

    /** 4xx — 이 발행본은 끝. draft 는 열린 채로 남아 고쳐서 다시 publish 한다(새 publication_id). */
    async failPublication(publicationId, { error, response = null } = {}) {
      const { rows } = await q(
        `update voice_publications set status='failed', attempts=attempts+1, last_error=$2, response=$3
          where id=$1 and status='pending' returning *`,
        [publicationId, String(error ?? "").slice(0, 2000), json(response)],
      );
      if (!rows[0]) throw fail(409, "publication is not pending");
      return rows[0];
    },

    /** 5xx·타임아웃 — pending 유지. 재시도가 같은 payload·키를 다시 보낸다. */
    async retryablePublication(publicationId, { error } = {}) {
      const { rows } = await q(
        `update voice_publications set attempts=attempts+1, last_error=$2
          where id=$1 and status='pending' returning *`,
        [publicationId, String(error ?? "").slice(0, 2000)],
      );
      if (!rows[0]) throw fail(409, "publication is not pending");
      return rows[0];
    },

    async prepareRetirement(rawVoiceId) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      return transact(async (tx) => {
        const voice = await lockVoice(tx, voiceId);
        const { rows: pending } = await tx(
          "select id from voice_publications where voice_id=$1 and status='pending'",
          [voiceId],
        );
        if (pending.length) {
          throw fail(409, "pending publication must be retried before retirement", { publication_id: pending[0].id });
        }
        if (!voice.published_version) throw fail(409, "voice has never been published");
        return voice;
      });
    },

    async markRetired(rawVoiceId) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      return transact(async (tx) => {
        const voice = await lockVoice(tx, voiceId);
        if (!voice.published_version) throw fail(409, "voice has never been published");
        const { rows: pending } = await tx("select id from voice_publications where voice_id=$1 and status='pending'", [voiceId]);
        if (pending.length) throw fail(409, "pending publication must be retried before retirement", { publication_id: pending[0].id });
        await tx("update voice_publications set status='retired', retired_at=now() where voice_id=$1 and status='published'", [voiceId]);
        const { rows } = await tx("update voices set publication_status='inactive', updated_at=now() where id=$1 returning *", [voiceId]);
        return rows[0];
      });
    },

    /** 최근 발행본(서비스 중인 것)의 payload. retire 됐거나 발행 전이면 null. */
    async publishedSnapshot(rawVoiceId) {
      const { rows } = await q(
        "select payload from voice_publications where voice_id=$1 and status='published' order by version desc limit 1",
        [uuid(rawVoiceId, "voice_id")],
      );
      return rows[0]?.payload ?? null;
    },

    /** 청취 대상 — baseline 또는 후보 하나. retired 아니면 pending·rejected 후보도 들을 수 있다(검수 용). */
    async auditionTarget(rawVoiceId, { baseline_id: baselineId = null, emotion_model_id: modelId = null } = {}) {
      const voiceId = uuid(rawVoiceId, "voice_id");
      if (Boolean(baselineId) === Boolean(modelId)) throw fail(400, "provide exactly one of baseline_id or emotion_model_id");
      if (baselineId) {
        const { rows } = await q(
          "select id as baseline_id, provider_reference_id, version as baseline_version from voice_baselines where id=$1 and voice_id=$2 and status<>'retired'",
          [uuid(baselineId, "baseline_id"), voiceId],
        );
        return rows[0] ? { ...rows[0], voice_id: voiceId, kind: "baseline", prosody: {} } : null;
      }
      const { rows } = await q(
        `select m.id as emotion_model_id, m.version as emotion_model_version, m.provider_reference_id, e.emotion, e.prosody
           from voice_emotion_models m join voice_emotions e on e.id=m.voice_emotion_id
          where m.id=$1 and m.voice_id=$2 and m.retired_at is null`,
        [uuid(modelId, "emotion_model_id"), voiceId],
      );
      return rows[0] ? { ...rows[0], voice_id: voiceId, kind: "emotion_model", prosody: rows[0].prosody ?? {} } : null;
    },
  };
}
