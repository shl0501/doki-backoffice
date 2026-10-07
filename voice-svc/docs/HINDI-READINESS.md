# 힌디어 Voice의 구현·검증·운영 준비

이 문서는 `origin/main 82980c4`에서 만든 `codex/hindi-locale` Backoffice의 Voice 변경을
설명한다. 콘텐츠 locale closure의 validation·review·promotion은 별도 chat-svc 작업과 검증
결과를 확인해야 한다. 힌디어 본문이나 revision 접미사만 저장한 테스트는 root `locale:"hi"`
및 release membership 지원을 입증하지 않는다.

## 변경 경로

| 경로 | 변경 결과 |
| --- | --- |
| `backoffice/backend/app/services/voice_design.py` | 디자인 언어에 `hi`를 추가하고 기존 provenance·baseline 등록 경로를 유지한다. |
| `backoffice/backend/app/domain/voice/emotion_defaults.py` | 힌디어 감정 기본 정의 7종을 제공하고 기존 Fish label·cue를 유지한다. |
| `backoffice/backend/app/domain/voice/pipeline_config.py` | 선택적 언어별 매핑의 문법과 값을 검증한다. 원장에는 언어 허용 목록을 추가하지 않는다. |
| `backoffice/backend/app/generation/stages/design_base.py`와 `evidence.py` | Voice 언어로 base·디자인·인수·억양 대본을 선택한다. 지정된 파일이 없으면 실패한다. |
| `backoffice/backend/app/evaluation/acceptance.py`와 `components.py`, `app/generation/registry_store.py` | standalone 명령이 모델과 같은 원장 snapshot의 `language`를 문맥에 전달한다. 언어 누락·잘못된 태그는 실행 전에 거절한다. |
| `backoffice/backend/resources/voice/config/pipeline-config.*.json` | 5개 배포 세트에 `hi→hi` 보정과 디자인·base·evidence 매핑을 추가한다. |
| `backoffice/backend/resources/voice/seed-data/emotion-scripts/hi.json` | 감정 63줄, validation 5줄, design 3줄을 추가한다. |
| `backoffice/backend/resources/voice/assets/*-hi.*` | 보정 28줄, base 10줄, 인수 평문 12줄, 감정별 인수 6줄, 감정별 억양 검사 12줄을 추가한다. |
| `backoffice/frontend/src/views/voices/{labels.js,VoiceDesign.jsx,EmotionScripts.jsx}` | 생성·디자인·감정 대본 화면에서 힌디어를 선택한다. |
| `backoffice/frontend/tests/hindi-language.test.mjs`와 `package.json` | 실제 React 화면의 언어 선택을 웹 테스트로 확인한다. |
| `../../api-svc/tests/routes/test_admin.py` | 임시 UUID로 `hi`, `hi-IN`, `fr` Voice 매핑의 생성·교체·조회·삭제를 검증한다. 기존 언어 태그 문법을 유지한다. |

## standalone evidence의 회귀 검증

독립 검토에서 `accept-model`·`stress-test`의 문맥에 Voice 언어가 없고 acceptance dry-run은
한국어 파일을 직접 읽는 누락을 확인했다. 실제 assembly를 mock 원장과 연결한 테스트에서
한국어 평문 2줄과 억양 1줄을 선택하는 실패, 힌디어 파일 누락을 무시하는 실패, 원장 언어
누락·오류를 허용하는 실패를 12건 재현했다. assembly의 필수 `PipelineDeps.scripts` 인자 누락도
같은 테스트가 먼저 드러냈으며, evidence에서 사용하지 않는 port에 `MissingScripts`를 연결했다.

수정 후 UUID 선택과 기존 성우 이름 선택 모두 실제 힌디어 asset을 읽는다. acceptance의
평문 12줄과 감정 6줄을 target·anchor가 읽는 36회 계획이 dry-run과 실제 실행에서 일치하고,
stress는 12줄을 읽는다. mock Fish에 전달되는 모든 TTS 텍스트에 데바나가리 문자가 있는지
검사한다. dry-run은 Fish 호출·원장 쓰기·콘텐츠 파일 쓰기를 하지 않는다. 실행 준비 단계에서
work 디렉터리를 만드는 기존 동작은 유지한다.

기존 한국어 MP3 캐시가 힌디어 실행에 재사용되는 실패도 3건 먼저 재현했다. 이제 실제 검수
대본이 한국어일 때는 기존 경로를 유지하고, 다른 언어의 evidence는
`<work root>/evidence/<대본 언어>/runs/`에 보관한다. en·ja Voice의 기존 한국어 fallback도
같은 캐시를 유지한다. pipeline과 standalone 명령, dry-run이 같은 selector와 캐시 경로를 사용하며
기존 한국어 파일을 지우거나 덮어쓰지 않는다. 이전 힌디어 작업의 공용 경로 캐시는 자동
이관하지 않으므로 첫 실행에서 evidence를 새로 생성할 수 있다.

추가 검토에서는 en·ja Voice가 한국어 검수 대본을 쓰면서 캐시만 새 경로로 이동해 오디오를
다시 생성하는 회귀를 재현했다. 실제 선택된 검수 대본 언어로 캐시 경로도 고르도록 수정했다.
기존 인수 클립 36개와 억양 클립 12개를 준비한 뒤 두 언어의 `accept-model`·dry-run·`stress-test`
재실행에서 추가 생성이 0회인 회귀 테스트 6개가 통과했다. 힌디어 캐시 분리도 유지했다.

`tests/test_evaluation_acceptance.py`, `test_generation_registry_store.py`,
`test_generation_pipeline.py`의 79건이 통과했다. Voice 전체 비-PG 검증은 아래의 기존 실패
4건만 명시적으로 제외하여 **2,554건 통과, 7건 skip, 48건 deselect**를 확인했다. 48건 중
44건은 PostgreSQL 테스트다. 변경한 Python의 Ruff 검사와 diff whitespace 검사도 통과했다.
api-svc는 아래의 기존 schema mirror 불일치 1건을 제외하여 **155건 통과**했고, 웹은 **3건 통과** 및 빌드
성공을 확인했다. 빌드에는 기존 500 kB 초과 chunk 경고가 남는다.

```bash
# voice-svc/backoffice/backend/
uv run pytest -m 'not pg' -q --tb=short \
  --deselect='tests/parity/test_parity_goldens.py::test_parity_golden_case[voice-lab-generation/run-state.json::remapLegacyConfigPath::4]' \
  --deselect='tests/parity/test_parity_goldens.py::test_parity_golden_case[voice-lab-generation/run-state.json::remapLegacyConfigPath::6]' \
  --deselect=tests/test_clients_components.py::test_build_clients_wires_the_ffmpeg_probe_into_the_fish_records \
  --deselect=tests/test_commands.py::test_copied_schema_and_seed_files_are_byte_identical
uv run voice-backoffice seed-emotion-scripts --files=hi.json --dry-run

# api-svc/
uv run pytest -q --tb=short \
  --deselect=tests/test_platform_schema_alignment.py::test_consolidated_stage_models_match_api_service

# voice-svc/backoffice/
npm test
npm run build
```

seed dry-run은 힌디어 감정 63줄·validation 5줄·design 3줄을 검증했고 외부 API 호출과 DB
쓰기는 0회였다. Voice PostgreSQL 테스트나 실제 provider generation은 실행하지 않았다.

## 기존 실패의 근거

변경이 없는 `82980c4`를 별도 scratch 디렉터리에 펼치고 같은 런타임으로 아래 테스트만
실행해 같은 실패를 재현했다. 이번 변경은 관련 기대값이나 테스트 조건을 완화하지 않는다.

| 테스트 | 원본에서도 확인한 실패 |
| --- | --- |
| `remapLegacyConfigPath::4` | golden의 `<CWD>` 표기가 실제 절대 작업 디렉터리와 다르다. |
| `remapLegacyConfigPath::6` | legacy Windows 경로 변환 결과가 golden의 `<PIPELINE_ROOT>/generation/config/…` 기대와 다르다. |
| `test_build_clients_wires_the_ffmpeg_probe_into_the_fish_records` | 설치된 FFprobe가 가짜 MP3를 검사해 포맷 오류를 반환하지만 테스트는 실행 파일 부재 메시지를 기대한다. |
| `test_copied_schema_and_seed_files_are_byte_identical` | 현재 schema 파일의 SHA-256이 기존 고정 기대값과 다르다. 힌디어 Voice seed로 실제 UUID를 추가한 결과가 아니다. |
| api-svc의 `test_consolidated_stage_models_match_api_service` | 제품 API에는 nullable `character_clip.use_when` (`TEXT`)과 `pick_role` (`VARCHAR(20)`)이 있지만 Backoffice의 현재 모델과 `82980c4` 원본에는 없어 schema assertion이 실패한다. |

API 테스트는 처음에는 제품 저장소 경로가 없어 실제 비교에 도달하지 못했다. 제공된
`api-svc` symlink와 `DEBUG=true` 환경에서는 schema assertion까지 도달하며, 같은 런타임과
수정하지 않은 테스트로 현재 Backoffice와 `82980c4` 원본의 실패를 각각 재현했다.
2026-10-07에 확인한 제품 API의 실제 원격 `main`은
`be66f13d4c6fa0568c560c712c35a8c52326995d`였다. 이 commit의 깨끗한 snapshot과 제품 작업
디렉터리의 비교 대상 metadata는 같았고, Backoffice 현재와 원본의 metadata도 같았다.

테스트가 비교하는 9개 테이블의 컬럼·타입·nullability·index·unique·foreign key 중 차이는
위의 두 컬럼뿐이다. `character_voice`와 `character_voice_language`도 일치한다. 두 컬럼은
제품 commit `8b80269`와 migration `110_clip_pick_guide`가 추가한 통화 클립의 AI 선택
설명과 선택 역할이며, 힌디어 locale이나 Voice 언어 저장 필드가 아니다. 기존 schema mirror의
후속 정비는 남아 있지만 이번 힌디어 변경에서 관련 모델이나 테스트 기대값을 변경하지 않는다.
이 검증은 모델 metadata를 비교한 것이며 실제 운영 DB의 migration 적용 여부를 증명하지 않는다.

제품 저장소가 worktree 옆 `api-svc`에서 접근 가능하면 다음 명령으로 assertion을 재현할 수 있다.

```bash
# api-svc/
DEBUG=true uv run pytest -q --tb=short \
  tests/test_platform_schema_alignment.py::test_consolidated_stage_models_match_api_service
```

## 실제 Voice를 준비하는 운영 순서

1. 힌디어 화자가 기본 감정 정의와 모든 대본을 검토해야 한다. mock 오디오 검증은 발음,
   자연스러움, 감정 강도나 실제 공급자의 힌디어 품질을 인증하지 않는다. RAVDESS 대역도
   힌디어 품질 인증이 아니라 참고 증거다.
2. 승인된 환경에서 `seed-emotion-scripts --files=hi.json`으로 대본을 적재하고
   `GET /api/v1/emotion-scripts?language=hi`의 enabled 줄을 확인해야 한다. 이번에는 dry-run만
   실행했다.
3. 실제 힌디어 baseline을 준비하고 `language=hi`인 별도 Voice를 만들어야 한다. 디자인에서
   힌디어 참조 대본을 선택하거나 직접 입력하고 결과를 들어야 한다. 보정 카탈로그가 요구한
   힌디어 성우 수를 충족하지 못하면 실패하며 다른 언어의 성우로 대체하지 않는다.
4. 정상 생성 잡에서 사람의 클립 심사, final gate, stress 및 acceptance 증거 수집을 완료해야
   한다. standalone 재검사에서는 `--voice-id=<힌디어 Voice UUID>`를 지정해야 한다.
   `accept-model --dry-run`으로 힌디어 대본과 호출 계획을 먼저 확인한 뒤 실행한다.
   `accept-model`은 합불 verdict를 만들지 않고 사람이 blind 청취에서 판정한다. `stress-test`의
   실패 exit code 2와 기존 pending·review·publish 정책은 유지한다.
5. 기존 발행 경로로 심사된 힌디어 Voice를 실제 발행한 후에만 해당 캐릭터 음성 묶음의
   api-svc admin `languages/hi` 행에 그 UUID를 연결해야 한다. 다른 언어의 실제 UUID를
   힌디어 자리로 사용하면 안 된다. 콘텐츠 hi closure promotion은 별도 chat-svc 검증과
   운영 절차를 완료해야 한다.

이 작업에서는 실제 음성 생성·DB 적재·심사·발행·배포나 commit·push를 수행하지 않았다.
