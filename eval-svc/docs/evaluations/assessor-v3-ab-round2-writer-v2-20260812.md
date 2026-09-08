# Assessor v3 A/B 라운드 2 — writer 구어체(r5-v2) 조건 재실행 (2026-08-12)

- 사유: 사람 리뷰의 판정 기반을 실제 출시 조합(writer r5-v2 구어체 + v3 어휘)에 맞추기
  위한 사용자 지시. 라운드 1(문어체, `assessor-v3-ab-20260811.md`)을 리뷰 기준에서 대체.
- 구성: 후보 = v3 어휘 + writer v2, label `split-v3w2-candidate`, 38판.
  baseline = v2 어휘 + writer v2, label `split-w2-base`, non-PASS 12판.
  50판 완주(수동 회복 별칭 6건 포함), 총 1,079 attempts(계획 base 1,001/상한 2,002 내).
  Golden 이탈은 재시도 없이 첫 시도 표본 원칙 유지.

## 결과

| 세트 | outcome | Golden | repairs |
| --- | --- | --- | --- |
| 후보 v3+w2 (38) | 35/38 | 35/38 | 61 |
| baseline v2어휘+w2 (12) | **12/12** | 12/12 | 17 |

1. **이탈 3건 전부 개시 변동 클래스**(fd04·fd06 `FAIL_AFFECTION_NOT_DISCLOSED`,
   yj07 `FAIL_VULNERABILITY_NOT_DISCLOSED`) — 어휘 귀속 이탈 **0건**. 라운드 1의
   ch1 hold_07 credit 소실(0/0)은 이번 라운드 비재현(1/1 충족, Golden PASS) —
   확률 클래스로 재분류.
2. **신규 5코드 전부 발화**: FLIRTATIOUS 22 · SINCERE 9 · BOUNDARY_RESPECT 7 ·
   DISENGAGED 4 · **AWKWARD_OVERSTEP 2**(라운드 1에서 0회 — 구어체 대사가 과속
   재료를 만든 것으로 추정). GENERIC은 2회로 축소.
3. **유효성 부담 증가 (승격 판단 참고 신호)**: 후보 repairs 61(라운드 1의 23 대비
   2.7배) + 다중 유효성 중단 3판(yj03 3회차, yj04 5회차, yj08 4회차 완주 —
   `SPLIT_OUTPUT_INVALID_AFTER_REPAIR` 클래스). 전송 오류(빈 stdout) 클래스도 산발.
   구어체 대사가 assessor의 evidence 부분문자열/판정 부담을 키우는 가설 — 승격 전
   유효성 중단률 계측을 P2 반복(3회)에 포함할 것.
4. 사람 리뷰 패킷 v2 재발급: 신규 사유 턴 전수 44건 + credit 소실 4건
   (artifact 31fb2750, 로컬 `.superpowers/sdd/ab-stage-prep/human-review-packet.md`).

## 판정

회귀 게이트 기준(라운드 1과 동일 3항목)은 writer v2 조건에서도 유지 — outcome·Golden
동등 이상, PASS 대본의 부정 어휘 파손 0, 단 유효성은 "동급" 판정 유보(§3의 repairs
증가). 승격 게이트는 사람 리뷰 패킷 v2 판정 대기.

- run 원본: `evaluation-runs/{v3w2-*,w2base-*}-20260812` (+ `-manual`/`-diag` 별칭),
  Langfuse 동명 session.
