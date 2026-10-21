// Voice 상세 — 제작 순서대로 하위 영역을 나눈다: 개요(baseline) → 감정 정의 → 후보 만들기 → 후보 검수 → 발행.
// 탭 옆 표시가 사람이 할 일을 알린다(발행 전송 대기). 범위를 정하는 값(평가 문장·baseline
// 선택·초안에 담을 후보)은 영역을 넘나들므로 여기 둔다. 설계: docs/BACKOFFICE-UI.md §5
import { useCallback, useEffect, useMemo, useState } from "react";
import { runCatalog } from "../../api/runCatalog.js";
import PageHeader, { SectionTabs } from "../../components/PageHeader.jsx";
import { publicationLabel } from "./labels.js";
import VoiceProduction from "./VoiceProduction.jsx";
import { VoiceCandidates, VoiceEmotions, VoiceOverview, VoicePublish } from "./VoiceSections.jsx";

const SECTIONS = [
  { key: "overview", label: "개요" },
  { key: "emotions", label: "감정 정의" },
  { key: "production", label: "후보 만들기" },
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
  const [jobs, setJobs] = useState([]);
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

  // 폐기된 감정 클론 잡의 이력 — 새 잡이 서지 않으므로 폴링하지 않고 열 때·닫은 뒤에만 읽는다.
  const reloadJobs = useCallback(async () => {
    try {
      const { jobs: all } = await runCatalog.listGenerationJobs(100);
      setJobs(all.filter((job) => job.voice_id === voiceId));
      setJobsError(null);
    } catch (err) { setJobsError(err.message); }
  }, [voiceId]);
  useEffect(() => { reloadJobs(); }, [reloadJobs]);

  const pending = useMemo(() => (voice?.publications ?? []).find((entry) => entry.status === "pending") ?? null, [voice]);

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
    mark: entry.key === "publish" && pending ? "●" : null,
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
      {current.key === "production" && (
        <VoiceProduction {...shared} jobs={jobs} jobsError={jobsError} jobId={jobId}
          onOpenJob={(id) => goSection("production", { jobId: id })} reloadJobs={reloadJobs}
          onReview={() => goSection("candidates")} />
      )}
      {current.key === "candidates" && (
        <VoiceCandidates {...shared} baselineId={baselineId} setBaselineId={setBaselineId}
          selectedModels={selectedModels} setSelectedModels={setSelectedModels}
          onOpenJob={(id) => goSection("production", { jobId: id })} onPublish={() => goSection("publish")} />
      )}
      {current.key === "publish" && (
        <VoicePublish {...shared} pending={pending} baselineId={baselineId} selectedModels={selectedModels}
          onPick={() => goSection("candidates")} />
      )}
    </main>
  );
}
