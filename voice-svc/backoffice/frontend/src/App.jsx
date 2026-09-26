// 앱 골격 — 상단 탭 셋: 제작실(Studio) · Voice(제작 원장·생성 잡) · 평가(런·블라인드·채점).
// 라우터 없이 view 객체 하나로 화면을 고른다. 각 탭 안의 깊이(목록 → 상세 → 하위 영역)도 이 객체에 있어서
// 위치 줄(breadcrumb)이 그대로 되돌아갈 수 있다. 탭을 누르면 언제나 그 탭의 첫 화면(목록)으로 간다.
// 설계: docs/BACKOFFICE-UI.md §1
import { useEffect, useState } from "react";
import Studio from "./views/Studio.jsx";
import VoicesHub from "./views/voices/VoicesHub.jsx";
import Evaluation from "./views/eval/Evaluation.jsx";

// view: {tab:"studio"} | {tab:"voices", voiceId?, section?, jobId?, create?, scripts?, language?} | {tab:"eval", runId?, sub?}
const TABS = [
  { key: "studio", label: "제작실" },
  { key: "voices", label: "Voice" },
  { key: "eval", label: "평가" },
];

function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("theme", next); } catch { /* 저장 못 해도 이번 창에는 적용된다 */ }
}

export default function App() {
  const [view, setView] = useState({ tab: "studio" });

  // 제작실만 하단 재생 바가 있어 body 아래 여백이 필요하다 — CSS 가 이 값으로 가른다.
  useEffect(() => { document.body.dataset.tab = view.tab; }, [view.tab]);
  useEffect(() => { window.scrollTo(0, 0); }, [view]);

  return (
    <>
      <nav className="app-nav" aria-label="화면">
        <div className="app-nav-inner">
          {TABS.map((tab) => (
            <button key={tab.key} type="button" className={view.tab === tab.key ? "active" : ""}
              aria-current={view.tab === tab.key ? "page" : undefined}
              onClick={() => setView({ tab: tab.key })}>
              {tab.label}
            </button>
          ))}
          <span className="app-nav-spacer" />
          <button className="icon-button" type="button" aria-label="밝은 화면과 어두운 화면 전환" title="테마 전환" onClick={toggleTheme}>◐</button>
        </div>
      </nav>
      {view.tab === "studio" && <Studio />}
      {view.tab === "voices" && <VoicesHub view={view} go={setView} />}
      {view.tab === "eval" && <Evaluation view={view} go={setView} />}
    </>
  );
}
