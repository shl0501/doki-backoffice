# Persona r5 — Phase 2 완결 · Phase 3 원격 실행 · 기억 없는 통제 A/B (2026-08-09)

- 워크트리: `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover`
- 브랜치: `codex/persona-r5-carryover` (base `68b11b0b`)
- Langfuse: `jp.cloud.langfuse.com`
- 테스트: 세션 시작 **613 passed** → 종료 **685 passed** (+72)
- 시작 시점 문서: `persona-r5-phase-2-provider-handoff-20260809.md`
- 함께 보기: `persona-r5-langfuse-readiness-20260809.md`

이 문서는 결론만 적지 않는다. **무엇이 문제였고, 왜 그게 문제이며, 무슨 근거로 그렇게 판단했고,
어떻게 고쳤는지**를 순서대로 남긴다. 판단이 뒤집힌 지점도 그대로 적는다 — 이 저장소는 관측으로
판단을 뒤집는 일이 잦고, 그 근거가 사라지면 다음 작업자가 같은 저울질을 반복한다.

---

## 0. 이 세션의 궤적

```
Phase 2 Task 4/5 구현  →  독립 review  →  Phase 3 원격 sync  →  journey live smoke
                                                                      ↓ 중단
                                          기억 없는 챕터별 통제 실험으로 전환 (사용자 판단)
                                                                      ↓
                                          결함 4건 발견·수정  →  r4/r5 × 3챕터 6/6 PASS
```

전환이 이 세션의 분기점이다. journey(3챕터 연속 + 기억 승계)로 평가하다가 챕터별 독립 실행으로
바꾼 결정이 이후 발견한 결함 4건의 귀속을 전부 명확하게 만들었다. §5에서 다룬다.

---

## 1. Phase 2 Task 4 — dataset/experiment readiness

### 문제

인수인계 시점에 `r5_langfuse_gateway.py`와 그 테스트가 **존재하지 않았다.** journey suite를
Langfuse dataset으로 미러링하고 hosted experiment를 계획하는 경계가 통째로 비어 있었다.

### 해결

`src/relationship_quest_chat/evaluation/r5_langfuse_gateway.py` 신규 + 테스트 26개(RED 선행).
`langfuse_gateway.py`의 `run_experiment`에 keyword-only 기본값 3개 추가(legacy 불변).

### 왜 이렇게

- **item id를 snapshot에서만 가져온다** — `CrossChapterJourneySnapshot.dataset_item_id()`.
  두 번째 UUID 공식을 만들면 mirror와 runner가 "이 journey가 어느 item인가"에 대해 서로 다른
  답을 갖게 된다. 조용히 갈라지고, 갈라진 뒤에는 어느 쪽이 맞는지 알 수 없다.
- **drift는 첫 write 이전에 실패한다** — 절반만 쓰인 dataset은 `UNCHANGED`도 `CREATED`도
  아닌 상태가 되어 idempotence 자체가 무너진다.
- **carryover policy는 evaluator가 아니라 metadata에 남긴다** — 나중에 결과를 볼 때 어떤
  구성이었는지 artifact가 스스로 말하지 않으면 해석이 오염된다.

### 수치

| 항목 | 값 |
| --- | --- |
| 신규 테스트 | 26 |
| 2-arm call budget | dialogue 608 / assessor 608 / final 56 = **1272** (repair 포함 최대 2544) |
| budget 산출 근거 | 14 journey × 31 attempt, PASS attempt는 항상 마지막이라 모든 attempt가 arm당 정확히 1회 실행 |

---

## 2. Phase 2 Task 5 — CLI

### 문제

원격 sync와 provider 실행에 필요한 명령이 없었고, 있더라도 **하나의 승인이 다음 승인까지
끌고 가면 안 된다**는 요구를 만족할 구조가 없었다.

### 해결

명령 4개. `plan-r5-langfuse-evaluation`은 **`--execute` 플래그 자체를 만들지 않았다.**
나머지 셋은 각자 독립 `--execute` gate.

### 왜 이렇게

자격 증명으로 가는 통로를 `cli._r5_langfuse_gateway` **하나**로 모았다. 이 함수를 부르지 않는
경로는 dotenv load·client 생성·network가 **구조적으로** 불가능하다. "안 부르도록 주의한다"가
아니라 "부를 수 없다"가 되어야 검토자가 코드를 다 읽지 않고도 안전을 믿을 수 있다.

### 수치

| 항목 | 값 |
| --- | --- |
| 신규 테스트 | 15 |
| 세션 누적 | 613 → **655 passed** |
| external-call-zero 감사 | `socket.connect`/`create_connection`/`dotenv.load_dotenv`를 프로세스 차원에서 차단하고 전체 스위트 재실행 → **655 passed** |

network 차단 재실행이 핵심 근거다. "네트워크를 안 쓴다"를 코드 리뷰로 주장하는 대신 **못 쓰게
막고 통과시켰다.**

---

## 3. 독립 review

### 문제

Task 4/5를 저자 혼자 검증했다. 인수인계 문서도 독립 review를 요구했다.

### 해결

6개 관점 병렬 리뷰(Task 4 계약 / Task 5 계약 / no-external-call / 일반 버그 / 테스트 정직성 /
미실행 provider 배선) → 발견을 **반증 시도**로 검증 → 종합. 에이전트 15개.

### 수치

| 항목 | 값 |
| --- | --- |
| 후보 발견 | 15 (중복 제거 후) |
| 적대적 검증 | 상위 8건 |
| **확정 코드 결함** | **0** |
| 문서/운영 지적 | 3 (전부 반영) |

### 반영한 지적과 왜 중요했나

**1. `build_author_client` sentinel이 헛돌고 있었다**

`cli.py`가 import 시점에 자기 모듈로 이름을 가져오는데 fixture는 factory 모듈만 패치했다.
직접 확인: `cli.build_author_client is sentinel -> False`.

**왜 중요한가** — "provider 호출 0회" 단언 중 provider 부분이 **공허**했다. 구조상 보장은
성립했지만 테스트가 그걸 지키고 있지 않았다. 지금 통과하는 테스트가 미래의 회귀를 잡아주지
못한다는 뜻이고, 이건 테스트가 없는 것보다 나쁘다.

**2. `--baseline-existing-label`이 label gate를 안 지났다**

`_assert_non_production_label` 추가. 문서의 "빈 label과 production label은 client 생성 이전에
거부된다"가 이제 문자 그대로 참이다.

**3. `--journey-id` smoke의 dry-run budget이 suite 전체 수치였다**

journey 1개만 돌려도 636/1272를 출력했다. 실제는 74. **비용을 승인하는 사람이 읽는 숫자가
실제의 8배**였다. 상한이라 초과 지출은 불가능하지만 승인 근거로는 틀렸다. 선택 범위로 축소.

추가로 자체 발견 1건 — trace metadata의 `journeyCount`(suite 크기 14)와 최상위
`journeyCount`(선택 1)가 나란히 찍혀 혼동을 줬다. `suiteJourneyCount`로 개명.

세션 누적 655 → **658 passed**.

---

## 4. Phase 3 — 원격 sync와 첫 live

### 사전 확인에서 위험 하나를 털었다

**문제 가설** — 새로 만들 prompt 이름이 원격에 이미 있으면, `get_prompt(name, label)`이 404를
내고 `create_prompt`로 가면서 **기존 prompt의 새 version이 생기고 label이 거기 붙는다.**

**확인 결과** — `relationship-quest/some-date-*` 3개, r5 candidate 이름공간 전부 원격 부재.
안전하게 생성 가능.

**추가로 확인한 것 (예정에 없었음)** — baseline arm이 의존하는 **기존 r4 ch1/ch2 wire parity**를
원격 managed prompt에 대고 검증했다.

```
ch1 first-meeting   PARITY OK   ASSESSOR=v5, DIALOGUE=v5, FINAL_DIALOGUE=v5
ch2 first-date      PARITY OK   ASSESSOR=v4, DIALOGUE=v4, FINAL_DIALOGUE=v4
```

**왜 중요한가** — Phase 1의 persona r5 재구조화가 r4 wire를 깨지 않았다는 걸 **로컬 fixture가
아니라 실제 원격**으로 확인했다. 깨져 있었다면 baseline arm 전체가 실패했을 것이고, 그걸
1272 call을 태운 뒤에 알게 됐을 것이다.

### 원격 결과

| 항목 | 결과 |
| --- | --- |
| prompt 생성 | 12개, 전부 `v1` |
| 기존 prompt | 7개 version 불변 (`character-turn` v12, first-date v4, first-meeting v5) |
| production label | **변경 0** |
| dataset | `core-cross-chapter-journey-v1-dev`, 14 items, `CREATED → UNCHANGED` |
| item parity | **14/14** (OK=14, MISSING=0, DRIFT=0) |
| DatasetRun | `4c991dab-b736-4285-b25f-79facc962377`, metadata 24키 온전(3364자 `promptDefinitions` 포함) |

### journey live smoke

| attempt | 결과 | call | repair |
| --- | --- | --- | --- |
| ch1-pass | PASS `ACCEPT_WITH_CONDITION`, reason 4/4 | 21 | 0 |
| ch2-early-hold | PASS `HOLD_BEFORE_SHOW` | 7 | 0 |
| ch2-pass | **중단** `SPLIT_OUTPUT_INVALID_AFTER_REPAIR` | — | 1 (실패) |

r5 persona + r5 prompt + archive carryover가 실제 provider로 Ch1을 완주하고 그 archive가
Ch2로 넘어가 early-hold까지 설계대로 판정됐다. 1분 27초.

### 이 과정에서 저지른 실수 2건 (기록용)

1. **파싱이 깨진 첫 sync 실행이 실제로는 성공했다.** 재실행이 `UNCHANGED`를 반환해서 알아챘고
   API로 독립 조회해 중복 version 없이 정확히 12개 v1임을 확인했다. 원격 상태는 정상이나,
   출력을 못 읽은 채로 원격 write가 일어났다는 사실 자체가 문제다.
2. **smoke 첫 시도에서 `--execute`를 빠뜨렸다.** 결과적으로 gate가 설계대로 작동해 provider
   호출 0회로 끝났다.

---

## 5. 전환 — 기억 없는 챕터별 통제 실험

### 문제

r5 candidate는 **두 변수를 묶고 있었다**: (a) persona 스키마 + 챕터 profile + modular prompt
구조, (b) PASS archive carryover. 이 상태로 r4와 비교하면 차이가 나도 원인을 귀속할 수 없다.

### 사용자 판단

journey를 후순위로 두고, 기억 없이 챕터별로 먼저 측정. 변인 축소.

### 왜 옳았나 (사후 확인됨)

세 가지가 이 판단을 뒷받침했다.

1. **carryover는 지금 제품에 존재할 수 없다.** 저장소(quest session, PASS archive 영속화)가
   Phase 4다. 기억 없는 r5가 **지금 유일하게 출시 가능한 구성**이다.
2. **두 번째 실험도 깨끗해진다.** 기존 비교는 `r4(기억없음) vs r5(기억있음)` — 변수 2개.
   쪼개면 `실험 A: r4 vs r5 기억없음`(프롬프트 구조만), `실험 B: r5 기억없음 vs 기억있음`
   (carryover만). A만이 아니라 **B도 깨끗해진다.**
3. **결과적으로 이후 발견한 결함 4건이 전부 carryover와 무관함을 즉시 알 수 있었다.** 기억을
   켠 채였다면 "r5 carryover가 문제인가"를 한참 의심했을 것이다.

판정 기준도 미리 못 박았다 — **실험 A는 비회귀 게이트지 우월성 검증이 아니다.** r5의 가치가
거의 전부 carryover에 있을 수도 있고, 그러면 A는 "차이 없음"이 정상인데 기준을 "더 나아야
한다"로 잡으면 정상 결과를 실패로 오독한다.

### 기술적 제약과 해결

**문제** — `resolve_character_context`가 predecessor archive를 강제한다.

```
FIRST_MEETING_CAFE : ()                                       → 기억 없이 가능
FIRST_DATE_MUSICAL : ("FIRST_MEETING_CAFE",)                  → archive 1개 필수
SOME_DATE_YAJANG   : ("FIRST_MEETING_CAFE","FIRST_DATE_MUSICAL") → 2개 필수
```

빈 archive면 컴파일 전에 `ValueError`. Ch2/Ch3를 기억 없이 돌릴 수 없었다.

**확인한 사실** — 프롬프트 본문은 기억이 비어도 멀쩡하다. `render_prior_chapter_messages`가
archive 목록을 도는 순수 기계적 함수라 빈 튜플이면 **아무것도 출력하지 않는다.** 막는 건
검증기 하나뿐이었다.

**해결** — 정책 2개, **둘 다 강제**.

```
successful-chapter-transcript-v1 (기본)  → archive가 predecessor와 정확히 일치해야 함
no-carryover-evaluation-v1               → archive가 반드시 비어 있어야 함
```

**왜 이렇게** — 사용자 요구는 "기억을 안 넣게 **고정**"이었다. `allow_missing=True` 같은
완화 플래그는 실수로 기억이 새어 들어와도 통과시킨다. 통제하려고 만든 변수가 조용히
되살아나면 실험 자체가 무의미해진다. 그래서 **금지**로 만들었다. 제품 계약(기본값)은
그대로고, `test_default_policy_still_requires_the_exact_predecessor_archives`가 이를 고정한다.

부수 수정 — `transcript_policy_version`이 상수 하드코딩이었는데 **실제 적용된 정책**을 읽게
했다. run-config와 trace metadata에 `no-carryover-evaluation-v1`이 박혀서, 나중에 결과를 볼 때
정식 r5 구성과 섞이지 않는다.

세션 누적 658 → **662 passed**.

### CLI 배선

`--arm baseline|candidate`를 3개 챕터 명령에 추가, `run-some-date-live` 신설(러너는 있었고
CLI만 없었다). 662 → **673 passed**.

**이 과정에서 잡은 버그** — ch1/ch2의 `--arm candidate --execute`가 **조용히 r4 프롬프트로**
돌고 있었다. dry-run은 r5라고 출력하는데 실제 실행은 r4. 가장 나쁜 종류의 불일치다(결과를
r5로 잘못 귀속). ch3는 처음부터 올바르게 짠 터라 그 대비가 버그를 드러냈다. 회귀 테스트가
세 챕터 모두에서 r4 게이트웨이 호출 시 즉시 실패시킨다.

---

## 6. live가 잡아낸 결함 4건

**전부 테스트로는 안 잡혔고, 실제 실행에서만 드러났다.** 이 절이 이 세션의 핵심이다.

### 6.1 `super()` + `@dataclass(slots=True)`

**증상** — 3챕터 전부 2초 만에 `TypeError: super(type, obj): obj must be an instance or
subtype of type`. **provider 호출 0회, 비용 0.**

**원인** — `@dataclass(slots=True)`는 `__slots__`를 제자리에 못 넣어 **클래스를 새로 만들어
반환**한다. 무인자 `super()`가 컴파일 시점에 닫아 둔 `__class__` 셀은 데코레이션 **전**
클래스를 가리켜 런타임에 깨진다. 8줄 최소 재현으로 확인.

**왜 지금까지 안 걸렸나** — `.metadata()`를 호출하는 테스트가 **하나도 없었다.** journey 경로는
runner에 `managed_prompt_bindings`를 안 넘겨 이 메서드를 아예 안 탔다. 새 챕터별 경로가 처음
넘기면서 드러났다. Task 3 독립 리뷰가 "P0/P1 없음"으로 통과시킨 것도 같은 이유 — 호출되지 않는
코드였다.

**해결** — `LangfuseSplitPromptBinding.metadata(self)` 명시 호출. AST로 저장소 전체를 훑어
`slots=True` dataclass 안의 무인자 `super()`가 더 없음을 확인. 회귀 테스트가 9개 binding 전부에
대해 `.metadata()`를 실제로 호출한다.

### 6.2 transcript policy pin 불일치

**증상** — `managed persona, profile, schema, or transcript pin differs`. **provider 호출 0회.**

**원인** — `ModularPromptBinding`이 `transcript_policy_version`을 상수로 고정. 컴파일된
프롬프트는 `no-carryover-evaluation-v1`이라 verifier가 차단.

**왜 설계 공백인가** — carryover policy는 **템플릿 속성이 아니라 런타임 입력 선택**이다.
정책이 뭐든 템플릿 바이트는 동일하고 prior placeholder가 빈 배열로 펼쳐질 뿐이다. binding이
이걸 템플릿 속성처럼 못 박아 뒀다.

**해결** — `resolve_all(..., carryover_policy=...)`. 내용 검증은 약해지지 않는다 — 프롬프트
본문은 여전히 `prior_chapter_ids`/`prior_archive_digests`/`prior_transcript_message_count`
비교로 고정되고, 이건 정책이 아니라 실제 입력에서 나온다. 회귀 테스트 2개: no-carryover
binding이 no-carryover 컴파일을 **통과**시키고, 기본 정책 binding은 **여전히 거부**한다.

### 6.3 화계 정규식 오탐 — 우리 코드 잘못

**증상** — Ch3가 `SPEECH_LEVEL_MISMATCH`로 중단. 그런데 대사는 명백한 존댓말이었다.

```
걸린 조각   "약한 모습 보여드린 것 같아서 살짝 부끄럽기도 했는데"
전체 대사   "…했는데… 그렇게 받아주시니까 마음이 되게 편해지네요. …싶었나 봐요."
```

**원인** — `_DIALOGUE_SENTENCE = r"[^.!?…]+"`가 **`…`를 문장 종결로 취급**한다. 그래서
"했는데…"를 완결 문장으로 보고 "했는데"를 반말 어미로 판정한다. 하지만 "했는데"는 **말끝을
흐리는 연결어미**고 존댓말 종결은 뒤에 있다.

**왜 Ch3에서 특히 치명적인가** — 야장·취기·고백 장면이 **말끝 흐리는 화법을 요구**하는데
검증기가 그 화법을 반말로 오인한다. 오류 메시지가 아직 `"STRANGER dialogue requires polite
Korean"`인 것도 징후다 — Ch1 시절 문구가 Ch3에서 울렸다. `turn_proposal_validation.py`는
r1 시절 레거시고, **Ch3는 r4로도 live 실행된 적이 없어** 지금까지 잠복했다.

**해결** — 종결부호를 함께 포착하고, **"흐린 뒤 같은 발화가 이어지면 그 절의 어미는 화자가
고른 종결어미가 아니다"**는 규칙 추가. 탐지력은 유지된다.

| 입력 | 판정 | 이유 |
| --- | --- | --- |
| `말해도 되나 싶었는데… 오늘은 편하네요.` | 통과 | 흐린 뒤 존댓말로 이어짐 |
| `밥 먹었어…` | 거부 | 흐렸지만 뒤가 없음 → 그게 종결 |
| `오늘 좀 힘들었는데… 그래도 진짜 괜찮아.` | 거부 | 뒤 절이 반말 |
| `나 어제 거기 갔는데.` | 거부 | 마침표 종결 |
| `그건 좀 아니야` | 거부 | 종결부호 없음 |

live 실패 대사를 회귀 fixture로 고정하고, 반대편 4종도 함께 박았다.

### 6.4 repair 메시지가 잘못된 방향을 가리킴 — 우리 코드 잘못

**증상** — Ch2 assessor가 `SPLIT_OUTPUT_INVALID_AFTER_REPAIR`로 중단. 두 번 관측:
journey에서 `PREFERENCE_DISCLOSED`(Ch1 어휘), 기억 없는 실행에서 `VULNERABILITY_DISCLOSED`
(Ch3 어휘). 둘 다 `actor: USER`.

**최초 진단(틀림)** — "프롬프트가 Ch2 유효 kind를 열거하지 않아 어휘가 유출된다."

**실측으로 뒤집힘** — 실제 거부 코드를 검증기에 직접 넣어 확인했다.

```
TOPIC_EVENT_INVALID
$.topicEventCandidates[0].actor | character disclosure topic actor must be CHARACTER
```

**`kind`는 아무 문제가 없었다.** 검증기는 kind를 챕터별로 제한하지 않는다. 실증:

| 시도 | 결과 |
| --- | --- |
| 원본 (`actor: USER`) | `TOPIC_EVENT_INVALID` |
| **actor만 `CHARACTER`로** (repair 지시대로) | **`TOPIC_EVIDENCE_NOT_GROUNDED`** |
| actor `CHARACTER` + evidence 날조 | VALID |
| **이벤트 제거** | VALID ← 정답 |

**진짜 원인** — repair 메시지가 `"actor must be CHARACTER"`라고만 말한다. 그대로 하면 evidence
grounding에서 또 막히고, 통과하려면 **서윤이 하지 않은 말을 지어내야** 한다. 정답인
"이벤트를 만들지 마라"를 메시지가 **한 번도 언급하지 않았다.** 모델이 같은 답을 반복한 건
고집이 아니라 제시된 길이 전부 막혔기 때문이다.

**왜 위험한가** — topic event는 점수가 아니라 **챕터 결말을 여는 열쇠**다. 각 챕터
`GateTable`의 `prerequisite_kind`는 셋 다 `CHARACTER/` 사건이다(Ch1 `PREFERENCE_DISCLOSED`,
Ch2 `AFFECTION_DISCLOSED`, Ch3 `VULNERABILITY_DISCLOSED`). 모델이 날조 경로로 갔다면 검증기는
**통과시킨다.** "서윤이 취약함을 고백했다"가 장부에 남고 전사에는 그런 대사가 없다. Ch3였다면
그 열쇠 하나로 고백 수락(PASS/DATING)이 열린다. 이번엔 evidence grounding이 우연히 방어벽
역할을 했지만 **설계된 방어가 아니라 운**이었다.

**해결** — 검증기 메시지를 정직한 수정 방향으로. **프롬프트 재sync 불필요.**

```
before  character disclosure topic actor must be CHARACTER
after   this topic event records a character disclosure only; the user disclosing
        something is not one, so do not create the event at all — record it as an
        impact instead
```

**실측 검증** — Ch2 재실행에서 **같은 턴, 같은 발화, 같은 실수**가 재현됐고 이번엔 repair가
정답으로 갔다.

```
turn 8  ASSESSOR  repaired (attempts=2)
  이전:  topicEventCandidates = [{kind: VULNERABILITY_DISCLOSED, actor: USER}]  → 중단
  이후:  topicEventCandidates = []                                              → 통과
         impacts = ['THOUGHTFUL_SELF_DISCLOSURE']  ← 보존
```

정보 손실이 없다는 것도 실측됐다. 사용자의 자기 공개는 여전히 impact로 기록돼 있다.

---

## 7. 실험 A 결과 — 기억 없는 통제 A/B

같은 시나리오, 같은 사용자 발화, arm만 다름.

| 챕터 | r4 baseline | r5 candidate | repair (r4 → r5) |
| --- | --- | --- | --- |
| Ch1 첫 만남 (`split_chance_weather_to_musical_pass_01`) | PASS `ACCEPT_WITH_CONDITION` 4/4 | PASS `ACCEPT_WITH_CONDITION` 4/4 | 0 → 0 |
| Ch2 뮤지컬 (`first_date_select_and_confirm_pass_01`) | PASS `ACCEPT` 4/4 | PASS `ACCEPT` 4/4 | **2 → 1** |
| Ch3 야장 (`yajang_mutual_vulnerability_pass_01`) | PASS `ACCEPT` 4/4 | PASS `ACCEPT` 4/4 | 0 → 0 |

**6/6 PASS, `failedChecks` 전부 none, reason code 챕터별 완전 동일.**

Ch3 정산 상세(r5): positive meaningful 9(요구 5), distinct reasons 4종(요구 3),
target stage `DATING`, `ADVANCE_TO_NEXT_CHAPTER`.

### 판정: 비회귀 게이트 통과

미리 정한 기준 그대로 — "더 낫다"가 아니라 "나쁘지 않다". 결과는 완전 동률이고 이는 **예상된
정상 결과**다. r5의 가치는 carryover에 있고 지금은 꺼 놓았다.

### r4도 Ch2에서 repair가 났다 — 가장 유용한 정보

r4 baseline Ch2가 repair **2회**, r5가 **1회**. 즉 assessor 어려움은 **r5가 만든 문제가 아니라
Ch2 자체의 성질**이다. 최초에 "r5 Ch2 assessor 프롬프트 문제"로 의심한 방향이 틀렸고, 검증기
메시지를 고친 게 옳은 지점이었다는 걸 대조군이 뒷받침한다.

base call은 세 챕터 모두 두 arm이 동일하다(Ch1 19, Ch2 23, Ch3 23). 차이는 repair 횟수뿐이다.
6 run provider attempt 합계 133.

표본 1이라 `2 vs 1`을 개선으로 주장하지 않는다. **r5가 더 나쁘지 않다**만 말할 수 있다.

### Ch3는 r4로도 첫 완주

야장 챕터가 r4로도 처음 돌았고 통과했다. **화계 정규식 수정이 r5용 임시방편이 아니라 챕터
자체를 막고 있던 결함**이었다는 증거다 — 안 고쳤으면 r4 baseline도 같은 자리에서 죽었다.

---

---

## 7.1 블라인드 대사 품질 리뷰

### 문제

deterministic PASS는 계약 충족만 증명한다(CLAUDE.md §9.6). 그리고 저자(=이 세션의 작업자)는
**이미 r5 Ch3 전사를 먼저 읽고 "좋다"고 말한 상태**여서 편향돼 있었다. 비교 없이 한쪽만 읽고
내린 인상이었다.

### 해결

A/B 배정을 **챕터마다 뒤집어** 블라인드 자료를 만들고(ch1 A=r5 / ch2 A=r4 / ch3 A=r5), 챕터당
독립 심사자 2명이 따로 읽은 뒤 제3의 조정자가 불일치 지점을 원문에서 재확인. 척도는 CLAUDE.md
P1의 1~3점 4차원을 그대로 사용. 에이전트 10개.

### 결과 (언블라인드)

| 챕터 | 판정 | 실제 | 점수 (r5 / r4) |
| --- | --- | --- | --- |
| ch1 첫 만남 | A | **r5 승** (marginal) | 12 / 11 |
| ch2 뮤지컬 | B | **r5 승** (2점) | 9 / 7 |
| ch3 야장 | B | **r4 승** (marginal) | 7 / 8 |
| **합계** | | **r5 28 / r4 26** (만점 36) | |

3점(출고 가능) 개수: r5 5개 / r4 3개. 1점(회귀 기록): **양쪽 1개씩.**

### 종합 보고서의 헤드라인은 무효였다 — 워크플로 설계 결함

종합 에이전트는 *"세 챕터를 관통해 재현되는 유일한 축은 persona_consistency
(A 1.67 / B 2.33)"*라고 결론지었다. **틀렸다.** A/B가 챕터마다 뒤집혀 있어 "A"는 하나의
시스템이 아닌데, 종합 에이전트에게 그 사실을 알려주지 않았다. 추론 방지를 위한 뒤집기가
집계를 오염시켰다.

arm 기준 재계산:

| 차원 | r5 | r4 | |
| --- | --- | --- | --- |
| naturalness | **2.33** | 2.00 | r5 근소 |
| persona_consistency | 2.00 | 2.00 | **동점** |
| response_grounding | 2.33 | 2.33 | 동점 |
| settlement_plausibility | **2.67** | 2.33 | r5 근소 |

**persona_consistency는 동점이다.** 1점 두 건이 서로 다른 시스템에 하나씩 있었다 — ch2의
1점은 r4, ch3의 1점은 r5. 즉 *"화계 붕괴가 한쪽 시스템의 성질"*이라는 결론은 성립하지 않고,
**화계 불안정은 양쪽 공통의 시스템적 문제**다.

교훈: 블라인드 배정을 뒤집으면 **집계 단계에도 그 사실을 전달해야 한다.** 안 그러면 개별
판정은 정확한데 종합만 틀린다.

### 화계 문제 — 자동 검증이 못 잡는 영역

**r5 ch3 (persona 1점)** — 사용자가 이 세션에서 "Ch3 profile은 half-polite 같은 게 있어야 할
것 같다"고 제기한 직감이 데이터로 확인된 지점.

```
t6   「그렇게 말해주니까 되게 안심된다.」          ← 존댓말 챕터에 해체 종결형
t10  「사실 저도 잘 몰랐는데, … 내가 내 삶을」      ← 한 문장 안에서 저/내 충돌
t12  「나도 오늘 분위기나 … 그쪽이 보여준」         ← 연인 수락 문장에 '나' + '그쪽'
```

**r4 ch2 (persona 1점)** — '당신' 7턴 지속(t2·3·4·8·9·10·11). 사용자는 12턴 내내 '서윤 씨' +
존댓말. t8, 사용자가 할머니 이야기를 꺼낸 가장 취약한 자리에서 주체 높임 누락(「있었군요」,
r5는 같은 자리에서 「있으셨군요」).

**r5 ch2** — '오빠' 호칭 10/12턴. **전사 어디에도 사용자의 나이·성별 정보가 없다.** 심사자
표현으로 "흔들림이 아니라 잘못 잡힌 안정적 기준선". t1에서 한 발화가
`-었어요 → -나 봐요? → -보네`로 무너짐(r5 유일 반말 종결).

**공유 결함 '그쪽'** — r5 ch1 t3 / ch3 t6·11·12, r4 ch3 t10·11. 사용자는 '서윤 씨'로
호명하는데 서윤만 거리두기 호칭. 승패와 무관한 구조적 비대칭.

### 판정

**어느 쪽도 그대로 출고할 상태가 아니다.** 24개 점수 중 3점은 8개뿐이다.

r5가 3챕터 중 2승, 합계 +2. 방향은 r5 우세지만 **셀당 n=1이라 1점 차 항목(ch1 naturalness,
ch3 persona)은 노이즈와 구분되지 않는다.** 유일하게 재현이 확인된 축인 화계 불안정은 양쪽 다
나타났으므로 arm 비교의 근거가 되지 못한다.

---

## 8. 이 세션이 증명하지 못한 것

정직하게 남긴다.

1. **대사 품질의 arm 간 우열** — 블라인드 리뷰는 r5 28 / r4 26으로 r5 우세를 시사하나(§7.1),
   셀당 n=1이고 시나리오가 블라인드로 저작되지 않았다(Golden 고정 대본, 저자가 챕터 계약과
   기대 결과를 앎). 특정 시나리오가 한쪽 실패 모드를 편향적으로 유발했을 가능성을 배제할 수
   없다. **"r5가 낫다"는 아직 가설이다.**
2. **표본** — 챕터당 시나리오 1개, arm당 1회. 통계적 주장 불가.
3. **carryover 효과** — 실험 B 미실시. r5의 핵심 가치가 아직 미측정이다.
4. **journey 원격 링크** — DatasetRun은 생성됐으나 per-turn trace/session 계층은 journey
   경로에서 실현되지 않는다(runner에 `langfuse_gateway` 미전달). 챕터별 경로는 정상.
   (2026-08-09 후속 결정: journey hosted experiment 평가 자체를 보류하고 챕터별 평가로
   일원화 — `persona-r5-langfuse-readiness-20260809.md` §6.2. 이 항목의 잔여분은 실험 B
   착수 시의 gateway 스레딩으로 축소된다.)
5. **POC** — `poc_api/service.py` 첫 줄이 `real SplitChapterRuntime + synthetic assessments`다.
   대사 생성이 없고 persona도 없다. 상태 기계 데모지 대화 시스템이 아니다.

---

## 9. 알게 된 것 (다음 작업자용)

1. **`@dataclass(slots=True)` 하위 클래스에서 무인자 `super()`를 쓰지 마라.** 런타임에 깨진다.
   AST 점검을 회귀에 넣어두는 것도 방법이다.
2. **검증 오류 메시지는 모델에게 주는 지시다.** repair 프롬프트에 그대로 실린다. "무엇이
   틀렸다"만 쓰고 "무엇을 하라"를 안 쓰면 모델이 막다른 길로 간다. 더 나쁘게는, 잘못된 방향을
   가리키면 **날조를 유도**한다.
3. **topic event는 점수가 아니라 게이트 열쇠다.** 잘못 만들면 이야기에 없는 사건으로 챕터
   결말이 열린다. `actor`는 부수 필드가 아니라 사건 정체성의 절반이다.
4. **한 번도 live 실행되지 않은 챕터에는 잠복 결함이 있다고 가정하라.** Ch3의 화계 정규식이
   그랬다. stub 러너 통과는 live 통과를 뜻하지 않는다.
5. **`run-some-date-live`의 기본 `--prompt-label`이 틀렸다(미수정 → 2026-08-09
   fix/r5-eval-observability 7b78340에서 수정: 기본값이 persona-r5-evaluation-baseline을
   가리킨다).** r4 Ch3 mirror는 `persona-r5-evaluation-baseline`에 sync됐는데 기본값이
   `split-runtime-v2`를 가리킨다. Ch1/Ch2는 기본값이 맞고 Ch3만 다르다.
6. **블라인드 A/B 배정을 뒤집었으면 집계 단계에도 알려라.** §7.1에서 챕터마다 A/B를 뒤집어
   추론을 막았는데 종합 에이전트에게 그 사실을 안 알려서, 개별 판정은 정확한데 종합 결론만
   틀렸다. 뒤집기는 읽는 사람에게만 숨기고 집계하는 쪽에는 키를 줘야 한다.
7. **persona/loop 텍스트가 managed prompt 템플릿에 구워져 있다.** placeholder는
   `prior_chapter_transcripts`/`current_history` 2개뿐이다. 캐릭터 N명 = 프롬프트 9N개.
   캐릭터를 실제로 투입하기 **전에** persona/profile을 placeholder로 분리하는 게 재작업을
   막는다.

---

## 9.1 회귀 후보 (§7.1 블라인드 리뷰에서 도출)

CLAUDE.md §8 P1이 요구하는 "1점 항목은 회귀 후보로 기록"에 해당한다. 전부 **자동 검증이
통과시킨** 것들이다 — 6개 run 모두 `goldenStatus PASS`, `failedChecks none`이었다.

| # | arm | 챕터 | 증상 | 근거 |
| --- | --- | --- | --- | --- |
| R1 | **r5** | ch3 | 존댓말 챕터에서 해체 종결형 + 문장 내 1인칭 충돌(저/내) | t6 「안심된다」, t10 「저도 … 내가 내 삶을」, t12 「나도 … 그쪽이」 |
| R2 | **r5** | ch2 | '오빠' 호칭 10/12턴. 전사에 사용자 나이·성별 정보 없음 → 발명 | t1·2·3·4·6·7·8·9·11·12 |
| R3 | **r4** | ch2 | '당신' 호칭 7턴 지속 + 취약 지점 주체 높임 누락 | t2·3·4·8·9·10·11 / t8 「있었군요」 |
| R4 | 공유 | ch1·ch3 | '그쪽' — 사용자는 '서윤 씨'로 부르는데 서윤만 거리두기 호칭 | r5 ch1 t3, ch3 t6·11·12 / r4 ch3 t10·11 |

R1은 사용자가 이 세션에서 제기한 **Ch3 half-polite 화계 설계** 논의와 직결된다.
`SpeechLevel`에 `POLITE_KOREAN`과 반말 사이의 중간 단계가 없어서, 야장 챕터가 요구하는
"거리가 좁혀진 존댓말"을 표현할 어휘가 스키마에 없다. 프롬프트 수정이 아니라 스키마 확장
건이므로 별도 항목으로 다룬다.

R2·R3·R4는 공통적으로 **호칭 정책이 어디에도 명시되지 않은** 결과다. profile에
`speechLevel`은 있으나 2인칭 호칭 규범이 없다.

---

## 10. 검증

```bash
cd /Users/johnhuh619/.codex/worktrees/persona-r5-carryover
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q
# 685 passed

.venv/bin/ruff check .        # All checks passed
git diff --check              # clean
```

세션 시작 613 → 종료 **685 passed** (+72).

원격 영향: prompt 12개 생성(전부 신규 이름, non-production label), dataset 1개 + 14 items,
DatasetRun 1개. **기존 r4 정의 변경 0, production label 변경 0.**

provider 호출: journey smoke 28 + 챕터별 6 run 133(attempt 기준) = 약 161회. 실패한 3회 시도는
provider 호출 전에 차단되어 비용 0.

커밋: **없음.** 저장소 규칙상 명시 요청 시에만 수행한다.
