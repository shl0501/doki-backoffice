# Fish Audio 공식 감정 태그 레퍼런스

> `fish-audio-tools`(8787 제품 서버)의 `server/docs/reference/fish-emotion-tags.md`에서 복사한 스냅샷이다(2026-08-19 갱신). 정본은 그쪽이다.

출처: [docs.fish.audio — Emotions](https://docs.fish.audio/developer-guide/core-features/emotions) (2026-08-07 확인).
이 문서가 이 저장소의 태그 어휘 기준이다. 실제 어휘는 DB `cue_vocabulary` 표에 있고
(행은 `server/database/reference-data/cue-vocabulary.sql`) 아래 공식 태그만 포함한다.
분류기·대본 생성·감정 루프가 모두 이 어휘를 쓰며, 밖으로는 `GET /voices`가 제공한다.

표가 이 문서를 따라가는 것이지 그 반대가 아니다. Fish 문서가 바뀌면 이 문서를 먼저
고치고, 그다음 reference SQL을 고친다.

## 1. 사용 규칙 (S2 / S2.1 계열)

- 표기: 각괄호 `[tag]`. 문장 앞에 배치할 때 가장 잘 동작함 (S1 레거시는 괄호 `(tag)`)
- 조합: 최대 3개 (예: `[sad][whispering] 대사...`)
- 원문 훼손 금지: 태그는 원문 앞에만 붙이고 대사 자체는 바꾸지 않음 (`formatAnnotatedLine` 규약)

## 2. 기본 감정 24

| 태그           | 뜻        | 태그            | 뜻          |
| -------------- | --------- | --------------- | ----------- |
| `[happy]`      | 기쁨      | `[empathetic]`  | 공감·다정   |
| `[sad]`        | 슬픔      | `[embarrassed]` | 당황·수줍음 |
| `[angry]`      | 화남      | `[disgusted]`   | 혐오        |
| `[excited]`    | 흥분·들뜸 | `[moved]`       | 감동        |
| `[calm]`       | 차분      | `[proud]`       | 자랑스러움  |
| `[nervous]`    | 긴장      | `[relaxed]`     | 느긋함      |
| `[confident]`  | 자신감    | `[grateful]`    | 감사        |
| `[surprised]`  | 놀람      | `[curious]`     | 호기심      |
| `[satisfied]`  | 만족      | `[sarcastic]`   | 비꼼        |
| `[delighted]`  | 큰 기쁨   | `[worried]`     | 걱정        |
| `[scared]`     | 두려움    | `[upset]`       | 속상함      |
| `[frustrated]` | 답답함    | `[depressed]`   | 침울        |

## 3. 고급 감정 25

`[disdainful]` 경멸 · `[unhappy]` 불행 · `[anxious]` 불안 · `[hysterical]` 발작적 · `[indifferent]` 무관심 · `[uncertain]` 확신없음 · `[doubtful]` 의심 · `[confused]` 혼란 · `[disappointed]` 실망 · `[regretful]` 후회 · `[guilty]` 죄책감 · `[ashamed]` 부끄러움 · `[jealous]` 질투 · `[envious]` 부러움 · `[hopeful]` 희망 · `[optimistic]` 낙관 · `[pessimistic]` 비관 · `[nostalgic]` 그리움·향수 · `[lonely]` 외로움 · `[bored]` 지루함 · `[contemptuous]` 멸시 · `[sympathetic]` 동정 · `[compassionate]` 연민·따뜻함 · `[determined]` 단호함 · `[resigned]` 체념

## 4. 톤 마커 6

`[in a hurry tone]` 다급한 톤 · `[shouting]` 외침 · `[screaming]` 비명 · `[whispering]` 속삭임 · `[soft tone]` 부드러운 톤 · `[emphasis]` 강조

## 5. 오디오 효과 11

`[laughing]` 웃음 · `[chuckling]` 킥킥 웃음 · `[sobbing]` 흐느낌 · `[crying loudly]` 큰 울음 · `[sighing]` 한숨 · `[groaning]` 신음·끙 · `[panting]` 헐떡임 · `[gasping]` 숨 삼킴 · `[yawning]` 하품 · `[snoring]` 코골이 · `[clear throat]` 헛기침

## 6. 특수 효과 5 (어휘 미포함, 필요 시 수동 사용)

`[audience laughing]` `[background laughter]` `[crowd laughing]` `[break]` (짧은 쉼) `[long-break]` (긴 쉼)

## 7. 대본 작성 가이드

수동으로 태그 대본을 쓸 때:

```text
[nostalgic][soft tone] 그때 우리가 걷던 길, 아직도 가끔 생각나.
[excited] 정말? 진짜 된 거야? [laughing] 믿을 수가 없어!
[sad][sighing] 알겠어... 네 말이 맞겠지.
```

- 한 줄 = 한 발화. 태그는 줄 앞에 1~3개
- 오디오 효과(`[laughing]` 등)는 문장 중간 삽입도 동작하지만, 감정 태그는 문장 앞이 안정적임
- 감정 전환은 태그를 바꾼 새 문장으로 표현(한 문장 안에서 여러 번 전환하지 않음)

## 8. 이 프로젝트의 감정 축 ↔ 권장 태그 매핑

| 감정 축 (1-ai 프로필) | primary        | 사다리 대안 (약→강)                                   |
| --------------------- | -------------- | ----------------------------------------------------- |
| 중립                  | `[calm]`       | 무태그 → `[relaxed]` → `[soft tone]`                  |
| 슬픔                  | `[sad]`        | `[lonely]` → `[regretful]` → `[sad][sighing]`         |
| 기쁨                  | `[happy]`      | `[delighted]` → `[excited]` → `[laughing]`            |
| 화남                  | `[angry]`      | `[frustrated]` → `[angry][shouting]`                  |
| 걱정/불안             | `[nervous]`    | `[worried]` → `[scared]` → `[anxious]`                |
| 애정/친밀             | `[empathetic]` | `[soft tone]` → `[empathetic][soft tone]` → `[moved]` |

## 9. 변경 이력 메모

2026-08-07 이전에는 비공식 cue 6종(`affectionate`, `relieved`, `playful`, `laughing happily`, `sighing softly`, `interested`)이 어휘에 있었다. 공식 문서 대조 후 전부 공식 태그로 대체했다. 과거 런의 `classification.json`에는 구 cue가 남아 있을 수 있으며, 재사용하려면 cue를 공식 태그로 바꿔야 한다. `EMOTION_ALLOWLIST`(분류기의 감정 분류 어휘)는 Fish 태그가 아니라 분류 체계이므로 별개로 유지한다.
