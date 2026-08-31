// 성우 관리 — 등록·검수·현역 지정·삭제.
// 갈 수 있는 단계는 서버의 `allowed_stages`로 받고, 거절된 요청은 서버 문장을 그대로 띄운다.
// 설계: docs/BACKOFFICE-UI.md §5

import { useCallback, useEffect, useState } from "react";
import { emotionVoice } from "../api/emotionVoice.js";
import VoiceModelHistory from "./VoiceModelHistory.jsx";

// 서버가 주는 값의 화면 표기. 표에 없는 값은 값 그대로 보여준다.
const STAGE_LABEL = {
  draft: "초안", review_pending: "검수 대기", reviewing: "검수 중",
  verified: "검증 완료", approved: "승인됨", rejected: "반려됨",
};
const STATUS_LABEL = { created: "미공개", active: "서비스 중", inactive: "내림" };
const STAGE_TONE = {
  approved: "passed", rejected: "failed",
  reviewing: "running", review_pending: "running", verified: "running",
};

const label = (map, value) => map[value] ?? value ?? "—";

export default function VoiceActors() {
  const [actors, setActors] = useState(null);
  const [openId, setOpenId] = useState(null);
  const [includeInactive, setIncludeInactive] = useState(true);
  const [newName, setNewName] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    try {
      setActors((await emotionVoice.listVoiceActors({ includeInactive })).voice_actors);
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [includeInactive]);

  useEffect(() => { reload(); }, [reload]);

  /** 요청 하나를 돌리고 실패하면 서버 문장을 error에 담는다. 성공하면 응답을 돌려준다. */
  async function run(action) {
    setBusy(true);
    try {
      const result = await action();
      setError(null);
      return result;
    } catch (err) {
      setError(err.message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function create(event) {
    event.preventDefault();
    const name = newName.trim();
    if (!name) return;
    const made = await run(() => emotionVoice.createVoiceActor(name));
    if (!made) return;
    setNewName("");
    await reload();
    setOpenId(made.id);
  }

  if (error && !actors) return <main className="catalog"><p className="error-note">{error}</p></main>;
  if (!actors) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;

  if (openId) {
    return (
      <ActorDetail
        actorId={openId}
        onBack={() => { setOpenId(null); reload(); }}
        onError={setError}
        error={error}
        run={run}
        busy={busy}
      />
    );
  }

  return (
    <main className="catalog">
      <div className="catalog-head">
        <h2>성우 ({actors.length})</h2>
        <label className="field inline">
          <input type="checkbox" checked={includeInactive} onChange={(e) => setIncludeInactive(e.target.checked)} />
          <span className="field-label">미공개·내린 성우까지</span>
        </label>
      </div>

      {error && <p className="error-note">{error}</p>}

      <form className="actor-new" onSubmit={create}>
        <input
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          placeholder="새 성우 이름 (예: 5-ai)"
          aria-label="새 성우 이름"
        />
        <button type="submit" className="primary-button small" disabled={busy || !newName.trim()}>등록</button>
        <span className="assist">등록하면 초안·미공개로 시작합니다 — 공개는 검수 뒤에 따로 켭니다.</span>
      </form>

      <table className="table">
        <thead><tr><th>이름</th><th>제작 단계</th><th>공개</th><th>감정</th></tr></thead>
        <tbody>
          {actors.map((actor) => (
            <tr key={actor.id} className="row-link" onClick={() => setOpenId(actor.id)}>
              <td>{actor.name}</td>
              <td><span className={`badge status-${STAGE_TONE[actor.stage] ?? "none"}`}>{label(STAGE_LABEL, actor.stage)}</span></td>
              <td>{label(STATUS_LABEL, actor.status)}</td>
              <td>{actor.emotions.length}축</td>
            </tr>
          ))}
        </tbody>
      </table>
      {actors.length === 0 && <p className="assist">성우가 없습니다. 위에서 등록하세요.</p>}
    </main>
  );
}

/** 성우 하나 — 단계·공개 전환과 감정별 현역, 그리고 이력. */
function ActorDetail({ actorId, onBack, onError, error, run, busy }) {
  const [actor, setActor] = useState(null);
  const [openEmotion, setOpenEmotion] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const reload = useCallback(async () => {
    try {
      setActor(await emotionVoice.getVoiceActor(actorId));
    } catch (err) {
      onError(err.message);
    }
  }, [actorId, onError]);

  useEffect(() => { reload(); }, [reload]);

  if (!actor) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;

  async function moveStage(stage) {
    if (await run(() => emotionVoice.setVoiceActorStage(actorId, stage))) await reload();
  }
  async function moveStatus(status) {
    if (await run(() => emotionVoice.setVoiceActorStatus(actorId, status))) await reload();
  }
  async function removeActor() {
    if (await run(() => emotionVoice.deleteVoiceActor(actorId))) onBack();
  }

  const isHuman = (stage) => stage === "approved" || stage === "rejected";

  return (
    <main className="catalog">
      <div className="catalog-head">
        <button type="button" className="ghost-button" onClick={onBack}>← 목록</button>
        <h2>{actor.name}</h2>
        <span className={`badge status-${STAGE_TONE[actor.stage] ?? "none"}`}>{label(STAGE_LABEL, actor.stage)}</span>
        <span className="assist">{label(STATUS_LABEL, actor.status)}</span>
      </div>

      {error && <p className="error-note">{error}</p>}

      <section className="actor-controls">
        <div className="control-row">
          <span className="field-label">제작 단계</span>
          {actor.allowed_stages.length === 0
            ? <span className="assist">더 옮길 곳이 없습니다.</span>
            : actor.allowed_stages.map((stage) => (
              <button
                key={stage} type="button" disabled={busy}
                className={isHuman(stage) ? "primary-button small" : "ghost-button"}
                onClick={() => moveStage(stage)}
              >
                {label(STAGE_LABEL, stage)}{isHuman(stage) ? " (사람 판정)" : ""}
              </button>
            ))}
        </div>
        <div className="control-row">
          <span className="field-label">서비스 공개</span>
          <button type="button" className="ghost-button" disabled={busy || actor.status === "active"}
            onClick={() => moveStatus("active")}>공개</button>
          <button type="button" className="ghost-button" disabled={busy || actor.status === "inactive"}
            onClick={() => moveStatus("inactive")}>내림</button>
          <span className="assist">승인해도 자동으로 공개되지 않습니다 — 두 축은 따로 움직입니다.</span>
        </div>
      </section>

      <table className="table">
        <thead><tr><th>감정</th><th>지금 쓰는 목소리</th><th>이력</th><th /></tr></thead>
        <tbody>
          {actor.emotions.map((row) => (
            <tr key={row.emotion}>
              <td>{row.emotion}{row.is_baseline ? " (기준)" : ""}</td>
              <td>
                {row.serving
                  ? <>v{row.serving.version} <code className="cell-cues">{row.serving.reference_id?.slice(0, 12)}…</code></>
                  : <span className="assist">지정 안 됨</span>}
              </td>
              <td>{row.history_count}벌</td>
              <td>
                <button type="button" className="ghost-button"
                  onClick={() => setOpenEmotion(openEmotion === row.emotion ? null : row.emotion)}>
                  {openEmotion === row.emotion ? "닫기" : "이력"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {actor.emotions.length === 0 && (
        <p className="assist">감정이 아직 없습니다 — 목소리는 voice-lab 파이프라인이 만듭니다.</p>
      )}

      {openEmotion && (
        <VoiceModelHistory
          actorId={actorId}
          emotion={openEmotion}
          servingId={actor.emotions.find((row) => row.emotion === openEmotion)?.serving?.model_id ?? null}
          onChanged={reload}
          run={run}
          busy={busy}
        />
      )}

      <section className="danger-zone">
        {confirmDelete ? (
          <>
            <span className="error-note">{actor.name}과 딸린 제작 이력을 전부 지웁니다. 되돌릴 수 없습니다.</span>
            <button type="button" className="primary-button small" disabled={busy} onClick={removeActor}>지운다</button>
            <button type="button" className="ghost-button" onClick={() => setConfirmDelete(false)}>취소</button>
          </>
        ) : (
          <button type="button" className="ghost-button" onClick={() => setConfirmDelete(true)}>성우 통째 삭제…</button>
        )}
      </section>
    </main>
  );
}
