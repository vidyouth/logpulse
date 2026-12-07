"""StatisticalAgent: robust statistical detectors over the feature table.

Owner: PERSON C. No LLM, no black box - every finding carries the number that
tripped it, so the dashboard and the advisor can both explain it.

Detectors
---------
rolling_zscore   per-service rolling mean/std, flags deviation
robust_mad       median absolute deviation, resists the outliers z-score misses
ewma_drift       slow upward drift in error rate (the "rising before failure" case)
spike_classifier separates a benign traffic spike from a real anomaly
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..contracts import Evidence, Finding
from .base import Agent, AgentResult

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _squash(x: float, knee: float = 6.0) -> float:
    """Map an unbounded deviation to a 0..1 score. knee ~ 'clearly anomalous'."""
    if not np.isfinite(x):
        return 1.0
    return float(np.clip(abs(x) / knee, 0.0, 1.0))


def rolling_zscore(
    feats: pd.DataFrame,
    *,
    column: str,
    window: int = 30,
    min_periods: int = 5,
    threshold: float = 3.0,
) -> pd.DataFrame:
    """Per-service rolling z-score. Returns rows that exceed `threshold`."""
    out = []
    for service, g in feats.sort_values("window_start").groupby("service", observed=True):
        s = g[column].astype(float)
        mean = s.rolling(window, min_periods=min_periods).mean().shift(1)
        std = s.rolling(window, min_periods=min_periods).std().shift(1)
        z = (s - mean) / std.replace(0, np.nan)
        hit = g.assign(_z=z, _baseline=mean, _observed=s)
        out.append(hit[(hit["_z"] > threshold) & hit["_z"].notna()])
    if not out:
        return pd.DataFrame()
    return pd.concat(out, ignore_index=True)


def robust_mad(
    feats: pd.DataFrame,
    *,
    column: str,
    window: int = 30,
    min_periods: int = 5,
    threshold: float = 3.5,
) -> pd.DataFrame:
    """Median absolute deviation score (modified z-score)."""
    out = []
    for service, g in feats.sort_values("window_start").groupby("service", observed=True):
        s = g[column].astype(float)
        med = s.rolling(window, min_periods=min_periods).median().shift(1)
        mad = (
            s.rolling(window, min_periods=min_periods)
            .apply(lambda w: np.median(np.abs(w - np.median(w))), raw=True)
            .shift(1)
        )
        score = 0.6745 * (s - med) / mad.replace(0, np.nan)
        hit = g.assign(_z=score, _baseline=med, _observed=s)
        out.append(hit[(hit["_z"] > threshold) & hit["_z"].notna()])
    if not out:
        return pd.DataFrame()
    return pd.concat(out, ignore_index=True)


def ewma_drift(
    feats: pd.DataFrame,
    *,
    column: str = "error_rate",
    span: int = 10,
    min_consecutive: int = 3,
    min_slope: float = 0.01,
) -> pd.DataFrame:
    """Flag a sustained upward trend rather than a single spike.

    This is the detector that catches "errors increasing before a failure".
    """
    out = []
    for service, g in feats.sort_values("window_start").groupby("service", observed=True):
        g = g.copy()
        ewma = g[column].astype(float).ewm(span=span, adjust=False).mean()
        slope = ewma.diff()
        rising = slope > min_slope
        # count consecutive rising windows
        run = rising.groupby((~rising).cumsum()).cumsum()
        g["_z"] = run
        g["_observed"] = ewma
        g["_baseline"] = ewma.shift(min_consecutive)
        out.append(g[run >= min_consecutive])
    if not out:
        return pd.DataFrame()
    return pd.concat(out, ignore_index=True)


def classify_spike(row: pd.Series, *, baseline_entropy: float) -> tuple[bool, str]:
    """Benign traffic spike or real anomaly?

    A benign spike is more of the same: volume up, but the error rate flat and
    no new templates. A real anomaly changes the *mix* of what is being logged.
    Returns (is_real_anomaly, reason).
    """
    new_templates = float(row.get("new_template_count", 0.0))
    error_rate = float(row.get("error_rate", 0.0))
    error_delta = float(row.get("error_rate_delta", 0.0))
    entropy = float(row.get("template_entropy", 0.0))
    fatal = float(row.get("fatal_count", 0.0))

    if fatal > 0:
        return True, "fatal-level events present"
    if new_templates > 0:
        return True, f"{int(new_templates)} previously unseen log template(s)"
    if error_delta > 0.05:
        return True, f"error rate rose by {error_delta:.1%} vs the previous window"
    if error_rate > 0.20:
        return True, f"error rate {error_rate:.1%} is high in absolute terms"
    if baseline_entropy and abs(entropy - baseline_entropy) > 1.0:
        return True, "log template mix shifted sharply"
    return False, "volume rose but the template mix and error rate are unchanged"


# ---------------------------------------------------------------------------
# agent
# ---------------------------------------------------------------------------

DEFAULT_SIGNALS: tuple[tuple[str, str, float], ...] = (
    # (column, human label, z threshold)
    ("error_count", "error volume", 3.0),
    ("error_rate", "error rate", 3.0),
    ("log_count", "log volume", 3.5),
    ("new_template_count", "new log templates", 3.0),
)


class StatisticalAgent(Agent):
    name = "statistical"
    requires = ("features",)
    provides = ("findings_statistical",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        feats: pd.DataFrame = ctx["features"]
        if feats.empty:
            return AgentResult(agent=self.name, findings=[], stats={"rows": 0})

        window = self.config.get("rolling_window", 30)
        signals = self.config.get("signals", DEFAULT_SIGNALS)
        suppress_benign = self.config.get("suppress_benign_spikes", True)
        baseline_entropy = float(feats["template_entropy"].median())

        findings: list[Finding] = []
        suppressed = 0

        detectors = {
            "zscore": lambda col, th: rolling_zscore(feats, column=col, window=window, threshold=th),
            "mad": lambda col, th: robust_mad(feats, column=col, window=window, threshold=th + 0.5),
        }

        for column, label, threshold in signals:
            for det_name, fn in detectors.items():
                hits = fn(column, threshold)
                for _, row in hits.iterrows():
                    is_real, reason = classify_spike(row, baseline_entropy=baseline_entropy)
                    if suppress_benign and not is_real:
                        suppressed += 1
                        continue
                    z = float(row["_z"])
                    findings.append(
                        Finding(
                            service=str(row["service"]),
                            window_start=row["window_start"],
                            window_end=row["window_end"],
                            score=_squash(z, knee=threshold * 2),
                            detector=f"{det_name}_{column}",
                            title=f"{label} on {row['service']} is {z:.1f} sigma above its baseline",
                            evidence=Evidence(
                                metric=column,
                                observed=float(row["_observed"]),
                                baseline=float(row["_baseline"]) if pd.notna(row["_baseline"]) else 0.0,
                                deviation=z,
                                extra={
                                    "spike_classification": "real_anomaly" if is_real else "benign_spike",
                                    "reason": reason,
                                    "error_rate": float(row.get("error_rate", 0.0)),
                                    "new_template_count": float(row.get("new_template_count", 0.0)),
                                },
                            ),
                        )
                    )

        # slow drift
        for _, row in ewma_drift(feats).iterrows():
            run_len = float(row["_z"])
            findings.append(
                Finding(
                    service=str(row["service"]),
                    window_start=row["window_start"],
                    window_end=row["window_end"],
                    score=_squash(run_len, knee=8.0),
                    detector="ewma_drift_error_rate",
                    title=f"error rate on {row['service']} has risen for {int(run_len)} consecutive windows",
                    evidence=Evidence(
                        metric="error_rate",
                        observed=float(row["_observed"]),
                        baseline=float(row["_baseline"]) if pd.notna(row["_baseline"]) else 0.0,
                        deviation=run_len,
                        extra={"pattern": "sustained_upward_drift",
                               "consecutive_rising_windows": int(run_len)},
                    ),
                )
            )

        return AgentResult(
            agent=self.name,
            findings=findings,
            stats={
                "findings": len(findings),
                "benign_spikes_suppressed": suppressed,
                "detectors": [f"{d}_{c}" for c, _, _ in signals for d in detectors] + ["ewma_drift_error_rate"],
            },
        )
