# 힌디어 지원의 변경 범위와 운영 절차

이 변경은 `origin/main 82980c4`에서 만든 `codex/hindi-locale` 브랜치의 Backoffice에 한정한다.
제품 서비스의 배포나 실제 Voice·콘텐츠 발행을 수행하지 않는다.

## 변경 범위

Backoffice `chat-svc`의 authoring 문서는 locale 허용 목록 없이 Unicode JSON과 revision
참조를 검증한다. 힌디어 이름·설명과 새 `persona-nari-hi-r1` revision을 저장하고 immutable
snapshot을 검증하는 회귀 테스트를 추가했다. `api-svc` admin의 `character_voice_language`도
언어 태그 문법만 검증하므로 서비스 코드는 바꾸지 않았다. `hi`, `hi-IN`, `fr`의 생성·교체·조회·삭제
계약을 인메모리 SQLite에서 확인한다. 이 테스트의 UUID는 임시 식별자이며 실제 Voice를 연결하지 않는다.

Voice 화면의 생성·디자인·감정 대본 선택 항목에 `hi`를 추가했다. 디자인 서비스도 `hi`를
허용하며, Voice 등록 시 힌디어 language와 provenance를 보존한다. 감정 기본 정의 7종의
표시 이름, 설명, `best_for`, `avoid_for`를 힌디어로 제공한다. `labels`와 `default_cues`는
기존 Fish identifier를 유지한다. 원장과 locale 문법에는 새로운 허용 목록을 만들지 않았다.

새 `resources/voice/seed-data/emotion-scripts/hi.json`은 감정 63줄, validation 5줄,
design 3줄을 담는다. 기존 언어의 대본 파일과 Voice seed는 수정하지 않았다. 생성 세트는
`hi→hi` 보정 카탈로그와 새 힌디어 보정 대본 28줄을 사용한다. 디자인 language,
baseline 중심 음색 대본 10줄, 인수 평문 12줄, 감정별 인수 대본 6줄, 감정별 억양 검사
대본 12줄도 Voice language로 선택한다. 억양 검사는 동일한 중립 문장을 7축의 cue로 읽어
어휘 차이를 통제하며 평서 10줄과 감탄 2줄을 사용한다.

배포 세트는 `voice_design.language_by_voice_language`, `base.script_file_by_voice_language`,
`emotion_loop.evidence_language_by_voice_language`에 힌디어 경로를 명시한다. 이 매핑은
원장의 locale 허용 목록과 별개이며 선택된 파일이 없으면 실패한다. 기존 언어와 과거 config의
기본 경로를 유지한다. 기존 run은 이미 저장한 감정 대본 snapshot을 재사용한다.

standalone `accept-model`·`stress-test`도 모델과 같은 원장 snapshot의 Voice 언어를 문맥에
전달한다. acceptance dry-run은 실제 실행과 같은 대본·캐시 selector를 사용한다. 원장 언어
누락·오류와 지정된 힌디어 파일 누락은 실패하며, 다른 언어의 evidence는
`<work root>/evidence/<language>/runs/`에 분리해 과거 한국어 오디오를 재사용하지 않는다.
Voice 검증 결과와 기존 실패의 재현 근거, 실제 음성 준비 절차는
[힌디어 Voice 준비 상태](../../voice-svc/docs/HINDI-READINESS.md)에 정리했다. 콘텐츠 locale
closure와 promotion의 완료 여부는 별도 chat-svc 검증 결과를 확인해야 한다.

## 검증 방법과 한계

실제 힌디어 입력과 새 정의를 먼저 테스트로 재현한 뒤 코드를 확장했다. 생성 테스트는 실제
pipeline과 worker preflight를 실행하되 외부 API·오디오 인코더·임베딩·DB를 가짜 구현으로
대체한다. 힌디어 카탈로그 검색부터 디자인, baseline, 감정 수집, 사람의 클립 심사 대기,
재개 후 인수·억양 검사까지 힌디어 텍스트가 전달되는지 확인한다. 대본 누락과 힌디어 성우
부족은 실패하며 다른 언어의 Voice로 대체하지 않는다. 후보는 기존 pending 상태로 등록되고
기존 심사·발행 정책을 유지한다. 자동 인수 증거의 `verdict_by`도 `human`이다.

다음 명령은 로컬 검증에 사용할 수 있다. PostgreSQL 테스트는 disposable DB 없이 실행하지 않는다.

```bash
# chat-svc/
uv run pytest -m 'not pg' -q

# api-svc/
uv run pytest -q

# voice-svc/backoffice/backend/
uv run pytest -m 'not pg' -q
uv run voice-backoffice seed-emotion-scripts --files=hi.json --dry-run

# voice-svc/backoffice/
npm test
npm run build
```

`82980c4` 원본에서도 Voice 테스트 4건이 실패하는 것을 확인했다. 두 `remapLegacyConfigPath`
parity case는 기존 Windows·작업 디렉터리 기대값에 의존하고, FFprobe 연결 테스트는 로컬에
설치된 FFprobe와 가짜 MP3가 충돌하며, schema byte 동일성 테스트는 현재 파일과 기존 해시가
일치하지 않는다. api-svc의 `test_consolidated_stage_models_match_api_service`는 제품 저장소
경로와 `DEBUG=true` 환경을 제공한 뒤에도 현재 코드와 `82980c4` 원본에서 같은 schema
assertion으로 실패한다. 최신 원격 제품 API `be66f13`의 nullable `character_clip.use_when`
(`TEXT`)과 `pick_role` (`VARCHAR(20)`) 두 컬럼이 Backoffice 모델에 없는 기존 불일치다.
비교 대상 Voice 언어 매핑 테이블은 일치하며 이 차이는 통화 클립 선택 metadata에 해당한다.
자세한 비교 범위와 재현 방법은 [Voice 검증 기록](../../voice-svc/docs/HINDI-READINESS.md)에
남겼다. 이 문제들은 힌디어 구현과 별개이며 이번 변경에서 기대값이나 테스트 조건을 완화하지 않는다.

대본의 자동 검증과 가짜 오디오 테스트는 힌디어 발음, 자연스러움, 감정 표현이나 실제 공급자
품질을 인증하지 않는다. 기존 RAVDESS 비교는 참고 증거이며 힌디어 품질 인증으로 간주하지 않는다.
실제 provider generation도 이번 작업에서 호출하지 않았다.

## 남은 운영 작업

1. 힌디어 화자가 새 감정 정의와 모든 대본을 검토해야 한다. 실제 오디오를 듣고 발음과 문장
   자연스러움, 감정 강도, 억양 기준의 적합성을 확인해야 한다. 대본 변경은 기존 발행된
   모델이나 심사 결과를 소급해서 바꾸지 않아야 한다.
2. 운영자는 승인된 환경에서 `seed-emotion-scripts --files=hi.json`으로 대본을 적재하고
   `GET /api/v1/emotion-scripts?language=hi`에서 enabled 줄을 확인해야 한다. 이 작업에서는
   `--dry-run`만 실행했으며 실제 DB에 적재하지 않았다.
3. 실제 힌디어 baseline을 준비하고 `language=hi`인 별도 Voice를 만들어야 한다. Fish 디자인
   힌트의 요청 계약은 [공식 Voice Design 문서](https://docs.fish.audio/features/voice-design)에
   따른다. 실제 생성 결과는 사람이 확인해야 하며 다른 언어 Voice UUID로 채워서는 안 된다.
   보정 카탈로그에 요구한 수의 힌디어 성우가 없으면 작업을 중단하고 성우를 준비해야 한다.
4. 정상 생성 잡에서 사람의 클립 승인과 기존 final gate, stress, acceptance 검사를 완료한 뒤
   기존 발행 경로로 심사된 Voice를 발행해야 한다. 발행 후에만 api-svc admin의 해당 묶음
   `languages/hi` 행에 그 힌디어 Voice UUID를 연결해야 한다.
5. chat-svc 제품 콘텐츠는 `<base>-hi-v<N>` 또는 `<base>-hi-r<N>`의 새 revision으로 저작해야
   한다. 기존 ko asset을 덮어쓰지 않아야 하며 prompt chain 재발급은 제품 저장소의
   `scripts.db_ops.content_release bump` 경로를 사용해야 한다. Backoffice validation,
   eval-svc 증거와 review를 거친 후 기존 promotion 절차로 발행해야 한다. 이번 테스트의
   힌디어 persona는 테스트 입력이며 제품용 콘텐츠를 대신하지 않는다.
