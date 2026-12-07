"""Evaluation: the numbers that win the checkpoint.

Owner: PERSON D / PERSON E.

Both OpenStack and BGL ship ground-truth labels, so we can report real metrics
instead of claiming "it looks right":

  * precision / recall / F1 on anomalous windows
  * per-detector breakdown, so we can show the ensemble beats every single
    detector on its own
  * lead time: how many minutes before the first labelled failure our earliest
    finding fires. This is the headline number for the "predict before it
    happens" claim.

Run with `python -m logpulse.evaluation` after the pipeline, or call
`evaluate_findings` from a notebook.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd

from .contracts import Finding


# ---------------------------------------------------------------------------
# ground truth
# ---------------------------------------------------------------------------

def label_windows(events: pd.DataFrame, *, window: str = "1min") -> pd.DataFrame:
    """Ground-truth table: one row per (service, window) with is_anomalous.

    A window is anomalous if it contains at least one event labelled 1.
    """
    ev = events.dropna(subset=["ts"]).copy()
    ev["window_start"] = ev["ts"].dt.floor(window)
    grouped = ev.groupby(["service", "window_start"], observed=True)["label"]
    truth = grouped.max().reset_index(name="label")
    truth["is_anomalous"] = truth["label"] == 1
    truth["labelled"] = truth["label"] >= 0
    return truth


def first_failure_time(events: pd.DataFrame) -> pd.Timestamp | None:
    """Timestamp of the first labelled-anomalous event, i.e. when the known
    failure scenario begins."""
    bad = events[events["label"] == 1]
    if bad.empty:
        return None
    return bad["ts"].min()


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------

@dataclass
class DetectionMetrics:
    detector: str
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float
    recall: float
    f1: float
    flagged_windows: int
    evaluated_windows: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return precision, recall, f1


def evaluate_findings(
    findings: Sequence[Finding],
    truth: pd.DataFrame,
    *,
    detector: str = "all",
    score_threshold: float = 0.0,
    tolerance_windows: int = 1,
) -> DetectionMetrics:
    """Score a set of findings against the labelled windows.

    `tolerance_windows` credits a finding that fires within N windows of a
    labelled anomalous window - firing one minute early is a success, not a
    false positive.
    """
    evaluable = truth[truth["labelled"]].copy()
    if evaluable.empty:
        return DetectionMetrics(detector, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0, 0)

    anomalous_keys = {
        (r.service, r.window_start) for r in evaluable[evaluable["is_anomalous"]].itertuples()
    }
    all_keys = {(r.service, r.window_start) for r in evaluable.itertuples()}

    # window length, used for the tolerance band
    starts = sorted(evaluable["window_start"].unique())
    step = pd.Timedelta(starts[1] - starts[0]) if len(starts) > 1 else pd.Timedelta("1min")

    flagged: set[tuple[str, pd.Timestamp]] = set()
    for f in findings:
        if detector != "all" and f.detector != detector:
            continue
        if f.score < score_threshold:
            continue
        flagged.add((f.service, pd.Timestamp(f.window_start)))

    def near_anomaly(key: tuple[str, pd.Timestamp]) -> bool:
        service, w = key
        for offset in range(-tolerance_windows, tolerance_windows + 1):
            if (service, w + offset * step) in anomalous_keys:
                return True
        return False

    def flagged_near(key: tuple[str, pd.Timestamp]) -> bool:
        service, w = key
        for offset in range(-tolerance_windows, tolerance_windows + 1):
            if (service, w + offset * step) in flagged:
                return True
        return False

    evaluated = flagged | all_keys
    tp = sum(1 for k in flagged if near_anomaly(k))
    fp = len(flagged) - tp
    fn = sum(1 for k in anomalous_keys if not flagged_near(k))
    tn = len(all_keys) - len(anomalous_keys) - fp

    precision, recall, f1 = _prf(tp, fp, fn)
    return DetectionMetrics(
        detector=detector,
        tp=tp, fp=fp, fn=fn, tn=max(tn, 0),
        precision=precision, recall=recall, f1=f1,
        flagged_windows=len(flagged),
        evaluated_windows=len(all_keys),
    )


def per_detector_table(
    findings: Sequence[Finding], truth: pd.DataFrame, **kwargs: Any
) -> pd.DataFrame:
    """One row per detector plus the ensemble. This is the slide that shows the
    ensemble is worth building."""
    detectors = sorted({f.detector for f in findings})
    rows = [evaluate_findings(findings, truth, detector=d, **kwargs).to_dict() for d in detectors]
    rows.append(evaluate_findings(findings, truth, detector="all", **kwargs).to_dict())
    rows[-1]["detector"] = "ALL (union)"
    df = pd.DataFrame(rows)
    return df.sort_values("f1", ascending=False).reset_index(drop=True)


def lead_time_minutes(
    findings: Sequence[Finding], events: pd.DataFrame, *, min_score: float = 0.5
) -> dict[str, Any]:
    """How early did we fire relative to the first labelled failure?"""
    failure_ts = first_failure_time(events)
    if failure_ts is None:
        return {"failure_detected": False, "reason": "no labelled anomalies in this dataset"}

    candidates = [f for f in findings if f.score >= min_score]
    if not candidates:
        return {"failure_detected": False, "first_failure": str(failure_ts),
                "reason": f"no findings with score >= {min_score}"}

    earliest = min(candidates, key=lambda f: f.window_start)
    delta = (failure_ts - pd.Timestamp(earliest.window_start)).total_seconds() / 60.0
    return {
        "failure_detected": True,
        "first_failure": str(failure_ts),
        "earliest_finding": str(earliest.window_start),
        "earliest_finding_service": earliest.service,
        "earliest_finding_detector": earliest.detector,
        "earliest_finding_score": round(earliest.score, 3),
        "lead_time_minutes": round(delta, 2),
        "detected_before_failure": delta > 0,
    }


def score_sweep(
    findings: Sequence[Finding],
    truth: pd.DataFrame,
    thresholds: Iterable[float] = tuple(np.arange(0.0, 1.0, 0.05)),
    **kwargs: Any,
) -> pd.DataFrame:
    """Precision/recall as the score threshold moves. Gives you a PR curve to
    justify whatever threshold you demo with."""
    rows = []
    for t in thresholds:
        m = evaluate_findings(findings, truth, score_threshold=float(t), **kwargs).to_dict()
        m["score_threshold"] = round(float(t), 3)
        rows.append(m)
    return pd.DataFrame(rows)


def report(
    findings: Sequence[Finding],
    events: pd.DataFrame,
    *,
    window: str = "1min",
    raw_findings: Sequence[Finding] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Full metrics report.

    `findings` is the consensus list the system actually reports.
    `raw_findings` is the pre-ensemble list; pass it to get the per-detector
    breakdown that shows the ensemble beating each individual detector. Without
    it the per-detector table has a single "ensemble" row and proves nothing.
    """
    truth = label_windows(events, window=window)
    overall = evaluate_findings(findings, truth, **kwargs)

    # per-detector needs the individual detectors' findings, plus the
    # ensemble's, so the comparison is on one table
    breakdown_source = list(raw_findings) if raw_findings else list(findings)
    if raw_findings:
        breakdown_source = breakdown_source + list(findings)

    return {
        "overall": overall.to_dict(),
        "per_detector": per_detector_table(breakdown_source, truth, **kwargs).to_dict("records"),
        "lead_time": lead_time_minutes(findings, events),
        "labelled_windows": int(truth["labelled"].sum()),
        "anomalous_windows": int(truth["is_anomalous"].sum()),
    }
