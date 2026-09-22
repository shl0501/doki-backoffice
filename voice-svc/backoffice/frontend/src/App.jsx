// 앱 골격 — 제작실(Studio, 백오피스 API 중계 → 제품 API) · Voice 관리(Voices, 백오피스 API) · 런 카탈로그(Runs → Blind·Scores)
// · 생성 잡(GenerationJobs). 상태 하나로 화면을 고른다.
// 설계: docs/BACKOFFICE-UI.md §1
import { useState } from "react";
import Studio from "./views/Studio.jsx";
import Voices from "./views/Voices.jsx";
import Runs from "./views/Runs.jsx";
import Blind from "./views/Blind.jsx";
import Scores from "./views/Scores.jsx";
import GenerationJobs from "./views/GenerationJobs.jsx";

// 탭 하나("런 기록")를 공유하는 화면 이름들.
const RUN_VIEWS = ["runs", "blind", "scores"];

export default function App() {
  // {name:"studio"} | {name:"actors"} | {name:"runs"} | {name:"blind",id} | {name:"scores",id} | {name:"generation"}
  const [view, setView] = useState({ name: "studio" });

  return (
    <>
      <nav className="app-nav">
        <button type="button" className={view.name === "studio" ? "active" : ""}
          onClick={() => setView({ name: "studio" })}>제작실</button>
        <button type="button" className={view.name === "actors" ? "active" : ""}
          onClick={() => setView({ name: "actors" })}>Voice 관리</button>
        <button type="button" className={RUN_VIEWS.includes(view.name) ? "active" : ""}
          onClick={() => setView({ name: "runs" })}>런 기록</button>
        <button type="button" className={view.name === "generation" ? "active" : ""}
          onClick={() => setView({ name: "generation" })}>생성</button>
      </nav>
      {view.name === "studio" && <Studio />}
      {view.name === "actors" && <Voices />}
      {view.name === "runs" && <Runs onOpenBlind={(id) => setView({ name: "blind", id })} onOpenScores={(id) => setView({ name: "scores", id })} />}
      {view.name === "blind" && <Blind runId={view.id} onBack={() => setView({ name: "runs" })} />}
      {view.name === "scores" && <Scores runId={view.id} onBack={() => setView({ name: "runs" })} />}
      {view.name === "generation" && <GenerationJobs />}
    </>
  );
}
