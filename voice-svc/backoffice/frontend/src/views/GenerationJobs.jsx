// 생성 파이프라인 우편함 화면 — 잡을 넣고, 진행을 보고, 멈춘 자리에 답하고, 취소를 요청한다.
// 파이프라인 실행은 운영자 기계의 러너가 맡고, 이 화면은 대기열만 다룬다.
// snapshot.state는 worker 기계 디스크의 state.json 사본이라 모든 필드를 없을 수 있다고 보고 읽는다.
// 설계: docs/BACKOFFICE-UI.md §7
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { runCatalog } from "../api/runCatalog.js";

const POLL_MS = 5000;
/** 마지막 하트비트가 이보다 오래되면 러너를 오프라인으로 표시한다. */
const RUNNER_STALE_MS = 30000;

const STAGES = ["calibration", "design-base", "emotion-loop", "finalize"];
/** 아직 큐에 남아 있는 잡의 상태. */
const ACTIVE = new Set(["queued", "running"]);

const STATUS_LABEL = {
  queued: "대기 중", running: "실행 중", awaiting_user: "사람 대기",
  needs_attention: "확인 필요", failed: "실패", cancelled: "취소됨", done: "완료",
};

const fmtDate = (value) => (value ? String(value).replace("T", " ").slice(0, 19) : "—");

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

export default function GenerationJobs() {
  const [data, setData] = useState(null);       // { jobs, runners }
  const [error, setError] = useState(null);     // 목록 폴링의 오류
  const [actionError, setActionError] = useState(null); // 넣기·재개·취소의 오류(409 포함)
  const [notice, setNotice] = useState(null);
  const [openId, setOpenId] = useState(null);
  const [detail, setDetail] = useState(null);   // GET /:id — snapshot.log_tail이 여기에만 있다
  const [busy, setBusy] = useState(false);
  const [configSet, setConfigSet] = useState("");
  const [voiceOptions, setVoiceOptions] = useState([]);
  const [voiceId, setVoiceId] = useState("");
  const [voiceDetail, setVoiceDetail] = useState(null);
  const [baselineVersionId, setBaselineVersionId] = useState("");
  const [confirmCancel, setConfirmCancel] = useState(null);
  const openIdRef = useRef(null);
  openIdRef.current = openId;

  const reload = useCallback(async () => {
    try {
      const next = await runCatalog.listGenerationJobs(50);
      setData(next);
      setError(null);
      const id = openIdRef.current;
      if (id) {
        try {
          setDetail((await runCatalog.getGenerationJob(id)).job);
        } catch (err) {
          // 열려 있는 상세를 닫지 않고 오류만 표시한다.
          setActionError(err.message);
        }
      }
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    reload();
    const timer = setInterval(reload, POLL_MS);
    return () => clearInterval(timer);
  }, [reload]);

  // 성우·baseline 피커는 백오피스 API 의 Voice 제작 원장에서 읽는다 — 발행 전 성우도 잡을 돌릴 수 있어야 한다.
  useEffect(() => {
    runCatalog.listVoices().then(({ voices }) => {
      setVoiceOptions(voices);
      if (voices.length) setVoiceId((current) => current || voices[0].id);
    }).catch((err) => setActionError(err.message));
  }, []);

  useEffect(() => {
    if (!voiceId) { setVoiceDetail(null); setBaselineVersionId(""); return; }
    runCatalog.getVoice(voiceId).then((detail) => {
      setVoiceDetail(detail);
      setBaselineVersionId(detail.baselines[0]?.id ?? "");
    }).catch((err) => setActionError(err.message));
  }, [voiceId]);

  const jobs = data?.jobs ?? [];
  const runners = data?.runners ?? [];

  const now = Date.now();
  const newestSeen = runners.reduce((max, runner) => {
    const seen = Date.parse(runner.last_seen_at ?? "");
    return Number.isNaN(seen) ? max : Math.max(max, seen);
  }, 0);
  const runnerLive = newestSeen > 0 && now - newestSeen < RUNNER_STALE_MS;

  // 고를 수 있는 세트 = 러너들이 하트비트로 신고한 config_sets의 합집합.
  const configSets = useMemo(() => {
    const seen = new Set();
    for (const runner of runners) for (const set of runner.config_sets ?? []) seen.add(set);
    return [...seen].sort();
  }, [runners]);

  useEffect(() => {
    if (configSets.length && !configSets.includes(configSet)) setConfigSet(configSets[0]);
  }, [configSets, configSet]);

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

  async function act(fn) {
    setBusy(true);
    setActionError(null);
    try {
      const result = await fn();
      await reload();
      return result;
    } catch (err) {
      setActionError(err.message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function enqueue(set, flags, message, review, identity = null) {
    const selected = identity ?? { voice_id: voiceId, baseline_version_id: baselineVersionId };
    const result = await act(() => runCatalog.enqueueGenerationJob(newJobId(), {
      config_set: set, voice_id: selected.voice_id,
      baseline_version_id: selected.baseline_version_id, flags, review,
    }));
    if (result) setNotice(result.enqueued === false ? "이미 서 있는 잡입니다." : message);
  }

  async function submitNew(event) {
    event.preventDefault();
    if (!configSet) return;
    if (!voiceId || !baselineVersionId) {
      setActionError("Voice와 Baseline 버전을 선택하세요."); return;
    }
    await enqueue(configSet, null, `${configSet} 잡을 대기열에 넣었습니다.`);
  }

  async function open(id) {
    setOpenId(id);
    setDetail(null);
    setActionError(null);
    setConfirmCancel(null);
    try {
      setDetail((await runCatalog.getGenerationJob(id)).job);
    } catch (err) {
      setActionError(err.message);
    }
  }

  function back() {
    setOpenId(null);
    setDetail(null);
    setActionError(null);
    setConfirmCancel(null);
  }

  const banner = runnerLive ? null : (
    <p className="warn-note">
      러너 오프라인 — 작업은 대기열에 남습니다.
      {newestSeen > 0 ? ` 마지막 하트비트 ${fmtDate(new Date(newestSeen).toISOString())}.` : " 하트비트를 한 번도 받지 못했습니다."}
      {" "}운영자 기계에서 러너를 켜야 잡이 줄어듭니다.
    </p>
  );

  if (error && !data) return <main className="catalog"><p className="error-note">{error}</p></main>;
  if (!data) return <main className="catalog"><p className="assist">불러오는 중…</p></main>;

  if (openId) {
    return (
      <JobDetail
        job={detail} jobId={openId} busy={busy} banner={banner}
        error={actionError} notice={notice} runnerLive={runnerLive}
        busyRuns={busyRuns} confirmCancel={confirmCancel} setConfirmCancel={setConfirmCancel}
        onBack={back}
        onResume={(flags, message, review) => enqueue(detail?.config_set, flags, message, review, {
          voice_id: detail?.voice_id, baseline_version_id: detail?.baseline_version_id,
        })}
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
    <main className="catalog">
      <div className="catalog-head">
        <h2>생성 잡 ({jobs.length})</h2>
        <span className={`badge ${runnerLive ? "status-running" : "status-none"}`}>
          러너 {runners.length}대{runnerLive ? " 살아 있음" : " 응답 없음"}
        </span>
      </div>

      {banner}
      {error && <p className="error-note">{error}</p>}
      {actionError && <p className="error-note">{actionError}</p>}
      {notice && <p className="assist">{notice}</p>}

      <form className="job-new" onSubmit={submitNew}>
        <span className="field-label">설정 세트</span>
        <select value={configSet} disabled={!configSets.length || busy}
          onChange={(event) => setConfigSet(event.target.value)}>
          {configSets.length === 0 && <option value="">—</option>}
          {configSets.map((set) => <option key={set} value={set}>{set}</option>)}
        </select>
        <span className="field-label">Voice</span>
        <select value={voiceId} disabled={busy} onChange={(event) => setVoiceId(event.target.value)}>
          {voiceOptions.map((voice) => <option key={voice.id} value={voice.id}>{voice.name}</option>)}
        </select>
        <span className="field-label">Baseline 버전</span>
        <select value={baselineVersionId} disabled={busy} onChange={(event) => setBaselineVersionId(event.target.value)}>
          {(voiceDetail?.baselines ?? []).map((baseline) => (
            <option key={baseline.id} value={baseline.id}>v{baseline.version} · {baseline.provider_reference_id}</option>
          ))}
        </select>
        <button type="submit" className="primary-button small" disabled={!configSets.length || !baselineVersionId || busy}>
          새 잡 넣기
        </button>
        {configSets.length === 0 && (
          <span className="assist">
            고를 세트가 없습니다 — 세트 목록은 러너가 하트비트로 신고하는 것이라
            러너가 한 번도 붙지 않으면 화면이 알 수 없습니다.
          </span>
        )}
      </form>

      {runners.length > 0 && (
        <table className="table">
          <thead><tr><th>러너</th><th>마지막 하트비트</th><th>맡은 세트</th></tr></thead>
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
      )}

      {groups.map((group) => (
        <section className="job-group" key={group.runId ?? "__pending__"}>
          <h3>
            {group.runId ?? "런 없음 — 아직 시작하지 않은 잡"}
            {group.runId && busyRuns.has(group.runId) && <span className="badge status-running">진행 중</span>}
          </h3>
          <table className="table">
            <thead><tr><th>상태</th><th>세트</th><th>플래그</th><th>러너</th><th>생성</th><th>갱신</th></tr></thead>
            <tbody>
              {group.jobs.map((job) => (
                <tr key={job.id} className="row-link" onClick={() => open(job.id)}>
                  <td>
                    <span className={`badge status-${job.status}`}>{STATUS_LABEL[job.status] ?? job.status}</span>
                    {job.cancel_requested && !["cancelled", "done", "failed"].includes(job.status)
                      && <span className="badge">취소 요청됨</span>}
                  </td>
                  <td>{job.config_set}</td>
                  <td className="cell-cues">{flagSummary(job.flags)}</td>
                  <td>{job.runner_id ?? "—"}</td>
                  <td>{fmtDate(job.created_at)}</td>
                  <td>{fmtDate(job.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}

      {jobs.length === 0 && <p className="assist">잡이 없습니다.</p>}
    </main>
  );
}

/** 잡 하나 — 진행 상황과 멈춘 자리의 답. */
function JobDetail({
  job, jobId, busy, banner, error, notice, runnerLive, busyRuns,
  confirmCancel, setConfirmCancel, onBack, onResume, onCancel,
}) {
  if (!job) {
    return (
      <main className="catalog">
        <div className="catalog-head">
          <button type="button" className="ghost-button" onClick={onBack}>← 목록</button>
          <h2>{jobId}</h2>
        </div>
        {error ? <p className="error-note">{error}</p> : <p className="assist">불러오는 중…</p>}
      </main>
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
  const cancellable = ACTIVE.has(job.status) && !job.cancel_requested;
  const resumable = Boolean(runId) && !runBusy && !busy;
  // awaiting_user 두 종류 중 클립 검토 쪽인지 — 나머지는 후보 선택이다.
  const clipReview = job.status === "awaiting_user" && state.review?.stage === "clips";

  return (
    <main className="catalog">
      <div className="catalog-head">
        <button type="button" className="ghost-button" onClick={onBack}>← 목록</button>
        <h2>{job.config_set}</h2>
        <span className={`badge status-${job.status}`}>{STATUS_LABEL[job.status] ?? job.status}</span>
        {job.cancel_requested && <span className="badge">취소 요청됨</span>}
      </div>

      {banner}
      {error && <p className="error-note">{error}</p>}
      {notice && <p className="assist">{notice}</p>}

      <dl className="metrics run-facts">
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

      {budgetKeys.length > 0 && (
        <table className="table">
          <thead><tr><th>예산</th><th>사용</th><th>상한</th></tr></thead>
          <tbody>
            {budgetKeys.map((key) => (
              <tr key={key}>
                <td>{key}</td>
                <td>{budget[key] ?? 0}</td>
                <td>{caps[key] ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {emotions.length > 0 && (
        <table className="table">
          <thead><tr><th>감정 축</th><th>시도</th><th>TTS 호출</th><th>통과 클립</th></tr></thead>
          <tbody>
            {emotions.map(([axis, info]) => (
              <tr key={axis}>
                <td>{axis}</td>
                <td>{info?.attempts ?? "—"}</td>
                <td>{info?.tts_used ?? "—"}</td>
                <td>{Array.isArray(info?.passed_clips) ? info.passed_clips.length : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {job.status === "awaiting_user" && (
        <section className="job-await">
          <h3>사람이 답할 차례</h3>
          {state.note && <pre className="log-tail">{state.note}</pre>}
          {clipReview && (
            <ClipReviewPanel
              state={state} runId={runId} resumable={resumable} onResume={onResume}
            />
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
                      <h4>후보 {index}</h4>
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
                        onClick={() => onResume(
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
                onClick={() => onResume({ resume: runId, auto_select: true }, "자동 선택으로 재개하는 잡을 넣었습니다.")}>
                자동 선택으로 재개
              </button>
            </div>
          )}
          {runBusy && <p className="assist">이 런을 재개하는 잡이 이미 대기·실행 중이라 재개를 막았습니다.</p>}
          {!runId && <p className="assist">런 ID가 아직 없어 재개할 수 없습니다.</p>}
        </section>
      )}

      {["needs_attention", "failed"].includes(job.status) && runId && (
        <section className="job-await">
          <h3>재개</h3>
          <p className="assist">
            멈춘 자리부터 다시 돕니다. 진짜 상태는 운영자 기계의 state.json이고 여기 보이는 것은 그 마지막 사본입니다.
          </p>
          <div className="catalog-actions">
            <button type="button" className="primary-button small" disabled={!resumable}
              onClick={() => onResume({ resume: runId }, `런 ${runId}을 재개하는 잡을 넣었습니다.`)}>
              재개
            </button>
          </div>
          {runBusy && <p className="assist">이 런을 재개하는 잡이 이미 대기·실행 중이라 재개를 막았습니다.</p>}
        </section>
      )}

      {cancellable && (
        // 확인 줄은 queued와 그 밖의 상태에서 다른 문장을 띄운다.
        <section className="danger-zone">
          {confirmCancel === job.id ? (
            <>
              <span className="error-note">
                {job.status === "queued"
                  ? "대기 중인 잡을 여기서 끝냅니다."
                  : "취소를 요청합니다 — 러너가 다음 체크포인트에서 접습니다. 즉시 멈추지 않습니다."}
              </span>
              <button type="button" className="primary-button small" disabled={busy}
                onClick={() => onCancel(job.id)}>취소한다</button>
              <button type="button" className="ghost-button" onClick={() => setConfirmCancel(null)}>그만두기</button>
            </>
          ) : (
            <button type="button" className="ghost-button" onClick={() => setConfirmCancel(job.id)}>잡 취소…</button>
          )}
        </section>
      )}

      <h3>로그 꼬리</h3>
      <pre className="log-tail">{snapshot.log_tail || "로그가 없습니다."}</pre>
    </main>
  );
}

/**
 * 클립 검토 패널 — `state.review.stage === "clips"`인 awaiting_user 잡에서 뜬다.
 *
 * 결정의 단위는 클립이고 기본값은 승인이다. 제출하면 축마다
 * `{ approved, rejected, resample? }`를 만들어 재개 잡의 `review.decisions`에 싣는다.
 * 설계: docs/BACKOFFICE-UI.md §7
 */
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
    onResume(
      { resume: runId },
      "클립 결정을 실어 재개하는 잡을 넣었습니다.",
      { decisions },
    );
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
        <section className="job-group" key={axis}>
          <h4>
            {axis} — 미결 {clips.length}개
            {approvedSoFar > 0 && ` (이전 승인 ${approvedSoFar}개)`}
          </h4>
          <div className="candidate-grid">
            {clips.map((clip) => {
              const isRejected = Boolean(rejected[axis]?.[clip.id]);
              return (
                <div className="candidate-card" key={clip.id}>
                  <h4>{clip.id}</h4>
                  {clip.object_key && (
                    <audio controls preload="none" src={runCatalog.objectUrl(clip.object_key)} />
                  )}
                  <dl className="metrics">
                    <div><dt>cosine</dt><dd>{typeof clip.cosine === "number" ? clip.cosine.toFixed(4) : "—"}</dd></div>
                    <div><dt>길이</dt><dd>{typeof clip.duration_s === "number" ? `${clip.duration_s.toFixed(1)}s` : "—"}</dd></div>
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
        </section>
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
