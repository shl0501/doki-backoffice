// 평가 — 런 목록 → 런 상세 → (개요 · 블라인드 · 채점). 블라인드·채점은 런 상세의 하위 영역이라
// 위치 줄로 그 런에 돌아오고, 둘 사이를 탭으로 오간다. 블라인드·채점은 A/B 런에서만 열린다.
// 상태는 앱의 view 객체 하나(`{tab:"eval", runId?, sub?}`)가 든다. 설계: docs/BACKOFFICE-UI.md §2·§3·§6
import { useCallback, useEffect, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import PageHeader, { SectionTabs } from "../../components/PageHeader.jsx";
import { fmtDate } from "../../lib/format.js";
import Blind from "./Blind.jsx";
import Scores from "./Scores.jsx";

// 실시간(Studio) 런은 더 이상 카탈로그에 쌓이지 않는다 — 제작실 세션은 브라우저에만 남는다.
// 옛 realtime 행은 "전체"에서만 보인다.
const FILTERS = [
  { key: "batch_ab", label: "A/B (평가 대상)" },
  { key: null, label: "전체" },
];

const SUBS = [
  { key: "overview", label: "개요" },
  { key: "blind", label: "블라인드 평가" },
  { key: "scores", label: "채점 결과" },
];

export default function Evaluation({ view, go }) {
  if (view.runId) return <RunDetail runId={view.runId} sub={view.sub ?? "overview"} go={go} />;
  return <RunList go={go} />;
}

function RunList({ go }) {
  const [runs, setRuns] = useState(null);
  const [error, setError] = useState(null);
  // 목록 필터의 기본값.
  const [kind, setKind] = useState("batch_ab");

  const reload = useCallback(async () => {
    try {
      setRuns((await runCatalog.listRuns(kind)).runs);
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [kind]);

  useEffect(() => { reload(); }, [reload]);

  const open = (runId, sub = "overview") => go({ tab: "eval", runId, sub });

  return (
    <main className="catalog">
      <PageHeader
        title={`런 기록${runs ? ` (${runs.length})` : ""}`}
        actions={(
          <div className="run-filters">
            {FILTERS.map((filter) => (
              <button key={filter.label} type="button" className="ghost-button"
                aria-pressed={kind === filter.key} onClick={() => setKind(filter.key)}>
                {filter.label}
              </button>
            ))}
          </div>
        )}
      />
      {error && <p className="error-note">{error}</p>}
      {!runs ? <p className="assist">불러오는 중…</p> : (
        <>
          <table className="table">
            <thead><tr><th>ID</th><th>종류</th><th>상태</th><th>세트</th><th>모델</th><th>시작</th><th /></tr></thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id} className="row-link" onClick={() => open(run.id)}>
                  <td>{run.id}</td>
                  <td>{run.kind === "batch_ab" ? "A/B" : "실시간"}</td>
                  <td><span className={`badge status-${run.status}`}>{run.status}</span></td>
                  <td>{run.character_id ?? "—"}</td>
                  <td>{run.model ?? "—"}</td>
                  <td>{fmtDate(run.started_at)}</td>
                  <td className="model-actions">
                    {/* 목록이 통로다 — 상세를 거치지 않고 평가·채점으로 바로 들어간다. */}
                    {run.kind === "batch_ab" && (
                      <>
                        <button type="button" className="ghost-button"
                          onClick={(event) => { event.stopPropagation(); open(run.id, "blind"); }}>평가</button>
                        <button type="button" className="ghost-button"
                          onClick={(event) => { event.stopPropagation(); open(run.id, "scores"); }}>채점</button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {runs.length === 0 && (
            <p className="assist">
              {kind === "batch_ab"
                ? "평가할 A/B 런이 없습니다. A/B 런은 배치 CLI로 뽑습니다 (Fish 과금)."
                : "런이 없습니다."}
            </p>
          )}
        </>
      )}
    </main>
  );
}

function RunDetail({ runId, sub, go }) {
  const [detail, setDetail] = useState(null); // { run, lines }
  const [error, setError] = useState(null);

  useEffect(() => {
    runCatalog.getRun(runId).then(setDetail).catch((err) => setError(err.message));
  }, [runId]);

  const run = detail?.run;
  const isAb = run?.kind === "batch_ab";
  const current = SUBS.find((entry) => entry.key === sub) ?? SUBS[0];
  const toList = () => go({ tab: "eval" });
  const toSub = (key) => go({ tab: "eval", runId, sub: key });
  const crumbs = [
    { label: "평가", onClick: toList },
    current.key === "overview" ? { label: runId } : { label: runId, onClick: () => toSub("overview") },
    ...(current.key === "overview" ? [] : [{ label: current.label }]),
  ];

  return (
    <main className="catalog">
      <PageHeader crumbs={crumbs} title={runId}
        badge={run ? <span className={`badge status-${run.status}`}>{run.status}</span> : null} />
      {error && <p className="error-note">{error}</p>}
      {!detail ? (!error && <p className="assist">불러오는 중…</p>) : (
        <>
          {isAb && <SectionTabs tabs={SUBS} current={current.key} onSelect={toSub} />}
          {current.key === "overview" || !isAb ? (
            <section className="page-section">
              <dl className="metrics run-facts">
                <div><dt>종류</dt><dd>{isAb ? "A/B 배치" : "실시간"}</dd></div>
                <div><dt>세트</dt><dd>{run.character_id ?? "—"}</dd></div>
                <div><dt>모델</dt><dd>{run.model ?? "—"}</dd></div>
                <div><dt>샘플링</dt><dd>{run.temperature != null ? `${run.temperature} / ${run.top_p}` : "—"}</dd></div>
                <div><dt>시작</dt><dd>{fmtDate(run.started_at)}</dd></div>
                <div><dt>반복</dt><dd>{run.repetitions ?? "—"}</dd></div>
              </dl>
              {!isAb && (
                // A/B가 아닌 런에서는 탭 자리에 한 줄을 띄운다 — 없는 것과 고장난 것을 구분한다.
                <p className="assist">실시간 런은 A·B 짝이 없어 블라인드 평가 대상이 아닙니다. 평가는 A/B 배치 런에서 합니다.</p>
              )}
              <h2>대사</h2>
              <table className="table">
                <thead><tr><th>#</th><th>대사</th><th>성우</th><th>감정</th><th>cue</th></tr></thead>
                <tbody>
                  {detail.lines.map((line) => (
                    <tr key={line.line_index}>
                      <td>{line.line_index + 1}</td>
                      <td className="cell-text">{line.text}</td>
                      <td>{line.selected_profile_id ?? "—"}</td>
                      <td>{line.primary_emotion ?? "—"}</td>
                      <td className="cell-cues">{(line.cues ?? []).map((cue) => `[${cue}]`).join("")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          ) : current.key === "blind" ? <Blind runId={runId} /> : <Scores runId={runId} />}
        </>
      )}
    </main>
  );
}
