# 보정 기준 아티팩트 제안 — 화자 T_op와 감정 게이트 기준의 사전 생성

> §3·§5의 운영 근거: [`voice-lab/docs/emotion/calibration.md`](../voice-lab/docs/emotion/calibration.md) §9.

이 문서는 **제안서**다. 확정된 스펙이 아니며, 특히 감정 표본 생성 방식은 결론을 내리지
않고 선택지의 장단을 나열한다. 채택이 확정되면 실험 설계 부분은 `voice-lab/docs/`
트리에 정본을 둔다. 2026-08-20 작성.

> **구현 현황 (2026-08-20)**: §3의 A(화자 보정 세트)는 §6 단계 ①대로 구현되었다 —
> 생성 커맨드 `voice-lab/tools/build-speaker-calibration.mjs`, 로더는
> `10-calibration.mjs`의 `config.calibration.artifact` 분기(런타임 보정 폴백 유지),
> 검증·쌍 구성 공용 로직은 `voice-lab/lib/speaker-calibration.mjs`. 미결이던 meta
> 불일치 정책은 **차단**으로 결정했다(§5). 아티팩트 **실생성**과 런타임 보정 런 대비
> 실측 비교(§6 검증란)는 아직 남아 있다. B(감정 게이트 기준 세트)는 여전히 제안 상태다.

핵심 제안 한 줄: 파이프라인이 쓰는 두 판정 기준 — 화자 동일성 임계값 T_op와 감정
게이트 min_delta — 를 **런마다 계산하거나 소스에 하드코딩하는 대신, 한 번 대규모
표본으로 생성해 메타데이터와 함께 아티팩트로 저장하고 런은 로드만 하게** 바꾼다.

## 1. 배경 — 무엇이 문제인가

### 1.1 화자 T_op: 런마다 소표본으로 재계산한다

현재 `voice-lab/generation/stages/10-calibration.mjs`는 런을 시작할 때마다 Fish의
일본어 인기 보이스를 검색해 TTS를 만들고 ECAPA 임베딩으로 same/diff 분포를 재서
T_op를 새로 뽑는다.

| 설정  | 보이스 |              문장 | same 쌍 | diff 쌍 |
| ----- | -----: | ----------------: | ------: | ------: |
| smoke |      3 |  7 (감정 7 × 1줄) |      63 |      30 |
| 3ai   |      8 | 14 (감정 7 × 2줄) |     728 |     400 |

- 이 표본 크기에서는 EER 추정 자체가 런마다 ±0.01~0.02 흔들린다. 매 런 반복은
  측정 품질을 올려주지 않는다 — 같은 절차를 같은 조건으로 다시 수행할 뿐이다.
- 비용은 free 티어 TTS(`s2.1-pro-free`)라 $0이지만, 런마다 수십~백여 회의 TTS와
  임베딩 시간을 태운다.
- 참고 실측(smoke, run `20260819-164527`): EER 0.1302, threshold_eer 0.4802,
  AUC 0.9571, T_op 0.7046.

### 1.2 감정 게이트 min_delta: 남의 코퍼스 48짝에서 나온 하드코딩 상수다

`voice-lab/lib/emotion-gate.mjs`의 `AROUSAL_CUES`는 클립이 "움직였다고 볼 최소
크기"를 정의한다.

```js
export const AROUSAL_CUES = [
  { metric: "f0_median_hz", min_delta: 5.24 },
  { metric: "intensity_mean_db", min_delta: 0.85 },
  { metric: "voiced_rate_hz", min_delta: 0.27 },
];
```

이 값의 출처는 RAVDESS(영어, 사람 배우)의 **중립 반복짝 48개**다. 코드 스스로
`THRESHOLDS_ARE_PROVISIONAL = true`로 잠정 지위를 선언하고 있으며, 약점이 셋이다.

- **도메인 불일치** — 우리가 판정하는 대상은 Fish TTS의 한국어 출력인데, 기준은
  영어 사람 육성의 재현성 잡음이다.
- **표본 크기** — 48짝은 중앙값 하나 뽑기에도 빠듯하다.
- **기준이 영원히 안 생기는 축** — `AXIS_GATE_MODE`에서 sad·affectionate·wistful은
  observe(기록만, 차단 안 함)다. sad는 사람 연기 기준에서 방향 일치가 낮아서,
  affectionate·wistful은 표준 감정 범주가 아니라 **외부 코퍼스가 존재하지 않아서**다.
  후자는 기다려도 해결되지 않는다 — 자가 생성 기준만이 유일한 경로다.

### 1.3 이미 절반쯤 와 있다

이 제안은 무에서 시작하지 않는다.

- `--seed-calibration-from=<run-id>` (`voice-lab/generation/run-pipeline.mjs`)가 이미
  다른 런의 `state.calibration`을 통째 복사해 보정 단계를 건너뛴다. 주석이 근거까지
  적어 뒀다: "임계값은 화자 무관 — 재앵커링은 새 base로 수행됨". **이 제안은 이
  플래그의 일반화다** — "다른 런"이 아니라 "버전 있는 아티팩트"에서 시드한다.
- 감정 쪽은 `voice-lab/tools/build-emotion-reference.mjs`가 이미 "코퍼스 → 통계 →
  `voice-lab/data/emotion-reference/*.json`" 파이프를 갖고 있다. 입력을 RAVDESS에서
  자가 생성 음원으로 바꾸는 문제다.

## 2. 제안 요약

두 층의 보정 아티팩트를 만든다. 구조는 동일하다.

|           | A. 화자 보정 세트                                | B. 감정 게이트 기준 세트                        |
| --------- | ------------------------------------------------ | ----------------------------------------------- |
| 대체 대상 | 런마다 도는 `10-calibration.mjs`                 | `emotion-gate.mjs`의 하드코딩 min_delta         |
| 생성 표본 | 인기 보이스 15~20명 × 14문장                     | 보이스 수십 명 × 문장 수십~수백 개 × 감정축     |
| 산출      | T_op와 same/diff 분포 통계                       | 축별 잡음 바닥(min_delta)·방향 검증·효과 스케일 |
| 저장      | `voice-lab/data/calibration/`                    | `voice-lab/data/emotion-reference/`             |
| 런의 역할 | 로드만 (재앵커링은 런마다 유지)                  | 로드만 (판정 로직 무변경)                       |
| 재생성    | 임베딩 모델·문장 세트가 바뀔 때만, 명시적 커맨드 | 동일                                            |

공통 원칙: 아티팩트에는 **생성 조건 메타**(임베딩 모델, 문장 세트, 보이스 목록,
검색 조건)를 함께 기록하고, 로드 시 현재 환경과 대조한다.

## 3. A. 화자 보정 세트

### 3.1 현행 흐름과 아티팩트가 채워야 할 계약

T_op 계산(`voice-lab/lib/threshold.mjs`):

```
T_op = max(threshold_eer + margin, μ_diff + sigma_mult·σ_diff)     // margin 0.05, sigma_mult 3
```

결과는 `state.calibration`에 저장되고, `20-design-base.mjs`의 JA→KO 재앵커링
(`reanchorThreshold`)이 base 센트로이드의 KO within 분포와 대조해 `t_op_final`을
확정한다. 하류(`30-emotion-loop.mjs`, `40-finalize.mjs`)는 `state.design.t_op_final`만
쓴다.

여기서 아티팩트의 **최소 계약**이 나온다. `reanchorThreshold`가
`calibration.same.mean`, `calibration.diff.mean`, `calibration.diff.std`,
`calibration.threshold_eer`를 직접 참조하므로, 아티팩트는 최소한 다음을 담아야
하류 전체가 무변경으로 동작한다.

```jsonc
// voice-lab/data/calibration/speaker-calibration.ja.json (제안)
{
  "version": 1,
  "generated_at": "…", // ISO
  "t_op": 0.7,
  "eer": 0.11,
  "auc": 0.97,
  "threshold_eer": 0.48,
  "same": { "mean": 0.82, "std": 0.05, "n": 2660 }, // 재앵커링 비율 보정의 분모
  "diff": { "mean": 0.42, "std": 0.09, "n": 3000 }, // 분리선(μ+2σ)·T_op 계산에 필요
  "meta": {
    // §5 공통 규약 참조
    "embedding": "speechbrain/spkrec-ecapa-voxceleb",
    "script": "voice-lab/assets/calibration-script-ja.json",
    "search": { "language": "ja", "sort_by": "task_count" },
    "voices": [{ "reference_id": "…", "title": "…", "task_count": 0 }],
    "params": {
      "margin": 0.05,
      "sigma_mult": 3,
      "seed": 20260807,
      "diff_pair_count": 3000,
    },
  },
  "limits": ["…"],
}
```

구현 메모: 이 스키마 그대로 구현되었다. 런에서 참조할 때는 `config.calibration.artifact`에
voice-lab 루트 기준 상대 경로(`data/calibration/speaker-calibration.ja.json`)를 넣는다.
로드 시 `validateCalibrationArtifact`가 version·통계 필드(재앵커링이 참조하는
`same.mean`/`diff.mean`/`diff.std`/`threshold_eer` 포함)·meta(임베딩 모델, language,
sort_by, margin, sigma_mult)를 현재 config와 대조한다.

**재앵커링은 캐시하지 않는다.** KO 센트로이드는 그 런의 base에 종속이라 런마다
새로 만들어야 하며, 위 통계들이 아티팩트에 있으면 재앵커링 로직은 지금 그대로다.

### 3.2 표본 확대

- 보이스 15~20명 × 14문장(감정 7 × 2줄) 규모면 same 쌍 1,400~1,800개, diff 쌍은
  샘플링 상한을 올려 수천 개까지 가능하다. μ_diff + 3σ 같은 꼬리 통계가 지금과는
  비교할 수 없게 안정된다. 비용은 free 티어라 $0.
- 구현 병목: `voice-lab/generation/fish-api.mjs`의 `searchTrainedVoices`가
  `page_number ≤ 5`, `page_size: 50`을 하드코딩하고 author 단위로 중복 제거한다.
  15~20명은 현 상한으로도 닿지만, 여유를 두려면 페이지 상한의 파라미터화가 필요하다.
  (구현에서는 파라미터화하지 않았다 — 도구의 `--voices` 상한을 50으로 두었고, 현
  검색 상한으로 부족해지면 그때 손본다.)
- **diff 쌍 순도가 세트 품질의 핵심이다.** 비슷한 목소리(같은 계열 여성 아나운서톤
  등)가 몰리면 diff 분포가 위로 당겨져 T_op가 과하게 올라간다. 보이스 선별 시
  성별·연령대·톤이 갈리도록 하는 다양성 기준이 필요하다. 자동화가 어려우면 후보
  목록을 뽑아 사람이 한 번 걸러도 된다(한 번 만들면 끝이므로 수작업 비용이 정당하다).

### 3.3 보정 언어 — 일본어 유지를 기본으로 한다

현행 일본어 선택은 우연이 아니라 판단이다: 인기(표본 확보 용이) + **일본어 성우의
품질이 좋고, 일본어 성우에게 한국어 발성을 시켰을 때 품질이 괜찮았다는 운영 경험.**
격차는 재앵커링 게이트가 런타임에 처리한다. 그래도 선택지는 기록해 둔다.

| 선택지             | 장점                                                     | 단점                                                                 |
| ------------------ | -------------------------------------------------------- | -------------------------------------------------------------------- |
| **JA 유지 (기본)** | 표본 풍부, 보이스 품질 검증됨, 현행 코드·재앵커링 무변경 | 보정 도메인(JA)≠운용 도메인(KO) 격차가 상수로 남음                   |
| KO 전환            | 도메인 일치, 재앵커링 게이트 제거 가능                   | trained ko 보이스의 수량·품질 미확인 — 부족하면 세트 자체가 부실해짐 |
| 병행               | 두 세트를 실측 비교 후 결정                              | 문서·구현 복잡도, 시간 2배 (비용은 $0)                               |

권장: JA로 세트를 만들되, 생성 커맨드가 `--language`를 받게 해서 KO 가용성 조사
(검색만 돌려 몇 명이 나오는지 확인)는 언제든 싸게 할 수 있게 한다.

### 3.4 구현 변경점 — 전부 구현됨 (2026-08-20)

1. ✅ 생성 커맨드: `node voice-lab/tools/build-speaker-calibration.mjs
   [--config=<pipeline config>] [--language=ja] [--voices=16] [--lines-per-emotion=2]
   [--diff-pairs=3000] [--out=…] [--dry-run]` — fish 블록·보정 파라미터는 지정한
   pipeline config(기본 1ai)에서 재사용하고, 쌍 구성은 Stage 1과 같은
   `buildCalibrationPairs`(`lib/speaker-calibration.mjs`)를 공유한다. `--dry-run`이
   호출 수·쓰기 경로를 JSON으로 먼저 보고한다(`build-emotion-reference.mjs` 패턴).
   TTS는 파일 존재 시 클립 단위로 건너뛴다(멱등 — 중단해도 이어서 돈다).
2. ✅ 로더 전환: `10-calibration.mjs`가 `config.calibration.artifact` 경로가 있으면
   생성 대신 로드 + 메타 대조로 `state.calibration`을 채운다(TTS 0회, 아티팩트 출처는
   `state.calibration.artifact`에 기록). 경로가 없으면 현행 런타임 보정으로 폴백.
3. ✅ `pipeline-config.mjs`에 `calibration.artifact` 키 검증 추가. 누락돼 있던
   `calibration.sort_by` 검증도 함께 추가했다.

## 4. B. 감정 게이트 기준 세트

### 4.1 제안 구조 — 두 분포

게이트가 실제로 판정하는 조건과 똑같은 조건으로 잰다: **같은 보이스·같은 문장에서
감정 cue를 붙였을 때 vs 중립일 때.**

- **잡음 분포** — 같은 보이스·같은 문장을 중립으로 **두 번** 생성한 짝의 |차이|.
  RAVDESS 반복짝 48개가 하던 역할(min_delta = 재현성 잡음 바닥)의 직접 대체다.
  자가 생성이라 수백~수천 짝으로 키울 수 있고, **순환 논리가 없다** — 반복 잡음은
  "Fish 출력다움"과 무관한 순수 재현성 측정이다.
- **효과 분포** — 축별로 cue본 vs 중립본의 지표 차이. 여기서 (a) Fish의 cue가
  한국어에서 실제로 문헌의 방향(`AXIS_AROUSAL`)대로 움직이는지, (b) 도달 가능한
  delta 크기가 얼마인지를 얻는다. sad가 observe인 이유는 "사람 연기에서 방향 일치가
  낮다"였지만, 게이트가 묻는 것은 "cue가 제 일을 했나"이므로 **우리 도메인에서
  방향이 일관되면 enforce 승격의 근거가 된다.** affectionate·wistful은 이 방법이
  아니면 기준 자체가 생기지 않는다.

순환 논리 경계: 효과 분포로 임계를 만들면 게이트가 "사람이 감정을 듣는가"가 아니라
"Fish 출력답게 생겼는가"를 재게 될 위험이 있다. 역할을 나눈다 — **잡음 분포는
min_delta의 정본으로 채택 가능(비순환), 효과 분포는 방향 검증과 스케일 파악용,
observe→enforce 승격의 최종 관문은 현행 규약대로 사람 청취**(`emotion-gate.mjs`:
"승격은 코드가 아니라 사람의 판단으로 한다").

### 4.2 표본 생성 방식 — 장단 나열 (미결)

| 방식                         | 장점                                                                                                                                        | 단점                                                                                                                                              |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| ① 인기 보이스 + cue 주석     | model create 0회, free 티어라 비용 $0, **게이트의 실제 판정 조건(같은 모델, cue 유/무)과 측정 조건이 정확히 일치**, 보이스 다양성 확보 쉬움 | 실제 산출물(감정 클론 모델)과는 생성 경로가 다름 — 클론을 거친 음성의 잡음 특성이 다를 수 있음                                                    |
| ② 감정특화 클론 모델 수십 개 | 실제 산출물과 동형의 표본 — 운용에서 만나는 분포를 그대로 잼                                                                                | 클론 품질이라는 별도 변수가 섞여 "cue의 효과"와 "클론의 손실"을 분리 못 함, model create 수십 회, 파이프라인 일부를 돌려야 해서 생성 비용·시간 큼 |
| ③ 혼합                       | 기준(잡음·방향)은 ①로 크게 만들고, 소규모 ② 표본으로 "클론 후에도 기준이 유효한가"를 교차 검증                                              | 두 단계 구현, ②쪽 표본이 작아 교차 검증의 통계력은 제한적                                                                                         |

주의점 하나: ①이 게이트 조건과 일치한다는 것은 정확히는 **cue 게이트(클립 선별)**
기준으로서의 얘기다. 게이트는 base 모델에 cue를 붙여 만든 클립을 판정하므로 ①과
동형이다. ②가 재는 것은 "클론까지 끝난 감정 모델의 출력"이라 오히려 **최종 게이트
(held-out 검증)** 쪽 조건에 가깝다. 어느 게이트의 기준을 만드느냐에 따라 정답이
달라질 수 있다 — 이것이 미결로 남기는 실질적 이유다.

### 4.3 규모 감각

예시: 보이스 30명 × 문장 20개 × (감정 7축 + 중립 2회) ≈ **5,400 TTS 호출**.
free 티어라 $0, 제약은 레이트리밋 시간뿐이다. 이 규모면 잡음짝 600개(보이스×문장),
축별 효과짝 600개 — RAVDESS 48짝과는 비교가 안 되는 기반이다. 문장은 감정 중립적
내용으로 통일해(스크립트 내용이 감정을 누설하지 않게) cue만 변인이 되게 한다.

### 4.4 기존 자산 재사용

- `voice-lab/lib/emotion-reference.mjs` — 쌍 구성(`buildRepetitionPairs`), 잡음 바닥
  (`repetitionNoiseFloor`), 짝 차이 집계(`pairedDifferences`/`summarizeBucket`),
  부호검정. 코퍼스 어댑터(`CORPUS_ADAPTERS`)에 `fish-generated`를 추가하는 형태.
- `voice-lab/tools/build-emotion-reference.mjs` — dry-run 패턴, 출력 스키마
  (`repetition_noise`, `emotions[].per_feature`, `limits`). `our_voices_used` 필드가
  처음으로 `true`가 되는 사례 — 외부 코퍼스 수치와 섞이지 않게 파일을 분리한다
  (`emotion-reference.fish-generated.json`).
- 측정은 동일하게 `measureContours`(Praat) — 게이트가 쓰는 지표와 같은 측정기라
  기준과 판정 사이에 측정기 차이가 없다.

### 4.5 구현 변경점

1. 음원 생성 커맨드 신설(방식 확정 후): 보이스 선정 → cue/중립 TTS → wav 정리.
2. `build-emotion-reference.mjs`에 `--corpus=fish-generated` 어댑터 추가.
3. `emotion-gate.mjs`의 `AROUSAL_CUES` min_delta를 아티팩트 로드로 전환(폴백:
   현행 상수). `AXIS_GATE_MODE` 승격은 효과 분포 + 사람 청취 결과를 보고 별도 판단.
4. `pipeline-config.mjs`에 `emotion_loop.emotion_gate` 블록 검증 추가(현재 3ai
   설정에 존재하지만 검증 코드가 없음).

## 5. 아티팩트 공통 규약 (신설)

저장소에 fingerprint/해시 선례는 없고, "재현에 필요한 입력을 리포트 상단에 평문으로
적는" 관례만 있다(`generated_at`, 모델·하이퍼 블록, 경로 문자열 참조, `limits` 배열).
이 관례를 확장해 다음을 규약으로 삼는다.

- **위치·이름**: `voice-lab/data/<주제>/<주제>.<변형>.json` — 변형 자리에 언어나
  출처(`ja`, `fish-generated`)가 들어간다. 기존 컨벤션과 동일.
- **meta 블록 필수 항목**: 임베딩/측정 모델 식별자, 문장 세트 경로, 보이스 목록
  (reference_id 포함), 검색 조건(language·sort_by), 통계 파라미터(seed 포함),
  `version`(정수), `generated_at`.
- **재생성 트리거**: 임베딩·측정 모델 교체, 문장 세트 변경. 이때만 커맨드를 다시
  돌린다. 보이스 목록의 자연 변동(인기 순위 변화)은 트리거가 아니다 — 세트는
  "그때 그 보이스들"로 고정된 스냅샷이고 그래도 된다는 것이 이 제안의 전제다.
- **로드 시 불일치 정책(결정: 차단)**: 아티팩트 meta의 임베딩 모델·검색 조건
  (language, sort_by)·통계 파라미터(margin, sigma_mult)가 현재 config와 다르면
  명확한 오류 문장으로 **차단**한다(`validateCalibrationArtifact`) — 다른 조건으로
  만든 임계를 조용히 쓰는 것이 가장 나쁜 실패라서다. 운영이 답답해지면 경고로의
  완화는 후속 판단. 보이스 목록의 자연 변동은 대조 대상이 아니다(위 재생성 트리거 참조).

## 6. 단계별 실행 계획

| 단계             | 내용                                                            | 산출물                                                       | 검증                                                                          |
| ---------------- | --------------------------------------------------------------- | ------------------------------------------------------------ | ----------------------------------------------------------------------------- |
| ① 화자 세트 — **구현 완료** | 생성 커맨드 + `calibration.artifact` 로더(폴백 유지)            | `speaker-calibration.ja.json`                                | 단위 테스트·dry-run 통과. **남은 것**: 아티팩트 실생성 후 런타임 보정 런과 T_op·재앵커링 비교 |
| ② 감정 잡음 분포 | 표본 생성 방식 확정(§4.2) → 중립 반복짝 생성 → min_delta 로드화 | `emotion-reference.fish-generated.json`의 `repetition_noise` | 새 min_delta로 기존 런 클립들을 재판정해 합불 변화량 확인                     |
| ③ 감정 효과 분포 | 축별 cue 효과 측정 → 방향 검증 리포트 → 승격 후보 선별          | 같은 파일의 `emotions[]` + 승격 제안                         | 사람 청취(현행 규약)로 승격 최종 판단                                         |

①은 ②③과 독립이라 먼저 착수할 수 있다. 각 단계는 커맨드 실행만으로 재현 가능해야
하고, dry-run이 호출 수와 쓰기 경로를 먼저 보고해야 한다.

## 7. 미결 질문

1. **감정 표본 생성 방식** — §4.2의 ①/②/③. cue 게이트 기준이 목적이면 ①, 최종
   게이트까지 겨냥하면 ③이 자연스럽다.
2. **KO 보이스 가용성 조사** — 검색만 돌리는 저비용 조사를 언제 할지. JA 기본
   방침은 유지하되 숫자는 알아 둘 가치가 있다.
3. ~~아티팩트 meta 불일치 시 정책~~ — **차단으로 결정·구현됨** (§5).
4. **observe 축 승격 기준치** — 효과 분포에서 방향 일치율이 얼마 이상이면 청취
   검증에 올릴지 (예: 부호 일치율 ≥ 0.8, p_sign < 0.05 같은 후보 기준).
