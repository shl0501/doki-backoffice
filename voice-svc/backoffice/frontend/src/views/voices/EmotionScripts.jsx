// 감정 대본 — 생성 파이프라인 Stage 3 가 읽는 언어별 대본 줄. 한 표(emotion_script_lines)에
// 감정 줄(축마다, 태그 내장 가능)과 검증 줄(감정 공통, 최종 게이트용)이 있고 언어마다 독립이다.
// 줄은 적힌 그대로 TTS 에 간다 — cue 태그는 텍스트 맨 앞에 미리 붙이고, 파이프라인은 아무것도 덧붙이지 않는다.
// 태그 없는 줄은 cue 없이 간다. 하한은 전부 5초(42자).
// 규칙은 서버가 갖는다 — 거절은 서버 문장을 그대로 띄우고, 경고(경고선 아래 길이·근접 중복)는 저장 뒤 줄 옆에 보인다.
// 도는 런은 축 시작 때 풀을 스냅샷하므로 여기서 고쳐도 바뀌지 않는다. 설계: docs/BACKOFFICE-UI.md §5
import { useCallback, useEffect, useMemo, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import PageHeader from "../../components/PageHeader.jsx";
import { VOICE_LANGUAGES, languageLabel } from "./labels.js";

const LANGUAGE_TAG = /^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$/;
const VALIDATION = { id: "__validation", label_ko: "검증 대본" };
const DESIGN = { id: "__design", label_ko: "디자인 참조 대본 프리셋" };
const KIND_OF = { [VALIDATION.id]: "validation", [DESIGN.id]: "design" };

export default function EmotionScripts({ language: initial, go }) {
  const [catalog, setCatalog] = useState(null);
  const [language, setLanguage] = useState(initial ?? "ko");
  const [newLanguage, setNewLanguage] = useState("");
  const [lines, setLines] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [warnings, setWarnings] = useState({}); // line id → [{rule, detail}]

  const reloadCatalog = useCallback(async () => {
    try { setCatalog(await runCatalog.getEmotionScriptCatalog()); } catch (err) { setError(err.message); }
  }, []);
  const reload = useCallback(async () => {
    try {
      const { lines: list } = await runCatalog.listEmotionScripts(language);
      setLines(list);
      setError(null);
    } catch (err) { setError(err.message); }
  }, [language]);
  useEffect(() => { reloadCatalog(); }, [reloadCatalog]);
  useEffect(() => { setLines(null); reload(); }, [reload]);

  // 언어 셀렉트: 줄이 있는 언어 + VOICE_LANGUAGES. 새 언어는 태그를 직접 적어 연다.
  const languages = useMemo(() => {
    const known = new Set(VOICE_LANGUAGES.map(([tag]) => tag));
    for (const row of catalog?.languages ?? []) known.add(row.language);
    known.add(language);
    return [...known].sort();
  }, [catalog, language]);

  async function run(work, done) {
    try {
      const result = await work();
      setError(null);
      setNotice(done);
      await Promise.all([reload(), reloadCatalog()]);
      return result;
    } catch (err) { setError(err.message); return null; }
  }
  function remember(result) {
    if (result?.line) setWarnings((prev) => ({ ...prev, [result.line.id]: result.warnings ?? [] }));
  }

  function openLanguage(event) {
    event.preventDefault();
    const tag = newLanguage.trim();
    if (!LANGUAGE_TAG.test(tag)) { setError(`언어 태그 형식이 아닙니다: ${tag} (ko·en·ja 처럼)`); return; }
    setNewLanguage("");
    setLanguage(tag);
    go({ tab: "voices", scripts: true, language: tag });
  }

  const sections = catalog ? [DESIGN, VALIDATION, ...catalog.emotions] : [];
  const byEmotion = useMemo(() => {
    const groups = {};
    for (const line of lines ?? []) {
      const key = line.kind === "validation" ? VALIDATION.id : line.kind === "design" ? DESIGN.id : line.emotion;
      (groups[key] ??= []).push(line);
    }
    return groups;
  }, [lines]);
  const rules = catalog?.rules;

  return (
    <main className="catalog">
      <PageHeader
        crumbs={[{ label: "Voice", onClick: () => go({ tab: "voices" }) }, { label: "감정 대본" }]}
        title="감정 대본"
        actions={
          <label className="field">
            <span className="field-label">언어</span>
            <select value={language} onChange={(e) => { setLanguage(e.target.value); go({ tab: "voices", scripts: true, language: e.target.value }); }}>
              {languages.map((tag) => <option key={tag} value={tag}>{languageLabel(tag)}</option>)}
            </select>
          </label>
        }
      />
      <p className="assist">
        생성 잡은 Voice 의 언어로 여기 줄을 읽습니다. 감정마다 줄이 하나도 없거나 검증 줄이 없으면 그 언어의 잡은 시작 전에 거절됩니다.
        {rules && ` 줄은 적힌 그대로 TTS 에 갑니다 — 감정 cue 는 텍스트 맨 앞에 [sobbing] 처럼 직접 붙이세요(태그 없는 줄은 cue 없이 갑니다). 태그를 뺀 글자수 ${rules.min_chars_by_language?.[language.split("-")[0]] ?? rules.min_chars}자(약 ${rules.min_clip_seconds}초) 이상. 검증 줄은 앞 ${rules.gate_lines}줄이 최종 게이트에 쓰입니다.`}
      </p>
      <form className="control-row" onSubmit={openLanguage}>
        <input value={newLanguage} onChange={(e) => setNewLanguage(e.target.value)} placeholder="새 언어 태그 (예: en)" />
        <button className="ghost-button" disabled={!newLanguage.trim()}>이 언어 열기</button>
      </form>
      {error && <p className="error-note">{error}</p>}
      {notice && <p className="assist">{notice}</p>}
      {!catalog || !lines ? <p className="assist">불러오는 중…</p> : sections.map((section) => (
        <ScriptSection key={section.id} section={section} language={language}
          lines={byEmotion[section.id] ?? []} warnings={warnings} cues={catalog.cues} rules={rules}
          onCreate={(text, position) => run(() => runCatalog.createEmotionScript({
            language, kind: KIND_OF[section.id] ?? "emotion",
            emotion: KIND_OF[section.id] ? undefined : section.id, text, position,
          }), "줄을 추가했습니다.").then(remember)}
          onUpdate={(id, patch, done) => run(() => runCatalog.updateEmotionScript(id, patch), done).then(remember)}
          onDelete={(id) => run(() => runCatalog.deleteEmotionScript(id), "줄을 지웠습니다.")}
        />
      ))}
    </main>
  );
}

function ScriptSection({ section, language, lines, warnings, cues, rules, onCreate, onUpdate, onDelete }) {
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState(null); // { id, text, position }
  const [deleting, setDeleting] = useState(null); // line id
  const isValidation = section.id === "__validation";
  const isDesign = section.id === "__design";
  const isPlain = isValidation || isDesign;
  const enabled = lines.filter((line) => line.enabled).length;
  const empty = enabled === 0;
  const few = isValidation && rules && enabled < rules.gate_lines;
  const emptyWarning = isDesign
    ? `${languageLabel(language)} 에 디자인 프리셋이 없습니다 — 목소리 디자인 화면에서 문장을 직접 적어야 합니다.`
    : `${languageLabel(language)} 에 ${section.label_ko} 줄이 없습니다 — 이 언어의 생성 잡은 시작 전에 거절됩니다.`;

  async function add(event) {
    event.preventDefault();
    const nextPosition = lines.length ? Math.max(...lines.map((line) => line.position)) + 1 : 0;
    const result = await onCreate(draft.trim(), nextPosition);
    if (result) setDraft("");
  }
  async function saveEdit(event) {
    event.preventDefault();
    const result = await onUpdate(editing.id, { text: editing.text.trim(), position: Number(editing.position) }, "줄을 고쳤습니다.");
    if (result) setEditing(null);
  }

  return (
    <section className="page-section">
      <h2>
        {section.label_ko}{isPlain ? "" : ` (${section.id})`}
        <span className="assist"> · 켜진 줄 {enabled} / {lines.length}</span>
      </h2>
      {isValidation && <p className="assist">감정 공통. 평문만 됩니다(게이트가 cue 를 붙입니다). 감정 줄과 같은 문장은 거절됩니다.</p>}
      {isDesign && <p className="assist">목소리 디자인에서 후보가 읽을 문장. 평문 150자 이하. 화면이 언어를 고르면 켜진 첫 줄을 채우고, 거기서 고쳐 쓸 수 있습니다.</p>}
      {empty && <p className="warn-note">{emptyWarning}</p>}
      {!empty && few && <p className="warn-note">검증 줄이 {enabled}줄뿐입니다 — 최종 게이트는 앞 {rules.gate_lines}줄을 읽습니다.</p>}
      {lines.length > 0 && (
        <table className="table">
          <thead><tr><th>순서</th><th>줄</th><th>cue</th><th>켜짐</th><th /></tr></thead>
          <tbody>{lines.map((line) => (
            <tr key={line.id} className={editing?.id === line.id ? "row-serving" : ""}>
              <td>{line.position}</td>
              <td>
                {renderLine(line.text)}
                {(warnings[line.id] ?? []).map((warning, index) => (
                  <div key={index} className="warn-note">{warning.rule}: {warning.detail}</div>
                ))}
              </td>
              <td>{line.tagged ? "태그 있음" : "태그 없음"}</td>
              <td>
                <input type="checkbox" checked={line.enabled} aria-label="켜짐"
                  onChange={(e) => onUpdate(line.id, { enabled: e.target.checked }, e.target.checked ? "줄을 켰습니다." : "줄을 껐습니다.")} />
              </td>
              <td className="control-row">
                <button type="button" className="ghost-button" onClick={() => setEditing({ id: line.id, text: line.text, position: line.position })}>편집</button>
                {deleting === line.id
                  ? <span className="confirm-box">
                      지울까요? <button type="button" className="ghost-button attention" onClick={() => { setDeleting(null); onDelete(line.id); }}>지우기</button>
                      <button type="button" className="ghost-button" onClick={() => setDeleting(null)}>취소</button>
                    </span>
                  : <button type="button" className="ghost-button" onClick={() => setDeleting(line.id)}>삭제</button>}
              </td>
            </tr>
          ))}</tbody>
        </table>
      )}
      {editing && (
        <form className="edit-panel" onSubmit={saveEdit}>
          <h3>줄 편집</h3>
          <div className="form-grid">
            <label className="field"><span className="field-label">줄</span>
              <input value={editing.text} onChange={(e) => setEditing({ ...editing, text: e.target.value })} /></label>
            <label className="field"><span className="field-label">순서</span>
              <input type="number" min="0" value={editing.position} onChange={(e) => setEditing({ ...editing, position: e.target.value })} /></label>
          </div>
          <div className="control-row">
            <button className="primary-button small" disabled={!editing.text.trim()}>저장</button>
            <button type="button" className="ghost-button" onClick={() => setEditing(null)}>취소</button>
          </div>
        </form>
      )}
      <form className="control-row" onSubmit={add}>
        <input value={draft} onChange={(e) => setDraft(e.target.value)}
          placeholder={isPlain ? (isDesign ? "디자인 참조 문장 (평문, 150자 이하)" : "검증 줄 (평문)") : "새 줄 — 예: [sobbing]오빠, 안돼!! … (태그는 맨 앞에)"} />
        <button className="primary-button small" disabled={!draft.trim()}>추가</button>
      </form>
      {!isPlain && <p className="assist">쓸 수 있는 태그: {cues.join(", ")}</p>}
    </section>
  );
}

/** 선행 태그는 따로 보이게. */
function renderLine(text) {
  const match = /^((?:\s*\[[^\]]*\])+)(.*)$/s.exec(text);
  if (!match) return text;
  return <><span className="cell-cues">{match[1].trim()}</span> {match[2].trim()}</>;
}
