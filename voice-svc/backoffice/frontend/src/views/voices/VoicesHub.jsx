// Voice — 제작의 중심. 목록 → (새 Voice | Voice 상세[개요·감정 정의·생성 잡·후보 검수·발행]).
// 백오피스 API 의 Voice 제작 원장만 부른다. 제품 API 에는 publish 로 넘긴 발행본만 있다.
// 상태는 앱의 view 객체 하나(`{tab:"voices", voiceId?, section?, jobId?, create?, scripts?, language?, note?}`)가 든다.
// `note` 는 상세에서 목록으로 돌아올 때 들고 오는 한 줄(삭제 결과) — 상세는 이미 사라진 Voice 라 띄울 곳이 없다.
// 규칙은 서버가 갖는다 — 막히는 요청은 서버가 돌려준 문장을 그대로 띄운다. 설계: docs/BACKOFFICE-UI.md §5
import { useCallback, useEffect, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import PageHeader, { SectionTabs } from "../../components/PageHeader.jsx";
import VoiceDesign from "./VoiceDesign.jsx";
import VoiceDetail from "./VoiceDetail.jsx";
import EmotionScripts from "./EmotionScripts.jsx";
import { publicationLabel, VOICE_LANGUAGES, languageLabel } from "./labels.js";

export default function VoicesHub({ view, go }) {
  if (view.voiceId) {
    return <VoiceDetail key={view.voiceId} voiceId={view.voiceId} section={view.section ?? "overview"}
      jobId={view.jobId ?? null} go={go} />;
  }
  if (view.create) return <VoiceCreate go={go} />;
  if (view.scripts) return <EmotionScripts key={view.language ?? "ko"} language={view.language ?? "ko"} go={go} />;
  return <VoiceList go={go} note={view.note ?? null} />;
}

function VoiceList({ go, note }) {
  const [voices, setVoices] = useState(null);
  const [awaiting, setAwaiting] = useState({}); // voice_id → 사람 대기 잡 수
  const [error, setError] = useState(null);

  const reload = useCallback(async () => {
    try {
      const [{ voices: list }, { jobs }] = await Promise.all([
        runCatalog.listVoices(), runCatalog.listGenerationJobs(100),
      ]);
      const counts = {};
      for (const job of jobs) {
        if (job.status === "awaiting_user" && job.voice_id) counts[job.voice_id] = (counts[job.voice_id] ?? 0) + 1;
      }
      setVoices(list);
      setAwaiting(counts);
      setError(null);
    } catch (err) { setError(err.message); }
  }, []);
  useEffect(() => { reload(); }, [reload]);

  const open = (voiceId, section = "overview") => go({ tab: "voices", voiceId, section });

  return (
    <main className="catalog">
      <PageHeader
        title={`Voice${voices ? ` (${voices.length})` : ""}`}
        actions={<>
          <button type="button" className="ghost-button" onClick={() => go({ tab: "voices", scripts: true, language: "ko" })}>감정 대본</button>
          <button type="button" className="primary-button small" onClick={() => go({ tab: "voices", create: true })}>새 Voice</button>
        </>}
      />
      {error && <p className="error-note">{error}</p>}
      {note && <p className="assist">{note}</p>}
      {!voices ? <p className="assist">불러오는 중…</p> : (
        <>
          <table className="table">
            <thead><tr><th>이름</th><th>언어</th><th>발행 상태</th><th>현재 버전</th><th>초안</th><th>Baseline</th><th>후보</th><th>사람 차례</th></tr></thead>
            <tbody>{voices.map((voice) => (
              <tr key={voice.id} className="row-link" onClick={() => open(voice.id)}>
                <td>{voice.name}</td>
                <td>{languageLabel(voice.language)}</td>
                <td>{publicationLabel[voice.publication_status] ?? voice.publication_status}{voice.pending_publication_id ? " · 발행 전송 대기" : ""}</td>
                <td>{voice.published_version ? `v${voice.published_version}` : "—"}</td>
                <td>{voice.draft_revision ? `rev ${voice.draft_revision}` : "—"}</td>
                <td>{voice.baseline_count}</td>
                <td>{voice.model_count}</td>
                <td>
                  {awaiting[voice.id]
                    // 목록이 통로다 — 기다리는 잡으로 바로 간다.
                    ? <button type="button" className="ghost-button attention"
                        onClick={(event) => { event.stopPropagation(); open(voice.id, "jobs"); }}>
                        잡 {awaiting[voice.id]}개 대기
                      </button>
                    : "—"}
                </td>
              </tr>
            ))}</tbody>
          </table>
          {!voices.length && <p className="assist">Voice 가 없습니다. "새 Voice" 로 시작하세요.</p>}
        </>
      )}
    </main>
  );
}

const CREATE_WAYS = [
  { key: "design", label: "목소리 디자인으로" },
  { key: "fish", label: "이미 있는 Fish 모델로" },
];

function VoiceCreate({ go }) {
  const [way, setWay] = useState("design");
  const [name, setName] = useState("");
  const [language, setLanguage] = useState("ko");
  const [referenceId, setReferenceId] = useState("");
  const [title, setTitle] = useState("");
  const [error, setError] = useState(null);

  async function create(event) {
    event.preventDefault();
    try {
      const made = await runCatalog.createVoice({
        name: name.trim(), language, providerReferenceId: referenceId.trim(), title: title.trim() || null,
      });
      go({ tab: "voices", voiceId: made.voice.id, section: "overview" });
    } catch (err) { setError(err.message); }
  }

  return (
    <main className="catalog">
      <PageHeader crumbs={[{ label: "Voice", onClick: () => go({ tab: "voices" }) }, { label: "새 Voice" }]} title="새 Voice" />
      <SectionTabs tabs={CREATE_WAYS} current={way} onSelect={setWay} />
      {error && <p className="error-note">{error}</p>}
      {way === "design" && (
        <section className="page-section">
          <h2>목소리 디자인으로</h2>
          <p className="assist">
            원하는 목소리를 글로 적으면 Fish 가 후보를 만듭니다. 들어 보고 하나를 고르면 그 후보를 클론해 새 Voice 의
            baseline v1 으로 등록합니다. 그다음 "생성 잡" 으로 감정 모델을 만듭니다.
          </p>
          <VoiceDesign onDone={(result) => go({ tab: "voices", voiceId: result.voice_id, section: "overview" })} />
        </section>
      )}
      {way === "fish" && <section className="page-section">
        <h2>이미 있는 Fish 모델로</h2>
        <p className="assist">Fish 에서 만든(또는 클론한) 모델의 reference ID 를 baseline v1 으로 등록합니다. UUID 는 이 원장이 발급하고, 제품 API 에는 Publish 때 처음 행이 생깁니다.</p>
        <form className="form-grid" onSubmit={create}>
          <label className="field"><span className="field-label">이름 (외부 공개)</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="예: 1-ai" /></label>
          <label className="field"><span className="field-label">언어 (이 Voice 가 읽는 대본 언어, 생성 뒤 못 바꿈)</span>
            <select value={language} onChange={(e) => setLanguage(e.target.value)}>
              {VOICE_LANGUAGES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select></label>
          <label className="field"><span className="field-label">Fish reference ID</span>
            <input value={referenceId} onChange={(e) => setReferenceId(e.target.value)} placeholder="32자 모델 ID" /></label>
          <label className="field"><span className="field-label">baseline 이름 (선택)</span>
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="baseline 메모" /></label>
          <div><button className="primary-button small" disabled={!name.trim() || !referenceId.trim()}>Baseline v1 로 등록</button></div>
        </form>
      </section>}
    </main>
  );
}
