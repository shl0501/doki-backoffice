// 목소리 디자인 — 지시문으로 Fish voice-design 후보를 만들고, 들어 보고, 고른 후보를 클론해 baseline 으로 등록한다.
// 새 Voice(voice 가 null)와 기존 Voice 의 새 baseline 둘 다 이 화면 하나로 한다.
// 세션은 서버에 남는다 — 창을 닫아도 "열린 세션" 에서 이어서 듣고 고른다. 과금은 버튼 라벨에 적는다.
// 설계: docs/BACKOFFICE-UI.md §5, 계약: backoffice/backend/docs/contract/v1.md §목소리 디자인
import { useCallback, useEffect, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import { fmtDate } from "../../lib/format.js";
import { VOICE_LANGUAGES } from "./labels.js";

const ROUNDS_CAP = 3;
const LANGUAGES = [["ko", "한국어"], ["ja", "일본어"], ["en", "영어"], ["zh", "중국어"], ["hi", "힌디어"]];

export default function VoiceDesign({ voice = null, onDone }) {
  const [sessions, setSessions] = useState([]);
  const [design, setDesign] = useState(null);
  const [form, setForm] = useState({ instruction: "", language: "ko", reference_text: "", n: 4 });
  const [name, setName] = useState("");
  // 새 Voice 가 읽는 대본 언어 — 세션을 열면 디자인 언어로 채우고, 등록 때 늘 보낸다(안 보내면 ko 로 만들어지던 사고).
  const [voiceLanguage, setVoiceLanguage] = useState("ko");
  const [baselineName, setBaselineName] = useState("");
  const [busy, setBusy] = useState(null); // 진행 중인 일의 문장
  const [error, setError] = useState(null);
  const [confirm, setConfirm] = useState(null); // { round, index }
  const [presets, setPresets] = useState([]); // 언어별 디자인 참조 대본 프리셋(감정 대본 화면에서 관리)

  const loadSessions = useCallback(async () => {
    try {
      const { designs } = await runCatalog.listVoiceDesigns({ voiceId: voice?.id ?? null, status: "open" });
      // 새 Voice 용 화면에는 Voice 없는 세션만, 기존 Voice 화면에는 그 Voice 의 세션만.
      setSessions(voice ? designs : designs.filter((entry) => !entry.voice_id));
    } catch (err) { setError(err.message); }
  }, [voice]);
  useEffect(() => { loadSessions(); }, [loadSessions]);
  useEffect(() => {
    if (!design || voice) return;
    setVoiceLanguage(VOICE_LANGUAGES.some(([key]) => key === design.language) ? design.language : "ko");
  }, [design?.id, design?.language, voice]);

  // 언어를 고르면 그 언어의 프리셋을 불러 첫 줄을 채운다. 사람이 고친 문장은 덮지 않는다.
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const { lines } = await runCatalog.listEmotionScripts(form.language);
        const found = lines.filter((line) => line.kind === "design" && line.enabled).map((line) => line.text);
        if (!alive) return;
        setPresets(found);
        setForm((prev) => (prev.reference_text.trim() && !presets.includes(prev.reference_text)
          ? prev : { ...prev, reference_text: found[0] ?? "" }));
      } catch { if (alive) setPresets([]); }
    })();
    return () => { alive = false; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form.language]);

  async function run(label, work) {
    setBusy(label); setError(null);
    try { return await work(); }
    catch (err) { setError(err.message); return null; }
    finally { setBusy(null); }
  }

  async function start(event) {
    event.preventDefault();
    const result = await run("후보를 만드는 중입니다 — 몇십 초에서 몇 분 걸립니다.", () => runCatalog.startVoiceDesign({
      instruction: form.instruction.trim(), language: form.language, n: Number(form.n),
      ...(form.reference_text.trim() ? { reference_text: form.reference_text.trim() } : {}),
      ...(voice ? { voice_id: voice.id } : {}),
    }));
    if (result) { setDesign(result.design); loadSessions(); }
  }

  async function addRound() {
    const result = await run("한 라운드 더 만드는 중입니다.", () => runCatalog.addVoiceDesignRound(design.id));
    if (result) setDesign(result.design);
  }

  async function clone(round, index) {
    const result = await run("고른 후보를 클론해 등록하는 중입니다.", () => runCatalog.cloneVoiceDesign(design.id, {
      round, index, ...(voice ? {} : { voice: { name: name.trim(), language: voiceLanguage } }),
      ...(baselineName.trim() ? { title: baselineName.trim() } : {}),
    }));
    setConfirm(null);
    if (result) { setDesign(result.design); loadSessions(); onDone(result); }
    else {
      // 클론은 됐는데 등록이 막혔을 수 있다(이름 중복 등) — 세션을 다시 읽어 "등록 마무리" 를 띄운다.
      try { setDesign((await runCatalog.getVoiceDesign(design.id)).design); } catch { /* 오류는 이미 표시 */ }
    }
  }

  async function discard() {
    const result = await run("세션을 닫는 중입니다.", () => runCatalog.discardVoiceDesign(design.id));
    if (result) { setDesign(null); loadSessions(); }
  }

  const rounds = design ? [...new Set(design.candidates.map((c) => c.round))].sort((a, b) => a - b) : [];
  const cloned = Boolean(design?.provider_reference_id);
  const needsName = !voice && !name.trim();
  // 새 Voice 는 등록할 때 이름이 있어야 한다 — 이름 칸을 등록 버튼 바로 위에 둔다(멀리 두면 버튼이 왜 꺼졌는지 모른다).
  // baseline 이름은 짧은 구분용이다(비우면 "디자인 r1 #3"). 지시문은 이름이 아니라 출처로 따로 남는다.
  const nameField = (
    <>
      {!voice && (
        <>
          <label className="field">
            <span className="field-label">새 Voice 이름 (외부 공개, 필수)</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="예: 5-ai" maxLength={64} autoFocus />
          </label>
          <label className="field">
            <span className="field-label">Voice 언어 (이 Voice 가 읽는 대본 언어, 생성 뒤 못 바꿈)</span>
            <select value={voiceLanguage} onChange={(e) => setVoiceLanguage(e.target.value)}>
              {VOICE_LANGUAGES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
        </>
      )}
      <label className="field">
        <span className="field-label">baseline 이름 (선택)</span>
        <input value={baselineName} onChange={(e) => setBaselineName(e.target.value)}
          placeholder="비우면 “디자인 r라운드 #번호”" maxLength={80} />
      </label>
    </>
  );

  return (
    <div className="design">
      {error && <p className="error-note">{error}</p>}
      {busy && <p className="assist"><span className="spinner inline" /> {busy}</p>}

      {!design && (
        <>
          <form className="edit-panel" onSubmit={start}>
            <h3>새 디자인</h3>
            <label className="field"><span className="field-label">어떤 목소리인가 (지시문)</span>
              <textarea className="short" rows={3} value={form.instruction} maxLength={1000}
                onChange={(e) => setForm({ ...form, instruction: e.target.value })}
                placeholder="예: 20대 초반 여성, 밝고 다정한 톤, 약간 허스키, 말끝이 부드럽다" />
            </label>
            <div className="form-grid">
              <label className="field"><span className="field-label">언어</span>
                <select value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value })}>
                  {LANGUAGES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              </label>
              <label className="field"><span className="field-label">후보 수</span>
                <select value={form.n} onChange={(e) => setForm({ ...form, n: e.target.value })}>
                  {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n}</option>)}
                </select>
              </label>
              <label className="field"><span className="field-label">후보가 읽을 문장 (프리셋에서 고르거나 고쳐 쓰기)</span>
                {presets.length > 0 && (
                  <select value={presets.includes(form.reference_text) ? form.reference_text : ""}
                    onChange={(e) => setForm({ ...form, reference_text: e.target.value })}>
                    <option value="">직접 입력</option>
                    {presets.map((text, index) => <option key={index} value={text}>{text.length > 60 ? `${text.slice(0, 60)}…` : text}</option>)}
                  </select>
                )}
                <input value={form.reference_text} maxLength={150}
                  onChange={(e) => setForm({ ...form, reference_text: e.target.value })}
                  placeholder={presets.length ? "프리셋을 고르거나 여기서 고쳐 쓰세요" : "비우면 서버 기본값(한국어만) — 프리셋은 Voice › 감정 대본에서 관리"} />
              </label>
            </div>
            <div className="control-row">
              <button className="primary-button small" disabled={!form.instruction.trim() || Boolean(busy)}>
                후보 만들기 (Fish voice-design 1회)
              </button>
              <span className="assist">고른 후보는 클론(Fish 모델 생성 1회)해 baseline 이 됩니다. 세션당 {ROUNDS_CAP}라운드까지.</span>
            </div>
          </form>

          {sessions.length > 0 && (
            <>
              <h3>열린 세션</h3>
              <table className="table">
                <thead><tr><th>지시문</th><th>라운드</th><th>후보</th><th>시작</th><th /></tr></thead>
                <tbody>{sessions.map((entry) => (
                  <tr key={entry.id} className="row-link" onClick={() => setDesign(entry)}>
                    <td className="cell-text">{entry.instruction}</td>
                    <td>{entry.rounds}/{ROUNDS_CAP}</td>
                    <td>{entry.candidates.length}</td>
                    <td>{fmtDate(entry.created_at)}</td>
                    <td>{entry.provider_reference_id ? "등록 마무리 필요" : "이어서"}</td>
                  </tr>
                ))}</tbody>
              </table>
            </>
          )}
        </>
      )}

      {design && (
        <div className="edit-panel">
          <div className="section-head">
            <h3>디자인 세션</h3>
            <span className="badge status-none">{design.status === "open" ? `라운드 ${design.rounds}/${ROUNDS_CAP}` : design.status}</span>
            <button type="button" className="link-button" onClick={() => { setDesign(null); loadSessions(); }}>세션 목록으로</button>
          </div>
          <p className="assist">
            “{design.instruction}” · {design.language} · seed {design.seed}
            {design.reference_text ? ` · 문장 “${design.reference_text}”` : ""}
          </p>

          {cloned && design.status === "open" && (
            <p className="warn-note">
              후보 r{design.selected?.round}·#{design.selected?.index} 를 이미 클론했습니다(Fish 모델 {design.provider_reference_id}).
              등록만 남았습니다 — 다시 클론하지 않습니다.
            </p>
          )}
          {cloned && design.status === "open" && (
            <div className="confirm-box">
              {nameField}
              <div className="control-row">
                <button type="button" className="primary-button small" disabled={Boolean(busy) || needsName}
                  onClick={() => clone(design.selected.round, design.selected.index)}>등록 마무리</button>
                {needsName && <span className="assist">새 Voice 이름을 넣으면 켜집니다.</span>}
              </div>
            </div>
          )}

          {rounds.map((round) => (
            <div key={round}>
              <h4>라운드 {round}</h4>
              <div className="candidate-grid">
                {design.candidates.filter((c) => c.round === round).map((candidate) => {
                  const key = `${candidate.round}-${candidate.index}`;
                  const chosen = design.selected?.round === candidate.round && design.selected?.index === candidate.index;
                  return (
                    <div className={`candidate-card${chosen ? " chosen" : ""}`} key={key}>
                      <strong className="card-title">후보 {candidate.index + 1}{chosen ? " · 선택됨" : ""}</strong>
                      <audio controls preload="none" src={runCatalog.objectUrl(candidate.object_key)} />
                      <p className="assist">{candidate.text ?? "—"}{candidate.duration_ms ? ` · ${(candidate.duration_ms / 1000).toFixed(1)}초` : ""}</p>
                      {design.status === "open" && !cloned && (confirm === key ? (
                        <div className="confirm-box">
                          {nameField}
                          <div className="control-row">
                            <button type="button" className="primary-button small" disabled={Boolean(busy) || needsName}
                              onClick={() => clone(candidate.round, candidate.index)}>클론·등록 (Fish 모델 1회)</button>
                            <button type="button" className="ghost-button" onClick={() => setConfirm(null)}>취소</button>
                          </div>
                          {needsName && <span className="assist">새 Voice 이름을 넣으면 켜집니다.</span>}
                        </div>
                      ) : (
                        <button type="button" className="ghost-button" disabled={Boolean(busy)}
                          onClick={() => setConfirm(key)}>이 후보로 만들기</button>
                      ))}
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
          {design.status === "open" && design.rounds === 0 && (
            <p className="assist">아직 후보가 없습니다(첫 라운드가 실패했을 수 있습니다). 라운드를 다시 돌리세요.</p>
          )}

          {design.status === "open" && !cloned && (
            <div className="control-row">
              <button type="button" className="ghost-button" disabled={Boolean(busy) || design.rounds >= ROUNDS_CAP} onClick={addRound}>
                {design.rounds >= ROUNDS_CAP ? "라운드를 다 썼습니다" : `한 라운드 더 (Fish voice-design 1회 · 남은 ${ROUNDS_CAP - design.rounds}회)`}
              </button>
              <button type="button" className="ghost-button" disabled={Boolean(busy)} onClick={discard}>세션 버리기</button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
