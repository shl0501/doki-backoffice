# 제안: 공통 백오피스 프론트 + 서비스별 백엔드

상태: 제안 2판 (2026-08-21, `admin wireframe/` 반영). 개념만 적는다. 화면의 정본은
`admin wireframe/`(`screens/_COMMON.md` · `_DECISIONS.md` · `_PROTO_SPEC.md`, `proto/*.html`)이고
이 문서는 그것을 복제하지 않는다. 코드 이동은 하지 않는다.

## 1. 한 줄 요약

백오피스 프론트는 **전체 서비스 공통** 하나가 되고, 서비스마다 백엔드 하나가 **단일 진입점**이 된다.
서비스는 넷이다 — **platform / chat / voice / video**. 이 저장소의 `backoffice/backend`(8788)는 그대로
**voice 서비스 백엔드**가 된다. 프론트는 voice에 대해 8788만 알고, 제품 API(8787)는 8788 뒤로 숨는다.

## 2. 확정된 전제

- 서비스 4개(`_COMMON.md` §서비스 토폴로지):
  - **platform** — 계정·세션·역할, 서비스 레지스트리, 감사 로그, 회원, **캐릭터**, 통합 대시보드
  - **chat** — 페르소나·프롬프트·대화 세션·모더레이션·모델 비용
  - **voice** — 성우 원장, 제작실(Studio), 런 카탈로그·블라인드 평가·채점, 생성 잡, 운영 큐 (= 8788)
  - **video** — 아바타·템플릿, 렌더 잡, 산출물
- **캐릭터가 1급 객체**다. 채팅·목소리·영상은 캐릭터의 세 면(facet)이다. 캐릭터 1 : 현역 성우 1.
  모든 운영 객체(런·잡·세션·신고)는 `character_id`를 갖는다.
- 운영자 로그인을 도입한다. 번들에 토큰(`VITE_API_TOKEN`)을 박지 않는다.
- 성우 관리가 쓰는 8787 backoffice 면은 8788이 서버간 중계한다(ROADMAP §2.6 해결).
- 제작실(Studio)은 WS를 버리고 HTTP(`POST /classify` + `POST /tts/evaluation` +
  `GET /tts/assets/:id/content`)로 재구성하며, 8788 경유다.

### 캐릭터↔성우 매핑은 platform이 소유한다

8787 제품 계약은 "사용자×캐릭터×성우 매핑의 정본은 외부 노드에 있다"고만 하고 그 노드를 특정하지
않는다(`docs/product-api-v1.md` §4). 이 공백을 **platform**이 메운다. voice는 `character_id`를
**해석하지 않는 태그**로만 든다(런·잡·Studio 세션·성우 스냅샷). 공개 게이트(채팅 검수 ✓ + 성우
approved·active ✓ + 아바타 승인 ✓)는 platform이 각 서비스의 readiness를 모아 판정한다.
버린 대안: 8788이 매핑 서비스 겸임 — voice가 chat·video 면까지 알게 된다.

## 3. 토폴로지

```text
브라우저(운영자) ── 공통 프론트(정적, nginx) — 사이드바 셸(캐릭터 + 운영 4그룹)
   │ 로그인·갱신·레지스트리   │ Bearer JWT        │ Bearer JWT        │ Bearer JWT
   ▼                          ▼                   ▼                   ▼
platform API(신설)        chat API           voice API(8788)      video API
계정·세션·JWKS·역할       (아직 없음)         = 기존 백오피스      (아직 없음)
레지스트리·감사·캐릭터                       백엔드 전부
   │ platform DB                              │ voice DB+S3
   │◀── readiness 조회 · character_id 태그 ──▶│
   │                                          └─▶ 8787 product API(외부) ─▶ Fish·OpenAI
   │                                                (BACKOFFICE_TOKEN, 8788 env에만)
   └── 30초 /health 폴링 ─▶ 각 서비스
voice-lab·러너 ─ 기계 토큰 ─▶ 8788        8787 ─ 콜백 토큰 ─▶ 8788
```

## 4. 핵심 결정

| # | 결정 | 근거 | 버린 대안 |
|---|---|---|---|
| D1 | 프론트가 서비스 백엔드를 **직접** 부른다. 게이트웨이/BFF 없음 | "nginx는 프록시하지 않는다 — 경로 지도가 세 번째 진실"은 Node BFF에도 같다. 장애 격리 | BFF 하나 |
| D2 | 인증은 **platform**이 발급한 JWT(ES256). 서비스는 JWKS 공개키로 오프라인 검증 | 서비스가 비밀을 갖지 않는다. platform이 데이터 경로에 끼지 않는다 | HS256 공유 시크릿, introspection |
| D3 | 액세스 토큰은 메모리(15분), refresh는 platform 오리진의 httpOnly 쿠키 | 서비스 백엔드는 쿠키를 받지 않아 CSRF 표면이 platform 한 경로로 좁혀진다 | 쿠키만으로 전 서비스 인증 |
| D4 | 역할 `viewer < operator < admin` × **서비스별 매트릭스**. JWT 클레임 `roles: {platform, chat, voice, video}`. admin/platform은 항상 전체(해제 불가). 규칙은 서버, 화면은 403 문장·`allowed_*` 그대로 | 와이어프레임 `admins.html`이 "operator/voice 파괴" 같은 셀 단위 편집을 확정 | 전역 3단계(1판) |
| D5 | 기계 토큰(voice 러너, 8787 콜백, video 워커…)은 **platform이 발급·회전**(`settings.html`: 재발급 후 유예 뒤 폐기). 형식은 platform 서명 JWT(장기, `aud=<service>`, `kind=machine`) — 서비스는 JWKS 하나로 운영자·기계 토큰을 모두 검증. 기계 전용 경로는 운영자 JWT로 못 들어간다 | 토큰 발급처가 하나여야 회전·폐기가 한 화면에서 끝난다 | 서비스별 env 상수(현행 `API_TOKEN`) |
| D6 | 서비스 레지스트리는 **platform 데이터**(`registry.html`). 정적 `/config.json`은 **platform base 하나만** 들고, 나머지 주소는 `GET /api/v1/platform/registry`로 받는다 | 로그인이 이미 platform 의존이므로 platform 다운 = 어차피 셸 불가. 정본을 둘로 두지 않는다 | 정적 config.json에 전부(레지스트리 화면과 이중 정본), `VITE_*_BASE` |
| D7 | 저장소는 당분간 이 모노레포. `frontend/`, `services/voice/`, `services/platform/`으로 패키지 분리 | 매니페스트 분리 = 경계. 서비스가 하나인 동안 저장소 분리는 PR만 늘린다 | 즉시 프론트 분리 저장소 |
| D8 | 코드 접점 0 유지 — 패키지끼리, 프론트 안의 서비스 모듈끼리 import 금지. 공유는 계약과 JWT로 | `ARCHITECTURE.md` §코드 접점 0 그대로 | 공유 유틸 패키지 |
| D9 | 8787 중계는 범용 프록시가 아니라 **명시적 1:1 미러 경로** | 파괴 작업에 역할을 걸려면 노출 표면이 문서에 있어야 한다 | `/proxy/*` |
| D10 | Studio 세션은 8788이 소유하고 **run보다 먼저 존재한다**(`대본 입력`·`오류` 상태는 run이 없다). 생성 완료 시 `runs(kind=realtime)`로 이어진다. 오디오는 8787 asset을 스트리밍 중계(사본 없음) | `/tts/evaluation`은 런을 남기지 않으므로 기록은 8788 일. `studio.html`의 세션 목록이 이 모델을 전제 | 8788이 WS를 종단·재중계 |
| D11 | 프론트에 라우터 도입. URL은 캐릭터 축(`/characters/:id/voice`)과 서비스 운영 축(`/voice/runs/:id`) 둘 | 브레드크럼이 진입 경로를 유지해야 한다(`_DECISIONS.md` 10) | useState 뷰 전환 유지 |
| D12 | 셸·내비는 `_DECISIONS.md` 17항을 정본으로 따른다 — 사이드바 그룹 5(캐릭터 + 플랫폼/채팅/목소리/영상 운영), 2뎁스 없음, 권한 부족은 보이되 잠금, 사용자 메뉴는 푸터만, 상단바는 브레드크럼 + 헬스 점 4개 | 이미 질의로 확정된 결정. 여기서 다시 쓰면 정본이 둘이 된다 | 서비스 스위처 탭(1판) |
| D13 | 헬스는 **2단계(정상/다운)**. platform이 각 서비스 `/health`를 30초 폴링, 3회 연속 실패 = 다운. 서비스 `/health`는 upstream을 실어야 한다(voice: 8787·Fish·OpenAI·러너) | 상단바 점·그룹 헤더 점·본문 alert가 한 판정을 공유해야 한다 | 브라우저가 직접 각 서비스 폴링 |
| D14 | 세션 UX: 만료 5분 전 상단바 아래 한 줄 바, 만료 시 현재 화면 위 재인증 모달(폼 보존), 다른 탭 로그아웃 시 읽기 전용 | `_COMMON_SECTIONS.md` §17 | 만료 시 로그인 페이지로 튕김 |

## 5. 기존 원칙 중 바뀌는 것

| 기존 | 어디 | 개정 방향 |
|---|---|---|
| 8788은 키를 갖지 않는다 / 과금 0의 물리적 보증 | `ARCHITECTURE.md` | Fish·OpenAI 키는 여전히 없다(직접 과금 0). `BACKOFFICE_TOKEN`은 가지며 과금 호출은 `studio/*`에서만, voice operator 이상 |
| 8788은 8787을 부르지 않는다 | `backoffice/backend/docs/contract/v1.md` | 중계·Studio로 아웃바운드가 생긴다. `/health`에 upstream, 계약 표에 과금 칸 |
| `API_TOKEN`을 8787과 공유 | `ARCHITECTURE.md` | 절 삭제. 운영자 JWT · 기계 JWT(platform 발급) · 8787 콜백 토큰으로 갈라진다 |
| `VITE_*`는 빌드 시 박힌다 | `ARCHITECTURE.md` | `/config.json`(platform base만) + platform 레지스트리 |
| 라우터를 두지 않는다 | `BACKOFFICE-UI.md` §1 | 도입 |
| Studio는 WS | `BACKOFFICE-UI.md` §4 | HTTP. `useSocket.js` 폐기, `useAudioPlayer.js`는 유지 |
| `PUT /runs/:id/studio-session`(8787이 실시간 런을 투영) | 계약 v1 | WS가 8787에서 내려갈 때까지 레거시 |
| `GET /objects?token=`의 공유 토큰 | 계약 v1 | 단수명 액세스 JWT 허용, 로그 마스킹 |
| 평가는 upsert, 답안지는 "서버가 막지 않는다" | 계약 v1 | JWT로 평가자 신원이 생기므로 제출 후 불변·답안지 잠금/공개가 가능해진다(§9-2·3) |

## 6. 서비스 추가 절차(개념)

1. 서비스 계약 문서(`services/<name>/docs/contract/v1.md`) — 공통 규칙: `/api/v1`, Bearer JWT + JWKS, `{error}`, 최소 역할 칸, 과금 칸, `character_id` 태그
2. 백엔드: JWKS 검증(운영자·기계), `ALLOWED_ORIGINS`, `GET /health`(upstream 포함), readiness 조회(캐릭터 면이 있으면)
3. platform: 레지스트리에 등록(base·health 경로), 역할 매트릭스에 컬럼 추가, 헬스 폴링 대상 추가, 기계 토큰 `aud` 추가
4. 프론트 서비스 모듈(`frontend/src/services/<name>/`) — 사이드바 운영 그룹 1개 + 캐릭터 면 탭 1개. 다른 모듈 import 금지
5. Dockerfile 락파일 COPY 블록 전부 갱신
6. `ARCHITECTURE.md` 호출 지도에 한 줄

## 7. 이행 순서

프론트가 보는 백엔드 수를 먼저 2→1로 줄이고, 그다음 인증, 코드 이동은 마지막. 각 단계 끝에 기존 화면이 전부 동작한다.

| Phase | 내용 | 종료 조건 |
|---|---|---|
| 0 | 이 제안 확정, 화면은 와이어프레임 수정으로 진행 | — |
| 1 | 성우 관리 8788 중계 + `POST /voice-actor-events` 수신면(ROADMAP §2.1) | 프론트의 8787 backoffice 면 호출 0 |
| 2 | Studio HTTP(세션 자원 포함) | 프론트의 8787 호출 0, `VITE_EMOTION_VOICE_BASE` 제거 |
| 3 | platform 신설 — 계정·세션·JWKS·역할 매트릭스·레지스트리·기계 토큰 발급·캐릭터(+성우 매핑)·헬스 폴링. 8788 JWT+역할+기계 경로 분리, 로그인, `VITE_API_TOKEN` 삭제 | 번들에 토큰 없음, 러너 무중단 |
| 4 | 와이어프레임 셸을 React로 이식(라우터·사이드바·두 축), 셸/서비스 모듈 분리, 디렉터리 재배치, 테스트·Dockerfile·compose 갱신 | `pnpm -r test`, 이미지 3개 |
| 5 | chat·video 온보딩(§6 절차), 프론트 분리 저장소 여부 재결정 | 절차가 수정 없이 통함 |

## 8. voice 화면 ↔ 현재 계약 갭 (다음 설계의 입력)

와이어프레임 voice 페이지 11개(`voice-actors`, `voice-actor-detail`, `studio`, `studio-session`, `runs`,
`run-detail`, `generation-jobs`, `generation-job-detail`, `voice-ops-queue`, `character-voice`, `dashboard`의
voice 카드)를 세 계약(8788 `contract/v1.md`, 8787 backoffice 면 `backoffice-api-v1.md`, 8787 제품 면
`product-api-v1.md`)과 대조한 결과다. 계약 셋을 통틀어 **집계 응답이 0개**, **`character_id`가 0회** 등장한다.

### 8-A 신규 엔드포인트

| 무엇 | 왜 | 주체 |
|---|---|---|
| Studio 세션 CRUD(목록·상태·재열람) | 세션이 WS 수명뿐이라 목록·`대본 입력`/`오류` 상태가 없다 | 8788 (D10) |
| 줄 판정(감정·강도) 수동 수정 | 8787 WS는 판정을 받지 않는다. 8788 세션 API가 `selected_profile_id`·cues로 변환해 보낸다 | 8788 |
| 평가 세션·평가자별 조회·제출 | 평가자 식별, 본인 평가 거부, `3/3` 진행도, 평가자별 매트릭스·일치율 | 8788 |
| 답안지 reveal(`revealed_at`) | 잠금/공개 + 감사 기록 | 8788 + platform 감사 |
| 게이트·채점 요약 | cosine 평균/최저/최고, T_op, 위반 총수, 반복별 요약, 최종 판정 | 8788 |
| 재채점 트리거 | 현재는 `PUT …/scores/*`로 밀어넣는 쪽만 있다 | 8788 |
| CSV·zip 내보내기(런 목록·평가·채점·산출물·잡 목록) | 화면 버튼 5개 | 8788 |
| 성우 이벤트 타임라인(단계 전이·현역 교체·반려 사유·행위자) | `PATCH /stage`는 `{stage}`만 받는다 | 8787-BO 또는 platform 감사 |
| 성우 기본정보 PATCH, 벌크 내리기, 벌크 Fish 원격 삭제(과금 n회 견적) | 버전 단위 DELETE만 있다 | 8787-BO |
| 삭제 큐 retry·cancel·완료 이력·워커 목록 | 큐는 `complete`뿐, 완료 건 조회 불가, 워커 개념 없음 | 8787-BO |
| 캐릭터↔성우 매핑 GET/PUT(배정·교체·미배정 복귀) | 제품 계약이 매핑을 외부로 뺐고 그 외부가 없다 | platform |
| 사용량·비용 집계(TTS/OpenAI 호출 수, 일별, 추정 비용) | 과금 지점이 8787과 **러너 직접 호출**로 갈라져 있다 — 러너 사용량 보고 경로 선행 | 8787 + 러너→8788 |
| 의존성 health(8787·Fish·OpenAI·러너) | 8788 `/health`는 `{status, api, auth, storage}`뿐 | 8788 |

### 8-B 기존 응답에 추가할 필드

| 응답 | 추가 |
|---|---|
| 8787-BO `GET /voice-actors` | `updated_at`, 표시 코드, 프로필(성별·연령대), 감정 커버리지, 현역 버전 요약, `history_count`; 쿼리 `sort`·`limit`·`offset`·`total`·상태별 카운트 |
| 8787-BO `GET /voice-actors/:id` | `serving.assigned_at`, `serving.score{cosine, violations}`, 이력 상태별 집계, `allowed_actions`(403 문장 근거) |
| 8787-BO `…/model-versions` | `run_id`, `score_summary`, `sample_asset_id`(비과금 미리듣기), `rejected_reason`, `reviewed_by/at` |
| 8787-BO `GET /operations/asset-deletions` | `kind`, `state`(pending/running/failed/done), `retry_count`·`last_error`, `requested_by`, `worker_id` |
| 8788 `GET /runs` | `set`, `voice_actor`, `line_count`, `created_by`, `evaluation_progress`, `gate{verdict, reason, …}`, 필터 쿼리, `offset`/`total` |
| 8788 `GET /runs/:id` | `lines[].{primary_emotion, intensity, a_model, b_model}`, `run.{a_condition, b_condition, t_op, classify_strategy, service_tier, created_by}` |
| 8788 `GET /runs/:id/scores` | `line_index`(지금은 `clip_id` 파싱 의존), `prosody[].{violation_type, start_s, end_s}` |
| 8788 `GET /generation-jobs` | `stage`를 1급 컬럼으로(지금은 미해석 `snapshot.state` 파싱 의존), `runners[].{state, current_job_id}`, 결과 `voice_actor_id`, 필터·`total` |
| 8788 `flags` | `per_emotion_tts_cap`(캡 상향 재개), `rebuild_axis` 배열 명문화 |

### 8-C `character_id` 연결 9지점

성우 원장(+`미배정` 상태) · run · generation_job · Studio 세션 · 삭제 큐 스냅샷 · 캐릭터→현역 성우 조회 ·
성우 교체 · 캐릭터별 잡/런 목록 · 캐릭터 준비도. 매핑 정본은 platform(§2), 나머지는 각 서비스가 태그로 든다.

### 8-D 집계

필 탭 카운트(성우 5종·세션 4종·런 3종·잡 3종·큐 4종) · 페이지네이션 `total` · 채점 집계 · 잡 진행률/ETA ·
큐 SLA(대기 수·최고 대기·평균 지연·오늘 완료) · 사용량/비용 시계열 · health 롤업("러너 1대 오프라인").
지금은 전부 `limit` 걸린 목록을 받아 화면이 세는 방식이라 부정확하다.

## 9. 화면과 계약이 모순돼 결정이 필요한 5건

| # | 화면 | 계약 | 추천 |
|---|---|---|---|
| 1 | Studio에서 감정·강도를 손으로 고친다 | 8787 WS §6.2 "판정은 보내지 않는다" | HTTP Studio(8788 세션)가 흡수 — 8788이 `selected_profile_id`·cues로 변환해 `/tts/evaluation`에 보낸다. 8787 변경 없음 |
| 2 | "제출 후에는 응답을 수정할 수 없습니다" | 8788 평가는 upsert | 평가자 단위 **제출** 도입: 제출 전 upsert, 후 불변 |
| 3 | 답안지 `잠금` + 공개 버튼 | "서버는 막지 않는다 — 평가자의 규율" | 도입: 평가자 전원 제출 전 403, reveal은 admin + 감사. JWT로 신원이 생겼으므로 가능 |
| 4 | `기록 삭제`된 버전이 목록에 남는다(tombstone) | 8787-BO §5 "실제 삭제" | 8787 계약 변경 요청 항목으로 기록(이 저장소 결정 아님) |
| 5 | 운영 큐가 Fish 원격·기록 삭제까지 적재, 대상을 파일명으로 표기 | 큐는 오디오 삭제 전용, "의미로 기록한다 — 파일 경로가 아니다" | **화면을 계약에 맞춘다**(동기 DELETE를 큐에 넣을 이유가 없다). 와이어프레임 수정 항목 |

## 10. 열린 질문

- 기계 토큰 회전 유예·즉시 폐기 방식(서비스가 platform 폐기 목록을 30초 캐시로 보는가)
- 러너 사용량 보고 형식(잡 단위 `budget_caps` snapshot을 넘어서는 호출 단위 보고)
- 캐릭터 매핑을 platform이 소유할 때 8787 계약의 "외부 노드" 문구와의 정합 확인
- 8787 이벤트 payload의 멱등 키(`event_id`) 유무, 8787이 콜백 토큰을 따로 설정할 수 있는지
- WS Studio를 8787에서 내리는 시점
- `목소리 대시보드 →`가 가리키는 화면이 프로토에 없음
- platform DB를 voice DB와 같은 인스턴스에 둘지
