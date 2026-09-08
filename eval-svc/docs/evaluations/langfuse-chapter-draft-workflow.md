# Langfuse Chapter Golden Draft Workflow

## 현재 설정

Chapter Golden 시나리오를 Langfuse UI에서 빠르게 수정하고, 테스트할 때만 새 immutable
repository version으로 가져오는 solo 개발 workflow다.

```text
active authoring draft: relationship-quest/chapter-golden-v4-context-draft
dataset id: cmseo2aat001iad0owytveyob
workflow: solo-chapter-draft-v1
seed: core-first-meeting-chapter-golden 4.0.0
seed manifest: c6ea9516f3e69206a549eed319d23430f4236454a03feb81880ebf219b1a0c5d
active items: 10
input schema: meetingContext 포함
expectedOutput schema: expectedConfirmationPath, expectedCharacterAct 포함
last round-trip verification: 2026-08-04, UNCHANGED

legacy regression draft: relationship-quest/chapter-golden-draft
dataset id: cmseasz5h00flad0csziy8mqq
seed: core-first-meeting-chapter-golden 3.1.0
active items: 5
```

팀 승인, 리뷰 큐, blind review, promotion 상태는 없다. Langfuse draft를 저장하면 곧바로 다음
import 후보가 된다. 다만 실행기는 mutable remote latest를 직접 읽지 않는다. import가 새
repository version을 만든 뒤 그 version을 명시해 실행한다.

## 평소 사용 순서

### 1. Langfuse에서 수정

Langfuse에서 `Datasets`를 열고 `relationship-quest` 폴더의
`chapter-golden-v4-context-draft`를 선택한다.
`Items`에서 scenario item ID를 열어 수정한다.

`input`에서 주로 수정할 값:

- `scenarioId`
- `meetingContext`
- `turns[].intent`
- `turns[].userMessage`
- 필요할 때 `split`, 초기 상태

`expectedOutput`에서 주로 수정할 값:

- `expectation.expectedPassTurnRange`
- `expectation.expectedConfirmationPath`
- `expectation.expectedCharacterAct`
- `expectation.outcome`
- `rubric`
- `labelRationale`

현재 rule·judge가 정한 score, objective event와 blocker 계약을 바꾸면 import의 local Golden
validator가 거부한다. 그런 변경은 먼저 새 rule/judge version을 설계해야 한다.

기존 item 수정에는 metadata를 건드릴 필요가 없다. 새 scenario item을 UI에서 추가할 때도
metadata는 선택 사항이며, `input`과 `expectedOutput`만 schema에 맞게 채우면 된다. item을
archive하면 다음 import에서 제외된다.

### 2. 새 repository version으로 import

```bash
uv run relationship-quest-eval import-langfuse-chapter-draft \
  --base-dataset data/evaluation/core-chapter-golden-v4.0.0 \
  --draft-name relationship-quest/chapter-golden-v4-context-draft \
  --new-version 4.1.0
```

기본 출력은 다음이다.

```text
data/evaluation/core-chapter-golden-v4.1.0/
  manifest.json
  scenarios.jsonl
  langfuse-import.json
```

- remote item이 base와 같으면 `NO_CHANGES`이고 directory를 만들지 않는다.
- 새 version은 `MAJOR.MINOR.PATCH` 형식이어야 한다.
- 같은 output directory가 이미 있으면 중단하며 덮어쓰지 않는다.
- schema, 15턴 연속성, scenario ID 중복, outcome count, ChapterJudge expectation과 모든 pin을
  검증한 뒤에만 directory 이름을 확정한다.
- `langfuse-import.json`에는 draft dataset ID/version, base manifest hash와 content digest를
  남긴다.

### 3. 검증하고 실행

```bash
uv run relationship-quest-eval validate-chapter-dataset \
  --dataset data/evaluation/core-chapter-golden-v4.1.0

uv run relationship-quest-eval run-chapter-live \
  --dataset data/evaluation/core-chapter-golden-v4.1.0 \
  --scenario-id <scenario-id> \
  --bundle core-dating-early-clear-v1 \
  --prompt-label core-dating-early-clear-v1
```

첫 명령은 provider 비용이 없다. 두 번째도 `--execute`를 붙이기 전에는 dry-run이다.

## 최초 게시와 재게시

v4 draft를 최초 게시하거나 비어 있는 동일 계약 dataset을 재개할 때만 사용한다.

```bash
uv run relationship-quest-eval sync-langfuse-chapter-draft \
  --dataset data/evaluation/core-chapter-golden-v4.0.0 \
  --draft-name relationship-quest/chapter-golden-v4-context-draft
```

remote가 seed와 동일하면 `UNCHANGED`다. UI 편집이 하나라도 있으면 local seed로 덮어쓰지 않고
중단한다. 완전히 별개의 실험 draft가 필요할 때만 `--draft-name`으로 새 dataset 이름을 준다.

## 의도적으로 제외한 것

- 팀 승인·검토자 지정
- draft status state machine
- pull request 자동 생성
- blind review packet
- remote draft의 runtime 직접 조회
- 기존 Golden directory 자동 수정
- 자동 version 증가

혼자 빠르게 반복하는 데 필요한 `편집 → 새 version import → 검증`만 유지한다.
