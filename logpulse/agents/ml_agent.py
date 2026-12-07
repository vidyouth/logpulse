"""MLAgent: unsupervised multivariate anomaly detection on the feature table.

Owner: PERSON D.

Isolation Forest is the primary model: it is fast, needs no labels, and handles
the many-feature case the statistical agent cannot (one feature at a time).
Local Outlier Factor runs as a second opinion so the ensemble has two
independent ML votes.

Training is fit on the quiet baseline period where possible, so "normal" is
learned from normal data rather than from the whole file including the failure.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..contracts import FEATURE_INPUT_COLUMNS, Evidence, Finding
from .base import Agent, AgentResult


def _prepare_matrix(feats: pd.DataFrame, columns: list[str]) -> tuple[np.ndarray, list[str]]:
    usable = [c for c in columns if c in feats.columns and feats[c].notna().any()]
    X = feats[usable].astype(float).replace([np.inf, -np.inf], np.nan).fillna(0.0).to_numpy()
    return X, usable


def _top_contributors(
    row: np.ndarray, baseline_mean: np.ndarray, baseline_std: np.ndarray, columns: list[str], k: int = 3
) -> list[dict[str, Any]]:
    """Which features pushed this window out? Needed for explainability."""
    std = np.where(baseline_std == 0, 1.0, baseline_std)
    z = (row - baseline_mean) / std
    order = np.argsort(-np.abs(z))[:k]
    return [
        {
            "feature": columns[i],
            "value": float(row[i]),
            "baseline": float(baseline_mean[i]),
            "z": float(z[i]),
        }
        for i in order
    ]


class MLAgent(Agent):
    name = "ml"
    requires = ("features",)
    provides = ("findings_ml",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        from sklearn.ensemble import IsolationForest  # noqa: PLC0415
        from sklearn.neighbors import LocalOutlierFactor  # noqa: PLC0415
        from sklearn.preprocessing import StandardScaler  # noqa: PLC0415

        feats: pd.DataFrame = ctx["features"]
        if len(feats) < 20:
            return AgentResult(agent=self.name, findings=[],
                               stats={"skipped": "need at least 20 windows"})

        contamination = self.config.get("contamination", 0.02)
        train_fraction = self.config.get("train_fraction", 0.4)
        random_state = self.config.get("random_state", 42)
        use_lof = self.config.get("use_lof", True)

        feats = feats.sort_values("window_start").reset_index(drop=True)
        X, columns = _prepare_matrix(feats, FEATURE_INPUT_COLUMNS)

        scaler = StandardScaler()
        Xs = scaler.fit_transform(X)

        # fit "normal" on the earliest slice, score everything
        n_train = max(20, int(len(Xs) * train_fraction))
        X_train = Xs[:n_train]
        baseline_mean = X[:n_train].mean(axis=0)
        baseline_std = X[:n_train].std(axis=0)

        iforest = IsolationForest(
            n_estimators=self.config.get("n_estimators", 300),
            contamination=contamination,
            random_state=random_state,
            n_jobs=-1,
        ).fit(X_train)

        # decision_function: negative = outlier. Convert to 0..1 anomaly score.
        raw = -iforest.decision_function(Xs)
        lo, hi = np.percentile(raw, 1), np.percentile(raw, 99)
        norm = np.clip((raw - lo) / (hi - lo + 1e-9), 0.0, 1.0)
        flagged = iforest.predict(Xs) == -1

        findings: list[Finding] = []
        for i in np.flatnonzero(flagged):
            row = feats.iloc[i]
            contributors = _top_contributors(X[i], baseline_mean, baseline_std, columns)
            top = contributors[0]["feature"] if contributors else "multivariate"
            findings.append(
                Finding(
                    service=str(row["service"]),
                    window_start=row["window_start"],
                    window_end=row["window_end"],
                    score=float(norm[i]),
                    detector="iforest",
                    title=f"{row['service']} looks structurally abnormal (driver: {top})",
                    evidence=Evidence(
                        metric=top,
                        observed=float(contributors[0]["value"]) if contributors else 0.0,
                        baseline=float(contributors[0]["baseline"]) if contributors else 0.0,
                        deviation=float(raw[i]),
                        extra={
                            "model": "IsolationForest",
                            "contamination": contamination,
                            "top_contributors": contributors,
                            "trained_on_windows": int(n_train),
                        },
                    ),
                )
            )

        lof_count = 0
        if use_lof and len(Xs) >= 50:
            lof = LocalOutlierFactor(
                n_neighbors=min(20, len(Xs) - 1), contamination=contamination
            )
            lof_flags = lof.fit_predict(Xs) == -1
            lof_scores = -lof.negative_outlier_factor_
            llo, lhi = np.percentile(lof_scores, 1), np.percentile(lof_scores, 99)
            lof_norm = np.clip((lof_scores - llo) / (lhi - llo + 1e-9), 0.0, 1.0)
            for i in np.flatnonzero(lof_flags):
                row = feats.iloc[i]
                contributors = _top_contributors(X[i], baseline_mean, baseline_std, columns)
                lof_count += 1
                findings.append(
                    Finding(
                        service=str(row["service"]),
                        window_start=row["window_start"],
                        window_end=row["window_end"],
                        score=float(lof_norm[i]),
                        detector="lof",
                        title=f"{row['service']} is a local density outlier",
                        evidence=Evidence(
                            metric=contributors[0]["feature"] if contributors else "multivariate",
                            observed=float(contributors[0]["value"]) if contributors else 0.0,
                            baseline=float(contributors[0]["baseline"]) if contributors else 0.0,
                            deviation=float(lof_scores[i]),
                            extra={"model": "LocalOutlierFactor",
                                   "top_contributors": contributors},
                        ),
                    )
                )

        return AgentResult(
            agent=self.name,
            findings=findings,
            stats={
                "findings": len(findings),
                "iforest_flagged": int(flagged.sum()),
                "lof_flagged": lof_count,
                "features_used": columns,
                "trained_on_windows": int(n_train),
            },
        )
