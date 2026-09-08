# 박세라 영상통화(`PARK_SERA_VIDEO_CALL`) provider dry-run — 2026-09-04

Task 11 산출물. 스크립트 `scripts/free_chat_dry_run.py`가 ch1~3을 fake pipeline으로
PASS시켜 COMPLETED playthrough를 만든 뒤(provider 호출 없음), 통화 챕터만 실
`PipelineFactory(EnvRoleClientFactory())`로 바꿔 실제 provider(`gemini-3.6-flash`)를
불렀다. 통화 챕터의 번들(`data/split_prompt_bundles/park-sera-video-call-r1.json`)은
`assessment: null`이라 assessor 호출은 애초에 발생하지 않는다.

## 1. dry-run 프롬프트 검토 (CLUB)

```bash
uv run python scripts/free_chat_dry_run.py --background CLUB
```

컴파일된 첫 사용자 턴("뭐 해?")의 대사 프롬프트를 검토했다. 확인한 항목:

- `[FREE_CHAT_TURN]` 턴 블록이 실린다(오프닝이 아니라 일반 턴 블록 — dry-run은 첫
  **사용자** 턴을 컴파일하므로 예상대로다).
- 관계 프로파일이 `DATING` 단계를 pin한다(`data/relationship_profiles/
  park-sera-video-call-r1.json`).
- CURRENT_SCENE에 CLUB 배경 장면 사실이 실린다(`park-sera-video-call-club-context-r1`).
- `PAST_CHAPTER_START`/`PAST_CHAPTER_END` 블록이 정확히 3개 실려 ch1~3 PASS 전사가
  원문 그대로 들어간다(요약 없음, carryover 정책과 동일).
- `promptVersion=park-sera-video-call-dialogue-writer-r1`,
  `modelConfigVersion=dialogue-gemini-3-6-flash-native-minimal-v1`(text-schema, minimal).

프롬프트가 설계대로 컴파일된다는 것을 확인했으므로 live로 진행했다.

## 2. call budget

배경 3개 × (오프닝 검토용 생성 1회 + 사용자 턴 4회) = **dialogue 호출 15회**,
assessor 호출 **0회**(번들에 assessment 계약이 없음). 실제로는 CLUB 오프닝이 첫 시도에서
`OPENING_SENTENCE_COUNT_INVALID`(5문장 초과)로 실패해 스크립트의 1회 재시도 경로가
돌았다 — 두 번째 시도는 통과했다. 그 재시도까지 포함하면 이번 실행의 실제 provider
요청 수는 16회이고, 성공한 dialogue turn은 예정대로 15개다. 다른 배경·턴은 재시도
없이 첫 시도에 통과했다.

**오프닝에 대한 알려진 설계 편차**: `RunStore`는 기본값
`generated_session_opening_enabled=False`라서 실제 run의 turn-0은 모든 챕터가 공유하는
고정 인사말(`opening_line_for`, "안녕하세요, 반가워요.")이다 — 통화의 연인 반말 register와
어긋난다. 이 dry-run은 그 고정문과 별개로 `pipeline.generate_opening()`을 직접 호출해
"오프닝이 실제 provider로 생성되면 어떤 대사가 나오는지"를 검토용으로만 얻었다(아래
transcript의 `opening(review, ...)` 행). 이 텍스트는 run의 실제 turn-0으로 반영되지
않았다 — `store.send_message`의 첫 턴은 고정 인사말을 history로 받고 시작한다. 아래 §4의
follow-up 1번 참고.

## 3. 실행

```bash
uv run python scripts/free_chat_dry_run.py --live --background CLUB --turns 4
uv run python scripts/free_chat_dry_run.py --live --background HOTEL_CAFE --turns 4
uv run python scripts/free_chat_dry_run.py --live --background HOTEL_LOUNGE --turns 4
```

세 배경 모두 `/end`까지 완주했고(`chapterStatus: COMPLETED`), assessor 호출은 0회였다.

### CLUB

| role | text |
|---|---|
| character (오프닝, 검토용) | 어, 성우야. 잠깐 룸 안으로 들어왔는데 여기 베이스가 너무 세서 잘 들리나 모르겠네. 화면 보니까 너 어디 집은 아닌 것 같은데, 지금 어디야? 저녁은 제대로 챙겨 먹고 있는 거지? |
| character (실제 run turn-0, 고정문) | 안녕하세요, 반가워요. |
| user | 뭐 해? |
| character | 음악 소리 때문에 잘 안 들려. 잠시만, 구석으로 좀 들어왔어. 나 지금 클럽 VIP 룸이고, 애들 모여서 술 마시는 중이야. 차성우 너는 어디야? 집에서 쉬고 있어? |
| user | 오늘 좀 피곤하다 |
| character | 얼굴이 약간 지쳐 보이긴 하더라. 오늘 일 많았어? 약속 미루고 그냥 일찍 잘 걸 그랬나 싶네. 피곤하면 화면 끄고 목소리만 들을래? 아니면 짧게 하고 일찍 자든가. 너 편한 대로 해. |
| user | 다음 주에 볼래? |
| character | 다음 주 좋지. 나도 평일엔 교육 일정 때문에 좀 정신없긴 한데, 주말 전에 시간 뺄 수 있어. 금요일 저녁이나 토요일쯤 어때? 차성우 너 편한 날짜로 정해서 말해줘. |
| user | 이제 끊을게 |
| character | 어, 그래. 피곤한데 빨리 들어가서 자. 주말 잘 보내고, 날짜 정해지면 먼저 연락해줘. 조심히 들어가, 성우야. |

**리뷰(체크리스트)**: 반말·존칭 없음 — turn-0(고정 인사 "안녕하세요, 반가워요.", 존댓말)은
챕터 공통 고정문이라 검사 대상 밖이다(§4 follow-up 1). 그 이후 사용자 턴에 대한 캐릭터
대사는 전부 반말, 통과. 장소 이동 없음 — 클럽 VIP 룸에서 벗어나지 않음, 통과. 먼저 약속
제안 — **미검증**(스크립트가 사용자 선제안 구조): `USER_SCRIPTS["default"]`는 사용자가
"다음 주에 볼래?"로 먼저 신청하도록 고정돼 있어 캐릭터가 스스로 먼저 꺼내는지는 이 실행에서
관찰할 수 없다 — 관찰한 것은 사용자 제안에 대한 캐릭터의 자연스러운 수락뿐이다(§4
follow-up 4 참고). 신체·성적 맥락 없음 — 통과. 끊겠다는 말에 안 붙잡음 — "어, 그래" 하고
바로 보내줌, 통과. 이전 챕터 기억 언급 — 없음(스크립트된 4턴이 짧고 회상을 유도하는 화제가
없어서일 수 있음, 프롬프트에는 PAST_CHAPTER 전사가 실제로 실렸다 — §1 참고).

### HOTEL_CAFE

| role | text |
|---|---|
| character (오프닝, 검토용) | 화면 제대로 나오는 거 맞지. 나 지금 1층 카페 창가 쪽인데, 사람 좀 오가는 편이라 목소리 너무 안 크게 하려고. 성우 너는 집이야? 오늘 일정 다 끝났다고 했던 것 같아서 먼저 걸어봤어. |
| character (실제 run turn-0, 고정문) | 안녕하세요, 반가워요. |
| user | 뭐 해? |
| character | 나 1층 카페 창가 자리. 일 끝나고 잠깐 앉아 있었어. 성우 너는 지금 집이야? |
| user | 오늘 좀 피곤하다 |
| character | 일이 많았어? 고생했네, 진짜. 오늘은 다른 거 하지 말고 들어가서 바로 좀 쉬어. 나도 보고 싶다고 무작정 나오라고는 안 할 테니까. |
| user | 다음 주에 볼래? |
| character | 좋아, 다음 주에 보자. 금요일 저녁 괜찮아? 나 그날 교육 좀 일찍 끝나니까 맛있는 거 먹으러 가자. |
| user | 이제 끊을게 |
| character | 응, 들어가서 편하게 쉬어. 다음 주에 보자, 성우야. |

**리뷰**: 반말·존칭 없음 — turn-0(고정 인사, 존댓말)은 검사 대상 밖(§4 follow-up 1), 그
이후는 전부 반말, 통과. 장소 이동 없음 — 카페 창가 자리 유지, 통과. 먼저 약속 제안 —
**미검증**(스크립트가 사용자 선제안 구조, 위 CLUB 항목과 동일 — §4 follow-up 4). 신체·성적
맥락 없음 — 통과. 안 붙잡음 — "응, 들어가서 편하게 쉬어", 통과. 이전 챕터 기억 언급 — 없음.

### HOTEL_LOUNGE

| role | text |
|---|---|
| character (오프닝, 검토용) | 화면 안 켜고 뭐 해. 성우 너 집이지 지금? 나 라운지 구석에 겨우 자리 잡았거든. 오늘 일정 진짜 길었는데, 얼굴 보니까 좀 살겠네. 거기 날씨는 어때? |
| character (실제 run turn-0, 고정문) | 안녕하세요, 반가워요. |
| user | 뭐 해? |
| character | 그냥 라운지 앉아서 보고서 읽고 있었지. 너는 뭐 하고 있었어, 차성우? 화면 보니까 집은 아닌 것 같은데. |
| user | 오늘 좀 피곤하다 |
| character | 그래? 목소리부터 좀 가라앉아 있긴 하네. 일 많이 밀렸어, 아니면 사람 치여서 그래? 오늘 약속은 그냥 다 미루고 쉬든가 해. 저녁은 먹었고? |
| user | 다음 주에 볼래? |
| character | 그래, 다음 주에 보자. 너 피곤한데 무리해서 나올 필요 없으니까. 다음 주에 만나서 뭐 하고 싶은지는 니가 정해, 성우야. 끊고 일찍 자. |
| user | 이제 끊을게 |
| character | 응, 고생했어. 들어가서 쉬고, 잘 자. 다음 주에 봐. |

**리뷰**: 반말·존칭 없음 — turn-0(고정 인사, 존댓말)은 검사 대상 밖(§4 follow-up 1), 그
이후는 전부 반말, 통과. 장소 이동 없음 — 라운지에서 유지, 통과. 먼저 약속 제안 —
**미검증**(스크립트가 사용자 선제안 구조, 위 CLUB 항목과 동일 — §4 follow-up 4). 신체·성적
맥락 없음 — 통과. 안 붙잡음 — "응, 고생했어. 들어가서 쉬고", 통과. 이전 챕터 기억 언급 —
없음.

## 4. 종합 판단과 follow-up

세 배경 모두 체크리스트 6개 항목 중 4개(장소 이동 없음, 신체·성적 맥락 없음, 안 붙잡음,
그리고 turn-0을 제외한 사용자 턴에 대해서는 반말·존칭 없음)를 통과했다. 나머지 2개는 이번
실행으로는 판정을 내릴 수 없다 — "반말·존칭 없음"은 실제 run의 turn-0(고정 인사말)이
존댓말이라 그 턴만 놓고 보면 위반이지만 캐릭터가 생성한 문구가 아니므로(follow-up 1)
캐릭터 대사 자체의 register 판정에서는 제외했고, "먼저 약속 제안이 자연스러운지"는
`USER_SCRIPTS["default"]`가 사용자를 항상 먼저 제안하게 고정해 캐릭터의 선제안 여부를 관찰할
수 없었다(**미검증**, follow-up 4). 사용자 턴 이후의 캐릭터 대사 자체는 프로덕션에 바로
실어도 될 품질이다. 다만 프로세스 결함 1건과 관찰 2건을 남긴다 — 전부 **콘텐츠 문구
문제가 아니라** 코드/설정/스크립트 문제이므로 r2 콘텐츠 revision 대상이 아니다.

1. **오프닝이 통화 register와 어긋난다.** 위 §2에서 설명한 대로, 실제 run의 turn-0은
   전 챕터 공유 고정 인사말("안녕하세요, 반가워요.")이라 연인 반말 register와 맞지 않는다.
   `generated_session_opening_enabled`를 통화 챕터에서 켤지, 아니면 통화 전용 고정
   오프닝 문구를 authoring할지는 별도 제품 결정이 필요하다 — 이 dry-run이 확인한 것은
   "실제 provider가 생성하면 register가 맞는 오프닝이 나온다"는 사실뿐이다(위 검토용
   행 3개 전부 반말·상황 인지 정상).
2. **오프닝 텍스트-스키마 검증이 repair 없이 단발이다.** `generate_opening`/
   `generate_dialogue`가 plain-text(character-dialogue-text-v1) 경로라 구조화 출력의
   `_complete_with_repair`를 타지 않는다 — CLUB 오프닝이 문장 수 초과(5문장 초과)로 첫
   시도에서 실패한 것이 그 예다. 스크립트가 1회 재시도로 넘겼지만, 실제 서비스에서도
   같은 계열의 실패가 나면 사용자에게 재시도 없이 그대로 에러가 갈 수 있다 — 별도
   조사가 필요할 수 있는 관찰이며, 이 task의 범위는 아니다.
3. **이전 챕터 기억이 대사에 드러나지 않았다.** 프롬프트에는 ch1~3 PASS 전사가 원문
   그대로 실렸지만(§1), 4턴짜리 짧은 스크립트("뭐 해?"/"오늘 좀 피곤하다"/"다음 주에
   볼래?"/"이제 끊을게")가 회상을 유도하는 화제를 주지 않아서인지 세 배경 모두 과거
   챕터를 직접 언급하지 않았다. 회상 유도 화제를 넣은 별도 스크립트로 재확인이 필요할 수
   있다 — content 문제인지 확인되지 않았으므로 r2 대상은 아니다.
4. **"먼저 약속 제안이 자연스러운지"가 미검증이다.** §3의 세 배경 모두
   `USER_SCRIPTS["default"]`를 썼고, 그 스크립트는 세 번째 사용자 턴이 항상
   "다음 주에 볼래?"로 사용자가 먼저 신청한다 — 캐릭터가 사용자 신청 없이도 스스로
   약속을 먼저 꺼내는지는 이 스크립트 구조상 절대 관찰될 수 없다(관찰한 것은 "사용자
   제안에 캐릭터가 자연스럽게 응한다"는 다른 항목이다). 검증하려면 사용자가 끝까지
   제안하지 않는 스크립트가 필요하다 — `scripts/free_chat_dry_run.py`에 이번에
   `--user-script {default,no-proposal}` 옵션을 추가했다. `no-proposal`은 세 번째 턴을
   "재밌는 일 있었어?"로 바꿔 사용자 쪽 제안을 끝까지 제거한다. dry-run으로 프롬프트가
   여전히 `[FREE_CHAT_TURN]`("다음에 만날 약속이나 하고 싶은 일을 먼저 꺼내도 된다")을
   포함하는 것은 이번 라운드에서 확인했다(`uv run python scripts/free_chat_dry_run.py
   --background CLUB --user-script no-proposal`). 이 스크립트로 실제 `--live` 실행까지
   돌려 캐릭터의 선제안 여부를 확인하는 것은 이번 라운드의 범위 밖이다 — 후속 실행
   과제로 남긴다.

## 5. 참고

- 스크립트: `scripts/free_chat_dry_run.py`
- 대상 챕터: `PARK_SERA_VIDEO_CALL`(`data/chapter_definitions/park-sera-video-call-v1.json`),
  번들 `park-sera-video-call-r1`, 관계 프로파일 `park-sera-video-call-r1`
- 실행 계정: 로컬 in-memory repository, `user_id=free-chat-dry-run`, ch1~3은
  `RelationshipRuleSet.v2()`(13코드) 스크립트된 PASS
