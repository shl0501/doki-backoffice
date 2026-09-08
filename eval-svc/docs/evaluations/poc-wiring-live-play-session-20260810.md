# POC 실배선 · 첫 라이브 유저 테스트 · 난이도 로드맵 (2026-08-09 밤 ~ 08-10)

- 작업 위치: 메인 체크아웃(main) + `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover`
- 테스트: 세션 시작 **685 passed** (r5 병합 직후 main) → 종료 **797 passed** (+112)
- 시작 시점 문서: `persona-r5-phase3-live-and-control-20260809.md` (직전 세션 인수인계)
- 함께 보기: `session-handoff-20260810.md`(다음 세션 진입점),
  `poc-live-user-test-20260810.md`(테스트 일지),
  `poc-first-live-play-router-recall-20260810.md`(라우터 진단 정본),
  `../superpowers/plans/2026-08-10-difficulty-attraction-roadmap.md`(다음 작업 정본)

이 문서는 결론만 적지 않는다. **무엇이 문제였고, 왜 그게 문제이며, 무슨 근거로 그렇게
판단했고, 어떻게 고쳤는지**를 순서대로 남긴다. 판단이 뒤집힌 지점도 그대로 적는다.

---

## 0. 이 세션의 궤적

```
잔무 정리(A1~A3 수정·병합)  →  journey 평가 보류 결정  →  차세대 Golden 보존
                                        ↓
사용자 결정: "POC를 구현 마무리하자" → 브레인스토밍(r5 고정·계보형 carryover)
                                        ↓
스펙 → 계획 → subagent-driven 7 task 구현 → 최종 리뷰(Critical 1건) → main 병합
                                        ↓
첫 라이브 유저 테스트 13판  →  특이점 6건  →  난이도·기류 로드맵 확정
                                        ↓
계획표·차세대 Golden까지 main 병합  →  인수인계 문서
```

전환점이 둘이다. ① journey를 접고 챕터별 평가로 일원화한 결정이 A5를 결정 불요로
해소했고, ② POC를 r5로 완성하자는 결정이 라이브 테스트를 가능하게 해 이 세션의 가장
값진 발견들(라우터 recall, 난이도 실태, 축 실태)을 만들었다.

---

## 1. 잔무 — 관측 결함 4건 수정 (A1~A3, exit code)

### 문제

전 세션이 남긴 미수정 결함: journey CLI가 item 실패에도 `COMPLETED`를 찍고(A1),
`remoteDatasetRunId`가 null이며(A2), `run-some-date-live` 기본 label이 Ch3 프롬프트가
없는 곳을 가리켰다(A3).

### 해결과 뒤집힌 판단

subagent-driven으로 수정(각 task 리뷰 게이트). **A2의 인수인계 가설("getattr 속성명
오류")은 구현자 조사로 반증됐다** — 속성명은 원래 맞았고, 진짜 원인은 ① 테스트 fake가
속성 자체를 안 가졌고 ② SDK가 실패 item을 `item_results`에서 조용히 떨어뜨려 전부
실패하면 `dataset_run_id`가 정당하게 None이라는 것(SDK 4.14.2 `client.py:2833-2862`
실측, DatasetRun은 원격에 실존). 수정은 정직한 출력으로: `COMPLETED_WITH_ERRORS` +
성공/실패 카운트 + 비-0 exit code(최종 리뷰 지적으로 추가).

### 수치

685 → 691 passed. main 병합 완료.

## 2. 결정 — journey hosted experiment 평가 보류

### 문제

A5(environment가 `sdk-experiment`로 덮임)를 조사하니 SDK 4.14.2가 experiment span의
environment를 **무조건 강제**했다(`client.py:2979-2987`, `propagation.py:534-540` —
우리의 `propagate_attributes(environment="evaluation")`를 폐기, 실증 재현). 지원되는
override가 없다.

### 판단

monkeypatch(사설 상수 2개) 대신 **journey를 hosted experiment로 평가하는 경로 자체를
보류**(사용자 결정). 챕터별 평가로 일원화 — LLM judge를 도입해도 최종은 사람 확인이
따르므로 hosted 비교 뷰 부재는 수용. 파생: A5 결정 불요 해소, A4는 실험 B용 gateway
스레딩으로 축소. 기록: `persona-r5-langfuse-readiness-20260809.md` §6.2.

## 3. 차세대 Golden 보존

fix/judge-report-wire에 미커밋으로 있던 확장 Golden 90개(v5.4/v0.3)·왕복 Golden
90개(v5.5/v0.4)·왕복 스키마·로더 확장(+2,739줄)을 보존 커밋했다(**채택 아님** — loader
pin은 v5.3.1/v0.2.0 유지). `docs/research/`(홍차 유튜브 분석)는 재배포 권리가 없어
.gitignore 처리(로컬 보관). 세션 말미에 main으로 병합 — 충돌 2파일은 main의 per-turn
trace 구조와 왕복 계약 관측을 결합해 해소, 797 passed로 검증.

## 4. POC 실배선 — 3챕터 실플레이

### 결정 (브레인스토밍)

1. **persona r5 고정** — 사용자가 직접 플레이해 본 결과 r5가 더 나았고 modular 구조가
   캐릭터 확장에 유리. r4 전환 기능은 만들지 않음.
2. R1·R2 품질 회귀는 이번 범위에서 수정하지 않음.
3. **carryover는 계보(lineage) 단위 선택형** — `resolve_character_context`가 단일
   `quest_session_id`·정확한 predecessor 순서를 강제하므로 개별 archive가 아니라
   계보를 고른다. 기본은 기억 없음.
4. 프롬프트는 로컬 컴파일(원격 의존 0, byte-parity는 기존 테스트가 보증).

### 구현 (subagent-driven, 7 task)

| Task | 내용 | fix round |
| --- | --- | --- |
| 1 | 챕터 카탈로그(시작 상태 Golden pin 고정) | 0 |
| 2 | 생성 조립(`PocPipelineFactory`, env 지연 로딩) | 0 |
| 3 | 계보 모델(PASS archive, carryover 자격) | 1 (turnCount 주석) |
| 4 | 일반 턴 실배선 + 단계별 실패 보상 | 1 (**import 시점 env 접근** + meeting_context 테스트) |
| 5 | Ch2 beat + 실제 final + app 계약 | 1 (**계획 결함** — 아래) |
| 6 | front 세션 선택 UI (+구 테마 `EVENING_WALK` 잔재 교정) | 0 |
| 7 | 실 pipeline 3챕터 수용 테스트(고의 파괴로 비공허 검증) | 0 |

**계획 결함 1건**: 계획이 "ch1 `_response_context` verbatim 복사"를 지시했는데 ch1
전용 dict라 ch2/ch3의 PASS act(`ACCEPT`)에서 KeyError — 구현자가 지시를 따르되 정직하게
보고했고, 컨트롤러 판정(스펙이 계획 문언에 우선)으로 챕터별 resolver + 챕터별 parity
테스트로 정정했다. ch3 소스는 `some_date_chapter_live.py:53-65`와 byte 일치 검증.

**최종 브랜치 리뷰가 잡은 Critical**: 세 생성 호출부가 `SplitOutputInvalidAfterRepair`만
잡아 **provider 전송 오류(429/timeout)가 보상 경로를 전부 우회** — assessment 구멍은
영구 미정산, final 단계 오류는 PASS archive 파괴(리뷰어가 오프라인 재현). 스펙 자체가
전송 오류를 상정하지 않은 명세 결함이었고, 스펙 정정과 함께 수정했다. **실플레이 전에
잡혀서 라이브 테스트가 무사했다.**

### 수치

691 → 746 passed, npm build clean. 16 커밋 fast-forward 병합(`25eec01`).

## 5. 첫 라이브 유저 테스트 — 이 세션의 핵심

13판(Ch1 4, Ch2 6, Ch3 2, 완주 12), provider 호출 약 330회. **전체 여정(ch1→ch2→ch3
기억 승계, DATING 도달)이 사람 자유 플레이로 처음 완주됐다.** 특이점 상세는 테스트
일지가 정본이며, 여기서는 판단의 흐름만 남긴다.

1. **라우터 recall 3클래스 (fixture 6건)** — 완주 8판이 15턴 HOLD로 죽은 뒤 정산
   메트릭을 읽으니 전부 요구치 초과였고, 원인은 종결 발화의 라우팅 실패였다. ① Ch1
   `$` 앵커(제안 뒤 완충 문장 3/3 미스), ② Ch2 어휘 갭("좋아서/마음에 들다/보고 싶다",
   "술 한잔 하실래요"), ③ Ch3 '반하다' 부재. **Golden 대본은 전부 happy-path 문형이라
   이 결함을 못 드러냈다** — 대본 검증의 사각을 사람 플레이가 첫날 노출.
2. **난이도는 그라디언트** — PASS 여유율 Ch1 2.5~3배 / Ch2 1.5배 / Ch3 1.2배(사유
   정확히 경계). "너무 쉽다"는 Ch1 국소 현상. 반사실(라우터 수정 가정)로 자유 플레이
   분포는 **PASS 7 / FAIL 5 / HOLD 0** — 협조 플레이에 근접 실패 경험이 없다.
3. **4축 전부 정산 미사용, 축은 사유 분포의 그림자** — 친밀 폭주(부정 사유 부재),
   신뢰 협조 7판 중 5판 +0, 부정 어휘 1개(LARGE)뿐. 고백 수락 판의 attraction +0.
4. **뒤집힌 판단 (기록)**: attraction "천장 ~50"이라는 초기 표현은 ch3 몰빵 판(50→66)
   으로 반증됐다 — 정확한 프레임은 **챕터당 +15~19 상승 폭**.
5. **부정 방어는 실작동** — blocker 3종 발동, trust 30→7, blocker 상태 확언 DECLINE,
   prerequisite 게이트 실사례. 난이도 문제는 협조 플레이 무저항에 국한.
6. **R4('그쪽') 누적 7회로 구조적 확정** — 최악의 위치(수락 대사) 포함. R2('오빠')
   0/6 미재현, R1(화계) 미발현 — 시나리오 의존/확률적 추정으로 하향.
7. **플레이 데이터 프라이버시 원칙 수립** — 외설적 플레이 판 원본은 미보존(집계만),
   미push tip이라 amend로 git 이력에서도 제거. PASS·정중 판 8건은 JSON 보존.

## 6. 난이도·기류 로드맵 확정

사용자 목표: **통과는 쉽지 않게(리트라이 루프) + 젊은 남녀의 기류 포착.** 리뷰를 거쳐
원칙 4개(HOLD 밴드 채우기 / 유보·거절의 결말 대사 / 판정 품질 우선 / 기류=왕복+타이밍)와
실행 5단계(라우터 → 스윕 → 어휘·매트릭스 → 문턱·축 요건·HOLD 결말 → 장부 은닉)로
고정했다. 정본은 로드맵 문서. Ch3 attraction OR 경로의 안전 경계(서윤 취약 공개 유지 +
blocker 우선)는 몰빵+선 넘기 판이 정확히 막힌 실측으로 검증됐다.

---

## 7. 이 세션이 증명하지 못한 것

정직하게 남긴다.

1. **라우터 수정 효과** — 진단·fixture만 확보, 수정은 미착수(승인 대기).
2. **ch2·ch3 성공 수치 분포** — 자유 플레이 n=1씩. Golden PASS 스윕(308콜)은 승인 대기.
3. **기류 어휘의 판정 가능성** — assessor가 플러팅 왕복을 안정적으로 판정할 수 있는지
   미검증(v3 후보 A/B 필요).
4. **난이도 문턱 수치** — 6~7/3은 가설이다. 스윕 분포 없이는 확정 불가.
5. **R1·R2의 재현 조건** — 미재현이 "해소"를 뜻하지 않는다. 발현 조건 미규명.
6. **단일 플레이어 편향** — 13판 전부 개발자 본인. 분산은 시뮬레이션 하네스나 추가
   플레이어가 필요하다.
7. **실험 B(carryover 효과)** — 여전히 미실시. r5의 핵심 가치는 아직 미측정.

## 8. 알게 된 것 (다음 작업자용)

1. **대본 검증은 라우터의 happy-path를 벗어나지 못한다.** Golden은 라우터가 잡는
   문형으로 저작되므로 라우터 결함을 구조적으로 못 본다. 자유 플레이(사람이든
   시뮬레이션이든)가 라우터·표현 다양성 검증의 유일한 수단이다.
2. **라우팅 실패는 PASS만 뺏는 게 아니라 결말을 뺏는다.** FAIL도 거절 대사라는 서사적
   결말을 받아야 한다 — 결말은 판정의 UI다. 무제안 HOLD의 결말 부재도 같은 문제.
3. **축 수치를 게이트로 쓰려면 사유-축 매트릭스부터 리밸런싱해야 한다.** 축은 독립
   관측치가 아니라 사유별 후보 축 편중 × 축 1개 선택 × 부정 어휘 1개의 그림자다.
4. **verbatim 복사 지시는 챕터 계약 차이를 못 본다.** 계획이 코드를 지정할 때 그
   코드가 챕터 전용인지 확인하라(Task 5 계획 결함). 구현자가 지시와 실상의 충돌을
   침묵 수정하지 않고 보고한 것이 정정을 가능하게 했다.
5. **스펙의 실패 처리 절은 provider 전송 오류를 명시해야 한다.** repair 실패만 상정한
   스펙이 Critical의 뿌리였다. 보상 경로는 `SplitOutputInvalidAfterRepair`와
   `AuthorClientError`를 동일하게 다룬다.
6. **in-memory 플레이 데이터는 run 종료 즉시 덤프하라.** ch1 PASS 원본을 누락했다가
   후속 확인에서 복구했다. 서버 재시작이 전부 지운다.
7. **플레이 데이터는 개인 데이터다.** 원본 보존 여부는 플레이어가 정하고, 평가에
   필요한 것은 집계 수치만으로 충분할 수 있다.

## 9. 회귀 후보·fixture

| # | 종류 | 내용 | 근거 |
| --- | --- | --- | --- |
| F1~F3 | 라우터 fixture | Ch1 `$` 앵커 미스 실발화 3건 | 라우터 문서 §2 |
| F4~F5 | 라우터 fixture | Ch2 어휘 갭 실발화 2건 | 라우터 문서 §8 |
| F6 | 라우터 fixture | Ch3 '반하다' 고백 1건 | 테스트 일지 추가 판 절 |
| R4 | 품질 회귀 | '그쪽' 누적 7회 — 호칭 규범 부재(profile 스키마) | 테스트 일지 특이점 4 |
| — | 코드 park | `_retry_pending_assessment` 4번째 call site 전송 오류 400 오분류(상태 무손상) | 최종 리뷰 잔여 |

## 10. 검증

```bash
uv run pytest -q          # 797 passed (시작 685 → +112)
uv run ruff check .       # All checks passed
cd apps/poc-web && npm run build   # 0 type errors
```

- main 종료 시점: `cef285d` (POC 16커밋 + 문서 8커밋 + 차세대 Golden 병합 포함)
- 병합 완료 브랜치: `codex/persona-r5-carryover`, `feat/poc-live-play`,
  `fix/judge-report-wire`, `fix/r5-eval-observability`. 미병합:
  `codex/character-authoring-modern-cast`(캐스트 회수 브랜치, placeholder 분리 전 대기)
- 원격 영향: Langfuse 원격 read/write **0건**. provider 호출은 라이브 플레이 약 330회
  (사용자 승인 하)뿐이다.
- 커밋·병합은 모두 사용자 지시로 수행. push 없음.
