# Golden PASS 스윕 (r5) — ch2·ch3 여유율 분포 실측 (2026-08-10)

- 목적: 로드맵 2단계. 협조 플레이 성공 수치의 표본을 챕터당 n=1(자유 플레이) →
  n=7(+Golden PASS 6)로 늘려 **문턱 캘리브레이션(로드맵 4단계)의 기준선 분포**를 확보한다.
- 구성: `--arm candidate` = **r5 후보 arm** — persona `han-seoyun-musical-r5`, 챕터 profile
  `han-seoyun-first-date-r1`/`han-seoyun-some-date-r1`, r5 프롬프트 3종(`*-r5-v1`),
  Langfuse label `persona-r5-evaluation-candidate`, carryover 없음(`NO_CARRYOVER_EVALUATION_POLICY`).
  POC 실플레이와 같은 캐릭터 구성이라 자유 플레이 n=1과 직접 합산 가능하다.
- 대상: ch2 `core-first-date-golden-v0.2.0` PASS 6 + ch3 `core-some-date-golden-v0.2.0`
  PASS 6 = 12 시나리오. 라우터는 당일 병합된 recall 확장판(main `f1dd774`)이다.
- 예산: dry-run 12건 합산 base 284콜 / repair 상한 568콜 (승인 308/616 내).
  실사용 **총 346 attempts** = 완주 12판 298 + Golden FAIL 재실행 2판 48.

## 1. 결과 총괄

**12/12 시나리오 Golden PASS 달성** (최초 시도 10/12, 재실행 2/2 해소). 완주 실패·중단 0.

| run | outcome | Golden | meaningful | 사유 | attraction | Δtrust | Δfam | Δcomf | attempts |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fd01 | PASS/PASS | PASS | 8/4 (2.0×) | 5/2 | 30→37 (+7) | +10 | +18 | +0 | 26 |
| fd02 | PASS/PASS | PASS | 9/4 (2.25×) | 4/2 | 30→41 (+11) | +11 | +14 | +0 | 27 |
| fd03 | PASS/PASS | PASS | 8/4 (2.0×) | 4/2 | 30→44 (+14) | +9 | +17 | +0 | 24 |
| fd04-r2 | PASS/PASS | PASS | 9/4 (2.25×) | 5/2 | 30→48 (+18) | +6 | +14 | +5 | 30 |
| fd05 | PASS/PASS | PASS | 6/4 (1.5×) | 3/2 | 30→39 (+9) | +17 | +8 | +0 | 20 |
| fd06 | PASS/PASS | PASS | 7/4 (1.75×) | 5/2 | 30→30 (**+0**) | +20 | +5 | +10 | 28 |
| yj01 | PASS/PASS | PASS | 10/5 (2.0×) | 4/3 | 50→53 (+3) | +24 | +5 | +1 | 23 |
| yj02 | PASS/PASS | PASS | 10/5 (2.0×) | 5/3 | 50→55 (+5) | +30 | +0 | +5 | 25 |
| yj03 | PASS/PASS | PASS | 9/5 (1.8×) | 5/3 | 50→59 (+9) | +23 | +5 | **−9** | 27 |
| yj04 | PASS/PASS | PASS | 10/5 (2.0×) | 6/3 | 50→64 (+14) | +13 | +8 | +10 | 26 |
| yj05 | PASS/PASS | PASS | 10/5 (2.0×) | 5/3 | 50→65 (+15) | +25 | +0 | +8 | 23 |
| yj06-r2 | PASS/PASS | PASS | **5/5 (1.0×)** | **3/3 (1.0×)** | 50→50 (**+0**) | +17 | +5 | +5 | 19 |

- 정확 경계 시나리오(fd05 조기 정산, yj06 5/5·3/3)는 설계대로 경계에서 PASS했다.
- run ID: `r5sweep-{fd01..fd06,yj01..yj06}-20260810` (fd04·yj06은 `-r2` 재실행이 정본),
  로컬 `evaluation-runs/` + Langfuse session 동명.

## 2. 여유율 분포 (자유 플레이 합산, 챕터당 n=7)

| 챕터 | 표본 | meaningful 여유율 | 사유 여유율 |
| --- | --- | --- | --- |
| Ch2 (요구 4/2) | Golden 6 + live 1 | Golden 1.5~2.25× (중앙 2.0×) · live 1.5× | 1.5~2.5× (중앙 2.25×) |
| Ch3 (요구 5/3) | Golden 6 + live 1 | Golden 1.0~2.0× (중앙 2.0×) · live 1.2× | 1.0~2.0× (중앙 1.67×) |

- **협조 플레이의 실질 밴드는 meaningful 5~10, 사유 3~6종**이다. Ch1 실측(10~12/5~6종,
  요구 4/2 대비 2.5~3×)과 비교하면 ch2·ch3 요구치는 이미 이 밴드의 하단을 물고 있다.
- Ch1 문턱 가설 6~7/3을 이 밴드에 대입하면: 협조 플레이 6~9 meaningful이 1.0~1.5×
  여유로 압축된다 — **"첫 시도의 상당수가 HOLD 밴드"라는 성공 기준(로드맵 원칙 1)과
  정합하는 방향**이다. 단 §4의 캐릭터 개시 변동을 먼저 통제해야 한다.

## 3. 4축 델타 관찰 (사유-축 리밸런싱 입력)

1. **attraction: 협조 대본의 중앙값은 Δ+7(ch3)~+10(ch2), 그리고 +0이 2판이다**
   (fd06, yj06-r2). 자유 플레이 몰빵 상승 폭 +15~19와 합치면: 의도적 attraction
   플레이만 +15 안팎에 도달하고, 평범한 협조 플레이는 +0~+14에 흩어진다. "설렘 없는
   PASS"가 Golden에서도 재현됐다 — 4단계 attraction AND/OR 문턱의 실측 기준값.
2. **trust가 Golden 대본에서는 오른다** (ch2 +6~+20, ch3 +13~+30). 자유 플레이 협조
   7판 중 5판 +0과 대조적 — TSD·취약 공개 턴이 대본에 설계돼 있기 때문. 신뢰 상승
   경로가 "없다"기보다 **특정 발화 패턴에만 열려 있다**는 3b 분석과 합치.
3. **comfort는 협조 대본에서 거의 정체** (ch2 6판 중 4판 +0). 하강은 작동(yj03 갈등
   회복 −9).
4. 사유 사용 분포(12판 합산): RESPECTFUL_CURIOSITY 12 · THOUGHTFUL_SELF_DISCLOSURE 12 ·
   EMPATHETIC_RESPONSE 8 · THOUGHTFUL_PROPOSAL 7 · GENERIC_COMPLIMENT 6 ·
   PLAYFUL_BANTER 6 · SHARED_INTEREST 3. attraction 가능 사유가 하위 3개에 몰려 있는
   편중이 대본에서도 그대로 관찰된다.

## 4. 최초 시도 이탈 2건 — 캐릭터 개시 prerequisite 변동 클래스 (핵심 발견)

fd04·yj06의 최초 시도는 **중단이 아니라 완주 후 FAIL**이었다. 둘 다 같은 구조다:

| run | readiness | 정산 사유 | 원인 |
| --- | --- | --- | --- |
| fd04 초회 | 9/4·4종 (충분) | `FAIL_AFFECTION_NOT_DISCLOSED` | 서윤의 호감 공개가 그 판에서 미발화 |
| yj06 초회 | 5/5·3/3 (정확 충족) | `FAIL_VULNERABILITY_NOT_DISCLOSED` | 서윤의 취약 공개가 그 판에서 미발화 |

- 사용자측 readiness는 채웠는데 **캐릭터측 개시 조건(호감/취약 공개)이 확률적으로
  미발화**해 FAIL. Phase D의 pass_05/06 "호감 공개 변동" 클래스가 r5 프롬프트에서도
  재현된 것 — r4 특이 현상이 아니다. 재실행 2/2에서 정상 발화·PASS.
- 발생률: 협조 대본 기준 최초 시도 **2/12 (~17%)**. 플레이어에게는 완전히 불가시한
  실패다(내가 뭘 잘못했는지 알 수 없음).
- **문턱 인상 전에 이 변동을 통제(또는 최소한 계측)해야 한다.** 난이도의 재료는 판정
  품질이어야 하는데(로드맵 원칙 3), 캐릭터 개시 변동이 만드는 FAIL은 난이도가 아니라
  복불복이다. HOLD 결말 대사 설계(원칙 2)와 함께, 개시 조건 미발화 판의 결말 처리
  (혹은 writer가 공개 여지를 여는 조건 명시)를 3·4단계 설계에 포함할 것.

## 5. 다음 연결

1. **3단계(사유-축 리밸런싱)**: §3의 사유 편중·trust 경로·attraction 기준값이 입력.
2. **4단계(문턱·축 요건)**: §2 분포가 기준선. Ch1 6~7/3 가설은 방향 유지, 단
   §4 변동 통제와 HOLD 결말을 같은 사이클에서 처리.
3. 라우터 v2(당일 병합) 아래서 12판 전부 터미널 발화가 정상 라우팅됐다 — Golden
   happy-path 회귀 무결 재확인.

## 부록 — 재현 정보

- 실행: `uv run relationship-quest-eval run-first-date-live|run-some-date-live
  --dataset <v0.2.0> --scenario-id <id> --arm candidate --run-id r5sweep-*-20260810 --execute`
- 이탈 초회 run(`r5sweep-fd04-20260810`, `r5sweep-yj06-20260810`)도 `evaluation-runs/`와
  Langfuse에 보존 — 캐릭터 개시 변동 클래스의 transcript 근거.
- main `f1dd774` (라우터 recall 확장 병합 직후), 스윕 당일 단일 세션 실행.
