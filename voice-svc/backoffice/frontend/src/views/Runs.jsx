// 런 목록·상세에서 블라인드 청취와 채점 결과로 이어지는 카탈로그 화면.
// 블라인드·채점은 A/B 런에서만 열린다.
// 설계: docs/BACKOFFICE-UI.md §2
import { useCallback, useEffect, useState } from "react";
import { runCatalog } from "../api/runCatalog.js";

const fmtDate = (value) => (value ? String(value).replace("T", " ").slice(0, 19) : "—");

// 실시간(Studio) 런은 더 이상 카탈로그에 쌓이지 않는다 — 제작실 세션은 브라우저에만 남는다.
// 옛 realtime 행은 "전체"에서만 보인다.
const FILTERS = [
  { key: "batch_ab", label: "A/B (평가 대상)" },
  { key: null, label: "전체" },
];

export default function Runs({ onOpenBlind, onOpenScores }) {
  const [runs, setRuns] = useState(null);
  const [error, setError] = useState(null);
  const [detail, setDetail] = useState(null); // { run, lines }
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

  async function open(id) {
    try {
      setDetail(await runCatalog.getRun(id));
    } catch (err) {
      setError(err.message);
    }
  }

  if (error && !runs) return <main className="catalog"><p className="error-note">{error}</p></main>;
  if (!runs) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;

  if (detail) {
    const { run, lines } = detail;
    const isAb = run.kind === "batch_ab";
    return (
      <main className="catalog">
        <div className="catalog-head">
          <button type="button" className="ghost-button" onClick={() => setDetail(null)}>← 목록</button>
          <h2>{run.id}</h2>
          <span className={`badge status-${run.status}`}>{run.status}</span>
        </div>
        <dl className="metrics run-facts">
          <div><dt>종류</dt><dd>{isAb ? "A/B 배치" : "실시간"}</dd></div>
          <div><dt>세트</dt><dd>{run.character_id ?? "—"}</dd></div>
          <div><dt>모델</dt><dd>{run.model ?? "—"}</dd></div>
          <div><dt>샘플링</dt><dd>{run.temperature != null ? `${run.temperature} / ${run.top_p}` : "—"}</dd></div>
          <div><dt>시작</dt><dd>{fmtDate(run.started_at)}</dd></div>
          <div><dt>반복</dt><dd>{run.repetitions ?? "—"}</dd></div>
        </dl>
        {isAb ? (
          <div className="catalog-actions">
            <button type="button" className="primary-button" onClick={() => onOpenBlind(run.id)}>블라인드 청취·평가</button>
            <button type="button" className="ghost-button" onClick={() => onOpenScores(run.id)}>채점 결과</button>
          </div>
        ) : (
          // A/B가 아닌 런에서는 버튼 자리에 한 줄을 띄운다.
          <p className="assist">실시간 런은 A·B 짝이 없어 블라인드 평가 대상이 아닙니다. 평가는 A/B 배치 런에서 합니다.</p>
        )}
        <table className="table">
          <thead><tr><th>#</th><th>대사</th><th>성우</th><th>감정</th><th>cue</th></tr></thead>
          <tbody>
            {lines.map((line) => (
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
      </main>
    );
  }

  return (
    <main className="catalog">
      <div className="catalog-head">
        <h2>런 기록 ({runs.length})</h2>
        <div className="run-filters">
          {FILTERS.map((filter) => (
            <button
              key={filter.label} type="button" className="ghost-button"
              aria-pressed={kind === filter.key}
              onClick={() => setKind(filter.key)}
            >
              {filter.label}
            </button>
          ))}
        </div>
      </div>

      {error && <p className="error-note">{error}</p>}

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
                {/* 목록 행에서 상세를 거치지 않고 평가·채점으로 바로 넘어간다. */}
                {run.kind === "batch_ab" && (
                  <>
                    <button type="button" className="ghost-button"
                      onClick={(event) => { event.stopPropagation(); onOpenBlind(run.id); }}>평가</button>
                    <button type="button" className="ghost-button"
                      onClick={(event) => { event.stopPropagation(); onOpenScores(run.id); }}>채점</button>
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
    </main>
  );
}
