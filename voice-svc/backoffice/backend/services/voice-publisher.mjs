// publish·retire — 로컬 원장과 voice-svc 사이의 2단계 발행.
//
//   1. 로컬 txn: draft 검증 → voice_publications(pending, payload) — ledger.beginPublication
//   2. 원격: PUT voice-svc …/publish, Idempotency-Key = publication.id            (트랜잭션 밖)
//   3. 로컬: 2xx → completePublication · 4xx → failPublication · 5xx/연결 실패 → retryablePublication
//
// 원격을 먼저 부르면 200 뒤 크래시 때 제품에 기록 없는 버전이 남고, txn 안에서 부르면 잠금이
// 타임아웃 내내 걸린다. pending 행 하나가 "동시 발행 1건"·"보낸 바이트"·"재개 가능 상태" 를 준다.
// 설계: docs/ARCHITECTURE.md §발행

import { httpError } from "../http/v1/respond.mjs";

export function createVoicePublisher({ ledger, voiceSvc }) {
  if (!ledger || !voiceSvc) throw new Error("createVoicePublisher requires ledger and voiceSvc");

  async function send(operationLedger, publication, payload) {
    let result;
    try {
      result = await voiceSvc.publish(publication.voice_id, payload, { idempotencyKey: publication.id });
    } catch (error) {
      const upstream = error?.upstream_status;
      if (Number.isInteger(upstream) && upstream >= 400 && upstream < 500) {
        await operationLedger.failPublication(publication.id, { error: error.message, response: { upstream_status: upstream, body: error.upstream_body ?? null } });
        throw httpError(502, `voice-svc 가 발행을 거절했습니다 (${upstream}): ${error.upstream_body ?? error.message}`, {
          upstream_status: upstream, publication_id: publication.id, outcome: "failed",
        });
      }
      await operationLedger.retryablePublication(publication.id, { error: error.message });
      throw httpError(502, "발행이 voice-svc 에서 확인되지 않았습니다 — 재시도하세요.", {
        upstream_status: upstream ?? null, publication_id: publication.id, outcome: "pending",
      });
    }
    return complete(operationLedger, publication.id, result);
  }

  async function complete(operationLedger, publicationId, result) {
    const { publication, voice } = await operationLedger.completePublication(publicationId, result);
    return {
      publication: {
        id: publication.id, version: publication.version, voice_version_id: publication.voice_version_id,
        published_at: publication.published_at, replayed: Boolean(result?.replayed),
      },
      voice,
    };
  }

  return {
    async publish(voiceId, body = {}) {
      return ledger.withPublicationLock(voiceId, async (operationLedger) => {
        const { publication, payload } = await operationLedger.beginPublication(voiceId, {
          expected_revision: body.expected_revision ?? null, published_by: body.published_by ?? null,
        });
        return send(operationLedger, publication, payload);
      });
    },

    /**
     * pending 발행 재시도. 먼저 voice-svc 의 발행 이력에서 같은 publication_id 를 찾는다 —
     * 응답만 유실됐던 경우는 원격을 다시 부르지 않고 로컬만 닫는다. 없으면 같은 payload·키를 다시 보낸다.
     */
    async retry(voiceId, publicationId) {
      return ledger.withPublicationLock(voiceId, async (operationLedger) => {
        const publication = await operationLedger.getPublication(voiceId, publicationId);
        if (!publication) throw httpError(404, "publication not found");
        if (publication.status !== "pending") throw httpError(409, `publication is ${publication.status}, not pending`);
        try {
          const remote = await voiceSvc.published(voiceId);
          if (!new Set(["active", "inactive"]).has(remote?.publication_status)) {
            throw httpError(502, "voice-svc 가 알 수 없는 발행 상태를 반환했습니다.", {
              publication_id: publication.id, outcome: "pending",
            });
          }
          const already = (remote?.versions ?? []).find((version) => version?.source?.publication_id === publicationId);
          if (already) {
            return complete(operationLedger, publicationId, {
              voice_id: voiceId, voice_version_id: already.id, version: already.version,
              publication_status: remote.publication_status, replayed: true,
            });
          }
        } catch (error) {
          // 404 = 아직 한 번도 발행 안 됨(정상). 그 밖의 실패는 재전송에서 다시 드러난다.
          if (error?.upstream_status !== 404 && !error?.upstream_status) {
            await operationLedger.retryablePublication(publication.id, { error: error.message });
            throw httpError(502, "voice-svc 에 닿지 못했습니다 — 잠시 뒤 다시 시도하세요.", { publication_id: publication.id, outcome: "pending" });
          }
        }
        return send(operationLedger, publication, publication.payload);
      });
    },

    /** 서비스 중지. voice-svc 먼저, 성공하면 로컬 미러. voice-svc 에 없는 Voice(404)면 409. */
    async retire(voiceId) {
      return ledger.withPublicationLock(voiceId, async (operationLedger) => {
        await operationLedger.prepareRetirement(voiceId);
        try {
          await voiceSvc.retire(voiceId);
        } catch (error) {
          if (error?.upstream_status === 404) throw httpError(409, "voice-svc 에 발행된 적 없는 Voice 입니다.");
          throw httpError(502, `voice-svc retire 실패: ${error.message}`, { upstream_status: error?.upstream_status ?? null });
        }
        return { voice: await operationLedger.markRetired(voiceId) };
      });
    },
  };
}
