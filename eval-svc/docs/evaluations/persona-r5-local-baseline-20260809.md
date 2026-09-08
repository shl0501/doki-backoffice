# Persona r5 로컬 baseline — 2026-08-09

- 기준 commit: `68b11b0b04e538aebb85be9738515da64099d94a`
- 구현 브랜치: `codex/persona-r5-carryover`
- 전용 워크트리 baseline: `448 passed`, `uv run ruff check .` clean
- 원래 dirty 워크트리 baseline: `499 passed`, `uv run ruff check .` clean
- r4 persona raw SHA-256: `a801be4a9509e3703b578b35752f6dcaa72259b65cfd42ac8cbe5432eb86b9b5`
- r4 renderer와 Ch1/Ch2/Ch3 대표 empty-history prompt wire hash:
  `tests/fixtures/prompt_hashes/legacy-r4.json`

원래 dirty 워크트리의 사용자 변경은 옮기거나 수정하지 않았다.

Task 0 이후에도 r1~r4 persona asset/parser/renderer와 legacy prompt wire는 위 digest/hash와
byte-identical해야 한다.
