"""Consensus weights come from measured F1, with a hand-set fallback."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from logpulse.agents.evidence_agent import DETECTOR_WEIGHTS, ensemble
from logpulse.calibration import W_MAX, W_MIN, resolve_weights, weights_from_f1
from logpulse.contracts import Evidence, Finding

T0 = datetime(2017, 5, 16, 9, 0)
T1 = datetime(2017, 5, 16, 9, 1)


def _f(detector: str, score: float) -> Finding:
    return Finding(service="svc", window_start=T0, window_end=T1, score=score, detector=detector,
                   evidence=Evidence(metric="m", sample_lines=["x"]))


def test_weights_are_mean_normalised_and_clipped() -> None:
    w = weights_from_f1({"a": {"f1": 0.8}, "b": {"f1": 0.4}, "c": {"f1": 0.0}})
    assert w["a"] > w["b"] > w["c"]
    assert w["c"] == W_MIN                      # a measured F1 of 0 is not allowed to mute a detector entirely
    assert w["a"] == pytest.approx(0.8 / 0.6, abs=1e-3)
    assert max(w.values()) <= W_MAX


def test_nothing_measurable_stays_neutral() -> None:
    assert weights_from_f1({"a": {"f1": 0.0}, "b": {"f1": 0.0}}) == {"a": 1.0, "b": 1.0}


def test_falls_back_to_handset_when_file_is_missing(tmp_path: Path) -> None:
    w, prov = resolve_weights(DETECTOR_WEIGHTS, tmp_path / "nope.json")
    assert w == DETECTOR_WEIGHTS and prov["source"] == "hand-set"


def test_falls_back_to_handset_when_file_is_corrupt(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert resolve_weights(DETECTOR_WEIGHTS, bad)[1]["source"] == "hand-set"


def test_measured_weights_carry_their_provenance(tmp_path: Path) -> None:
    f = tmp_path / "d.json"
    f.write_text(json.dumps({"calibration_set": ["s1"], "window": "1min",
                             "per_family": {"zscore": {"f1": 0.9}, "mad": {"f1": 0.3}}}), encoding="utf-8")
    w, prov = resolve_weights(DETECTOR_WEIGHTS, f)
    assert prov["source"] == "measured-f1" and prov["calibration_set"] == ["s1"]
    assert w["zscore"] > w["mad"]
    assert w["iforest"] == DETECTOR_WEIGHTS["iforest"], "unmeasured families keep the hand-set weight"
    assert "iforest" in prov["handset_fallback_families"]


def test_committed_calibration_file_is_usable() -> None:
    w, prov = resolve_weights(DETECTOR_WEIGHTS)
    assert prov["source"] == "measured-f1", prov
    assert set(prov["calibration_set"]) >= {"benign_spike", "cascade"}


def test_lone_detector_weight_only_matters_with_absolute_trust() -> None:
    lo, hi = {"zscore": 0.25}, {"zscore": 2.0}
    old_lo = ensemble([_f("zscore_error_rate", 0.8)], weights=lo)[0].score
    old_hi = ensemble([_f("zscore_error_rate", 0.8)], weights=hi)[0].score
    assert old_lo == pytest.approx(old_hi), "weighted average cancels the weight - the bug absolute_trust fixes"
    new_lo = ensemble([_f("zscore_error_rate", 0.8)], weights=lo, absolute_trust=True)[0].score
    new_hi = ensemble([_f("zscore_error_rate", 0.8)], weights=hi, absolute_trust=True)[0].score
    assert new_lo < new_hi


def test_solo_cap_only_touches_single_family_findings() -> None:
    solo = ensemble([_f("iforest", 0.95)], solo_cap=0.6)[0]
    assert solo.score <= 0.6
    both = ensemble([_f("iforest", 0.95), _f("zscore_error_rate", 0.95)], solo_cap=0.6)[0]
    assert both.score > 0.6
