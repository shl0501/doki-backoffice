"""The four pipeline stages, in order.

Source: voice-lab/generation/stages/{10-calibration,20-design-base,30-emotion-loop,40-finalize}.mjs
"""

from collections.abc import Awaitable, Callable
from typing import Any

from app.generation.stages import calibration, design_base, emotion_loop, finalize

STAGE_RUNNERS: dict[str, Callable[[Any], Awaitable[Any]]] = {
    "calibration": calibration.run,
    "design-base": design_base.run,
    "emotion-loop": emotion_loop.run,
    "finalize": finalize.run,
}

__all__ = ["STAGE_RUNNERS", "calibration", "design_base", "emotion_loop", "finalize"]
