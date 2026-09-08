# chat DB 영속화 (§5 스키마 + §11 1~3단계) 구현 기록 (2026-08-12)

- 작업 브랜치: `feat/chat-db-persistence` (worktree `.claude/worktrees/chat-db-persistence`),
  base `d891e6f`
- 계획 정본: `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`
  (스펙 §5 DDL과의 **의도적 편차 D0~D7 표가 이 문서가 아니라 계획서에 있다**)
- 스펙 정본: `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md`
  §5(DDL)·§6(워커·트랜잭션·barrier)·§11(승격 경로 1~3단계)
- 실행 규약: 태스크마다 implementer → reviewer → (필요 시) fix round. 태스크별 진행·판정은
  `.superpowers/sdd/2026-08-12-chat-db-persistence/progress.md`(ledger)가 원장이다.

이 문서는 "무엇을 만들었는가"보다 **어떻게 이 구조에 도달했는가**를 남긴다. 코드가 왜 이렇게
갈라져 있는지(쓰기 분할, D7, 좌초 복구 분기, beat barrier)는 diff가 설명하지 못하고, 대부분이
리뷰 사이클에서 발견된 결함의 흔적이다.

## 1. 요약

| 축 | 결과 |
|---|---|
| 베이스라인(main `d891e6f`) | `uv run pytest -q` **1010 passed** / ruff 기존 에러 1건 |
| 최종(도커 없음) | `uv run pytest -q` **1111 passed, 69 skipped** |
| 최종(PG 게이트) | `RQC_DATABASE_URL=... uv run pytest -q` **1180 passed** (`-m pg`는 69 passed / 1111 deselected) |
| ruff | **기존 1건만** — `docs/character-authoring/modern-women-100-v1/validate_portfolio.py` I001(병행 세션 소유, 수정 금지). 신규 0 |
| 마이그레이션 | `alembic upgrade head` 재실행 no-op, `alembic current` = `0001_chat_schema (head)` |
| 신규 테스트 | **170개** (1180 − 1010). 전부 신규 7개 파일에 있고 기존 테스트 수는 불변 |
| 커밋 | 16개 (계획 1 + 태스크 7 + fix round 8 — Task 5만 2라운드). 이 문서 커밋이 17번째 |
| 코드 규모 | 태스크 1~7 기준 31 파일 `+9,420 / −107` (계획 문서 880행 포함) |

게이트 2종을 나눈 이유는 **도커 없는 환경에서도 전체가 통과해야 한다**는 규율 때문이다.
PG 전용 테스트는 marker `pg`이고 `RQC_DATABASE_URL`이 없으면 skip한다 — 기본 스위트의
69 skipped가 정확히 PG 게이트에서 실행되는 69개다(1111 + 69 = 1180). in-memory adapter가
**직렬형 행으로 저장**하기 때문에 기본 스위트가 serde 왕복을 이미 관통하고, PG 게이트는
SQL·트랜잭션·잠금만 검증하면 된다.

신규 테스트 분포: 포트 계약 스위트 84(두 adapter 매개화) / serde 27 / store 영속성 21 /
워커 15 / 신원·멱등 14 / PG 동시성 6 / 마이그레이션 3.

### 커밋 트레일

```text
37f11ab docs(plans): chat DB 영속화(§5+§11 1~3) 구현 계획
fa2ea97 feat(storage): §5 chat 스키마 Alembic 마이그레이션과 pg 테스트 게이트
a2a5549 fix(storage): 마이그레이션 0002 저작 경로 복구와 create_all 함정 명시
320d0b8 feat(storage): split 스냅샷 lossless 직렬화 계층
e7ca94f test(storage): meaningful_count와 positive readiness 정의 분리 고정
5590f52 feat(storage): SplitRunRepository 포트와 in-memory adapter
7352b72 test(storage): RESOLVING run의 계보 점유를 계약으로 고정
90b00d2 feat(storage): PostgreSQL split run repository
eb5e94f fix(storage): 저장소 쓰기 분할과 claim 잠금 범위(D7) 교정
51b6287 feat(poc): PocRunStore를 SplitRunRepository로 영속화
1a13442 fix(poc): 계보 점유 400 매핑과 좌초된 proposal 복구
5b82e2c fix(poc): 15턴 무제안 경로의 좌초된 정산도 복구
c8b5fc5 feat(poc): X-User-Id 소유 검증과 clientMessageId 멱등
a07f4f5 feat(poc): FINAL 턴 clientMessageId 멱등 (record_completion 확장)
0074765 feat(worker): assessment outbox 폴링 워커와 final barrier
5735436 fix(worker): beat 해석에도 assessment barrier를 건다
```

## 2. 무엇이 들어갔나

- **§5 스키마**: `schema.py`(SQLAlchemy Core)가 단일 DDL 정본이고 Alembic `0001`은 그것을
  `metadata.create_all`로 부른다. 11개 테이블(`quest_sessions`·`chapter_runs`·
  `dialogue_turns`·`turn_assessments`·`relationship_events`·`topic_events`·
  `objective_events`·`chapter_run_aggregate`·`final_proposals`·`settlements`·
  `assessment_jobs`), partial unique index 2종(`uq_chapter_runs_open`,
  `uq_dialogue_turns_client_msg`).
- **lossless serde**: `SplitChapterSnapshot` ↔ 행. 게이트는 `==` 등가가 아니라 **장부
  digest byte-동일**이다(정산 judge가 digest를 검사하므로). 왕복 후 다시 직렬화한 결과가
  같아야 하는 고정점(fixpoint)까지 테스트가 고정한다.
- **포트 + 두 adapter**: `SplitRunRepository`(Protocol) + in-memory + PostgreSQL.
  계약 스위트 하나를 두 adapter로 매개화해 "in-memory에서만 되는 의미"를 원천 차단했다.
- **`PocRunStore` 영속화**: 재기동 생존, carryover 계보 재구성(`pass_archive`는 저장하지 않고
  COMPLETED+PASS run의 재수화 스냅샷에서 재조립), 좌초 상태 파생 복구 3종.
- **소유·멱등(§11-2)**: `X-User-Id`(부재 시 `local-dev-user`), 소유자 불일치는 **존재 은닉
  404**. `clientMessageId`는 NORMAL·FINAL 양 경로 멱등.
- **outbox + 워커(§11-3)**: `assessment_jobs` + `chat_worker`(claim/lease/backoff/FAILED,
  `--once`, SIGTERM graceful) + `RQC_ASSESSMENT_MODE=enqueue` + final·beat 양쪽 barrier.

도메인·`application/split_runtime.py`·정산 로직은 한 줄도 바뀌지 않았다(스펙 §11-7).

## 3. 스펙 §5 DDL과의 편차 (요약 — 정본은 계획 문서)

| # | 편차 | 한 줄 이유 |
|---|---|---|
| D0 | 모든 id는 `uuid`가 아니라 `text`(`run_<hex12>` 유지, 앱이 발급) | id 포맷 변경이 DTO·프론트·전 테스트에 파급. uuid 전환은 별도 결정 |
| D1 | `relationship_events.kind`에 `'TURN'` 추가(턴당 seq=0 envelope 행) | evidence 0건 턴도 record가 존재 — envelope 없이 contiguous 재구성 불가 |
| D2 | `topic_events.payload jsonb` 추가 | 스펙 컬럼만으로 `TopicEventRecord` 재구성 불가 |
| D3 | `settlements.payload jsonb` 추가 | metrics 블록·reason_codes·completion_action·target_stage가 스펙 컬럼에 없음 |
| D4 | `chapter_run_aggregate.recent_turn_reasons jsonb` 추가 | novelty decay 입력. 파생 대신 저장 — rules 버전이 창 크기를 바꿔도 과거 run 재수화가 안전 |
| D5 | `dialogue_turns`에 `beat_id`·`beat_candidate_id` 추가 | `BeatResolution` 재구성 |
| D6 | `objective_events.payload` 확장 + `event_type = "{actor}/{act}:{activity}"` | 스펙 컬럼만으로 record 재구성 불가. 표기는 `completion_events`와 일치 |
| D7 | claim이 `FOR UPDATE OF j SKIP LOCKED`(스펙 verbatim SQL에서 한 토큰) | 조인된 `chapter_runs` 행까지 잠그면 같은 run의 **모든** 잡이 skip돼 barrier drain 중 빈 배치(liveness). 잡 행 잠금은 유지되므로 이중 배달은 없음 |

D7만 구현 중(Task 4 리뷰)에 추가됐고, D0~D6은 계획 저작 시점에 확정됐다.

## 4. 리뷰 사이클이 잡아낸 것

전 태스크에서 리뷰가 **Critical 0**이었지만 Important는 9건 나왔고(Task 4와 Task 5가 각각
2건), 그 9건이 지금 코드 구조의 대부분을 설명한다.

### 4.1 Task 1 — `0001`은 "그 시점 스키마"가 아니다

`0001`이 live `schema.py`를 바인딩해 `create_all`한다. DDL 이중화를 피한 계획 결정이라
유지했지만, 그 대가로 **0001은 과거를 재현하지 않는다** — schema.py가 바뀌면 0001의 산출도
바뀐다. 0002부터는 손작성해야 하며, 그러려면 `migrations/script.py.mako`가 필요한데 그것이
빠져 있었다(fix round: mako 추가 + 함정 주석).

### 4.2 Task 2 — `meaningful_count`가 두 뜻을 가지고 있었다

aggregate의 `meaningful_count`가 정산 judge의 readiness 입력(**positive** meaningful 턴)과
다른데 그 차이가 아무 테스트로도 고정돼 있지 않았다. 판정: 컬럼은 engine-meaningful 카운트를
유지하고, **비양성 meaningful 턴**이 있는 시나리오로 `meaningful_count`와
`distinct_positive_reasons`가 서로 갈라지는 것을 테스트가 고정한다. 양방향 드리프트가 각각
실패하는 것까지 재리뷰에서 확인했다.

### 4.3 Task 3 — 계보 점유는 ACTIVE만이 아니다

`uq_chapter_runs_open`은 `ACTIVE`와 `RESOLVING`을 함께 막는데 계약 테스트는 ACTIVE 절반만
고정하고 있었다. RESOLVING run이 있는 계보에 새 run을 만들면 `OpenRunExists`임을 계약으로
추가했다(fix round). 이 규칙이 Task 5에서 다시 등장한다.

### 4.4 Task 4 — 쓰기 분할과 D7 (가장 구조적인 교정)

두 건이 한 fix round에서 해소됐고, 지금 포트 docstring에 "쓰기 분할"로 남아 있는 규약이
여기서 나왔다.

1. **잠금이 다른 두 경로가 같은 컬럼을 썼다.** `record_assessment`가 `after`의
   `run_fields.status`를 CAS 없이 기록해서, 워커가 stale `before`를 들고 오면
   `RESOLVING → ACTIVE` 역전이 가능했다(= barrier가 열려버리는 결함 클래스). 교정:
   `record_assessment`는 **커서 전용**(`turn_assessments` 행, 이벤트 행, 자기 CAS 아래
   aggregate, `chapter_runs.assessed_through_turn`)이고 `status`·`current_turn_no`·
   `state_version`을 건드리지 않는다. 전이 메서드는 그 반대로 aggregate를 쓰지 않고
   state_version CAS 아래 `status`·`current_turn_no`만 쓴다. `assessed_through_turn`은
   **오직 `record_assessment`만** 전진시킨다. 부수 효과로 두 경로의 ABBA 잠금 순서 위험도
   사라졌다.
2. **claim이 run 행까지 잠갔다**(D7). 스펙 verbatim SQL의 `FOR UPDATE`는 잠글 테이블을
   지정하지 않아 조인된 `chapter_runs`도 잠근다 → 그 run에 CAS가 떠 있으면 `SKIP LOCKED`가
   그 run의 모든 잡을 건너뛴다. 하필 final barrier drain 중에 빈 배치가 나온다. `OF j`로
   범위를 좁혔고, 3rd-connection 동시성 테스트로 진위를 확인했다.

### 4.5 Task 5 — DB가 기존 테스트의 허구를 드러냈다 + 좌초 복구

착수 직후 기존 테스트 1개가 `uq_chapter_runs_open`에 걸려 BLOCKED됐다. 그 테스트는 ACTIVE
run에 `pass_archive`를 날조하고 같은 계보에 open run을 2개 두는 setup이었다 — in-memory
시절엔 아무도 막지 않던 상태다. **프로덕션에 관용 분기를 넣는 대신 테스트 setup을 실제 PASS
완주로 고쳤다**(단언 0 변경). 이어진 fix round 2회:

- **계보 점유가 503으로 둔갑**: carryover 재생성이 `OpenRunExists`를 그대로 올려 서버 오류처럼
  보였다 → open-lineage 검사 + `ValueError` 번역으로 400(도메인 오류)으로 내렸다.
- **좌초 복구 3종**: final 경로는 `record_settlement` → `record_completion` 2-write다.
  가운데서 죽으면 run은 `RESOLVING` + proposal 있음 + settlement 없음으로 남아 영구 409였다.
  파생 재시도로 settle을 재실행하게 했고, 재리뷰가 **형제 결함**을 찾아냈다 — 15턴 무제안
  경로는 proposal이 없어 그 분기가 커버하지 못한다(별도 분기 필요, fix round 2). 지금
  `tests/test_poc_store_persistence.py`의 좌초 복구 테스트 3개
  (`proposal_without_a_settlement_write`, `turn_limit_without_a_settlement_write`,
  `turn_limit_strand_via_the_pending_assessment_retry`)가 이 세 입구를 고정한다.

### 4.6 Task 6 — FINAL 멱등은 "이중 정산 불가"로 충분하지 않다

`clientMessageId` 재요청 시 NORMAL 턴은 저장된 결과를 재반환했지만 FINAL 턴은 그 경로가
없었다(이중 정산은 어차피 불가능했으나, 스펙 §4.1의 "저장된 결과 재반환"은 미충족).
구현자가 포트 확장 없이 우회하지 않고 에스컬레이션했고, fix round에서 `record_completion`에
`client_message_id`를 추가했다 — 종단 턴의 `dialogue_turns` 행은 완료 차분이 쓰므로 멱등 키도
거기서 받는 것이 맞다. 양 adapter에서 "조용한 덮어쓰기 없음"을 실증했다.

### 4.7 Task 7 — barrier는 final에만 있으면 안 된다

enqueue 모드에서 **beat 해석에 barrier가 없었다**. 챕터 2 `SHOW_BEGINS`는 선택 창이 4턴,
트리거가 5턴이라 사용자가 assessor(2~4초)보다 빨리 치면 창이 projection되기 전에 beat가
`DEFAULT_PICK`으로 **영구 고정**된다(pin은 forward-only라 늦게 온 선택은 버려진다). 드문
레이스가 아니라 그 모드의 상시 경로다. fix round에서 final barrier를 재사용하고
`PocFinalBarrierTimeout.turn_unchanged`를 계약으로 확장했다.

- final barrier(`turnUnchanged: false`) — proposal은 이미 내구적이고 run은 RESOLVING이라
  재요청이 barrier부터 재개한다.
- beat barrier(`turnUnchanged: true`) — 아무것도 커밋되지 않았고 beat도 고정되지 않았다.
  같은 메시지를 다시 보내면 된다.

## 5. 알려진 제한

ledger의 deferred minor 중 **다음 작업에 영향을 주는 것**만 옮긴다. 전체 목록은
`.superpowers/sdd/2026-08-12-chat-db-persistence/progress.md`.

### 5.1 스키마·데이터 정합

1. **`ChapterStatus.ABANDONED` vs CHECK `'ABORTED'`** — 도메인 enum과 스키마 CHECK의 철자가
   다르다. 현재 어떤 경로도 이 상태를 쓰지 않아 잠복이지만, run-abort를 도입하는 순간
   IntegrityError로 터진다. 게다가 `_cas`·`_update_aggregate`·`record_assessment`의 UPDATE
   경로는 IntegrityError를 포트 예외로 매핑하지 않아 raw 예외가 새어 나간다 — 두 결함은
   결합해서 발현한다. **run-abort 저작 시 CHECK와 enum을 함께 고칠 것.**
2. **D0(uuid 미사용)** — 스펙은 `uuid`, 구현은 `text`다. 앱이 `run_<hex12>`를 발급하는 현행
   포맷을 유지했다. uuid 전환은 DTO·프론트·전 테스트에 파급하므로 별도 결정 사안이다.
3. **`settlements.axes_snapshot`은 정산 시점 사본이 아니다** — 현재 상태의 axes를 쓴다.
   재수화는 aggregate를 읽으므로 런타임 정확성에는 무영향이지만, 이 컬럼으로 분석 쿼리를
   짜면 틀린다.
4. `migrations/script.py.mako`는 stock이라 생성되는 revision이 ruff 7건을 위반한다 — 0002
   저작 시 `ruff check --fix` 1회. `compose.yaml`의 postgres는 volume이 없어 컨테이너를
   지우면 데이터가 사라진다(테스트용 의도).

### 5.2 운영 신호 공백

5. **FAILED 잡 메트릭이 없다.** `pending_assessment_stats`는 PENDING만 센다(backoff 대기
   포함). 잡이 `max_attempts`를 소진해 FAILED가 되면 그 run은 barrier에서 영원히 막히고
   클라이언트는 10초 timeout + `retryable: true`를 무한히 받는다. 정책 자체는 스펙 §6
   ("조용한 오판정 없음")대로지만 **운영자가 이 상태를 볼 지표가 하나도 없다.** beat barrier가
   추가되면서 FAILED가 막는 범위는 더 넓어졌다(일반 턴도 wedge). 다음 관측 작업의 1순위.
6. **에러 코드 하나를 두 barrier가 겸용** — `FINAL_BARRIER_TIMEOUT`은 final·beat 양쪽이 쓰고
   구분은 `turnUnchanged`뿐이다. 로그·알람을 code로만 집계하면 두 원인이 섞인다.
7. **`SplitRepositoryError`가 HTTP 400으로 표면화** — 낙관 잠금 패배와 DB 다운이 같은 코드로
   나간다. 매핑 세분화 후보.
8. beat barrier는 run이 아직 ACTIVE라서 claim의 **RESOLVING 우선** 혜택을 못 받는다. 큐가
   깊으면 일반 턴이 뒤에서 기다린다.

### 5.3 코드 부채

9. **어댑터 간 ~60행 verbatim 중복**(키 함수·상수). 공유 모듈로 추출할 후보다. 계약 스위트가
   두 adapter를 같은 케이스로 돌리므로 **외부 행동이 달라지는 drift는 잡히지만**, 외부에서
   같아 보이는 내부 표현의 갈라짐은 잡히지 않는다.
10. `OPEN_STATUSES`가 3개 모듈에 중복돼 있고 한쪽은 enum 멤버, 한쪽은 `.value` 문자열이라
    교차 import하면 조용히 불일치한다.
11. `list_runs`·`carryover_options`의 N+1 load(POC 허용 범위), `record_assessment`의
    singleton-insert 잔존 경로(현재 미도달).

### 5.4 인라인 모드 잔존 — §11-3의 부분 이행

12. **인라인이 여전히 기본값**이다(`RQC_ASSESSMENT_MODE=inline`). POC UI가 턴 응답의
    reaction 즉시 표시에 의존하고, enqueue 모드에서는 reaction이 생략되고 `relationship`이
    마지막 assessed 턴 기준이 되기 때문이다. 스펙 §11-3의 "assessment 인라인 호출 제거"는
    따라서 **부분 이행**이고, 완전 제거는 조합 모듈 단계(§11-5)에서 UI 계약과 함께 한다.
    enqueue 모드는 DB가 필수이며 `RQC_DATABASE_URL` 없이 켜면 기동을 거부한다(조용한 강등
    금지).
13. **인라인 모드의 마지막 턴 assessment는 여전히 내구적이지 않다.** `pending_assessment`
    재시도는 프로세스 로컬이라 재기동 시 그 턴 assessment가 유실된다 — outbox가 해소하는
    결함 클래스인데, outbox가 기본값이 아니므로 기본 경로에는 남아 있다.
14. **enqueue 모드에서 프론트 미대응 2건**(`apps/poc-web`, 이 브랜치 수정 금지 대상):
    ① barrier timeout(503)에서 입력이 복원되지 않는다 — `ChatPage.tsx`는
    `GENERATION_FAILED`에만 `setInput(text)`을 한다. `turnUnchanged: true`인 beat barrier는
    같은 메시지 재전송이 정답인데 사용자가 다시 타이핑해야 한다. ② 503 본문에 `message`
    필드가 없어 배너가 `res.statusText` fallback으로 떨어진다(원인 없는 배너). enqueue가
    기본값이 아니라 아직 사용자에게 도달하지 않은 결함이다.

### 5.5 멱등·신원의 경계

15. 같은 `clientMessageId` + **다른 본문**이면 옛 응답을 재생한다(본문 지문 비교 없음).
    관례상 409가 맞지만 POC에서는 재생으로 뒀다. 15턴 소진 경로의 중복 요청은 저장된 행이
    없어 여전히 409다(구조 한계).
16. `user_id` 기본값이 fail-open(`local-dev-user`)이고 빈 문자열 헤더도 같은 값으로 붕괴한다.
    실제 identity를 붙일 때 **기본값을 없애고 필수 인자로 전환**할 것.

## 6. 다음 단계

- 스펙 §11-4(**emotion 스키마 v2**)가 다음 단계다. `dialogue_turns.emotion` 컬럼은 이미
  있고 항상 NULL이다 — chat·tts·video 3자 어휘 합의(§12 안건 1) 전에는 발급하지 않는다.
- §11-5(조합 모듈·앱 표면)와 §11-6(문장 스트리밍)은 **§12 팀 합의 대기**다. 인라인 모드
  완전 제거(§5.4-12)와 프론트 대응(§5.4-14)이 5단계에 묶여 있다.
- 관측 쪽에서 합의 없이 바로 할 수 있는 것은 §5.2-5(FAILED 잡 지표)다. 지금은 막힌 run을
  볼 방법이 없다.

## 7. 최종 리뷰 fix wave (2026-08-12, base `ba7cea9`)

전 태스크 완료 뒤의 whole-branch 리뷰가 태스크 단위 리뷰에서 안 보이던 3건을 냈다. 셋 다
**태스크 경계를 가로지르는 상호작용**이라 개별 태스크 리뷰가 잡을 수 없던 종류다.

### 7.1 Critical — 인접 턴 동시 처리가 projection을 영구 좌초시킨다

`record_assessment`의 CAS가 `assessed_through_turn` 하나만 봤다. 그런데 out-of-order 제출
(N−1이 없는 상태의 턴 N)은 **저장만 되고 커서를 옮기지 않으므로 아무의 CAS도 무효화하지
않는다**. 워커 A(N−1)와 B(N)가 각각 load_run한 뒤 B가 먼저 쓰면, A의 낡은 스냅샷은 CAS를
통과해 N−1만 투영하고 끝난다 — N은 durable한데 미투영이고 잡은 둘 다 DONE이라 아무도 다시
투영하지 않는다. barrier 직전 턴이면 그 run은 영구 wedge다.

수정: 두 어댑터의 CAS에 **저장된 제출 수 == `len(before.assessment_submissions)`**를 추가
(제출은 run당 append-only이고 `before ⊆ 저장분`이므로 개수 일치 ⇔ 집합 일치). PG는 aggregate
UPDATE **뒤에** COUNT한다 — 그 행 잠금이 같은 run의 기록자를 직렬화하므로 검사 자체가 경합
없이 읽힌다. 불일치면 `ConcurrentRunUpdate`이고 아무것도 남기지 않는다(PG는 트랜잭션 안에서
던져 롤백). 그러면 워커의 기존 `MAX_CURSOR_RETRIES` 재로드 루프가 그대로 복구 경로가 된다 —
새 스냅샷 위에서 다시 얹으면 두 턴이 한꺼번에 투영된다. provider 재호출도 attempts 증가도 없다.

고정: 계약 스위트에 정확한 interleave 재생(양 어댑터), 워커 `_record` 루프 3케이스(사전 저장
단락 / `ConflictingAssessment` → FAILED / CAS 재시도), 2-워커 PG 테스트(4회 반복). 변이 검증 —
CAS 추가분만 되돌리면 계약 테스트가 양 어댑터에서 실패하고 좌초 증상이 그대로 재현된다
(`assessed_through_turn = 1`, durable 제출 `[1, 2]`, 미투영 `[2]`). 2-워커 PG 테스트도 4회 중
3회 실패한다(경합 타이밍 의존).

### 7.2 Important — 좌초한 run이 운영상 보이지 않는다 (§5.2-5 해소)

`pending_assessment_stats`가 PENDING만 세고 워커 로그도 `pending > 0`일 때만 남겼다. FAILED
잡은 그 run의 커서를 영원히 세워 두는데도 적체 0으로 보였다. 포트를 `(pending, failed,
oldest_pending_age)`로 확장하고(양 어댑터 + 워커 로그 + 계약 테스트) 로그 조건을
`pending > 0 OR failed > 0`으로 바꿨다. 컨트롤러 승인된 additive 포트 변경이다.

### 7.3 Important — 인라인 모드의 커밋 후 실패가 `turnUnchanged: true`로 거짓 보고된다

`commit_turn` **뒤에** `record_assessment`가 저장 실패하면 `SplitRepositoryError`가 앱의
`(ValueError, RuntimeError)` 핸들러로 떨어져 `turnUnchanged: true`인 400이 됐다 — 턴은 이미
durable하므로 거짓이고, provider 실패 경로와 달리 `PendingAssessment` 마커도 없어 그 턴의
assessment는 그대로 유실됐다. 앱 핸들러를 넓히는 대신 저장소 호출부에서 잡는다: 마커를
남기고(다음 send가 재시도 — `record_assessment`는 같은 payload에 멱등이라 절반 기록도 안전)
`PocGenerationFailure(stage="ASSESSMENT_PERSISTENCE", turn_unchanged=False)`로 올린다. 기존
502 매핑이 `turnUnchanged`를 그대로 싣는다.

### 7.4 게이트

| 게이트 | 결과 |
|---|---|
| `uv run pytest -q` | **1116 passed, 74 skipped** |
| `RQC_DATABASE_URL=... uv run pytest -q` | **1190 passed** |
| `uv run ruff check .` | 기존 1건만(`docs/character-authoring/...` I001). 신규 0 |
