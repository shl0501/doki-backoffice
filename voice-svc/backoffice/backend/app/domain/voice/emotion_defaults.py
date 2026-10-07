"""Default emotion definitions (the classifier's routing evidence) per Voice language.

The runner registers candidates with the emotion *name* only; until 2026-09-26 the definition row
was a placeholder (labels, best_for, avoid_for, default_cues empty) and the product API refused the
publish — every new Voice hit it (4-ai, 1-en). Now ``register_candidates`` fills the row from this
table for the Voice's language, and the screen (Voice › 감정 정의) edits it afterwards.

- ``labels`` and ``default_cues`` are Fish Audio's documented emotion / tone tags
  (https://docs.fish.audio/developer-guide/core-features/emotions — the same words for every
  language, since the tags themselves are English). ``default_cues`` additionally stay inside
  ``LAB_CUES`` (the lab's cue allowlist).
- ``display_name``, ``voice_description``, ``best_for`` and ``avoid_for`` are written in the Voice's
  language: the classifier prompt names that language and the operator reads them on screen.
- The Korean row is the 1-ai definition (2026-08) with the labels aligned to the Fish list.

A language outside the table falls back to English (tags are English anyway) rather than to a
placeholder, so a publish never fails for an empty definition again.
"""

from collections.abc import Mapping
from typing import Any

from app.domain.voice.emotion_map import EMOTION_IDS

# https://docs.fish.audio/developer-guide/core-features/emotions (S2 bracket tags; S1 = parentheses)
FISH_EMOTION_TAGS = frozenset(
    {
        # basic
        "happy", "sad", "angry", "excited", "calm", "nervous", "confident", "surprised",
        "satisfied", "delighted", "scared", "worried", "upset", "frustrated", "depressed",
        "empathetic", "embarrassed", "disgusted", "moved", "proud", "relaxed", "grateful",
        "curious", "sarcastic",
        # advanced
        "disdainful", "unhappy", "anxious", "hysterical", "indifferent", "uncertain", "doubtful",
        "confused", "disappointed", "regretful", "guilty", "ashamed", "jealous", "envious",
        "hopeful", "optimistic", "pessimistic", "nostalgic", "lonely", "bored", "contemptuous",
        "sympathetic", "compassionate", "determined", "resigned",
    }
)  # fmt: skip
FISH_TONE_TAGS = frozenset(
    {"hurried", "shouting", "screaming", "whispering", "soft tone", "emphasis"}
)
FISH_EFFECT_TAGS = frozenset(
    {
        "laughing", "chuckling", "sobbing", "crying loudly", "sighing", "groaning", "panting",
        "gasping", "yawning", "snoring", "clear throat",
    }
)  # fmt: skip
FISH_TAGS = FISH_EMOTION_TAGS | FISH_TONE_TAGS | FISH_EFFECT_TAGS

DEFAULT_DEFINITION_LANGUAGE = "en"

# Tags are language-neutral: one list per emotion, shared by every language below.
_LABELS: dict[str, list[str]] = {
    "neutral": ["neutral", "calm", "relaxed"],
    "sad": ["sad", "lonely", "unhappy", "depressed"],
    "happy": ["happy", "excited", "delighted", "satisfied"],
    "angry": ["angry", "frustrated", "upset", "sarcastic", "determined"],
    "anxious": ["nervous", "anxious", "worried", "scared", "confused", "embarrassed"],
    "affectionate": ["empathetic", "grateful", "moved", "compassionate", "sympathetic"],
    "wistful": ["disappointed", "regretful", "nostalgic", "resigned"],
}
_DEFAULT_CUES: dict[str, list[str]] = {
    "neutral": ["calm"],
    "sad": ["sad"],
    "happy": ["happy"],
    "angry": ["angry"],
    "anxious": ["nervous"],
    "affectionate": ["empathetic", "soft tone"],
    "wistful": ["disappointed"],
}

_TEXT: dict[str, dict[str, dict[str, Any]]] = {
    "ko": {
        "neutral": {
            "display_name": "중립",
            "voice_description": (
                "캐릭터의 기준 음색. 일상 대화와 감정 변화가 크지 않은 문장에 사용한다. "
                "화자 임베딩 검증을 통과한 동일 성우 프로필이다."
            ),
            "best_for": ["일상 대화", "설명", "차분한 독백"],
            "avoid_for": ["격한 분노", "오열", "비명"],
        },
        "sad": {
            "display_name": "슬픔",
            "voice_description": (
                "슬픔, 외로움, 후회, 낮은 에너지 연기에 강한 동일 성우 프로필이다."
            ),
            "best_for": ["슬픔", "외로움", "후회", "조용한 고백"],
            "avoid_for": ["활기찬 환호", "강한 분노", "장난"],
        },
        "happy": {
            "display_name": "기쁨",
            "voice_description": (
                "밝고 높은 에너지, 설렘, 장난기 있는 연기에 강한 동일 성우 프로필이다."
            ),
            "best_for": ["기쁨", "설렘", "장난", "흥분"],
            "avoid_for": ["침울한 독백", "위협", "절망"],
        },
        "angry": {
            "display_name": "화남",
            "voice_description": (
                "분노, 답답함, 대립, 단호한 추궁 연기에 강한 동일 성우 프로필이다."
            ),
            "best_for": ["분노", "짜증", "대립", "추궁"],
            "avoid_for": ["평온한 설명", "다정한 위로"],
        },
        "anxious": {
            "display_name": "걱정·불안",
            "voice_description": (
                "긴장, 걱정, 불안, 두려움, 당황한 연기에 강한 동일 성우 프로필이다."
            ),
            "best_for": ["걱정", "불안", "긴장", "두려움", "당황"],
            "avoid_for": ["자신만만한 선언", "느긋한 잡담"],
        },
        "affectionate": {
            "display_name": "애정",
            "voice_description": (
                "밝은 온기가 실린 애정 표현 성우 — 웃음기 있는 호감, 고백, 감사, 안도에 강한 "
                "동일 성우 프로필이다."
            ),
            "best_for": ["애정 표현", "밝은 호감", "친밀한 고백", "따뜻한 감사", "안도"],
            "avoid_for": ["격한 분노", "사무적인 설명", "비명"],
        },
        "wistful": {
            "display_name": "아쉬움",
            "voice_description": (
                "밝은 아쉬움 성우 — 무겁게 가라앉는 미련이 아니라, 밝은 기운이 남아 있는 아쉬움, "
                "서운함, 한 끗 차이의 미련 연기에 강한 동일 성우 프로필이다. 깊은 슬픔·오열은 "
                "슬픔 프로필이 담당한다."
            ),
            "best_for": ["밝은 아쉬움", "가벼운 서운함", "미련", "머뭇거리는 고백"],
            "avoid_for": ["오열", "환호", "강한 분노"],
        },
    },
    "en": {
        "neutral": {
            "display_name": "Neutral",
            "voice_description": (
                "The character's baseline timbre. Used for everyday conversation and lines without "
                "much emotional movement. The same-speaker profile that passed the speaker "
                "embedding check."
            ),
            "best_for": ["everyday conversation", "explanations", "calm monologue"],
            "avoid_for": ["intense anger", "wailing", "screaming"],
        },
        "sad": {
            "display_name": "Sad",
            "voice_description": (
                "The same speaker, strongest at sadness, "
                "loneliness, regret and low-energy delivery."
            ),
            "best_for": ["sadness", "loneliness", "regret", "quiet confession"],
            "avoid_for": ["cheerful cheering", "strong anger", "playful teasing"],
        },
        "happy": {
            "display_name": "Happy",
            "voice_description": (
                "The same speaker, strongest at bright high-energy delivery, excitement and "
                "playfulness."
            ),
            "best_for": ["joy", "excitement", "playfulness", "thrill"],
            "avoid_for": ["gloomy monologue", "threats", "despair"],
        },
        "angry": {
            "display_name": "Angry",
            "voice_description": (
                "The same speaker, strongest at anger, exasperation, confrontation and firm "
                "interrogation."
            ),
            "best_for": ["anger", "irritation", "confrontation", "interrogation"],
            "avoid_for": ["calm explanation", "tender comfort"],
        },
        "anxious": {
            "display_name": "Anxious",
            "voice_description": (
                "The same speaker, strongest at tension, "
                "worry, unease, fear and flustered delivery."
            ),
            "best_for": ["worry", "unease", "tension", "fear", "fluster"],
            "avoid_for": ["confident declarations", "relaxed small talk"],
        },
        "affectionate": {
            "display_name": "Affectionate",
            "voice_description": (
                "Affection with bright warmth — the same speaker, strongest at smiling fondness, "
                "confessions, gratitude and relief."
            ),
            "best_for": [
                "expressions of affection",
                "bright fondness",
                "intimate confession",
                "warm gratitude",
                "relief",
            ],
            "avoid_for": ["intense anger", "businesslike explanation", "screaming"],
        },
        "wistful": {
            "display_name": "Wistful",
            "voice_description": (
                "Bright wistfulness — not heavy lingering "
                "regret but wistfulness with light still in "
                "it: mild disappointment, a near miss, a hesitant confession. Deep sorrow and "
                "wailing belong to the sad profile."
            ),
            "best_for": [
                "bright wistfulness",
                "mild disappointment",
                "lingering regret",
                "hesitant confession",
            ],
            "avoid_for": ["wailing", "cheering", "strong anger"],
        },
    },
    "ja": {
        "neutral": {
            "display_name": "ニュートラル",
            "voice_description": (
                "キャラクターの基準となる声色。日常会話や感情の起伏が小さいセリフに使う。"
                "話者埋め込み検証を通過した同一話者プロファイル。"
            ),
            "best_for": ["日常会話", "説明", "落ち着いた独白"],
            "avoid_for": ["激しい怒り", "号泣", "悲鳴"],
        },
        "sad": {
            "display_name": "悲しみ",
            "voice_description": (
                "悲しみ、寂しさ、後悔、低いエネルギーの演技に強い同一話者プロファイル。"
            ),
            "best_for": ["悲しみ", "寂しさ", "後悔", "静かな告白"],
            "avoid_for": ["元気な歓声", "強い怒り", "ふざけ"],
        },
        "happy": {
            "display_name": "喜び",
            "voice_description": (
                "明るく高いエネルギー、ときめき、遊び心のある演技に強い同一話者プロファイル。"
            ),
            "best_for": ["喜び", "ときめき", "遊び心", "興奮"],
            "avoid_for": ["沈んだ独白", "脅し", "絶望"],
        },
        "angry": {
            "display_name": "怒り",
            "voice_description": (
                "怒り、もどかしさ、対立、きっぱりとした問い詰めの演技に強い同一話者プロファイル。"
            ),
            "best_for": ["怒り", "苛立ち", "対立", "問い詰め"],
            "avoid_for": ["穏やかな説明", "優しい慰め"],
        },
        "anxious": {
            "display_name": "心配・不安",
            "voice_description": (
                "緊張、心配、不安、恐れ、うろたえた演技に強い同一話者プロファイル。"
            ),
            "best_for": ["心配", "不安", "緊張", "恐れ", "うろたえ"],
            "avoid_for": ["自信満々の宣言", "のんびりした雑談"],
        },
        "affectionate": {
            "display_name": "愛情",
            "voice_description": (
                "明るい温もりを帯びた愛情表現 — 笑みを含んだ好意、告白、感謝、安堵に強い"
                "同一話者プロファイル。"
            ),
            "best_for": ["愛情表現", "明るい好意", "親密な告白", "温かい感謝", "安堵"],
            "avoid_for": ["激しい怒り", "事務的な説明", "悲鳴"],
        },
        "wistful": {
            "display_name": "切なさ",
            "voice_description": (
                "明るい切なさ — 重く沈む未練ではなく、明るさの残る名残惜しさ、寂しさ、"
                "あと一歩の未練を演じるのに強い同一話者プロファイル。深い悲しみ・号泣は悲しみ"
                "プロファイルが担当する。"
            ),
            "best_for": ["明るい名残惜しさ", "軽い寂しさ", "未練", "ためらいがちな告白"],
            "avoid_for": ["号泣", "歓声", "強い怒り"],
        },
    },
    "hi": {
        "neutral": {
            "display_name": "तटस्थ",
            "voice_description": (
                "पात्र की सामान्य आवाज़। रोज़मर्रा की बातचीत और कम भावनात्मक बदलाव वाले "
                "वाक्यों के लिए उपयुक्त। वक्ता की पहचान की जाँच में सफल उसी वक्ता की आवाज़।"
            ),
            "best_for": ["रोज़मर्रा की बातचीत", "समझाना", "शांत एकालाप"],
            "avoid_for": ["तीव्र गुस्सा", "बिलखना", "चीखना"],
        },
        "sad": {
            "display_name": "उदासी",
            "voice_description": (
                "उदासी, अकेलेपन, पछतावे और धीमी, कम ऊर्जा वाली अभिव्यक्ति में प्रभावी उसी वक्ता की आवाज़।"
            ),
            "best_for": ["उदासी", "अकेलापन", "पछतावा", "धीमे स्वर में दिल की बात"],
            "avoid_for": ["खुशी से जयकार", "तीव्र गुस्सा", "मज़ाक"],
        },
        "happy": {
            "display_name": "खुशी",
            "voice_description": (
                "उल्लास, उत्साह और चंचलता की जीवंत, ऊर्जावान अभिव्यक्ति में प्रभावी उसी वक्ता की आवाज़।"
            ),
            "best_for": ["खुशी", "उत्साह", "चंचलता", "रोमांच"],
            "avoid_for": ["उदास एकालाप", "धमकी", "निराशा"],
        },
        "angry": {
            "display_name": "गुस्सा",
            "voice_description": (
                "गुस्से, झुंझलाहट, टकराव और दृढ़ता से जवाब माँगने की अभिव्यक्ति में प्रभावी उसी वक्ता की आवाज़।"
            ),
            "best_for": ["गुस्सा", "चिड़चिड़ापन", "टकराव", "जवाब माँगना"],
            "avoid_for": ["शांत ढंग से समझाना", "कोमल सांत्वना"],
        },
        "anxious": {
            "display_name": "चिंता और बेचैनी",
            "voice_description": (
                "तनाव, चिंता, बेचैनी, डर और घबराहट की अभिव्यक्ति में प्रभावी उसी वक्ता की आवाज़।"
            ),
            "best_for": ["चिंता", "बेचैनी", "तनाव", "डर", "घबराहट"],
            "avoid_for": ["आत्मविश्वास भरी घोषणा", "आराम से गपशप"],
        },
        "affectionate": {
            "display_name": "स्नेह",
            "voice_description": (
                "उजली गर्मजोशी वाला स्नेह। मुस्कान भरे लगाव, प्रेम के इज़हार, आभार और राहत "
                "की अभिव्यक्ति में प्रभावी उसी वक्ता की आवाज़।"
            ),
            "best_for": ["स्नेह जताना", "खुशदिल लगाव", "निजी प्रेम का इज़हार", "हार्दिक आभार", "राहत"],
            "avoid_for": ["तीव्र गुस्सा", "औपचारिक विवरण", "चीखना"],
        },
        "wistful": {
            "display_name": "कसक",
            "voice_description": (
                "हल्की उजली कसक। भारी पछतावे के बजाय उम्मीद के साथ रह गई चाह, हल्की निराशा "
                "और झिझक भरे इज़हार में प्रभावी उसी वक्ता की आवाज़। गहरा दुख और बिलखना "
                "उदासी की आवाज़ के लिए हैं।"
            ),
            "best_for": ["हल्की कसक", "हल्की निराशा", "अधूरी चाह", "झिझक भरा इज़हार"],
            "avoid_for": ["बिलखना", "जयकार", "तीव्र गुस्सा"],
        },
    },
}

DEFINITION_LANGUAGES = tuple(_TEXT)


def default_emotion_definition(language: Any, emotion: str) -> dict[str, Any] | None:
    """The default definition for ``emotion`` in ``language`` (English for other languages), or
    ``None`` for an emotion outside the lab's seven — that one stays a name-only placeholder."""

    if emotion not in _LABELS:
        return None
    texts = _TEXT.get(
        language if isinstance(language, str) else "", _TEXT[DEFAULT_DEFINITION_LANGUAGE]
    )
    text = texts[emotion]
    return {
        "display_name": text["display_name"],
        "voice_description": text["voice_description"],
        "labels": list(_LABELS[emotion]),
        "best_for": list(text["best_for"]),
        "avoid_for": list(text["avoid_for"]),
        "default_cues": list(_DEFAULT_CUES[emotion]),
    }


def default_emotion_definitions(language: Any) -> Mapping[str, dict[str, Any]]:
    """All seven defaults for a language, keyed by emotion id."""

    return {
        emotion: definition
        for emotion in EMOTION_IDS
        if (definition := default_emotion_definition(language, emotion)) is not None
    }
