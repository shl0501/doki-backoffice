# 분류 태깅 표본 — 줄별 성우·cue 실측

> ⚠ **이 파일은 문서가 아니라 데이터셋이다.** `voice-lab/tools/probe-axis-separability.mjs`가
> 아래 표를 파싱해 읽는다 — 형식을 바꾸면 도구가 깨진다.

[분류 지연 실측 기록](../../docs/classification/latency-bench.md)의 실험 9·10에서 **실제로 어떤 태그가
붙었는지** 사람이 검토하기 위한 표본이다. 수치 요약은 그 문서에, 원문과 태그는 여기에.

- 모델 `gemini-3.5-flash-lite`, 각 10회 반복의 **최빈 선택**과 그 점유율.
- 세 전략: `full`(대본 전체 한 번에 — **현행 서버 방식**) · `accum-last`(앞줄은 문맥으로
  주고 그 줄만 태깅) · `isolated`(그 줄만).
- ⚠ 표시 = 세 전략의 성우 또는 cue가 갈린 줄. **여기가 사람 귀로 확인할 자리다**.
- 재생성: `node voice-lab/tools/classify-context-bench.mjs --repeat=10 --script-file=… --dump=voice-lab/data/classification/tagging-samples.md`

## 읽을 때 짚을 것 (2026-08-12 표본 기준)

1. **성우 점유율과 cue 점유율은 따로 논다.** 대본 A 줄7은 성우 `angry`가 10회 100%로
   확고한데 cue는 최빈이 30%뿐이다 — 어느 감정인지는 확신하면서 어떻게 연기할지는
   매번 다르게 고른다. 소리의 흔들림은 성우가 아니라 cue에서 온다.
2. **성우 어휘의 한계가 보인다.** 대본 A 줄14("무서웠지만 도망치고 싶지는 않아")는
   full이 `angry` + `[confident][determined]`로 간다. 7축에 '결의'가 없어 가장 가까운
   강한 축으로 밀린 것 — 분류기 오류가 아니라 세트 설계의 결과다.
3. **문맥이 없으면 `[empathetic][soft tone]`으로 수렴한다.** isolated 열에서 이 조합이
   반복해 나타난다(A 줄5·11·15·16, C 줄10·14). 무난하지만 밋밋한 연기 지시다.
4. **full이 항상 옳다는 뜻은 아니다.** 이 표의 기준선일 뿐이다. ⚠ 줄에서 어느 열이
   더 나은 소리인지는 Studio에서 만들어 들어봐야 정해진다.

### emotion-coverage-script.txt — gemini-3.5-flash-lite, 10회 최빈

셀 = 성우 점유율 / `[cue]` 점유율. ⚠ = 세 전략이 완전히 같지는 않은 줄.

| #    | 원문                                                       | full (현행)                                       | accum-last (과거만)                                | isolated (단독)                                     |
| ---- | ---------------------------------------------------------- | ------------------------------------------------- | -------------------------------------------------- | --------------------------------------------------- |
| 1    | 오늘은 특별한 일 없이 평소처럼 조용한 하루였어.            | neutral 100%<br>`[calm]` 100%                     | neutral 100%<br>`[calm]` 100%                      | neutral 100%<br>`[calm]` 100%                       |
| 2 ⚠  | 정말 우리가 해낸 거야? 아직도 믿기지 않아!                 | happy 100%<br>`[excited][happy]` 100%             | happy 100%<br>`[excited][surprised]` 80%           | happy 100%<br>`[excited][happy]` 70%                |
| 3 ⚠  | 오빠, 그것도 못 찾았어? 사실 내가 뒤에 숨겨뒀지.           | happy 100%<br>`[chuckling][happy]` 100%           | happy 100%<br>`[delighted][happy]` 40%             | happy 100%<br>`[chuckling][happy]` 70%              |
| 4 ⚠  | 네가 와줘서 정말 고마워. 오늘은 오래 기억하고 싶어.        | affectionate 100%<br>`[empathetic][grateful]` 60% | affectionate 100%<br>`[grateful][soft tone]` 90%   | affectionate 100%<br>`[grateful][soft tone]` 80%    |
| 5 ⚠  | 괜찮다고 말했지만, 사실은 계속 네가 보고 싶었어.           | sad 60%<br>`[sad][soft tone]` 50%                 | affectionate 60%<br>`[empathetic][soft tone]` 60%  | affectionate 80%<br>`[empathetic][soft tone]` 80%   |
| 6    | 내가 조금만 더 솔직했으면 이렇게 되지는 않았을 텐데.       | wistful 90%<br>`[regretful][sighing]` 90%         | wistful 100%<br>`[regretful][sighing]` 70%         | wistful 100%<br>`[regretful][sighing]` 80%          |
| 7    | 왜 아무 말도 안 했어? 나는 계속 기다리고 있었잖아!         | angry 100%<br>`[angry][emphasis]` 30%             | angry 100%<br>`[angry][emphasis]` 100%             | angry 100%<br>`[angry][emphasis]` 100%              |
| 8    | 잠깐만, 방금 밖에서 무슨 소리 들리지 않았어?               | anxious 100%<br>`[curious][nervous]` 100%         | anxious 100%<br>`[curious][nervous]` 100%          | anxious 100%<br>`[curious][nervous]` 100%           |
| 9 ⚠  | 뭐라고? 네가 정말 여기까지 직접 왔다고?                    | happy 70%<br>`[excited][surprised]` 80%           | anxious 100%<br>`[emphasis][surprised]` 80%        | anxious 100%<br>`[emphasis][surprised]` 90%         |
| 10   | 아니, 그런 뜻으로 말한 건 아닌데… 조금 부끄럽잖아.         | anxious 100%<br>`[embarrassed][soft tone]` 100%   | anxious 100%<br>`[embarrassed][soft tone]` 100%    | anxious 100%<br>`[embarrassed][soft tone]` 100%     |
| 11 ⚠ | 이제 다 끝난 거지? 정말 다행이다. 마음이 놓여.             | affectionate 100%<br>`[calm][satisfied]` 40%      | affectionate 100%<br>`[empathetic][soft tone]` 50% | affectionate 100%<br>`[relaxed][soft tone]` 70%     |
| 12 ⚠ | 조용히 해. 아무도 모르게 너한테만 말해줄게.                | neutral 100%<br>`[soft tone][whispering]` 50%     | affectionate 70%<br>`[soft tone][whispering]` 100% | anxious 50%<br>`[nervous][whispering]` 50%          |
| 13 ⚠ | 그래, 마음대로 해. 어차피 내 말은 듣지도 않을 거잖아.      | wistful 70%<br>`[disappointed][resigned]` 40%     | wistful 90%<br>`[disappointed][soft tone]` 90%     | wistful 50%<br>`[disappointed][sighing]` 50%        |
| 14 ⚠ | 무서웠지만 도망치고 싶지는 않아. 이번에는 내가 직접 할게.  | angry 100%<br>`[confident][determined]` 100%      | angry 100%<br>`[determined][emphasis]` 90%         | anxious 90%<br>`[determined][scared]` 90%           |
| 15 ⚠ | 처음에는 화가 났는데, 네 이야기를 듣고 나니까 조금 이해돼. | neutral 100%<br>`[calm][empathetic]` 100%         | neutral 50%<br>`[calm][empathetic]` 50%            | affectionate 50%<br>`[empathetic][soft tone]` 50%   |
| 16 ⚠ | 안녕이라고 말하려니 이상하다. 그래도 함께해서 행복했어.    | wistful 90%<br>`[nostalgic][sad]` 40%             | affectionate 90%<br>`[empathetic][soft tone]` 90%  | affectionate 100%<br>`[empathetic][soft tone]` 100% |

성우 일치: accum-last 12/16 · isolated 10/16　　
cue 일치: accum-last 7/16 · isolated 7/16

### quarrel-reconcile.txt — gemini-3.5-flash-lite, 10회 최빈

셀 = 성우 점유율 / `[cue]` 점유율. ⚠ = 세 전략이 완전히 같지는 않은 줄.

| #    | 원문                                          | full (현행)                                        | accum-last (과거만)                                 | isolated (단독)                                     |
| ---- | --------------------------------------------- | -------------------------------------------------- | --------------------------------------------------- | --------------------------------------------------- |
| 1    | 또 약속 시간에 늦었네. 벌써 세 번째야.        | angry 100%<br>`[frustrated][sighing]` 30%          | angry 100%<br>`[frustrated][sighing]` 100%          | angry 70%<br>`[frustrated][sighing]` 50%            |
| 2    | 아니, 변명하지 말고 내 말 먼저 들어.          | angry 100%<br>`[angry][emphasis]` 80%              | angry 100%<br>`[angry][emphasis]` 100%              | angry 100%<br>`[angry][emphasis]` 100%              |
| 3 ⚠  | 내가 우습게 보여? 기다리는 사람 생각은 안 해? | angry 100%<br>`[angry][shouting]` 80%              | angry 100%<br>`[angry][emphasis]` 100%              | angry 100%<br>`[angry][emphasis]` 100%              |
| 4 ⚠  | 됐어, 목소리 높여서 미안.                     | neutral 60%<br>`[calm][sighing]` 60%               | angry 60%<br>`[calm][sighing]` 90%                  | angry 100%<br>`[frustrated][soft tone]` 60%         |
| 5    | 사실 늦는 것보다 연락이 없는 게 더 서운했어.  | wistful 100%<br>`[disappointed][soft tone]` 70%    | wistful 100%<br>`[disappointed][soft tone]` 90%     | wistful 100%<br>`[disappointed][soft tone]` 100%    |
| 6    | 삼십 분 동안 별별 생각이 다 들더라.           | anxious 100%<br>`[nervous][worried]` 70%           | anxious 80%<br>`[nervous][worried]` 80%             | anxious 50%<br>`[nervous][worried]` 50%             |
| 7 ⚠  | 사고라도 난 줄 알고 얼마나 무서웠는데.        | anxious 100%<br>`[anxious][scared]` 40%            | anxious 100%<br>`[nervous][scared]` 70%             | anxious 100%<br>`[scared][worried]` 100%            |
| 8 ⚠  | 휴, 아무 일 없다니 다행이다.                  | affectionate 60%<br>`[calm][sighing]` 60%          | affectionate 100%<br>`[sighing][soft tone]` 100%    | affectionate 80%<br>`[sighing][soft tone]` 80%      |
| 9 ⚠  | 그래, 회의가 길어진 건 어쩔 수 없지.          | neutral 100%<br>`[calm]` 90%                       | affectionate 70%<br>`[calm][soft tone]` 80%         | neutral 100%<br>`[calm]` 50%                        |
| 10 ⚠ | 다음부터는 문자 한 통만 보내 줘. 그거면 돼.   | neutral 100%<br>`[calm]` 40%                       | affectionate 70%<br>`[calm][soft tone]` 100%        | affectionate 80%<br>`[empathetic][soft tone]` 80%   |
| 11   | 알았어, 나도 너무 몰아붙여서 미안해.          | affectionate 100%<br>`[empathetic][soft tone]` 80% | affectionate 100%<br>`[empathetic][soft tone]` 100% | affectionate 100%<br>`[empathetic][soft tone]` 100% |
| 12   | 우리 이런 걸로 싸우기엔 시간이 아깝잖아.      | affectionate 100%<br>`[empathetic][soft tone]` 30% | affectionate 100%<br>`[empathetic][soft tone]` 100% | affectionate 50%<br>`[empathetic][soft tone]` 50%   |
| 13 ⚠ | 배고프지? 저 앞에 새로 생긴 국숫집 가 보자.   | happy 100%<br>`[delighted][happy]` 40%             | happy 100%<br>`[happy][soft tone]` 90%              | happy 100%<br>`[happy][soft tone]` 80%              |
| 14 ⚠ | 네가 좋아하는 매운 거 시켜 줄게.              | affectionate 90%<br>`[happy][soft tone]` 30%       | affectionate 100%<br>`[empathetic][soft tone]` 100% | affectionate 100%<br>`[empathetic][soft tone]` 100% |
| 15   | 아까는 화냈지만, 그래도 와 줘서 고마워.       | affectionate 100%<br>`[grateful][soft tone]` 80%   | affectionate 100%<br>`[grateful][soft tone]` 100%   | affectionate 100%<br>`[grateful][soft tone]` 50%    |
| 16 ⚠ | 다음엔 내가 늦어도 똑같이 기다려 줘야 한다?   | happy 100%<br>`[chuckling][happy]` 80%             | happy 100%<br>`[happy][soft tone]` 100%             | happy 100%<br>`[happy][soft tone]` 100%             |

성우 일치: accum-last 13/16 · isolated 14/16　　
cue 일치: accum-last 8/16 · isolated 8/16
