# 세션 작업일지 — 문서 vs 관계형, reason 세 직무, 설명을 prompt_frame으로 (2026-08-19~20)

- 위치: 메인 체크아웃에서 분기 `codex/reason-semantics-frame` (worktree 아님. spawn_agent가 이 워크스페이스를 fork해서 in-place 브랜치로 갔다)
- 시작: untracked 논의 기록 `docs/superpowers/specs/2026-08-19-content-document-vs-relational-design.md`
- 종료: `ab8418b` (`fix(prompt): place frame reasonSemantics under [RELATIONSHIP_EVIDENCE]`)
- 베이스: `main e6b9862` (legacy 프롬프트 컴파일 경로 eval 이관 직후)
- 원격: 이 세션에서 푸시하지 않음. 통합 선택(머지/PR/유지)은 일지 작성 시점에 열려 있다
- 선행: 같은 날 끝난 프롬프트·코드 분리(`prompt_frame` kind, 번들 v2, `bump`). 이 일지는 **그 다음**에 멘토 쪽 “JSON이면 확장이 닫힌다 / reason은 DB 칸” 반론을 닫고, 복사만 끊은 기록이다

이 문서는 커밋 목록보다 **왜 그 순서로 갔는지**를 남긴다. 서빙이 이미 DB 문서인데도 “관계형으로 쪼개자”가 다시 나온 이유, reason을 한 테이블에 안 넣은 이유, 설명을 프레임에 옮긴 뒤 토픽 섹션 뒤로 붙었던 실수 — 전부 diff가 말해주지 않는다.

---

## 0. 이 세션의 궤적

```
멘토 반론: JSON kind만으로는 확장 불가, DB 라벨링·와이어링, assessor/규칙은 DB
  → 현행이 이미 git JSON → publish → content_definitions(TEXT) → pin 임을 확인
        ↓
저장은 통째로, 모델에는 지금 조각만
  → 호감→사랑은 공용 칸 JOIN이 아니라 그 사람 문서의 슬라이스
  → 제품은 챕터 안에서 단계 고정
        ↓
reason은 세 직무·한 ID (발생 장부 / 표 코드 / 설명 콘텐츠)
  → 목록 추가는 코드, 설명은 prompt_frame (이미 DB 문서)
  → SQL 서빙 UPDATE·어드민은 지금 아님. 다음은 폼→publish
        ↓
스펙을 논의 기록 → 결정 스펙으로 고치고 구현 계획 작성
  → SDD: Task 1~5 + 최종 리뷰
        ↓
설명을 계약 맨 뒤에 붙임 → [TOPIC_EVIDENCE] 뒤로 밀림
  → [RELATIONSHIP_EVIDENCE] 헤더 바로 아래에 끼우도록 수정
  → gate_serving 1010 passed / 163 skipped
```

전환점은 세 개다. 하나는 **“DB에 없다”가 오해**였다는 점(프롬프트도 규칙 발생도 이미 DB). 다른 하나는 **reason을 한 곳에 몰지 않고 직무를 가른 것**. 마지막은 **복사 제거가 위치까지 같아야 제품 동작이 같다**는 최종 리뷰 지적이다.

---

## 1. 문서 vs 관계형 — 서빙 본문 3NF 기각을 다시 잠그다

### 문제

출발 질문: JSON을 `kind`로만 라벨링하면 확장이 닫히지 않나. 전부 DB에 라벨을 붙이고 런타임에 와이어링해 재조립하는 게 맞지 않나. assessor 프롬프트와 호감 규칙은 DB에 있어야 추가·수정이 유리하지 않나.

강한 해석은 페르소나·챕터 **본문까지 칸으로 분해**하는 것이었다.

### 해결

현행을 코드로 대조했다. 이미 두 스키마 Postgres다. 저작 문서는 `(kind, revision, content TEXT)`, 런타임 4축·evidence·reason 발생은 장부, 매 턴 컴파일러가 pin된 문서와 이번 상태를 조립한다. assessor 프롬프트도 `split_prompt_bundle`·`prompt_frame`으로 이미 DB에 있다.

잠근 결정(스펙 D1~D11):

- 서빙 본문은 불변 문서. JOIN으로 프롬프트를 만들지 않는다
- 동적 값은 장부 + 컴파일러 슬롯. 제자리 `UPDATE` 금지
- 재사용은 안정적 ID(`SHARED_INTEREST`, 루프 id). 공용 문장 행이 아니다
- 원본은 통째로 저장, 모델 API에는 지금 단계 조각만
- 관계 단계는 챕터 안에서 고정
- 어드민이 생겨도 chat-svc는 초안을 소유하지 않는다. 유일한 서빙 쓰기는 `publish`

### 왜 이렇게

칸 CMS가 편해 보이는 통증(한 줄 수정, SQL 조회, 세션 중 섹션 교체)은 세 층이 섞여 생긴다. 저작 문서를 쪼개면 pin·digest·세대 변경과 싸운다. 공용 “사랑 섹션” 칸을 끼우면 캐릭터 문장이 같아진다. 미리 다 적어 프롬프트에 넣으면 모델이 미래 단계를 꺼낸다. 그 세 가지를 한 테이블로 풀 수 없다.

---

## 2. reason 세 직무

### 문제

“reason을 DB에 세 곳으로 나누면 복사가 아닌가. 한 테이블이 맞지 않나.”

실제 계약 본문에는 세 종류가 한 덩어리로 붙어 있었다.

1. 기계적 목록 `- 이유와 최대 크기: SHARED_INTEREST(UP, …)` — 규칙표와 바이트가 같고, 같은 턴 `REASON_AXIS_MATRIX`가 한 번 더 그린다
2. 공유 산문 10불릿 — v3 번들 12개에 글자까지 동일. 프레임에는 없었다
3. 챕터 로컬 — 장면 운영 질문, 술 강권, topic 유무

### 해결

같은 글을 세 복사하는 게 아니라 **일이 세 가지**다. 연결은 코드 문자열 하나.

| 직무 | 정본 | 바꾸려면 |
|---|---|---|
| 발생 (이 턴에 코드가 나왔다) | runtime 장부 | 기록이므로 편집 대상 아님 |
| 표 (축·극성·최대 크기) | 코드 `RelationshipRuleSet` | 코드 배포 + 새 규칙표 버전 |
| 설명 (LLM이 코드를 어떻게 쓰나) | `prompt_frame.assessment.reasonSemantics` | 새 frame revision + `bump` |

점수 물리(novelty, 캡, 2/5/9)는 코드에 남긴다. 장면 로컬은 번들 계약에 남긴다. 새 사유 코드를 콘텐츠만으로 더하지 않는다 — 게임이 바뀌므로 Golden과 같이 간다.

### 왜 이렇게

자주 바뀌는 것은 목록이 아니라 설명이다. 8→13 승격은 한 번의 설계 작업이었다. 설명만 프레임에 모으면 운영은 파일 하나이고, 표를 kind로 올리면 이름만 또 적게 된다.

---

## 3. 어드민은 다음, 지금은 복사만

### 문제

프롬프트는 계속 바뀐다. 비개발자 CMS가 더 쉽지 않나. 페르소나/챕터 추가·수정이 진짜 배포 아닌가. 배포 배선에 로깅·admin이 빠져 있다.

### 해결

순서: **지금 복사 제거 → 다음 저작 admin**. Admin은 서빙 칸이 아니라 publish 앞 폼이다. `publish`가 이미 `content_definitions`·pointer·`content_releases`(사진, `published_by`)를 쓴다. 빠진 것은 그 경로를 누르는 화면이지 DB 부재가 아니다.

같은 모양의 캐릭터·챕터 추가/수정은 파이썬 없이 된다. 배선(quest가 가리키는 revision)은 `bump`가 따라간다. 모양 자체(새 칸, 새 reason 코드, 새 챕터 기계)를 바꾸면 코드를 연다.

---

## 4. 구현 — 설명을 프레임에 모으고 제자리에 끼우다

### 문제

공유 10불릿이 챕터 계약마다 복사돼 있다. compact 목록 줄은 행렬과 중복이다. publish는 `rule.code not in contract`라서 목록 줄만 빼면 첫 만남이 거절된다.

### 해결

브랜치 `codex/reason-semantics-frame`, 계획 `docs/superpowers/plans/2026-08-19-reason-semantics-frame.md`. SDD 5태스크 + 최종 리뷰 1회 수정.

1. 프레임 파서가 선택 필드 `reasonSemantics`를 읽는다. v1 파일 바이트 불변. 없으면 `""`
2. 컴파일러가 비어 있지 않으면 계약에 끼운다. 빈 프레임은 예전 문자열과 바이트 동일
3. loader 부분문자열 검사 삭제. 서빙 불변식은 **컴파일된 USER 메시지** 행렬에 코드가 있는지로 이동 (헬퍼를 직접 호출하면 항등식이라 리뷰에서 고침)
4. `split-frame-r5-v2` + pointer-현행 6번들 재발급(`bump --bundle`). 역사 번들은 그대로
5. served-wire 스냅샷 재생성, 가이드·CLAUDE.md 동기화

최종 리뷰 Critical: 설명을 계약 **맨 뒤**에 붙이면 `[TOPIC_EVIDENCE]` 다음으로 밀리고, 로컬 관계 불릿이 없는 두 번들(한서윤 첫 만남, 왕 밤가게)은 `[RELATIONSHIP_EVIDENCE]`가 빈다. 수정은 `_inline_reason_semantics`가 첫 `[RELATIONSHIP_EVIDENCE]\n` 바로 뒤에 넣는다. 헤더가 없으면 에러. 스냅샷 재동결. 위치 테스트가 예전 join을 되돌리면 6챕터 전부 실패함을 확인했다.

### 왜 이렇게

`split-frame-r5-v1`을 제자리 수정하면 이미 발행된 revision 불변식을 깬다. 그래서 v2를 추가했다. compact 줄이 나르던 축·크기 정보는 행렬 13행과 일치함을 리뷰가 대조했다. 공유 10문장을 통째로 헤더 아래에 넣으면 일부 챕터에서 flag/회복 문장이 장면 로컬보다 앞으로 온다. 빈 헤더+토픽 혼입보다는 그 순서 변화가 낫다고 판단했다.

### 수치

| 축 | 값 |
|---|---|
| 서빙 게이트 | **1010 passed, 163 skipped**, ruff clean |
| 베이스 `e6b9862` 대비 파일 | 31 files, +1841 / −80 |
| 커밋 | 9개 (스펙·계획 1 + 구현 8) |
| 새 프레임 | `data/prompt_frames/split-frame-r5-v2.json` |
| 새 서빙 번들 | 6개 (`*-r5-v6` / `*-r5-v5` / wang `*-r4`) |
| 스냅샷 | 6챕터 × assessment 해시만 이동. dialogue/final/repair/userFinalMessage 불변 |

---

## 5. 커밋 트레일

```text
6966a4c docs(content): lock document-vs-relational decisions and reasonSemantics plan
49f4f72 feat(prompt): allow optional reasonSemantics on prompt_frame assessment
ea1b23e feat(prompt): insert prompt_frame reasonSemantics into assessor compile
738ac77 test(prompt): pin empty reasonSemantics branch with a synthetic frame
cd30244 fix(content): stop requiring reason codes to appear in bundle contract text
c72a9b1 test(prompt): assert reason codes on the compiled assessor USER turn
e002b10 content: move shared assessor reason prose onto prompt_frame v2
56e8a7f docs(prompt): freeze assessor wire after reasonSemantics frame move
ab8418b fix(prompt): place frame reasonSemantics under [RELATIONSHIP_EVIDENCE]
```

Task 1 구현만 gpt-5.5. Task 2 이후는 `anthropic/claude-opus-5` (처음에 spawn 목록에 없다가 나중에 생김. 한동안 401 OAuth revoked).

---

## 6. 검증

| 검사 | 결과 |
|---|---|
| `scripts/gate_serving.sh` | 1010 passed, 163 skipped, ruff clean |
| served-wire 스냅샷 | 6 assessment 해시 갱신 후 green. 다른 역할 해시 불변 |
| 위치 회귀 | 예전 append join으로 되돌리면 6챕터 위치 테스트 전부 FAIL |
| pg / live / publish | 이 세션에서 실 DB publish 안 함. 스키마 마이그레이션 없음 (새 kind 없음) |

---

## 7. 함정 (이 세션에서 확인)

1. “assessor가 DB에 없다”는 오해다. 없는 것은 제자리 `UPDATE` 화면이다.
2. 계약 본문의 사유 목록은 한 덩어리가 아니다. compact 줄 / 공유 산문 / 챕터 로컬을 같이 지우면 장면 규칙이 사라진다.
3. `rule.code not in contract`는 compact 줄에 의존한다. 줄만 빼면 첫 만남 publish가 거절된다.
4. 행렬 헬퍼를 테스트가 직접 호출하면 항등식이다. 컴파일된 USER 메시지를 봐야 한다.
5. 설명을 계약 뒤에 붙이면 섹션 헤더가 거짓말이 된다. 빈 `[RELATIONSHIP_EVIDENCE]`는 손으로 안 쓰는 모양이다.
6. 이미 발행된 frame revision은 칸을 추가해도 제자리 수정 불가. 선택 필드로 v1을 살려 두고 v2를 추가한다.
7. `reasonSemantics` 끝 개행 + `\n\n` join이면 빈 줄이 세 개 생긴다. v2는 끝 개행 없이 저작.
8. spawn_agent 모델 목록은 세션 중에 바뀐다. `opus-5` 별칭은 거절, 정본은 `anthropic/claude-opus-5`.
9. eval CLI `R5_*_ASSESSOR_PROMPT_VERSION_V2`는 서빙 `*-r5-v3`와 어긋난다. 컴파일은 번들에서 읽고 라벨만 낡다. 이번엔 안 고침.
10. 한서윤/왕다경 첫 만남이 같은 assessor `promptVersion`을 쓰지만 계약 로컬 줄이 다르다. 원래부터 있던 “한 이름 = 한 wire” 예외. 이번 재발급이 물려받았다.

---

## 8. 하지 않은 것 / 다음

- 머지/PR/푸시 — 통합 선택 대기
- 저작 admin, 발행 감사 UI
- `relationship_rule_set` content kind
- 본문 3NF, 서빙 행 `UPDATE`
- 챕터 중 호감→사랑 핫스왑
- eval CLI assessor 라벨을 `r5-v3`에 맞추기 (다음 eval 사이클 전에)
- CLAUDE.md 게이트 카운트 995→1010, 가이드 `bump` 예시가 아직 `r5-v5`를 가리킴 (문서 nit)
- pg publish 리허설 (새 kind 없어서 필수는 아님. 콘텐츠 revision은 배포 시 `publish` 필요)

다음 작업자가 코드를 만지기 전에 읽을 것: 이 문서 →
`docs/superpowers/specs/2026-08-19-content-document-vs-relational-design.md` →
`docs/content/prompt-authoring-guide.md` §1 세 층.
