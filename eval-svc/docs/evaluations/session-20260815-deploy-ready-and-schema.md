# 세션 작업일지 — 배포 판정, `/finalize`, lease 버그, 스키마 해설 (2026-08-15)

- 위치: 메인 체크아웃 `main`
- 시작: `90c8713` (`docs(readme): tell clones when they must publish`)
- 종료: `554a643` (`docs(schema): explain why content stays a document`)
- 원격: `origin` = `git@github.com:sm-doki-labs/chat-svc.git` (이 세션에서 처음 연결)
- 선행으로 이미 main에 있던 것: 캐릭터 팩 카탈로그·왕다경 `WANG_*`·`/ready` 프로브화
  (`d91136b` 일대). 이 일지는 **그 다음**에 한 일과 판단을 남긴다.

이 문서는 "무엇을 커밋했는가"보다 **왜 그 순서로 갔는지**를 남긴다. `/finalize`가
이미 있는데도 라우터 recall을 운영 오픈 항목으로 읽은 오해, 떠 있는 도커가 HEAD가
아니었던 점, lease 한 줄이 대사를 죽인 점, JSON을 칸으로 안 쪼갠 이유 — 전부
diff가 말해주지 않는다.

---

## 0. 이 세션의 궤적

```
원격 레포 연동 질문
  → origin 부착, 빈 원격에 README 배포 판정 커밋 푸시 (f6174d2)
        ↓
HEAD 기준으로 서비스가 도나
  → 스위트 1671 passed / 떠 있는 compose는 14시간 전 이미지, /ready 503
        ↓
이미지 재빌드·재기동
  → /ready 200, 카탈로그·세션·202는 됨
  → 생성 워커 TypeError (sa.func.make_interval)
        ↓
renew_generation_lease → _db_now_plus + 회귀 테스트 (47ac2ce)
  → 왕다경 1턴 output_ready
  → Golden hold_07 live PASS
  → POC로 pass_13 FAIL(취향 미공개) / pass_01 PASS
        ↓
스키마 해설 md → JSON 거절 절 보강 → HTML → gn-voice 윤문
  → 554a643
```

전환점은 두 개다. 하나는 **공개 종료 면이 `/finalize`라는 사실을 README에 못 박은
것**. 다른 하나는 **떠 있는 상자를 HEAD로 재빌드하니 숨겨진 lease 버그가 바로
드러난 것**.

---

## 1. 공개 계약 — 일반 채팅은 챕터를 닫지 않는다

### 문제

"명시 신청 API가 예비돼 있지 않나" → "`/finalize`가 현재 기능 아님?" →
"일반 채팅에서 끝내는 대사 치면 자동 라우팅 됨?"

문서와 코드가 어긋나 보였다. `FinalProposalRouter` 주석은 클라이언트가 같은 경로로
명시 액션을 보낼 수 있다고 하고, 공개 `SendMessageBody`에는 필드가 없다.

### 해결

확인한 사실:

| 면 | 역할 |
|---|---|
| `POST /v1/runs/{runId}/finalize` | 명시 종료. `clientActionId` 멱등. chat-svc가 최종 사용자 발화·barrier·정산·최종 대사를 함 |
| `POST /v1/runs/{runId}/messages` | 일반 턴만. `userMessage` + `clientMessageId`. HTTP 202 경로는 라우터를 타지 않음 |
| 자유 텍스트 라우터 | 내부 동기 `PocRunStore.send_message(allow_terminal_route=True)` · Golden 러너 |

README Platform 계약에 **일반 채팅으로 챕터는 안 끝난다**를 적었다. 배포 판정
5번도 "라우터 recall"이 아니라 **종료는 `/finalize`만**으로 고쳤다.

### 왜 이렇게

`/finalize`를 들인 이유가 오탐을 줄이려는 것이었다. 공개 `/messages`에 다시
정규식을 태우면 그 결정을 되돌린다. 앱 CTA는 `/finalize`로 보내면 된다.

### 수치

문서만. 커밋 `f6174d2`.

---

## 2. 배포 판정 README

### 문제

배포 기준 현 서비스 평가가 대화에만 있었다. 플랫폼이 canary와 제품 오픈을 같은
일로 읽을 수 있었다.

### 해결

README에 **배포 판정 (2026-08-15)** 절을 넣었다. 파이프라인은 됨, 제품 오픈은
아님. 막는 것 8개(안전 하네스, TTS 스텁, 왕다경 `meetingContext`가
`FIRST_MEETING_CAFE`에만 붙는 점, 왕다경 Golden 없음, `/finalize` 종료,
관측, runbook 전제, 원격/CI).

### 왜 이렇게

판정 표가 다음 작업자의 첫 질문이다. "빈 DB에 올릴 수 있나 / 플랫폼이 붙이나 /
사용자에게 열까 / TTS를 붙이나" — 예, 예, 아니오, 스키마만.

---

## 3. GitHub 연동

### 문제

`git@github.com:sm-doki-labs/chat-svc.git`와 연동. 워킹 트리가 깨끗하면 main에
병합.

### 해결

원격은 빈 저장소였다. 로컬이 이미 `main`. README만 커밋해 첫 푸시.
이후 lease 수정도 푸시(`47ac2ce`). 스키마 문서 `554a643`는 커밋됨.

넣지 않은 것: `.claude/`, `_workspace/`, generation-worker 초안 2개,
`outputs/rqc-technical-strengths.html`.

### 왜 이렇게

한 승인으로 로컬 메모와 산출물까지 올리면 원격이 작업장의 쓰레기통이 된다.

---

## 4. 떠 있는 상자는 HEAD가 아니었다

### 문제

"서비스 잘 돌아가긴 함? 최근 head 기준으로."

### 해결

| 검사 | 결과 |
|---|---|
| `uv run pytest -q` (HEAD `f6174d2`) | **1671 passed**, 157 skipped |
| ruff | authoring 스크립트 import 정렬 1건. 런타임 아님 |
| HEAD `assert_ready` × 로컬 DB | 통과 |
| 떠 있는 compose | API/worker Up **unhealthy**, generation-worker **없음** |
| `/live` | 200 |
| `/ready` | **503** — 이미지 alembic head `0007`, DB는 `0010` |
| `GET /v1/characters` | 500 `unsupported objective activity revision: photo-v1` |
| 단건 카탈로그 | 404 — 옛 이미지에 경로 없음 |

이미지는 14시간 전 `relationship-quest-chat:local`. DB에는 왕다경 v3가 올라가
있는데 프로세스가 `photo-v1`을 몰랐다.

### 왜 이렇게 적나

"테스트가 초록이면 떠 있는 서비스도 초록"이 아니다. 헬스체크가 `/ready`라
구 이미지는 영원히 unhealthy였다.

---

## 5. 재빌드 뒤에 나온 lease 버그

### 문제

HEAD로 다시 빌드하고 테스트. `/ready` 200, 왕다경 카탈로그·세션·202는 됨.
`GET /events`는 `accepted` 다음 `failed` `TEXT_GENERATION_FAILED`.

Gemini는 호출도 안 됐다. generation-worker:

```text
renew_generation_lease
TypeError: Function.__init__() got an unexpected keyword argument 'secs'
```

같은 파일 `_db_now_plus()` 주석이 이미 `sa.func.make_interval(secs=...)`를
금지하고 있었다. `renew_generation_lease`만 그 호출을 썼다. 기본 pytest는
in-memory라 이 줄이 안 돈다.

### 해결

RED 먼저:

- 소스 가드: `renew_generation_lease`에 `sa.func.make_interval` 없음
- 계약 테스트: live claim renew 후 recover 0, 다른 claim이 못 훔침
- postgres 경로에서 TypeError 재현

GREEN: `lease_expires_at=_db_now_plus(lease_seconds)`.

이미지 재빌드 후 왕다경 1턴: `accepted` → `sentence`×3 → `audio` → `video` →
`output_ready`.

### 왜 이렇게

시계는 DB 시계다. SQLAlchemy `func`의 키워드는 Postgres named arg가 아니다.
금지 주석이 있는데 새 메서드가 그걸 다시 쓴 전형적인 회귀.

### 수치

커밋 `47ac2ce`. 기본 스위트 기존 초록 유지. pg 계약 테스트 통과.

---

## 6. Golden과 POC로 기능 확인

### 6.1 eval 러너 — hold_07

`core-split-chapter-golden-v5.3.1` / `split_arranged_early_proposal_hold_07`.
`--execute`. 인프로세스 경로(라우터가 2턴 제안을 잡음).

| 항목 | 값 |
|---|---|
| 기대 / 실제 | HOLD / HOLD |
| Golden | **PASS** |
| act | DEFER |
| 이유 | `HOLD_RELATIONSHIP_READINESS_UNMET` |
| provider | 3회, repair 0 |
| 산출 | `evaluation-runs/split-v531-hold07-funccheck-20260815` |

서윤이 1턴에 뮤지컬을 말했고, 2턴 제안에 보류했다. 파이프라인(대사 → 평가 →
라우팅 → 정산 → 최종 대사)은 살아 있다.

### 6.2 도커 POC — 기대 PASS

일반 턴은 `POST /messages` + SSE, 마지막 신청은 `/finalize`. 평가 커서가
따라잡을 때까지 기다림.

**pass_13** (`run_efdd32802cbb955c01456f50`): 7턴 전부 202, finalize 200.
실제 **FAIL** `FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED`. 서윤이 취미를 LP로만
말했다. 스택 결함이 아니라 writer 변동 + 정산이 맞게 거른 경우.

**pass_01** (`run_ed1f1da55130c6111d690733`): 9턴 + finalize.
실제 **PASS** `ACCEPT_WITH_CONDITION`. 이유 4종, meaningful 7, 다음 장
`FIRST_DATE_MUSICAL`. 8턴에서 서막 조명·음악을 말해 취향이 장부에 잡혔다.

### 왜 둘 다 했나

eval 러너는 라우터로 닫는다. POC는 `/finalize`로 닫는다. 공개 계약 확인은
후자가 아니면 거짓이다.

---

## 7. 스키마 해설 — JSON을 칸으로 안 쪼갠 이유

### 문제

DB 스키마를 왜 이렇게 짰는지, 테이블·컬럼이 왜 그 모양인지 이해 문서가 없었다.
특히 **저작 JSON을 관계형으로 안 쪼갠 논의**가 대화에만 있었다.

### 해결

- `docs/deployment/chat-svc-schema.md` — 왜 문서인가, 거절 다섯, 루프는 프로세스
  JOIN, 어드민이 생겨도 chat-svc는 칸을 안 팜, 일어난 일만 관계형
- `docs/deployment/chat-svc-schema.html` — 봉인 문서 / PIN / 장부 도식
- gn-voice: README는 formal L0(명세라 표·코드 유지). HTML은 lecture L2 캐주얼

한 줄: 칸을 고치는 CMS가 아니라 문서를 발행하는 저장소다.

### 왜 이렇게

SQL이 익숙하면 페르소나 테이블·슬롯 컬럼·루프 enum이 먼저 떠오른다. 그걸
거절한 다섯 이유가 사라지면 다음 작업자가 같은 설계를 다시 저울질한다.

---

## 8. 커밋 트레일

```text
90c8713 docs(readme): tell clones when they must publish   ← 세션 시작
f6174d2 docs(readme): record deploy verdict and finalize-only close
47ac2ce fix(generation): renew lease with _db_now_plus
554a643 docs(schema): explain why content stays a document
```

`f6174d2`·`47ac2ce`는 `origin/main`에 푸시했다.

---

## 9. 검증

| 검사 | 결과 |
|---|---|
| 기본 pytest (재빌드 전 HEAD) | 1671 passed, 157 skipped |
| ruff | 기존 authoring I001 1건. 이 세션 신규 0 |
| `/ready` (재빌드 후) | 200, API·두 워커 healthy |
| 왕다경 1턴 | output_ready |
| hold_07 live | Golden PASS |
| POC pass_01 | PASS / ACCEPT_WITH_CONDITION |
| POC pass_13 | FAIL (취향 미공개 — 정산 정상) |

---

## 10. 함정 (이 세션에서 확인)

1. 공개 `/messages`는 종료 대사를 받아 주고 챕터를 안 닫는다. Golden 러너와
   다르다.
2. 떠 있는 compose digest ≠ git HEAD. `/ready` 503을 "서비스가 죽었다"로만
   읽으면 원인(구 이미지 + 새 DB)을 놓친다.
3. `sa.func.make_interval(secs=)`는 SQL이 되기 전에 파이썬이 죽는다.
   in-memory 스위트는 이걸 못 잡는다.
4. SSE를 처음부터 다시 구독하면 이전 턴의 `output_ready`를 재사용해
   `GENERATION_IN_PROGRESS`가 난다. `Last-Event-ID` 또는 `turn.used`로 기다려야
   한다.
5. 기대 PASS Golden을 POC에 그대로 넣어도 writer가 뮤지컬을 안 말하면 FAIL이
   맞다. 스택 실패로 읽지 말 것.
6. 왕다경 1장 `meetingContext`는 정의에 소개/우연이 있어도 런타임은
   `FIRST_MEETING_CAFE`만 전제를 넣는다. 배포 판정 3번. 미수정.
7. `pg_content_clean`은 발행 콘텐츠를 지운다. 이 세션의 pg 계약 테스트 뒤에는
   pointer가 남아 있음을 확인했다. 그래도 스위트 통째로 돌린 뒤에는 재발행.

---

## 11. 하지 않은 것 / 다음

- 왕다경 `meetingContext`를 슬롯 1 전제로 일반화하지 않음
- TTS/media 실연동, ref 스킴 합의
- 안전 하네스
- 왕다경 Golden / live 스윕
- `554a643` 푸시 여부는 이 일지 작성 시점의 원격과 맞출 것
- generation-worker 동시성 초안(`docs/superpowers/*2026-08-14-generation-worker*`)은
  여전히 untracked

다음 작업자가 코드를 만지기 전에 읽을 것: 이 문서 → README 배포 판정 →
`docs/deployment/chat-svc-schema.md`(거절 다섯이 §2).
