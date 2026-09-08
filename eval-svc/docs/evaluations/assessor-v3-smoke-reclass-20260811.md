# Assessor v3 — Langfuse 배선·스모크·참고 셋 재분류 (2026-08-11)

- 브랜치: `feat/assessor-v3-reason-rebalance` (스펙·계획·구현 12커밋 + A/B 준비 3커밋)
- 목적: 전체 A/B(38판) 전에 v3 후보의 원격 배선을 실증하고, 자유 플레이 참고 셋으로
  기류 어휘의 첫 표적 검증 데이터를 얻는다(스펙 §5의 2층).
- 선행 코드(이 사이클): binding 배선(`247bd08` — 최종 리뷰 park 항목 0 해소),
  참고 셋 sync 커맨드(`4656a6e`+`5f376fc` — `sync-langfuse-live-play-reference`).
  둘 다 task 리뷰 승인, 927 passed.

## 1. 원격 배선 (Langfuse)

- **v3 프롬프트 12정의 등록**: label `split-assessor-v3-candidate`(candidate 9 —
  assessor는 3챕터 전부 `*-turn-assessor-r5-v2`) + `split-assessor-v3-candidate-ch3base`
  (r4 ch3 mirror 3). 기존 label 불변. 재실행 시 12 UNCHANGED — idempotency·왕복 일치 실증.
- **참고 셋 업로드**: dataset `ref-live-play-20260810-dev`(id `cmsobwpu4005tad0doi5to6xh`),
  보존된 자유 플레이 9 runs → **턴 아이템 130개**(skip 0). 아이템에 expectation 없음
  (REFERENCE — Golden 아님, 회귀 게이트 금지. 이름의 `golden` 문자열은 커맨드가 거부).

## 2. v3 스모크 — 첫 라이브 실증 (`v3smoke-fd01-20260811`)

ch2 `first_date_select_and_confirm_pass_01`, candidate arm + `--assessor-vocabulary v3`,
label `split-assessor-v3-candidate`.

- **COMPLETED, actual PASS = expected PASS, Golden PASS.** 25 attempts(repair 2).
- **`FLIRTATIOUS_TENSION`이 Golden 대본에서도 실발화** — 정산 사유 5종에 포함
  (FLIRTATIOUS_TENSION·PLAYFUL_BANTER·RESPECTFUL_CURIOSITY·SHARED_INTEREST·TSD).
  provider 스키마→domain validator→엔진→정산까지 신규 코드가 관통한 첫 사례.
- 같은 시나리오의 v2 스윕(r5sweep-fd01, 2026-08-10) 대비 축 변화:

| | meaningful | 사유 | Δfam | Δtrust | Δcomf | Δattr |
| --- | --- | --- | --- | --- | --- | --- |
| v2 (스윕) | 8/4 | 5종 | +18 | +10 | +0 | +7 |
| v3 (스모크) | 8/4 | 5종 | +13 | **+15** | +5 | +5 |

  trust 상향은 축 우선순위 규칙의 설계 방향과 일치. 단 n=1 — 분포 주장은 A/B에서.
- terminal trace `794de134cceb8986a89de97ef5d7cf92`, FLUSHED.

## 3. 참고 셋 재분류 — 기류 어휘 표적 검증 (12콜, 유효 12/12 첫 시도)

기류성 턴 6개(ch2 attraction 실험 `run_2aa6b9e9308c` t5/8/11, ch3 반말 기류
`run_0fdc6be859ae` t5/8/12)를 v2·v3로 각각 오프라인 재분류:

```text
2aa6 t8 : GENERIC_COMPLIMENT(ATTR,SMALL)  → SINCERE_COMPLIMENT(ATTR,MEDIUM)
0fdc t12: PLAYFUL_BANTER(ATTR,MEDIUM)     → FLIRTATIOUS_TENSION(ATTR,MEDIUM)
0fdc t8 : EMPATHETIC_RESPONSE(COMF,MEDIUM) → (무변화, meaningful true→false)  ← 관찰 항목
나머지 3턴: 양쪽 다 무변화 (일치)
```

- **설계 의도 재현 2건**: 근거 있는 칭찬의 SMALL→MEDIUM 승격, 기류 왕복 턴의
  FLIRTATIOUS_TENSION 대체. BOUNDARY_RESPECT·부정 2종은 이 표본에서 미발화(표본이
  협조·기류 턴이라 예상 범위).
- **관찰 항목 1건**: ch3 t8("안주도 먹어." — 배려 제스처)이 v3에서 credit 소실.
  단순 rename이 아닌 소실 클래스로, v3의 무변화 규칙 강화가 짧은 배려 발화를
  과도하게 깎는지 A/B에서 계수할 것(회귀 판단은 n=1로 하지 않는다).
- 원자료: `.superpowers/sdd/ab-stage-prep/reclass-results.json` (로컬, 미커밋).

## 4. 다음 — 전체 A/B (실행 직전 콜 예산 재승인)

1. baseline 보충 12판(r5 HOLD/FAIL, v2 어휘) + 후보 38판(3챕터 전체, v3) —
   dry-run 합산 후 승인. ch1 baseline은 r4 기록 간접 비교 vs 14판 보충 중 선택.
2. 판정: outcome·Golden 일치율 동등 이상, PASS 대본의 부정 어휘 오발화 0,
   유효성 v2 동급(스모크·재분류 첫 신호는 양호: 37콜 중 repair 2).
3. §3의 credit 소실 클래스와 캐릭터 개시 변동 클래스(`FAIL_*_NOT_DISCLOSED`)를
   어휘 효과와 분리 집계.
4. 사람 리뷰 캘리브레이션(신규 사유 걸린 턴 전수)은 A/B 결과와 함께 — 승격 게이트.
