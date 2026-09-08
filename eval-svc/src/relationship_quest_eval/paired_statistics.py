from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass


class PairedStatisticsError(ValueError):
    """Raised when a paired comparison cannot support a valid interval."""


@dataclass(frozen=True, slots=True)
class ClusteredPairedValue:
    scenario_id: str
    stratum: str
    value: float

    def __post_init__(self) -> None:
        if not self.scenario_id.strip() or not self.stratum.strip():
            raise PairedStatisticsError("scenario id and stratum must not be blank")
        if not math.isfinite(self.value):
            raise PairedStatisticsError("paired value must be finite")


@dataclass(frozen=True, slots=True)
class BootstrapInterval:
    point: float
    lower: float
    upper: float
    confidence: float
    samples: int
    cluster_count: int
    observation_count: int


def stratified_cluster_bootstrap(
    observations: Sequence[ClusteredPairedValue],
    *,
    samples: int = 10_000,
    confidence: float = 0.95,
    seed: int = 0,
) -> BootstrapInterval:
    """Bootstrap scenario clusters within chapter/outcome strata.

    All repetitions or turns from a sampled scenario travel together. This prevents a
    long conversation from masquerading as many independent samples while preserving the
    authored chapter/outcome mix in every bootstrap draw.
    """
    if not observations:
        raise PairedStatisticsError("paired bootstrap requires observations")
    if samples < 1_000:
        raise PairedStatisticsError("paired bootstrap requires at least 1000 draws")
    if not 0 < confidence < 1:
        raise PairedStatisticsError("confidence must be between zero and one")

    grouped: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    scenario_strata: dict[str, str] = {}
    for row in observations:
        previous = scenario_strata.setdefault(row.scenario_id, row.stratum)
        if previous != row.stratum:
            raise PairedStatisticsError("one scenario cannot appear in multiple strata")
        grouped[row.stratum][row.scenario_id].append(row.value)

    rng = random.Random(seed)
    draws: list[float] = []
    for _ in range(samples):
        values: list[float] = []
        for clusters in grouped.values():
            scenario_ids = tuple(clusters)
            for _ in scenario_ids:
                selected = scenario_ids[rng.randrange(len(scenario_ids))]
                values.extend(clusters[selected])
        draws.append(sum(values) / len(values))

    draws.sort()
    alpha = (1 - confidence) / 2
    return BootstrapInterval(
        point=sum(row.value for row in observations) / len(observations),
        lower=_quantile(draws, alpha),
        upper=_quantile(draws, 1 - alpha),
        confidence=confidence,
        samples=samples,
        cluster_count=len(scenario_strata),
        observation_count=len(observations),
    )


def _quantile(sorted_values: Sequence[float], probability: float) -> float:
    position = (len(sorted_values) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    fraction = position - lower
    return sorted_values[lower] * (1 - fraction) + sorted_values[upper] * fraction


__all__ = [
    "BootstrapInterval",
    "ClusteredPairedValue",
    "PairedStatisticsError",
    "stratified_cluster_bootstrap",
]
