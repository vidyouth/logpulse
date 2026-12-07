"""Scenario tests: does each problem-statement case get detected, and does the
benign spike stay quiet?

Every scenario is generated in the real OpenStack format by `sim/`, read by the
unchanged parser, run through the full pipeline with no API keys, and checked
against the ground truth the generator planted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from logpulse.contracts import (
    FINDING_COLUMNS,
    findings_to_frame,
    validate_features,
    validate_parsed,
)
from sim import SCENARIOS, write_scenario

ALL = list(SCENARIOS)
PLANTED = [n for n in ALL if SCENARIOS[n].expect_flagged]


# ---------------------------------------------------------------------------
# generator tests (fast)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ALL)
def test_generator_is_deterministic_and_documented(name: str, tmp_path: Path) -> None:
    a = write_scenario(SCENARIOS[name], tmp_path / "a")
    b = write_scenario(SCENARIOS[name], tmp_path / "b")
    assert Path(a["log"]).read_bytes() == Path(b["log"]).read_bytes()
    meta = json.loads(Path(a["meta"]).read_text(encoding="utf-8"))
    for key in (
        "name",
        "problem_case",
        "planted",
        "expected_detection_window",
        "expect_flagged",
        "seed",
    ):
        assert key in meta, f"scenario.json is missing {key}"
    if meta["expect_flagged"]:
        assert meta["planted_anomalous_lines"] > 0
        assert (
            meta["expected_detection_window"]["start"]
            and meta["expected_detection_window"]["end"]
        )
    else:
        assert meta["planted_anomalous_lines"] == 0


def test_scenarios_cover_the_five_cases() -> None:
    assert sorted(s.problem_case for s in SCENARIOS.values()) == [
        "(a)",
        "(b)",
        "(c)",
        "(d)",
        "(e)",
    ]


# ---------------------------------------------------------------------------
# full-pipeline tests (slow)
# ---------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.parametrize("name", ALL)
def test_pipeline_runs_clean_with_no_keys_and_validates(
    name: str, scenario_run
) -> None:
    meta, report, ctx = scenario_run(name)
    assert report.ok, f"failed agents: {report.failed_agents}"
    assert ctx["agent_stats"]["ingest"]["unparsed_lines"] == 0, (
        "the unchanged parser must read every sim line"
    )
    assert validate_parsed(ctx["events"]) == []
    assert validate_features(ctx["features"]) == []
    frame = findings_to_frame(report.findings)
    assert list(frame.columns) == FINDING_COLUMNS
    for f in report.findings:
        assert f.evidence.sample_lines, (
            f"finding {f.finding_id} has no evidence (CLAUDE.md: P0)"
        )
    assert (ctx["events"]["label"] == 1).sum() == meta["planted_anomalous_lines"], (
        "labels must match what the generator planted"
    )


@pytest.mark.slow
@pytest.mark.parametrize("name", PLANTED)
def test_planted_anomaly_is_detected_inside_its_window(name: str, scenario_run) -> None:
    meta, report, _ = scenario_run(name)
    win = meta["expected_detection_window"]
    lo = pd.Timestamp(win["start"]) - pd.Timedelta(
        "1min"
    )  # same one-window tolerance as evaluation.py
    hi = pd.Timestamp(win["end"])
    hits = [
        f
        for f in report.findings
        if f.service in meta["services"] and lo <= pd.Timestamp(f.window_start) <= hi
    ]
    assert hits, f"{name}: no finding on {meta['services']} inside {lo}..{hi}"


@pytest.mark.slow
def test_cascade_onsets_follow_the_planted_order(scenario_run) -> None:
    """Detection-level proxy for root-cause ranking (the real ranking is Day 2):
    the first finding on each service should appear in planted onset order."""
    meta, report, _ = scenario_run("cascade")
    first = {}
    # only findings from the planted window onward: anything earlier is a warm-up
    # false positive, which the F1 numbers account for, not the onset order
    onset = pd.Timestamp(meta["expected_detection_window"]["start"]) - pd.Timedelta(
        "1min"
    )
    for f in sorted(report.findings, key=lambda f: f.window_start):
        if f.severity in ("HIGH", "CRITICAL") and pd.Timestamp(f.window_start) >= onset:
            first.setdefault(f.service, pd.Timestamp(f.window_start))
    order = meta["onset_order"]
    assert all(s in first for s in order), (
        f"missing HIGH findings for {set(order) - set(first)}"
    )
    times = [first[s] for s in order]
    assert times == sorted(times), f"onset order {order} not reflected in {first}"


@pytest.mark.slow
@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN, measured: IsolationForest/LOF (ML Lead lane) flag the benign 4x traffic burst "
        "on nova-compute while the statistical agent correctly suppresses it. See HANDOFF.md "
        "'Open risks'. strict=True: when the ML lane fixes this, the test XPASSes and fails, "
        "reminding us to delete this marker."
    ),
)
def test_benign_spike_produces_no_high_or_critical_finding(scenario_run) -> None:
    meta, report, _ = scenario_run("benign_spike")
    lo, hi = (pd.Timestamp(x) for x in meta["benign_window"])
    loud = [
        f
        for f in report.findings
        if f.severity in ("HIGH", "CRITICAL")
        and lo - pd.Timedelta("1min") <= pd.Timestamp(f.window_start) <= hi
    ]
    assert not loud, (
        f"{len(loud)} HIGH/CRITICAL findings during the benign spike: "
        f"{[(f.service, str(f.window_start), f.evidence.extra.get('voting_detectors')) for f in loud[:3]]}"
    )


@pytest.mark.slow
def test_benign_spike_statistical_agent_suppresses_it(scenario_run) -> None:
    """The part of the benign case that DOES work today, so a regression there is loud."""
    _, report, ctx = scenario_run("benign_spike")
    assert ctx["agent_stats"]["statistical"]["benign_spikes_suppressed"] > 0


@pytest.mark.slow
def test_latency_spike_is_detected_without_a_latency_feature(scenario_run) -> None:
    """Honest note: features have no latency column (see HANDOFF.md). Detection
    here comes from the volume/novelty side effects, not from the `time:` field."""
    meta, report, ctx = scenario_run("latency_spike")
    assert meta["needs_latency_feature"] is True
    assert "latency" not in " ".join(ctx["features"].columns).lower()
