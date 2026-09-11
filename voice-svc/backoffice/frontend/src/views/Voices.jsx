// Voice 관리 — 백오피스 API 의 Voice 제작 원장 화면. 성우 등록 → baseline → (생성 잡이 만든) 후보 검수·청취
// → 감정 정의 → 초안 → publish. 제품 API 에는 publish 로 넘긴 발행본만 있다.
// 규칙은 서버가 갖는다 — 막히는 요청은 서버가 돌려준 문장을 그대로 띄운다. 설계: docs/BACKOFFICE-UI.md §5
import { useCallback, useEffect, useMemo, useState } from "react";
import { runCatalog } from "../api/runCatalog.js";

const publicationLabel = { created: "미발행", active: "서비스 중", inactive: "중지" };
const publicationStatusLabel = { pending: "전송 대기", published: "발행됨", failed: "거절됨", retired: "중지됨" };
const fmtDate = (value) => (value ? String(value).replace("T", " ").slice(0, 19) : "—");
const csv = (list) => (list ?? []).join(", ");
const parseCsv = (text) => String(text ?? "").split(",").map((item) => item.trim()).filter(Boolean);
function sameSet(left, right) {
  const leftSet = new Set(left);
  const rightSet = new Set(right);
  return leftSet.size === rightSet.size && [...leftSet].every((value) => rightSet.has(value));
}

function baselineAfterReload(next, current) {
  if (next.draft?.baseline_id) return next.draft.baseline_id;
  if (current && next.baselines.some((baseline) => baseline.id === current)) return current;
  return next.baselines[0]?.id ?? "";
}

export default function Voices() {
  const [voices, setVoices] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [name, setName] = useState("");
  const [referenceId, setReferenceId] = useState("");
  const [error, setError] = useState(null);

  const reload = useCallback(async () => {
    try { setVoices((await runCatalog.listVoices()).voices); setError(null); }
    catch (err) { setError(err.message); }
  }, []);
  useEffect(() => { reload(); }, [reload]);

  async function create(event) {
    event.preventDefault();
    try {
      const made = await runCatalog.createVoice({ name: name.trim(), providerReferenceId: referenceId.trim() });
      setName(""); setReferenceId(""); setSelectedId(made.voice.id); await reload();
    } catch (err) { setError(err.message); }
  }

  if (selectedId) return <VoiceDetail voiceId={selectedId} onBack={() => { setSelectedId(null); reload(); }} />;
  return (
    <main className="catalog">
      <div className="catalog-head"><h2>Voice ({voices?.length ?? 0})</h2></div>
      {error && <p className="error-note">{error}</p>}
      <form className="actor-new" onSubmit={create}>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="외부 공개 Voice 이름" />
        <input value={referenceId} onChange={(e) => setReferenceId(e.target.value)} placeholder="Baseline provider reference ID" />
        <button className="primary-button small" disabled={!name.trim() || !referenceId.trim()}>Baseline v1 등록</button>
      </form>
      <p className="assist">UUID 는 이 원장이 발급한다. 제품 API 에는 Publish 때 처음 행이 생긴다.</p>
      {!voices ? <p className="assist">불러오는 중…</p> : (
        <table className="table">
          <thead><tr><th>이름</th><th>발행 상태</th><th>현재 버전</th><th>초안</th><th>Baseline</th><th>후보</th></tr></thead>
          <tbody>{voices.map((voice) => (
            <tr key={voice.id} className="row-link" onClick={() => setSelectedId(voice.id)}>
              <td>{voice.name}</td>
              <td>{publicationLabel[voice.publication_status] ?? voice.publication_status}{voice.pending_publication_id ? " · 발행 전송 대기" : ""}</td>
              <td>{voice.published_version ? `v${voice.published_version}` : "—"}</td>
              <td>{voice.draft_revision ? `rev ${voice.draft_revision}` : "—"}</td>
              <td>{voice.baseline_count}</td><td>{voice.model_count}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </main>
  );
}

function VoiceDetail({ voiceId, onBack }) {
  const [voice, setVoice] = useState(null);
  const [baselineId, setBaselineId] = useState("");
  const [selectedModels, setSelectedModels] = useState([]);
  const [baselineReference, setBaselineReference] = useState("");
  const [evaluationText, setEvaluationText] = useState("안녕하세요. 목소리를 확인합니다.");
  const [rejecting, setRejecting] = useState(null); // { modelId, reason }
  const [editingEmotion, setEditingEmotion] = useState(null); // 감정 정의 편집 폼 상태
  const [error, setError] = useState(null);
  const [note, setNote] = useState(null);

  const reload = useCallback(async () => {
    try {
      const next = await runCatalog.getVoice(voiceId);
      setVoice(next);
      setBaselineId((current) => baselineAfterReload(next, current));
      setSelectedModels(next.draft?.emotions?.map((entry) => entry.emotion_model_id) ?? []);
      setError(null);
    } catch (err) { setError(err.message); }
  }, [voiceId]);
  useEffect(() => { reload(); }, [reload]);

  const draft = voice?.draft ?? null;
  const pending = useMemo(() => (voice?.publications ?? []).find((entry) => entry.status === "pending") ?? null, [voice]);
  const models = useMemo(() => (voice?.emotion_models ?? []).filter((model) => model.baseline_id === baselineId), [voice, baselineId]);
  const persistedModels = draft?.emotions?.map((entry) => entry.emotion_model_id) ?? [];
  const selectionDirty = Boolean(draft)
    && (baselineId !== draft.baseline_id || !sameSet(selectedModels, persistedModels));

  async function act(work, message) {
    try { await work(); setNote(message); setError(null); await reload(); }
    catch (err) { setError(err.message); await reload(); }
  }
  async function listen(target) {
    try {
      const blob = await runCatalog.auditionVoice(voiceId, { text: evaluationText, ...target });
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.addEventListener("ended", () => URL.revokeObjectURL(url), { once: true });
      await audio.play();
      setError(null);
    } catch (err) { setError(err.message); }
  }
  function toggle(model) {
    setSelectedModels((current) => current.includes(model.id)
      ? current.filter((id) => id !== model.id)
      : [...current.filter((id) => models.find((entry) => entry.id === id)?.voice_emotion_id !== model.voice_emotion_id), model.id]);
  }
  function startEmotionEdit(emotion) {
    setEditingEmotion({
      emotion: emotion.emotion, display_name: emotion.display_name, voice_description: emotion.voice_description,
      labels: csv(emotion.labels), best_for: csv(emotion.best_for), avoid_for: csv(emotion.avoid_for),
      default_cues: csv(emotion.default_cues), speed: emotion.prosody?.speed ?? "",
    });
  }
  async function saveEmotion(event) {
    event.preventDefault();
    const form = editingEmotion;
    const speed = form.speed === "" ? null : Number(form.speed);
    await act(() => runCatalog.upsertVoiceEmotion(voiceId, form.emotion, {
      display_name: form.display_name, voice_description: form.voice_description,
      labels: parseCsv(form.labels), best_for: parseCsv(form.best_for), avoid_for: parseCsv(form.avoid_for),
      default_cues: parseCsv(form.default_cues), prosody: speed === null ? null : { speed },
    }), `${form.emotion} 정의를 저장했습니다.`);
    setEditingEmotion(null);
  }

  if (!voice) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;
  const published = voice.published;
  return (
    <main className="catalog">
      <div className="catalog-head"><button className="ghost-button" onClick={onBack}>← 목록</button><h2>{voice.name}</h2>
        <span className="assist">
          {publicationLabel[voice.publication_status] ?? voice.publication_status}
          {published ? ` · v${published.version}` : " · 발행 전"}
        </span>
        {voice.publication_status === "active" && <button className="ghost-button" onClick={() => act(() => runCatalog.retireVoice(voiceId), "서비스에서 내렸습니다. 다시 올리려면 초안을 다시 저장한 뒤 Publish 합니다(제품 API 에서 새 버전).")}>서비스 중지</button>}
      </div>
      {error && <p className="error-note">{error}</p>}{note && <p className="assist">{note}</p>}
      {pending && (
        <p className="error-note">
          발행이 제품 API 에서 확인되지 않았습니다({fmtDate(pending.requested_at)}, 시도 {pending.attempts}회{pending.last_error ? ` — ${pending.last_error}` : ""}).
          {" "}<button className="ghost-button" onClick={() => act(() => runCatalog.retryPublication(voiceId, pending.id), "발행을 재시도했습니다.")}>재시도</button>
        </p>
      )}

      <section className="actor-controls">
        <h3>Baseline 이력</h3>
        <div className="control-row">
          <input value={evaluationText} onChange={(e) => setEvaluationText(e.target.value)} placeholder="평가 문장" />
          <select value={baselineId} onChange={(e) => { setBaselineId(e.target.value); setSelectedModels([]); }}>
            {voice.baselines.map((baseline) => <option key={baseline.id} value={baseline.id}>v{baseline.version} · {baseline.provider_reference_id}</option>)}
          </select>
          <button className="ghost-button" disabled={!baselineId || !evaluationText.trim()} onClick={() => listen({ baseline_id: baselineId })}>Baseline 듣기</button>
          <input value={baselineReference} onChange={(e) => setBaselineReference(e.target.value)} placeholder="새 baseline reference ID" />
          <button className="ghost-button" disabled={!baselineReference.trim()} onClick={() => act(
            () => runCatalog.addVoiceBaseline(voiceId, baselineReference.trim()), "Baseline 버전을 추가했습니다.",
          )}>Baseline 추가</button>
        </div>
        <p className="assist">Baseline을 바꾸면 이전 초안 선택은 비워집니다. 한 Voice 버전에는 같은 Baseline에서 파생된 모델만 담을 수 있습니다. 듣기는 Fish 1회 과금입니다.</p>
      </section>

      <section className="model-history">
        <h3>감정 정의</h3>
        <p className="assist">분류기가 라우팅 근거로 읽는 필드입니다. 설명·라벨·적합·부적합·기본 cue 가 비어 있으면 Publish 가 거절됩니다.</p>
        <table className="table"><thead><tr><th>감정</th><th>표시 이름</th><th>설명</th><th>라벨</th><th>적합</th><th>부적합</th><th>기본 cue</th><th>속도</th><th /></tr></thead>
          <tbody>{voice.emotions.map((emotion) => <tr key={emotion.id}>
            <td>{emotion.emotion}</td><td>{emotion.display_name}</td><td>{emotion.voice_description}</td>
            <td>{csv(emotion.labels)}</td><td>{csv(emotion.best_for)}</td><td>{csv(emotion.avoid_for)}</td><td>{csv(emotion.default_cues)}</td>
            <td>{emotion.prosody?.speed ?? "—"}</td>
            <td><button className="ghost-button" onClick={() => startEmotionEdit(emotion)}>편집</button></td>
          </tr>)}</tbody>
        </table>
        {!voice.emotions.length && <p className="assist">감정 정의가 없습니다. 생성 잡이 후보를 등록하면 감정 이름만으로 생기고, 나머지는 여기서 채웁니다.</p>}
        {editingEmotion && (
          <form className="actor-new" onSubmit={saveEmotion}>
            <strong>{editingEmotion.emotion}</strong>
            <input value={editingEmotion.display_name} onChange={(e) => setEditingEmotion({ ...editingEmotion, display_name: e.target.value })} placeholder="표시 이름" />
            <input value={editingEmotion.voice_description} onChange={(e) => setEditingEmotion({ ...editingEmotion, voice_description: e.target.value })} placeholder="설명 (분류 근거)" />
            <input value={editingEmotion.labels} onChange={(e) => setEditingEmotion({ ...editingEmotion, labels: e.target.value })} placeholder="라벨 (쉼표)" />
            <input value={editingEmotion.best_for} onChange={(e) => setEditingEmotion({ ...editingEmotion, best_for: e.target.value })} placeholder="적합 (쉼표)" />
            <input value={editingEmotion.avoid_for} onChange={(e) => setEditingEmotion({ ...editingEmotion, avoid_for: e.target.value })} placeholder="부적합 (쉼표)" />
            <input value={editingEmotion.default_cues} onChange={(e) => setEditingEmotion({ ...editingEmotion, default_cues: e.target.value })} placeholder="기본 cue (쉼표)" />
            <input value={editingEmotion.speed} onChange={(e) => setEditingEmotion({ ...editingEmotion, speed: e.target.value })} placeholder="속도 0.5~2 (비우면 없음)" />
            <button className="primary-button small">저장</button>
            <button type="button" className="ghost-button" onClick={() => setEditingEmotion(null)}>취소</button>
          </form>
        )}
      </section>

      <section className="model-history">
        <h3>감정 모델 후보</h3>
        <table className="table"><thead><tr><th>선택</th><th>감정</th><th>버전/후보</th><th>검토</th><th>활성</th><th>Reference</th><th /></tr></thead>
          <tbody>{models.map((model) => <tr key={model.id}>
            <td><input type="checkbox" checked={selectedModels.includes(model.id)} disabled={model.review_status !== "approved" || !model.active} onChange={() => toggle(model)} /></td>
            <td>{model.emotion}</td><td>v{model.version}{model.candidate_index != null ? ` / #${model.candidate_index}` : ""}</td>
            <td>{model.review_status}{model.rejection_reason ? ` — ${model.rejection_reason}` : ""}</td>
            <td><button className="ghost-button" onClick={() => act(
              () => runCatalog.updateEmotionModel(model.id, { active: !model.active, reason: model.active ? "화면에서 비활성" : null }),
              model.active ? "후보를 비활성으로 표시했습니다." : "후보를 다시 활성으로 표시했습니다.",
            )}>{model.active ? "활성" : "비활성"}</button></td>
            <td><code>{model.provider_reference_id}</code></td>
            <td>
              <button className="ghost-button" disabled={!evaluationText.trim() || model.retired_at} onClick={() => listen({ emotion_model_id: model.id })}>듣기</button>
              {model.review_status !== "approved" && <button className="ghost-button" onClick={() => act(
                () => runCatalog.reviewEmotionModel(model.id, "approved"), "후보를 승인했습니다.",
              )}>승인</button>}
              {model.review_status !== "rejected" && (rejecting?.modelId === model.id
                ? <>
                  <input value={rejecting.reason} onChange={(e) => setRejecting({ modelId: model.id, reason: e.target.value })} placeholder="반려 사유" />
                  <button className="ghost-button" disabled={!rejecting.reason.trim()} onClick={() => { const reason = rejecting.reason.trim(); setRejecting(null); act(() => runCatalog.reviewEmotionModel(model.id, "rejected", reason), "후보를 반려했습니다."); }}>확정</button>
                  <button className="ghost-button" onClick={() => setRejecting(null)}>취소</button>
                </>
                : <button className="ghost-button" onClick={() => setRejecting({ modelId: model.id, reason: "" })}>반려</button>)}
            </td>
          </tr>)}</tbody>
        </table>
        {!models.length && <p className="assist">이 Baseline에서 생성된 후보가 없습니다. 생성 탭에서 이 Voice·Baseline 으로 잡을 넣으면 러너가 등록합니다.</p>}
      </section>

      <div className="control-row">
        <button className="ghost-button" disabled={!baselineId || Boolean(pending)} onClick={() => act(
          () => runCatalog.saveVoiceDraft(voiceId, { baselineId, emotionModelIds: selectedModels, expectedRevision: draft?.revision ?? null }),
          "초안을 저장했습니다.",
        )}>초안 저장</button>
        <button className="primary-button small" disabled={!draft || !selectedModels.length || Boolean(pending) || selectionDirty} onClick={() => act(
          () => runCatalog.publishVoice(voiceId, draft.revision), "새 Voice 버전을 발행했습니다.",
        )}>Publish</button>
        <span className={selectionDirty ? "error-note" : "assist"}>
          {selectionDirty
            ? "현재 선택이 저장된 초안과 다릅니다. 먼저 초안 저장 후 Publish 하세요."
            : "Publish 는 발행본을 제품 API 로 넘깁니다. 버전 번호는 제품 API 가 매기고 발행본은 불변입니다."}
        </span>
      </div>

      <section className="model-history">
        <h3>발행 이력</h3>
        <table className="table"><thead><tr><th>상태</th><th>버전</th><th>요청</th><th>발행</th><th>시도</th><th>오류</th></tr></thead>
          <tbody>{(voice.publications ?? []).map((entry) => <tr key={entry.id}>
            <td>{publicationStatusLabel[entry.status] ?? entry.status}</td>
            <td>{entry.version ? `v${entry.version}` : "—"}</td>
            <td>{fmtDate(entry.requested_at)}</td><td>{fmtDate(entry.published_at)}</td>
            <td>{entry.attempts}</td><td>{entry.last_error ?? "—"}</td>
          </tr>)}</tbody>
        </table>
        {!(voice.publications ?? []).length && <p className="assist">아직 발행한 적이 없습니다.</p>}
      </section>
    </main>
  );
}
