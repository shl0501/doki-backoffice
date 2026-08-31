# 판정 임계의 출처 — 감정 게이트와 화자 보정

> **파이프라인이 클립을 떨어뜨릴 때 쓰는 숫자가 어디서 왔는가**를 적는 문서다.
> 감정 게이트의 `min_delta`·모드·동의 규칙(`voice-lab/lib/emotion-gate.mjs`)과
> 화자 동일성 임계 T_op(`voice-lab/lib/threshold.mjs`), 그리고 그 T_op를 미리 만들어 두는
> **화자 보정 아티팩트**(`voice-lab/lib/speaker-calibration.mjs`)를 한자리에 모은다.

기준 수치의 정본은 코드와 산출 데이터다 — 임계 상수는 `emotion-gate.mjs`, 그 출처 수치는
`voice-lab/data/emotion-reference/emotion-reference.ravdess.json`. 이 문서는 **그 값이 왜 그 값인가**를 적는다.
측정 방법론과 결과 표는 [감정 표현의 외부 기준](reference.md)에, 첫 음향 측정의 경위는
[감정이 소리로 갈리는가](audio-probe.md)에 있다.

---

## 1. `min_delta`의 출처 — 사람 배우의 반복 녹음짝 잡음 바닥

감정 게이트는 "같은 문장을 중립 cue로 만든 것"과 대상 클립의 차이를 본다. 여기서 필요한 것은
**"움직였다고 말할 최소 크기"**다. 그 크기를 우리 성우에서 뽑으면 검증 대상의 결함이 기준에
새겨지므로(첫 판이 그렇게 슬픔을 "F0 상승"으로 잡았다 — [reference.md](reference.md)), 외부 사람 배우
코퍼스에서 가져온다.

RAVDESS는 배우가 **같은 문장·같은 감정·같은 강도를 두 번** 녹음한다. 그 재수록 쌍의 |차이|에는
감정도 문장도 화자도 없다 — 남는 것은 **사람이 같은 연기를 반복했을 때의 순수 재현성 잡음**뿐이다.
"cue가 일을 했다"고 말하려면 최소한 이 잡음보다는 크게 움직여야 한다.

| 지표 | `min_delta` | 출처 |
|---|---:|---|
| `f0_median_hz` | **5.24** Hz | 중립 반복짝 48개의 \|차이\| 중앙값 |
| `intensity_mean_db` | **0.85** dB | 〃 |
| `voiced_rate_hz` | **0.27** Hz | 〃 |

- **중립 짝만 쓴다.** 게이트의 비교 기준이 중립 조건이라 그쪽이 본 바닥이고, 감정 연기는 배우가
  강도를 달리해 잡음이 더 크다. 전체 pooled 값도 같이 산출하지만 참고용이다.
- 산출: `node voice-lab/tools/build-emotion-reference.mjs` →
  `voice-lab/data/emotion-reference/emotion-reference.ravdess.json`의 `repetition_noise.neutral`.
  집계 함수는 `buildRepetitionPairs`·`repetitionNoiseFloor`(`voice-lab/lib/emotion-reference.mjs`).
- 무효화한 이전 값(3.0 / 0.3 / 0.05)과 비교하면 특히 **속도 임계가 잡음의 1/5 아래**였다.
  근거 없는 작은 임계는 "잡음이 부호를 뒤집은 것"을 통과로 세운다.
- 반대 방향의 과오도 같이 피한다 — `min_delta`를 크게 잡으면 어려운 축이 재시도 예산(`per_emotion_tts_cap`)만
  태우고 빈손이 된다. 이 상수의 목적은 **부호 뒤집힘 차단**이지 "충분히 감정적인가"의 판정이 아니다.
- 상수는 테스트가 고정한다(`voice-lab/tests/emotion-gate.test.mjs`).

## 2. 셋 중 둘 — `REQUIRED_AGREEMENT = 2`

표준 각성 지표 셋(F0 평균 · 강도 · 발화속도) 중 **둘 이상**이 기대 방향으로 `min_delta`를 넘어야
통과다(`AROUSAL_CUES`, `REQUIRED_AGREEMENT`).

- **하나로 좁히면 그 하나의 잡음에 끌려간다.** 실제로 게이트 첫 판이 우리 A/B 짝 61개에서 축마다
  6개 후보 중 1등을 골랐고, 축당 표본이 4~17개인 조건에서의 그 선택이 곧 과적합이었다.
- **셋 전부를 요구하면 너무 빡빡하다.** 지표 하나가 못 재지거나 잡음에 걸리면 통과가 불가능해진다.
- 지표 이름은 우리 측정 필드에 맞췄고 의미는 eGeMAPS 저수준 서술자다. `voiced_rate_hz`는 음절을 세지
  않는 발화속도 **근사**다(유성 구간 전환 / 길이 — [audio-probe.md](audio-probe.md) 참조).
- 정서가(valence)는 판정에 쓰지 않는다 — 판정 경로는 각성만 본다. 음향만으로는 같은 활성 안에서 긍정과 부정이
  안정적으로 갈리지 않고, 우리 실측에서도 53~59%(동전)였다.

## 3. `f0_range`는 보조 소견이다

`AXIS_AROUSAL`의 `f0_range_hint`(분노·기쁨 ↑ / 불안·슬픔·아쉬움·다정함 ↓)는 **기록만 하고 판정에 쓰지
않는다.** 표본이 작아 방향을 단정할 근거가 아직 없다. 판정에 넣으면 검증되지 않은 방향 하나가
"셋 중 둘"의 표를 좌우하게 된다.

같은 이유로 관찰 전용으로 남긴 지표가 더 있다 — 지터·쉬머(떨림), 알파비·함마르베리(음색의 어두움).
크기가 반복짝 잡음 바닥 부근이라 게이트 승격을 보류하고 인수 증거 리포트의 관찰 지표로만 쓴다.
자세한 측정치는 [reference.md](reference.md).

## 4. 게이트 모드 — enforce / observe / off

기준의 완성도가 축마다 달라서 차등 운영한다(`AXIS_GATE_MODE`). `clipPasses`는 화자·억양이 통과한 뒤
**enforce 축에서만** 감정 판정을 합불에 반영한다.

| 모드 | 축 | 뜻 | 근거 |
|---|---|---|---|
| `enforce` | angry · happy · anxious | 판정이 **차단**한다 | 방향 규칙이 사람 배우 연기에서 검증됨 (RAVDESS 짝 통과율 angry 92/100% · fearful→anxious 86/100% · happy 87/99%) |
| `observe` | sad | 재고 기록하되 차단하지 않는다 | 사람 배우의 슬픔 연기조차 이 기준에서 47%(보통)·8%(강함)만 통과한다 — 기준 쪽이 먼저 의심스럽다 |
| `observe` | affectionate · wistful | 〃 | 표준 감정 범주가 아니라 어느 외부 코퍼스에도 없다. 검증된 음향 대리 지표가 없으므로 청취만 최종 판단에 쓴다 |
| `off` | neutral | 판정 대상 아님 | 기준선 자신이다 |

observe를 둔 이유는 하나다 — **기준이 미완인 상태의 차단은 잘 만든 클립을 버릴 위험이 차단의 이득보다
크다.** 어려운 축은 재시도 상한에 먼저 닿아 아예 만들어지지 않는다.

### 승격은 사람이 한다

`observe → enforce` 승격을 코드가 자동으로 하지 않는다. 방향 일치율이 올라가도 그것은 **스크리닝
지표**고, 최종 인수는 사람 귀다. 이 저장소의 규약이 그렇게 정해져 있다 — *"기계 판정은 스크리닝이고
최종 기준은 사람 귀다. 자동 판정이 청취와 어긋나면 판정 기준 쪽을 의심한다."* 억양 게이트도 사람
청취로 +1st → +4st 보정하고 나서야 쓸 만해졌다.

승격 기준치(예: 부호 일치율 ≥ 0.8 · `p_sign` < 0.05)는 아직 정해지지 않았다 —
[보정 아티팩트 제안서](../../../docs/calibration-artifact-proposal.md) §7의 미결 질문 4번이 그 자리를 잡고 있다.

## 5. 측정 불가 = 통과

이 저장소는 **못 잰 것을 실패로 세지 않는다.** 감정 게이트가 통과로 돌려보내는 자리가 넷이다.

| 상황 | verdict |
|---|---|
| 축에 각성 규칙이 없다 (neutral) | `no-rule` |
| 대상 또는 중립 기준 클립이 없다 | `unmeasured` |
| 잴 수 있는 지표가 하나도 없다 | `unmeasured` |
| 잰 지표 수가 필요 동의 수(2)보다 적다 | `unmeasured` |

같은 규약이 억양 게이트에도 있다 — `prosodyGate`(`voice-lab/lib/prosody-client.mjs`)는 측정이 실패하면
`{ passed: true, note: "unmeasured" }`를 돌려준다. **보수적 차단을 피한다**는 한 문장이 두 게이트의 공통
선택이다. 측정 실패를 탈락으로 세면 Python·ffmpeg 환경 문제 하나가 축 전체를 못 만들게 만든다.

`shouldAbandonAxis`는 반대쪽 안전장치다 — 판정이 실제로 난 시도가 12회 이상 쌓였는데 90% 이상이
`flat`이면 재시도를 멈춘다. 그건 재시도로 풀 문제가 아니라 cue 자체가 일을 안 하는 것이다.

## 6. 잠정 표식과 언어 확장

`THRESHOLDS_ARE_PROVISIONAL = true`는 코드에 박아 둔 **미완 표식**이다. 출처는 유효하지만(사람 배우
반복짝) **영어 코퍼스 단일 출처**라, 다음 둘을 통과하기 전까지 잠정 지위를 유지한다.

1. **세 언어 생존 확인** — 일본어 HCUDB·OGVC 도착 후 "세 언어에서 같이 살아남는 것만" 기준으로 승격한다.
   각성은 언어를 덜 타지만 확인이 필요하고, 연기된 감정이라 자연 발화보다 크기가 상한 쪽으로 치우칠 수
   있다. 한국어는 KEMDy19·KESDy18이 후보지만 병렬 수록이 아니라 짝 차이를 못 만든다(최종 대조용).
2. **사람 청취 보정** — 억양 게이트에서 한 그대로, 사람 채점 정답에 자동 판정을 맞춘 뒤 승격한다.

코퍼스 현황과 신청 상태는 [reference.md](reference.md)에 있다.

## 7. 인수 증거의 눈금 — 12문장과 0.75

게이트 임계와 별개로, 인수 단계(`voice-lab/lib/acceptance.mjs`)에는 **판정선이 아닌 눈금**이 하나 있다.
비교 짝은 이렇다.

```
대상: 전담 감정 성우 + 감정 태그     ┐ 같은 문장, 같은 태그 —
기준: 중립 성우     + 같은 감정 태그 ┘ 다른 것은 성우뿐이다.
```

두 조건 모두 제품과 같은 감정 태그를 쓰므로 **측정 변수가 성우 하나로 좁혀진다.**

**문장 수 12의 근거**: Fish 테이크 잡음(F0 SD 5.2~10.1Hz)에서 부호 경향이 서려면
**12개 중 9개(0.75)**가 최소선이다. 4문장이면 지표당 관측이 4개뿐이라 테이크 잡음에 그대로 끌려간다.
`EVIDENCE_SIGN_RATE_MARK = 0.75`가 그 눈금이고, **자동 판정선이 아니라 청취 우선순위를 정하는 리포트
눈금**이다 — 인수 단계는 합불을 내지 않는다.

## 8. T_op — 화자 동일성 운용 임계

`operationalThreshold`(`voice-lab/lib/threshold.mjs`):

```
T_op = max(threshold_eer + margin, μ_diff + sigma_mult·σ_diff)     // margin 0.05, sigma_mult 3
```

두 항을 `max`로 묶는다. `threshold_eer + margin`은 EER 보정이 낸 등오류점에 여유를 얹은 값이고,
`μ_diff + 3σ_diff`는 **다른 사람 분포의 꼬리**다. 후자가 더 높으면 EER 점이 남의 목소리 대역에 걸쳐
있다는 뜻이라 그쪽을 따른다.

세트마다 값이 다르다 — Stage 1의 보정 결과가 `state.calibration.t_op`에 들어가고, Stage 2의 JA→KO
재앵커링(`reanchorThreshold`)이 base 센트로이드의 KO within 분포와 대조해 `state.design.t_op_final`을
확정한다. 하류(`30-emotion-loop.mjs` · `40-finalize.mjs`)는 `t_op_final`만 읽는다.

재앵커링이 하는 판단 둘:

- KO within 분포의 p10이 `T_op + reanchor_margin` 이상이면 손대지 않는다.
- 여유가 없으면 `koWithin.mean / calibration.same.mean` 비율로 보정한다. 다만 보정값이 diff 분리선
  (`μ_diff + 2σ_diff`) 이하로 내려가면 `{ ok: false }` — **언어 전이가 과도해 남의 목소리와 겹친다**는
  뜻이라 그 런은 조기 중단한다.

### 백오피스 Scores 화면의 `T_OP`는 복사본이다

`backoffice/frontend/src/views/Scores.jsx`가 `const T_OP = { "1-ai": 0.4903, "3-ai": 0.6149 }`를
하드코딩하고 있다. 이 값들은 **각 세트를 만든 파이프라인 런의 `state.json` `design.t_op_final`을 손으로
옮겨 적은 것**이다(형식: `docs/JSON-FORMATS.md`의 상태 파일 절). 계산처는 `voice-lab/lib/threshold.mjs`의
`operationalThreshold`이며, 백오피스 백엔드는 T_op를 저장하지도 서빙하지도 않는다(`backoffice/` 전체에
`t_op` 문자열이 0회).

따라서 **세트를 다시 만들면 이 상수는 조용히 낡는다.** 화면은 채점 그래프에 기준선을 긋는 용도로만
쓰므로 지금은 감수하지만, 세트를 재생성했다면 같이 고쳐야 한다. (`Scores.jsx`의 주석은 정의처를
`voice-lab/lib/pipeline-lib.mjs`라고 적고 있는데 **그 파일은 없다** — `lib/threshold.mjs`가 맞다.)

---

## 9. 화자 보정 아티팩트

> 이 절은 [`docs/calibration-artifact-proposal.md`](../../../docs/calibration-artifact-proposal.md) §3·§5에서
> 이관했다. 제안서는 A(화자)·B(감정) 두 갈래의 제안 문서로 남고, **채택·구현된 A의 계약과 근거는 여기가
> 정본이다.**

### 9-1. 왜 아티팩트인가

런타임 보정(Stage 1)은 매 런 인기 보이스 3~8명에게 TTS를 시켜 same/diff 쌍을 만들고 EER을 잰다.
소표본이라 **EER이 런마다 ±0.01~0.02 흔들리는데, 그 흔들림이 측정 품질을 올려 주지는 않는다.** 판정
기준이 런마다 다르면 런끼리 비교도 안 된다.

그래서 **한 번 크게 재서 저장하고, 런은 로드만 한다.** 성우 수십 명 × 감정별 줄로 분포를 만들면
`μ_diff + 3σ` 같은 꼬리 통계가 비교할 수 없게 안정된다. TTS는 free 티어라 비용은 $0이고 드는 것은
레이트리밋 시간뿐이다.

- 생성: `node voice-lab/tools/build-speaker-calibration.mjs [--config=…] [--language=ja] [--voices=16]
  [--lines-per-emotion=2] [--diff-pairs=3000] [--out=…] [--dry-run]`
- 로드: `config.calibration.artifact`에 voice-lab 루트 기준 상대 경로를 넣으면 Stage 1이 생성 대신
  로드한다(**TTS 0회**). 경로가 없으면 현행 런타임 보정으로 폴백한다.
- 쌍 구성은 도구와 Stage 1이 **같은 함수**를 쓴다(`buildCalibrationPairs`) — 아티팩트 런과 런타임 보정
  런의 결과가 표본 크기 말고는 같은 절차에서 나오게 하려는 것이다.
- 도구의 TTS는 파일 존재 시 클립 단위로 건너뛴다(멱등 — 중단해도 이어서 돈다).

**구현 현황(2026-08-20)**: 도구·로더·검증·config 키 검증까지 구현됐다. 다만 아티팩트 **실파일은 아직
생성되지 않았고**(`voice-lab/data/calibration/` 없음) 어떤 config에도 `calibration.artifact`가 들어 있지
않다. 남은 검증은 실생성 후 런타임 보정 런과 T_op·재앵커링을 실측 비교하는 것이다.

### 9-2. 최소 계약 — 무엇이 반드시 들어 있어야 하는가

계약의 하한을 정한 것은 **재앵커링이 직접 참조하는 필드들**이다. `reanchorThreshold`가
`calibration.same.mean` · `calibration.diff.mean` · `calibration.diff.std` · `calibration.threshold_eer`를
읽으므로, 이 넷이 있어야 하류 전체가 무변경으로 돈다. `validateCalibrationArtifact`가 로드 시 이를
강제한다.

```jsonc
// voice-lab/data/calibration/speaker-calibration.ja.json
{
  "version": 1,                    // CALIBRATION_ARTIFACT_VERSION과 일치해야 한다
  "generated_at": "…",             // ISO
  "t_op": 0.7,
  "eer": 0.11,
  "auc": 0.97,
  "threshold_eer": 0.48,
  "same": { "mean": 0.82, "std": 0.05, "n": 2660 },  // 재앵커링 비율 보정의 분모
  "diff": { "mean": 0.42, "std": 0.09, "n": 3000 },  // 분리선(μ+2σ)·T_op 계산에 필요
  "meta": {
    "embedding": "speechbrain/spkrec-ecapa-voxceleb",
    "script": "voice-lab/assets/calibration-script-ja.json",
    "search": { "language": "ja", "sort_by": "task_count" },
    "voices": [{ "reference_id": "…", "title": "…", "task_count": 0 }],
    "params": { "margin": 0.05, "sigma_mult": 3, "seed": 20260807, "diff_pair_count": 3000 }
  },
  "limits": ["…"]
}
```

**meta 블록의 공통 규약** — 저장소에 fingerprint/해시 선례는 없고 "재현에 필요한 입력을 리포트 상단에
평문으로 적는" 관례만 있다(`generated_at`, 모델·하이퍼 블록, 경로 문자열, `limits` 배열). 그 관례를
확장한 것이 아래다.

- **위치·이름**: `voice-lab/data/<주제>/<주제>.<변형>.json` — 변형 자리에 언어나 출처(`ja`,
  `fish-generated`)가 들어간다. `emotion-reference.ravdess.json`과 같은 컨벤션이다.
- **필수 항목**: 임베딩/측정 모델 식별자, 문장 세트 경로, 보이스 목록(`reference_id` 포함),
  검색 조건(`language`·`sort_by`), 통계 파라미터(`seed` 포함), `version`(정수), `generated_at`.
- 보이스 목록을 아티팩트에 **고정 저장**하는 것은 재현의 일부다 — 그때 그 보이스들로 잰 분포라는 사실이
  파일 안에 남아야 한다.

### 9-3. meta 불일치는 차단한다

로드 시 `validateCalibrationArtifact`가 아티팩트 meta와 현재 config를 대조해, 다르면 **오류로
멈춘다**(경고가 아니다).

| 대조 항목 | 비교 대상 |
|---|---|
| `meta.embedding` | `CALIBRATION_EMBEDDING_MODEL` (`speechbrain/spkrec-ecapa-voxceleb`) |
| `meta.search.language` | `config.calibration.language` |
| `meta.search.sort_by` | `config.calibration.sort_by` |
| `meta.params.margin` | `config.calibration.margin` |
| `meta.params.sigma_mult` | `config.calibration.sigma_mult` |

**다른 조건으로 만든 임계를 조용히 쓰는 것이 가장 나쁜 실패다.** 그 런의 합불은 전부 오염되는데 겉으로는
정상으로 보인다. 오류 문장은 어긋난 항목을 열거하고 "아티팩트를 다시 생성하거나 config를 맞추라"고
지시한다. 운영이 답답해지면 경고로의 완화를 검토할 수 있으나, 지금은 차단이다.

**대조 대상은 판정에 실제로 영향을 주는 조건뿐이다** — 보이스 목록은 대조하지 않는다(아래 참조).

### 9-4. 재생성 트리거

다시 돌려야 하는 경우는 둘뿐이다.

- **임베딩·측정 모델 교체** — 벡터 공간이 바뀌면 cosine 분포 전체가 바뀐다.
- **문장 세트 변경** — 무엇을 읽혔는지가 바뀌면 같은 화자라도 within 분포가 움직인다.

**보이스 목록의 자연 변동(인기 순위 변화)은 트리거가 아니다.** 세트는 "그때 그 보이스들"로 고정된
스냅샷이고, 그래도 된다는 것이 이 설계의 전제다 — 재는 것은 특정 보이스의 성질이 아니라 **같은 사람 대
다른 사람의 cosine 분포**이기 때문이다. 그래서 meta 대조에도 보이스 목록이 빠져 있다.

### 9-5. 재앵커링은 캐시하지 않는다

아티팩트가 담는 것은 **JA 보정 분포**까지다. JA→KO 재앵커링은 아티팩트에 넣을 수 없다 —
KO 센트로이드는 **그 런의 base 음성에 종속**이라 런마다 새로 만들어야 한다. base가 바뀌면 KO within
분포가 통째로 바뀌므로 캐시된 `t_op_final`은 다른 사람의 임계가 된다.

그래서 분업이 이렇게 갈린다.

| | 무엇 | 어디서 |
|---|---|---|
| 캐시된다 | JA same/diff 분포, `threshold_eer`, `t_op` | 아티팩트 (Stage 1이 로드) |
| 매 런 새로 잰다 | KO within 분포 → `t_op_final` | Stage 2 (`reanchorThreshold`) |

아티팩트가 `same.mean` · `diff.mean` · `diff.std` · `threshold_eer`를 담고 있으면 재앵커링 로직은
**지금 그대로** 돈다. 그것이 §9-2 최소 계약의 이유다.

### 9-6. 보정 언어는 일본어다

현행 JA 선택은 우연이 아니라 판단이다 — **인기(표본 확보가 쉽다) + 일본어 성우의 품질이 좋고, 일본어
성우에게 한국어 발성을 시켰을 때 품질이 괜찮았다는 운영 경험.** 도메인 격차(보정 JA ↔ 운용 KO)는 상수로
남지만, 그 격차는 재앵커링 게이트가 런타임에 처리한다.

| 선택지 | 장점 | 단점 |
|---|---|---|
| **JA 유지 (기본)** | 표본 풍부, 보이스 품질 검증됨, 현행 코드·재앵커링 무변경 | 보정 도메인(JA) ≠ 운용 도메인(KO) 격차가 상수로 남음 |
| KO 전환 | 도메인 일치, 재앵커링 게이트 제거 가능 | trained ko 보이스의 수량·품질 미확인 — 부족하면 세트 자체가 부실해짐 |
| 병행 | 두 세트를 실측 비교 후 결정 | 문서·구현 복잡도, 시간 2배 (비용은 $0) |

생성 커맨드가 `--language`를 받으므로 KO 가용성 조사(검색만 돌려 몇 명이 나오는지)는 언제든 싸게 할 수
있다. 방침은 JA 유지지만 숫자는 알아 둘 가치가 있다.

### 9-7. 표본 품질에서 조심할 것

**diff 쌍 순도가 세트 품질의 핵심이다.** 비슷한 목소리(같은 계열 여성 아나운서톤 등)가 몰리면 diff
분포가 위로 당겨지고, `μ_diff + 3σ`로 계산되는 T_op가 과하게 올라간다. 그러면 멀쩡한 클론이 떨어진다.
성별·연령대·톤이 갈리도록 하는 다양성 기준이 필요하고, 자동화가 어려우면 후보 목록을 사람이 한 번 걸러도
된다 — **한 번 만들면 끝이므로 수작업 비용이 정당하다.**

diff 쌍 샘플링은 시드 고정 난수(`mulberry32`)를 쓴다. 같은 clips·같은 seed면 같은 쌍이 나오고, 그래야
아티팩트를 다시 만들었을 때 달라진 것이 표본인지 절차인지 가려낼 수 있다.

중복 제거는 **author 단위**로 한다. 같은 작성자가 올린 여러 모델은 같은 화자일 수 있고, 그러면
서로 다른 사람이라고 세운 diff 쌍이 실제로는 same 쌍이 되어 diff 분포가 위로 끌려간다.

구현 병목 하나: `voice-lab/generation/fish-api.mjs`의 `searchTrainedVoices`가 `page_number ≤ 5`,
`page_size: 50`을 하드코딩한다. 15~20명은 현 상한으로 닿으므로
파라미터화하지 않았다(도구의 `--voices` 상한을 50으로 뒀다). 현 검색 상한으로 부족해지면 그때 손본다.

---

## 관련

- [감정 표현의 외부 기준](reference.md) — RAVDESS 측정 방법론과 결과 표, 코퍼스 현황
- [감정이 소리로 갈리는가](audio-probe.md) — 첫 음향 측정, 지표별 근사의 근거, 억양 규칙
- [보정 기준 아티팩트 제안](../../../docs/calibration-artifact-proposal.md) — B(감정 게이트 기준 세트)는 여전히 제안 상태다
- `docs/JSON-FORMATS.md` — `state.json`의 `calibration`·`design` 블록 형식
