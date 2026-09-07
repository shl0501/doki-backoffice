# Upstream Main Reconciliation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 최신 원격 main의 스키마와 런타임 계약을 보존하면서, 검토를 마친 캐릭터 저작·승인·부분 발행 기능을 안전하게 통합한다.

**Architecture:** api-svc의 공유 DB 스키마와 chat-svc의 Runtime/Content/Admin 마이그레이션은 각각 해당 원격 main을 기준으로 한다. backoffice는 스키마 소유자가 아니라 그 계약을 따르는 writer이며, 발행과 서비스 활성화는 계속 분리한다. 기존 기능 브랜치에 upstream을 통합하되, 텍스트 충돌과 충돌 표시 없이 생기는 동작 차이를 별도로 검증한다.

**Tech Stack:** Git merge-tree, Python 3.12, uv, FastAPI, SQLAlchemy 2.x, Alembic, PostgreSQL 16, pytest, Ruff.

**Spec:** `docs/superpowers/specs/2026-09-05-chat-authoring-control-plane-design.md` 및 2026-09-07 사용자 지시: “디비 스키마의 변경과 같은 부분은 원격이 맞다.” 아래 `Authority and Decision Boundary`가 이번 통합의 추가 기준이다.

**Status:** 2026-09-07 로컬 통합 실행 승인을 받았다. 실행 직전 세 원격 main SHA가 아래 표와 동일함을 다시 확인했다. 별도 질문에 사용자가 “완화도 포함한다”라고 답하여 Task 4의 3+1 저작 강제 완화도 승인됐다. 아래 분석 결과는 실행 전 기록이며, 실제 통합·검증 결과는 별도 인수 기록에 남긴다. 운영 DB 변경과 push는 승인 범위에 포함되지 않는다.

## Global Constraints

- chat-svc RDS의 스키마 및 Alembic 이력은 계속 chat-svc 저장소가 소유한다.
- 부분 수정 시에도 독자가 항상 완전하고 일관된 불변 릴리스 스냅샷을 읽게 한다.
- 로컬 저작 에이전트의 OAuth 토큰이나 실행 책임을 백오피스에 들이지 않는다.
- 기존 admin RBAC, 감사 로그, 멱등성, 검수 및 장애 복구 성질을 유지한다.
- 발행과 동시에 플랫폼 캐릭터를 자동 활성화하지 않는다. 음성·미디어 준비 상태는 별도 수명주기를 가진다.
- 원격에 존재하는 migration은 수정·삭제·재번호 부여하지 않는다. 로컬의 미배포 저작 migration만 원격 head 뒤로 이동한다.
- `api-svc`의 삭제된 admin writer와 `chat-svc`의 폐기된 playthrough 상태를 복원하지 않는다.
- 운영 RDS migration, destructive cutover, seed 적용, 서비스 활성화와 원격 push는 이 계획의 로컬 구현 승인에 포함되지 않는다.
- `git merge -X ours/theirs`로 일괄 선택하지 않는다. 각 파일의 권위와 두 쪽의 의미를 확인한다.
- 기존 작업 브랜치, 원본 checkout의 사용자 변경, 다른 작업의 worktree·Docker 자원을 보존한다.

---

## Checked Revisions and Reproduction

2026-09-07 확인 결과다. api-svc와 backoffice는 `git fetch --no-tags origin main:refs/remotes/origin/main`으로 갱신했다. chat-svc는 `git ls-remote origin refs/heads/main`으로 기존 `origin/main`과 실제 원격 SHA가 같음을 확인했다.

| 저장소 | 기능 브랜치 HEAD | 원격 main | merge base | 기능만 / 원격만 커밋 | 텍스트 충돌 파일 |
| --- | --- | --- | --- | --- | --- |
| backoffice | `ff931a2f21892883a9b946da1593d360d2d12331` | `6a0c302d2f7d9cda9bc6530947a8cfd8b0ec7fdd` | `dd1ab9fe8d0d054d5e77a0835c326ae19f90ef82` | 51 / 1 | 0개다. |
| api-svc | `3e052e29d4b9988cce336f93e5301ab60461268a` | `081318552892af9198577ad392787548a63af131` | `3482a6beb03aa037130db11a4806147f4db106a5` | 3 / 55 | 3개다. |
| chat-svc: 연동 의존성 | `d0e37412513399272fbc9da54ce9f5cddd857e1c` | `861e4d8a55e2dcc49086effa0952b8220eb02c91` | `e0e45192b262211366facf15cb73c79e88422965` | 11 / 21 | 23개다. |

작업 위치는 다음과 같다.

```text
BO=/Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice
API=/Users/johnhuh619/projects/api-svc/.worktrees/chat-authoring-audit
CHAT=/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane
```

브랜치와 index를 변경하지 않은 진단 명령은 다음과 같다.

```bash
git merge-base HEAD origin/main
git rev-list --left-right --count HEAD...origin/main
git merge-tree --write-tree --messages --name-only HEAD origin/main
```

가상 tree는 BO `d3fd0323d7a498fc7b8676d75d8a193ab34c5396`, API `13a759d668db9b28a76abda4605d568aec4b56a7`, CHAT `6899f82f5bfe28b0a936c3033182585f96751676`이다. API/CHAT tree에는 미해결 충돌 내용이 포함되므로 실행·배포 산출물로 사용하지 않는다.

## Findings

### 1. api-svc: 삭제된 동기화 코드를 되살리면 안 된다

실제 충돌은 다음 세 파일이다.

| 파일 | 충돌 | 해결 기준 |
| --- | --- | --- |
| `app/services/character/chapter_sync.py` | 로컬 수정 / 원격 삭제다. | 원격 삭제를 유지한다. 동기화 구현은 backoffice에만 남긴다. |
| `docs/character-onboarding.md` | 본문 충돌이다. | 원격의 모든 UID를 플랫폼 원장에 두는 계약을 유지한다. 로컬의 “trailing FREE_CHAT UID는 chat-svc가 발급하고 플랫폼에는 저장하지 않는다”는 설명은 폐기한다. |
| `llmwiki/log.md` | 양쪽 유지보수 기록이 충돌한다. | 원격 S3 정리 기록과 로컬의 삭제된 scratch 링크 정리 기록을 모두 보존한다. |

Git 충돌에는 나오지 않는 `tests/services/character/test_chapter_sync.py`도 처리해야 한다. 로컬 선행 커밋 `b86b9d3`이 추가한 테스트이며, 원격에서 삭제한 모듈을 import한다. 이를 함께 제거하고 동일 책임의 backoffice 테스트를 유지한다. 이번 저작 작업이 API에 직접 추가한 변경은 `3e052e2`의 문서 메타데이터 정리이며, 앞선 두 커밋은 기능 브랜치의 기존 기반이었다.

### 2. 원격 플랫폼 스키마와 backoffice 모델 사본이 다르다

api-svc의 단일 head는 `056_chapter_contract_relax`다. 다음 이력은 원격 그대로 유지한다.

```text
052_chatting_history_occurred_at
  -> 052_character_chapter_mode
  -> 053_opening_audio_cdn_rehost
  -> 054_character_chat_enabled
  -> 055_member_chapter_settlement
  -> 056_chapter_contract_relax
```

두 `052` 파일은 이름만 보고 합치거나 재번호 부여하지 않는다. 실제 revision/down_revision은 직렬이며, 모든 revision ID는 `varchar(32)`에 맞아야 한다.

| 대상 | 원격의 기준 | backoffice에서 할 일 |
| --- | --- | --- |
| `character.chat_enabled` | Boolean NOT NULL, DB 기본값 false다. | 누락된 모델 필드, 관리 DTO, 명시적 변경 및 응답을 추가한다. |
| `character_chapter` | `(mode = 'FREE_CHAT') = (turn_limit IS NULL)` 제약이다. | 원격 BO 모델을 유지한다. 1~3/4번 이상 및 번호별 단계 CHECK를 되살리지 않는다. |
| `chatting_history.occurred_at` | nullable timestamp와 복합 index가 추가됐다. | 공유 모델 사본의 컬럼·index를 맞춘다. |
| `payment.member_id` | nullable이며 FK는 `ON DELETE SET NULL`이다. | 예전 CASCADE/NOT NULL 사본과 `Member.payments`의 delete-orphan 관계를 수정한다. |
| `payment.created_at` | NOT NULL timestamp, server default `now()`다. | 누락된 필드를 복제한다. |
| `voice.voice_set` | 레거시 이름과 달리 값은 영구 voice UUID다. | 오래된 “보이스 세트 이름” 주석·운영 안내를 갱신한다. |
| `member_chapter_settlement` | api-svc가 run 단위 정산 멱등성을 소유한다. | backoffice로 정산 로직이나 쓰기 권한을 복제하지 않는다. |

backoffice는 API 전체 모델의 완전한 복제본이 아니다. API에만 있는 consent/system/terms/settlement 모델을 무조건 복사하거나 `models/__init__.py`를 통째로 덮어쓰지 않는다. 공유한 테이블·관계의 계약만 맞추고, 필요한 import의 닫힘을 검증한다. `chat_stream_turn.py`의 enum 위치 차이는 DB 스키마 차이가 아니므로 이번 통합을 이유로 서비스 코드까지 일괄 복사하지 않는다.

### 3. chatReady와 실제 채팅 활성화가 분리됐다

api-svc 원격 `availability.chat_allowed()`는 `Character.chat_enabled`만 읽는다. 기존 backoffice는 그 컬럼을 모르며, `isActive=true`만 바꾼다. 따라서 기존 9단계 시나리오가 성공해도 실제 제품 채팅은 열리지 않을 수 있다.

`chatReady`는 발행·동기화 준비 진단으로 남기고 `chatEnabled`는 명시적인 제품 제공 상태로 구분한다. sync 성공이 `chat_enabled`를 자동 변경해서는 안 된다. 새 캐릭터는 `isActive=false`, `chatEnabled=false`로 시작하고, 승인된 별도 활성화 요청이 두 값을 명시한다.

메모리 내 읽기 전용 진단 결과는 다음과 같다. 원격 parser를 현재 환경에서 로드했으며 DB에는 접속하지 않았다.

```json
{"remote_parser_accepts_chapters": 1, "existing_backoffice_chatReady": false, "backoffice_character_has_chat_enabled": false}
```

같은 1번 `CHAPTER/DATING/turnLimit=8` 원장을 기존 저작 `_validate_ledger_shape()`에 주면 `PLATFORM_LEDGER_MISMATCH`가 발생한다. 이는 Git의 자동 병합 성공이 동작 호환성을 보장하지 않는다는 증거다. 해당 편성을 저작 정책에서도 허용할지는 아래 정책 경계에서 별도로 결정한다.

### 4. chat-svc migration은 조용히 두 head가 된다

가상 병합 tree에서 migration AST를 대조한 실제 결과는 다음과 같다.

```json
{"virtual_merged_heads": ["0004_authoring_workspace", "0006_drop_quest_playthroughs"]}
```

원격의 `0004_run_owner_columns`는 run에 user/character 소유자를 내리고, `0005_release_playthrough_writes`는 playthrough 쓰기 의무를 풀며, `0006_drop_quest_playthroughs`는 그 테이블과 컬럼을 제거한다. 원격 Runtime 모델·소유권·run 계보가 우선이다.

로컬 저작 migration은 아직 운영 배포하지 않았다는 기존 인수 기록을 전제로 `0007_authoring_workspace`로 이동하고 `down_revision = "0006_drop_quest_playthroughs"`로 연결한다. 원격 `0001`~`0006`을 수정하거나 없는 테이블을 되살리지 않는다. 다른 환경에 기존 `0004_authoring_workspace`가 적용된 증거가 발견되면 이 재번호 방식을 중단하고 별도의 forward migration 경로를 설계한다. 운영 DB에 임의 stamp/reset/downgrade를 하지 않는다.

backoffice의 schema fence, compose, tests, runbook도 같은 `0007`을 기대하게 해야 한다. playthrough 삭제를 취소해서 기존 restore/canary 테스트를 통과시키면 안 된다.

### 5. 새 runtime 계약을 기준으로 인수를 다시 해야 한다

원격 chat-svc는 playthrough 대신 run의 소유자와 `carryover_from_run_id`로 계보를 유지한다. 플랫폼은 진행 상태와 PASS 정산을 소유하며, `unlockedChapterUid`를 읽지 않는다. 원격의 authored opening 및 생성 opening 계약, 배포 설정 변경도 유지한다.

기존 인수는 backoffice 플랫폼 관리 API + SQLite + chat HTTP/PG를 실행했지만, 독립 제품 api-svc의 실제 `chat_allowed()`는 실행하지 않았다. 새 인수에는 같은 플랫폼 DB를 읽는 제품 api-svc 검증을 추가한다. 기존 결과의 307/2457/85/254 테스트 수를 새 tree의 성공 증거로 재사용하지 않는다.

## Authority and Decision Boundary

1. **확정:** DB schema/migration과 기존 원격 런타임 동작을 로컬 코드 때문에 되돌리지 않는다. 이 규칙은 사용자 지시로 확정됐다.
2. **확정:** UID 고정, 전체 불변 release, 부분 발행, 독립 검수, 감사·멱등성, 별도 활성화와 웹 제외는 유지한다.
3. **추가 확인을 요청한 저작 정책:** 원격 schema/sync의 가변 편성을 저작 검증에도 허용할지 질문했다. 권장안은 “3+1은 기본 템플릿일 뿐, 검증은 실제 원장 전체를 따른다”이다. 답변 전에는 기존 승인 spec 4·9절의 3+1 강제 정책을 자동 폐기하지 않는다. 아래 Task 4는 승인 후에만 실행한다. 승인되지 않으면 고정 정책을 명시적인 저작 오류로 유지하고, DB 제약·제품 runtime에는 전파하지 않는다.
4. **원격 내부 문서 불일치:** api-svc의 `docs/character-onboarding.md`는 아직 journey가 진행의 정본이라고 설명하지만, 최신 코드와 `ADR-0017`은 api-svc의 정산 원장을 기준으로 한다. 해당 문서를 통째로 원격 선택한 것만으로 마무리하지 않고 현재 코드·새 ADR에 맞게 정정한다.
5. **슬롯 생성 주체 불일치:** `ADR-0017` 8절은 seed가 슬롯을 만들고 backoffice는 내용만 쓴다고 설명하지만, 원격 BO의 `create_character()`와 원격 API 온보딩은 BO의 UID·슬롯 발급을 유지한다. 이번 계획에서는 현재 동작과 기존 사용자 요구를 보존하며 슬롯 생성 API를 임의 삭제하지 않는다. 문서 불일치를 기록하고, seed 전용으로 전환하는 별도 권한 변경은 수행하지 않는다.

## Execution Order

Task 1(API 통합) → Task 2(CHAT schema/runtime 통합) → Task 3(BO 모델·활성화 통합) → Task 4(승인된 경우 저작 정책 정합화) → Task 5(연동 인수) → Task 6(문서·최종 리뷰) 순서다. 세 저장소에 걸친 하나의 호환성 작업이므로 스키마만 먼저 배포하고 구버전 writer를 계속 실행하는 식으로 쪼개지 않는다.

### Task 1: Preserve upstream API and resolve obsolete local admin changes

**Files:**
- Delete: `API/app/services/character/chapter_sync.py`, `API/tests/services/character/test_chapter_sync.py`.
- Resolve: `API/docs/character-onboarding.md`, `API/llmwiki/log.md`.
- Preserve: `API/llmwiki/raw/2026-07-15-chat-v1-1-bubble-split-task-1.md`의 메타데이터 링크 정리.
- Test: `API/tests/migrations/test_clean_rollout_chain.py`, `API/tests/test_character_chapter_model.py`, `API/tests/test_character_availability.py`, `API/tests/services/test_apply_settlement.py`.

**Interfaces:** 원격 `056_chapter_contract_relax`, `Character.chat_enabled`, `availability.chat_allowed()`와 settlement 소유권을 그대로 제공한다. standalone API에는 admin sync 서비스를 제공하지 않는다.

- [ ] 실행 승인을 받은 뒤 `using-git-worktrees`로 격리된 작업 위치를 확인한다. 세 기능 HEAD와 원격 SHA가 위 표에서 바뀌면 먼저 차이를 재조사한다. 기존 원본 main worktree를 전환하거나 강제 초기화하지 않는다.
- [ ] API 기능 브랜치에 고정된 원격 SHA를 `git merge --no-commit --no-ff 081318552892af9198577ad392787548a63af131`로 통합한다. 충돌이 예상되므로 명령의 nonzero exit를 자동 실패 복구 명령으로 연결하지 않는다.
- [ ] 위 세 충돌을 표의 기준으로 해결하고, 함께 남은 obsolete 테스트도 삭제한다. 새 회귀 테스트에 다음을 추가한다.

```python
from pathlib import Path

def test_admin_chapter_writer_stays_retired():
    root = Path(__file__).resolve().parents[2]
    assert not (root / "app/services/character/chapter_sync.py").exists()
    assert not (root / "tests/services/character/test_chapter_sync.py").exists()
```

- [ ] `uv run pytest -q tests/migrations/test_clean_rollout_chain.py tests/test_character_chapter_model.py tests/test_character_availability.py tests/services/test_apply_settlement.py`를 실행한다. migration 단일 head, revision 길이, 원격 정산·활성화 계약이 모두 통과해야 한다.
- [ ] `git diff 0813185 -- alembic app/models app/services/character`가 원격 schema/서비스를 되돌리지 않는지 확인한다. 불필요한 old sync 변경은 없어야 한다.
- [ ] wiki 충돌 근거와 정리 기록을 보존하고 `uv run python scripts/llmwiki validate`, `uv run python scripts/sync-agent-skills --check`를 실행한 뒤 scoped merge commit을 만든다. push는 하지 않는다.

### Task 2: Reconcile chat runtime and append the authoring schema

**Files:**
- Rename/modify: `CHAT/migrations/versions/0004_authoring_workspace.py` → `CHAT/migrations/versions/0007_authoring_workspace.py`.
- Preserve upstream: `CHAT/migrations/versions/0001_initial_schema.py`부터 `0006_drop_quest_playthroughs.py`까지, `CHAT/src/relationship_quest_chat/adapters/storage/postgres/schema.py`, `repository.py`, `application/journey.py`, `application/chapter_close.py`.
- Resolve: `CHAT/scripts/db_ops/canary_reset.py`, `scripts/chat_restore_smoke.sh`, `tests/test_canary_reset.py`, `tests/test_fresh_migration_path.py`, `tests/test_authoring_schema_migration.py`, `tests/test_restore_smoke_script.py`.
- Retain retirement: `CHAT/tests/test_admin_surface_retired.py`, `src/relationship_quest_chat/admin/` 삭제, admin/content-publish 배포 진입점 제거.
- Update paired consumers: `BO/chat-svc/app/config.py`, `app/db/schema.py`, `docker-compose.yml`, `tests/test_health.py`, `tests/test_deployment_contract.py`, `tests/test_schema_contract.py`.

**Interfaces:** 단일 head `0007_authoring_workspace`, 기존 5개 authoring 테이블과 수정자·증거·promotion pin을 제공한다. Runtime에는 원격 run 소유자·계보 스키마만 남고 `quest_playthroughs`나 `chapter_runs.playthrough_id`를 다시 만들지 않는다.

- [ ] CHAT 기능 브랜치에 `git merge --no-commit --no-ff 861e4d8a55e2dcc49086effa0952b8220eb02c91`을 실행한다. 아래 `Chat Conflict Map`대로 충돌을 처리한다.
- [ ] 실제 migration graph가 두 head인 상태에서 단일 head 회귀가 실패함을 먼저 기록한다. 격리된 migration fixture가 기대할 최종 graph를 명시한다.

```python
from alembic.config import Config
from alembic.script import ScriptDirectory

def test_authoring_follows_remote_runtime_head():
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    assert scripts.get_heads() == ["0007_authoring_workspace"]
    assert scripts.get_revision("0007_authoring_workspace").down_revision == (
        "0006_drop_quest_playthroughs"
    )
    assert all(len(item.revision) <= 32 for item in scripts.walk_revisions())
```

- [ ] 로컬 미배포 파일만 이동하고 다음 migration header로 바꾼다. upgrade/downgrade의 Admin 변경 내용은 그대로 유지한다.

```python
revision = "0007_authoring_workspace"
down_revision = "0006_drop_quest_playthroughs"
branch_labels = None
depends_on = None
```

- [ ] BO의 `expected_alembic_revision`, `CHAT_SCHEMA_CONTRACT_REVISION`, compose의 `EXPECTED_ALEMBIC_REVISION`을 `0007_authoring_workspace`로 맞춘다. `rg -n '0004_authoring_workspace'`로 활성 설정·테스트·런북의 잔존을 확인하되 역사적 인수 기록은 바꾸지 않는다.
- [ ] canary/restore 도구는 원격 run-owner 모델을 기준으로 수정하되 BO 추출 브랜치의 `scripts/db_ops/` 위치를 유지한다. 삭제된 admin API 테스트는 부활시키지 않고, 원격의 스키마 불변식 검증만 적절한 runtime/schema 테스트로 옮긴다.
- [ ] `uv run alembic heads`, `uv run pytest -q tests/test_admin_surface_retired.py tests/test_canary_reset.py tests/test_restore_smoke_script.py`를 실행한다. 이어서 기존 `scripts/gate_postgres.sh`의 localhost 전용 지원 경로로 빈 DB→head, 0006→0007, 0007→0006→0007을 검증한다. 마지막 경로는 버릴 수 있는 fixture에서만 실행한다.
- [ ] 원격의 `tests/test_fresh_migration_path.py` metadata drift 비교를 유지한다. CHECK/FK/부분 index는 실제 위반 행 거부 테스트도 유지한다. 권한 분리와 살아 있는 run의 snapshot 보존이 통과한 뒤 CHAT 및 BO의 paired 변경을 각각 커밋한다.

### Task 3: Align backoffice platform models and explicit activation

**Files:**
- Merge upstream: BO main의 5개 변경 파일을 그대로 통합한다.
- Modify: `BO/api-svc/app/models/character/character.py`, `models/chatting/chatting_history.py`, `models/credit/payment.py`, `models/member/member.py`, `models/media/voice.py`.
- Modify: `BO/api-svc/app/api/schemas/admin.py`, `api/routes/admin.py`, `services/character/ledger.py`, `services/character/availability.py`.
- Test: `BO/api-svc/tests/test_character_ledger.py`, `tests/test_character_chapter_api.py`, `tests/test_character_chapter_sync.py`, `tests/routes/test_admin.py`.
- Create: `BO/api-svc/tests/test_platform_schema_alignment.py`.

**Interfaces:** 생성 기본값은 `isActive=false`, `chatEnabled=false`다. `chatReady`는 콘텐츠 준비 진단이고 `chatEnabled`는 실제 제공 상태다. 동기화 호출은 두 활성화 값을 바꾸지 않는다. 기존 `PATCH /api/v1/admin/characters/{id}`에서 명시적으로 채팅을 켜거나 끈다.

- [ ] `git merge --no-commit --no-ff 6a0c302d2f7d9cda9bc6530947a8cfd8b0ec7fdd`를 실행한다. 자동 병합된 `test_character_ledger.py`가 새 relaxed CHECK와 새 저작 UID 조회 테스트를 모두 포함하는지 확인한다.
- [ ] 누락 모델에 대한 RED를 먼저 추가한다.

```python
from sqlalchemy import inspect
from app.models.character.character import Character
from app.models.chatting.chatting_history import ChattingHistory
from app.models.credit.payment import Payment

def test_shared_platform_columns_follow_remote_schema():
    character = inspect(Character).local_table
    assert character.c.chat_enabled.nullable is False
    assert str(character.c.chat_enabled.server_default.arg) == "false"
    history = inspect(ChattingHistory).local_table
    assert history.c.occurred_at.nullable is True
    assert "ix_chatting_history_room_occurred_id" in {i.name for i in history.indexes}
    payment = inspect(Payment).local_table
    assert payment.c.member_id.nullable is True
    assert next(iter(payment.c.member_id.foreign_keys)).ondelete == "SET NULL"
    assert payment.c.created_at.nullable is False
```

- [ ] 공유 모델을 원격 API와 맞춘다. `Member.payments`는 `passive_deletes=True`를 사용하며, 기존 consent 미복제 상태를 이유로 관련 모델 전체를 끌어오지 않는다. 잘못된 voice 이름 설명을 UUID 설명으로 바꾼다.
- [ ] `AdminCharacterCreate`에는 `chat_enabled: bool = Field(default=False, alias="chatEnabled")`, `AdminCharacterUpdate`에는 `chat_enabled: bool | None = Field(default=None, alias="chatEnabled")`를 추가한다. 응답과 `_MUTABLE_FIELDS`에도 반영한다. PATCH에서 필드 누락은 보존, 명시적 false는 비활성화, 명시적 null은 422다.
- [ ] 기존 `client`, `db`, `admin_pw` fixture를 사용해 다음 동작을 실제 route와 재조회로 검증한다: 새 캐릭터 false/false, sync 뒤에도 false/false, 준비된 상태에서 명시적 true/true, 미준비 활성화 422와 전체 rollback, 이미 활성인 캐릭터 수정 시 최종 상태 재검증, 명시적 `chatEnabled=false`는 즉시 차단 가능해야 한다. true/true 활성화에 실패했다고 무관한 메타데이터만 commit해서는 안 된다.
- [ ] readiness를 고정된 사본 배열의 모양으로 제품 runtime에 다시 연결하지 않는다. 관리 API의 `chatReady`와 활성화 전 검증은 UID·현재 catalog·리비전 완전성을 확인한다. Task 4를 승인하지 않은 경우 3+1 제한은 저작 정책 계층에만 남긴다.
- [ ] `uv run pytest -q tests/test_platform_schema_alignment.py tests/test_character_ledger.py tests/test_character_chapter_api.py tests/test_character_chapter_sync.py tests/routes/test_admin.py`를 실행한다. 원격 API migration으로 만든 disposable PG에서도 공유 모델의 타입·nullable·default·FK·index를 대조한 뒤 커밋한다.

### Task 4: Align authoring layout policy, only if the user approves

**승인 경계:** 이번 분석 중 요청한 저작 정책 질문에 “원격 기준으로 저작 검증도 맞춘다”는 답변을 받은 경우 실행한다. 답변이 없거나 기존 정책 유지가 선택되면 이 태스크를 생략하고 이유를 인수 문서에 명시한다. 나머지 schema/runtime 통합에는 영향을 주지 않는다.

**Files:**
- Modify: `BO/chat-svc/app/services/validation.py`, `canonical_content.py`, `git_source_validation.py`, 필요한 `revisions.py`의 구조 검사.
- Test: `BO/chat-svc/tests/test_pack_validation.py`, `test_evidence_gate.py`, `test_import_git_authoring.py`, `test_revisions.py`, `test_overlay_publisher_pg.py`.

**Interfaces:** 원장 전체의 실제 순서와 UID 집합을 보존한다. progression/free-chat 집합은 배열의 앞 3개/나머지가 아니라 `turn_limit` 유무로 결정한다. `mode`는 그 값과 일치해야 한다. 기존 3+1은 기본 생성 템플릿으로만 남는다.

- [ ] 다음 저수준 RED와 실제 revision→validation 경로의 동일 사례를 작성한다. 저수준 함수만 통과시키고 종료하지 않는다.

```python
from uuid import uuid4
from app.domain.authoring import AuthoringLedger, ChapterSlot
from app.services.validation import _validate_ledger_shape

def test_ledger_shape_does_not_encode_editorial_positions():
    slots = (
        ChapterSlot(1, uuid4(), "CHAPTER", "DATING", 8, None),
        ChapterSlot(2, uuid4(), "FREE_CHAT", "ACQUAINTANCE", None, None),
    )
    ledger = AuthoringLedger(1, uuid4(), False, False, slots)
    _validate_ledger_shape(ledger)
```

- [ ] `ValidationReport.from_dict`, `_validate_ledger_shape`, `_validate_pack`의 `bound_uids[:3]` 의미, `FULL_JOURNEY`의 길이 3, importer의 `_STAGE_INDEX` 및 3개 prefix 가정을 함께 제거한다. 집합 계산의 기준은 다음과 같다.

```python
progression = tuple(slot.chapter_uid for slot in slots if slot.turn_limit is not None)
free_chat = tuple(slot.chapter_uid for slot in slots if slot.turn_limit is None)
```

- [ ] `canonical_content.validate_chapter_definition()`의 `slot_index`에 따라 targetStage/terminal action/router를 선택하는 계약을 실제 chapter 내용 기반으로 바꾼다. 알려진 enum, gate·assessment 부재, 참조 UID, 전사 predecessor 닫힘 검증은 유지한다. runtime에 mode 기반 분기나 새로운 순번별 단계 표를 넣지 않는다.
- [ ] FULL_JOURNEY는 실제 progression UID 전체를 순서대로 검증한다. FREE_CHAT 증거는 해당 챕터의 실제 background 전체를 요구한다. 진행 챕터가 없는 편성에는 존재하지 않는 여정 증거를 만들지 말고 실제 free-chat background 증거를 요구한다. 데이터가 가변적이라는 이유로 증거·독립 승인 gate를 생략하지 않는다.
- [ ] 기존 3+1, 1개 진행 챕터, 4개 진행 챕터, 다른 entryStage, 여러 FREE_CHAT, FREE_CHAT-only 및 mode/turnLimit 불일치·중복 UID·순번 누락·누락 증거 사례를 검증한다. 단일 챕터 수정의 비대상 membership 보존도 real PG에서 반복한다.
- [ ] 전체 저작 테스트와 PG overlay/import 검증이 통과한 뒤 정책 변경을 별도 커밋한다. 기존 승인 evidence를 자동 재승인하거나 현재 release를 다시 쓰지 않는다.

### Task 5: Re-run acceptance through the new runtime and product gate

**Files:**
- Modify: `BO/chat-svc/tests/test_control_plane_acceptance_pg.py`, `tests/release_fixture_support.py`, `scripts/run_control_plane_acceptance.py`, `BO/api-svc/tests/acceptance_platform_server.py`.
- Modify/test as required by opening compatibility: `BO/chat-svc/app/services/validation.py`, `tests/test_pack_validation.py`.
- Retain upstream tests: `CHAT/tests/test_run_content_snapshot.py`, `test_cross_chapter_carryover.py`, `test_session_opening_generation.py`, `test_authored_opening.py`.

**Interfaces:** 검증 runner는 BO 관리 API, 최신 chat runtime, 최신 제품 API gate를 서로 분리된 Python 프로세스로 실행한다. 두 `app` 패키지의 import가 섞이지 않게 한다. 제품 API와 BO 관리 API는 같은 disposable platform database를 사용한다.

- [ ] 새 runtime이 요구하는 opening을 canonical validator에서도 검증한다. authored opening이 있으면 이를 사용하고, 없으면 chapter opening block 또는 shared frame opening block이 있어야 한다. 셋 다 없으면 발행 전에 거부한다. acceptance에는 실제 authored opening을 넣어 외부 provider 없이 새 경로를 실행한다.
- [ ] 기존 9단계를 유지하면서 다음 관찰을 추가한다.

```python
assert created["isActive"] is False
assert created["chatEnabled"] is False
assert after_sync["chatEnabled"] is False
assert after_explicit_activation["chatEnabled"] is True
assert runtime_pin_after_restart == initial_release_id
assert new_head_release_id == chapter_release_id
```

- [ ] 같은 platform DB를 읽는 독립 API 프로세스에서 실제 `availability.chat_allowed(db, character_id)`를 호출해 활성화 전 false, 후 true를 확인한다. 단순 응답 DTO만 보고 제품 채팅이 열린 것으로 판정하지 않는다.
- [ ] run의 release pin과 carryover 계보를 원격 run-owner 모델로 확인한다. `quest_playthroughs`나 `playthrough_id`를 fixture에 다시 만들지 않는다. 기존 session 재개와 새 챕터 catalog 조회를 모두 확인한다.
- [ ] writer 권한 분리, 0007 시작 fence, 수정자·감사 transaction rollback, 독립 검수, exact-head 충돌, 동일 키 replay, 부분 발행, platform sync 실패 후 재시도, 명시적 활성화를 다시 검증한다. 감사 건수는 실제 새 action에 맞춰 계산하며 이전 32라는 숫자에 억지로 맞추지 않는다.
- [ ] 다음 명령을 각 루트에서 실행한다. PG 테스트는 지원되는 localhost fixture와 모든 required opt-in을 사용하며 skip을 성공으로 세지 않는다.

```bash
# BO/chat-svc
uv run pytest -q
uv run ruff check .
uv run python scripts/run_control_plane_acceptance.py --runtime-repo /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane
# BO/api-svc
uv run pytest -q
# API
uv run pytest -q
uv run python scripts/llmwiki validate
uv run python scripts/sync-agent-skills --check
# CHAT
uv run pytest -q
uv run ruff check .
./scripts/gate_postgres.sh
```

- [ ] runner가 실제 제품 API gate까지 포함하도록 확장된 것을 확인하고, 별도 BO 전체 PG lane도 실행한다. 새 인수 기록에는 commit SHA, 명령, pass/skip, schema head, synthetic evidence 구분, cleanup 결과를 남긴다.

### Task 6: Resolve documentation conflicts and review the integrated branches

**Files:**
- BO: `docs/contracts/character-apis.md`, `docs/runbooks/character-onboarding.md`, `chat-svc/docs/release-runbook.md`, `chat-svc/docs/acceptance-report.md`, `chat-svc/README.md`, `chat-svc/tests/test_docs_contract.py`.
- API: `docs/character-onboarding.md`, `llmwiki/log.md`, 필요한 contradiction raw/index 기록.
- CHAT: 아래 `Chat Conflict Map`의 문서, `tests/test_chat_svc_contract_docs.py`.

**Interfaces:** 운영 문서는 `chatReady`, `chatEnabled`, `isActive`를 구분하고 새 schema head와 run-based 계보를 설명한다. 과거 인수 결과는 역사 기록으로 유지하며 새 통합 결과를 별도 항목으로 추가한다.

- [ ] 원격 내부 문서 충돌을 현재 코드·ADR-0017과 대조해 표시한다. 슬롯 생성 주체의 모순은 임의 구현 변경으로 해결하지 않고 명시적으로 남긴다. API wiki 작성 시 repository policy를 따른다.
- [ ] 채팅 활성화 요청 예제를 `{"isActive": true, "chatEnabled": true}`로 갱신하고, sync가 chatEnabled를 바꾸지 않음을 설명한다. 저작 정책은 Task 4의 실제 승인·실행 여부에 맞춰 기록한다.
- [ ] CHAT 문서는 원격 런타임 변화와 로컬 admin 추출을 함께 반영한다. 제거된 admin 배포 역할이나 playthrough 복구를 현재 운영 절차로 되살리지 않는다.
- [ ] `uv run pytest -q tests/test_docs_contract.py`(BO/chat), `uv run pytest -q tests/test_chat_svc_contract_docs.py`(CHAT), API wiki/skill 정책 및 세 repo의 `git diff --check`를 실행한다.
- [ ] 통합 전체 diff에 대해 spec compliance와 code quality 리뷰를 받는다. 특히 원격 schema 불변, 두 head 부재, 실제 제품 gate, 부분 발행 pin, 삭제한 writer의 부활 여부를 확인한다.
- [ ] 테스트와 리뷰가 통과하면 세 브랜치의 새 SHA와 운영 선행 조건을 보고한다. main 병합·push·PR 생성은 별도 승인 전에는 실행하지 않는다.

## Chat Conflict Map

가상 병합에서 충돌한 23개 파일을 빠짐없이 분류했다.

| 분류 | 파일 | 해결 방법 |
| --- | --- | --- |
| 실행 지침 | `CLAUDE.md`, `README.md` | 원격 run/정산/opening 계약을 유지하고 admin 저작은 BO로 연결한다. |
| 배포·스키마 문서 | `docs/deployment/chat-svc-admin-content-api.md`, `chat-svc-docker.md`, `chat-svc-internal-api.html`, `chat-svc-internal-api.md`, `chat-svc-schema.html`, `chat-svc-schema.md` | 원격 Runtime schema와 API 삭제를 유지하고 BO writer 및 0007 head를 설명한다. |
| 운영 문서 | `docs/runbooks/agent-character-onboarding.md`, `character-chapter-uid-cutover.md`, `chat-db-backup-restore.md`, `chat-svc-alerts.md`, `chat-svc-deploy-rollback.md`, `local-admin-api.md` | run 계보·백업 복구는 원격 기준, 저작·발행 경계는 BO 기준으로 합친다. |
| 운영 도구 | `scripts/chat_restore_smoke.sh`, `scripts/db_ops/canary_reset.py` | 원격 run-owner 스키마에 맞추고 저장소 전용 도구 위치를 유지한다. |
| 폐기 admin 테스트 | `tests/test_admin_deployment_contract.py`, `tests/test_admin_postgres_repository.py` | 삭제를 유지한다. 원격 변경의 유효한 스키마 회귀는 runtime/schema 테스트로 이관한다. |
| 저작 migration 테스트 | `tests/test_authoring_schema_migration.py` | 로컬 authoring 검증은 보존하고 0007 직렬 migration을 검증한다. 원격이 삭제한 옛 테스트를 이름만 바꿔 부활시키는 방식은 사용하지 않는다. |
| 운영·문서·fresh-schema 테스트 | `tests/test_canary_reset.py`, `tests/test_chat_svc_contract_docs.py`, `tests/test_fresh_migration_path.py`, `tests/test_restore_smoke_script.py` | 원격 metadata drift/위반 행 검증과 BO 추출의 권한·진입점 제거 검증을 모두 유지한다. |

## Self-review and Completion Criteria

- 원격 DB 권위를 Task 1~3에서 보존한다. 고정 3+1 저작 정책 변경은 자동 승인된 것으로 취급하지 않는다.
- 기존 저작·독립 검수·부분 발행·복구·권한 분리는 Task 4~5의 회귀 대상으로 유지한다.
- api-svc의 3개 충돌과 숨은 obsolete 테스트, CHAT의 23개 충돌을 각각 명시했다. BO의 자동 병합은 전체 호환성 승인이 아니다.
- 최신 원격 코드와 불일치하는 문서는 Task 6에서 추적한다. schema.sql/erd.html의 오래된 009 기준 설명을 최신 migration보다 우선하지 않는다.
- 실행 시작 시 원격 SHA가 달라졌거나 미배포 전제가 깨지면 계획을 재검토한다. 운영 DB를 조사하지 않았으므로 실제 적용 revision은 이 문서가 보증하지 않는다.
- 이번 분석에는 실제 merged-tree 전체 테스트나 운영 검증 결과가 없다. 가상 병합과 명시된 read-only 진단 결과만 확정 사실이다.

## Execution Amendment: Upstream Opening Retirement

위 분석 시점의 기준과 완료 이력은 그대로 보존한다. Task 4 검토 중 원격 `main`을 다시 조회한 결과, 세 저장소에 오프닝의 옛 저장 위치를 제거하는 커밋이 각각 하나씩 추가되었다. 사용자가 승인한 최신 원격 통합 및 원격 스키마 우선 원칙에 따라, Task 5 시작 시 아래 변경을 추가 통합한 뒤 인수 검증을 실행한다. 새 제품 정책이나 운영 DB 작업을 추가하는 변경은 아니다.

| 저장소 | 새 원격 기준 | 추가 변경 |
| --- | --- | --- |
| API | `e82a2bf1b3f5f5800d3a33b8b780ea4877fb2ae2` | `057_drop_stage_opening_columns`를 추가하고 CharacterStage의 옛 opening 컬럼, 카탈로그 필드, seed 재호스팅 경로를 제거한다. |
| BO | `365f4a071a7bc56b406fa6efc75232a54c462dc6` | API의 CharacterStage 모델 변경을 그대로 반영한다. |
| CHAT | `db0a32f93f5117dbf6e43828893660d8c510cfef` | 사용하지 않던 요청·서비스 인자 `openingLine`/`opening_line`을 제거한다. 첫 대사의 정본은 계속 챕터 콘텐츠다. |

세 변경은 현재 통합 브랜치에 대한 `git merge-tree --write-tree`에서 모두 충돌 없이 병합되었다. 이 가상 병합 결과를 실제 동작 검증으로 간주하지 않는다.

### Task 5 Additional Steps

- [ ] 기존 Task 5 작업 전에 각 저장소의 현재 HEAD를 별도 BASE로 기록하고, 위 커밋을 `git merge --no-commit --no-ff <SHA>`로 병합한다. 기존 로컬 admin 추출, 검수·부분 발행, 가변 편성, 활성화 변경을 보존한다.
- [ ] 신규 공유 모델 회귀를 먼저 실패시키고, 병합 후 두 CharacterStage 모델에 `opening_line`, `opening_audio_url`, `opening_audio_line`이 없음을 확인한다. API의 057과 기존 migration 이력은 수정하지 않는다.
- [ ] 실제 API migration으로 만든 PostgreSQL 16에서 최종 head가 `057_drop_stage_opening_columns`이며 세 컬럼이 제거되었음을 확인한다. 이전 056 기반 검증은 역사 기록으로 보존하고 최종 검증을 대신하지 않게 한다.
- [ ] 인수 요청에서 폐기된 `openingLine`을 보내지 않는다. 오프닝은 새 authored 콘텐츠에 포함하고 세 가지 오프닝 공급 경로의 검증을 유지한다. 구 HTTP 호출자 필드 무시 호환은 원격 코드 그대로 보존한다.
- [ ] Task 5 전체 테스트, 제품 gate, PostgreSQL 및 정책 검증은 이 추가 통합 뒤의 코드로 실행한다. 리뷰 패키지는 BO뿐 아니라 API·CHAT의 각 BASE부터 최종 HEAD까지 모두 포함한다.
- [ ] Task 6 운영 문서는 플랫폼 head를 `057_drop_stage_opening_columns`, CHAT head를 `0007_authoring_workspace`로 기록한다. 057 downgrade는 컬럼만 복구하며 삭제된 값을 복구하지 못한다는 원격 계약을 명시하고, 실제 운영 migration·seed·서비스 활성화는 계속 별도 승인 대상으로 둔다.
