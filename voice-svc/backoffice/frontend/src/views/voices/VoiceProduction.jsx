// Voice › 후보 만들기 — 발행 후보를 만드는 자리. 생성 방식은 하나다: base 하나.
// baseline 의 Fish 모델을 그대로 승인된 neutral 후보로 올린다(Fish 과금 없음). 제품이 목소리 하나에
// drama-3 지시문으로 감정을 내기 때문에 감정마다 따로 만들 것이 없다.
// 예전 s2.1 감정 클론 생성 잡은 2026-10-21 폐기됐다 — 아래 접힌 이력에서 읽고 닫기만 한다.
// 설계: docs/ARCHITECTURE.md §Voice 생성 방식 · docs/BACKOFFICE-UI.md §5
import { runCatalog } from "../../api/runCatalog.js";
import { baselineLabel } from "./labels.js";
import VoiceJobs from "./VoiceJobs.jsx";

/** 이 baseline 의 base 후보(잡 없이, 같은 reference 로 만든 행). */
const baseCandidateOf = (voice, baseline) => voice.emotion_models.find((model) => (
  model.baseline_id === baseline.id && !model.generation_job_id
    && model.provider_reference_id === baseline.provider_reference_id
));

export default function VoiceProduction({
  voice, voiceId, act, jobs, jobsError, jobId, onOpenJob, reloadJobs, onReview,
}) {
  if (jobId) {
    return (
      <VoiceJobs voice={voice} jobs={jobs} loadError={jobsError} jobId={jobId}
        onOpen={onOpenJob} reloadJobs={reloadJobs} />
    );
  }
  return (
    <section className="page-section">
      <h2>후보 만들기</h2>
      <p className="assist">
        baseline 의 Fish 모델을 그대로 발행 후보(neutral)로 올립니다. 과금은 없고, 들어 보고 고른 base 라서 승인된
        상태로 만들어집니다. 감정은 제품이 drama-3 지시문으로 냅니다.
        {" "}<button type="button" className="link-button" onClick={onReview}>후보 검수로</button>
      </p>
      <table className="table">
        <thead><tr><th>Baseline</th><th>Reference</th><th>base 후보</th><th /></tr></thead>
        <tbody>
          {voice.baselines.map((baseline) => {
            const existing = baseCandidateOf(voice, baseline);
            return (
              <tr key={baseline.id}>
                <td>{baselineLabel(baseline)}</td>
                <td><code>{baseline.provider_reference_id}</code></td>
                <td>{existing ? `v${existing.version} · ${existing.review_status}` : "—"}</td>
                <td>
                  <button type="button" className="primary-button small" disabled={Boolean(existing)}
                    onClick={() => act(
                      () => runCatalog.makeBaseCandidate(voiceId, baseline.id),
                      "base 를 발행 후보로 올렸습니다 — 후보 검수에서 초안에 담으세요.",
                    )}>
                    이 base 를 발행 후보로
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <details className="fold">
        <summary>이력 — 폐기된 감정 클론 생성 잡 ({jobs.length})</summary>
        <p className="assist">
          s2.1 감정 클론 방식(생성 잡·worker)은 2026-10-21 폐기됐습니다. drama-3 에서 감정 클론과 base 하나를
          사람 청취로 가르지 못했습니다. 옛 잡은 읽고 닫기만 합니다.
        </p>
        <VoiceJobs voice={voice} jobs={jobs} loadError={jobsError} jobId={null}
          onOpen={onOpenJob} reloadJobs={reloadJobs} />
      </details>
    </section>
  );
}
