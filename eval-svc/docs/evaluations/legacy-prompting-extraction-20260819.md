# legacy 프롬프트 컴파일 경로 이관 구현 기록 (2026-08-19)

- 작업 브랜치: `worktree-legacy-prompting-extraction` (worktree
  `.claude/worktrees/legacy-prompting-extraction`), base `main e27d86c`(프롬프트·코드 분리
  사이클 머지 직후)
- 설계 정본: `docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md`
- 계획 정본: `docs/superpowers/plans/2026-08-19-legacy-prompting-extraction.md`
- 이 문서는 Task 1~8 전체(Task 3·4는 Task 2에 흡수, 번호만 유지) 실행 기록이다.

## 1. 요약

| 축 | 값 |
|---|---|
| 서빙 게이트(`scripts/gate_serving.sh`) | **994 passed, 163 skipped**, ruff clean |
| 평가 게이트(`scripts/gate_evaluation.sh`) | **902 passed**, ruff clean, `validate-*` 2건 OK |
| 이 사이클 직전 baseline | 서빙 1060 passed/163 skipped + 평가 819 passed = 1879 |
| 두 게이트 합계 | 1896 (+17) |
| `split.py` 줄 수 | 1932 → 1180 (−752줄, −39%) |
| eval `legacy/` 신규 모듈 | 7개(`prompt_models`·`frames`·`prompt_builder`·`prompt_compiler`·`behavior_policy`·`local_prompt_registry`·`split_compiler`) |
| pg / live | 사용 안 함(스키마·콘텐츠 무변경, 컴파일러 리팩터라 live 호출 0) |
| 커밋(이 worktree) | 스펙·플랜 문서 2개 + 구현 4개(Task 2·5·6·7) + 이 태스크(문서 동기화·폴리시) |

**한 줄.** 서빙 `domain/prompting/`에 남아 있던, 서빙이 실제로는 도달하지 않는 코드 두 층 —
① `split.py`의 r3/r4 flat persona 컴파일 갈래·legacy 프롬프트 텍스트·상수, ② 결합형
PromptIR 파이프라인(`frames.py`/`builder.py`/`compiler.py`/`policy.py`의 절반/`models.py`의
절반/`LocalPromptRegistry`) — 를 전부 `packages/relationship-quest-eval/.../legacy/`로
이관했다. `split.py`는 완전한 r5 전용(`SplitPromptCompiler`가 `PersonaSpecV5`만 받고
`relationship_profile`이 필수, flat persona는 `ValueError`)이 됐고, r3/r4 컴파일은 새
`LegacySplitPromptCompiler`(신규 `SplitPromptCompilerPort`를 구조적으로 만족)가 맡는다.
서빙 wire는 한 바이트도 바뀌지 않았다 — `tests/test_served_wire_snapshot.py`가 전 과정에서
계속 green이었다.

## 2. 이동/신설 파일 표

### 2.1 서빙 → eval `legacy/` (신설, byte 그대로 또는 위임 래핑)

| 서빙 옛 위치 | eval 새 위치 | 비고 |
|---|---|---|
| `domain/prompting/models.py`의 `PromptBundle`/`PromptBuildInput`/`PromptIR`/`CompiledPrompt` | `legacy/prompt_models.py` | 바디 불변, 서빙 `models.py`에는 `ChatRole`/`SpeechLevel`/`ChatMessage`/`ReactionRule`/`PersonaSpec`만 잔류 |
| `domain/prompting/policy.py`의 `BehaviorPolicyCompiler` | `legacy/behavior_policy.py` | 서빙 `policy.py`에는 `meeting_context_fact`만 잔류 |
| `adapters/content/local_registries.py`의 `LocalPromptRegistry` | `legacy/local_prompt_registry.py` | 서빙에는 `LocalPersonaRegistry`/`LocalRelationshipProfileRegistry`/`LocalModelConfigRegistry`만 잔류 |
| `domain/prompting/builder.py`(전체) | `legacy/prompt_builder.py` | `git mv` |
| `domain/prompting/compiler.py`(전체, `hash_messages`만 예외) | `legacy/prompt_compiler.py` | `hash_messages`/`_digest`는 새 서빙 `domain/prompting/hashing.py`로 분리(서빙 `chapter_generation.py`가 씀); `prompt_compiler.py`는 자체 `_digest` 사본을 유지 |
| `domain/prompting/frames.py`(전체) | `legacy/frames.py` | `git mv`, `render_persona`/`render_service_contract`/`render_author_frame`/`acceptance_prefills` 등 |
| `domain/prompting/split.py`의 legacy(r3/r4) 갈래·상수·텍스트 빌더 | `legacy/split_compiler.py`(`LegacySplitPromptCompiler` + `compiler_for_bundle_legacy`) | 새 모듈 — `PersonaSpecV5`는 내부 `self._r5 = SplitPromptCompiler(...)`로 위임, flat `PersonaSpec`은 이관된 legacy 본문. `legacy_dialogue_turn_block`/`legacy_assessment_current_turn_text`는 Task 7에서 서빙이 잃은 폴백/v1 특례를 여기서만 보존 |

### 2.2 신규 서빙 파일

| 파일 | 내용 |
|---|---|
| `domain/prompting/hashing.py` | `hash_messages`(+`_digest`) — 결합형 파이프라인에서 분리된 서빙 필수 해시 헬퍼 |
| `ports/prompt_compiler.py` | `SplitPromptCompilerPort` — `ChapterModelPipeline`이 요구하는 구조적 Protocol. `application/chapter_generation.py`의 `prompt_compiler` 파라미터가 이 타입으로 바뀜 |

### 2.3 승격된 공개 헬퍼 (Task 5, 이름만 변경 — 동작 불변)

| 옛(private) | 새(public) |
|---|---|
| `_dialogue_output_contract` | `dialogue_output_contract` |
| `_dialogue_turn_block` | `dialogue_turn_block` |
| `_reason_axis_matrix` | `reason_axis_matrix` |
| `_compiled` | `compiled_prompt` |
| `_r5_prompt_version_for` | `r5_prompt_version_for` |

### 2.4 테스트·fixture 이동

| 서빙 옛 위치 | eval 새 위치 | 규모 |
|---|---|---|
| `tests/test_prompt_compiler.py` | `packages/relationship-quest-eval/tests/legacy_prompting/test_prompt_compiler.py` | 파일 전체 |
| `tests/test_prompt_golden_wire.py` | `.../legacy_prompting/test_prompt_golden_wire.py` | 파일 전체 |
| `tests/test_prompt_frames.py` | `.../legacy_prompting/test_prompt_frames.py` | 파일 전체 |
| `tests/test_some_date_stub_pipeline.py` | `.../legacy_prompting/test_some_date_stub_pipeline.py` | 파일 전체 |
| `tests/test_split_prompting.py`의 r4 `_persona()` 절반 | `.../legacy_prompting/test_legacy_split_prompting.py` | 27개 |
| `tests/test_assessor_v3_prompt.py`의 legacy 렌더 절반 | `.../legacy_prompting/test_legacy_assessor_prompt.py` | 10개 |
| `tests/test_split_generation.py`의 r4 `_persona()` 절반 | `.../legacy_prompting/test_legacy_split_generation.py` | 7개 |
| `tests/test_modular_split_prompting.py`의 `_r4()` 절반 | `.../legacy_prompting/test_legacy_modular_split_prompting.py` | 2개 |
| `tests/fixtures/prompt_golden/core-dating-v1.json` | `.../tests/fixtures/prompt_golden/core-dating-v1.json` | fixture |
| `tests/fixtures/prompt_hashes/legacy-r4.json` | `.../tests/fixtures/prompt_hashes/legacy-r4.json` | fixture |

새로 만든 eval 테스트: `.../legacy_prompting/test_legacy_split_compiler.py`(Task 6, 8개 → 이
사이클 폴리시로 9개) — `LegacySplitPromptCompiler`가 legacy-r4 fixture와 byte-동일, r5
delegation이 서빙 컴파일러와 byte-동일, 3개 legacy knob의 `ValueError`, 실 파이프라인 구동,
그리고 이 태스크에서 추가한 소스 위생 테스트(§4) 하나.

서빙에 잔류/신설된 계약 테스트: `test_split_prompt_compiler_satisfies_the_prompt_compiler_port`,
`test_split_model_configs_are_independently_pinned`,
`test_split_module_source_does_not_hardcode_the_character_name`,
`test_compiler_requires_a_frame_matching_the_bundle`,
`test_compiled_prompt_carries_the_frame_pin`,
`test_compile_dialogue_rejects_a_flat_persona`(Task 7 신규),
`test_compile_dialogue_rejects_a_missing_relationship_profile`(이 태스크 신규, §4).

## 3. 게이트 카운트 추이 (Task별)

| 시점 | 서빙 | 평가 | 비고 |
|---|---|---|---|
| 사이클 직전 baseline(`main e27d86c`) | 1060 passed / 163 skipped | 819 passed | 프롬프트·코드 분리 사이클 완료 직후 |
| Task 2 이후 | 1051 passed / 163 skipped | 830 passed | ② 결합형 파이프라인 5모듈 + `hashing.py` 분리, 테스트 11개 이동 + hex 테스트 2개 신규 |
| Task 5 이후 | 1053 passed / 163 skipped | 830 passed | 공개 헬퍼 승격 + Port, 코드 변경만(테스트 순증 2 — Port 계약 테스트 2개) |
| Task 6 이후 | 1053 passed / 163 skipped (불변) | 836 passed | eval `legacy/split_compiler.py` 신설, 서빙 미변경 |
| Task 7 이후 | 993 passed / 163 skipped | 901 passed | `split.py` r5 전용화, 나머지 legacy 테스트 이동(≈60개) + hex 테스트 3개 + r5 전용 회귀 1개 |
| Task 8(이 태스크) 이후 | **994 passed / 163 skipped** | **902 passed** | 폴리시로 서빙·eval에 각 1개 신규 회귀 테스트 추가(§4) |

두 게이트 합계는 1879 → 1896(+17)이다. 이관 자체는 1:1 이동이 아니라, 서빙 쪽에 hex 경계
테스트(legacy 이름 부재 고정)와 r5 전용화 회귀 테스트가 새로 늘고 eval 쪽에 델리게이션·knob
검증 테스트가 새로 늘어난 순증분이다.

## 4. Task 7 리뷰가 지적한 폴리시 항목 (이 태스크에서 처리)

1. **stale 주석 정정** — `domain/prompting/split.py`의 `_assessor_model_config_version`
   근처 주석이 "Both the legacy and r5/modular assessment compile paths read it"라고
   써 있었는데, 서빙에는 이제 legacy 갈래가 없다. r5/modular 경로만 남았다는 사실과, 같은
   override를 `LegacySplitPromptCompiler`가 자기 사본으로 읽는다는 설명으로 재작성했다.
2. **eval twin 테스트 추가** — 서빙
   `tests/test_split_prompting.py::test_split_module_source_does_not_hardcode_the_character_name`
   (컴파일러 소스가 캐릭터 이름을 하드코딩하지 않는지 검사)의 eval 사본을
   `packages/relationship-quest-eval/tests/legacy_prompting/test_legacy_split_compiler.py::test_legacy_split_compiler_source_does_not_hardcode_the_character_name`
   로 추가했다 — `legacy/split_compiler.py`는 `split.py`에서 byte-copy됐지만 별도 회귀
   고정이 없었다.
3. **`LEGACY_SPLIT_COMPILE_NAMES` 확장** — `tests/test_hexagonal_boundaries.py`의 서빙
   `src/` 펜스 집합에 `assessor_prompt_version`·`_first_date_assessor_contract`·
   `_some_date_assessor_contract`·`_r5_assessor_contract` 4개를 추가했다. 추가 전 별도
   grep으로 서빙 `src/`에 이 4개 이름이 이미 0건임을 확인했으므로(Task 7에서 이미 삭제됨)
   펜스는 green을 유지한 채 재도입만 막는 방향으로 넓어졌다.
4. **서빙 `relationship_profile=None` 가드 테스트 추가** — r5 persona여도
   `relationship_profile=None`이면 `ValueError("r5 persona requires a relationship
   profile")`을 던지는 가드가 지금까지 eval `LegacySplitPromptCompiler`의 delegation
   테스트를 통해서만 간접 검증됐다. `tests/test_split_prompting.py::
   test_compile_dialogue_rejects_a_missing_relationship_profile`로 서빙 자체 테스트를
   추가했다(r5 persona resolve + `relationship_profile=None` → `ValueError` match
   `"requires a relationship profile"`).

## 5. hex 경계 펜스 (누적)

이 사이클에서 `tests/test_hexagonal_boundaries.py`에 새로 생긴 것(Task 2·7):

- `test_domain_prompting_legacy_pipeline_files_are_gone` — `domain/prompting/`에
  `builder.py`/`compiler.py` 부재.
- `test_serving_src_has_no_legacy_prompt_pipeline_names` — 서빙 `src/` 전체에
  `PromptIR`/`PromptBuilder`/`OpenAICompatiblePromptCompiler`/`BehaviorPolicyCompiler`/
  `LocalPromptRegistry` AST 스캔 0건.
- `test_domain_prompting_frames_file_is_gone` — `domain/prompting/frames.py` 부재.
- `test_serving_src_has_no_legacy_split_compile_names` — `LEGACY_SPLIT_COMPILE_NAMES`
  AST 스캔 0건(이 태스크에서 4개 이름 추가, §4-3).
- `test_split_module_does_not_import_the_flat_persona_spec` — `split.py`가 flat
  `PersonaSpec`을 import하지 않는다.
- `test_application_depends_on_the_prompt_compiler_port` — `application/`(단
  `pipeline.py` 제외) 어디도 `SplitPromptCompiler` 이름을 바인딩하지 않는다(오직
  `SplitPromptCompilerPort`만).

## 6. 알려진 제한

1. **`SplitPromptCompilerPort`의 `relationship_profile` 타입이 서빙 컴파일러보다
   느슨하다.** Port는 `relationship_profile: ChapterRelationshipProfileSpec | None = None`
   이지만 서빙 `SplitPromptCompiler`는 런타임에 `None`이면 `ValueError`로 거절한다(§4-4가
   이제 서빙에서도 이걸 고정한다). `LegacySplitPromptCompiler`는 flat persona 컴파일 시
   실제로 `relationship_profile=None`을 정상 인자로 받아 넘긴다 — 두 구현이 요구하는
   nullability가 다르기 때문에 Port는 더 느슨한 쪽(eval)에 맞춰 타입을 잡았다. 파이썬은
   타입 힌트를 강제하지 않으므로 실제 안전은 각 구현의 런타임 가드가 진다.
2. **`PersonaSpec`/`parse_persona`는 서빙에 그대로 남는다.** flat 스키마 데이터 타입과
   파서는 결정 1(spec §2)에 따라 의도적으로 이관하지 않았다 — 발행 로더와
   `resolve_persona_v5`가 quest가 pin한 옛 persona를 "legacy persona"로 파싱·거절하려면
   flat 스키마를 읽을 수 있어야 한다(`content_cli/loader.py::_persona_v5`,
   `domain/content/resolvers.py::resolve_persona_v5`).
3. **`data/prompts/`(결합형 prompt bundle 18개)와 `data/personas/*-r1..r4.json`은
   제자리다.** 이 사이클은 코드 층만 옮겼다 — 데이터는 spec §2 결정 8, §9(범위 밖)에 따라
   이동하지 않는다. eval `LocalPromptRegistry`/`LocalPersonaRegistry`가 여전히 이 경로를
   직접 읽는다.
4. **문서 SSOT는 CLAUDE.md·두 spec §16/§2-8·§9뿐, 다른 하위 문서는 손대지 않았다.**
   `docs/content/prompt-authoring-guide.md`(협업자용 절차)는 이 이관의 영향 범위 밖이다 —
   가이드가 다루는 대상(`prompt_frame`/번들 v2/`bump` CLI)은 이번 사이클에서 바뀌지 않았다.

## 7. 검증 명령

```bash
uv run ruff check .            # All checks passed!
scripts/gate_serving.sh        # 994 passed, 163 skipped
scripts/gate_evaluation.sh     # 902 passed; validate-split-chapter-dataset OK; validate-causal-challenge OK
uv run pytest -q tests/test_served_wire_snapshot.py   # 7 passed (r5 wire byte-동일, 전 과정 불변)
uv run pytest -q packages/relationship-quest-eval/tests -k langfuse   # 93 passed (mirror byte 테스트)
```

pg 마커 스위트는 실행하지 않았다(스키마·콘텐츠 무변경). live provider 호출 0.

## 8. 최종 리뷰 후 수정 (whole-branch 리뷰, 2026-08-19)

Task 1~8을 모두 마친 뒤 브랜치 전체(HEAD `bdc12e5`)를 다시 리뷰해 지적된 항목 6개를 단일
수정 파동으로 처리했다. r5 wire·legacy wire·경계 펜스는 전부 불변(§9 검증 명령이 그대로
green)이고, pg·live는 이번에도 사용하지 않았다.

1. **콘텐츠 로더 beat 교차검증이 v2 번들에만 걸려 있던 결함 수정.**
   `content_cli/loader.py::_validate_quest`의 "챕터에 beat가 있으면 번들이
   `beatInstructions`의 `<beatId>.WITH_SELECTION`/`.DEFAULT_PICK`을 둘 다 가져야 한다"
   검사가 `if bundle.frame_revision is not None:` 뒤에 있어 v1 스키마 번들은 이 검사를
   건너뛰었다. 서빙 `dialogue_turn_block`에서 `SHOW_BEGINS_TURN_BLOCKS` 폴백이 이미
   빠진 뒤라 v1 번들이 beat instructions 없이 발행되면 런타임에서 조용히 실패할 여지가
   있었다. 가드를 제거해 v1/v2 구분 없이 검사하도록 고쳤다(에러 메시지는 그대로
   `f"v2 prompt bundle {bundle.revision} lacks beatInstructions ..."` — 메시지 텍스트
   변경은 이 수정의 범위 밖).
   `tests/test_content_loader.py::test_rejects_a_v1_bundle_for_a_beat_chapter_missing_beat_instructions`를
   기존 v2 테스트 바로 아래에 추가했다 — 픽스처 번들(`first-date-musical-r5-v2.json`)의
   기본 스키마가 이미 v1(`frameRevision` 없음)이라 스키마 변경 없이
   `SHOW_BEGINS.DEFAULT_PICK`만 지워 v1 경로를 태웠다. `validate_tree(load_data_tree(DATA))`로
   실 `data/` 트리(서빙·역사 번들 전부)가 여전히 통과함을 확인했다 — 모든 beat 챕터 번들이
   이미 두 variant 키를 다 갖고 있었다는 뜻이다.

2. **Port conformance 테스트의 하드코딩 제거.**
   `tests/test_split_prompting.py::test_split_prompt_compiler_satisfies_the_prompt_compiler_port`가
   5개 메서드 이름을 리터럴로 나열했었다. `typing.get_protocol_members`(3.13+, 이 저장소
   `pyproject.toml`은 `>=3.12,<3.13`이라 없음) → `SplitPromptCompilerPort.__protocol_attrs__`
   (3.12에서 `typing`이 내부적으로 쓰는 바로 그 값) → `inspect`(vars() 스캔) 3단 폴백으로
   멤버 이름을 Protocol 자체에서 파생하는 `protocol_member_names()` 헬퍼로 바꿨다. 각
   멤버에 대해 (a) 실 `SplitPromptCompiler` 인스턴스가 그 이름을 갖는지, (b) property면
   읽히는지, (c) 메서드면 callable이고 `inspect.signature`의 파라미터 이름 리스트가
   Protocol의 것과 일치하는지까지 검사한다. eval 쪽 twin
   `packages/relationship-quest-eval/tests/legacy_prompting/test_legacy_split_compiler.py::test_legacy_split_prompt_compiler_satisfies_the_prompt_compiler_port`를
   같은 파생·같은 단언으로 `LegacySplitPromptCompiler`에 대해 추가했다(헬퍼 함수는 두
   패키지가 분리돼 있어 소규모 중복 — 서빙 twin의 위치를 헬퍼 docstring에서 서로
   참조하게 했다).

3. **Port 타이핑 비대칭 문서를 한 곳으로 모음.**
   `src/relationship_quest_chat/ports/prompt_compiler.py`의 `persona: PersonaSpecV5`와
   `relationship_profile: ChapterRelationshipProfileSpec | None` 타입 자체는 그대로 두고
   (spec 결정 4가 요구하는 구조), 흩어져 있던 설명(클래스 docstring 한 줄 + `compile_dialogue`
   인자 옆 인라인 주석)을 모듈 docstring 한 곳으로 합쳤다 — ① persona가 r5-only로 타입된
   이유(서빙 `SplitPromptCompiler`는 `PersonaSpecV5` 필수, eval
   `LegacySplitPromptCompiler`는 flat persona도 런타임에 받아들여 구조적으로만 만족),
   ② `relationship_profile`이 `| None`인 이유(서빙은 사실상 필수, `LegacySplitPromptCompiler`의
   legacy 분기는 `None`을 정상 인자로 넘김), ③ `application/chapter_generation.py`의
   `ChapterModelPipeline`은 이 Port의 유일한 소비자로서 여전히 `PersonaSpec | PersonaSpecV5`
   합집합 타입을 쓴다는 점(spec §2 결정 4). 클래스 docstring과 인라인 주석은 모듈
   docstring을 가리키는 한 줄로 축소했다.

4. **`LegacySplitPromptCompiler.__init__`의 dead field 제거·타입 명시.**
   `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/split_compiler.py`에서
   `self._chapter_definition`은 생성자에서 대입만 되고 클래스 어디서도 읽히지 않았다(grep
   확인 — 서빙 `domain/prompting/split.py`의 동명 필드는 별개 클래스이므로 무관) — 삭제했다.
   `self._bundle: SplitPromptBundle = bundle`(생성자 상단의 `if bundle is None: raise`가
   이미 non-`None`을 보장), `self._frame: PromptFrame = self._r5.frame`(생성자 인자
   `frame`은 `None` 기본값을 가질 수 있어 대신 `SplitPromptCompiler`가 내부에서 resolve한
   값을 읽어 non-Optional로 타입)로 명시했다.

5. **CLAUDE.md §5의 legacy import 문장 현행화.**
   "evaluation의 `live.py`/`chapter_live.py`만 import하고"는 Task 6·7 이후 더 이상
   정확하지 않다 — `cli.py`, Langfuse mirror 4종(`observability/langfuse_*_prompt.py`),
   `local_prompt_blueprint.py`, `split_golden_loader.py`, `r5_candidate.py`,
   `modular_golden.py`, `some_date_chapter_live.py`, `first_date_chapter_live.py`,
   `split_chapter_live.py`, `testing/journey_runtime.py`도 `relationship_quest_eval.legacy`를
   import한다(`grep -rl` 확인). "evaluation 러너·CLI·Langfuse mirror가 import하고(서빙
   패키지는 import하지 않는다 — 경계 테스트가 고정)"로 일반화해 다시 어긋나지 않게 했다.

6. **`cli.py`의 stale 주석 이동.**
   `_han_chapter_content` 바로 위에 있던 "chapter_id -> (SplitPromptCompiler ctor kwarg …)"
   주석은 실제로는 그 아래 `_BASELINE_ASSESSOR_VERSION_PLAN` 딕셔너리의 값 튜플 shape을
   설명하는 것이었고, 클래스 이름도 이제는 존재하지 않는 `SplitPromptCompiler`(그 ctor는
   legacy assessor 버전 knob이 없다)를 가리키고 있었다. 주석을
   `_BASELINE_ASSESSOR_VERSION_PLAN` 바로 위로 옮기고 `LegacySplitPromptCompiler`로
   정정했다.

### 8.1 게이트 카운트 (이 수정 파동 전후)

| 시점 | 서빙 | 평가 |
|---|---|---|
| Task 8 이후(§3 마지막 행) | 994 passed / 163 skipped | 902 passed |
| 최종 리뷰 수정 후 | **995 passed / 163 skipped** | **903 passed** |

서빙 +1은 항목 1의 v1 beat 교차검증 회귀 테스트, 평가 +1은 항목 2의
`LegacySplitPromptCompiler` port conformance 테스트다. 두 게이트 합계는
1896 → 1898(+2). `git stash`로 수정 전 상태를 되돌려 두 카운트(994/902)를 직접 재실행해
diff가 정확히 이 두 테스트분만큼임을 확인했다.

### 8.2 검증 명령 (이 수정 파동)

```bash
uv run pytest -q tests/test_content_loader.py tests/test_split_prompting.py \
  tests/test_served_wire_snapshot.py packages/relationship-quest-eval/tests/legacy_prompting
# 128 passed

uv run ruff check .            # All checks passed!
scripts/gate_serving.sh        # 995 passed, 163 skipped
scripts/gate_evaluation.sh     # 903 passed; validate-split-chapter-dataset OK; validate-causal-challenge OK
```

r5 wire(`tests/test_served_wire_snapshot.py`, 7 passed)와 legacy wire(eval
`legacy_prompting/` 해시 테스트·Langfuse mirror byte 테스트, 93 passed)는 값 변화 없이
그대로 통과했다 — 이번 수정은 loader 검증 로직·테스트·주석·docstring만 건드렸고 컴파일
경로·프롬프트 산출물은 손대지 않았다. pg 마커 스위트는 이번에도 실행하지 않았다(스키마·
콘텐츠 무변경). live provider 호출 0.
