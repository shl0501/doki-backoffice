// 감정 하나의 제작 이력 — 내려간 버전까지 전부 보여주고, 현역 지정과 삭제를 건다.
// 삭제는 대상 셋(기록 / Fish 원격 모델 / 오디오)이 각각 독립 버튼이다.
// 설계: docs/BACKOFFICE-UI.md §5

import { useCallback, useEffect, useState } from "react";
import { emotionVoice } from "../api/emotionVoice.js";

const fmtDate = (value) => (value ? String(value).replace("T", " ").slice(0, 10) : "—");

// 삭제 대상별 버튼 라벨과 확인 줄 문구. key는 DELETE 경로의 target 조각이다.
const TARGETS = [
  { key: null, label: "기록", warn: "검증 결과까지 함께 사라집니다." },
  { key: "remote", label: "Fish 모델", warn: "Fish 계정에서 지웁니다. 같은 목소리는 다시 만들 수 없습니다." },
  { key: "audio", label: "음원", warn: "voice-lab이 나중에 집행합니다 — 지금은 요청만 남습니다." },
];

/** 스트레스·인수 결과를 한 칸에 — 없으면 "—", 있으면 통과 여부와 수치. */
function evidenceCell(model) {
  const parts = [];
  if (model.stress) {
    const rate = model.stress.success_rate;
    parts.push(`스트레스 ${model.stress.passed ? "통과" : "미달"}${rate != null ? ` ${(rate * 100).toFixed(1)}%` : ""}`);
  }
  if (model.gate?.mean != null) parts.push(`화자 ${model.gate.mean.toFixed(3)}`);
  return parts.length ? parts.join(" · ") : "—";
}

export default function VoiceModelHistory({ actorId, emotion, servingId, onChanged, run, busy }) {
  const [models, setModels] = useState(null);
  const [pending, setPending] = useState(null); // { modelId, target }
  const [note, setNote] = useState(null);

  const reload = useCallback(async () => {
    const data = await run(() => emotionVoice.listVoiceModels(actorId, emotion));
    if (data) setModels(data.models);
  }, [actorId, emotion, run]);

  useEffect(() => { reload(); }, [reload]);

  if (!models) return <p className="assist">이력을 불러오는 중…</p>;

  async function makeServing(modelId) {
    if (await run(() => emotionVoice.setServingModel(actorId, emotion, modelId))) {
      setNote("현역을 바꿨습니다.");
      await onChanged();
      await reload();
    }
  }

  async function remove({ modelId, target }) {
    const result = await run(() => emotionVoice.deleteVoiceModel(modelId, target));
    setPending(null);
    if (!result) return;
    setNote(result.deleted === "audio_requested"
      ? "음원 삭제를 요청했습니다. voice-lab에서 apply-asset-deletions로 집행합니다."
      : "지웠습니다.");
    await onChanged();
    await reload();
  }

  return (
    <section className="model-history">
      <h3>{emotion} 이력 ({models.length}벌)</h3>
      {note && <p className="assist">{note}</p>}
      <table className="table">
        <thead>
          <tr><th>버전</th><th>만든 날</th><th>상태</th><th>기계 증거</th><th>사람 판정</th><th>메모</th><th /></tr>
        </thead>
        <tbody>
          {models.map((model) => {
            const serving = model.id === servingId;
            return (
              <tr key={model.id} className={serving ? "row-serving" : undefined}>
                <td>v{model.version}{serving ? " ★" : ""}</td>
                <td>{fmtDate(model.created_at)}</td>
                <td>{model.active ? (serving ? "현역" : "활성") : "내려감"}</td>
                <td className="cell-cues">{evidenceCell(model)}</td>
                <td>{model.acceptance?.human_verdict ?? <span className="assist">아직 없음</span>}</td>
                <td className="cell-text">{model.notes ?? "—"}</td>
                <td className="model-actions">
                  {!serving && model.active && (
                    <button type="button" className="ghost-button" disabled={busy}
                      onClick={() => makeServing(model.id)}>현역으로</button>
                  )}
                  {TARGETS.map((target) => (
                    <button
                      key={target.label} type="button" className="ghost-button" disabled={busy || serving}
                      title={serving ? "현역은 지울 수 없습니다 — 현역을 먼저 바꾸세요" : undefined}
                      onClick={() => setPending({ modelId: model.id, target: target.key, ...target })}
                    >
                      {target.label} 삭제
                    </button>
                  ))}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      {pending && (
        <p className="confirm-row">
          <span className="error-note">{pending.label} 삭제 — {pending.warn}</span>
          <button type="button" className="primary-button small" disabled={busy}
            onClick={() => remove(pending)}>지운다</button>
          <button type="button" className="ghost-button" onClick={() => setPending(null)}>취소</button>
        </p>
      )}
    </section>
  );
}
