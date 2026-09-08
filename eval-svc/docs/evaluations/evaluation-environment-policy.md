# 평가 환경 규약 (evaluation-environment-policy)

- 작성일: 2026-08-17 · 근거: `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md` §11

## 1. 원칙

평가는 서빙과 **다른 환경**에서 돈다. 서빙 DB(`RQC_DATABASE_URL`)와 프로덕션 Langfuse
프로젝트에는 절대 붙지 않는다.

## 2. 규칙

1. 평가 실행은 `.env.eval`을 쓴다 — 자체 Langfuse 프로젝트 키(`environment=evaluation`),
   자체 provider 키·예산. 템플릿은 `.env.eval.example`.
2. `relationship-quest-eval` CLI는 `.env.eval`을 우선 로드하고, 없으면 `.env`를 읽되 stderr에
   경고를 낸다(`relationship_quest_eval.paths.load_evaluation_env`). 강제(없으면 오류)는 별도
   Langfuse 프로젝트가 실제로 생기는 re-pin 사이클에서 켠다.
3. 평가 코드는 `relationship-quest-eval` distribution에만 있고 서빙 이미지에 없다
   (`docker/chat-svc.Dockerfile`, `.dockerignore`). 서빙 `tests/`는 eval을 import하지 않는다
   (`tests/test_hexagonal_boundaries.py::test_serving_tests_do_not_import_evaluation_package`).
4. release-gate artifact의 정본은 `character_eval_release`의 결정(`PROMOTE/HOLD/REJECT` + 사유)이며
   `evaluation-runs/<run>/release-decision.json`으로 기록한다. 소비자(배포 파이프라인)는 후속.

## 3. 레인

| 레인 | 명령 |
|---|---|
| 배포 게이트 | `scripts/gate_serving.sh` (= `uv run ruff check .` + `uv run pytest -q`) |
| 평가 | `scripts/gate_evaluation.sh` (= eval 테스트 + `validate-*` 2개, 네트워크 0) |
| 전체 | `scripts/gate_all.sh` |

live provider 호출은 이 규약과 무관하게 `--execute` + dry-run 예산 확인이 선행된다.
