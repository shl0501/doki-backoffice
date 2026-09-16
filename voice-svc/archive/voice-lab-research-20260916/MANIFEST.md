# Voice Lab 연구 자료 보관 (2026-09-16)

원본 커밋: **`3721603`** (`docs(voice-svc): describe current state and align voice publish and character mapping design`)

Voice Lab을 백오피스 백엔드(Python)로 통합하면서 **운영 코드만 이식**했다. 여기 있는 것은 이식 대상이 아닌
**연구·실험 자료**다: 감정 축 정의와 검증, 임베딩 분류 프로브, 분류 지연·문맥 벤치, 감정 오디오 프로브,
그리고 그 도구들이 읽는 데이터·스크립트·기록 문서. 아래 표의 상대 경로는 이 디렉터리 안의
`voice-lab/…` 경로이자 삭제 전 `voice-svc/voice-lab/…` 경로와 같다. SHA-256은 이동 **전에** 계산하고
이동 **후에** 다시 대조해 43개 전부 일치함을 확인했다.

## 보관 제외 규칙

이 보관 디렉터리는 **어떤 자동 절차에도 포함되지 않는다.** 테스트는 `voice-svc/backoffice/backend/`의
pytest만 돌고 그 `testpaths`는 `tests`뿐이라 여기에 닿지 않는다. 린트는 `pyproject.toml`의
`[tool.ruff] extend-exclude`가 이 경로를 뺀다. 도커 이미지는 둘 다 이 파일들을 받지 않는다 —
백엔드 이미지의 컨텍스트는 `backoffice/backend/`라 애초에 바깥이고, 프론트엔드 이미지의 컨텍스트는
저장소 루트지만 `voice-svc/.dockerignore`가 `archive/`를 막는다. Python 패키지 탐색(`uv_build`,
`module-root = ""`, `module-name = "app"`)도 `app` 하나만 본다. 즉 보관물은 **읽기 전용 기록**이며,
다시 돌리려면 Node 24와 당시 의존성(`voice-lab/package.json`, 삭제됨)을 직접 갖춰야 한다.

## 도구와 지원 모듈의 관계

| 도구 (`voice-lab/tools/`) | 함께 보관한 지원 모듈 |
|---|---|
| `axis-definition-kit.mjs` | `evaluation/analysis/axis-definition.mjs`, `evaluation/analysis/run-evidence.mjs` |
| `build-axis-validation-set.mjs` | `evaluation/analysis/axis-validation.mjs`, `lib/axis-embed-lib.mjs`, `lib/text-embed-client.mjs`, `lib/chat-request-lib.mjs` |
| `label-axis-validation.mjs` | `evaluation/analysis/{axis-label,axis-validation}.mjs`, `lib/chat-request-lib.mjs` |
| `probe-axis-separability.mjs` | `lib/axis-embed-lib.mjs`, `lib/text-embed-client.mjs` |
| `probe-embed-classifier.mjs`, `probe-linear-separability.mjs`, `probe-label-ceiling.mjs` | `evaluation/analysis/{axis-label,embed-classifier,label-ceiling,linear-probe}.mjs`, `lib/{axis-embed-lib,text-embed-client,chat-request-lib}.mjs` |
| `probe-emotion-audio.mjs` | `evaluation/analysis/emotion-audio-probe.mjs`, `py/emotion_embed.py` |
| `build-emotion-reference.mjs` | `lib/emotion-reference.mjs` |
| `build-speaker-calibration.mjs` | (순수 로직은 Python `app/domain/voice/speaker_calibration.py`로 이식됨) |
| `classify-latency-bench.mjs`, `classify-context-bench.mjs` | `lib/{chat-request-lib,vocabulary-client}.mjs`, `assets/bench-scripts/`, `data/classification/` |

### 운영에서도 쓰이던 파일 두 개

- `lib/emotion-reference.mjs` — 연구 도구 `build-emotion-reference.mjs` 말고 운영 `lib/acceptance.mjs`도
  import했다. **그 로직은 이제 `voice-svc/backoffice/backend/app/domain/voice/emotion_reference.py`에 있다.**
  운영 데이터 `data/emotion-reference/emotion-reference.ravdess.json`은 보관하지 않고
  `voice-svc/backoffice/backend/resources/voice/data/emotion-reference/`로 복사했다. 여기 있는
  `emotion-dims-validation.ravdess.json`은 검증 전용이라 보관 쪽이다.
- `evaluation/analysis/axis-validation.mjs` — 운영 `lib/script-lint.mjs`도 import했다. **그 로직은
  `app/domain/voice/script_lint.py`에 있다.** 보관한 이유는 `build-axis-validation-set.mjs`와
  `label-axis-validation.mjs`가 이 모듈 없이는 돌지 않기 때문이다.

JS는 전부 폐기하기로 했으므로 두 파일도 여기 사본으로만 남는다.

## 보관 파일 43개

| 상대 경로 | SHA-256 |
|---|---|
| `voice-lab/assets/bench-scripts/acceptance-news.txt` | `cdcb24a755155d661d2c3d5e64d68555bd66da0c4a9ad66fe424dde40629c965` |
| `voice-lab/assets/bench-scripts/cafe-farewell.txt` | `5b65a487133eca85c7fd971c923901a29c126e5036e28d1df6aafa4d008722b8` |
| `voice-lab/assets/bench-scripts/night-alley.txt` | `80eb9d06f5934d745b7fd7e1f4bc28042d8bade8e6af62b81a7d755ee9572cf1` |
| `voice-lab/assets/bench-scripts/quarrel-reconcile.txt` | `e640ebb44fd63fe3f804ac2e6947698ca85bde0f2109d498a4c2dbbcfd02faf7` |
| `voice-lab/data/axis-validation/ceiling.json` | `052df37ed9c03049b27d2760d28affd72ae0c47f9b10370c63def64b9867880b` |
| `voice-lab/data/axis-validation/draft.json` | `5b27372e07929dc028b1d39f7449e00c1ee9f255802a91a2e6fa093c706feade` |
| `voice-lab/data/axis-validation/embed-probe.json` | `ae8103c5c6add52c826d233ce7f72741ce0415f2395e3ebb9055fa123014da79` |
| `voice-lab/data/axis-validation/labels.blind.json` | `26b32990b177af8420955e8d22d93fd228ac359a6ccbdef71560c2dc23d00cc8` |
| `voice-lab/data/axis-validation/labels.informed.json` | `201b26ee7b676db30de222521bf0e72d9950ccfaf240085828c24229a7f95081` |
| `voice-lab/data/axis-validation/linear-probe.json` | `c86f53363917f07f6fd41f958b442e04a15f638d74abf75c7e557045d6dbc8c3` |
| `voice-lab/data/classification/tagging-samples.md` | `91bf97a489227bb48639921b2016ddf86adc7bc2c60f2c90e320c33320eed75f` |
| `voice-lab/data/emotion-reference/emotion-dims-validation.ravdess.json` | `1c3a39c2cdd2a04be924a182ec7659fb8f7b72fd2ca6d3826d117246e7fa823e` |
| `voice-lab/docs/classification/embedding-design.md` | `657cfefbba2bc1bf4ff2588ad1decd78028b54188e6379df9038aeb110eb09b2` |
| `voice-lab/docs/classification/latency-bench.md` | `e1f2e9e42737d82fee7d2e671019cc2f2ded12d49436bcf08a3b88ce647ad383` |
| `voice-lab/docs/emotion/audio-probe.md` | `1aefb30a9c130bdc49900d2f82bacf0ddf87d5d90440737be418d7bc4840e62b` |
| `voice-lab/docs/emotion/calibration.md` | `bcc7258faef7cc22457c26dd3d5dae4a5680412c85b2b8e6d85aa3432be4d52c` |
| `voice-lab/docs/emotion/reference.md` | `3b2eefa6375cf7a6969553cfa6cd5af006ea7f3a7d7e10cae0757cab956d3ede` |
| `voice-lab/evaluation/analysis/axis-definition.mjs` | `8ba0b41b86e37b882c990aabaf239261af5ebb1dc253aa9a3c77817c5c7321ea` |
| `voice-lab/evaluation/analysis/axis-label.mjs` | `ebe7bf4bf3f4c8d5fa9fe0e27b36eb882bb36bb0e570285b54778869faf77783` |
| `voice-lab/evaluation/analysis/axis-validation.mjs` | `502e2460c75fff12259903086a519ff6aad8c22dc76e07f62e81a99b5acafdca` |
| `voice-lab/evaluation/analysis/embed-classifier.mjs` | `46e91cf37e4a0503538703925ffe50503824c545f74153c2907fd9158d5aa6bf` |
| `voice-lab/evaluation/analysis/emotion-audio-probe.mjs` | `75fbda827228480acc954bda6c09669f44148ad554720dffb5914eded094abee` |
| `voice-lab/evaluation/analysis/label-ceiling.mjs` | `c7fdf89083ef7eb98462990cc08036c8d9597eb669e973aeeb0563d555fb6df6` |
| `voice-lab/evaluation/analysis/linear-probe.mjs` | `ca831847c17b20ea789422abbafc3b700cf76acde8a385892b6bfa8ba53ee1e4` |
| `voice-lab/evaluation/analysis/run-evidence.mjs` | `73441f09536e850d9fddab90cd54b3748dcdb0f9f7ce0c541ed31c079fa43532` |
| `voice-lab/lib/axis-embed-lib.mjs` | `2814a554f60e4e60d7d6175997569b54e4a802f052fa393b85000a42099be477` |
| `voice-lab/lib/chat-request-lib.mjs` | `748c32333aaa39d511f0245a1828dffddf61e924dce0d0f58501c5a9b45e4fdb` |
| `voice-lab/lib/emotion-reference.mjs` | `5cd7b94a74cb59985c9af8619a97f496babba5fd7802b9b8e90b92a64ff60fde` |
| `voice-lab/lib/text-embed-client.mjs` | `251dc5d90b7bf4556b24ba8f6a3ad6301b6e78329b85ae21f6da2d2a78a78cff` |
| `voice-lab/lib/vocabulary-client.mjs` | `075caed927013bf75b0aa5fe0e56bf64a2a2304945ea08bf96c41d0f946f5537` |
| `voice-lab/py/emotion_embed.py` | `f7a97572d228549cd1a58e0d1518821cf6b81a05442016ec46b8a0b6aaf5d837` |
| `voice-lab/tools/axis-definition-kit.mjs` | `bc3e4d13a12054daa8a99f1abec50b65d96de940b92c454f7bd2795a704e5f06` |
| `voice-lab/tools/build-axis-validation-set.mjs` | `9851dd72790fb4600e306dac4042ec7f74dc5b87a1a72bcac5e97c480c46acce` |
| `voice-lab/tools/build-emotion-reference.mjs` | `1cfcc92a2fef5211c5b513ed7e3fdb2946c675481c87a430f22f1bf46626cb99` |
| `voice-lab/tools/build-speaker-calibration.mjs` | `ee0ffadfc8604d9cebca5afcf7b31b15bb466e02ffbadc9e9728ac6df4632937` |
| `voice-lab/tools/classify-context-bench.mjs` | `626f108e3a8d503df36e8b860fbc6a4a7b5be188a19c57af87cefff76148dbe0` |
| `voice-lab/tools/classify-latency-bench.mjs` | `a599519d09c1436fab62da9a74efdeca37bd841d40a5a141860e7f08da8aad53` |
| `voice-lab/tools/label-axis-validation.mjs` | `babeccc0d2342ec2e366e653085fee54060aed02cd72f043f2ae64c530f2d37a` |
| `voice-lab/tools/probe-axis-separability.mjs` | `920efd88d83624f5efab68d7fb9cf103e629b3fe66ab7a701cd390793e729c76` |
| `voice-lab/tools/probe-embed-classifier.mjs` | `8043f973f1bfc7b6fd1f47bb193dfc40970b19f0dfbea5ddd70b2eba695f386b` |
| `voice-lab/tools/probe-emotion-audio.mjs` | `77ca857c8d543d7f2da8e51680ecec77be1e899a997cd53610f84a5b1c3fc45a` |
| `voice-lab/tools/probe-label-ceiling.mjs` | `3d80329a73cb47244411fdd0a1d22191571699a4b5c25508dc95e1406ecfb692` |
| `voice-lab/tools/probe-linear-separability.mjs` | `d14af7e4404c6041d7a354b23ded177e035791d872e2b3cae9255916b0c0f498` |

## 함께 사라진 것

이 도구들의 Node 테스트(`voice-lab/tests/axis-*.test.mjs`, `embed-classifier`, `label-ceiling`,
`linear-probe`, `probe-emotion-audio-lib`)는 보관하지 않고 나머지 JS 테스트와 함께 삭제했다.
`GEMINI_API_KEY`는 이 도구들만 쓰던 값이라 `voice-svc/.env.example`에서 뺐다.
`transformers`(`py/emotion_embed.py` 전용)는 Python 프로젝트 의존성에 넣지 않았다.
