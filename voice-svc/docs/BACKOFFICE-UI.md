# 백오피스 화면 설계

`backoffice/frontend`(React + Vite)의 **설계 원칙과 그 근거**를 적는다. 무엇이 어떻게 그려지는지는
코드가 말하고, 이 문서는 "왜 이 형태를 골랐나"를 맡는다.

화면은 **백오피스 API 하나**(`VITE_RUN_CATALOG_BASE`)에만 붙는다. 계약은 `backoffice/backend/docs/contract/v1.md`.

제품 API 는 내부 전용이라 화면이 닿을 수 없다. 제작실(Studio)이 쓰는 제품 면 — 어휘(`GET /tones`)·발행된 성우
(`GET /voices`)·능력(`GET /voice-capabilities`)·Studio 세션(`WS /tts/studio`)·TTS asset 재생 — 은 백오피스 API 의
**Studio 중계**(`/api/v1/studio/*`, `runCatalog.js` 의 "Studio 중계" 절)를 거친다. 응답과 소켓 프레임은 제품 API 것
그대로라 화면 코드는 중계를 의식하지 않는다(`docs/product-api-v1.md`). Voice publish·retire 도 백오피스 API 가
부르고, 화면은 발행 결과를 백오피스 API 에서 받는다.

## 1. 골격 — 깊이는 셋, 라우터는 없다

`backoffice/frontend/src/App.jsx`는 view 객체 하나로 화면을 고른다.

```
{tab:"studio"}
{tab:"voices", voiceId?, section?, jobId?, create?}   // section: overview|emotions|production|candidates|publish
{tab:"eval",   runId?,   sub?}                        // sub: overview|blind|scores
```

**깊이는 셋이다 — 상단 탭(화면) › 페이지(목록·상세) › 하위 영역(탭).** 상단 탭은 셋(제작실 · Voice · 평가)이고,
나머지는 전부 그 아래로 들어간다. 기준은 "무엇의 하위 작업인가"다.

- **후보 만들기는 Voice 아래다.** 입력이 Voice·baseline 이고 결과(후보)도 그 Voice 로 돌아온다. Voice 상세의
  "후보 만들기" 영역이 현행 생성 방식(base 하나)을 부르고, 폐기된 감정 클론 생성 잡(2026-10-21)은 그 아래 접힌
  이력으로만 남는다 — 사람이 답할 잡이 더 생기지 않으므로 탭 표시와 Voice 목록의 "사람 차례" 열은 없앴다.
- **블라인드·채점은 런 상세 아래다.** 예전에는 앱 최상위 화면이라 "← 목록" 이 런 상세를 건너뛰었고 둘 사이를
  오갈 수 없었다. 지금은 런 상세의 하위 탭이다.

모든 페이지는 `components/PageHeader.jsx` 로 시작한다 — **위치 줄(breadcrumb)** · h1 · 상태 배지 · 오른쪽 동작.
"← 목록" 버튼 대신 위치 줄의 앞 단계를 누른다. 돌아갈 곳이 이름으로 보이기 때문이다. 하위 영역은
`SectionTabs` 로 나누고 영역마다 h2 하나로 시작한다. 제목 크기는 깊이를 그대로 따른다
(h1 20 > h2 16 > h3 14 > h4 13, `app.css` 의 골격 절).

**상단 탭을 누르면 언제나 그 탭의 첫 화면(목록)이다.** 탭마다 동작이 다르면 사용자가 탭을 믿지 못한다.
딥링크 요구가 없어 라우터 라이브러리는 여전히 두지 않는다 — 깊이까지 view 객체에 있으므로 나중에 URL 과 묶기도 쉽다.

**Voice·평가는 백오피스 API만 있으면 뜬다.** 제작실(Studio)은 백오피스 API 가 제품 API 에 닿아야 한다(Studio 중계).
블라인드 평가에서 제품 API 를 거친 런의 오디오도 같은 중계로 재생된다(§3).

### API 클라이언트

`backoffice/frontend/src/api/client.js`의 `createClient({ base })`는 base를 **모듈 상수가 아니라 인자**로 받는다.
지금 붙는 백엔드는 백오피스 API 하나이고 바인딩 파일은 `backoffice/frontend/src/api/runCatalog.js` 하나다.
예전에는 제품 API 바인딩(`emotionVoice.js`)이 따로 있었지만 Studio 중계로 옮기며 없앴다.

**토큰은 하나다** — 백오피스 API 의 `API_TOKEN`(`VITE_API_TOKEN`). 제품 API 토큰은 브라우저에 없다
(`docs/ARCHITECTURE.md` §토큰).

`backoffice/frontend/src/api/runCatalog.js`는 코드 기본값(로컬 백오피스 API 주소)을 갖는다. base 를 비우면 vite dev
프록시(기본 대상도 백오피스 API)를 탄다. 컨테이너 빌드는 `backoffice/frontend/Dockerfile`의 ARG가 같은
값을 채우고, 배포에서는 실제 주소로 덮어쓴다 — **VITE_\*는 빌드 시점에 번들에 박히므로
런타임 env로는 못 바꾼다.**

### dev 서버의 env는 `frontend/`에서 읽는다

패키지 하나(`backoffice/`)가 `frontend/`·`backend/`로 갈려 있고 vite는 `backoffice/`에서
`vite frontend`로 뜬다. 그래서 `backoffice/frontend/vite.config.js`는 `loadEnv`에
`process.cwd()`가 아니라 **설정 파일 자신의 디렉터리**를 넘긴다 — cwd를 쓰면 `backoffice/`를
보게 되어 vite 자신의 `envDir`(= root = `frontend/`)와 어긋난다.

같은 파일의 `/api` 프록시는 **dev 서버 전용**이다. 배포에서는 정적 파일이 nginx에 올라가고
화면이 백엔드를 절대 URL로 부른다(`docs/ARCHITECTURE.md` §배포 경계).

### 테마는 첫 페인트 전에 정한다

`backoffice/frontend/src/main.jsx`가 `createRoot` **전에** `document.documentElement.dataset.theme`을 세운다.
React 렌더 안에서 정하면 밝은 화면이 한 프레임 번쩍인 뒤 어두워진다. 저장값(`localStorage`)이
없으면 `prefers-color-scheme`을 따르고, 상단 탭 줄 오른쪽의 토글(전역)이 값을 뒤집어 저장한다.

### 팔레트는 전부 토큰이다

`backoffice/frontend/src/styles/app.css`의 `:root`가 색을 전부 CSS 변수로 들고, `:root[data-theme="dark"]`가 그 값만
갈아 끼운다. 컴포넌트는 리터럴 색을 쓰지 않는다 — 브랜드 색이 정해지면 `:root` 블록 하나만
바꾸면 되고, 다크 모드가 컴포넌트마다 갈리지 않는다.

## 2. 평가 › 런 — 목록의 기본 필터가 A/B인 이유

`backoffice/frontend/src/views/eval/Evaluation.jsx`의 `FILTERS`는 `A/B (평가 대상)` · `전체` 둘이고 **기본값이
`batch_ab`**다.

평가 대상은 A/B 런뿐이다. 제작실(Studio) 세션은 더 이상 런으로 쌓이지 않는다 — 요약은 그 브라우저의
localStorage 에만 남는다(§4). 옛 실시간(`realtime`) 행은 A·B 짝도 봉인(`run_blind_mappings`)도 없고
(`docs/DB-SCHEMA.md` §4) "전체"에서만 보인다. 평가하러 오는 것이 이 화면의 주 용도라 A/B를 기본으로 세운다.

같은 이유로 **평가·채점 버튼이 목록 행에 직접 붙어 있다.** 누르면 그 런 상세의 블라인드·채점 탭으로 바로
들어간다 — 목록이 목적지로 가는 통로지 그 자체가 목적지가 아니다. 들어간 뒤에는 위치 줄로 런 상세에, 탭으로
서로에게 간다.

옛 실시간 런 상세에서는 버튼 대신 한 줄을 띄운다: "실시간 런은 A·B 짝이 없어 블라인드 평가
대상이 아닙니다." **없는 것과 고장난 것을 구분할 수 있어야 한다** — 버튼이 그냥 사라지면
사용자는 로딩 실패를 의심한다.

## 3. 평가 › 블라인드 — 봉인이 감추는 것은 라벨뿐이다

`backoffice/frontend/src/views/eval/Blind.jsx`는 `GET /runs/:id/blind`만 읽는다. 그 응답에는 `condition`·`profile_id`가
구조적으로 없다(`runs_blind` 뷰에 컬럼 자체가 없다).

클립 오디오의 출처는 둘이다. `audio_asset_id`가 있으면 제품 API의 TTS asset 을 백오피스 API 가 중계하고
(`runCatalog.studioAssetUrl` → `GET /studio/assets/:id/content`), 없으면 백오피스 API의 `GET /objects`
(`runCatalog.objectUrl`)다. 그래서 제품 API 를 거친 런을 평가하려면 백오피스 API 가 제품 API 에 닿아야 한다.

**그러나 이 화면은 완전한 블라인드가 아니다.** 두 가지 새는 곳이 있다:

- routed 조건은 줄마다 성우가 바뀌므로 **조건 자체는 귀로 갈린다.** 감춘 것은 "어느 쪽이
  routed인가"라는 라벨이지 조건의 존재가 아니다.
- 자기가 돌린 런은 실행 로그로 이미 안다.

그래서 규율이 하나 붙는다: **진짜 블라인드가 필요하면 런을 돌린 사람이 아닌 사람이 이 화면을
연다.** 서버는 이것을 강제할 수 없다. 답안지(`GET /runs/:id/answer-key`)도 마찬가지로
"평가를 끝내기 전에 부르지 않는다"는 사람의 규율이고 서버는 막지 않는다.

평가 기준 다섯은 화면 상수다: 감정 적합 · 동일 인물 · 자연스러움 · 발음 · 과장 없음.

## 4. Studio(제작실) — 대본이 곧 UI다

`backoffice/frontend/src/views/Studio.jsx`. 대본을 쓴 자리가 그대로 줄별 카드로 바뀌고, 각 줄에서 감정을 바꾸고
들어본다. **엔지니어링 지표는 "진단" 뒤에 접어둔다** — 주 사용자가 제작자이지 엔지니어가
아니기 때문이다.

명령형 코드는 훅 둘에 갇힌다.

- `backoffice/frontend/src/hooks/useSocket.js` — WebSocket 세션. **순서 보장이 이 훅의 존재 이유다.** 오디오 프레임에는
  줄 번호가 없고 `line-start` → 바이너리… → `line-end` 괄호로만 소속이 정해지므로, 이벤트 처리
  순서가 곧 정확성이다. 화면은 `connect`/`send`/`expect`만 안다. `connect()`는 인증까지 끝나야
  소켓을 돌려준다 — 서버는 authed 전에 어떤 작업도 받지 않고, 과금이 전부 그 아래 있다.
- `backoffice/frontend/src/hooks/useAudioPlayer.js` — Web Audio 스케줄링. 줄 사이 `LINE_GAP_MS = 120`은 서버 합본과
  같은 값이다. 화면에서 들은 것과 저장본이 다르게 들리면 검수가 성립하지 않는다.

### 세션 기록은 이 브라우저에만 남는다

제작실 세션은 런 카탈로그에 쌓이지 않는다 — 제품 API 는 세션 요약을 `done` 프레임으로 이 화면에 내려줄 뿐
어디에도 저장하지 않고, 이 API 로 되돌려 보내지도 않는다(옛 `PUT /runs/:id/studio-session` 은 2026-09-22 에
없앴다). 화면이 요약의 요점(시각·상태·Voice·모델·줄 수·첫 오디오·길이)을 `localStorage["studio.sessions"]` 에
최근 20건으로 남기고 진단 패널 "최근 세션 (이 브라우저)" 에 보여 준다. 청취 도구의 일회성 결과라 이 정도면
되고, 브라우저를 바꾸면 사라지는 것이 맞다 — 남겨야 할 것은 A/B 런으로 뽑는다.

### 테이크를 전부 남기는 이유

`audioRef`는 `index → { takes: [...], selected, stale }` 맵이다. **Fish에는 seed가 없다** —
다시 뽑을 때마다 다른 연기가 나오고 버린 것은 복구 불가다. 그래서 쌓아두고 넘겨 볼 수 있게 한다
(`.takes` 컴포넌트). 같은 성질이 DB 쪽에서는 `run_outputs`에 테이크를 쌓는 설계로 나타난다
(`docs/DB-SCHEMA.md` §3).

같은 이유로 **[전체 만들기]는 언제나 `force = true`다.** "현재 설정으로 모든 테이크를 새로
생성한다"가 UI 계약이며, 캐시를 재사용하면 설정을 바꾼 의미가 사라진다.

오디오 테이크는 `AudioBuffer`라 React 상태로 들 수 없어 `ref` + `tick` 카운터로 다룬다.

### 과금을 상시 고지한다

감정 분석 버튼의 라벨이 `감정 분석 (OpenAI N회)`다. 분류 입력 전략에 따라 **호출 수가 1에서
줄 수로 바뀌기 때문에** 버튼 자체가 그 수를 말한다. 전략을 바꾸면 토스트가 바뀐 호출 수를
다시 알린다.

### 분류 전략·처리 큐는 실측이 정한다

- **문맥(`classify_strategy`)** — `full`은 대본 전체를 한 번에 놓고 감정을 배분하고,
  `accum-last`는 줄마다 앞줄만 문맥으로 보며 그 줄을 태깅한다. cue 재현과 태그 다양성이
  서로 반대로 움직인다.
- **처리(`service_tier`)** — `fast`는 전용 용량이라 빠르지만 토큰 프리미엄이 붙는다.

> **두 선택의 trade-off와 실측 수치는 이 문서에 적지 않는다.** 지연·재현율 실측의 유일한
> 자리는 [`latency-bench.md`](../archive/voice-lab-research-20260916/voice-lab/docs/classification/latency-bench.md)(보관)다
> (전략 비교는 §실험 9·9-2·10·10-2, 큐 비교는 §실험 2). 수치를 두 곳에 두면 재측정할 때
> 한쪽만 낡는다. 화면 툴팁도 값이 아니라 그 문서를 가리킨다.

같은 이유로 미리보기 카드의 체감 지연("첫 줄 몇 초")도 그 문서가 정본이다.

**분류기·처리·문맥 변경은 전부 "다음 감정 분석부터" 적용된다.** 이미 분류된 줄을 소급해
바꾸지 않고, 토스트가 그 사실을 매번 말한다.

### 진단은 "재지 않음"과 "0"을 구분한다

`diag`·`stalls`·`audibleAt`의 초기값이 `null`이고 측정이 시작되면 숫자가 된다. 0으로 초기화하면
"끊김이 0번이었다"와 "아직 안 쟀다"가 같은 화면이 된다.

첫 소리까지의 기준점은 **[만들기]를 누른 시각**이다(`playStartRef`). 소켓 연결 시각으로 재면
분류 대기 시간이 함께 들어가 값의 뜻이 달라진다.

## 5. Voice — 제작 순서가 곧 하위 영역이다, 규칙은 서버가 갖는다

`backoffice/frontend/src/views/voices/` (`VoicesHub`·`VoiceDetail`·`VoiceSections`·`VoiceJobs`·`VoiceDesign`·`EmotionScripts`) 는
백오피스 API의 Voice 제작 원장만 부른다
(`runCatalog.js` 의 "Voice 제작 원장" 절). 제품 API는 Studio 가 발행된 성우를 진열할 때만(Studio 중계로) 본다.
막히는 요청(미승인 후보 발행·baseline 혼용·revision 충돌)은 **서버가 돌려준 문장을 그대로 띄운다.**
화면이 규칙을 복사하면 한쪽만 고쳐졌을 때 "버튼은 있는데 눌리지 않는" 상태가 된다.
`publicationLabel`·`publicationStatusLabel` 에 있는 것은 값의 **화면 표기**뿐이고, 모르는 값은 값 그대로 보여준다.

**감정 대본**(목록 머리의 "감정 대본" 버튼, `EmotionScripts`)은 Voice 가 아니라 **언어**의 화면이다 — 생성 잡이 Voice 의
언어로 읽는 감정 줄(6축)과 검증 줄을 한 표(`emotion_script_lines`)에서 관리한다. 언어 셀렉트(ko·en·ja + 줄이 있는 언어)와
"새 언어 열기"가 있고, 구역마다 줄 추가·편집(글·순서)·켜짐·삭제(확인)가 있다. 서명 문장과 대사 풀의 구분은 없다:
cue 태그는 텍스트 맨 앞에 미리 붙이고 줄은 그대로 TTS 에 간다(태그 없는 줄은 cue 없이). 하한은 전부 2초(17자). 규칙(길이·태그·중복·검증 줄과 겹침)은
서버가 400 으로 거절하고 화면은 그 문장을 띄운다. 저장된 줄 옆의 경고(20자 미만·근접 중복)는 응답의 `warnings` 다.
축이나 검증 줄이 비면 경고를 띄운다 — 그 언어의 생성 잡은 worker preflight 에서 거절된다. 도는 런은 스냅샷을 읽어 여기
편집에 영향받지 않는다.
같은 화면의 "디자인 참조 대본 프리셋"(`kind=design`, 평문 150자 이하)은 목소리 디자인 폼이 쓴다 — 언어를 고르면 그 언어의
켜진 프리셋 목록이 셀렉트로 뜨고 첫 줄이 "후보가 읽을 문장"에 채워지며, 그 자리에서 고쳐 쓸 수 있다(사람이 고친 문장은
언어를 바꿔도 덮지 않는다). 프리셋이 없는 언어는 문장을 직접 적어야 한다.

Voice 상세의 하위 영역 순서가 곧 제작 순서다. 영역을 넘나드는 값(평가 문장·baseline 선택·초안에 담을 후보)은
`VoiceDetail` 이 들고, 각 영역은 그 범위 컨트롤을 영역 맨 위에 둔다.

0. **새 Voice** — 두 갈래다. **목소리 디자인으로**(아래 §목소리 디자인) 또는 **이미 있는 Fish 모델로**(reference ID).
   UUID 는 백오피스 API 가 채번한다. 제품 API 에는 발행 전까지 없다.
1. **개요** — 요약, **이름·묘사**(우리 서비스가 부르는 이름·묘사 — 저장하면 발행된 Voice 는 제품에도 바로 반영),
   **baseline 표**(버전·출처·reference·제목·Fish 이름·묘사와 "Fish 에서 읽기"). 출처는 `provenance.source` 로, 디자인이면 "목소리 디자인",
   ID 로 넣었으면 "Fish 모델 ID" 다. baseline 추가도 두 갈래이고 듣기(과금)가 여기 있다. 서비스 중지(retire)는
   맨 아래 위험 영역이다.
2. **감정 정의** — 후보가 생기면(base 후보·옛 러너 등록) Voice 언어의 기본 정의(ko·en·ja, `emotion_defaults.py`)로 생기고,
   분류 근거(설명·라벨·적합·부적합·cue)는 여기서 고친다. 비어 있으면 제품 API 가 Publish 를 400 으로 거절한다 —
   발행 뒤 분류가 터지는 것보다 낫다.
   백오피스 API 는 502 로 답하고 그 발행은 `거절됨`(`failed`)으로 남으며, 거절 사유(제품 API 의 400 과 본문)는 발행 이력의
   오류 칸에 뜬다. 초안은 열린 채로 남는다.
3. **후보 만들기** — `VoiceProduction.jsx`. baseline 마다 "이 base 를 발행 후보로" 버튼 하나
   (`POST …/base-candidate`, 과금 0, 이미 있으면 막힌다). 만든 후보는 승인된 `neutral` 하나다 — 근거는
   `docs/ARCHITECTURE.md` §Voice 생성 방식. 아래 접힌 "이력" 이 폐기된 감정 클론 잡(§7)이다.
4. **후보 검수** — 승인/반려(사유 필수)/활성 토글/듣기, "출처" 칸(옛 잡 후보는 그 잡 상세 링크, base 후보는
   "base 그대로"). 체크박스는 approved 이고 active 인 후보만 열린다.
5. **발행** — 초안에 담은 후보 목록 → 초안 저장 → Publish, 그리고 발행 이력. 초안은 `expected_revision` 으로 낙관 잠금.
   Publish 는 2단계 발행이라 제품 API 가 답하지 않으면 502 와 함께 `pending` 이 남고(탭에 ● 표시), 이 영역 맨 위의
   재시도가 같은 payload 를 다시 보낸다. pending 이 있는 동안은 초안 저장·Publish 가 잠긴다. 발행이 성공하면 초안이
   닫히므로, 다시 올리려면 초안을 다시 저장한 뒤 Publish 한다(제품 API 에서 새 버전). retire 는 api-svc 의 캐릭터
   연결을 확인하거나 바꾸지 않는다.

### 목소리 디자인 — 후보를 듣고 고른 것을 그대로 클론한다

`VoiceDesign.jsx` 는 새 Voice 와 기존 Voice 의 새 baseline 둘 다에 쓰인다. 지시문(어떤 목소리인가)·언어·후보 수·
(선택) 후보가 읽을 문장을 넣으면 백오피스 API 가 Fish voice-design 을 불러 후보를 만들고, 후보 오디오는 S3 에
남아 `GET /objects` 로 재생된다. 마음에 드는 후보가 없으면 한 라운드 더(세션당 3라운드). 고르면 **그 후보 오디오를
그대로 클론**해 baseline 으로 등록한다 — 파이프라인 Stage 2 처럼 base 클립을 더 뽑지 않는다. 그 baseline 이
곧 발행 후보가 된다(§5 의 3. 후보 만들기).

- **세션은 서버에 남는다**(`voice_designs`). 창을 닫아도 "열린 세션" 에서 이어서 듣고 고른다.
- **과금은 버튼이 말한다** — "후보 만들기 (Fish voice-design 1회)", "한 라운드 더 (… 남은 n회)",
  "클론·등록 (Fish 모델 1회)". 클론은 확인 한 번을 더 거친다.
- **클론됐는데 등록이 막히면**(예: 새 Voice 이름 중복) 세션에 "등록 마무리" 가 뜬다. 서버가 Fish 모델을 먼저 기록해
  두었으므로 **다시 클론하지 않고** 등록만 한다.

### 듣기는 과금이다

baseline·후보의 "듣기" 는 백오피스 API 의 `POST /voices/:id/audition` 이고 Fish 1회다. 발행 전 후보는
백오피스 API 의 원장에만 있어 제품 API 가 대신 들려줄 수 없다. 응답은 MP3 blob 이고 저장하지 않는다.
백오피스 API 에 Fish 키가 없으면 503 이 그대로 뜬다.

### 삭제 — 지우는 것은 Voice 하나뿐이고, 발행본은 두 단계다

후보는 지우지 않고 `active` 를 끄거나 반려한다 — 둘 다 되돌릴 수 있다. 되돌릴 수 없는 것은 개요 맨 아래
위험 영역의 **"Voice 삭제…"** 하나이고(`DELETE /voices/:id`), 확인 줄은 발행 이력에 따라 다르다:

- **발행된 적 있는 Voice** 는 `active` 인 동안 삭제 버튼이 없다. 먼저 "서비스 중지"(retire)로 `inactive` 를
  만든 뒤에야 삭제할 수 있다 — 백오피스 원장과 제품 API 가 둘 다 `active` 를 409 로 거절한다. 삭제는
  제품 API 의 발행본·버전 이력 → 이 원장 → 제작 S3 순서다.
- **발행된 적 없는 Voice** 는 제품 API 에 행이 없으므로 바로 지운다. 원장과 제작 S3 만 사라진다.

공통으로 걸리는 것: pending 발행(먼저 재시도), 끝나지 않은 생성 잡(`done`·`failed`·`cancelled` 이외 —
`awaiting_user` 도 재개할 수 있어 막는다), 그리고 retire 와 같은 **api-svc 캐릭터 가드**(쓰는 캐릭터가
있으면 409 + 목록, 확인 못 하면 503/502).

**Fish 원격 모델은 옵션이다.** 확인 줄의 체크박스(기본 꺼짐)를 켜면 이 Voice 가 기록한
`provider_reference_id` 중 **다른 행이 더는 쥐지 않는 것만** Fish 에서 지운다(복구 불가, 다시 만들려면 클론
과금). 끄면 `uv run voice-backoffice prune-registry` 의 후보 목록을 보고 사람이 따로 정리한다 — 지금까지의
방식 그대로다.

**남는 것.** 제품 `tts_audio_assets` 행과 S3 음원은 감사 기록으로 남는다(`voice_id` 만 `null`). 이 Voice 로
발행된 오프닝은 행은 남지만 `(voice_id, 문장)` 조회에서 영원히 빠진다 — 응답의 `published_openings` 가 그
개수다. `runs`(평가 증거)는 지우지 않고, chat-svc 의 과거 통화 기록과 api-svc `character.voice_id` 에는
죽은 UUID 가 남을 수 있다(가드가 살아 있는 매핑만 보기 때문. 통화는 자막 폴백으로 degrade).

**묘비는 로그다.** 원장 행이 사라진 뒤의 S3·Fish 정리는 best-effort 라 재실행할 수 없다. 백엔드가 지우기
직전 `voice.delete.intent`(prefix·reference 전체), 끝난 뒤 `voice.delete.result`(실패 목록) 두 줄을 JSON
으로 남기므로 수동 청소는 그 로그로 한다. 반대로 제품 API 삭제 뒤 원장 삭제 전에 죽었으면 원장 행이 남아
**같은 삭제를 다시 누르면 된다**(제품 404 를 "이미 없다"로 읽는다).

시드 Voice(`1-ai`·`3-ai`)를 지웠다가 되살리려면 백오피스 `seed-voices` 와 제품 `ops:db:seed-voices` 를
**둘 다** 다시 돌린다 — 한쪽만 있으면 백오피스 시드가 `VoiceSeedConflict` 로 멈춘다.

## 6. 평가 › 채점 — 게이트 두 개를 나란히

`backoffice/frontend/src/views/eval/Scores.jsx`는 화자 cosine과 억양 위반을 함께 그린다. 게이트는
**화자 cosine이 세트 T_op 통과 AND 억양 위반 0**이므로 둘을 따로 보면 합불을 알 수 없다.

`GET /runs/:id/scores`는 이 API에서 유일하게 껍데기를 씌우지 않는 응답이다 — 차트가
`{ speaker, prosody }`를 그대로 받는다.

### T_OP 값의 출처

```js
const T_OP = { "1-ai": 0.4903, "3-ai": 0.6149 };
```

이 값은 화면이 정한 것이 아니라 **생성 파이프라인의 보정 스테이지가 계산해 확정한 값**이다.
계산식의 정의처는 `backoffice/backend/app/domain/voice/thresholds.py`의 `operational_threshold()`:

```
T_op = max(threshold_eer + margin, μ_diff + sigma_mult · σ_diff)
```

각 세트의 base 화자 분포에서 나오므로 **세트마다 다르다.** 파이프라인은 이 값을
calibration·design 상태에 기록하고, 화면은 채점 차트의 기준선(`ReferenceLine`)을 그리기 위해
그 확정값을 하드코딩해 든다.

> 보정 절차·표본·언어 재앵커링(`reanchor_threshold`)의 설계 근거는
> [`calibration.md`](../archive/voice-lab-research-20260916/voice-lab/docs/emotion/calibration.md)(보관)가 맡는다. 세트를 새로 보정하면 그 문서의 표와
> 여기 상수를 함께 갱신한다.

## 7. Voice › 생성 잡 — "queued는 실행 중이 아니다"

> **폐기(2026-10-21).** 감정 클론 생성 잡은 더 쓰지 않는다 — 화면은 "후보 만들기" 아래 접힌 이력으로 옛 잡을
> 읽고 닫기만 하고(넣기·재개·클립 검토 패널·러너 배너는 없앴다), 서버는 새 잡·재개를 410 으로 거절한다.
> 아래는 그때의 설계 기록이다. 현행은 §5 의 3. 후보 만들기.

`backoffice/frontend/src/views/voices/VoiceJobs.jsx`. 잡 목록과 러너는 `VoiceDetail` 이 폴링해 내려준다 —
탭 표시(사람 대기)와 후보 갱신(잡 상태가 바뀌면 원장을 다시 읽는다)이 같은 데이터를 쓴다.
**이 화면은 파이프라인을 돌리지 않는다.** 잡을 넣는 쪽은
브라우저이고, 꺼내서 실제로 도는 쪽은 운영자 기계의 러너 프로세스다
(`docs/ARCHITECTURE.md` §생성 잡).

그래서 `queued`는 "실행 중"이 아니라 "줄 서 있다"이고, 러너가 오프라인이면 영원히 줄 서 있을
수 있다. 화면은 그 사실을 **배너로 먼저 말한다** — 하트비트(`generation_runners.last_seen_at`)가
`RUNNER_STALE_MS = 30000`보다 오래됐으면 "러너 오프라인 — 작업은 대기열에 남습니다"를 띄운다.
폴링 주기는 `POLL_MS = 5000`이다.

같은 사실이 색으로도 나타난다: `backoffice/frontend/src/styles/app.css`의 생성 잡 절이 **도는 색(호박)과 서 있는 색(회청)을
다르게** 둔다. 러너 표는 운영 정보라 접어 두고(`<details>`), 사람이 답할 차례는 잡 상세에서 예산·감정 축 표보다 위에 둔다.

**새 잡은 "생성 프로필"을 고른다.** 목소리는 이 Voice·baseline 이 정하고, 프로필은 파이프라인을 어떤 규칙으로
돌릴지만 정한다(`표준` · `빠른 확인`). 목록은 `GET /generation-profiles` 에서 **새 잡용(`new_jobs`)이면서 러너가
하트비트로 신고한 것**만 보여 주고 기본은 첫 항목(표준)이다. 예전 성우별 세트(`1ai`·`3ai`·`anyvoice`)는 고를 수
없다 — 그 런의 재개는 잡의 원래 세트를 그대로 싣는다(`backoffice/backend/docs/pipeline-design.md` §1).
러너가 한 번도 붙지 않았으면 목록이 비고, 화면은 그 이유를 문장으로 말한다 — 존재하지 않는 프로필로 잡을 넣어
실패하는 것보다 낫다.

**재개는 같은 런을 두 러너가 밀지 않을 때만 열린다.** `ACTIVE = {queued, running}`인 잡의
`run_id`와 `flags.resume`을 모아 `busyRuns`를 만들고, 거기 걸린 런의 재개 버튼을 막는다.
서버도 같은 규칙을 409로 강제하지만(`docs/DB-SCHEMA.md` §5), 화면이 먼저 막아 실패한 요청을
보여주지 않는다.

**잡 id는 클라이언트가 만든다**(`crypto.randomUUID()`). 재시도해도 같은 id면 잡이 두 번 서지
않는다.

**러너가 든 잡만 취소가 요청이다.** "잡 취소…" 는 `ACTIVE` 와 `FOLDS_HERE = {queued, awaiting_user,
needs_attention}` 에서 뜨고, 확인 줄이 상태에 따라 다른 문장을 띄운다 — `queued`면 "대기 중인 잡을 여기서
끝냅니다", 사람 대기·확인 필요면 "이 런을 버립니다 — 검토 중이던 클립·후보는 남지만 재개 버튼은 사라집니다.
같은 Voice 에 새 잡을 넣어 다시 만드세요", `running`이면 "취소를 요청합니다 — 러너가 다음 체크포인트에서
접습니다. 즉시 멈추지 않습니다." 사람 대기 잡을 버리는 일은 예컨대 Voice 언어를 잘못 만들어 다른 언어
대본이 스냅샷된 런을 접을 때 쓴다(2026-09-26).

`snapshot.state`는 worker 기계 디스크의 `state.json`을 그대로 실은 것이라 **이 화면이 스키마의 주인이
아니다.** 필드는 전부 있을 수도 없을 수도 있다고 보고 방어적으로 읽는다.

### 클립 검토 패널의 기본값

감정 루프가 클론 전에 멈추면(`state.review.stage === "clips"`) `ClipReviewPanel`이 뜬다.
결정의 단위는 **클립**이고 기본값이 둘 있다.

- **기본은 승인이다.** 제외할 클립만 토글한다. 통과 클립 수십 개를 하나씩 승인하게 하면
  검토가 형식이 되고, 실제로 걸러야 하는 것은 소수이기 때문이다.
- **미결정 클립만 보여준다.** 이전 사이클에서 이미 승인·거절된 클립
  (`state.emotions.<축>.review.approved` / `.rejected`)은 목록에서 빠진다. 재수집이 돌면 같은
  화면을 다시 거치는데, 결정한 것이 계속 남아 있으면 무엇이 새로 온 것인지 알 수 없다.

제외하면 그 클립은 클론 재료와 수집 목표에서 빠지고 부족분이 자동으로 재수집된다.
추가 샘플링(`resample`)은 축의 목표 클립 수를 그만큼 올린다. **재수집분은 다시 이 화면을
거친다 — 검토 없이 클론되는 클립은 없다.**

청취용 오디오는 러너가 잡 자산으로 올리고 스냅샷의 클립에 `object_key`를 달아 보낸다.
화면의 `<audio>`는 그 키로 `GET /objects`를 재생한다(`docs/ARCHITECTURE.md` §생성 잡).

## 8. 화면이 지키는 경계

- 프론트는 DB·S3 드라이버를 import하지 않는다. 백엔드는 화면 코드를 import하지 않는다.
  이제 둘은 다른 패키지 매니저(pnpm ↔ uv)로 갈린 **다른 프로젝트**라 서로를 import할 길 자체가 없다.
  이것을 정적으로 단언하던 `api-boundary.test.mjs`는 JS 백엔드와 함께 지웠다.
- 화면은 서버 규칙을 복사하지 않는다. 어휘(감정·cue 허용값)는 `GET /voices`·`GET /tones` 응답에서
  받고, 발행 가능 여부는 서버의 400/409 문장으로 받는다.
- 판정(`primary_emotion`·`intensity`·`reason`)은 생성 요청에 실어 보내지 않는다 — 서버 보관본이
  진실이다.
