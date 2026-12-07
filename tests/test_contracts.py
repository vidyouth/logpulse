"""Contract tests. If these pass, four lanes can merge without surprises.

Run: make test
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from logpulse.agents.evidence_agent import ensemble  # noqa: E402
from logpulse.agents.metrics_agent import build_windows  # noqa: E402
from logpulse.contracts import (  # noqa: E402
    FEATURE_COLUMNS,
    PARSED_COLUMNS,
    Evidence,
    Finding,
    coerce_parsed,
    empty_features,
    empty_parsed,
    findings_to_frame,
    score_to_severity,
    validate_features,
    validate_parsed,
)
from logpulse.parsers import bgl, openstack  # noqa: E402
from logpulse.templating import MaskingTemplater, mask  # noqa: E402


# ---------------------------------------------------------------------------
# contract shapes
# ---------------------------------------------------------------------------

def test_empty_frames_match_their_columns():
    assert list(empty_parsed().columns) == PARSED_COLUMNS
    assert list(empty_features().columns) == FEATURE_COLUMNS


def test_coerce_parsed_fills_missing_columns():
    df = pd.DataFrame({"ts": ["2026-12-07 09:00:00"], "service": ["nova-api"]})
    out = coerce_parsed(df)
    assert list(out.columns) == PARSED_COLUMNS
    assert out["label"].iloc[0] == -1
    assert out["is_error"].iloc[0] is False or out["is_error"].iloc[0] == False  # noqa: E712


def test_validate_parsed_catches_missing_columns():
    problems = validate_parsed(pd.DataFrame({"ts": []}))
    assert any("missing column" in p for p in problems)


def test_score_to_severity_boundaries():
    assert score_to_severity(0.95) == "CRITICAL"
    assert score_to_severity(0.70) == "HIGH"
    assert score_to_severity(0.50) == "MEDIUM"
    assert score_to_severity(0.10) == "LOW"


def test_finding_derives_id_and_severity():
    f = Finding(
        service="nova-compute",
        window_start=datetime(2026, 12, 7, 9, 0),
        window_end=datetime(2026, 12, 7, 9, 1),
        score=0.9,
        detector="zscore_error_rate",
    )
    assert f.severity == "CRITICAL"
    assert len(f.finding_id) == 12
    assert f.title


def test_finding_id_is_stable():
    kwargs = dict(
        service="s", window_start=datetime(2026, 12, 7, 9, 0),
        window_end=datetime(2026, 12, 7, 9, 1), score=0.5, detector="d",
    )
    assert Finding(**kwargs).finding_id == Finding(**kwargs).finding_id


def test_findings_to_frame_is_flat_and_sorted():
    findings = [
        Finding(service="a", window_start=datetime(2026, 12, 7, 9, 5),
                window_end=datetime(2026, 12, 7, 9, 6), score=0.4, detector="x"),
        Finding(service="b", window_start=datetime(2026, 12, 7, 9, 0),
                window_end=datetime(2026, 12, 7, 9, 1), score=0.9, detector="y"),
    ]
    df = findings_to_frame(findings)
    assert df.iloc[0]["service"] == "b"      # earlier window first
    assert "evidence" in df.columns


def test_findings_to_frame_handles_empty():
    assert findings_to_frame([]).empty


# ---------------------------------------------------------------------------
# templating
# ---------------------------------------------------------------------------

def test_mask_replaces_variables():
    out = mask("instance 3f2b1c4d-0000-1111-2222-333344445555 on 10.0.0.5 took 1.25s")
    assert "<UUID>" in out and "<IP>" in out
    assert "3f2b1c4d" not in out


def test_masking_templater_groups_similar_lines():
    t = MaskingTemplater()
    ids, _ = t.fit_transform([
        "deleted instance 11111111-1111-1111-1111-111111111111",
        "deleted instance 22222222-2222-2222-2222-222222222222",
        "something else entirely",
    ])
    assert ids[0] == ids[1]
    assert ids[2] != ids[0]


# ---------------------------------------------------------------------------
# parsers
# ---------------------------------------------------------------------------

OPENSTACK_LINE = (
    "nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO "
    "nova.osapi_compute.wsgi.server "
    "[req-38101a0b-2096-447d-96ea-a692162415ae 113d3a99c3da401fbd62cc2caa5b96d2 "
    "54fadb412c4e40cdbaed9335e4c35a9e - - -] 10.11.10.1 "
    '"GET /v2/54fadb412c4e40cdbaed9335e4c35a9e/servers/detail HTTP/1.1" '
    "status: 200 len: 1893 time: 0.2477829"
)

BGL_NORMAL = (
    "- 1117838570 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.50.363779 "
    "R02-M1-N0-C:J12-U11 RAS KERNEL INFO instruction cache parity error corrected"
)
BGL_ALERT = (
    "KERNDTLB 1117869872 2005.06.04 R23-M0-NE-C:J05-U01 2005-06-04-00.24.32.432192 "
    "R23-M0-NE-C:J05-U01 RAS KERNEL FATAL data TLB error interrupt"
)


def test_openstack_parser(tmp_path: Path):
    p = tmp_path / "nova-api.log"
    p.write_text(OPENSTACK_LINE + "\n")
    df = openstack.parse([p])
    assert len(df) == 1
    row = df.iloc[0]
    assert row["service"] == "nova-api"
    assert row["level"] == "INFO"
    assert row["component"] == "nova.osapi_compute.wsgi.server"
    assert row["ts"] == pd.Timestamp("2017-05-16 00:00:00.008")
    assert not validate_parsed(df)


def test_openstack_parser_skips_unparseable(tmp_path: Path):
    p = tmp_path / "x.log"
    p.write_text("this is not an openstack line\n" + OPENSTACK_LINE + "\n")
    df = openstack.parse([p])
    assert len(df) == 1
    assert df.attrs["unparsed_lines"] == 1


def test_openstack_labels_from_file(tmp_path: Path):
    uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    log = tmp_path / "nova-compute.log"
    log.write_text(
        "nova-compute.log.1.2017-05-16_13:53:08 2017-05-16 00:00:01.000 1 ERROR "
        f"nova.compute.manager [req-11111111-1111-1111-1111-111111111111 - - - - -] "
        f"[instance: {uuid}] build failed\n"
    )
    labels = tmp_path / "anomaly_labels.txt"
    labels.write_text(uuid + "\n")
    df = openstack.parse([log], anomaly_labels=labels)
    assert df.iloc[0]["entity_id"] == uuid
    assert df.iloc[0]["label"] == 1
    assert bool(df.iloc[0]["is_error"]) is True


def test_bgl_parser_labels(tmp_path: Path):
    p = tmp_path / "BGL.log"
    p.write_text(BGL_NORMAL + "\n" + BGL_ALERT + "\n")
    df = bgl.parse([p])
    assert len(df) == 2
    assert df.iloc[0]["label"] == 0
    assert df.iloc[1]["label"] == 1
    assert df.iloc[1]["service"] == "KERNEL"
    assert df.iloc[1]["node"].startswith("R23")
    assert not validate_parsed(df)


# ---------------------------------------------------------------------------
# features
# ---------------------------------------------------------------------------

def _events(n: int = 200) -> pd.DataFrame:
    start = datetime(2026, 12, 7, 9, 0)
    rows = []
    for i in range(n):
        rows.append({
            "ts": start + timedelta(seconds=i * 3),
            "dataset": "synthetic",
            "service": "nova-compute" if i % 2 else "nova-api",
            "component": "c",
            "node": f"n{i % 3}",
            "level": "ERROR" if i % 10 == 0 else "INFO",
            "template_id": f"E{i % 7}",
            "template": "t",
            "message": f"msg {i}",
            "entity_id": "",
            "is_error": i % 10 == 0,
            "label": -1,
            "raw_line_no": i,
            "source_file": "f.log",
        })
    return coerce_parsed(pd.DataFrame(rows))


def test_build_windows_matches_feature_contract():
    feats = build_windows(_events(), window="1min")
    assert list(feats.columns) == FEATURE_COLUMNS
    assert not validate_features(feats)
    assert (feats["error_rate"] <= 1.0).all()
    assert (feats["log_count"] > 0).all()


def test_build_windows_on_empty_input():
    feats = build_windows(empty_parsed())
    assert feats.empty
    assert list(feats.columns) == FEATURE_COLUMNS


def test_build_windows_has_no_duplicate_keys():
    feats = build_windows(_events(400), window="1min")
    assert not feats[["service", "window_start"]].duplicated().any()


# ---------------------------------------------------------------------------
# ensemble
# ---------------------------------------------------------------------------

def _f(detector: str, score: float, minute: int = 0, service: str = "nova-compute") -> Finding:
    return Finding(
        service=service,
        window_start=datetime(2026, 12, 7, 9, minute),
        window_end=datetime(2026, 12, 7, 9, minute + 1),
        score=score,
        detector=detector,
        evidence=Evidence(metric="error_rate", observed=1.0, baseline=0.1, deviation=5.0),
    )


def test_ensemble_merges_same_window():
    merged = ensemble([_f("zscore_error_rate", 0.6), _f("iforest", 0.7)])
    assert len(merged) == 1
    assert merged[0].detector == "ensemble"
    assert merged[0].evidence.extra["vote_count"] == 2
    assert set(merged[0].evidence.extra["detector_families"]) == {"zscore", "iforest"}


def test_ensemble_rewards_agreement():
    alone = ensemble([_f("zscore_error_rate", 0.6)])[0].score
    agreed = ensemble([
        _f("zscore_error_rate", 0.6), _f("iforest", 0.6), _f("rare_template", 0.6)
    ])[0].score
    assert agreed > alone


def test_ensemble_min_votes_filters_single_detector():
    findings = [_f("zscore_error_rate", 0.9, minute=0),
                _f("zscore_error_rate", 0.9, minute=5), _f("iforest", 0.8, minute=5)]
    merged = ensemble(findings, min_votes=2)
    assert len(merged) == 1
    assert merged[0].window_start == datetime(2026, 12, 7, 9, 5)


def test_ensemble_keeps_services_separate():
    merged = ensemble([_f("zscore_error_rate", 0.6, service="a"),
                       _f("iforest", 0.6, service="b")])
    assert len(merged) == 2


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
