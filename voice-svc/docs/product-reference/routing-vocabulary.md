# 라우팅 어휘 — 감정 · 성우 · cue

> `fish-audio-tools`(8787 제품 서버)의 `server/docs/reference/routing-vocabulary.md`에서 복사한 스냅샷이다(2026-08-19 갱신). 정본은 그쪽이다.

[`fish-emotion-tags.md`](fish-emotion-tags.md)가 Fish 태그의 기준 문서라면, 이 문서는 라우팅
어휘의 기준 문서다.

이 저장소에는 감정을 가리키는 목록이 셋 있고 서로 다른 역할을 한다. 이 관계가 문서화되지
않았던 시기에 "세 목록이 서로 안 맞는다"는 오진이 반복해서 나왔다. 실제로는 안 맞는 것이
정상이다.

## 1. 세 목록은 독립이다

| 목록 | 개수 | 무엇을 정하는가 | 어디에 실리는가 | 정의처 |
|---|---:|---|---|---|
| `EMOTION_ALLOWLIST` | 23 | 이 줄이 무엇을 느끼는가 | `primary_emotion` | 코드 (`server/domain/voices/vocabulary.mjs`) |
| 프로필 (`labels` 등) | 7 | 누가 연기하는가 | `profile_id` | DB (`voice_actor_emotions`) |
| cue 어휘 | 66 | Fish에 무엇을 지시하는가 | `cues` → `annotated_text` | DB (`cue_vocabulary`) |

정의처가 셋 다 다른 것도 정상이다. 감정 어휘는 릴리스로만 바뀌고, 프로필은 배포마다
다르며, cue는 배포가 끌 수 있다(`enabled = false`, 서비스에 맞지 않는 태그를 빼는 용도).
cue 어휘가 코드 상수에서 표로 이관된 것이 2026-08-16이고, 소비자는 `GET /voices`만 본다.

```
대본 한 줄
   │
   ├─▶ primary_emotion   무엇을 느끼는가        enum = EMOTION_ALLOWLIST (23)
   ├─▶ profile_id        누가 연기하는가        enum = 프로필 id (7)
   └─▶ cues              어떻게 말하는가        enum = cue_vocabulary의 켜진 것 (현재 66)
                              │
                              ▼
                    formatAnnotatedLine
                    "[nervous][soft tone] 원문"
                              │
                              ▼
                    Fish 요청 = reference_id + annotated_text
```

Fish에 도달하는 것은 `profile_id`(성우)와 `cues`(태그) 둘뿐이다. `primary_emotion`은
소리에 영향을 주지 않는다.

## 2. 감정과 성우는 다대다다

일대일이 아니다. 성우는 감정의 분류 항목이 아니라 그 연기에 특화된 표현식이다.

`surprised`(놀람)가 대표 사례다. 놀람만 봐서는 긍정인지 부정인지 알 수 없다.

```
실측: surprised로 판정된 줄이 anxious 36회 · happy 19회로 갈렸다
      (당황한 놀람 ↔ 반가운 놀람)
```

분류기가 문맥에서 방향을 판별한 결과다. 이를 한 축에 강제로 묶으면 오히려 라우팅이
망가진다.

따라서 다음은 결함이 아니다.

- 어느 프로필도 `labels`에 담지 않은 감정이 있는 것(`curious`, `surprised`)
- 축 이름(`anxious`, `wistful`)이 `EMOTION_ALLOWLIST`에 없는 것. 축 이름은 버킷
  이름이고, 그 축이 담당하는 감정은 `labels`가 적는다(6절)
- 성우가 `labels` 밖 감정을 배정받는 것. 7축 완비 런 32줄 중 6줄(18.8%)이 그랬고,
  "회한 어린 대사를 애정 톤으로"처럼 정당한 편집 재량이다

> 이탈률을 잴 때는 런 시대를 확인해야 한다. 전체 880줄로 재면 35.6%가 나오지만, 55런 중
> 53런이 `wistful` 신설(`5429a8c`, 2026-08-08) 이전이라 `regretful`이 갈 곳이 없었던
> 탓이다. 7축이 완비된 런은 `20260808-011759`·`20260808-011934` 둘뿐이다.
> (런 데이터는 별도 `voice-svc/voice-lab/runs`에 있다.)

## 3. cue 어휘는 Fish 공식 목록과 동일하다

```
기본 24 + 고급 25 + 톤 마커 6 + 오디오 효과 11 = 66
cue_vocabulary (켜진 것)                        = 66
차집합 양방향 모두 (없음)
```

특수효과 5개(`[break]`, `[audience laughing]` 등)만 의도적으로 제외했다. 이 목록은
직접 수정하지 않는다. 기준은 [`fish-emotion-tags.md`](fish-emotion-tags.md)이고 Fish 문서가
바뀔 때만 따라간다.

## 4. `EMOTION_ALLOWLIST`는 공식 태그의 파생물이다

23개 중 19개는 Fish 공식 태그, 4개는 자체 어휘다.

| 자체 어휘 | Fish의 가까운 태그 |
|---|---|
| `neutral` | 없음 |
| `affectionate` | `empathetic` · `compassionate` |
| `playful` | 없음 |
| `relieved` | `relaxed` · `satisfied` |

두 목록이 다른 이유는 역할이 달라서다. cue 어휘는 Fish가 알아듣는 말이어야 하고,
`EMOTION_ALLOWLIST`는 사람이 라우팅을 논하는 말이면 된다. 겹치는 19개는 출발점이 같아서
생긴 결과일 뿐 일치시켜야 할 이유는 없다.

## 5. 프로필의 설명 필드 5종

전부 OpenAI 분류기에게 주는 프롬프트 재료다. 코드가 검사하는 것은 타입뿐이고 의미는
LLM이 읽는다.

| 필드 | 예 (`anxious`) | 슬롯 | 역할 |
|---|---|---|---|
| `labels` | `nervous` `scared` `confused` `embarrassed` | 통제 | 담당 `primary_emotion` (6절) |
| `default_cues` | `nervous` | 통제 | 기본 Fish 태그 |
| `voice_description` | "긴장, 걱정, 불안, 두려움, 당황한 연기에 강한…" | 자유 | 산문 설명 |
| `best_for` | 걱정 · 불안 · 긴장 · 두려움 · 당황 | 자유 | 잘 맞는 감정·상황·발화행위 |
| `avoid_for` | 자신만만한 선언 · 느긋한 잡담 | 자유 | 피할 것 |

`avoid_for`를 코드가 강제하지 않는 것은 결함이 아니다. 프롬프트 재료이지 제약이 아니다.

### 5.1 통제 슬롯과 자유 슬롯

기계적으로 완전히 갈린다.

| 필드 | 항목 | 한국어 | enum 소속 |
|---|---:|---:|---:|
| `labels` | 23 | 0 | 없음 — 자연어 (6절) |
| `default_cues` | 8 | 0 | cue 어휘 8 |
| `best_for` | 29 | 29 | 0 |
| `avoid_for` | 19 | 19 | 0 |

통제 슬롯은 영어 enum 값이라 집계할 수 있고, 자유 슬롯은 한국어 서술이라 사람과 LLM만
읽는다. `best_for`가 감정을 담을지 상황을 담을지는 정해져 있지 않다. `happy`는 전부
감정(기쁨·설렘·장난·흥분), `neutral`은 전부 상황(일상 대화·설명·차분한 독백), `angry`는
혼재(분노·짜증·대립·추궁)다. 자유 슬롯이므로 허용된다.

### 5.2 설명 필드는 화자가 아니라 축을 정의한다

1ai와 3ai는 `labels`·`best_for`·`avoid_for`·`default_cues`·`voice_description` 다섯 개가
전부 동일하다. 다른 것은 `reference_id`와 `display_name`뿐이다.

즉 이 필드들은 "1-ai의 걱정 목소리는 이렇다"가 아니라 "걱정 축이란 이런 것이다"를
적는다. 새 화자로 세트를 만들 때 다섯 개를 그대로 복사한다.

## 6. `labels`는 담당 감정을 적는 자연어 칸이다 (어휘 제한 없음)

`labels`는 이 성우가 담당하는 감정을 적는다. 조인 키가 아니라 설명이다. 옆의
`voice_description`·`best_for`·`avoid_for`와 같은 급으로 분류 프롬프트의 후보 설명에
그대로 실리며, 이 값을 대조하거나 매칭하는 코드는 없다.

어휘 제한은 2026-08-16에 제거했다. 그전에는 `validateVoiceProfiles`가
`labels ⊆ EMOTION_ALLOWLIST`를 강제했다. 제거 사유는 다음과 같다.

- 참조 무결성이 아니라 문장 취향 규칙이었음. 깨져도 데이터가 어긋나지 않고 프롬프트
  문장이 나빠질 뿐임
- 옆 네 칸은 자유인데 이 칸만 23단어로 묶는 것이 비일관적이었음
- 파일 경로에만 있고 API 등록 경로(현 `server/adapters/persistence/postgres/voice-actors.mjs`)에는
  애초에 없었던 반쪽 규칙이었음

> 규칙이 있던 시절의 사건: `neutral.labels`에 `daily`·`narration`이 들어 있었다(두 세트
> 동일). `neutral.best_for`가 이미 `일상 대화 · 설명`으로 같은 내용을 담고 있어 제거했고
> 정보 손실은 없었다. 지금 기준으로는 오류가 아니라 중복이다. 라우팅이 이상하면
> 프롬프트에 실리는 다섯 칸을 사람이 읽고 고친다.

`EMOTION_ALLOWLIST`에 남은 용도는 `primary_emotion`의 enum 하나다(7절).

## 7. `primary_emotion` 필드의 존치 사유

읽는 코드가 없다. 서버 안에 소비자가 없고, 스튜디오 클라이언트도 이 필드를 되돌려
보내지 않는다(`synthesize.lines[]`에는 `index·text·selected_profile_id·cues`만 담는다).
분리 전의 voice-lab·realtime-ui에서도 0건이었다.

그런데도 지워서는 안 된다. 이것이 라우팅 판정의 유일한 구조화된 기록이기 때문이다.
`reason`은 자유 서술이라 집계할 수 없지만 `primary_emotion`은 enum이라 집계된다. 이
문서의 2절 수치(`surprised` 36 대 19, 이탈률 18.8%)가 전부 런의 `manifest.json`(현재
별도 `voice-svc/voice-lab/runs` 소유)에 쌓인 이 필드를 교차집계해서 나왔다.

즉 "성우가 맡겠다고 선언한 감정과 분류기가 실제로 인지한 감정이 일치하는가"를 사후에
물을 수 있는 유일한 수단이다.

서버가 이 필드를 클라이언트가 덮지 못하게 막는 이유도 같다. 한때 전 런의
`primary_emotion`이 `neutral`로 덮인 적이 있는데, 성우와 cue는 온전해서 소리로는 알 수
없는 기록의 손실이었다. 스튜디오 세션에서는
`mergeClassification`(`server/domain/studio/takes.mjs`)이 그것을 막는다.

## 8. 요약: 고치기 전에 확인할 것

| 이렇게 보이면 | 실제로는 |
|---|---|
| 세 목록의 개수가 안 맞는다 | 역할이 다르다. 맞출 이유가 없음 |
| 축 이름이 감정 어휘에 없다 | 축 이름은 버킷 이름 |
| `best_for`가 프로필마다 성격이 다르다 | 자유 슬롯. 통제 슬롯은 `labels`·`default_cues` |
| 1ai와 3ai의 설명이 똑같다 | 설명은 화자가 아니라 축을 정의 |
| 어느 성우도 안 맡는 감정이 있다 | 다대다이므로 정상 |
| 성우가 `labels` 밖 감정을 받았다 | 문맥 판단. 이탈률은 런 시대를 보정해서 측정 |
| `primary_emotion`을 아무도 안 읽는다 | 감사 기록(7절) |
| `avoid_for`를 검사하지 않는다 | 프롬프트 재료 |
