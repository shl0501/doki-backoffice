# 공통 규칙 (모든 화면 파일이 따른다)

## 출력 규칙
- 파일 위치: `C:\Users\ghrbs\Desktop\새 폴더 (2)\새 폴더\screens\<번호>-<이름>.html`
- 와이어프레임 전용: 색상·그라데이션·그림자·아이콘 라이브러리·이미지·JS 금지. `C:\Users\ghrbs\Desktop\새 폴더 (2)\새 폴더\wireframe.css`의 클래스만 사용 (반드시 먼저 읽을 것). `<link rel="stylesheet" href="../wireframe.css">`.
- inline style은 grid 컬럼/너비/높이 조정에만 최소 사용. 아이콘은 `.ph.icon`, 이미지는 `.ph.img`, 차트는 `.chart`(막대 목업) 또는 `.ph.chart`, 오디오는 `.audio`/`.wave`, 영상은 `.thumb`/`.frames`.
- 언어: 한국어 UI/설명. 현실적인 샘플 데이터.
- 문서 구조:
  1. `<div class="doc">` → `.doc-header`(h1 "화면 NN · 제목", 한 줄 목적, 소속 서비스 표기 `<span class="role">platform|voice|chat|video</span>`) + `.doc-nav`(`../index.html` 및 #v1~#v5 링크)
  2. `.spec` 블록: h2 "구성요소 정의" 표 [구성요소 | 역할 | 필수 | 상태/규칙 | 최소 역할] + 화면 특성에 맞는 보조 표 1~2개(상태 정의/컬럼 정의/전이 규칙 등). 마지막에 "연동 API/서비스" 표 [동작 | 호출 대상(서비스) | 비고].
  3. `.variant` × 5: `.variant-head`(`.num` V1..V5, h3 제목, p 차이 설명) → `.frame` > `.frame-bar`(`<i></i>`×3 + `<span>URL</span>`) > `.screen`.
- 5개 변형은 **배치·레이아웃·구성요소 조합**이 서로 달라야 한다(테마는 동일). 최소 하나는 오버레이(드로어/모달) 상태, 최소 하나는 편집/선택/오류 같은 "상태"를 보여준다.
- 분량 ~450-650줄. `<script>` 없음. 완료 시 경로만 반환.

## 핵심 도메인 모델 — 캐릭터가 상위 개념이다
**캐릭터(Character)**가 1급 객체이고, 채팅·목소리·영상은 캐릭터의 세 가지 면(facet)이다.
```
캐릭터 (platform 소유: id, 이름, 상태 초안/검수/공개/비공개, 담당자, 버전)
 ├ 채팅 면 (chat 서비스)  : 페르소나·시스템 프롬프트·버전, 모델 설정, 테스트 대화
 ├ 목소리 면 (voice 서비스): 이 캐릭터가 쓰는 Voice(api-svc `character.voice_id`), 감정 7축 현역 모델, Studio 세션, 런/평가, 생성 잡
 └ 영상 면 (video 서비스) : 아바타·템플릿, 렌더 잡, 산출물
```
- 캐릭터 1 : 음성 묶음 0..1, 묶음 1 : 언어별 Voice N — 연결은 api-svc `character.voice_id` → `character_voice`(묶음) → `character_voice_language`(언어 → Voice UUID)가 정본이다(api-svc ADR-0025). 운영자는 backoffice api-svc 어드민 `/api/v1/admin/character-voices`로 묶음과 언어 행(`PUT /{id}/languages/{language} {voiceId}`)을 만들고, 캐릭터의 `voiceId`(묶음 id 또는 null)로 묶음을 연결한다. 통화는 계정 콘텐츠 언어(`member.content_locale`, api-svc ADR-0023)의 행으로 열리고, 그 언어 행이 없거나 묶음이 null이면 통화가 409로 거절된다(자막 폴백 없음). **Voice는 캐릭터에 귀속되지 않는 독립 원장 객체이고 언어 하나짜리 모델**이다 — 유일 제약이 없어 여러 묶음이 같은 Voice를 쓸 수 있고, "소속 캐릭터"나 "미배정" 상태가 없다. Voice 교체는 묶음의 언어 행만 바꾸며 Voice 상태는 변하지 않는다. 쓰는 캐릭터가 있는 Voice(어느 언어 행이든)는 retire(서비스 중지)가 막히고 그 캐릭터를 알려 준다.
- 캐릭터 1 : 아바타 1(현역) + 템플릿 n.
- 모든 운영 객체(런·생성 잡·렌더 잡·대화 세션·신고)는 `character_id`를 갖고, 목록에 "캐릭터" 컬럼/필터가 있다.
- **캐릭터 공개 게이트**: 채팅 프롬프트 검수 ✓ + 목소리 성우 approved·active ✓ + 영상 아바타 승인 ✓ 셋이 모두 충족돼야 공개. 캐릭터 상세 개요에 면별 준비도(readiness) 체크리스트가 있다.
- 내비게이션은 두 축이다: **캐릭터 축**(캐릭터 목록 → 캐릭터 상세 → 면 탭: 개요/채팅/목소리/영상/운영 이력)과 **서비스 운영 축**(서비스별 큐·모니터링 — 런 카탈로그, 생성 잡, 렌더 잡, 모더레이션, 비용). 같은 데이터를 두 입구에서 본다.

## 서비스 토폴로지 (MSA)
공통 프론트 하나가 서비스별 백엔드를 직접 호출한다 (BFF 없음). 인증은 platform이 발급한 JWT, 서비스는 JWKS로 검증.
- **platform** — 계정·세션·역할·서비스 레지스트리(`/config.json`)·감사 로그·회원(일반 API)·통합 대시보드
- **chat** — AI 캐릭터 챗: 캐릭터(페르소나/프롬프트/버전), 대화 세션·로그, 모더레이션(신고/필터), 모델·비용
- **voice** — 목소리: Voice 제작 원장(제작 단계 전이·감정별 현역 모델, 완성본은 백오피스 API가 제품 API backoffice 면에 publish·retire — 캐릭터 연결은 갖지 않음), 제작실 Studio(대본→줄별 감정 분류→TTS 테이크), 런 카탈로그(A/B·실시간)·블라인드 평가·채점, 생성 잡(큐·러너·클립 검토)
- **video** — 영상: 아바타/템플릿 에셋, 렌더 잡 큐, 산출물 검수·배포
역할: `viewer < operator < admin` (읽기 / 쓰기·과금 / 파괴). 화면은 규칙을 복사하지 않고 서버가 준 403 문장·`allowed_*`를 그대로 띄운다. 과금이 생기는 동작은 버튼 라벨에 횟수/대상을 명시한다("감정 분석 (OpenAI 12회)").

## 전역 내비게이션 (확정 — `_DECISIONS.md`, 상세는 `_COMMON_SECTIONS.md`)
```
.shell
 ├ .sidebar (240px, 접힘 56px) — 레일·서비스 탭·svc-switch 없음
 │   ├ .brand (staging/dev면 .badge.dash)
 │   ├ 캐릭터 그룹: <a>캐릭터</a> 한 줄 (+ 상세 진입 시 "현재: 루나 ▾" 한 줄)
 │   ├ 플랫폼 운영 / 채팅 운영 / 목소리 운영 / 영상 운영 — 접기 그룹(기본 접힘), 헤더에 아이콘+health 점
 │   └ .sidebar-foot 이름·.role (사용자 메뉴는 여기에만) + 접기
 └ .main
     ├ .topbar 52px: 좌 브레드크럼 / 우 .health ×4 — 검색·알림·역할 배지·아바타 없음
     └ .content (목록 무제한 / 폼 .content.narrow 920px)
```
- 메뉴 항목은 텍스트만, 카운트 배지 없음, 2뎁스 없음(블라인드 평가·채점·클립 검토는 화면 내 탭).
- 권한 없는 항목은 `.nav a.locked` + 필요 역할 표기. 서비스 다운이면 그룹 헤더 점·상단바 점·면 탭·본문 alert 동시 반영(2단계 정상/다운).
- 상세는 페이지 이동, 드로어는 빠른 편집/등록 폼에만. 확인 모달은 파괴/과금 동작에만.
- 페이지 헤더: 주요 1 + 보조 ≤3(초과 ⋯), 상세 메타는 상태 배지 + id만.
- 필터·탭은 URL 쿼리 보존. 목록은 필 탭(건수) + 필터 바 병행.

## 메뉴 트리 (사이드바 내용)
- **캐릭터**: 캐릭터 (목록) → [캐릭터 상세: 본문 상단 면 탭 개요 · 채팅 · 목소리 · 영상 · 운영 이력]
- **플랫폼 운영**: 대시보드 / 회원 / 운영자·역할 / 서비스 레지스트리 / 감사 로그 / 설정
- **채팅 운영**: 대화 세션 / 모더레이션 / 모델·비용
- **목소리 운영**: 성우 원장 / 제작실(Studio) / 런 카탈로그 / 생성 잡 / 운영 큐
- **영상 운영**: 아바타·템플릿 / 렌더 잡 / 산출물
브레드크럼은 진입 경로 유지: 캐릭터 축 "캐릭터 / 루나 / 목소리 / job_7f39", 서비스 축 "목소리 운영 / 생성 잡 / job_7f39". 헤더에 반대 축 보조 링크.

## voice 도메인 어휘 (실제 계약 기반)
- 성우 제작 단계(stage): draft 초안 → review_pending 검수 대기 → reviewing 검수 중 → verified 검증 완료 → approved 승인됨 | rejected 반려됨 (건너뛰기 불가, 서버의 `allowed_stages`로만 이동)
- 성우 가용성(status): created 미공개 / active 서비스 중 / inactive 내림
- 감정 축 7개: 중립, 기쁨, 슬픔, 분노, 걱정, 불안, 애정 — 감정별 현역(serving) 모델 버전 지정
- 모델 버전 삭제 셋(독립 버튼 3개): 기록(DB, 재생성 가능) / Fish 원격 모델(복구 불가, 과금 1회) / 음원(지연 집행 202)
- 런(run) kind: batch_ab(평가 대상) / realtime. 블라인드 평가 기준 5: 감정 적합·동일 인물·자연스러움·발음·과장 없음. 채점: 화자 cosine(T_op 기준선) AND 억양 위반 0
- 생성 잡 status: queued 대기 중 / running 실행 중 / awaiting_user 사람 대기 / needs_attention 확인 필요 / failed / cancelled / done. 단계: calibration → design-base → emotion-loop → finalize. 러너 하트비트 30초 초과 시 "러너 오프라인" 배너. config_set은 러너가 신고한 것만. 클립 검토: 기본 승인, 미결정만 표시, 제외/추가 샘플링(resample).
- Studio: 대본 입력 → 줄별 카드(번호·대사·감정 select·강도·테이크 목록 `.take`) → 전체 만들기(force) / 줄 재생성 / 진단(접힘) / 분류 전략(full·accum-last)·처리 큐(fast)
