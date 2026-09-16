# 수치 대조용 원본 스크립트 (legacy oracles)

`app.ml`의 화자 임베딩·운율 측정이 JS 시절과 같은 숫자를 내는지 확인하려고, 폐기된 Node 트리의 Python
서브프로세스 스크립트를 **바이트 그대로** 복사해 둔 것이다. 테스트 전용이며 제품 코드는 import하지 않는다.

- 출처 커밋: `3721603`
- 원본 경로: `voice-svc/voice-lab/py/` (Task 7에서 삭제)
- 복사 시점: 2026-09-16, 삭제 직전

| 파일 | SHA-256 | 원본 |
|---|---|---|
| `speaker_embed.py` | `25eb363fcc11183209d847ffd08acbedb0a4e511c432071cb99645f7b94159ff` | `voice-lab/py/speaker_embed.py` |
| `prosody_check.py` | `662a2229f13a020b3a0242f6b73d665317c00a9bc303e8dc9899200b956d21e7` | `voice-lab/py/prosody_check.py` |

`tests/ml_support.py`의 `load_legacy()`가 경로로 읽어들인다(모듈 import가 아니라 `spec_from_file_location`).
**수정하지 않는다** — 고치면 대조의 의미가 사라진다. 두 파일은 `ml` extra(torch·speechbrain·parselmouth)가
설치된 환경에서만 실행되며, 없으면 해당 테스트가 skip된다.

같은 디렉터리에 있던 `emotion_embed.py`는 연구 도구 `probe-emotion-audio` 전용이라 여기 대신
`voice-svc/archive/voice-lab-research-20260916/voice-lab/py/emotion_embed.py`로 보관했다.
`requirements.txt`·`setup-venv.ps1`은 옛 venv 부트스트랩이라 남기지 않았다(`uv sync --extra ml`이 대신한다).
