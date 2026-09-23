// Voice 상세 — 제작 순서대로 하위 영역을 나눈다: 개요(baseline) → 감정 정의 → 생성 잡 → 후보 검수 → 발행.
// 탭 옆 표시가 사람이 할 일을 알린다(사람 대기 잡, 발행 전송 대기). 범위를 정하는 값(평가 문장·baseline
// 선택·초안에 담을 후보)은 영역을 넘나들므로 여기 둔다. 설계: docs/BACKOFFICE-UI.md §5
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import PageHeader, { SectionTabs } from "../../components/PageHeader.jsx";
import VoiceJobs from "./VoiceJobs.jsx";
import { publicationLabel } from "./labels.js";
import { VoiceCandidates, VoiceEmotions, VoiceOverview, VoicePublish } from "./VoiceSections.jsx";

const POLL_MS = 5000;
const SECTIONS = [
  { key: "overview", label: "개요" },
  { key: "emotions", label: "감정 정의" },
  { key: "jobs", label: "생성 잡" },
  { key: "candidates", label: "후보 검수" },
  { key: "publish", label: "발행" },
];

function baselineAfterReload(next, current) {
  if (next.draft?.baseline_id) return next.draft.baseline_id;
  if (current && next.baselines.some((baseline) => baseline.id === current)) return current;
  return next.baselines[0]?.id ?? "";
}

export default function VoiceDetail({ voiceId, section, jobId, go }) {
  const [voice, setVoice] = useState(null);
  const [error, setError] = useState(null);
  const [note, setNote] = useState(null);
  const [baselineId, setBaselineId] = useState("");
  const [selectedModels, setSelectedModels] = useState([]);
  const [evaluationText, setEvaluationText] = useState("안녕하세요. 목소리를 확인합니다.");
  const [jobsData, setJobsData] = useState({ jobs: [], runners: [] });
  const [jobsError, setJobsError] = useState(null);

  const reload = useCallback(async () => {
    try {
      const next = await runCatalog.getVoice(voiceId);
      setVoice(next);
      setBaselineId((current) => baselineAfterReload(next, current));
      setSelectedModels(next.draft?.emotions?.map((entry) => entry.emotion_model_id) ?? []);
      setError(null);
    } catch (err) { setError(err.message); }
  }, [voiceId]);
  useEffect(() => { reload(); }, [reload]);

  // 잡은 이 화면 어디서든 폴링한다 — 탭 표시(사람 대기)와 후보 등록(잡이 끝나면 원장이 바뀐다)에 쓴다.
  const statusSignature = useRef("");
  const reloadJobs = useCallback(async () => {
    try {
      const { jobs, runners } = await runCatalog.listGenerationJobs(100);
      const mine = jobs.filter((job) => job.voice_id === voiceId);
      setJobsData({ jobs: mine, runners });
      setJobsError(null);
      const signature = mine.map((job) => `${job.id}:${job.status}`).join(",");
      if (statusSignature.current && signature !== statusSignature.current) reload();
      statusSignature.current = signature;
    } catch (err) { setJobsError(err.message); }
  }, [voiceId, reload]);
  useEffect(() => {
    reloadJobs();
    const timer = setInterval(reloadJobs, POLL_MS);
    return () => clearInterval(timer);
  }, [reloadJobs]);

  const pending = useMemo(() => (voice?.publications ?? []).find((entry) => entry.status === "pending") ?? null, [voice]);
  const awaitingCount = jobsData.jobs.filter((job) => job.status === "awaiting_user").length;

  async function act(work, message) {
    try { await work(); setNote(message); setError(null); await reload(); }
    catch (err) { setError(err.message); await reload(); }
  }
  // 삭제는 act() 를 못 쓴다 — 성공하면 이 Voice 를 다시 읽을 수 없어 reload 가 404 만 띄운다. 목록으로
  // 돌아가며 결과 문장을 들고 간다. 실패하면 Voice 는 살아 있으니 reload 가 맞다.
  async function remove(work) {
    try { const note = await work(); go({ tab: "voices", note }); }
    catch (err) { setError(err.message); await reload(); }
  }
  async function listen(target) {
    try {
      const blob = await runCatalog.auditionVoice(voiceId, { text: evaluationText, ...target });
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.addEventListener("ended", () => URL.revokeObjectURL(url), { once: true });
      await audio.play();
      setError(null);
    } catch (err) { setError(err.message); }
  }

  const goSection = (key, extra = {}) => { setNote(null); go({ tab: "voices", voiceId, section: key, ...extra }); };
  const current = SECTIONS.find((entry) => entry.key === section) ?? SECTIONS[0];
  const tabs = SECTIONS.map((entry) => ({
    ...entry,
    mark: entry.key === "jobs" && awaitingCount ? `● ${awaitingCount}`
      : entry.key === "publish" && pending ? "●" : null,
  }));
  const crumbs = [
    { label: "Voice", onClick: () => go({ tab: "voices" }) },
    { label: voice?.name ?? "…", onClick: section === "overview" && !jobId ? undefined : () => goSection("overview") },
    ...(current.key === "overview" ? [] : [{ label: current.label, onClick: jobId ? () => goSection(current.key) : undefined }]),
    ...(jobId ? [{ label: "잡" }] : []),
  ];

  if (!voice) {
    return (
      <main className="catalog">
        <PageHeader crumbs={[{ label: "Voice", onClick: () => go({ tab: "voices" }) }]} title="…" />
        {error ? <p className="error-note">{error}</p> : <p className="assist">불러오는 중…</p>}
      </main>
    );
  }

  const published = voice.published;
  const shared = { voice, voiceId, act, listen, evaluationText, setEvaluationText };
  return (
    <main className="catalog">
      <PageHeader crumbs={crumbs} title={voice.name}
        badge={(
          <span className="badge status-none">
            {publicationLabel[voice.publication_status] ?? voice.publication_status}
            {published ? ` · v${published.version}` : " · 발행 전"}
          </span>
        )} />
      <SectionTabs tabs={tabs} current={current.key} onSelect={(key) => goSection(key)} />
      {error && <p className="error-note">{error}</p>}
      {note && <p className="assist">{note}</p>}

      {current.key === "overview" && <VoiceOverview {...shared} go={go} remove={remove} />}
      {current.key === "emotions" && <VoiceEmotions {...shared} />}
      {current.key === "jobs" && (
        <VoiceJobs voice={voice} jobs={jobsData.jobs} runners={jobsData.runners} loadError={jobsError}
          jobId={jobId} onOpen={(id) => goSection("jobs", { jobId: id })} reloadJobs={reloadJobs} />
      )}
      {current.key === "candidates" && (
        <VoiceCandidates {...shared} baselineId={baselineId} setBaselineId={setBaselineId}
          selectedModels={selectedModels} setSelectedModels={setSelectedModels}
          onOpenJob={(id) => goSection("jobs", { jobId: id })} onPublish={() => goSection("publish")} />
      )}
      {current.key === "publish" && (
        <VoicePublish {...shared} pending={pending} baselineId={baselineId} selectedModels={selectedModels}
          onPick={() => goSection("candidates")} />
      )}
    </main>
  );
}
