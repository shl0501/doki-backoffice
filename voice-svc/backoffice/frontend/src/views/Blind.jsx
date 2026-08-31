// 블라인드 청취·평가 — `/runs/:id/blind`만 읽는다.
// 그 응답에는 condition·profile_id가 없고, 정답은 저장 뒤 answer-key로 따로 연다.
// 설계: docs/BACKOFFICE-UI.md §3
import { useEffect, useMemo, useState } from "react";
import { runCatalog } from "../api/runCatalog.js";
import { emotionVoice } from "../api/emotionVoice.js";

const CRITERIA = [
  ["emotion_fit", "감정 적합"],
  ["same_person", "동일 인물"],
  ["naturalness", "자연스러움"],
  ["pronunciation", "발음"],
  ["not_overacted", "과장 없음"],
];

export default function Blind({ runId, onBack }) {
  const [clips, setClips] = useState(null);
  const [error, setError] = useState(null);
  const [scores, setScores] = useState({});    // `${rep}|${letter}|${criterion}` → 1..5
  const [notes, setNotes] = useState("");
  const [saved, setSaved] = useState(false);
  const [answer, setAnswer] = useState(null);

  useEffect(() => {
    runCatalog.getBlind(runId).then((data) => setClips(data.clips)).catch((err) => setError(err.message));
  }, [runId]);

  const repetitions = useMemo(() => {
    const byRep = new Map();
    for (const clip of clips ?? []) {
      if (!byRep.has(clip.repetition)) byRep.set(clip.repetition, { A: [], B: [] });
      byRep.get(clip.repetition)[clip.letter]?.push(clip);
    }
    for (const group of byRep.values()) {
      group.A.sort((a, b) => a.line_index - b.line_index);
      group.B.sort((a, b) => a.line_index - b.line_index);
    }
    return [...byRep.entries()].sort(([a], [b]) => a - b);
  }, [clips]);

  async function submit() {
    const rows = [];
    for (const [key, score] of Object.entries(scores)) {
      const [repetition, letter, criterion] = key.split("|");
      rows.push({ repetition: Number(repetition), letter, criterion, score, notes: notes || undefined });
    }
    if (!rows.length) { setError("점수를 하나 이상 입력하세요."); return; }
    try {
      await runCatalog.saveEvaluation(runId, rows);
      setSaved(true);
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }

  async function revealAnswer() {
    try {
      setAnswer((await runCatalog.getAnswerKey(runId)).mappings);
    } catch (err) {
      setError(err.message);
    }
  }

  if (error && !clips) return <main className="catalog"><p className="error-note">{error}</p></main>;
  if (!clips) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;

  return (
    <main className="catalog">
      <div className="catalog-head">
        <button type="button" className="ghost-button" onClick={onBack}>← 목록</button>
        <h2>블라인드 평가 — {runId}</h2>
      </div>
      <p className="assist">
        A·B 중 어느 쪽이 어느 조건인지 이 화면은 모릅니다(서버가 보내지 않음).
        다 듣고 점수를 매긴 뒤에만 정답을 여세요.
      </p>

      {repetitions.map(([repetition, group]) => (
        <section key={repetition} className="blind-rep">
          <h3>{repetition}회차</h3>
          <div className="blind-grid">
            {["A", "B"].map((letter) => (
              <div key={letter} className="blind-side">
                <h4>{letter}</h4>
                {group[letter].map((clip) => (
                  <div key={clip.line_index} className="blind-clip">
                    <span className="clip-label">{clip.line_index + 1}</span>
                    <audio controls preload="none" src={clip.audio_asset_id
                      ? emotionVoice.assetUrl(clip.audio_asset_id)
                      : runCatalog.objectUrl(clip.object_key)} />
                  </div>
                ))}
                <div className="blind-scores">
                  {CRITERIA.map(([criterion, label]) => (
                    <label key={criterion} className="field inline">
                      <span className="field-label">{label}</span>
                      <select
                        value={scores[`${repetition}|${letter}|${criterion}`] ?? ""}
                        onChange={(event) => setScores((all) => ({
                          ...all,
                          [`${repetition}|${letter}|${criterion}`]: Number(event.target.value),
                        }))}>
                        <option value="" disabled>—</option>
                        {[1, 2, 3, 4, 5].map((value) => <option key={value} value={value}>{value}</option>)}
                      </select>
                    </label>
                  ))}
                </div>
              </div>
            ))}
          </div>
          <label className="field inline">
            <span className="field-label">전체 선호</span>
            <select
              value={scores[`${repetition}|-|overall_preference`] ?? ""}
              onChange={(event) => setScores((all) => ({
                ...all,
                [`${repetition}|-|overall_preference`]: Number(event.target.value),
              }))}>
              <option value="" disabled>—</option>
              <option value={1}>A</option>
              <option value={2}>B</option>
            </select>
          </label>
        </section>
      ))}

      <div className="blind-submit">
        <input type="text" placeholder="비고 (선택)" value={notes} onChange={(event) => setNotes(event.target.value)} />
        <button type="button" className="primary-button" onClick={submit}>점수 저장</button>
        {saved && <span className="assist">저장됨</span>}
        {error && <span className="error-note">{error}</span>}
      </div>

      <div className="blind-answer">
        {!answer ? (
          <button type="button" className="ghost-button" disabled={!saved}
            title={saved ? "" : "점수를 저장한 뒤에 열 수 있습니다"}
            onClick={revealAnswer}>
            정답 열기 {saved ? "" : "(점수 저장 후)"}
          </button>
        ) : (
          <table className="table">
            <thead><tr><th>회차</th><th>A</th><th>B</th></tr></thead>
            <tbody>
              {answer.map((mapping) => (
                <tr key={mapping.repetition}>
                  <td>{mapping.repetition}</td><td>{mapping.A}</td><td>{mapping.B}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </main>
  );
}
