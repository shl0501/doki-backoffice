# 활성 캐릭터 r5 메인 여정 라이브 검증 — 2026-09-04

## 결론

박세라를 제외한 활성 캐릭터 네 명의 새 persona와 메인 챕터를 실제 provider로 두 번 독립 실행했다.
두 실행 모두 12개 챕터가 전부 통과했으므로, 캐릭터별 메인 여정 2회 연속 PASS 승격 조건을 충족한다.

| 캐릭터 | persona | quest | 1차 | 2차 |
|---|---|---|---:|---:|
| 이서연 | `lee-seoyeon-r7` | `lee-seoyeon-quest-v11` | 3/3 | 3/3 |
| 이하은 | `lee-haeun-r3` | `lee-haeun-quest-v12` | 3/3 | 3/3 |
| 한소민 | `han-somin-r3` | `han-somin-quest-v12` | 3/3 | 3/3 |
| 서지안 | `seo-jian-r4` | `seo-jian-quest-v12` | 3/3 | 3/3 |

총 결과는 24/24 PASS다. 생성 계약 위반, 정산 증거 부족, 선행 챕터 실패는 없었다.

## 실행 근거

- 하네스: `scripts/pdf_five_character_live.py`
- 모드: `local-in-memory-live-provider`
- 시나리오: `pdf-five-character-live-v2`
- 시나리오 digest: `ffa773d844246b4123ef0a1ca4551e9f3c1d67da4a559d263be5bb0670bff519`
- 1차 아티팩트: `_workspace/pdf-five-character-live-active-r5-rep1/summary.json`
- 2차 아티팩트: `_workspace/pdf-five-character-live-active-r5-rep2/summary.json`

두 summary의 `passed`는 모두 `true`이며, 각 실행은 FileContentSource와 in-memory run repository를
사용했다. 운영 데이터베이스나 운영 API에는 쓰지 않았다.

## 한계

이 검증은 고정 시나리오에서 생성 대사, assessment, 정산과 1장→2장→3장 carryover를 확인한다.
모든 자유 입력을 포괄하지 않으며, 확률적 provider의 장기 분포를 보장하지 않는다. 그래서 served-wire
스냅샷과 전체 회귀 테스트를 별도 결정적 게이트로 유지한다.
