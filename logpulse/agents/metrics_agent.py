"""MetricsAgent: parsed events -> per-service windowed feature table.

Owner: PERSON A, consumed by PERSON C and PERSON D.

Every detector scores this table, so the features here decide how good the
detectors can get. Neither OpenStack nor BGL ships CPU/memory, so we derive
our own saturation proxies: volume, error rate, template novelty, entropy and
burstiness.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..contracts import (
    ERROR_LEVELS,
    FEATURE_COLUMNS,
    WARN_LEVELS,
    empty_features,
    validate_features,
)
from .base import Agent, AgentResult


def _entropy(counts: pd.Series) -> float:
    total = counts.sum()
    if total <= 0:
        return 0.0
    p = counts / total
    return float(-(p * np.log2(p + 1e-12)).sum())


def build_windows(
    events: pd.DataFrame,
    *,
    window: str = "1min",
    baseline_fraction: float = 0.3,
) -> pd.DataFrame:
    """Aggregate events into (service, window) rows.

    `baseline_fraction` is the share of the earliest data treated as the
    "known good" period used to decide which templates count as new.
    """
    if events.empty:
        return empty_features()

    ev = events.dropna(subset=["ts"]).copy()
    if ev.empty:
        return empty_features()

    ev["is_error"] = ev["level"].str.upper().isin(ERROR_LEVELS) | ev["is_error"]
    ev["is_warn"] = ev["level"].str.upper().isin(WARN_LEVELS)
    ev["is_fatal"] = ev["level"].str.upper().isin({"FATAL", "CRITICAL", "PANIC", "EMERGENCY"})

    # templates seen during the baseline period are "known"
    t_min, t_max = ev["ts"].min(), ev["ts"].max()
    cutoff = t_min + (t_max - t_min) * baseline_fraction
    known_templates = set(ev.loc[ev["ts"] <= cutoff, "template_id"].unique())
    ev["is_new_template"] = ~ev["template_id"].isin(known_templates)

    ev["window_start"] = ev["ts"].dt.floor(window)
    ev["minute"] = ev["ts"].dt.floor("1min")

    grouped = ev.groupby(["service", "window_start"], observed=True)

    rows: list[dict[str, Any]] = []
    offset = pd.tseries.frequencies.to_offset(window)
    for (service, w_start), g in grouped:
        tmpl_counts = g["template_id"].value_counts()
        ts_sorted = g["ts"].sort_values()
        inter = ts_sorted.diff().dt.total_seconds().dropna()
        rows.append(
            {
                "service": service,
                "window_start": w_start,
                "window_end": w_start + offset,
                "log_count": float(len(g)),
                "error_count": float(g["is_error"].sum()),
                "warn_count": float(g["is_warn"].sum()),
                "error_rate": float(g["is_error"].sum()) / float(len(g)),
                "unique_templates": float(tmpl_counts.size),
                "new_template_count": float(g["is_new_template"].sum()),
                "template_entropy": _entropy(tmpl_counts),
                "max_burst_per_min": float(g.groupby("minute").size().max()),
                "inter_arrival_std": float(inter.std()) if len(inter) > 1 else 0.0,
                "fatal_count": float(g["is_fatal"].sum()),
                "distinct_components": float(g["component"].nunique()),
                "distinct_nodes": float(g["node"].nunique()),
            }
        )

    feats = pd.DataFrame(rows)
    return add_trend_features(feats)


def add_trend_features(feats: pd.DataFrame, *, ewma_span: int = 10) -> pd.DataFrame:
    """Per-service rolling/trend columns. These carry the 'rising before
    failure' signal the brief asks for."""
    if feats.empty:
        return empty_features()

    out = feats.sort_values(["service", "window_start"]).copy()
    g = out.groupby("service", observed=True)

    out["error_rate_delta"] = g["error_rate"].diff().fillna(0.0)
    out["error_rate_ewma"] = g["error_rate"].transform(
        lambda s: s.ewm(span=ewma_span, adjust=False).mean()
    )
    for col, target in (("log_count", "log_count_zscore"),
                        ("error_count", "error_count_zscore")):
        mean = g[col].transform("mean")
        std = g[col].transform("std").replace(0, np.nan)
        out[target] = ((out[col] - mean) / std).fillna(0.0)

    for col in FEATURE_COLUMNS:
        if col not in out.columns:
            out[col] = 0.0
    return out[FEATURE_COLUMNS].reset_index(drop=True)


class MetricsAgent(Agent):
    name = "metrics"
    requires = ("events",)
    provides = ("features",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        window = ctx.get("window") or self.config.get("window", "1min")
        baseline_fraction = self.config.get("baseline_fraction", 0.3)
        feats = build_windows(ctx["events"], window=window,
                              baseline_fraction=baseline_fraction)
        problems = validate_features(feats)
        ctx["features"] = feats
        return AgentResult(
            agent=self.name,
            ok=not problems,
            payload=feats,
            error="; ".join(problems),
            stats={
                "window": window,
                "rows": len(feats),
                "services": int(feats["service"].nunique()) if len(feats) else 0,
                "mean_error_rate": float(feats["error_rate"].mean()) if len(feats) else 0.0,
            },
        )
