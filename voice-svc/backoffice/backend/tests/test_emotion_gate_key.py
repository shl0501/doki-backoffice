"""The emotion gate's neutral-reference cache key must tell Korean sentences apart."""

from app.generation.stages.emotion_loop import neutral_reference_key

A = "아니, 내 말은 그게 아니라니까 왜 자꾸 그러는 거야! 끝까지 듣고 나서 얘기하라고, 제발!"
B = (
    "너 지금 나한테 거짓말했지! 그 여자 집에서 나오는 거 내가 봤어! "
    "내 눈으로 봤다고, 뭐라고 변명할 거야!"
)


def test_two_korean_sentences_get_two_keys_and_the_same_sentence_gets_one() -> None:
    # safe_file_id alone turned both into underscores of length 48 — one shared file.
    assert neutral_reference_key(A) != neutral_reference_key(B)
    assert neutral_reference_key(A) == neutral_reference_key(A)


def test_the_key_is_a_safe_file_name_with_a_readable_prefix() -> None:
    key = neutral_reference_key("[calm] Hello there, how are you doing today my friend?")
    prefix, digest = key.rsplit("-", 1)
    assert len(digest) == 16 and all(ch in "0123456789abcdef" for ch in digest)
    assert prefix.startswith("_calm__Hello") and len(prefix) <= 16
