// Voice › 생성 잡 — 이 Voice 의 생성 파이프라인 잡을 넣고, 진행을 보고, 멈춘 자리에 답하고, 취소를 요청한다.
// 잡은 Voice·Baseline 을 입력으로 받는 Voice 의 하위 작업이라 여기 산다(예전 최상위 "생성" 탭).
// 파이프라인 실행은 운영자 기계의 러너가 맡고, 이 화면은 대기열만 다룬다.
// snapshot.state는 worker 기계 디스크의 state.json 사본이라 모든 필드를 없을 수 있다고 보고 읽는다.
// 잡 목록·러너는 VoiceDetail 이 폴링해 내려준다(탭의 "사람 대기" 표시도 같은 데이터다).
// 설계: docs/BACKOFFICE-UI.md §7
import { useEffect, useMemo, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import { fmtDate } from "../../lib/format.js";
import { baselineLabel as formatBaseline } from "./labels.js";

/** 마지막 하트비트가 이보다 오래되면 러너를 오프라인으로 표시한다. */
const RUNNER_STALE_MS = 30000;

const STAGES = ["calibration", "design-base", "emotion-loop", "finalize"];
/** 아직 큐에 남아 있는 잡의 상태. */
const ACTIVE = new Set(["queued", "running"]);
/** 러너가 들고 있지 않아 취소가 서버에서 바로 끝나는 상태(running 은 러너가 다음 체크포인트에서 접는다). */
const FOLDS_HERE = new Set(["queued", "awaiting_user", "needs_attention"]);

export const STATUS_LABEL = {
  queued: "대기 중", running: "실행 중", awaiting_user: "사람 대기",
  needs_attention: "확인 필요", failed: "실패", cancelled: "취소됨", done: "완료",
};

/** 잡 id를 클라이언트에서 만든다 — PUT이 멱등이라 같은 id면 잡이 두 번 서지 않는다. */
function newJobId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `job-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

/** 잡에 붙은 재개 대상 런 — run_id는 러너가 집어 간 뒤에야 채워진다. */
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

function runnerHealth(runners) {
  const newestSeen = runners.reduce((max, runner) => {
    const seen = Date.parse(runner.last_seen_at ?? "");
    return Number.isNaN(seen) ? max : Math.max(max, seen);
  }, 0);
  return { newestSeen, live: newestSeen > 0 && Date.now() - newestSeen < RUNNER_STALE_MS };
}

export default function VoiceJobs({ voice, jobs, runners, loadError, jobId, onOpen, reloadJobs }) {
  const [profiles, setProfiles] = useState([]); // 생성 프로필 — 서버의 profiles.json
  const [actionError, setActionError] = useState(null); // 넣기·재개·취소의 오류(409 포함)
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [configSet, setConfigSet] = useState("");
  const [baselineId, setBaselineId] = useState(voice.draft?.baseline_id ?? voice.baselines[0]?.id ?? "");
  const [confirmCancel, setConfirmCancel] = useState(null);

  const { newestSeen, live: runnerLive } = runnerHealth(runners);
  useEffect(() => {
    runCatalog.listGenerationProfiles().then(({ profiles: list }) => setProfiles(list))
      .catch((err) => setActionError(err.message));
  }, []);

  // 생성 프로필 = 파이프라인을 어떤 규칙으로 돌릴지(목소리는 이 Voice·baseline 이 정한다).
  // 고를 수 있는 것 = 새 잡용 프로필 중 러너가 하트비트로 신고한 것. 예전 성우별 세트(1ai·3ai)는
  // 그 런을 재개할 때만 쓰이므로 여기 나오지 않는다 — 재개는 잡의 원래 세트를 그대로 쓴다.
  const configSets = useMemo(() => {
    const seen = new Set();
    for (const runner of runners) for (const set of runner.config_sets ?? []) seen.add(set);
    return seen;
  }, [runners]);
  const choices = profiles.filter((profile) => profile.new_jobs && configSets.has(profile.name));
  const chosenSet = choices.some((p) => p.name === configSet) ? configSet : choices[0]?.name ?? "";
  const chosenProfile = choices.find((p) => p.name === chosenSet);
  const profileLabel = (name) => profiles.find((p) => p.name === name)?.label ?? name;

  // 대기·실행 중인 잡이 걸고 있는 런 id 집합. 여기 든 런은 재개 버튼을 막는다.
  const busyRuns = useMemo(() => {
    const set = new Set();
    for (const job of jobs) {
      if (!ACTIVE.has(job.status)) continue;
      if (job.run_id) set.add(job.run_id);
      if (job.flags?.resume) set.add(job.flags.resume);
    }
    return set;
  }, [jobs]);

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

  async function act(fn) {
    setBusy(true);
    setActionError(null);
    try {
      const result = await fn();
      await reloadJobs();
      return result;
    } catch (err) {
      setActionError(err.message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function enqueue(set, flags, message, review, baselineVersionId = baselineId) {
    const result = await act(() => runCatalog.enqueueGenerationJob(newJobId(), {
      config_set: set, voice_id: voice.id, baseline_version_id: baselineVersionId, flags, review,
    }));
    if (result) setNotice(result.enqueued === false ? "이미 서 있는 잡입니다." : message);
  }

  const banner = runnerLive ? null : (
    <p className="warn-note">
      러너 오프라인 — 작업은 대기열에 남습니다.
      {newestSeen > 0 ? ` 마지막 하트비트 ${fmtDate(new Date(newestSeen).toISOString())}.` : " 하트비트를 한 번도 받지 못했습니다."}
      {" "}운영자 기계에서 러너를 켜야 잡이 줄어듭니다.
    </p>
  );

  if (jobId) {
    const summary = jobs.find((entry) => entry.id === jobId) ?? null;
    return (
      <JobDetail
        jobId={jobId} summary={summary} busy={busy} banner={banner} baselineLabel={baselineLabel}
        profileLabel={profileLabel}
        error={actionError} notice={notice} runnerLive={runnerLive}
        busyRuns={busyRuns} confirmCancel={confirmCancel} setConfirmCancel={setConfirmCancel}
        onResume={(job, flags, message, review) => enqueue(
          job.config_set, flags, message, review, job.baseline_version_id,
        )}
        onCancel={(id) => act(async () => {
          const result = await runCatalog.cancelGenerationJob(id);
          setNotice(result.status === "cancelled" ? "잡을 취소했습니다." : "취소를 요청했습니다 — 러너가 다음 체크포인트에서 접습니다.");
          setConfirmCancel(null);
          return result;
        })}
      />
    );
  }

  return (
    <section className="page-section">
      <div className="section-head">
        <h2>생성 잡 ({jobs.length})</h2>
        <span className={`badge ${runnerLive ? "status-running" : "status-none"}`}>
          러너 {runners.length}대{runnerLive ? " 살아 있음" : " 응답 없음"}
        </span>
      </div>

      {banner}
      {loadError && <p className="error-note">{loadError}</p>}
      {actionError && <p className="error-note">{actionError}</p>}
      {notice && <p className="assist">{notice}</p>}

      <form className="job-new" onSubmit={(event) => {
        event.preventDefault();
        if (chosenSet && baselineId) enqueue(chosenSet, null, `${profileLabel(chosenSet)} 프로필로 잡을 대기열에 넣었습니다.`);
      }}>
        <span className="field-label">생성 프로필</span>
        <select value={chosenSet} disabled={!choices.length || busy}
          onChange={(event) => setConfigSet(event.target.value)}>
          {choices.length === 0 && <option value="">—</option>}
          {choices.map((profile) => <option key={profile.name} value={profile.name}>{profile.label}</option>)}
        </select>
        <span className="field-label">Baseline</span>
        <select value={baselineId} disabled={busy} onChange={(event) => setBaselineId(event.target.value)}>
          {voice.baselines.map((baseline) => (
            <option key={baseline.id} value={baseline.id}>{formatBaseline(baseline)}</option>
          ))}
        </select>
        <button type="submit" className="primary-button small" disabled={!chosenSet || !baselineId || busy}>
          새 잡 넣기
        </button>
        {choices.length === 0 && (
          <span className="assist">
            고를 프로필이 없습니다 — 러너가 하트비트로 신고한 것만 고를 수 있어서,
            러너가 한 번도 붙지 않았거나 새 프로필을 모르는 옛 러너면 비어 있습니다.
          </span>
        )}
      </form>
      {chosenProfile?.description && <p className="assist">{chosenProfile.description}</p>}

      {runners.length > 0 && (
        <details className="fold">
          <summary>러너 {runners.length}대</summary>
          <table className="table">
            <thead><tr><th>러너</th><th>마지막 하트비트</th><th>맡은 프로필</th></tr></thead>
            <tbody>
              {runners.map((runner) => (
                <tr key={runner.id}>
                  <td>{runner.id}</td>
                  <td>{fmtDate(runner.last_seen_at)}</td>
                  <td>{(runner.config_sets ?? []).join(", ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}

      {groups.map((group) => (
        <div className="job-group" key={group.runId ?? "__pending__"}>
          <h3>
            {group.runId ?? "런 없음 — 아직 시작하지 않은 잡"}
            {group.runId && busyRuns.has(group.runId) && <span className="badge status-running">진행 중</span>}
          </h3>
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

      {jobs.length === 0 && <p className="assist">이 Voice 로 넣은 잡이 없습니다.</p>}
    </section>
  );
}

/** 잡 하나 — 진행 상황과 멈춘 자리의 답. 위치 줄(Voice › 이름 › 생성 잡 › 잡)이 돌아갈 길이다. */
function JobDetail({
  jobId, summary, busy, banner, baselineLabel, profileLabel, error, notice, runnerLive, busyRuns,
  confirmCancel, setConfirmCancel, onResume, onCancel,
}) {
  // 목록 행에는 snapshot.log_tail 이 없다 — 상세는 GET /:id 로 따로 읽고, 목록이 갱신될 때 다시 읽는다.
  const [job, setJob] = useState(null);
  const [loadError, setLoadError] = useState(null);
  // 상태도 본다 — 재개 잡이 서며 이 잡이 done 으로 닫힐 때는 updated_at 이 움직이지 않는다.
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
  const runId = targetRun(job);
  const runBusy = runId ? busyRuns.has(runId) : false;
  const stageIndex = STAGES.indexOf(state.stage);
  const emotions = Object.entries(state.emotions ?? {});
  const candidates = Array.isArray(state.design?.candidates) ? state.design.candidates : [];
  const budgetKeys = [...new Set([...Object.keys(caps), ...Object.keys(budget)])];
  const cancellable = (ACTIVE.has(job.status) || FOLDS_HERE.has(job.status)) && !job.cancel_requested;
  const resumable = Boolean(runId) && !runBusy && !busy;
  // awaiting_user 두 종류 중 클립 검토 쪽인지 — 나머지는 후보 선택이다.
  const clipReview = job.status === "awaiting_user" && state.review?.stage === "clips";
  const resume = (flags, message, review) => onResume(job, flags, message, review);

  return (
    <section className="page-section">
      <div className="section-head">
        <h2>{profileLabel(job.config_set)} 잡</h2>
        <span className={`badge status-${job.status}`}>{STATUS_LABEL[job.status] ?? job.status}</span>
        {job.cancel_requested && <span className="badge">취소 요청됨</span>}
      </div>

      {banner}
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

      {job.status === "queued" && (
        <p className="assist">
          아직 아무도 집어 가지 않았습니다 — 대기열에 서 있는 상태입니다.
          {!runnerLive && " 러너가 응답하지 않는 동안에는 줄이 줄지 않습니다."}
        </p>
      )}

      <ol className="stage-steps">
        {STAGES.map((stage, index) => (
          <li key={stage} className={
            stageIndex < 0 ? "pending" : index < stageIndex ? "done" : index === stageIndex ? "current" : "pending"
          }>
            {stage}
          </li>
        ))}
      </ol>
      {stageIndex < 0 && <p className="assist">아직 단계 보고가 없습니다.</p>}

      {job.note && <p className="assist job-note">{job.note}</p>}

      {job.status === "awaiting_user" && (
        <div className="job-await">
          <h3>사람이 답할 차례</h3>
          {state.note && <pre className="log-tail">{state.note}</pre>}
          {clipReview && (
            <ClipReviewPanel state={state} runId={runId} resumable={resumable} onResume={resume} />
          )}
          {!clipReview && candidates.length > 0 && (
            <>
              {candidates.some((candidate) => !candidate?.object_key) && (
                <p className="assist">
                  일부 후보는 아직 오디오가 올라오지 않았습니다 — 러너가 다음 보고에서 올리거나,
                  구버전 러너라면 운영자 머신의 디스크에서만 들을 수 있습니다.
                </p>
              )}
              <div className="candidate-grid">
                {candidates.map((candidate, position) => {
                  const index = candidate?.index ?? position;
                  const metrics = Object.entries(candidate ?? {})
                    .filter(([key]) => !["index", "object_key"].includes(key));
                  return (
                    <div className="candidate-card" key={index}>
                      <strong className="card-title">후보 {index}</strong>
                      {candidate?.object_key && (
                        // 러너가 올린 청취 자산을 /objects로 스트리밍한다.
                        <audio controls preload="none" src={runCatalog.objectUrl(candidate.object_key)} />
                      )}
                      <dl className="metrics">
                        {metrics.map(([key, value]) => (
                          <div key={key}>
                            <dt>{key}</dt>
                            <dd>{typeof value === "object" && value !== null ? JSON.stringify(value) : String(value)}</dd>
                          </div>
                        ))}
                      </dl>
                      <button type="button" className="primary-button small" disabled={!resumable}
                        onClick={() => resume(
                          { resume: runId, select_candidate: index },
                          `후보 ${index}로 재개하는 잡을 넣었습니다.`,
                        )}>
                        이 후보로 재개
                      </button>
                    </div>
                  );
                })}
              </div>
            </>
          )}
          {!clipReview && (
            <div className="catalog-actions">
              <button type="button" className="ghost-button" disabled={!resumable}
                onClick={() => resume({ resume: runId, auto_select: true }, "자동 선택으로 재개하는 잡을 넣었습니다.")}>
                자동 선택으로 재개
              </button>
            </div>
          )}
          {runBusy && <p className="assist">이 런을 재개하는 잡이 이미 대기·실행 중이라 재개를 막았습니다.</p>}
          {!runId && <p className="assist">런 ID가 아직 없어 재개할 수 없습니다.</p>}
        </div>
      )}

      {["needs_attention", "failed"].includes(job.status) && runId && (
        <div className="job-await">
          <h3>재개</h3>
          <p className="assist">
            멈춘 자리부터 다시 돕니다. 진짜 상태는 운영자 기계의 state.json이고 여기 보이는 것은 그 마지막 사본입니다.
          </p>
          <div className="catalog-actions">
            <button type="button" className="primary-button small" disabled={!resumable}
              onClick={() => resume({ resume: runId }, `런 ${runId}을 재개하는 잡을 넣었습니다.`)}>
              재개
            </button>
          </div>
          {runBusy && <p className="assist">이 런을 재개하는 잡이 이미 대기·실행 중이라 재개를 막았습니다.</p>}
        </div>
      )}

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
            <thead><tr><th>축</th><th>시도</th><th>감정 게이트 탈락</th><th>전사·자연스러움 탈락</th><th>TTS 호출</th><th>통과 클립</th></tr></thead>
            <tbody>
              {emotions.map(([axis, info]) => (
                <tr key={axis}>
                  <td>{axis}</td>
                  <td>{Array.isArray(info?.attempts) ? info.attempts.length : info?.attempts ?? "—"}</td>
                  <td>{Array.isArray(info?.attempts)
                    ? info.attempts.filter((a) => a.emotion === "flat" && !a.passed).length
                    : "—"}</td>
                  <td>{Array.isArray(info?.attempts)
                    ? info.attempts.filter((a) => a.transcript?.passed === false || a.mos?.passed === false).length
                    : "—"}</td>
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
                {job.status === "queued"
                  ? "대기 중인 잡을 여기서 끝냅니다."
                  : FOLDS_HERE.has(job.status)
                    ? "이 런을 버립니다 — 검토 중이던 클립·후보는 남지만 재개 버튼은 사라집니다. 같은 Voice 에 새 잡을 넣어 다시 만드세요."
                    : "취소를 요청합니다 — 러너가 다음 체크포인트에서 접습니다. 즉시 멈추지 않습니다."}
              </span>
              <button type="button" className="primary-button small" disabled={busy}
                onClick={() => onCancel(job.id)}>취소한다</button>
              <button type="button" className="ghost-button" onClick={() => setConfirmCancel(null)}>그만두기</button>
            </>
          ) : (
            <button type="button" className="ghost-button" onClick={() => setConfirmCancel(job.id)}>잡 취소…</button>
          )}
        </div>
      )}
    </section>
  );
}

/**
 * 클립 검토 패널 — `state.review.stage === "clips"`인 awaiting_user 잡에서 뜬다.
 *
 * 결정의 단위는 클립이고 기본값은 승인이다. 제출하면 축마다
 * `{ approved, rejected, resample? }`를 만들어 재개 잡의 `review.decisions`에 싣는다.
 * 설계: docs/BACKOFFICE-UI.md §7
 */
/**
 * 감정 게이트 판정.
 * 문헌 게이트(`emotion_gate`가 있는 클립): 투영(감정 서명의 세기)과 이웃 대비(다른 축과 얼마나 갈리는지)를
 * 각자의 문턱과 함께 보인다 — 단위는 그 성우 중립 풀 대비 z. 설정이 enforce 면 미달 클립은 여기까지 오지 않는다.
 * 각성 게이트(그 밖): 중립 기준본 대비 지표 차이(f0 Hz · 음량 dB · 발성 속도 Hz), 관찰용.
 */
function gateLabel(clip) {
  const verdict = clip.emotion ?? "—";
  const gate = clip.emotion_gate;
  if (gate && typeof gate.projection === "number") {
    const fixed = (value) => (typeof value === "number" ? value.toFixed(2) : "—");
    // 탈락 사유는 약함뿐이다. 이웃 대비 미달은 참고 표시다(옛 런의 confused 는 탈락이었다).
    const mixed = `${gate.nearest ?? "다른 축"}와 섞임`;
    const reason = { weak: "약함", confused: mixed }[gate.reason]
      ?? (gate.clean === false ? `${mixed}(참고)` : null);
    return `${verdict} (투영 ${fixed(gate.projection)}/${fixed(gate.t_projection)} · `
      + `대비 ${fixed(gate.contrast)}/${fixed(gate.t_contrast)}${reason ? ` · ${reason}` : ""})`;
  }
  const cues = Array.isArray(clip.emotion_cues) ? clip.emotion_cues : [];
  if (!cues.length) return verdict;
  const short = { f0_median_hz: "f0", intensity_mean_db: "dB", voiced_rate_hz: "rate" };
  const parts = cues.map((c) => `${short[c.metric] ?? c.metric} ${c.delta > 0 ? "+" : ""}${Number(c.delta).toFixed(2)}${c.agreed ? "✓" : ""}`);
  return `${verdict} (${parts.join(" · ")})`;
}

/** 전사 게이트: 대본 글자 중 빠지거나 뭉개진 비율(누락)과 대본에 없는 소리의 비율(삽입). 문턱은 그 성우 중립 풀의 95 분위. */
function transcriptLabel(verdict) {
  if (typeof verdict.miss !== "number") return verdict.verdict ?? "—";
  const percent = (value) => `${(value * 100).toFixed(0)}%`;
  return `${verdict.verdict} (누락 ${percent(verdict.miss)}/${percent(verdict.miss_max)} · `
    + `삽입 ${percent(verdict.ins)}/${percent(verdict.ins_max)})`;
}

/** 자연스러움 게이트: UTMOS 예측 점수와 문턱(그 성우 중립 풀의 5 분위). */
function mosLabel(verdict) {
  if (typeof verdict.mos !== "number") return verdict.verdict ?? "—";
  return `${verdict.verdict} (${verdict.mos.toFixed(2)}/${Number(verdict.min).toFixed(2)})`;
}

function ClipReviewPanel({ state, runId, resumable, onResume }) {
  const [rejected, setRejected] = useState({}); // { [축]: { [클립id]: true } }
  const [resample, setResample] = useState({}); // { [축]: "n" }

  const axes = (state.review?.pending ?? []).map((axis) => {
    const record = state.emotions?.[axis] ?? {};
    // 이전 사이클에서 이미 승인·거절된 클립은 목록에서 뺀다.
    const decided = new Set([
      ...(record.review?.approved ?? []),
      ...(record.review?.rejected ?? []),
    ]);
    const clips = (record.passed_clips ?? []).filter((clip) => !decided.has(clip.id));
    return { axis, clips, approvedSoFar: record.review?.approved?.length ?? 0 };
  });

  const toggle = (axis, clipId) => setRejected((prev) => ({
    ...prev, [axis]: { ...(prev[axis] ?? {}), [clipId]: !prev[axis]?.[clipId] },
  }));

  const rejectedCount = axes.reduce(
    (sum, { axis, clips }) => sum + clips.filter((clip) => rejected[axis]?.[clip.id]).length, 0,
  );
  const undecidedCount = axes.reduce((sum, { clips }) => sum + clips.length, 0);

  const submit = () => {
    const decisions = {};
    for (const { axis, clips } of axes) {
      const extra = Number(resample[axis]) || 0;
      decisions[axis] = {
        approved: clips.filter((clip) => !rejected[axis]?.[clip.id]).map((clip) => clip.id),
        rejected: clips.filter((clip) => rejected[axis]?.[clip.id]).map((clip) => clip.id),
        ...(extra > 0 ? { resample: extra } : {}),
      };
    }
    onResume({ resume: runId }, "클립 결정을 실어 재개하는 잡을 넣었습니다.", { decisions });
  };

  return (
    <div className="clip-review">
      {axes.some(({ clips }) => clips.some((clip) => !clip.object_key)) && (
        <p className="assist">
          일부 클립은 아직 오디오가 올라오지 않았습니다 — 러너가 다음 보고에서 올리거나,
          운영자 머신의 디스크에서만 들을 수 있습니다.
        </p>
      )}
      {axes.map(({ axis, clips, approvedSoFar }) => (
        <div className="job-group" key={axis}>
          <h4>
            {axis} — 미결 {clips.length}개
            {approvedSoFar > 0 && ` (이전 승인 ${approvedSoFar}개)`}
          </h4>
          <div className="candidate-grid">
            {clips.map((clip) => {
              const isRejected = Boolean(rejected[axis]?.[clip.id]);
              return (
                <div className="candidate-card" key={clip.id}>
                  <strong className="card-title">{clip.id}</strong>
                  {clip.object_key && (
                    <audio controls preload="none" src={runCatalog.objectUrl(clip.object_key)} />
                  )}
                  <dl className="metrics">
                    <div><dt>cosine</dt><dd>{typeof clip.cosine === "number" ? clip.cosine.toFixed(4) : "—"}</dd></div>
                    <div><dt>길이</dt><dd>{typeof clip.duration_s === "number" ? `${clip.duration_s.toFixed(1)}s` : "—"}</dd></div>
                    <div><dt>감정 게이트</dt><dd>{gateLabel(clip)}</dd></div>
                    {clip.transcript && <div><dt>전사</dt><dd>{transcriptLabel(clip.transcript)}</dd></div>}
                    {clip.mos && <div><dt>자연스러움</dt><dd>{mosLabel(clip.mos)}</dd></div>}
                    <div><dt>대사</dt><dd>{clip.plain_text ?? clip.text ?? "—"}</dd></div>
                  </dl>
                  <button type="button"
                    className={isRejected ? "primary-button small" : "ghost-button"}
                    onClick={() => toggle(axis, clip.id)}>
                    {isRejected ? "제외됨 — 되돌리기" : "이 클립 제외"}
                  </button>
                </div>
              );
            })}
          </div>
          <label className="assist">
            추가 샘플링{" "}
            <input type="number" min="0" max="50" style={{ width: "4rem" }}
              value={resample[axis] ?? ""}
              placeholder="0"
              onChange={(event) => setResample((prev) => ({ ...prev, [axis]: event.target.value }))} />
            개 — 목표 클립 수를 그만큼 올려 재수집합니다 (재수집분도 다시 검토를 거칩니다)
          </label>
        </div>
      ))}
      <div className="catalog-actions">
        <button type="button" className="primary-button small" disabled={!resumable || undecidedCount === 0}
          onClick={submit}>
          결정 반영해 재개 (승인 {undecidedCount - rejectedCount} · 제외 {rejectedCount})
        </button>
      </div>
    </div>
  );
}
