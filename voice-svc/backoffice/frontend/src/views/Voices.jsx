import { useCallback, useEffect, useMemo, useState } from "react";
import { emotionVoice } from "../api/emotionVoice.js";

const publicationLabel = { created: "미발행", active: "서비스 중", inactive: "중지" };

export default function Voices() {
  const [voices, setVoices] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [name, setName] = useState("");
  const [referenceId, setReferenceId] = useState("");
  const [error, setError] = useState(null);

  const reload = useCallback(async () => {
    try { setVoices((await emotionVoice.listVoices()).voices); setError(null); }
    catch (err) { setError(err.message); }
  }, []);
  useEffect(() => { reload(); }, [reload]);

  async function create(event) {
    event.preventDefault();
    try {
      const made = await emotionVoice.createVoice({ name: name.trim(), providerReferenceId: referenceId.trim() });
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
      {!voices ? <p className="assist">불러오는 중…</p> : (
        <table className="table">
          <thead><tr><th>이름</th><th>준비 상태</th><th>발행 상태</th><th>현재 버전</th><th>Baseline</th><th>후보</th></tr></thead>
          <tbody>{voices.map((voice) => (
            <tr key={voice.id} className="row-link" onClick={() => setSelectedId(voice.id)}>
              <td>{voice.name}</td><td>{voice.readiness_status}</td>
              <td>{publicationLabel[voice.publication_status] ?? voice.publication_status}</td>
              <td>{voice.current_version ? `v${voice.current_version}` : "—"}</td>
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
  const [error, setError] = useState(null);
  const [note, setNote] = useState(null);

  const reload = useCallback(async () => {
    try {
      const next = await emotionVoice.getVoice(voiceId);
      setVoice(next);
      const draft = next.versions.find((version) => version.status === "draft");
      setBaselineId(draft?.baseline_version_id ?? next.baselines[0]?.id ?? "");
      setSelectedModels(draft?.emotions?.map((entry) => entry.emotion_model_id) ?? []);
      setError(null);
    } catch (err) { setError(err.message); }
  }, [voiceId]);
  useEffect(() => { reload(); }, [reload]);

  const draft = useMemo(() => voice?.versions.find((version) => version.status === "draft") ?? null, [voice]);
  const models = useMemo(() => (voice?.emotion_models ?? []).filter((model) => model.baseline_version_id === baselineId), [voice, baselineId]);

  async function act(work, message) {
    try { await work(); setNote(message); setError(null); await reload(); }
    catch (err) { setError(err.message); }
  }
  async function listen(target) {
    try {
      const blob = await emotionVoice.evaluateVoice(voiceId, { text: evaluationText, ...target });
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

  if (!voice) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;
  return (
    <main className="catalog">
      <div className="catalog-head"><button className="ghost-button" onClick={onBack}>← 목록</button><h2>{voice.name}</h2>
        <span className="assist">현재 {voice.current_version ? `v${voice.current_version}` : "미발행"}</span></div>
      {error && <p className="error-note">{error}</p>}{note && <p className="assist">{note}</p>}

      <section className="actor-controls">
        <h3>Baseline 이력</h3>
        <div className="control-row">
          <input value={evaluationText} onChange={(e) => setEvaluationText(e.target.value)} placeholder="평가 문장" />
          <select value={baselineId} onChange={(e) => { setBaselineId(e.target.value); setSelectedModels([]); }}>
            {voice.baselines.map((baseline) => <option key={baseline.id} value={baseline.id}>v{baseline.version} · {baseline.provider_reference_id}</option>)}
          </select>
          <button className="ghost-button" disabled={!baselineId || !evaluationText.trim()} onClick={() => listen({ baseline_version_id: baselineId })}>Baseline 듣기</button>
          <input value={baselineReference} onChange={(e) => setBaselineReference(e.target.value)} placeholder="새 baseline reference ID" />
          <button className="ghost-button" disabled={!baselineReference.trim()} onClick={() => act(
            () => emotionVoice.addVoiceBaseline(voiceId, baselineReference.trim()), "Baseline 버전을 추가했습니다.",
          )}>Baseline 추가</button>
        </div>
        <p className="assist">Baseline을 바꾸면 이전 초안 선택은 비워집니다. 한 Voice 버전에는 같은 Baseline에서 파생된 모델만 담을 수 있습니다.</p>
      </section>

      <section className="model-history">
        <h3>감정 모델 후보</h3>
        <table className="table"><thead><tr><th>선택</th><th>감정</th><th>버전/후보</th><th>검토</th><th>Reference</th><th /></tr></thead>
          <tbody>{models.map((model) => <tr key={model.id}>
            <td><input type="checkbox" checked={selectedModels.includes(model.id)} disabled={model.review_status !== "approved" || !model.active} onChange={() => toggle(model)} /></td>
            <td>{model.emotion}</td><td>v{model.version}{model.candidate_index != null ? ` / #${model.candidate_index}` : ""}</td>
            <td>{model.review_status}</td><td><code>{model.provider_reference_id}</code></td>
            <td><button className="ghost-button" disabled={!evaluationText.trim()} onClick={() => listen({ emotion_model_id: model.id })}>듣기</button>{model.review_status !== "approved" && <button className="ghost-button" onClick={() => act(
              () => emotionVoice.reviewEmotionModel(model.id, "approved"), "후보를 승인했습니다.",
            )}>승인</button>}</td>
          </tr>)}</tbody>
        </table>
        {!models.length && <p className="assist">이 Baseline에서 생성된 후보가 없습니다.</p>}
      </section>

      <div className="control-row">
        <button className="ghost-button" disabled={!baselineId} onClick={() => act(
          () => emotionVoice.saveVoiceDraft(voiceId, { baselineVersionId: baselineId, emotionModelIds: selectedModels, expectedRevision: draft?.revision ?? null }),
          "서버 초안을 저장했습니다.",
        )}>초안 저장</button>
        <button className="primary-button small" disabled={!draft || !selectedModels.length} onClick={() => act(
          () => emotionVoice.publishVoice(voiceId, draft.revision), "새 Voice 버전을 발행했습니다.",
        )}>Publish</button>
        <span className="assist">Publish 시점에 버전 번호가 부여되며 발행본은 불변입니다.</span>
      </div>
    </main>
  );
}
