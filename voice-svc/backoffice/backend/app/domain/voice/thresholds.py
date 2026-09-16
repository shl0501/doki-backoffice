"""Speaker-identity operating threshold T_op and language re-anchoring (pure).

Source: voice-lab/lib/threshold.mjs. Formulas: voice-lab/docs/emotion/calibration.md §8.
"""

from collections.abc import Callable, Mapping
from typing import Any

from ._js import js_max, to_fixed, to_number

_MASK = 0xFFFFFFFF


def operational_threshold(
    calibration: Mapping[str, Any], *, margin: float, sigma_mult: float
) -> float:
    """T_op = max(threshold_eer + margin, mu_diff + sigma_mult * sigma_diff)."""

    by_margin = calibration["threshold_eer"] + margin
    by_sigma = calibration["diff"]["mean"] + sigma_mult * calibration["diff"]["std"]
    return js_max([by_margin, by_sigma])


def reanchor_threshold(
    *,
    t_op: float,
    calibration: Mapping[str, Any],
    ko_within: Mapping[str, Any],
    reanchor_margin: float,
    margin: float,
) -> dict[str, Any]:
    """JA->KO re-anchoring: keep T_op when p10(within_ko) clears it, else scale threshold_eer."""

    need = t_op + reanchor_margin
    p10 = ko_within["p10"]
    if p10 >= need:
        reason = f"p10(within_ko)={to_fixed(p10, 4)} ≥ {to_fixed(need, 4)}"
        return {"ok": True, "adjusted": False, "t_op": t_op, "reason": reason}
    ratio = ko_within["mean"] / calibration["same"]["mean"]
    adjusted = calibration["threshold_eer"] * ratio + margin
    separation_floor = calibration["diff"]["mean"] + 2 * calibration["diff"]["std"]
    if adjusted <= separation_floor:
        return {
            "ok": False,
            "adjusted": True,
            "t_op": adjusted,
            "reason": (
                f"보정 임계값 {to_fixed(adjusted, 4)}이 "
                f"diff 분리선 {to_fixed(separation_floor, 4)} "
                "이하 — 언어 전이가 과도합니다."
            ),
        }
    return {
        "ok": True,
        "adjusted": True,
        "t_op": adjusted,
        "reason": f"비율 보정 (×{to_fixed(ratio, 4)})",
    }


def _int32(value: int) -> int:
    value &= _MASK
    return value - 0x100000000 if value & 0x80000000 else value


def _imul(left: int, right: int) -> int:
    return _int32(left * right)


def _uint32_seed(seed: Any) -> int:
    number = to_number(seed)
    if number != number or number in (float("inf"), float("-inf")):
        return 0
    return int(number) & _MASK


def mulberry32(seed: Any) -> Callable[[], float]:
    """mulberry32 PRNG with JS 32-bit integer semantics (``seed >>> 0``)."""

    state = _uint32_seed(seed)

    def random() -> float:
        nonlocal state
        a = _int32(state)
        a = _int32(a + 0x6D2B79F5)
        state = a
        t = _imul(a ^ ((a & _MASK) >> 15), 1 | a)
        t = _int32(_int32(t + _imul(t ^ ((t & _MASK) >> 7), 61 | t)) ^ t)
        return ((t ^ ((t & _MASK) >> 14)) & _MASK) / 4294967296

    return random
