"""Combined-turn (dialogue + assessment + objective offer) Core runtime, kept for the
historical evaluation runners (`relationship_quest_eval.live`,
`relationship_quest_eval.chapter_live`) and Golden v1~v4 regression material. It ships
only in the `relationship-quest-eval` distribution; serving packages under
`relationship_quest_chat` must not import it — `tests/test_hexagonal_boundaries.py`
locks that."""
