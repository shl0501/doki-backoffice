# 세션 인수인계 (2026-08-10)

- 기준: main `573b436`, `uv run pytest -q` **797 passed**, ruff clean
- 이 문서는 새 세션의 진입점이다. CLAUDE.md는 2026-08-06 기준이라 이 문서와 아래
  정본들이 최신 상태를 우선한다.

## 새 세션 읽기 순서

1. 이 문서
2. `docs/superpowers/plans/2026-08-10-difficulty-attraction-roadmap.md` — **다음 작업의 정본**
3. `docs/evaluations/poc-live-user-test-20260810.md` — 라이브 테스트 특이점 6건
4. (필요 시) `docs/evaluations/poc-first-live-play-router-recall-20260810.md` — 라우터
   진단 상세와 fixture 실발화

## 오늘까지 완료된 것

1. **POC 실배선 완성·병합** — 3챕터 실플레이 가능(r5 고정, 계보형 carryover, 실제
   dialogue/assessor/final, Ch2 beat, 단계별 실패 보상). 스펙
   `docs/superpowers/specs/2026-08-09-poc-live-play-r5-carryover-design.md`.
   실행: `uv run uvicorn relationship_quest_chat.poc_api.app:app --port 8010`
   (`--reload` 금지 — in-memory 세션·계보가 지워짐) + `apps/poc-web`에서
   `VITE_API_BASE_URL=http://127.0.0.1:8010 npm run dev`.
2. **첫 라이브 유저 테스트 12판** — 전체 여정(ch1→ch2→ch3, 기억 승계, DATING) 사람
   클리어. 특이점: 라우터 recall 3클래스(fixture 6건), 난이도 그라디언트(Ch1 무저항),
   4축 정산 미사용·매핑 편중, R4('그쪽') 7회 구조적 확정, 부정 방어 실작동.
   PASS/정중 판 전사는 `docs/evaluations/poc-first-live-play-20260810/`에 보존
   (외설 판 원본은 사용자 요청으로 미보존 — 집계만).
3. **난이도·기류 로드맵 확정** — 사용자 목표: 통과는 쉽지 않게(리트라이 루프) +
   젊은 남녀의 기류 포착. 5단계 실행 순서는 로드맵 문서가 정본.
4. **차세대 Golden 병합** — 확장 90(v5.4/v0.3)·왕복 90(v5.5/v0.4)이 main에 있음.
   **채택(현행 전환)은 미결** — loader pin은 여전히 v5.3.1/v0.2.0. r4 pin이므로
   r5 채택 시 왕복판 캐릭터 기준 발화 재검토 필요. 채택 판단은 로드맵 4단계(문턱
   결정)와 한 사이클로 묶는다.
5. **journey hosted experiment 평가 보류** (readiness 문서 §6.2) — 챕터별 평가로
   일원화, A5 해소, A4는 실험 B용 gateway 스레딩으로 축소.

## 다음 작업 (로드맵 5단계 — 정본은 로드맵 문서)

| # | 단계 | 상태 |
| --- | --- | --- |
| 1 | 라우터 수정 (3클래스 + fixture 6건, TDD) | **승인 대기 — 첫 착수 후보** |
| 2 | ch2·ch3 Golden PASS 스윕 (base 308콜/상한 616) | 비용 승인 대기 |
| 3 | 기류 어휘 + 사유-축 매트릭스 리밸런싱 (assessor v3 A/B) | 미착수 |
| 4 | 문턱·축 요건 + HOLD 결말 + 차세대 Golden 채택 (버전 범프) | 미착수 |
| 5 | 장부 은닉 (제품 UI) | Phase 5 |

별도 트랙: 실험 B(r5 carryover A/B — 선행 배선: journey 러너에 langfuse_gateway
스레딩), R1~R4 profile 수정(호칭 규범·FLEXIBLE 화계 — 로드맵 3~4단계에 흡수 가능),
P1 사람 리뷰(annotation queue 14건), POC placeholder 분리(캐릭터 N명 확장 전 필수 —
회수된 캐스트 자료는 `codex/character-authoring-modern-cast` 브랜치).

## 대기 중 결정

1. 라우터 수정 착수 (권고: 즉시 — 모든 난이도 실험의 전제)
2. Golden PASS 스윕 308콜 승인
3. f404 백업(`~/.codex/f404-uncommitted-backup-20260809.tar.gz`, 17M) 처분
4. merged 브랜치 삭제 여부 (`codex/persona-r5-carryover`, `feat/poc-live-play`,
   `fix/judge-report-wire`, `fix/r5-eval-observability` — 전부 main에 병합됨)

## 함정·주의 (이 세션에서 확인된 것)

- POC는 in-memory — 서버 재시작 시 세션·계보 소멸. 플레이 기록은 run 종료 즉시
  `GET /v1/runs/{id}` 덤프로 보존할 것.
- 라우터 확장은 fixture 없이 regex를 넓히지 않는다 — 실발화 6건이 라우터 문서에 있음.
- `SCORE_CATALOG_VERSION` 인상 금지, versioned 자산 제자리 수정 금지 등 기존
  CLAUDE.md §9·§10 규칙은 그대로 유효.
- POC의 `_retry_pending_assessment` 4번째 call site는 전송 오류 시 400 오분류(상태
  무손상, park됨) — 2줄 후속 수정 후보.
