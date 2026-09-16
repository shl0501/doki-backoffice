// 채점 결과 — 화자 cosine과 억양 위반을 나란히 그린다.
// 게이트 = 화자 cosine이 세트 T_op 통과 AND 억양 위반 0.
// 설계: docs/BACKOFFICE-UI.md §6
import { useEffect, useMemo, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { runCatalog } from "../api/runCatalog.js";

// 세트별 운용 임계값(T_op) — 차트 기준선으로 쓴다.
// 값을 계산하는 곳은 backoffice/backend/app/domain/voice/thresholds.py의 operational_threshold()다.
const T_OP = { "1-ai": 0.4903, "3-ai": 0.6149 };

export default function Scores({ runId, onBack }) {
  const [data, setData] = useState(null);
  const [run, setRun] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    Promise.all([runCatalog.getScores(runId), runCatalog.getRun(runId)])
      .then(([scores, detail]) => { setData(scores); setRun(detail.run); })
      .catch((err) => setError(err.message));
  }, [runId]);

  const speakerRows = useMemo(
    () => (data?.speaker ?? []).map((row) => ({ clip: row.clip_id, cosine: Number(row.cosine) })),
    [data],
  );
  const prosodySummary = useMemo(() => {
    const counts = {};
    for (const row of data?.prosody ?? []) {
      const verdict = row.verdict ?? "unmeasured";
      counts[verdict] = (counts[verdict] ?? 0) + 1;
    }
    return Object.entries(counts).map(([verdict, count]) => ({ verdict, count }));
  }, [data]);

  if (error) return <main className="catalog"><p className="error-note">{error}</p></main>;
  if (!data) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;

  const tOp = T_OP[run?.character_id] ?? null;
  const violations = (data.prosody ?? []).filter((row) => row.verdict === "violation").length;
  const belowGate = tOp === null ? 0 : speakerRows.filter((row) => row.cosine < tOp).length;
  const gatePassed = speakerRows.length > 0 && belowGate === 0 && violations === 0;

  return (
    <main className="catalog">
      <div className="catalog-head">
        <button type="button" className="ghost-button" onClick={onBack}>← 목록</button>
        <h2>채점 결과 — {runId}</h2>
        {speakerRows.length > 0 && (
          <span className={`badge ${gatePassed ? "status-passed" : "status-failed"}`}>
            게이트 {gatePassed ? "통과" : "미달"}
          </span>
        )}
      </div>

      {speakerRows.length === 0 && data.prosody.length === 0 ? (
        <p className="assist">
          아직 채점되지 않은 런입니다. 운영자 PC 의 <code>backoffice/backend</code> 에서{" "}
          <code>uv run voice-backoffice score-speaker --run-id={runId} --profile-run=&lt;기준 런&gt;</code> 와{" "}
          <code>uv run voice-backoffice score-prosody --runs={runId}</code> 로 채점하세요.
        </p>
      ) : (
        <>
          <section>
            <h3>화자 동일성 (cosine{tOp !== null ? ` · 통과선 ${tOp}` : ""})</h3>
            <p className="assist">
              {speakerRows.length}클립 · 통과선 미달 {belowGate}개
              {tOp === null ? " · 이 세트의 T_op을 알 수 없어 통과선을 표시하지 않습니다" : ""}
            </p>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={260}>
                <BarChart data={speakerRows} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.3} />
                  <XAxis dataKey="clip" hide />
                  <YAxis domain={[0, 1]} tickCount={6} />
                  <Tooltip formatter={(value) => Number(value).toFixed(4)} />
                  {tOp !== null && <ReferenceLine y={tOp} strokeDasharray="4 4" label={`T_op ${tOp}`} />}
                  <Bar dataKey="cosine" isAnimationActive={false}>
                    {speakerRows.map((row) => (
                      <Cell key={row.clip} fillOpacity={tOp !== null && row.cosine < tOp ? 1 : 0.55} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section>
            <h3>억양 판정 (위반 {violations}건)</h3>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={180}>
                <BarChart data={prosodySummary} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.3} />
                  <XAxis dataKey="verdict" />
                  <YAxis allowDecimals={false} />
                  <Tooltip />
                  <Bar dataKey="count" isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            {violations > 0 && (
              <table className="table">
                <thead><tr><th>클립</th><th>기대</th><th>실제</th></tr></thead>
                <tbody>
                  {data.prosody.filter((row) => row.verdict === "violation").map((row) => (
                    <tr key={row.clip_id}><td>{row.clip_id}</td><td>{row.expect}</td><td>{row.contour}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <p className="assist">
            기계 판정은 스크리닝이고 최종 기준은 사람 귀다 — 자동 판정이 청취와
            어긋나면 판정 기준 쪽을 의심한다(저장소 판정 철학).
          </p>
        </>
      )}
    </main>
  );
}
