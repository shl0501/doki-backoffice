// Voice › 후보 만들기 › 이력 — 폐기된(2026-10-21) s2.1 감정 클론 생성 잡을 읽고 닫는 화면.
// 새 잡·재개는 서버가 410 으로 거절하므로 여기에는 넣기·재개가 없다. 남은 일은 옛 잡을 들여다보고,
// 사람 대기로 멈춘 잡을 닫는 것뿐이다. 현행 생성 방식은 VoiceProduction.jsx(base 하나).
// snapshot.state는 worker 기계 디스크의 state.json 사본이라 모든 필드를 없을 수 있다고 보고 읽는다.
// 설계: docs/BACKOFFICE-UI.md §7
import { useEffect, useMemo, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import { fmtDate } from "../../lib/format.js";
import { baselineLabel as formatBaseline } from "./labels.js";

const STAGES = ["calibration", "design-base", "emotion-loop", "finalize"];
/** 아직 큐에 남아 있는 잡의 상태. */
const ACTIVE = new Set(["queued", "running"]);
/** 러너가 들고 있지 않아 취소가 서버에서 바로 끝나는 상태(running 은 러너가 다음 체크포인트에서 접는다). */
const FOLDS_HERE = new Set(["queued", "awaiting_user", "needs_attention"]);

export const STATUS_LABEL = {
  queued: "대기 중", running: "실행 중", awaiting_user: "사람 대기",
  needs_attention: "확인 필요", failed: "실패", cancelled: "취소됨", done: "완료",
};

/** 잡에 붙은 런 — run_id는 러너가 집어 간 뒤에야 채워진다. */
const targetRun = (job) => job.run_id ?? job.flags?.resume ?? null;

const flagSummary = (flags) => {
  if (!flags) return "—";
  const parts = [];
  if (flags.resume) parts.push(`재개 ${flags.resume}`);
  if (flags.select_candidate != null) parts.push(`후보 ${flags.select_candidate}`);
  if (flags.auto_select) parts.push("자동 선택");
  if (flags.rebuild_axis) parts.push(`축 재생성 ${flags.rebuild_axis}`);
  if (flags.rebuild_mode) parts.push(`모드 ${flags.rebuild_mode}`);
  return parts.length ? parts.join(" · ") : "—";
};

export default function VoiceJobs({ voice, jobs, loadError, jobId, onOpen, reloadJobs }) {
  const [profiles, setProfiles] = useState([]); // 옛 잡의 프로필 이름을 라벨로 보이는 데만 쓴다
  const [actionError, setActionError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(null);

  useEffect(() => {
    runCatalog.listGenerationProfiles().then(({ profiles: list }) => setProfiles(list))
      .catch((err) => setActionError(err.message));
  }, []);
  const profileLabel = (name) => profiles.find((p) => p.name === name)?.label ?? name;

  // 같은 런에 속한 잡들(최초 실행 + 재개들)을 한 묶음으로 모은다.
  const groups = useMemo(() => {
    const byRun = new Map();
    const orphans = [];
    for (const job of jobs) {
      const key = targetRun(job);
      if (!key) { orphans.push(job); continue; }
      if (!byRun.has(key)) byRun.set(key, []);
      byRun.get(key).push(job);
    }
    const rows = [...byRun.entries()].map(([runId, list]) => ({ runId, jobs: list }));
    if (orphans.length) rows.push({ runId: null, jobs: orphans });
    return rows;
  }, [jobs]);

  const baselineLabel = (id) => formatBaseline(voice.baselines.find((entry) => entry.id === id));

  async function cancel(id) {
    setBusy(true);
    setActionError(null);
    try {
      const result = await runCatalog.cancelGenerationJob(id);
      setNotice(result.status === "cancelled" ? "잡을 닫았습니다." : "취소를 요청했습니다 — 러너가 다음 체크포인트에서 접습니다.");
      setConfirmCancel(null);
      await reloadJobs();
    } catch (err) {
      setActionError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (jobId) {
    const summary = jobs.find((entry) => entry.id === jobId) ?? null;
    return (
      <JobDetail
        jobId={jobId} summary={summary} busy={busy} baselineLabel={baselineLabel}
        profileLabel={profileLabel} error={actionError} notice={notice}
        confirmCancel={confirmCancel} setConfirmCancel={setConfirmCancel} onCancel={cancel}
      />
    );
  }

  return (
    <div className="job-history">
      {loadError && <p className="error-note">{loadError}</p>}
      {actionError && <p className="error-note">{actionError}</p>}
      {notice && <p className="assist">{notice}</p>}
      {groups.map((group) => (
        <div className="job-group" key={group.runId ?? "__pending__"}>
          <h3>{group.runId ?? "런 없음 — 시작하지 않은 잡"}</h3>
          <table className="table">
            <thead><tr><th>상태</th><th>프로필</th><th>Baseline</th><th>플래그</th><th>러너</th><th>생성</th><th>갱신</th></tr></thead>
            <tbody>
              {group.jobs.map((job) => (
                <tr key={job.id} className="row-link" onClick={() => onOpen(job.id)}>
                  <td>
                    <span className={`badge status-${job.status}`}>{STATUS_LABEL[job.status] ?? job.status}</span>
                    {job.cancel_requested && !["cancelled", "done", "failed"].includes(job.status)
                      && <span className="badge">취소 요청됨</span>}
                  </td>
                  <td>{profileLabel(job.config_set)}</td>
                  <td>{baselineLabel(job.baseline_version_id)}</td>
                  <td className="cell-cues">{flagSummary(job.flags)}</td>
                  <td>{job.runner_id ?? "—"}</td>
                  <td>{fmtDate(job.created_at)}</td>
                  <td>{fmtDate(job.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {jobs.length === 0 && <p className="assist">이 Voice 로 돌린 감정 클론 잡이 없습니다.</p>}
    </div>
  );
}

/** 잡 하나 — 기록을 읽고, 끝나지 않은 잡을 닫는다. */
function JobDetail({
  jobId, summary, busy, baselineLabel, profileLabel, error, notice,
  confirmCancel, setConfirmCancel, onCancel,
}) {
  // 목록 행에는 snapshot.log_tail 이 없다 — 상세는 GET /:id 로 따로 읽고, 목록이 갱신될 때 다시 읽는다.
  const [job, setJob] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const stamp = summary?.updated_at;
  const status = summary?.status;
  useEffect(() => {
    runCatalog.getGenerationJob(jobId)
      .then(({ job: next }) => { setJob(next); setLoadError(null); })
      .catch((err) => setLoadError(err.message));
  }, [jobId, stamp, status]);

  if (!job) {
    return (
      <section className="page-section">
        {loadError || error ? <p className="error-note">{loadError ?? error}</p> : <p className="assist">불러오는 중…</p>}
      </section>
    );
  }

  const snapshot = job.snapshot ?? {};
  const state = snapshot.state ?? {};
  const caps = snapshot.budget_caps ?? {};
  const budget = state.budget ?? {};
  const stageIndex = STAGES.indexOf(state.stage);
  const emotions = Object.entries(state.emotions ?? {});
  const budgetKeys = [...new Set([...Object.keys(caps), ...Object.keys(budget)])];
  const cancellable = (ACTIVE.has(job.status) || FOLDS_HERE.has(job.status)) && !job.cancel_requested;

  return (
    <section className="page-section">
      <div className="section-head">
        <h2>{profileLabel(job.config_set)} 잡</h2>
        <span className={`badge status-${job.status}`}>{STATUS_LABEL[job.status] ?? job.status}</span>
        {job.cancel_requested && <span className="badge">취소 요청됨</span>}
      </div>
      <p className="warn-note">
        폐기된 감정 클론 생성 방식의 잡입니다(2026-10-21) — 재개할 수 없고, 기록을 읽거나 닫기만 합니다.
      </p>

      {(loadError || error) && <p className="error-note">{loadError ?? error}</p>}
      {notice && <p className="assist">{notice}</p>}

      <dl className="metrics run-facts">
        <div><dt>프로필</dt><dd>{job.config_set}</dd></div>
        <div><dt>Baseline</dt><dd>{baselineLabel(job.baseline_version_id)}</dd></div>
        <div><dt>잡 ID</dt><dd>{job.id}</dd></div>
        <div><dt>런 ID</dt><dd>{job.run_id ?? "—"}</dd></div>
        <div><dt>러너</dt><dd>{job.runner_id ?? "—"}</dd></div>
        <div><dt>플래그</dt><dd>{flagSummary(job.flags)}</dd></div>
        <div><dt>생성</dt><dd>{fmtDate(job.created_at)}</dd></div>
        <div><dt>집어 감</dt><dd>{fmtDate(job.claimed_at)}</dd></div>
        <div><dt>갱신</dt><dd>{fmtDate(job.updated_at)}</dd></div>
        <div><dt>끝남</dt><dd>{fmtDate(job.finished_at)}</dd></div>
      </dl>

      <ol className="stage-steps">
        {STAGES.map((stage, index) => (
          <li key={stage} className={
            stageIndex < 0 ? "pending" : index < stageIndex ? "done" : index === stageIndex ? "current" : "pending"
          }>
            {stage}
          </li>
        ))}
      </ol>

      {job.note && <p className="assist job-note">{job.note}</p>}
      {state.note && <pre className="log-tail">{state.note}</pre>}

      {budgetKeys.length > 0 && (
        <>
          <h3>예산</h3>
          <table className="table">
            <thead><tr><th>항목</th><th>사용</th><th>상한</th></tr></thead>
            <tbody>
              {budgetKeys.map((key) => (
                <tr key={key}><td>{key}</td><td>{budget[key] ?? 0}</td><td>{caps[key] ?? "—"}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {emotions.length > 0 && (
        <>
          <h3>감정 축</h3>
          <table className="table">
            <thead><tr><th>축</th><th>시도</th><th>TTS 호출</th><th>통과 클립</th></tr></thead>
            <tbody>
              {emotions.map(([axis, info]) => (
                <tr key={axis}>
                  <td>{axis}</td>
                  <td>{Array.isArray(info?.attempts) ? info.attempts.length : info?.attempts ?? "—"}</td>
                  <td>{info?.tts_used ?? "—"}</td>
                  <td>{Array.isArray(info?.passed_clips) ? info.passed_clips.length : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      <h3>로그 꼬리</h3>
      <pre className="log-tail">{snapshot.log_tail || "로그가 없습니다."}</pre>

      {cancellable && (
        // 되돌릴 수 없는 조작은 맨 아래 위험 영역에 둔다. 확인 줄은 상태별로 문장이 다르다.
        <div className="danger-zone">
          {confirmCancel === job.id ? (
            <>
              <span className="error-note">
                {job.status === "running"
                  ? "취소를 요청합니다 — 러너가 다음 체크포인트에서 접습니다. 즉시 멈추지 않습니다."
                  : "이 잡을 닫습니다 — 이미 만든 클립·후보는 남습니다."}
              </span>
              <button type="button" className="primary-button small" disabled={busy}
                onClick={() => onCancel(job.id)}>닫는다</button>
              <button type="button" className="ghost-button" onClick={() => setConfirmCancel(null)}>그만두기</button>
            </>
          ) : (
            <button type="button" className="ghost-button" onClick={() => setConfirmCancel(job.id)}>잡 닫기…</button>
          )}
        </div>
      )}
    </section>
  );
}
