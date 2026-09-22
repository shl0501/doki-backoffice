// 모든 화면의 머리 — 위치(breadcrumb)·제목(h1)·상태 배지·오른쪽 동작.
// "← 목록" 버튼 대신 위치 줄의 앞 단계를 누르면 그 단계로 돌아간다. 돌아갈 곳이 이름으로 보인다.
// 설계: docs/BACKOFFICE-UI.md §1
export default function PageHeader({ crumbs = [], title, badge = null, actions = null, children = null }) {
  return (
    <header className="page-head">
      {crumbs.length > 0 && (
        <nav className="crumbs" aria-label="위치">
          {crumbs.map((crumb, index) => (
            <span key={index} className="crumb-item">
              {crumb.onClick
                ? <button type="button" className="crumb" onClick={crumb.onClick}>{crumb.label}</button>
                : <span className="crumb current">{crumb.label}</span>}
              {index < crumbs.length - 1 && <span className="crumb-sep" aria-hidden="true">›</span>}
            </span>
          ))}
        </nav>
      )}
      <div className="page-title-row">
        <h1>{title}</h1>
        {badge}
        {actions && <div className="page-actions">{actions}</div>}
      </div>
      {children}
    </header>
  );
}

/** 한 화면 안의 하위 영역 탭. 탭마다 뒤에 붙는 표시(`mark`)로 사람이 할 일을 알린다. */
export function SectionTabs({ tabs, current, onSelect }) {
  return (
    <div className="section-tabs" role="tablist">
      {tabs.map((tab) => (
        <button key={tab.key} type="button" role="tab" aria-selected={current === tab.key}
          className={current === tab.key ? "active" : ""} onClick={() => onSelect(tab.key)}>
          {tab.label}
          {tab.mark ? <span className="tab-mark">{tab.mark}</span> : null}
        </button>
      ))}
    </div>
  );
}
