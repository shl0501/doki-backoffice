from __future__ import annotations

import pytest

from relationship_quest_eval.paired_statistics import (
    ClusteredPairedValue,
    PairedStatisticsError,
    stratified_cluster_bootstrap,
)


def test_stratified_cluster_bootstrap_is_reproducible_and_preserves_clusters() -> None:
    rows = (
        ClusteredPairedValue("ch1-pass-a", "ch1:PASS", 1.0),
        ClusteredPairedValue("ch1-pass-a", "ch1:PASS", 1.0),
        ClusteredPairedValue("ch1-pass-b", "ch1:PASS", 0.0),
        ClusteredPairedValue("ch2-fail-a", "ch2:FAIL", 0.5),
        ClusteredPairedValue("ch2-fail-b", "ch2:FAIL", 1.0),
    )

    first = stratified_cluster_bootstrap(rows, samples=2_000, seed=17)
    second = stratified_cluster_bootstrap(rows, samples=2_000, seed=17)

    assert first == second
    assert first.point == pytest.approx(0.7)
    assert first.cluster_count == 4
    assert first.observation_count == 5
    assert first.lower <= first.point <= first.upper


def test_bootstrap_rejects_empty_or_cross_stratum_scenarios() -> None:
    with pytest.raises(PairedStatisticsError, match="requires observations"):
        stratified_cluster_bootstrap(())
    with pytest.raises(PairedStatisticsError, match="multiple strata"):
        stratified_cluster_bootstrap(
            (
                ClusteredPairedValue("same", "ch1:PASS", 1.0),
                ClusteredPairedValue("same", "ch2:PASS", 0.0),
            ),
            samples=1_000,
        )
