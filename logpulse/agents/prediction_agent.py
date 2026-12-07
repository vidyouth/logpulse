"""PredictionAgent (Day 2): forecast failures before they happen.

Owner: PERSON B on Day 2.

This is the agent that turns "we detected an anomaly" into "we predicted a
failure", and it is the deliverable most teams will fake with a prompt. Do it
with a model and report a measured lead time.

Framing: supervised, horizon-based. For each (service, window) build a label
"does a labelled failure occur within the next H windows?" and train a
gradient-boosted classifier on the Day 1 feature table. The output is a risk
score per service per window, plus the horizon it was trained for.

Why this is honest: we train on the early part of the timeline and test on the
later part, so the reported lead time is out-of-sample. Say that out loud.

STATUS: skeleton, but `build_horizon_labels` and `train` are complete enough to
run. Tune `horizon_windows` against the data on Day 2.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..contracts import FEATURE_INPUT_COLUMNS, Evidence, Finding
from .base import Agent, AgentResult


def build_horizon_labels(
    features: pd.DataFrame,
    truth: pd.DataFrame,
    *,
    horizon_windows: int = 5,
) -> pd.Series:
    """1 if a labelled anomalous window occurs within the next H windows.

    `truth` comes from `logpulse.evaluation.label_windows`.
    """
    merged = features.merge(
        truth[["service", "window_start", "is_anomalous"]],
        on=["service", "window_start"],
        how="left",
    )
    merged["is_anomalous"] = merged["is_anomalous"].fillna(False).astype(int)

    labels = []
    for _, g in merged.groupby("service", observed=True):
        g = g.sort_values("window_start")
        future = (
            g["is_anomalous"][::-1]
            .rolling(horizon_windows, min_periods=1)
            .max()[::-1]
            .shift(-1)
            .fillna(0)
        )
        labels.append(future)
    return pd.concat(labels).sort_index().astype(int)


def train_test_split_in_time(
    features: pd.DataFrame, labels: pd.Series, *, train_fraction: float = 0.6
) -> tuple[pd.DataFrame, pd.Series, pd.DataFrame, pd.Series]:
    """Chronological split. Never shuffle time series - it leaks the future."""
    order = features["window_start"].argsort()
    features = features.iloc[order].reset_index(drop=True)
    labels = labels.iloc[order].reset_index(drop=True)
    cut = int(len(features) * train_fraction)
    return features.iloc[:cut], labels.iloc[:cut], features.iloc[cut:], labels.iloc[cut:]


class PredictionAgent(Agent):
    name = "prediction"
    requires = ("features",)
    provides = ("findings_prediction",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        from sklearn.ensemble import HistGradientBoostingClassifier  # noqa: PLC0415
        from sklearn.metrics import precision_recall_fscore_support, roc_auc_score  # noqa: PLC0415

        from ..evaluation import label_windows  # noqa: PLC0415

        features: pd.DataFrame = ctx["features"]
        events: pd.DataFrame | None = ctx.get("events")
        horizon = self.config.get("horizon_windows", 5)
        risk_threshold = self.config.get("risk_threshold", 0.5)

        if events is None or len(features) < 60:
            return AgentResult(
                agent=self.name, findings=[],
                stats={"skipped": "need events and at least 60 windows"},
            )

        truth = label_windows(events, window=self.config.get("window", "1min"))
        if not truth["is_anomalous"].any():
            return AgentResult(
                agent=self.name, findings=[],
                stats={"skipped": "no labelled anomalies, cannot train a predictor"},
            )

        labels = build_horizon_labels(features, truth, horizon_windows=horizon)
        X_cols = [c for c in FEATURE_INPUT_COLUMNS if c in features.columns]
        X_train, y_train, X_test, y_test = train_test_split_in_time(features, labels)

        if y_train.nunique() < 2:
            return AgentResult(
                agent=self.name, findings=[],
                stats={"skipped": "training split has only one class; widen the horizon"},
            )

        model = HistGradientBoostingClassifier(
            max_iter=self.config.get("max_iter", 200),
            learning_rate=self.config.get("learning_rate", 0.1),
            random_state=42,
        ).fit(X_train[X_cols].fillna(0.0), y_train)

        proba = model.predict_proba(X_test[X_cols].fillna(0.0))[:, 1]

        metrics: dict[str, Any] = {"horizon_windows": horizon,
                                   "train_rows": len(X_train), "test_rows": len(X_test)}
        if y_test.nunique() > 1:
            p, r, f1, _ = precision_recall_fscore_support(
                y_test, (proba >= risk_threshold).astype(int),
                average="binary", zero_division=0,
            )
            metrics.update(
                precision=round(float(p), 3), recall=round(float(r), 3),
                f1=round(float(f1), 3), roc_auc=round(float(roc_auc_score(y_test, proba)), 3),
            )

        findings: list[Finding] = []
        for i, risk in enumerate(proba):
            if risk < risk_threshold:
                continue
            row = X_test.iloc[i]
            findings.append(
                Finding(
                    service=str(row["service"]),
                    window_start=row["window_start"],
                    window_end=row["window_end"],
                    score=float(risk),
                    detector="failure_forecast",
                    predicted=True,
                    title=(
                        f"{row['service']}: {risk:.0%} risk of failure within the next "
                        f"{horizon} windows"
                    ),
                    evidence=Evidence(
                        metric="predicted_failure_risk",
                        observed=float(risk),
                        baseline=float(risk_threshold),
                        deviation=float(risk - risk_threshold),
                        extra={
                            "model": "HistGradientBoostingClassifier",
                            "horizon_windows": horizon,
                            "trained_out_of_sample": True,
                            "risk_band": "HIGH" if risk > 0.75 else "MEDIUM",
                        },
                    ),
                )
            )

        return AgentResult(agent=self.name, findings=findings,
                           stats={**metrics, "findings": len(findings)})


# TODO (Day 2), in priority order:
#  1. Report lead time on the TEST split only, and put that number on a slide.
#  2. Try horizon_windows in {3, 5, 10} and show how lead time trades against
#     precision. That trade-off curve is a strong answer to "how far ahead?".
#  3. Add feature importance (permutation importance) so each prediction can say
#     which signals drove it - the advisor needs that to explain itself.
#  4. If time allows: a survival / time-to-event model instead of a fixed
#     horizon, which gives "expected minutes to failure" rather than a band.
