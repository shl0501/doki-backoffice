# 콘텐츠 정의 DB 서빙 구현 기록 (2026-08-13)

- 작업 브랜치: `feat/content-definitions-db-serving`, base `3145bee` (main). **아직 미머지**
- 계획 정본: `docs/superpowers/plans/2026-08-12-content-definitions-db-serving.md`
- 설계 정본: `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`
  (D1~D8 결정표와 §5 스키마·§7 publish·§9 배선·§11 마이그레이션 함정이 여기 있다)
- 실행 규약: 태스크마다 implementer → reviewer → (필요 시) fix round. 태스크별 진행·판정은
  `.superpowers/sdd/2026-08-12-content-definitions-db-serving/progress.md`(ledger)가 원장이다.

이 문서는 "무엇을 만들었는가"보다 **어떻게 이 구조에 도달했는가**를 남긴다. 왜 콘텐츠 본문이
JSONB가 아니라 TEXT인지, 왜 콘텐츠 테이블만 별도 MetaData에 있는지, 왜 파이프라인 캐시 키에
revision 세 개가 들어가는지 — 전부 diff가 설명하지 못하고 대부분 리뷰 사이클에서 발견된
결함의 흔적이다.

## 1. 요약

| 축 | 결과 |
|---|---|
| 베이스라인(main `3145bee` + 당시 워킹 트리) | `uv run pytest -q` **2 failed, 1299 passed, 74 skipped** — red 2건은 병행 세션 소유 |
| 최종(도커 없음) | `uv run pytest -q` **1428 passed, 129 skipped**, 실패 50건은 전부 병행 세션 소유(`causal_challenge` 계열) |
| 최종(PG 게이트) | `RQC_DATABASE_URL=... uv run pytest -q -m pg` **131 passed** |
| ruff | 신규 0. 기존 1건(`docs/character-authoring/.../validate_portfolio.py` I001, 병행 세션 소유) |
| 프론트 | `cd apps/poc-web && npm run build` (`tsc -b && vite build`) 통과 |
| 마이그레이션 | `alembic current` = `0002_content_definitions (head)`. 빈 스키마 fresh-path 테스트 통과 |
| 콘텐츠 발행 | `publish` → 정의 31 / pointer 5, `verify` → `driftCount: 0` |
| 커밋 | **55개** (설계 1 + 계획 4 + 태스크 40 + fix round 7 + 문서 3). 이 문서 커밋이 56번째 |
| 코드 규모 | 90 파일 `+17,392 / −726` (계획·설계 문서 9,772행 포함). 문서 제외 시 86 파일 `+7,620 / −726` |
| 신규 파일 | `src`/`tests` 아래 37개 |

**게이트 판정 방식이 이번 작업에서 특이하다.** 워킹 트리를 병행 세션과 공유했고 그 세션의
미완 작업이 수시로 collection을 깨뜨려, 절대 통과 수로는 판정이 불가능했다. 그래서
`.superpowers/sdd/<plan>/gate.sh`를 두고 **실패 노드의 소유권**으로 판정했다 —
`foreign-patterns.txt`에 없는 실패가 하나라도 있으면 자동 통과시키지 않고 내 변경 파일 목록과
에러 첫 줄을 함께 출력해 사람이 귀속을 판단한다. 이 방식 자체가 한 번 나를 구했고(§4.6),
한 번은 내가 그 목록을 잘못 만들어 태스크 하나를 헛돌게 했다(§4.7).

### 커밋 트레일

```text
5ba2f61 docs(specs)  설계 정본 저작 (독립 리뷰 3종으로 blocker 4건 반영해 v1.1)
9007d85 docs(plan)   4개 페이즈 38 태스크 계획 (정합성·커버리지 검사로 blocker 8건 반영)
c26166f docs(plan)   Phase 0 베이스라인 기록 — red 2건이 병행 세션 소유임을 명시

--- Phase 1: 챕터 모듈 registry 수렴 (거동 불변) ---
d67af9f feat(chapter)     계약 빌더 3종에 assets 키워드 옵션
bb8989d feat(chapter)     parse_chapter_assets 순수 파서 공개
5328050 feat(chapter)     module_registry 신설 — 챕터 카탈로그 정본
1b5a9a0 refactor(poc-api) poc_api/chapters.py를 위임 껍데기로 축소
e529b01 refactor(progression) _CONTRACT_BUILDERS 제거
f2ee8bd docs(plan)        untracked 대상은 편입/변경 분리 커밋 규칙 추가
58f9177 refactor(storage) split_serde의 poc_api 역방향 import 절단

--- Phase 2: 콘텐츠 저장소와 publish ---
2d76533 feat(storage)     콘텐츠 테이블 2개 (별도 MetaData) + alembic 0002
52e495c test(migrations)  빈 스키마 fresh-path 테스트 (격리 스키마, function-scope)
706b7d4 docs(plan)        git 되돌리기 명령 전면 금지 (인시던트 기록)
0031731 test(content)     pg_content_clean fixture
b6103d8 test(content)     그 fixture가 실제로 정리함을 증명 (fix round)
bec855e feat(ports)       ContentDefinitionSource 포트
e00ce65 style(ports)      import 정렬
dab7d5e refactor(domain)  로더 3종 파싱/IO 분리 (생성자 시그니처 불변)
15ff6f4 test(content)     레거시 persona 두 분기 field-level parity (fix round)
b68630a feat(domain)      character-quest-v1 스펙과 파서
0594d92 feat(adapters)    파일 콘텐츠 source
7d54a14 feat(domain)      타입별 resolver
1da42cc feat(adapters)    PostgreSQL 콘텐츠 source
f813644 feat(content-cli) publish 로더 — 인코딩·revision 도출·교차 참조 검증
97230b1 feat(content-cli) publish/verify — 단일 트랜잭션, hash 강제
2c71b07 feat(content-cli) relationship-quest-content 콘솔 스크립트
ba0a503 docs(plan)        발행분과 pg 테스트가 네임스페이스를 공유한다는 사실 기록
7cc105f test(content-cli) 회귀 가드 2건 강화 (fix round)
142d449 test(content)     파일/pg 계약 테스트 — 같은 스펙·같은 digest

--- Phase 3: 서빙 전환 ---
3c3b918 test(content)     pg_content_clean이 teardown에서도 비우도록
e96a856 feat(quest)       한서윤·왕다경 quest 자산 저작
fcaa2fc feat(serde)       snapshot_from_rows에 자산 주입 매개변수
fa8832f feat(storage)     run의 content_revisions pin 쓰기·읽기
3b6e92e feat(storage)     재수화가 pin된 chapter_asset revision을 해석
72d1b57 feat(poc)         모델 설정을 콘텐츠에서, apiKeyEnv로 키 배선
b0e3a5f fix(poc)          default_role_clients() 제거 일원화 (fix round)
7126fbf feat(poc)         캐릭터 pin dict → quest 해석, 팩토리 lazy화
bd00dae refactor(worker)  워커도 run pin으로 콘텐츠 해석
5341fcf fix(poc)          파이프라인 캐시 키에 세 revision 포함
e782d6b test(poc)         construction이 콘텐츠 source를 안 건드림을 증명 (fix round)
ffe0761 feat(poc)         carryover 선행 검증을 quest 시퀀스에서 유도
d10b970 test(poc)         서빙 경로가 콘텐츠 파일을 읽지 않음을 고정

--- Phase 4: 카탈로그와 프론트 ---
3fc1ba0 test(poc)         ch2/ch3 계약 빌더 seam 커버리지 (fix round)
2ac30df feat(poc-api)     list_characters 카탈로그 조합
5c2b298 feat(poc-api)     GET /v1/characters
06c1859 feat(poc-web)     카탈로그를 API에서 가져온다
7111850 feat(poc-web)     선택 화면을 카탈로그 API에 배선
9b687d5 chore             progress.ts 편입 (손대지 않은 상태)
bba90a0 chore             progress.test.ts 편입 (손대지 않은 상태)
7f0ce4f refactor(poc-web) 하드코딩 카탈로그 삭제와 순서 결합 해소
b11349f test(content)     픽스처 캐릭터가 코드 변경을 요구하지 않음을 증명
a97b61e docs              콘텐츠 저장소와 publish 절차 기록

--- 최종 리뷰 fix wave ---
dbf2c0a test(poc)         서빙-평가 pin parity 가드 복원 (must-fix)
dfd52e8 test(poc)         파일 adapter 폴백을 잡도록 no-files 가드 강화
2af2e91 docs              pg hazard·DB 조건부·챕터 추가 절차 문서화
```

## 2. 무엇이 들어갔나

**저장소 (§5).** `content_definitions`(`(kind, revision)` PK, `content` TEXT, `content_hash`,
`published_at`)와 `content_pointers`(`(kind, key)` PK, FK). 다섯 kind는
`persona | relationship_profile | quest | chapter_asset | model_config`이고, pointer는
revision을 호출자가 모르는 두 종(`quest`←characterId, `chapter_asset`←chapterId)만 갖는다.

**포트와 이중 adapter (§8).** `ports/content_registry.py`의 `ContentDefinitionSource`
(`raw`/`pointer`/`list_pointers` 3메서드) 아래 `adapters/content/file_source.py`와
`pg_source.py`. **평가·테스트는 파일, 서빙은 pg**이며 `tests/test_content_registry_contract.py`가
두 구현이 같은 revision에 같은 스펙·같은 digest·같은 컴파일 프롬프트를 내는지 고정한다.
기존 로더 3종은 파일 IO와 순수 파싱으로 갈라 양쪽이 **같은 파서 함수**를 쓴다.

**quest (§6).** `character-quest-v1` — `characterId`, `personaRevision`, `display`,
`chapters[{chapterId, profileRevision}]`. 챕터 순서·carryover 선행 목록·카탈로그 `number`가
이 배열에서 파생된다. `data/quests/`에 한서윤·왕다경 2개.

**publish (§7).** `relationship-quest-content publish|verify`. `data/` 트리를 로드해 인코딩
규칙(BOM/CRLF/NUL 금지)과 kind별 revision 도출, 교차 참조(§6.2 7개)를 검증한 뒤 단일
트랜잭션으로 INSERT + pointer upsert. **이미 발행된 revision의 hash가 다르면 전체 중단**한다.

**서빙 배선 (§9).** run 생성이 quest→binding→assets를 해석하고 세 revision을
`chapter_runs.content_revisions`에 pin한다. 재수화와 워커는 pointer가 아니라 **pin**을 읽고,
파이프라인 캐시 키에도 세 revision이 들어간다. `PocPipelineFactory`는 캐릭터를 기동 시
열거하지 않고 revision 키로 lazy 해석한다.

**카탈로그 (§10).** `list_characters()`가 quest(콘텐츠) × `chapter_module`(코드)을 조합하고
`GET /v1/characters`가 노출한다. `apps/poc-web/src/config/catalog.ts`는 삭제됐다.

**챕터 모듈 registry (§9.1).** 흩어져 있던 `poc_api/chapters.py:CHAPTERS`와
`chapter_progression.py:_CONTRACT_BUILDERS`가 `domain/chapter/module_registry.py`로 수렴했고,
`adapters/storage → poc_api` 역방향 import가 끊겼다.

## 3. 설계 정본과의 편차 (요약 — 근거는 설계 문서 §5.2, §5.3)

| 편차 | 이유 |
|---|---|
| 본문이 JSONB가 아니라 **TEXT**(원본 바이트) | 세 로더가 `sha256(파일 raw bytes)`를 `source_digest`로 스펙에 싣고 그 값이 Langfuse managed prompt 메타데이터로 나가 왕복 검증에 쓰인다. JSONB는 키 순서·공백을 보존하지 않아 재직렬화하면 **정상 데이터에서도** parity가 전량 깨진다 |
| `chapter_asset`만 파일 stem ≠ revision | 그 세 파일에는 `revision` 필드가 없고 `_CHAPTER_ASSET_FIELDS`가 exact-match라 키를 추가할 수 없다. payload의 `chapterAssetId`를 revision으로 쓰고 파일명 검증에서 제외 |
| 콘텐츠 테이블만 **별도 MetaData** | 0001이 "호출 시점의 살아있는 schema.py"를 `create_all` 하므로, 같은 metadata에 두면 fresh DB에서만 0002가 DuplicateTable로 죽는다(§11.1) |
| `content_revisions` 컬럼은 `sa.inspect` 가드 아래 추가 | 이 컬럼은 chat metadata 소속이라 위 회피가 불가능하다 |

## 4. 리뷰 사이클이 잡아낸 것

### 4.1 계획 문서 자체가 두 번 틀렸다

`verify()`의 브리프 코드가 pointer의 대상 정의가 아직 `missing_in_db`일 때 pointer까지
이중 보고해서 **계획서 자신의 테스트가 실패**했다(9개 기대, 13개 발생). 계획의 테스트와 Task 12
인수 기준이 둘 다 "미발행 트리에서는 `missing_in_db`만"을 요구하므로 의도는 명확했고, 구현자가
코드를 의도에 맞췄다. 리뷰어가 FK 제약을 근거로 그 건너뛰기가 진짜 드리프트를 가리지 않음을
독립 확인했다.

Task 6 브리프에는 `SplitChapterRuntime.start()`로 자산을 넘기는 부분이 빠져 있었다. 그대로
두면 **서빙이 조용히 디스크를 읽는다** — D1이 무너지는 자리인데 아무것도 터지지 않는다.
구현자가 발견해 고쳤다.

### 4.2 "실패할 수 없는 테스트"가 아홉 번

이 작업의 fix round는 사실상 전부 같은 유형이었다.

- 저장소를 더럽히지 않고 "비었다"를 확인 → 정리 픽스처를 통째로 지워도 통과
- 파리티를 증명한다면서 "타입이 다르고 revision이 맞다"만 확인 → 클래스메서드 승격으로 출력이
  달라져도 통과
- 멱등성을 **빈** 저장소에 두 번 돌려 확인
- "전체 중단"을 확인한다면서 **INSERT가 시도조차 안 된** 행의 부재를 단언 → 트랜잭션이 없어도 통과
- 지연 로딩을 증명한다면서 팩토리 생성 **전에** 소스를 다 채워둠 → eager 구현도 통과
- 챕터 자산 중복 검사를 같은 파일 복제로 확인 → 기존 chapterId 검사가 먼저 걸려 새 검사를 지워도 통과

여기서 교훈은 두 가지다. 첫째, **계획서가 지정한 테스트 코드도 검증 대상**이다 — 위 여섯 중
다섯이 계획서에서 그대로 온 것이었다. 둘째, "이 테스트가 실패하는지 확인하라"는 지시로도
부족했다 — 한 번은 계획서가 제시한 **sabotage 절차 자체가 실패시킬 수 없는 것**이었다
(publish의 바이트 왕복 보장 때문에 저장 텍스트 재해싱은 항상 참). 그래서 후반 태스크부터는
"각 테스트마다 프로덕션을 한 줄 어떻게 바꾸면 실패하는가"를 리포트에 적게 했고, 리뷰어가 그
주장을 재현하게 했다.

### 4.3 pin이 기록돼도 대사는 옛 콘텐츠로 나올 수 있었다

Task 6 리뷰가 잡았다. run 행의 `content_revisions`는 정확한데
`PocRunStore._pipeline_for`의 캐시 키가 `(character_id, chapter_id, archive_digests)`라,
발행을 사이에 둔 두 run이 같은 캐시된 파이프라인을 공유한다 — **DB 기록은 맞고 생성되는 대사는
틀린** 상태다. 계획이 이걸 Task 7로 미뤄 뒀으므로 숨겨진 결함은 아니었지만, 그때까지 "pin 권위"는
절반만 참이었다. 흥미롭게도 **워커는 이미 옳았다** — Task 6b 구현자가 같은 통찰을 독립적으로
재발견해 세 revision을 키에 넣고 실패 가능한 테스트로 증명했다.

### 4.4 D1을 지키던 가드가 가장 흔한 회귀를 못 잡았다

최종 리뷰가 잡았다. `test_serving_reads_no_files`는 `load_chapter_assets` 다섯 참조와
`Local*Registry.resolve` 셋을 막았지만 **`FileContentSource`는 막지 않았고**, 두 테스트 모두
source를 명시 주입했다. 그래서 이 설계에서 가장 일어나기 쉬운 회귀 — 누가 `content_source=`를
빠뜨리거나 `RQC_DATABASE_URL` 처리가 바뀌어 저장소가 파일 adapter로 폴백하는 것 — 앞에서
가드가 초록으로 남는다. 재리뷰어가 실제로 확인했다: 폴백을 만든 상태에서 **강화 전 가드는
2/2 통과**했고, `file_source._load_json`을 막은 뒤에는 두 테스트가 정확히 그 지점에서 실패한다.

### 4.5 브리프가 지목한 파일이 세 번 틀렸다

"이 테스트를 고치라"고 한 파일에 그 테스트가 없었고(실제는 `test_content_loader.py`),
Task 2 브리프의 테스트 코드가 import를 빠뜨리고 응답 본문 경로도 틀렸으며
(`json()["message"]` vs 실제 `json()["detail"]["error"]["message"]`), Task 9 브리프의 행번호는
병행 세션 편집으로 이미 낡아 있었다. 셋 다 구현자가 grep으로 실제 위치를 찾아 고치거나
막혔음을 보고했다.

### 4.6 게이트 스크립트가 이름 필터로는 부족했다

병행 세션이 `split_generation.py`를 편집하면서 **전혀 다른 이름의** 테스트 6개가 collection
단계에서 죽었다. `causal_challenge` 패턴만 보던 게이트는 이걸 "내 실패"로 분류했다. 그래서
게이트를 고쳤는데 **자동 통과 방향이 아니라 반대 방향으로** 고쳤다 — 패턴에 안 걸리는 실패가
있으면 통과시키지 않고 내 브랜치 변경 파일 목록과 에러 첫 줄을 출력해 사람이 귀속을 판단하게 했다.
패턴 추가 시 근거를 주석으로 남기게 한 것도 같은 이유다(넓히는 것은 내 실패를 감추는 행위가
될 수 있다).

### 4.7 컨트롤러가 소유권을 잘못 판단했다

위 6개 파일을 통째로 "병행 세션 소유"로 금지 목록에 넣었는데, 실제로는 전부 tracked·clean인
**남의 것이 아닌** 파일이었다. 그 세션의 편집이 끝나자 전부 통과했다. 이 잘못된 분류 때문에
Task 5 구현자가 브리프가 요구한 `test_poc_generation.py` 수정을 못 하고 우회 구현
(`default_role_clients()`를 private 헬퍼 뒤에 살려둠)을 했다. **구현자가 모순을 조용히 넘기지
않고 멈춰 보고한 덕에** 발견됐고, 목록을 정정한 뒤 수정 라운드로 원복했다. 이후
`foreign-patterns.txt` 맨 위에 "일시적 고장과 소유권을 혼동하지 말 것 — 넣기 전에 `git status`로
dirty 여부를 확인한다"를 남겼다.

### 4.8 `git stash` 인시던트

한 구현자가 RED 재현을 위해 이미 커밋된 파일에 `git stash push`(아무것도 안 쌓임)를 걸고
이어서 `git stash pop`을 실행했다. 그 결과 **2026-08-09 `codex/persona-r5-carryover` 브랜치의
무관한 stash**를 꺼내려 했고, 병행 세션의 미커밋 파일과 충돌해 거부됐다. 적용 전 거부라 피해는
없었으나(stash 목록 불변·충돌 마커 0·MERGE_HEAD 없음을 확인), 성공했다면 3일 전 스냅샷이
미커밋 작업 70여 건 위에 덮였을 것이다. 이후 계획서 Global Constraints에
`git stash`/`checkout --`/`restore`/`clean`/`reset --hard` 전면 금지를 추가했다.

## 5. 알려진 제한

### 5.1 이관 범위 — `data/`가 전부 DB로 간 것이 아니다

| 디렉토리 | 파일 | DB | 비고 |
|---|---|---|---|
| `personas/` | 7 | 7 | |
| `relationship_profiles/` | 6 | 6 | |
| `chapters/` | 3 | 3 | |
| `models/` | 13 | 13 | |
| `quests/` | 2 | 2 | 이번에 신설 |
| `prompts/` | 18 | — | **의도적 제외(D7)** — 지시문 골격이 `split.py` 컴파일러라 템플릿화가 별도 설계 |
| `evaluators/` | 6 | — | **의도적 제외** — Langfuse가 채점을 실행하는 judge 정본, 서빙 경로 밖 |
| `evaluation/` | 84 | — | **의도적 제외** — Golden 데이터셋은 재현성 때문에 git |

### 5.2 "서버가 `data/`를 읽지 않는다"는 조건부다

`RQC_DATABASE_URL`이 없으면 POC는 의도적으로 파일 adapter로 폴백한다
(`poc_api/app.py`의 `default_content_source()` 분기). 이 주장은 **DB 배포에 한정**되며
CLAUDE.md §2와 README에 조건을 명시했다. 평가 파이프라인은 D6에 따라 계속 파일을 읽는다.

### 5.3 챕터는 여전히 코드 소유다

이건 이 설계의 중심 선택이다(캐릭터=콘텐츠, 챕터=코드). 신규 챕터는 `module_registry.py`
항목 + `data/chapters/` 자산 + publish가 필요하고, 프론트의 `ChapterId`도 리터럴 유니온이라
서버가 아는 새 챕터 모듈은 런타임 가드가 조용히 걸러낸다. 이 비대칭을 CLAUDE.md에 적었다.

### 5.4 보류된 태스크 1건

Phase 3 Task 9 — 평가 CLI가 quest에서 pin을 유도하도록 고치는 작업이 막혔다.
`evaluation/cli.py`에 병행 세션의 미커밋 변경이 400줄 추가·164줄 삭제로 들어가 있고 브리프의
행번호도 낡았다. **다만 없어졌던 parity 가드는 복원했다**
(`tests/test_poc_generation.py::test_evaluation_arm_pins_match_the_quest_it_measures`) — 평가
arm의 pin이 quest 선언과 갈라지면 이 테스트가 잡는다. 평가 CLI가 한서윤만 알아서 검사도
한서윤 한정이다(왕다경은 평가 arm에 존재하지 않음).

### 5.5 최종 리뷰가 ship-and-track으로 분류한 것

- `evaluation/local_prompt_blueprint.py`의 네 번째 `_CONTRACT_BUILDERS` 사본 — "정본 하나"가
  서빙에서는 참이나 저장소 전체로는 아직 아니다
- `chapter_runs.persona_revision`이 write-only — 양쪽 읽기 경로가 quest에서 persona를 재유도한다.
  pin된 행에는 무해하나 0002 이전 행에는 더 약하다(그 행은 현재 pointer로 재해석된다)
- `apps/poc-web/src/state/progress.ts`(+테스트) 426줄이 소비자 없이 편입됨 — `useProgress.ts`는
  여전히 untracked이고 실제 배선은 `ProgressContext.tsx`다
- `kind` 컬럼에 CHECK 제약 없음 (publish가 유일한 writer이고 검증한다)
- `chapter_asset`/`quest` 스펙에 `source_digest`가 없어 digest parity가 포트 레벨에서만 검사됨
- 계약 테스트가 pg 전용이라 DB 없는 기본 게이트는 file↔pg parity를 안 돈다
- 컴파일 프롬프트 byte-parity가 ch1만 커버

### 5.6 운영 함정

- **pg 스위트를 돌리면 발행분이 지워진다.** `pg_content_clean`이 테스트 전후로 truncate한다.
  실측: 스위트 후 `verify`가 `driftCount: 31`. 복구는 `publish --data-dir data` 한 번.
- 배포 순서는 `alembic upgrade head` → `publish`. publish는 서버 재시작을 요구하지 않지만
  **반영 범위는 카탈로그와 이후 새로 만들어지는 run**이다. 진행 중 run은 pin을 계속 쓴다.
- 발행 콘텐츠와 테스트 픽스처가 같은 네임스페이스를 쓴다. 픽스처 revision에는 `fixture-` 접두사.

## 6. 다음 단계

1. **머지 판단** — 최종 리뷰 판정은 Ready. 브랜치는 미머지 상태다.
2. **Task 9 재개** — `evaluation/cli.py`가 병행 세션에서 풀리면 평가 arm의 pin을 quest에서
   유도하도록 고친다. 복원해 둔 parity 가드가 그 작업이 옳게 됐는지 증명한다.
3. **5.5의 ship-and-track 항목** 처리. 우선순위는 네 번째 `_CONTRACT_BUILDERS` 사본과
   write-only `persona_revision`이다 — 둘 다 "정본 하나"라는 이 작업의 전제에 난 구멍이다.
4. **프롬프트 번들 DB 이관**(D7이 미룬 것)은 별도 설계가 선행돼야 한다. 지시문 골격
   템플릿화는 Langfuse managed prompt의 런타임 소스화와 함께 판단하는 것이 자연스럽다.
5. 프론트 테스트 러너 부재 — `apps/poc-web`에 vitest가 없어 커밋된 `*.test.ts`가 실행되지
   않는다. 도입 시 `tsconfig.app.json`의 `exclude`를 지운다.

## 7. 최종 리뷰 fix wave (2026-08-13, base `a97b61e`)

whole-branch 리뷰가 "Ready with follow-ups"로 판정하고 must-fix 1건을 냈다. 3커밋으로 처리한 뒤
재리뷰가 **Ready**를 확인했다.

### 7.1 must-fix — 서빙-평가 pin parity 가드가 사라졌다 (`dbf2c0a`)

이 브랜치 이전에는 `test_profile_revision_map_matches_evaluation_arm`이 서빙과 평가의 하드코딩
dict가 같은지 단언했다. 브랜치가 서빙 dict를 지우면서(quest가 대체) 그 테스트도 사라졌는데,
**보증이 지키던 대상은 오히려 커졌다** — quest가 정본이 되고 서빙은 거기서 유도하는데 평가는
자기 사본을 쓴다. 새 프로필 revision을 발행하고 quest를 옮기면 이후 Golden run이 서비스되지 않는
조합을 측정하면서 초록으로 통과한다. 리뷰어가 정확히 분리했다: **Task 9(평가 CLI 수정)는 계속
보류해도 되지만 단언은 이 브랜치가 소유한 파일에서 10줄로 복원 가능하다.**

### 7.2 D1 가드 강화 (`dfd52e8`)

§4.4 참조. `file_source._load_json`을 `_forbid_file_content`에 추가했다. 재리뷰어가 폴백
sabotage로 강화 전 가드의 무력함과 강화 후의 검출을 모두 재현했다.

### 7.3 문서 공백 3건 (`2af2e91`)

pg 스위트가 발행분을 지운다는 사실(기존 §9-18은 "`pg_clean`이 안 비운다"라 오히려 안심시켰다),
"서버가 파일을 안 읽는다"의 `RQC_DATABASE_URL` 조건, 새 **챕터** 추가 절차(캐릭터 추가만
설명돼 있었다).

### 7.4 게이트

```text
gate.sh                              EXIT 0 (집중 영역 139 passed)
uv run pytest -q                     1428 passed / 129 skipped (실패 50건 전부 병행 세션)
RQC_DATABASE_URL=... pytest -q -m pg 131 passed
cd apps/poc-web && npm run build     통과
publish → verify                     정의 31 / pointer 5, driftCount 0
```
