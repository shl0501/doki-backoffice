# 구 콘텐츠 경로 퇴역 구현 기록 (2026-08-15)

- 작업 브랜치: `feat/legacy-content-path-retirement` (worktree
  `.worktrees/legacy-content-path-retirement`), base `7df4ac3` (hexagonal
  application boundary merge). **main에 fast-forward 병합됨** (`bf5bde9`)
- 설계 정본: `docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md`
- 계획 정본: `docs/superpowers/plans/2026-08-15-legacy-content-path-retirement.md`
- 실행 규약: 태스크마다 implementer → reviewer → (필요 시) fix round. 최종
  whole-branch 리뷰 1회 + 스위트 적색 수정 1파. ledger는 병합 후 SDD workspace를
  지웠다. 커밋 트레일이 원장이다.

이 문서는 "무엇을 지웠는가"보다 **왜 폴백을 바로 안 지우고 끊었는지**를 남긴다.
정본이 이미 JSON revision인데도 파이썬 맵이 권위처럼 보인 이유, pin 없는 행을
현재 pointer로 채우면 안 되는 이유, 62건 r5 테스트가 한 번에 붉어진 이유 — 전부
diff가 설명하지 못한다.

## 1. 요약

| 축 | 결과 |
|---|---|
| 베이스라인(main `7df4ac3`, worktree) | `uv run pytest -q` **1705 passed, 158 skipped** |
| 최종(도커 없음, `-m "not pg"`) | **1711 passed, 160 deselected** |
| ruff | `src tests` 신규 0. 기존 I001은 `docs/character-authoring/.../validate_portfolio.py` |
| 커밋 | 15개 (런타임 차단 4 + 테스트/진행/CLI 5 + 컴파일러·import 3 + 스위트 복구 1 + 문서 2) |
| 코드 규모 | 77 파일 `+3,081 / −1,248` (설계·계획·README 포함) |
| 신규 테스트 파일 | `tests/test_legacy_path_retired.py`, `tests/content_contracts.py` |
| 머지 | `main` fast-forward `7df4ac3..bf5bde9`. 원격 미푸시 |

**한 줄.** 살아있는 create / 재수화 / 워커 / 카탈로그 / 진행 / 기본 제품 경로는
quest pointer → quest-v2 → `ChapterDefinition.to_contract()` + `split_prompt_bundle`
+ run pin만 본다. Golden v1~v4와 결합형 러너 파일은 디스크에 남기고 실행하지 않는다.

### 커밋 트레일

```text
--- 1단계: 런타임 차단 ---
951262e fix(content): refuse create without a chapter definition
99ca2ac fix(content): refuse pin-less run rehydration
1668e74 fix(catalog): list chapters only from chapter definitions
33f7261 fix(content): publish quest-v1 as archive without module_registry

--- 2단계: 테스트·진행·CLI ---
10aa635 test(content): load chapter contracts from definitions
4625950 test(split): pin default suite contracts to chapter definitions
0b2099f fix(progression): read predecessors from the pinned quest
6ccaa56 fix(test): pin generation-worker fixtures after pin-less refuse
e803bc3 chore(eval): retire combined live CLI commands

--- 3단계: 컴파일러·제품 import ---
a45372e fix(prompt): require a split prompt bundle to compile
02f9019 fix(prompt): make omitted compiler a pipeline contract error
42a17e1 refactor(content): drop product imports of legacy chapter fallbacks

--- 최종 리뷰 fix wave + 문서 ---
01a00d6 fix(eval): retarget r5 suite pins to published prompt bundles
5c34bbf docs(content): record legacy path retirement as serving SSOT
bf5bde9 docs(content): document JSON revision authoring in README
```

## 2. 무엇이 들어갔나

**create / binding.** `QuestChapterBinding.chapter_revision`이 없으면 `BadRequest`.
`chapter_module().contract_factory()`와 `chapter_assets_for_chapter()`로 조용히
성공하던 quest-v1 경로가 사라졌다.

**재수화·워커 `_pins`.** `content_revisions`에 `quest`와 `chapter_definition`이
없으면 `RuntimeUseCaseError`. 빈 pin을 현재 quest pointer로 채우지 않는다.
대화 도중 콘텐츠가 바뀌는 클래스다.

**카탈로그.** definition이 없는 binding은 행을 생략한다. 캐릭터 껍데기는 남고
`chapters: []`가 된다. 현행 ACTIVE pointer는 둘 다 quest-v2라 카탈로그가 비지 않는다.

**publish.** quest-v1 파일은 계속 로드·발행할 수 있다. 런타임 계약 교차검증은
`chapterRevision`이 있는 binding에만 한다. `module_registry` 없이 역사 파일을
publish할 수 있어야 Task 10에서 레지스트리를 지울 여지가 생긴다.

**진행.** `ChapterProgressionStore`는 `QuestSpec.predecessors`를 읽는다. 왕다경
`WANG_*` ID가 한서윤 3칸 레지스트리에 없어도 선행 챕터를 통과한다. modular
carryover는 `required_predecessors`를 호출자가 넘겨야 하고, 한서윤 고정 표로
폴백하지 않는다.

**컴파일러.** `SplitPromptCompiler()`는 bundle 없이 실패한다. 문안·버전·beat는
`SplitPromptBundle`만 본다. `SplitModelPipeline`이 compiler를 생략하면 파이프라인
계약 오류다.

**제품 import 금지.** `application/` · `poc_api/` · `chat_worker/` ·
`chat_generation_worker/`가 `first_meeting_contract` / `chapter_module` /
`chapter_assets_for_chapter` / `_LEGACY_SERVICE_CONTRACTS`를 import하지 않는다.
`tests/test_legacy_path_retired.py`가 AST로 고정한다. evaluation이 아직
빌더를 쓰므로 **함수 자체는 삭제하지 않았다.**

**결합형 CLI.** `run-live` / `run-chapter-live`는 stderr에 retired를 찍고 종료
코드 2. `evaluation/live.py`와 `data/prompts/core-dating-*`는 그대로다.

**오프닝 인사.** `CHAPTER_OPENING_LINE`은 `application/run_support.py`가 소유한다.
레지스트리 항목이 없는 왕다경 챕터도 같은 고정 인사를 쓴다.

## 3. 설계와의 편차

설계는 C-퇴역 + 보관만 + 단계적 차단이었다. 구현이 설계와 다른 곳은 적다.

| # | 편차 | 한 줄 이유 |
|---|---|---|
| P1 | 파이썬 빌더·`module_registry.py`를 3단계에서 삭제하지 않음 | evaluation/Langfuse 미러가 아직 import. 설계도 "평가가 쓰면 남긴다" |
| P2 | `chapter_asset` pointer 행 3줄을 manifest에서 안 지움 | 읽히지 않으면 해롭지 않다. 새 코드는 `pointer("chapter_asset")`를 안 탄다 |
| P3 | `adapters/storage/chapter_assets.py`의 v1 폴백이 남음 | 아키텍처 테스트 범위가 product 패키지뿐. 애플리케이션 재수화는 이미 거절 |
| P4 | 결합형 `_run_live` 함수와 argparse 서브커맨드 이름이 남음 | 실행만 막음. 파일 삭제는 보관 원칙과 충돌 |
| P5 | A/B knob이 새 promptVersion 이름을 안 찍음 | bundle의 published `promptVersion`이 정본. 한 문자열이 두 body를 가리키지 않게 유지 |

정산 알고리즘, HTTP 성공 DTO, Golden v1~v4 바이트는 설계대로 손대지 않았다.

## 4. 리뷰 사이클이 잡아낸 것

### 4.1 Task 2 — pin 거절이 워커 픽스처를 놓쳤다

`_pins()`는 비어 있는 `content_revisions`를 거절하는데,
`tests/test_chat_generation_worker.py`의 ch2 beat 창 시드가 `legacy=True`(빈 pin)였다.
Task 7이 전체 스위트를 돌리자 3건이 붉어졌다. 프로덕션을 느슨하게 하지 않고
픽스처에 한서윤 ch2 발행 pin을 넣었다(`6ccaa56`).

교훈: fail-closed를 넣을 때 **빈 pin을 전제로 한 워커 테스트**를 같이 옮겨야 한다.

### 4.2 Task 9 — 컴파일러가 발행 번들 버전을 찍자 r5 스위트 62건이 붉어졌다

modular compile이 `_LEGACY_SERVICE_CONTRACTS` / `_r5_prompt_version_for` 대신
bundle의 `promptVersion`을 쓰게 됐다. 서빙 번들은 예를 들어
`first-meeting-dialogue-writer-r5-v3`인데, 기본 스위트의 r5 Golden/Langfuse 테스트는
생성형 `…-r5-v1` writer 이름을 기대했다.

첫 리뷰는 Langfuse modular 일부만 고치고 승인했다. whole-branch 리뷰가
**기본 스위트 초록이 완료 조건**이라고 다시 걸었다. 수정은 Golden JSON을
제자리 고치지 않고, **테스트 기대값만 발행 번들에 맞추는** 쪽을 골랐다
(`01a00d6`). 역사 pin은 로드만 하고, 라이브 컴파일 단언은 published revision을
본다.

교훈: "한 문자열이 한 wire"를 지키려면 컴파일러 정본을 바꿀 때
**평가가 컴파일하는 모든 기본 스위트 파일**을 한 번에 봐야 한다. modular
gateway 테스트만 고치면 같은 클래스 60건이 남는다.

### 4.3 Task 9 — `SplitPromptCompiler()` 기본값이 한 층 아래에 숨어 있었다

생성자를 막아도 `SplitModelPipeline(prompt_compiler=None)`이 다시
`SplitPromptCompiler()`를 불렀다. 오류가 컴파일러 버그처럼 보였다. 파이프라인이
직접 `pipeline requires a prompt compiler`를 내게 고쳤다.

### 4.4 브리프의 테스트 골격이 현장과 어긋났다

`to_persisted()`, `evaluation_cli.main([...])`, `load_content_tree` 같은 이름은
계획 시점의 추정이었다. 구현자는 실제 `PersistedRun` / CLI dispatch /
`validate_tree`를 찾아 맞췄다. 동작 계약(메시지에 `chapter definition`, 종료 코드
2, quest-v1 create 4xx)은 유지했다.

## 5. 알려진 제한

### 5.1 이중 정본이 평가에는 남아 있다

`first_meeting_contract()` / `module_registry` / `_LEGACY_SERVICE_CONTRACTS`는
evaluation과 일부 Langfuse 미러가 아직 import한다. 서빙은 안 탄다. 새 챕터를
그 맵에 추가하면 다시  ent어진다. 막는 것은 제품 패키지 AST 테스트뿐이다.

### 5.2 어댑터 폴백

`resolve_run_chapter_runtime`은 pin version 1이고 definition이 없으면
`chapter_module` + 자산 pointer로 계약을 만든다. 애플리케이션 `_rehydrate`와
워커 `_pins`가 그 앞에 서 있어서 **새 run은 도달하지 않는다.** Postgres
`load_run`은 v2 pin을 강제한다. 어댑터를 직접 부르는 옛 테스트/도구만 해당.

### 5.3 평가 A/B 관측

`writer_register` / `assessor_vocabulary`는 body를 바꾸지만 promptVersion은
발행 번들 이름이다. CLI A/B 테스트는 버전 문자열로 knob 효과를 구분하지 못한다.
제품 서빙은 bundle `compilerOptions`를 그대로 쓴다.

### 5.4 오프닝 인사 상수 복제

`CHAPTER_OPENING_LINE`이 `run_support.py`와 `module_registry.py`에 같은 문자열로
있다. domain이 application을 import할 수 없어서 생긴 복사다.
`test_every_chapter_module_pins_the_same_opening_line`이 드리프트를 본다.

### 5.5 운영

- pin 없는(0002 이전) run은 이 병합 이후 읽을 수 없다. backfill은 범위 밖.
- 새 활동 ID(`MUSICAL`/`PHOTO` 이외)는 JSON만으로 안 된다. enum이 닫혀 있다.
- 새 `TerminalActionType` / 라우터 전략은 코드 배포다.
- README 콘텐츠 절이 캐릭터·챕터 추가 절차의 사람용 정본이다.

## 6. 다음 단계

1. **원격 푸시** — 이 일지 시점 main은 로컬만 `bf5bde9`(+ 이 문서 커밋).
2. **evaluation 빌더 제거** — split Golden loader·causal challenge·Langfuse
   archive가 `first_meeting_contract()`를 끊으면 `module_registry`와 레거시
   문안 함수를 삭제할 수 있다.
3. **`resolve_run_chapter_runtime` fail-closed** — definition pin이 없으면
   pin version과 무관하게 거절.
4. **결합형 CLI 도움말** — 서브커맨드 이름을 빼거나 retired를 help에 명시.
5. **왕다경 `meetingContext` 전제** — README 배포 판정 3번. 이번 퇴역과 별건.

## 7. 최종 리뷰 fix wave

whole-branch 리뷰 판정은 **With fixes**. must-fix는 기본 스위트 62건이었다.

- `01a00d6` — 테스트·로컬 블루프린트·CLI 기대를 발행 번들 `promptVersion`에 맞춤.
  `data/evaluation/**` 바이트는 불변.
- 재리뷰: 해당 finding ADDRESSED, 신규 Critical/Important 없음.
- 병합 후 `uv run pytest -q -m "not pg"` → 1711 passed.

## 8. 다음 작업자가 읽으면 되는 것

1. 이 일지 §5
2. `docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md`
3. README **콘텐츠** — 캐릭터 만들기 / 챕터 넣기
4. `tests/test_legacy_path_retired.py` — 제품이 다시 폴백을 못 타게 하는 기계적 가드
