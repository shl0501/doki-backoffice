// Voice 상세의 하위 영역들 — 개요(baseline) · 감정 정의 · 후보 검수 · 발행. 생성 잡은 VoiceJobs.jsx.
// 영역마다 h2 하나로 시작하고, 영역 안의 범위 컨트롤(평가 문장·baseline 선택)은 그 영역 맨 위에 둔다.
// 설계: docs/BACKOFFICE-UI.md §5
import { useMemo, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import { fmtDate } from "../../lib/format.js";
import VoiceDesign from "./VoiceDesign.jsx";
import { baselineLabel, provenanceLabel, publicationStatusLabel } from "./labels.js";

const csv = (list) => (list ?? []).join(", ");
const parseCsv = (text) => String(text ?? "").split(",").map((item) => item.trim()).filter(Boolean);
function sameSet(left, right) {
  const leftSet = new Set(left);
  const rightSet = new Set(right);
  return leftSet.size === rightSet.size && [...leftSet].every((value) => rightSet.has(value));
}

function EvaluationSentence({ evaluationText, setEvaluationText }) {
  return (
    <label className="field inline scope-field">
      <span className="field-label">평가 문장</span>
      <input value={evaluationText} onChange={(e) => setEvaluationText(e.target.value)} placeholder="듣기에 쓸 문장" />
    </label>
  );
}

// ── 개요 ─────────────────────────────────────────────────────────────────────

/** 이 Voice 가 기록한 Fish 모델 수(baseline·후보). 디자인 세션의 클론은 상세에 없어 빠진다 — 서버가 더 안다. */
function fishModelCount(voice) {
  const references = [...voice.baselines, ...voice.emotion_models].map((row) => row.provider_reference_id);
  return new Set(references.filter(Boolean)).size;
}

/** 삭제 응답 → 목록 화면에 들고 갈 한 줄. 실패한 정리는 숨기지 않는다 — 로그가 유일한 근거라서다. */
function deleteSummary(result) {
  const parts = [`"${result.deleted.name}" 을(를) 지웠습니다.`];
  if (result.published_openings) parts.push(`발행돼 있던 오프닝 ${result.published_openings}개는 더 이상 조회되지 않습니다.`);
  if (result.objects.failed.length) parts.push(`S3 정리 실패 ${result.objects.failed.length}건 — 서버 로그(voice.delete.result)를 보세요.`);
  if (result.fish) {
    const failed = result.fish.failed.length ? ` · 실패 ${result.fish.failed.length}개(${result.fish.failed.join(", ")})` : "";
    parts.push(`Fish 모델 ${result.fish.removed.length}개 삭제${failed}.`);
  }
  return parts.join(" ");
}

/** 우리 서비스가 부르는 이름·묘사 — Voice 단위. name(ko-F-1)은 고유한 운영용 이름으로 따로 남는다. */
function VoiceLabels({ voice, voiceId, act }) {
  const [displayName, setDisplayName] = useState(voice.display_name ?? "");
  const [description, setDescription] = useState(voice.description ?? "");
  const changed = displayName !== (voice.display_name ?? "") || description !== (voice.description ?? "");
  return (
    <section className="page-section">
      <h2>이름·묘사</h2>
      <p className="assist">
        우리 서비스가 이 목소리를 부르는 이름과 묘사입니다. 운영용 이름 <code>{voice.name}</code> 과 따로입니다.
        발행된 Voice 면 저장하는 즉시 제품 API 에도 반영됩니다(새 버전 없음).
      </p>
      <form className="form-grid" onSubmit={(event) => {
        event.preventDefault();
        act(async () => {
          const result = await runCatalog.updateVoiceLabels(voiceId, { displayName, description });
          return result;
        }, "이름·묘사를 저장했습니다.");
      }}>
        <label className="field"><span className="field-label">서비스 이름 (64자)</span>
          <input value={displayName} maxLength={64} onChange={(e) => setDisplayName(e.target.value)} placeholder="예: 따뜻한 여성" /></label>
        <label className="field"><span className="field-label">서비스 묘사 (1000자)</span>
          <textarea value={description} maxLength={1000} rows={2} onChange={(e) => setDescription(e.target.value)} placeholder="예: 중간 높이의 따뜻하고 둥근 음색." /></label>
        <div><button className="primary-button small" disabled={!changed}>저장</button></div>
      </form>
    </section>
  );
}

export function VoiceOverview({ voice, voiceId, act, remove, listen, evaluationText, setEvaluationText }) {
  const [reference, setReference] = useState("");
  const [title, setTitle] = useState("");
  const [designing, setDesigning] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [purgeRemote, setPurgeRemote] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const published = voice.published;
  const draft = voice.draft;
  const everPublished = Boolean(voice.published_version);
  const fishCount = fishModelCount(voice);

  return (
    <>
      <section className="page-section">
        <h2>요약</h2>
        <dl className="metrics run-facts">
          <div><dt>Voice ID</dt><dd>{voice.id}</dd></div>
          <div><dt>발행 버전</dt><dd>{published ? `v${published.version}` : "—"}</dd></div>
          <div><dt>초안</dt><dd>{draft ? `rev ${draft.revision}` : "—"}</dd></div>
          <div><dt>Baseline</dt><dd>{voice.baselines.length}</dd></div>
          <div><dt>감정 정의</dt><dd>{voice.emotions.length}</dd></div>
          <div><dt>후보 모델</dt><dd>{voice.emotion_models.length}</dd></div>
        </dl>
      </section>

      <VoiceLabels key={`${voice.display_name}|${voice.description}`} voice={voice} voiceId={voiceId} act={act} />

      <section className="page-section">
        <h2>Baseline</h2>
        <p className="assist">
          원본 목소리 모델의 버전입니다. "후보 만들기" 가 baseline 을 그대로 발행 후보로 올립니다. Fish 이름·묘사는
          등록할 때 Fish 에서 읽어 두고(비어 있으면 "Fish 에서 읽기"), 다음 발행 때 제품 버전에 실립니다.
          듣기는 Fish 1회 과금입니다.
        </p>
        <EvaluationSentence evaluationText={evaluationText} setEvaluationText={setEvaluationText} />
        <table className="table">
          <thead><tr><th>이름</th><th>버전</th><th>Fish ID</th><th>Fish 이름·묘사</th><th>출처</th><th>지시문</th><th>등록</th><th /></tr></thead>
          <tbody>{voice.baselines.map((baseline) => (
            <tr key={baseline.id}>
              <td>{baseline.title || "이름 없음"}</td>
              <td>v{baseline.version}{draft?.baseline_id === baseline.id ? " · 초안" : ""}</td>
              <td><code>{baseline.provider_reference_id}</code></td>
              <td className="cell-text">
                {baseline.provider_title || baseline.provider_description
                  ? <><strong>{baseline.provider_title ?? "—"}</strong> {baseline.provider_description ?? ""}</>
                  : "—"}
                {" "}<button type="button" className="link-button" onClick={() => act(
                  () => runCatalog.refreshProviderLabels(voiceId, baseline.id),
                  "Fish 이름·묘사를 다시 읽었습니다.",
                )}>Fish 에서 읽기</button>
              </td>
              <td>{provenanceLabel(baseline.provenance)}</td>
              <td className="cell-text">{baseline.provenance?.instruction ?? "—"}</td>
              <td>{fmtDate(baseline.created_at)}</td>
              <td><button type="button" className="ghost-button" disabled={!evaluationText.trim()}
                onClick={() => listen({ baseline_id: baseline.id })}>듣기</button></td>
            </tr>
          ))}</tbody>
        </table>
        <h3>Baseline 추가 — 이미 있는 Fish 모델로</h3>
        <form className="control-row" onSubmit={(event) => {
          event.preventDefault();
          act(() => runCatalog.addVoiceBaseline(voiceId, reference.trim(), title.trim() || null), "Baseline 버전을 추가했습니다.");
          setReference(""); setTitle("");
        }}>
          <input value={reference} onChange={(e) => setReference(e.target.value)} placeholder="Fish reference ID" />
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="이름 (선택)" />
          <button className="ghost-button" disabled={!reference.trim()}>추가</button>
        </form>
        <h3>Baseline 추가 — 목소리 디자인으로</h3>
        {designing ? (
          <VoiceDesign voice={voice} onDone={() => {
            setDesigning(false);
            act(async () => {}, "디자인한 후보를 클론해 새 baseline 으로 등록했습니다.");
          }} />
        ) : (
          <button type="button" className="ghost-button" onClick={() => setDesigning(true)}>디자인 열기</button>
        )}
      </section>

      {/* 되돌릴 수 없는 조작은 맨 아래 위험 영역에 둔다. active 면 중지만 보이고, 삭제는 중지 뒤에야 나온다 —
          발행본은 두 단계, 발행된 적 없는 Voice 는 바로. 확인 줄은 발행 이력에 따라 문장이 다르다. */}
      <div className="danger-zone">
        {voice.publication_status === "active" ? (
          <>
            <button type="button" className="ghost-button" onClick={() => act(
              () => runCatalog.retireVoice(voiceId),
              "서비스에서 내렸습니다. 다시 올리려면 초안을 다시 저장한 뒤 Publish 합니다(제품 API 에서 새 버전).",
            )}>서비스 중지</button>
            <span className="assist">이 Voice 를 쓰는 캐릭터가 있으면 거절됩니다(api-svc 확인). 삭제하려면 먼저 중지하세요.</span>
          </>
        ) : confirmDelete ? (
          <>
            <span className="error-note">
              {everPublished
                ? "제품 발행본·버전 이력, 이 원장, 제작 S3 를 완전히 지웁니다. 되돌릴 수 없습니다. 이 목소리로 발행된 오프닝은 더 이상 조회되지 않습니다."
                : "제품에 발행된 적 없습니다. 이 원장과 제작 S3 만 지웁니다."}
              {" "}진행 중인 목소리 디자인 세션도 함께 사라집니다. 쓰는 캐릭터가 있으면 거절됩니다.
            </span>
            <label className="assist">
              <input type="checkbox" checked={purgeRemote} onChange={(e) => setPurgeRemote(e.target.checked)} />
              {" "}Fish 원격 모델 {fishCount}개도 삭제 — 다른 Voice 가 쓰는 것은 남깁니다 (복구 불가, 다시 만들려면 클론 과금)
            </label>
            <button type="button" className="primary-button small" disabled={deleting} onClick={async () => {
              setDeleting(true);
              try {
                await remove(async () => deleteSummary(await runCatalog.deleteVoice(voiceId, { purgeRemote })));
              } finally { setDeleting(false); }
            }}>삭제한다</button>
            <button type="button" className="ghost-button" disabled={deleting} onClick={() => setConfirmDelete(false)}>그만두기</button>
          </>
        ) : (
          <button type="button" className="ghost-button" onClick={() => setConfirmDelete(true)}>Voice 삭제…</button>
        )}
      </div>
    </>
  );
}

// ── 감정 정의 ─────────────────────────────────────────────────────────────────

export function VoiceEmotions({ voice, voiceId, act }) {
  const [editing, setEditing] = useState(null); // 감정 정의 편집 폼 상태

  function startEdit(emotion) {
    setEditing({
      emotion: emotion.emotion, display_name: emotion.display_name, voice_description: emotion.voice_description,
      labels: csv(emotion.labels), best_for: csv(emotion.best_for), avoid_for: csv(emotion.avoid_for),
      default_cues: csv(emotion.default_cues), speed: emotion.prosody?.speed ?? "",
    });
  }
  async function save(event) {
    event.preventDefault();
    const form = editing;
    const speed = form.speed === "" ? null : Number(form.speed);
    await act(() => runCatalog.upsertVoiceEmotion(voiceId, form.emotion, {
      display_name: form.display_name, voice_description: form.voice_description,
      labels: parseCsv(form.labels), best_for: parseCsv(form.best_for), avoid_for: parseCsv(form.avoid_for),
      default_cues: parseCsv(form.default_cues), prosody: speed === null ? null : { speed },
    }), `${form.emotion} 정의를 저장했습니다.`);
    setEditing(null);
  }
  const field = (key, placeholder) => (
    <label className="field"><span className="field-label">{placeholder}</span>
      <input value={editing[key]} onChange={(e) => setEditing({ ...editing, [key]: e.target.value })} /></label>
  );

  return (
    <section className="page-section">
      <h2>감정 정의</h2>
      <p className="assist">분류기가 라우팅 근거로 읽는 필드입니다. 설명·라벨·적합·부적합·기본 cue 가 비어 있으면 Publish 가 거절됩니다.</p>
      <table className="table"><thead><tr><th>감정</th><th>표시 이름</th><th>설명</th><th>라벨</th><th>적합</th><th>부적합</th><th>기본 cue</th><th>속도</th><th /></tr></thead>
        <tbody>{voice.emotions.map((emotion) => <tr key={emotion.id} className={editing?.emotion === emotion.emotion ? "row-serving" : ""}>
          <td>{emotion.emotion}</td><td>{emotion.display_name}</td><td>{emotion.voice_description}</td>
          <td>{csv(emotion.labels)}</td><td>{csv(emotion.best_for)}</td><td>{csv(emotion.avoid_for)}</td><td>{csv(emotion.default_cues)}</td>
          <td>{emotion.prosody?.speed ?? "—"}</td>
          <td><button type="button" className="ghost-button" onClick={() => startEdit(emotion)}>편집</button></td>
        </tr>)}</tbody>
      </table>
      {!voice.emotions.length && <p className="assist">감정 정의가 없습니다. 생성 잡이 후보를 등록하면 감정 이름만으로 생기고, 나머지는 여기서 채웁니다.</p>}
      {editing && (
        <form className="edit-panel" onSubmit={save}>
          <h3>{editing.emotion} 편집</h3>
          <div className="form-grid">
            {field("display_name", "표시 이름")}
            {field("voice_description", "설명 (분류 근거)")}
            {field("labels", "라벨 (쉼표)")}
            {field("best_for", "적합 (쉼표)")}
            {field("avoid_for", "부적합 (쉼표)")}
            {field("default_cues", "기본 cue (쉼표)")}
            {field("speed", "속도 0.5~2 (비우면 없음)")}
          </div>
          <div className="control-row">
            <button className="primary-button small">저장</button>
            <button type="button" className="ghost-button" onClick={() => setEditing(null)}>취소</button>
          </div>
        </form>
      )}
    </section>
  );
}

// ── 후보 검수 ─────────────────────────────────────────────────────────────────

export function VoiceCandidates({
  voice, act, listen, evaluationText, setEvaluationText,
  baselineId, setBaselineId, selectedModels, setSelectedModels, onOpenJob, onPublish,
}) {
  const [rejecting, setRejecting] = useState(null); // { modelId, reason }
  const models = useMemo(() => voice.emotion_models.filter((model) => model.baseline_id === baselineId), [voice, baselineId]);

  function toggle(model) {
    setSelectedModels((current) => current.includes(model.id)
      ? current.filter((id) => id !== model.id)
      : [...current.filter((id) => models.find((entry) => entry.id === id)?.voice_emotion_id !== model.voice_emotion_id), model.id]);
  }

  return (
    <section className="page-section">
      <h2>후보 검수</h2>
      <div className="scope-bar">
        <label className="field inline">
          <span className="field-label">Baseline</span>
          <select value={baselineId} onChange={(e) => { setBaselineId(e.target.value); setSelectedModels([]); }}>
            {voice.baselines.map((baseline) => <option key={baseline.id} value={baseline.id}>{baselineLabel(baseline)}</option>)}
          </select>
        </label>
        <EvaluationSentence evaluationText={evaluationText} setEvaluationText={setEvaluationText} />
      </div>
      <p className="assist">
        승인·활성인 후보를 감정마다 하나씩 골라 초안에 담습니다(baseline 을 바꾸면 선택이 비워집니다). 듣기는 Fish 1회 과금입니다.
        {" "}선택 {selectedModels.length}개 — <button type="button" className="link-button" onClick={onPublish}>발행으로</button>
      </p>
      <table className="table"><thead><tr><th>선택</th><th>감정</th><th>버전/후보</th><th>검토</th><th>활성</th><th>출처</th><th>Reference</th><th /></tr></thead>
        <tbody>{models.map((model) => <tr key={model.id}>
          <td><input type="checkbox" checked={selectedModels.includes(model.id)} disabled={model.review_status !== "approved" || !model.active} onChange={() => toggle(model)} /></td>
          <td>{model.emotion}</td><td>v{model.version}{model.candidate_index != null ? ` / #${model.candidate_index}` : ""}</td>
          <td>{model.review_status}{model.rejection_reason ? ` — ${model.rejection_reason}` : ""}</td>
          <td><button type="button" className="ghost-button" onClick={() => act(
            () => runCatalog.updateEmotionModel(model.id, { active: !model.active, reason: model.active ? "화면에서 비활성" : null }),
            model.active ? "후보를 비활성으로 표시했습니다." : "후보를 다시 활성으로 표시했습니다.",
          )}>{model.active ? "활성" : "비활성"}</button></td>
          <td>{model.generation_job_id
            ? <button type="button" className="link-button" onClick={() => onOpenJob(model.generation_job_id)}>잡 보기</button>
            : model.provenance?.source === "base_only" ? "base 그대로" : "—"}</td>
          <td><code>{model.provider_reference_id}</code></td>
          <td className="model-actions">
            <button type="button" className="ghost-button" disabled={!evaluationText.trim() || model.retired_at} onClick={() => listen({ emotion_model_id: model.id })}>듣기</button>
            {model.review_status !== "approved" && <button type="button" className="ghost-button" onClick={() => act(
              () => runCatalog.reviewEmotionModel(model.id, "approved"), "후보를 승인했습니다.",
            )}>승인</button>}
            {model.review_status !== "rejected" && (rejecting?.modelId === model.id
              ? <>
                <input value={rejecting.reason} onChange={(e) => setRejecting({ modelId: model.id, reason: e.target.value })} placeholder="반려 사유" />
                <button type="button" className="ghost-button" disabled={!rejecting.reason.trim()} onClick={() => { const reason = rejecting.reason.trim(); setRejecting(null); act(() => runCatalog.reviewEmotionModel(model.id, "rejected", reason), "후보를 반려했습니다."); }}>확정</button>
                <button type="button" className="ghost-button" onClick={() => setRejecting(null)}>취소</button>
              </>
              : <button type="button" className="ghost-button" onClick={() => setRejecting({ modelId: model.id, reason: "" })}>반려</button>)}
          </td>
        </tr>)}</tbody>
      </table>
      {!models.length && <p className="assist">이 Baseline 에서 생성된 후보가 없습니다. "생성 잡" 에서 이 baseline 으로 잡을 넣으면 러너가 등록합니다.</p>}
    </section>
  );
}

// ── 발행 ─────────────────────────────────────────────────────────────────────

export function VoicePublish({ voice, voiceId, act, pending, baselineId, selectedModels, onPick }) {
  const draft = voice.draft ?? null;
  const persistedModels = draft?.emotions?.map((entry) => entry.emotion_model_id) ?? [];
  const selectionDirty = Boolean(draft) && (baselineId !== draft.baseline_id || !sameSet(selectedModels, persistedModels));
  const baseline = voice.baselines.find((entry) => entry.id === baselineId);
  const picked = voice.emotion_models.filter((model) => selectedModels.includes(model.id));

  return (
    <>
      {pending && (
        <p className="error-note">
          발행이 제품 API 에서 확인되지 않았습니다({fmtDate(pending.requested_at)}, 시도 {pending.attempts}회{pending.last_error ? ` — ${pending.last_error}` : ""}).
          {" "}<button type="button" className="ghost-button" onClick={() => act(() => runCatalog.retryPublication(voiceId, pending.id), "발행을 재시도했습니다.")}>재시도</button>
        </p>
      )}
      <section className="page-section">
        <h2>초안</h2>
        <dl className="metrics run-facts">
          <div><dt>Baseline</dt><dd>{baselineLabel(baseline)}</dd></div>
          <div><dt>저장된 초안</dt><dd>{draft ? `rev ${draft.revision}` : "없음"}</dd></div>
          <div><dt>담은 후보</dt><dd>{picked.length}</dd></div>
        </dl>
        {picked.length > 0 ? (
          <table className="table"><thead><tr><th>감정</th><th>후보</th><th>Reference</th></tr></thead>
            <tbody>{picked.map((model) => <tr key={model.id}>
              <td>{model.emotion}</td><td>v{model.version}{model.candidate_index != null ? ` / #${model.candidate_index}` : ""}</td>
              <td><code>{model.provider_reference_id}</code></td>
            </tr>)}</tbody>
          </table>
        ) : (
          <p className="assist">담은 후보가 없습니다. <button type="button" className="link-button" onClick={onPick}>후보 검수</button>에서 고르세요.</p>
        )}
        <div className="control-row">
          <button type="button" className="ghost-button" disabled={!baselineId || Boolean(pending)} onClick={() => act(
            () => runCatalog.saveVoiceDraft(voiceId, { baselineId, emotionModelIds: selectedModels, expectedRevision: draft?.revision ?? null }),
            "초안을 저장했습니다.",
          )}>초안 저장</button>
          <button type="button" className="primary-button small" disabled={!draft || !selectedModels.length || Boolean(pending) || selectionDirty} onClick={() => act(
            () => runCatalog.publishVoice(voiceId, draft.revision), "새 Voice 버전을 발행했습니다.",
          )}>Publish</button>
          <span className={selectionDirty ? "error-note" : "assist"}>
            {selectionDirty
              ? "현재 선택이 저장된 초안과 다릅니다. 먼저 초안 저장 후 Publish 하세요."
              : "Publish 는 발행본을 제품 API 로 넘깁니다. 버전 번호는 제품 API 가 매기고 발행본은 불변입니다."}
          </span>
        </div>
      </section>

      <section className="page-section">
        <h2>발행 이력</h2>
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
    </>
  );
}
