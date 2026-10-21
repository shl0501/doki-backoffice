# 생성 파이프라인 설계 — 임의 base·승격·사람 검토

> **폐기(2026-10-21).** s2.1 감정 클론 생성 방식은 더 쓰지 않는다 — 새 잡·재개는 410 이다. 현행 생성 방식은
> base 하나이고 근거는 [`docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md#voice-생성-방식) §Voice 생성 방식.
> 이 문서는 옛 런·잡 기록을 해석하기 위해 그대로 남긴다.

> 이 문서는 **왜 그렇게 도는가**를 담는다. 무엇을 하는가는 코드가, 필드의 모양은
> [`docs/JSON-FORMATS.md`](../../../docs/JSON-FORMATS.md)가 말한다. worker 와의 프로토콜은
> [`runner-protocol.md`](runner-protocol.md), 게이트 임계의 출처는
> [`emotion/reference.md`](../../../archive/voice-lab-research-20260916/voice-lab/docs/emotion/reference.md)(보관)에 있다.

오케스트레이터 `app/generation/pipeline.py` · 상태 `app/generation/run_state.py`(I/O)와
`app/domain/voice/run_state.py`(스키마·예산) · 작업공간 `app/generation/workspace.py` ·
스테이지 `app/generation/stages/{calibration,design_base,emotion_loop,finalize}.py` ·
순수 전이 `app/domain/voice/{promotion,clip_review,rebuild}.py`
(경로는 `backoffice/backend/` 기준) · 실행 `uv run voice-backoffice pipeline --config=<세트>`

**한 줄**: 4스테이지 파이프라인 하나가 `state.json` 한 파일에 진행을 적어 가며 돌고,
사람이 개입해야 하는 자리에서만 `awaiting_user`로 멈춘다.

---

## 1. 세트와 런의 관계

> **세트는 이제 "생성 프로필"이다 — 정책이지 성우가 아니다.** 옛 voice-lab 에서는 성우 하나 = 설정 파일 하나였다
> (`1ai`·`3ai` 가 base ID·성우 이름·서명 대사·모델 이름 규칙을 들었다). 지금은 성우가 Voice 원장에 있고, 잡이
> `voice_id`·baseline 을 싣고 오면 worker 가 **baseline 의 Fish ID 를 base 로, Voice 이름을 `voice_actor_name` 으로
> 덮어쓴다.** 그래서 파일에서 실제로 쓰이는 것은 규칙(승격·사람 검토·게이트·예산·공개 범위)뿐이다.
> `config/profiles.json` 이 세트마다 표시 이름·설명·**새 잡에 쓸 수 있는지(`new_jobs`)**를 적는다.
>
> | 프로필 | 새 잡 | 무엇 |
> |---|---|---|
> | `standard` (표준) | ✅ | anyvoice 정책(neutral 승격 + 사람 클립 검토, 모델 private). 모델 이름은 `{voice}-{title_ko}-{version}` |
> | `smoke` (빠른 확인) | ✅ | 파이프라인이 도는지만 보는 초소형 |
> | `anyvoice` · `1ai` · `3ai` | — | 예전 세트. 그 런을 **재개할 때만** 쓰인다(재개는 잡의 원래 세트를 그대로 쓴다) |
>
> 화면은 `GET /generation-profiles` 로 이 목록을 받아 새 잡용만 보여 준다. 예전 세트 파일을 지우지 않는 이유는
> 진행 중이던 런의 `state.config_path` 가 그 파일을 가리키기 때문이다. worker 는 여전히 모든 세트를 하트비트로
> 신고한다 — 신고에서 빼면 예전 런의 재개 잡을 아무도 집어 가지 않는다.

`resources/voice/config/pipeline-config.<세트>.json` 하나가 세트 하나를 정의한다. 세트 이름(`set_name`)은
**검증 캐시·레지스트리 폴더를 가르는 열쇠**이고, `voice_actor_name`은 제작 이력이 달릴
PostgreSQL 원장의 성우 이름이다. 둘은 다르다 — `3ai` ≠ `3-ai`. 세트 이름에서 성우 이름을
유추하지 않는 이유는 원장의 이름이 사람이 정한 것이고 파일명 규칙과 무관하기 때문이다.

`set_name`은 그대로 폴더 이름(`stress-<세트>-…`·`acceptance-<세트>`)이 되므로 검증기
(`validatePipelineConfig`)가 **점·공백처럼 폴더명에 못 쓰는 글자를 거절**한다. 어긋난 이름이
통과하면 캐시 경로가 통째로 빗나가 이미 만든 검증 음원을 다시 만든다(과금).

현재 커밋된 세트는 넷이다.

| 세트 | 성격 | base | 특징 |
|---|---|---|---|
| `1ai` | 운영 세트 | 클론된 base | 감정 게이트 on |
| `3ai` | 운영 세트 | `base.reference_id` 고정 | 감정 게이트 on |
| `smoke` | 축소 E2E | — | 인수 증거·스트레스 off |
| `anyvoice` | **임의 base 잡 전용** | 잡이 주입 | 승격 + 사람 검토 on |

### anyvoice 세트 — 설정 파일이 base를 모르는 세트

`anyvoice`는 "아무 Fish 보이스나 하나 받아서 그 화자의 6축 감정 세트를 만들어라"는
잡을 받기 위한 세트다. 그래서 `base.reference_id`가 **비어 있다** — 백오피스 잡의
`flags.base_reference_id`/`flags.voice_actor_name`이 실행 시점에 주입한다.
base ID 없이 이 세트를 직접 돌리면 `voice_design.instruction`이 빈 문자열이라
Stage 2에서 멈춘다. 이것은 사고가 아니라 안전장치다 — 임의 base 세트를 실수로
voice-design 경로로 돌리면 크레딧만 쓴다.

### base 오버라이드가 세트 이름을 파생시키는 이유

`apply_base_override`(`app/domain/voice/pipeline_config.py`)는 `reference_id`를 덮을 때
`set_name`과 `output_file`에 **base별 접미사** `-b<reference_id 앞 8자>`를 붙인다.

```
set_name    3ai                                      → 3ai-babcd1234
output_file artifacts/emotion-voices.3ai.json
                                                     → …/emotion-voices.3ai-babcd1234.json
```

> 커밋된 config 파일의 `output_file` 에는 아직 voice-lab 시절의 `generation/` 접두가 남아 있다.
> `app/resources.py` 가 그 접두를 떼고 `resources/voice/` 아래로 푼다 — 설정 파일은 손대지 않고
> 경로만 새 배치로 옮긴 것이다.

접미사가 없으면 같은 세트 이름으로 base만 바꿔 돌린 두 런이 **같은 검증 캐시·같은
레지스트리 폴더·같은 산출물 파일**을 쓴다. 세트 이름이 캐시를 가르는 열쇠이므로,
base가 다르면 세트도 달라야 한다.

`voice_actor_name`은 파생하지 **않는다**. 원장에 실존해야 하는 이름이라 기계가 지어낼 수
없고, 잡이 명시한다. 오버라이드는 원본 config 객체를 건드리지 않고 깊은 사본에만 적용한다 —
같은 프로세스에서 다른 런이 같은 파일을 읽을 수 있다.

### 오버라이드는 새 런에만, 재개는 state가 재적용한다

`--base-reference-id`는 `--resume`과 **동시에 쓸 수 없다**. 재개는 그 런이 시작한
설정으로 도는 것이 파이프라인의 규칙이고, 오버라이드는 `state.base_override`에
보존되어 재개 때 같은 값으로 다시 적용된다. 재개 시 플래그를 또 받으면 "state에
적힌 것"과 "이번에 준 것"이 어긋날 수 있고, 그 어긋남은 산출물이 나온 뒤에야 보인다.
`--voice-actor-name`은 `--base-reference-id` 없이 단독으로 쓸 수 없다.

새 런·재개 양쪽이 `state.base_override`를 읽어 같은 config 사본으로 수렴하는 자리가
`app/generation/pipeline.py`의 오버라이드 적용 블록이다. config 파일 자체는 언제나 원본 그대로다.

---

## 2. 스테이지

### Stage 1 — calibration

인기 성우의 same/diff 화자 유사도 분포에서 운용 임계값 `T_op`를 뽑는다. **어느 언어의 인기 성우인가는 Voice 언어별로
config 가 명시한다**. `calibration.language_by_voice_language`의 배포 세트는 `ko→ja · ja→ja · en→en · hi→hi`를 사용한다.
한국어 Voice 는 카탈로그가 가장 큰 일본어 인기 성우로 재고(임계는 화자 무관), 일본어는 일본어, 영어는 영어 인기 성우로
잰다. 검색한 성우가 읽는 보정 대본도 그 언어 것(`assets/calibration-script-<lang>.json`, ja·en)이다. 매핑에 없는
Voice 언어는 기본값 없이 실패한다. 고른 언어는 `state.calibration.language` 에 남고, 재개는 저장된 성우 목록과 함께
그 언어를 그대로 쓴다. `--seed-calibration-from` 은 원본 런의 보정 언어가 이 런의 것과 다르면 거절한다(옛 런에
언어가 없으면 ja 로 본다).
자세한 임계 도출과 **보정 아티팩트**의 설계는 [`emotion/calibration.md`](../../../archive/voice-lab-research-20260916/voice-lab/docs/emotion/calibration.md)(보관)에 있다.

파이프라인 쪽에서 알아야 할 것은 둘이다.

- `config.calibration.artifact`가 있으면 **TTS 0회**다. 사전 생성된 아티팩트를 로드하고
  meta를 현재 config와 대조한 뒤 `state.calibration`을 채운다. 불일치는 차단이다.
- **재앵커링은 캐시하지 않는다.** KO centroid는 그 런의 base에 종속이라 Stage 2가
  런마다 새로 잰다. 아티팩트가 아끼는 것은 화자 무관한 JA 분포뿐이다.

런타임 보정 경로에서는 검색한 인기 성우 목록을 `state.calibration.voices`에 먼저 저장하고
재개할 때 그대로 다시 쓴다. 목록을 다시 검색하면 인기 순위 변동으로 구성이 달라지고,
그러면 same/diff 쌍이 다른 표본에서 나와 앞서 만든 클립과 섞이지 않는다.

`--seed-calibration-from=<run-id>`는 기존 런의 `state.calibration`을 통째로 복사하고
stage를 `design-base`로 건너뛴다. 같은 논리다 — 임계는 화자 무관이고 재앵커링은 새 base로 한다.

### Stage 2 — design-base

> 화면의 **목소리 디자인**(`POST /voice-designs`, `app/services/voice_design.py`)은 이 스테이지와 별개다. 그쪽은 고른
> 후보 오디오를 그대로 클론해 원장 baseline 으로 넣고, 화면의 생성 잡은 늘 그 baseline 을 `base_reference_id` 로 넘기므로
> 아래 1번 경로를 탄다. 2·3번(파이프라인 안의 voice-design)은 CLI 로 base 없이 돌릴 때만 쓰인다.

경로가 셋이다.

1. `base.reference_id`가 있으면 그 모델을 base로 삼고 voice-design을 통째로 건너뛴다.
2. 없으면 voice-design으로 후보 n개를 만들고 → **사람이 고르고**(멈춤 지점 ①) →
   선택 후보를 인라인 reference로 base 클립을 뽑아 base 클론을 등록한다.
3. 인라인 reference가 거부되면 선택 후보를 임시 클론(`vp-bootstrap-<run-id>`)한 뒤
   그 reference로 클립을 뽑는 2-pass 경로로 전환한다. 한 번 성공한 뒤의 실패는
   진짜 오류로 보고 던진다.

voice-design 응답의 후보 오디오는 컨테이너 포맷이 명시되지 않는다. 그래서 확장자는
`.wav`로 고정하고 실제 식별은 ffmpeg가 내용으로 한다 — 확장자를 믿는 코드가 없다.

어느 경로든 끝은 같다 — `buildCentroidAndReanchor`가 base centroid를 만들고
JA→KO 재앵커링으로 `t_op_final`을 확정한다. 이 함수는 **세 호출자가 공유한다**:
정상 경로, 기존 보이스 경로, 그리고 emotion-loop의 neutral 승격(아래).

승격 재호출은 `centroidDirName: "centroid-promoted"`로 폴더를 갈라 부른다. 재앵커링
진단 파일 이름도 같이 갈린다(`reanchor-diagnostics.centroid-promoted.json`) —
승격 시점의 진단이 1차 진단을 덮으면 "처음부터 나빴는가, 승격이 망쳤는가"를 구분할 수 없다.

### Stage 3 — emotion-loop

축 하나당 두 단계다. 읽는 대본은 파일이 아니라 **DB 의 `emotion_script_lines`** 다 — Voice 의 언어(`--language`,
worker 가 `voices.language` 를 넘긴다)로 감정 줄과 검증 줄을 고르고, 이 스테이지에 처음 들어올 때
`state.scripts`(검증 줄)와 축마다 `emotions.<축>.script_pool`(그 축의 줄)로 **스냅샷**한다. 재개는 스냅샷을
읽으므로 어드민이 줄을 고쳐도 도는 런은 바뀌지 않는다(풀 커서가 위치 기반이라 그래야 같은 문장을 가리킨다).
어느 축이든 줄이 없으면 `StageError` 이고, worker 는 그 전에 preflight 에서 같은 검사를 해 잡을 거절한다.

- **3a 수집** — base 화자 + 감정 cue로 발화를 생성하고 화자·억양·감정 게이트를 통과한
  클립을 모은다. 목표는 `target_clips`개 **그리고** `target_seconds`초를 둘 다 채우는 것이고,
  상한은 `per_emotion_tts_cap`이다.
- **3b 클론** — 모은 클립으로 감정 클론을 만들고 held-out 검증 대본으로 최종 게이트를 건다.
  실패하면 최저 cosine 클립 하나를 빼고 재클론(`reclone_retries`회).

축별 실패는 런 전체를 죽이지 않는다. `record.abandoned`에 사유를 적고 다음 축으로 간다.
하나라도 접히면 스테이지 종료 상태가 `needs_attention`이다 — 런은 유효하고, 접힌 축의
재료·정의를 손본 뒤 `--resume`하면 그 축만 다시 시도한다(재진입은 재시도 의사로 보고
`abandoned`를 지운다).

### Stage 4 — finalize

세트 산출물(`emotion-voices.<세트>.json`), `report.json`, `similarity-report.md`를 만든다.
여기서 두 가지 측정을 더 한다.

- **인수 증거** (`acceptance_evidence`, 기본 켬) — 축당 Fish **36회**
  (중립 대본 12 + 감정 대본 6, 전담 성우·중립 성우 양쪽). 중립 축은 비교 원점이라 제외한다.
  같은 수집을 CLI로도 돌린다(`voice-backoffice accept-model --config=<세트> --voice-id=…`). 클립 파일은
  (성우·태그·문장·TTS 파라미터) 해시로 캐시되므로 **재실행의 Fish 호출은 0**이고,
  `--dry-run`이 캐시 적중과 실제 호출 예정 수를 먼저 보여준다.
- **억양 스트레스** (`auto_stress_reps`, 기본 0) — 축당 줄 ≤12 × reps
  (= Fish ≤ 감정 수 × 12 × reps, **클립 파일이 남아 있으면 0회**이고 측정만 다시 한다).
  CLI `voice-backoffice stress-test`와 같은 함수·같은 캐시를 쓰므로 재실행 비용이 0이다.

> **스트레스 런의 청취 조건.** 스트레스 대본은 **cue 사다리 첫 단**을 붙여 생성한다. 그 첫 단은
> 프로필의 `default_cues`와 거의 같으므로, 스트레스 런의 mp3는 **실제 라우팅될 때와 같은 조건**의
> 소리다(태그 없는 맨 문장도 아니고, 모델 제작에 쓴 서명 대사의 내장 태그와도 다르다).
> 축 정의 워크시트의 청취 자료가 이 런을 쓰는 이유다
> ([`emotion/audio-probe.md`](../../../archive/voice-lab-research-20260916/voice-lab/docs/emotion/audio-probe.md)(보관) 부록 C).

> **인수 단계는 합불을 내지 않는다.** 출력은 측정 리포트와 검토 플래그이고,
> 최종 판정 주체는 사람이다. `app/domain/voice/acceptance.py`의 리포트가 `verdict_by: "human"`을
> 스스로 실어 보내는 이유가 이것이다 — 소비자가 이 숫자를 합불로 오독하지 않게.
> `similarity-report.md`의 "감정 합불은 사람 청취 대기" 절도 같은 선언이다.

---

## 3. neutral → base 승격 (`base.promotion`)

### 무엇이 문제인가

외부 base — voice-design 결과물이든, 잡이 던져 준 임의 reference_id든 — 는
**화자 일관성이 검증되지 않은 재료**다. 그 base로 6축을 전부 뽑고 나서야
"base 자체가 흔들렸다"는 것을 알게 되면 세트 하나를 통째로 버려야 한다.

### 승격이 하는 일

`neutral` 축은 그 base로 클립을 뽑아 화자·억양 게이트를 통과시키고, 클론을 만들고,
held-out 최종 게이트까지 통과한다. 그 중립 클론은 **게이팅으로 안정성이 확인된 base**다.
`config.base.promotion === "neutral_clone"`이면 이 클론을 나머지 축의 base로 쓴다 —
클립 TTS의 reference, centroid의 재료, 재앵커링의 앵커 전부.

`promotion`을 생략하면 `direct`다. 커밋된 세트 중 `neutral_clone`을 쓰는 것은 `anyvoice`뿐이고,
`1ai`·`3ai`·`smoke`는 `direct`로 돈다.

### 왜 2단계(마킹 → 완료)인가

`app/domain/voice/promotion.py`는 `apply_promotion`(마킹)과 `complete_promotion`(완료)을 나눠 둔다.
사이에 **승격된 base로 centroid·재앵커링을 다시 돌려야** 하기 때문이다. 그 재앵커링이
실패하거나 프로세스가 죽어도, 재개했을 때 `promotion.done === false`를 보고 다시
시도할 수 있어야 한다.

`done`이 서기 전에는 **다른 축을 수집하면 안 된다** — 이전 앵커(승격 전 base의 centroid와
`t_op_final`)로 재게 되기 때문이다. emotion-loop는 승격 미완 상태에서 neutral이 아닌
축을 만나면 루프를 끊고(`break`) neutral의 검토·보완을 기다린다.

마킹은 `pre_promotion`에 승격 전 값(`base_reference_id`·`centroid_path`·`t_op_final`·
`reanchor`·`ko_within`)을 스냅샷으로 남긴다. 재적용은 no-op이고, 기록된 대상과 현재
중립 클론이 어긋나면 던진다 — 재개가 두 번 적용하거나 엉뚱한 클론으로 승격하는 것을 막는다.

### 2026-09-26 — 전 축 observe, 사람 청취로 판단, 확인된 클립으로 지표를 다시 세운다

이 base(`0a34fd72…` 런 `20260926-062148`)를 직접 재 보니 일곱 축의 f0·음량·발성 속도가 전부 같았다(f0 203~218 Hz,
음량 69~70 dB — `normalize_loudness` 가 켜져 있어 음량 지표는 애초에 못 움직인다). enforce 축(angry·anxious)은 새 대본으로도
접혔고, observe 축은 같은 소리인 채 통과했다. 운영자 결정으로 **`AXIS_GATE_MODE` 를 전부 observe** 로 두고(neutral 은 off),
사람이 클립을 듣고 승인·제외한다. 게이트는 판정과 **지표별 delta 를 기록만** 한다 — `attempts[].emotion_cues` 와
`passed_clips[].emotion_cues` (검토 화면 "감정 게이트" 칸에 보인다). 승인/제외 클립의 delta 분포가 모이면 그것으로
`AROUSAL_CUES` 의 `min_delta`·동의 규칙을 다시 세운다(§8 미결 "자가 생성 표본"의 실행). 8월 12일의 enforce 모드는
git 과 parity golden 에 남아 있고, 그 근거(사람 배우 검증)는 유효하다 — 문제는 base 가 cue 에 반응하지 않은 것이었다.

### 2026-10-05 — 문헌 감정 게이트 (`emotion_gate.kind: "literature"`)

위 각성 게이트는 방향이 "↑/↓" 하나라 슬픔과 다정을 가르지 못하고, 세 지표 중 음량은 움직일 수 없으며, 문턱이 남의 코퍼스에서
왔다. emotion-goldset 에서 검증한 게이트(gate_spec v15)를 옮겨 다섯 축(angry·happy·anxious·sad·affectionate)에 쓴다.
코드: `app/domain/voice/literature_gate.py`(판정) · `app/generation/stages/emotion_reference.py`(성우별 기준) ·
`app/ml/emotion_features.py`·`app/ml/egemaps.py`(특성 추출).

- **방향은 문헌 고정**(Juslin & Laukka 2003). 특성 여섯(F0 평균·F0 범위·alpha ratio·Hammarberg·HNR·jitter)의 부호 표가
  `LITERATURE_DIRECTIONS` 다. 실측이나 사람 라벨로 고치지 않는다.
- **크기는 그 성우의 중립 풀로 잰다.** 문장별 중립 기준본 대신, 기준 성우로 중립 문장(`assets/neutral-pool-<언어>.json`)을
  `[calm]` 으로 합성한 풀의 median·MAD 로 z 를 낸다. 재는 것은 둘이고 막는 것은 투영뿐이다:
  투영(축 특성의 부호 z 평균) ≥ T 면 통과, 이웃 대비(다른 축과 방향이 갈리는 특성에서의 증거 중 가장 약한 것) ≥ D 는 기록만 한다.
- **T·D 는 그 중립 풀 자신의 0.9 분위.** 풀 클립 하나하나가 우연히 그 축 쪽으로 얼마나 치우쳐 있는지를 재서, 열에 아홉보다
  더 치우쳐야 통과로 본다 — "차분하게 읽은 중립 클립 10개 중 9개보다 더 그 감정 쪽". 따로 합성하는 것은 없다.
  emotion-goldset 은 이 값을 별도 통제셋(중립 문장 + 다른 축 cue)에서 잡았지만, 그 클립들로 대조하니 풀만으로 잡은 합격선이
  take 5,505개의 판정 97%를 똑같이 냈다(세기 합격선 화남 .83→.78·기쁨 .93→.87·불안 1.14→.90·슬픔 .82→.73·다정 .82→.72).
  내용 없는 문장에 다른 감정 태그를 붙여도 차분하게 읽은 것과 점수가 거의 같기 때문이다. 통제셋은 "밋밋하게 읽힌 감정 대본"을
  대표하지도 않으므로 성우마다 150회를 더 합성할 이유가 없어 뺐다(2026-10-05). 합격선이 쓸 만하다는 실제 근거는 1-ai 에서의
  청취다(게이트를 넘은 대본 63개 중 55개가 그 감정으로 들림).
- **미달은 대본(cue + 텍스트) 문제다.** 게이트를 낮추지 않고 줄을 바꾼다.
- **모드는 설정**(`emotion_gate.mode`): `enforce` 면 미달 클립이 그 시도에서 탈락해 재시도 사다리로 간다(축 포기 규칙은 각성
  게이트와 같다 — 12회 판정·flat 0.9). `observe` 는 기록만. 판정 어휘는 그대로 `ok|flat|unmeasured|no-rule` 이고(재클론·검토
  화면이 `flat` 에 기댄다) 미달 사유는 `attempts[].emotion_gate.reason` — `weak`(투영 미달) 하나다. **이웃 대비는 재서 기록만 한다**(`clean`·`nearest`, 2026-10-07): goldset 블라인드 청취 268클립에서 이웃 대비로 버려지는 클립과 통과하는 클립의 사람 일치율이 같았고(83/103 대 68/86), 게이트가 지목한 이웃을 사람이 고른 것은 103건 중 1건이었다. 투영 미달은 사람 일치가 36/79 로 떨어져 그대로 막는다. 기쁨·불안 축이 시도 상한까지 가거나 접히던 것도 이 규칙이었다 — 기쁨과 화남은 HNR 하나로만 갈려 "기쁨이 그 성우의 중립보다 맑아야 한다"가 됐다. 옛 런의 기록에는 `reason: confused`(탈락)가 남아 있다.
- **기준은 승격 뒤에 짓는다.** 다섯 축은 승격된 base 로 합성되므로 풀도 그 base 로 만든다. `state.emotion_gate` 에
  `base_reference_id`·`extractor`·`stats`·`thresholds` 를 두고, base 나 추출기가 달라지면 다시 짓는다. 오디오는
  `emotion-gate/reference/<base 해시>/pool/` 에 남아 재개가 다시 사지 않는다. 비용은 런당 TTS 약 150회.
  (통제셋으로 지은 옛 런의 기준은 `thresholds_from` 표식이 없어 다시 지어지는데, 풀 오디오가 남아 있어 합성은 다시 하지 않는다.)
- neutral 은 판정하지 않는다(off). 문헌 서명이 없던 wistful(아쉬움) 축은 2026-10-06 은퇴해 sad 가 맡는다 — 사람 청취로도
  음향으로도 둘이 갈리지 않았다(emotion-goldset D-019). 그래서 감정 축 다섯은 전부 문헌 게이트다. 그 언어의 중립 문장 자산이 없으면
  게이트를 끄고 사유를 `state.emotion_gate.disabled` 와 로그에 남긴다 — 그 런의 다섯 축은 각성 게이트(observe)로 돌아간다.
- **추출기는 둘**(`emotion_gate.extractor`). `praat`(기본, `ml` extra 만으로 동작)는 eGeMAPS 정의에 맞춘 Praat 측정이고
  `opensmile` 은 emotion-goldset 이 대본을 고를 때 쓴 eGeMAPS 그대로다(선언된 의존성이 아니다 — 쓸 곳에 `uv pip install opensmile`, 출고 이미지에 없음, 라이선스 확인 필요).
  둘은 같은 것을 재지만 같은 수가 아니다: goldset 클립 6,535개에서 F0·alpha·Hammarberg 는 순위 상관 0.93~0.99, HNR 0.71,
  jitter 0.57, take 판정 일치율 0.74 였다. 기본을 Praat 으로 둔 근거는 **입력에 대한 안정성**이다 — 같은 오디오를 44.1 kHz
  에서 이 파이프라인의 경로(mp3 → 16 kHz)로 바꿨을 때 자기 자신과의 판정 일치율이 Praat 0.96, openSMILE 0.79 였다
  (HNR·jitter 가 대역에 민감하다). 선별에 쓰이지 않은 새 take 225개에서 ko 골든 대본의 통과율은 두 추출기가 비슷했다
  (Praat 0.53 / openSMILE 0.58; 축별 화남 .84·다정 .58·슬픔 .56·기쁨 .49·불안 .18).

### 2026-10-05 — 전사·자연스러움 게이트 (`emotion_gate.transcript` · `emotion_gate.mos`)

감정 서명이 맞아도 글자가 뭉개지거나, 대본에 없는 소리가 붙거나, 사람 말소리 같지 않은 클립이 있다. 문헌 게이트의 중립 풀을
그대로 써서 두 가지를 더 본다. 코드: `app/domain/voice/quality_gate.py` · `app/ml/asr.py` · `app/ml/mos.py`.

- **전사**: faster-whisper(`large-v3`, CPU int8, 언어 고정, VAD 끔)의 전사를 태그 뺀 대본과 정렬해 둘로 나눈다 —
  누락(치환+삭제)/대본 길이, 삽입/대본 길이. 단위는 ko·ja·zh 글자, 그 밖은 단어. 일본어는 같은 말의 표기가 갈리므로(ほんとに/本当に, さおり/サオリ) 대본과 전사를 둘 다 읽기(히라가나, pykakasi)로 바꾼 뒤 견준다. 문턱은 **풀의 95 분위**(각각).
  풀이 깨끗하면 삽입 문턱은 0 이 된다 — 대본에 없는 글자가 하나라도 잡히면 탈락.
- **자연스러움**: UTMOS(`utmos22_strong`, torch.hub) 예측 점수 ≥ **풀의 5 분위**. 감정과 무관한 "사람 말소리 같음"이라
  속삭임·고함을 깎을 수 있다 — 그래서 절대값이 아니라 그 성우 자신의 중립 분포에 댄다.
- **순서와 범위**: 화자 → 억양 → 감정 → 전사 → 자연스러움. 앞 게이트를 넘은 클립만 다음을 잰다(전사가 가장 비싸다).
  기준이 지어진 뒤의 축 전부에 적용한다. neutral 은 기준보다 먼저 수집되므로 판정하지 않는다.
- **모드**는 감정 게이트와 같은 `emotion_gate.mode`. `enforce` 면 미달이 그 시도를 탈락시키고, 전사에서 떨어진 클립은
  자연스러움을 재지 않는다. 판정은 `attempts[].transcript`·`attempts[].mos` 에 수치와 함께 남는다.
- **비용**: 모델은 첫 사용 때 작업 볼륨(`hf-cache/whisper`, `hf-cache/torch`)에 받는다(약 3.4 GB). CPU 에서 전사는 클립당
  수십 초, UTMOS 는 약 2 초 — 풀 150클립 전사만 수십 분이 든다. 풀 전사가 30개 미만으로 측정되면 그 게이트는 문턱 없이
  꺼지고 로그에 남는다.

### 감정 게이트 기준본이 baseId를 게터로 받는 이유

감정 게이트는 "같은 base 화자·같은 문장·중립 cue"로 만든 **중립 기준본**과의 차이를 본다.
셋 중 cue만 다르므로 차이가 cue에서 왔다고 말할 수 있다. 그런데 승격은 **루프 중간에
base를 갈아 끼운다**. 기준본이 승격 전 화자로 만들어져 있으면 승격 후 클립과 화자가
달라져 비교가 성립하지 않는다. 그래서 `createEmotionGate`는 base id를 값이 아니라
게터(`getBaseId`)로 받는다. neutral 축은 게이트가 `off`라 승격 전에 게이트 호출이
일어나지 않는다.

### 기준본 캐시

기준본은 **문장 단위로 캐시**한다. 같은 문장이 여러 슬롯·재시도에서 다시 오는데
그때마다 만들면 게이트 비용이 배로 뛴다. 디스크에도 남아(`emotion-gate/neutral/<키>.mp3`)
재개가 다시 만들지 않는다. 이 캐시가 감정 게이트를 감당 가능하게 만드는 핵심이다.

> **키는 문장의 해시다(2026-09-26 수정).** 옛 키 `safe_file_id(text)[:48]` 은 비ASCII 글자를 전부 `_` 로 바꿔서
> 48자 이상인 한국어 문장이 **전부 같은 파일**(밑줄 48개)을 가리켰다 — 게이트가 다른 문장의 중립본과 비교해 왔고,
> 그래서 8월 이후 enforce 축(angry·happy·anxious)이 거의 늘 `flat` 이었다. 지금은 `<safe 접두 16자>-<sha1 16자>` 다.
> 옛 런의 `emotion-gate/neutral/` 은 키가 달라 재사용되지 않고 문장마다 기준본을 새로 만든다(문장당 TTS 1회).

---

## 4. 사람 클립 검토 (`emotion_loop.human_review`)

### 결정의 단위는 클립이다

`human_review`를 켜면 감정 루프는 수집(3a)을 마친 축의 **클론을 사람 결정 전에는 뜨지
않는다**. 결정은 축 단위가 아니라 클립 단위다.

| 결정 | 효과 |
|---|---|
| 승인 `approved` | 클론 재료가 된다 |
| 제외 `rejected` | 수집 목표에서 빠진다 → 부족분이 **자동 재수집**된다 |
| 추가 샘플링 `resample: n` | 목표 클립 수가 n만큼 **올라간다** |

수집 루프의 목표는 `usableClips`(= 제외되지 않은 통과 클립) 기준이므로, 제외가 생기면
루프가 자연히 부족분을 더 뽑는다. 검토가 꺼져 있으면 제외가 없으므로 `usableClips`는 통과 클립 전부다.

### 재수집분도 반드시 사람을 거친다

결정되지 않은 클립이 하나라도 남은 축은 **다시 `awaiting_user`로 멈춘다**. 재수집으로
새로 들어온 클립은 아직 아무도 듣지 않았으므로 자동 승인하지 않는다. 검토 → 재수집 →
재검토 사이클이 성립한다.

### 병합 규칙

`applyClipDecisions`는 같은 축의 이전 결정과 **병합**한다.

- 같은 클립이 `approved`와 `rejected` 양쪽에 오면 **거절이 이긴다.** 잘못 승인한 클립을
  뒤에 제외할 수 있어야 하고, 그 반대(제외한 것을 되살리기)는 재수집으로 대신할 수 있다.
- `extra_requested`는 누적된다.
- 모르는 축·모르는 클립 id가 하나라도 있으면 **통째로 거절**한다. 잘못 온 결정을
  반쯤 적용하면 어디까지 적용됐는지 아무도 모른다.
- 적용이 끝나면 `state.review` 표식을 지운다 — 소비되었고, 다음 멈춤이 필요하면
  루프가 새로 세운다.

### 캡 경고 — 알려진 한계

`resample`을 요청했는데 그 축의 `tts_used`가 이미 `per_emotion_tts_cap`에 도달했으면
경고만 나가고 **실제로는 더 수집되지 않는다**. 수집 루프의 while 조건이 캡을 먼저 보기
때문이다. 이 경우 config의 `per_emotion_tts_cap`을 올린 뒤 재개한다.
캡은 과금 방어선이라 사람의 재샘플 요청으로는 올라가지 않고, 올리는 것은 config를 고치는 사람이다(§10).

### 전달 경로

```
백오피스 잡 review.decisions
  → worker 가 런 state 폴더에 clip-decisions.json으로 떨굼
  → voice-backoffice pipeline --clip-decisions=<경로>
  → apply_clip_decisions(state, payload["decisions"] 또는 payload)
```

클립 id 수십 개와 사유가 argv에 실리지 않게 파일로 전달한다. 자세한 규약은
[`runner-protocol.md`](runner-protocol.md).

> **동작 변경**: `apply_clip_decisions` 는 **전 축을 먼저 검증한 뒤 적용한다.** JS 는 앞쪽 축을
> 이미 쓴 뒤 뒤쪽의 모르는 축에서 던져, 반쯤 적용된 state 를 남겼다.

---

## 5. 멈춤 지점 (`awaiting_user`) — 두 종류

파이프라인이 사람을 기다리며 멈추는 자리는 둘뿐이다. 둘 다 상태는 `awaiting_user`이고,
구분은 `state.review`의 유무다.

| # | 자리 | 상태 표식 | 재개 방법 |
|---|---|---|---|
| ① | Stage 2 — voice-design 후보 선택 | `state.review` 없음. `state.design.candidates`가 차 있고 `selected`가 `null` | `--resume=<id> --select-candidate=<n>` 또는 `--auto-select` |
| ② | Stage 3 — 클립 검토 | `state.review = { stage: "clips", pending: [축…], requested_at }` | `--resume=<id> --clip-decisions=<경로>` |

멈출 때 파이프라인이 콘솔에 찍는 재개 안내도 새 명령이다:

```
재개: uv run voice-backoffice pipeline --resume=<run-id> --select-candidate=<번호>
CLI 재개: uv run voice-backoffice pipeline --resume=<run-id> --clip-decisions=<경로>
```

화면에서 온 잡이면 이 명령을 손으로 칠 일은 없다 — 재개는 `flags.resume` 을 담은 **새 잡 등록**이고
worker 가 같은 argv 를 만든다.

②는 축마다 멈추지 않는다. 검토가 필요한 축을 모아 두었다가
**루프 끝에서 한 번에** 멈춘다 — 멈춤 왕복이 축 수만큼 늘면 사람도 worker 도 낭비다.

`needs_attention`은 멈춤이 아니다. 접힌 축이 있는 채로 스테이지가 끝났다는 뜻이고,
재개하면 접힌 축만 다시 시도한다.

---

## 6. 축 재생성 (`--rebuild-axis`)

기존 런의 기록을 보존한 채 축 하나를 다시 만든다. `--resume`과 함께만 쓴다.

| 모드 | 하는 일 | 언제 |
|---|---|---|
| `recollect` (기본) | 축 기록을 `emotions_history`에 아카이브하고 다음 세대로 수집을 다시 | 재료 자체가 나빴을 때 |
| `reclone` | 재료 창고는 유지하고, 감정 게이트가 `flat`으로 기록한 통과 클립만 제외한 뒤 클론·최종 게이트를 다시 | 재료는 쓸 만한데 클론이 나빴을 때 |

### 세대 레이아웃 — 폴더만 갈라서는 부족하다

`emotionStageDir`는 1세대에 평평한 레이아웃(`emotions/<축>/`)을, 2세대부터 하위 폴더
(`emotions/<축>/g2/`)를 쓴다. 1세대가 평평한 것은 **재개 호환** 때문이다 — 이미 도는
런의 산출물 경로를 바꾸면 그 런이 자기 파일을 못 찾는다.

클립 id에도 세대를 섞는다(`<축>-g2-s<슬롯>-a<시도>`). 폴더만 가르면 부족한 이유는
**측정 캐시(prosody 등)가 클립 id로 파일을 만들기** 때문이다. id가 같으면 다른 세대의
측정값을 잘못 읽는다.

### reclone의 근거 요구

`prepareReclone`은 제외할 flat 클립이 없으면 `ok: false`를 낸다. 같은 재료로 다시 굽는
것은 돈만 쓴다. flat 근거는 **`observe` 축에서만 생긴다** — `enforce` 축은 flat 클립이
애초에 통과하지 못하므로 통과 클립 중에 flat이 없다. 근거가 없을 때의 선택지는 재수집이고,
그 승격(reclone → recollect)은 사람이 한다.

flat 제외 후 남는 클립이 2개 미만이어도 거절한다. 새 사이클이 열리면
`reclone_left`·`pending_version`·`abandoned`를 지운다 — 사람이 연 사이클이므로
게이트 실패 재시도 예산도 새로 준다.

---

## 7. state.json의 소유권

**`state.json` 하나가 재개의 전부다.** 파이프라인에게 그렇다는 뜻이다 — 자식은 디스크의 이 파일만 읽고 쓴다.
그 파일과 그것이 가리키는 런 파일이 **그 디스크에만 있지는 않다**: worker 가 state 를 DB 잡 snapshot 으로, 파일을
S3 `generation-work/*` 로 올리고, 재개 전에 비어 있는 디스크를 거기서 채운다(`runner-protocol.md` §5). 그래서 설정
결정도 그 파일이 산다 —
`config_path`에 `config/pipeline-config.<세트>.json`을 저장하고, 재개할 때 그 **세트 이름**을
allowlist 로 다시 풀어 같은 설정을 읽는다. 재개가 다른 세트의 설정으로 돌면 그 세트의
레지스트리와 산출물을 오염시킨다. 명시적 `--config=<세트>`는 저장소 이동 같은 경우를 위해
우선한다.

> **`--config`은 세트 이름만 받는다.** JS 는 임의의 파일 경로를 받았고, 그 경로가 화면에서 온
> 잡 문자열을 따라 내려갈 수 있었다. 지금은 `app/resources.py` 의 allowlist
> (`^[A-Za-z0-9_-]+$` + 그 파일이 실제로 있을 것)를 통과한 이름만 `resources/voice/config/` 아래로
> 풀린다. 옛 절대경로가 적힌 state 파일도 세트 이름만 뽑아 같은 규칙으로 푼다.

### 경로는 작업 루트 기준 상대경로다

런타임 스크래치는 `VOICE_WORK_ROOT`(기본 `voice-svc/.voice-work`, gitignore) 아래에 있다.

```
<VOICE_WORK_ROOT>/state/<run-id>/state.json     재개의 정본
<VOICE_WORK_ROOT>/state/<run-id>/runner.log     자식 stdout/stderr 전문
<VOICE_WORK_ROOT>/runs/<run-id>/                클립·리포트·.work/
<VOICE_WORK_ROOT>/results/<실행시각>/           평가 배치 산출물
<VOICE_WORK_ROOT>/hf-cache/                     화자 임베딩 체크포인트(`VOICE_ML_CACHE_DIR`)
```

**state.json 안에 적히는 경로는 이 루트 기준 상대경로다**(`runs/<run-id>/…`). JS 는 만든 기계의
절대경로를 적었고, 그래서 state 파일이 기계 사이를 옮겨 다닐 수 없었다. 읽을 때는 *지금* 루트를
기준으로 다시 푼다. 이미 절대경로가 적힌 옛 state 파일은 그대로 존중한다.

쓰기는 임시 파일 + `rename`이다. 반쪽짜리 파일이 남지 않으므로 worker 가 자식을 강제로
죽여도 `--resume`이 산다(win32의 `kill`은 사실상 강제 종료다).

`WorkRoot.state_path()`를 `app/generation/run_state.py`가 내보내는 이유는 **worker 도 이 경로를
봐야 하기** 때문이다. 자식이 도는 동안 worker 가 state.json을 감시한다. 경로를 두 군데 적으면
한쪽만 고쳐진다.

소유권 규칙은 하나다 — **state.json의 스키마 주인은 파이프라인이다.** worker 도 백엔드도
화면도 이 파일을 해석하거나 편집하지 않는다. worker 가 청취 자산 키를 다는 것은
**스냅샷 사본**이지 디스크의 파일이 아니다([`runner-protocol.md`](runner-protocol.md)).

### Voice 는 인자로 온다

원장의 Voice 는 `--voice-id=<uuid>` 로 받는다. JS 는 `VOICE_ID` 환경변수를 읽었는데, 한 기계에서
여러 런이 돌면 프로세스마다 다른 값을 줘야 하는 것을 env 로 다루는 일이 됐다. 같은 이유로
`BASELINE_VERSION_ID`·`GENERATION_JOB_ID`(아무도 읽지 않던 정보성 env)와 `VOICE_PIPELINE_VENV`
(별도 Python venv 경로)는 없앴다. 레지스트리를 읽고 쓰려면 `--voice-id` 가 있어야 하고,
없으면 `MissingRegistry` 로 멈춘다.

### 임베딩과 운율은 같은 프로세스 안에서 잰다

JS 는 화자 임베딩과 운율 측정을 `voice-lab/py/*.py` 자식 프로세스에 jsonl 파일로 넘기고
jsonl 로 돌려받았다. 지금은 `app/ml/{speaker_embed,prosody}.py` 가 **같은 프로세스 안의 모듈**이다
(지연 import, `ml` extra). jsonl 왕복도, Windows 전용 venv 경로(`Scripts\python.exe`)도 없다.
centroid 산출물은 그대로 파일에 남는다 — 그 파일은 state 와 리포트가 참조한다.

> **`msgpack` 이 있어야 인라인 레퍼런스가 산다.** Fish 가 `reference_id` 를 거부할 때 파이프라인은
> 오디오를 몸통에 실어 보내는 인라인 레퍼런스로 넘어가는데, 그 직렬화에 `msgpack` 이 필요하다
> (`ml` extra 에 있다). 없으면 JS 와 같은 폴백 — 일회용 부트스트랩 클론을 만들고 `model_creates`
> 를 하나 더 쓴다. 과금이 늘어나는 폴백이므로 실행 전에 `uv sync --extra ml` 을 확인한다.

---

## 8. 대본 규칙

`app/domain/voice/script_lint.py`가 대본 불변식의 계산(길이·태그·정규화 비교)을 들고, 어드민이 줄을 저장할 때
`app/db/emotion_script_rules.py` 가 그 계산으로 같은 규칙을 강제한다(위반은 400). 감정 대본·검증 대본은
`emotion_script_lines` 표(언어별)에 있고 `resources/voice/seed-data/emotion-scripts/<언어>.json` 이 seed 다.
보정·coverage·인수·스트레스 대본은 아직 `resources/voice/assets/` 의 파일이고 한국어(보정은 일본어)뿐이다.
운율 스트레스 대본은 짧고 판정 가능한 어미를 요구하는 **별도 자산 계약**을 쓴다.

### 임계의 출처

| 상수 | 값 | 출처 |
|---|---|---|
| `SEC_PER_CHAR` | `0.12` | 파이프라인 런 2회의 본문 시도 268개(검열 없음)에서 초/글자 p10 = 0.118. 보수 반올림 0.12 |
| `MARGINAL_CHARS` | `45` | 아래 참조(옛 파일 lint 의 값. 어드민 규칙의 경고선은 20자) |

- **2초 하한 = 17자**(2026-10 부터). `0.12 × 17 ≈ 2.04`. 어드민 규칙(`app/db/emotion_script_rules.py`)과 출고 설정
  세트의 `emotion_loop.min_clip_seconds` 가 같은 값을 쓴다. 경고선은 하한 바로 위 20자. 0.12초/자는 한국어 추정이고, 실측 말 속도가 있는 언어는 그 값으로 잰다 — 일본어는 0.16초/자(1-ja 중립 풀, 초당 6.2자)라 하한 13자·경고선 16자(`SEC_PER_CHAR_BY_LANGUAGE`).
  - 전에는 **5초 = 42자**(경고선 45자: 42~44자 구간에서 5초 미달이 관측돼서)였다. 5초의 근거는 이 환산뿐이었고,
    화자 임베딩의 하한은 따로 1.5초(`embedding.min_clip_seconds_embed`)다.
  - 내린 이유: emotion-goldset 측정에서 슬픔·다정은 20~30자 조각 발화가 가장 잘 나왔다(같은 줄을 5회 합성해 4회 이상
    감정 게이트 통과). ko seed 다섯 축 45줄 중 31줄이 42자 미만이다.
  - 짧은 클립은 수가 더 모일 뿐이다 — 수집은 `target_clips` 와 `target_seconds` 둘 다 찰 때까지 돈다.
  - `script_lint.py` 의 `MARGINAL_CHARS`(45)·`LINT_RULES` 문구(5초=42자)는 옛 파일 lint 의 parity 고정값이라 그대로 둔다.
- **근접 중복 판정.** 56줄 1,540쌍 전수에서 **정규화 공통 접두**가 지목 쌍
  (`sad`↔`wistful`, 5자)만 갈라냈다 — 나머지는 전부 ≤2자. bigram Dice는 단독으로는
  무고한 쌍이 1위로 올라와 쓸 수 없고, 복붙급 표절을 잡는 안전망(0.35)으로만 남긴다.

글자수는 **대괄호 태그를 제외하고 공백을 포함해** 센다. 태그는 발화되지 않으므로
길이 추정에 넣으면 안 된다. 전사(클론에 넘기는 `texts`)와 게이트 판정도 같은 이유로
태그 제거 원문(`plain_text`)을 쓴다.

### cue 는 텍스트에 미리 붙인다 (옛 "서명 문장"·"대사 풀" 통합)

옛 세트는 축마다 "서명 문장"(태그 내장, 그대로 생성)과 "대사 풀"(평문, 재시도마다 사다리 cue 를 덧붙임)을
따로 뒀다. 지금은 **한 풀**이고 **파이프라인은 cue 를 덧붙이지 않는다** — 줄은 적힌 그대로 TTS 에 간다.

- **cue 태그는 텍스트 맨 앞에 미리 붙인다**(`[sobbing]…`, `[anxious][soft tone]…`). 태그 없는 줄도 허용되며
  cue 없이 간다. 재시도 사다리(`RETRY_LADDER`)는 온도·top_p 만 바꾼다 — `cue_rung` 은 감정 줄에 더는 쓰이지 않는다.
- 판정·전사는 태그를 뗀 원문이다. 태그는 줄 **맨 앞에만** 둔다 — 가운데 태그는 전사에 새므로 어드민이 거절한다.
- **길이 하한은 전부 `min_clip_seconds`**(2초 = 태그 뺀 17자). 옛 "서명은 3초" 특례는 없다.
- **쓸 수 있는 태그는 `LAB_CUES`**(`app/domain/voice/emotion_map.py`, 36개). 2026-10 에 골든 대본이 쓰는 13개를 더했다
  (`whispering`·`emphasis`·`guilty`·`sympathetic`·`in a hurry tone` 등).
- 순서(`position`)는 어드민이 정한다. ko seed 의 sad·happy·angry·anxious·affectionate 다섯 축은 emotion-goldset 골든 대본
  9줄씩이고(연애 페르소나 아님, 웃음·흐느낌·숨소리 같은 비언어 소리 태그 없음), neutral 은 옛 줄(옛 서명 문장을
  0번에, 옛 대사 8줄을 1~8번에) 그대로다. **seed 는 추가만 한다** — 바뀌기 전 줄은 DB 에 켜진 채 남으므로 새 줄만 쓰려면
  어드민에서 옛 줄을 꺼야 한다. 문장이 바뀌었으므로 옛 런은 재개하면 스냅샷 없는 축이 다른 문장을 뽑는다.

---

## 9. 감정별 활성 모델 상한

### 상한 5와 자동 비활성화

- **무엇**: `app/domain/voice/registry.py`의 `MAX_ACTIVE_PER_EMOTION = 5`. 감정 클론이 최종 게이트를
  통과해 레지스트리에 등록될 때, 그 감정의 활성 모델이 5개를 넘으면
  `composite_score` 최저부터 자동으로 `active: false`가 된다
  (`app/generation/stages/emotion_loop.py`의 게이트 통과 분기).
- **안전장치 둘**:
  1. `protectedId` — 방금 등록한 모델은 후보에서 빠진다.
  2. `protectedReferenceIds()` — 백오피스 원장이 "지금 발행돼 서비스 중" 이라고 밝힌
     reference_id(`GET /voices/:id` 의 `published.emotions[]`)는 후보에서 빠진다.
     **화면에 나가 있는 보이스는 활성 상태를 유지한다.**
- **비활성화는 삭제가 아니다.** 레지스트리 행은 남고 `deleted_at`·사유만 붙는다.
  Fish 계정의 실제 모델 정리는 `voice-backoffice prune-registry`가 내는 후보 목록을 사람이
  확인한 뒤 별도로 한다. 즉 자동으로 바뀌는 것은 **원장의 active 플래그뿐**이다.
- **원장은 백오피스 DB다.** `LedgerRegistryStore`(`app/generation/registry_store.py`)가 id 있는 모델의
  `active·notes·gate·stress·battery·acceptance` 변화를 원장에 되민다 — HTTP 가 아니라 저장소 직접
  호출이다. DB 설정이 없으면 `MissingRegistry` 로 **명시적으로 실패한다**(조용한 빈 레지스트리는 없다).
  새 모델 행은 worker 의 후보 등록만 만든다 — 파이프라인이 문서에 넣은 모델은 worker 가 등록한 뒤에
  원장에 생긴다.
- **왜 상한을 두는가**: 감정 하나에 활성 후보가 무한정 쌓이면 `bestActive` 선택이 흔들리고,
  화면의 버전 목록이 읽을 수 없게 된다. 상한은 선택의 문제를 유한하게 만든다.

---

## 10. 열린 항목

- **화자 보정 아티팩트 실생성과 실측 비교.** 로더·검증기(`app/domain/voice/speaker_calibration.py`)는
  있지만 커밋된 아티팩트가 없고, 커밋된 config 중 `calibration.artifact`를 쓰는 것도 없다.
  **생성 도구(`build-speaker-calibration.mjs`)는 연구 자료로 보관했고 Python 대체 명령이 없다** —
  아티팩트를 실제로 만들려면 그 도구를 먼저 이식해야 한다. 만든 뒤에는 런타임 보정 런과
  T_op·재앵커링을 실측 비교한다
  ([`emotion/calibration.md`](../../../archive/voice-lab-research-20260916/voice-lab/docs/emotion/calibration.md)(보관) §9).
- **감정 게이트 기준 세트.** `app/domain/voice/emotion_gate.py`의 `min_delta`는 RAVDESS 중립 반복짝 48개에서 온
  잠정값이다(`THRESHOLDS_ARE_PROVISIONAL = true`). 자가 생성 표본의 두 분포로 기준을 세우는 안이 미결이다 —
  같은 보이스·같은 문장을 중립으로 두 번 만든 짝의 **잡음 분포**(`min_delta` 정본 후보)와, cue본 대 중립본의
  **효과 분포**(방향 검증·스케일 파악, observe 축 승격의 근거). 표본 생성 방식(인기 보이스 + cue / 감정특화
  클론 / 둘의 혼합)과 observe → enforce 승격 기준치(예: 부호 일치율 ≥ 0.8 · `p_sign` < 0.05)가 정해지지
  않았다. 승격의 최종 판단은 사람 청취다. **2026-10-05: 다섯 축은 문헌 게이트(§3)가 이 자리를 맡았다** — 성우별 중립 풀과
  통제셋으로 기준을 잡는다. 각성 게이트에 남아 있던 wistful 축은 2026-10-06 은퇴했으므로, 이 항목은 문헌 게이트가 꺼진 런
  (중립 문장 자산이 없는 언어, `kind: arousal`)에만 해당한다.
- **문헌 게이트의 추출기 차이.** HNR·jitter 가 Praat 과 openSMILE 사이에서 어긋난다(§3). 불안·슬픔 축이 이 둘에 기대므로,
  기본 추출기를 무엇으로 둘지와 ko 골든 대본을 그 추출기로 다시 고를지가 미결이다. en·ja 는 2026-10-08 중립 문장 자산과 골든 대본을 넣었다(잣대는 ko 와 같이 goldset 은 openSMILE, 여기는 Praat). hi 는 중립 문장 자산이 없다.
- **라벨 이름의 정의처.** `emotion-map`의 `label_ko`와 프로필 `display_name`이 같은 감정 축을 다른 이름으로
  부른다(중립·평소, 걱정·불안·조심). 정리 방향은 정해져 있다 — 기준 이름은 화면 표기(중립·걱정·불안·애정),
  정의처는 `app/domain/voice/emotion_map.py`, 화면 이름은 프로필 `display_name`에서 가져온다. `display_name`
  값은 분류 프롬프트에 들어가 라우팅 분포를 바꾸므로 그대로 둔다.
- **캡에 닿은 축의 재샘플.** 검토에서 `resample`을 요청해도 그 축의 `tts_used`가 `per_emotion_tts_cap`에
  닿았으면 수집되지 않고 `app/domain/voice/clip_review.py`가 경고만 낸다(§4). 지금은 config의 캡을 올리고
  재개한다. 화면이 캡 상향과 재개를 한 번에 제안하는 방식이 후보다.
- **임의 base 세트 실런.** `anyvoice` 세트로 실런을 한 번 완주하고 승격 전후의 `t_op_final` 차이를 기록한다.
