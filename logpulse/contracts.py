"""
LogPulse data contracts.

EVERY agent reads and writes these shapes. This file is the single source of
truth for the team: five people build in parallel against it.

RULE: do not rename a field without announcing it to the whole team. Add new
optional fields freely; renaming breaks someone else's lane.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Literal, Sequence

import pandas as pd

# ===========================================================================
# LAYER 1 - parsed log events.  Produced by IngestAgent, consumed by everyone.
# One row per log line.
# ===========================================================================

PARSED_SCHEMA: dict[str, str] = {
    "ts": "datetime64[ns]",      # event time (naive, dataset-local)
    "dataset": "string",         # "openstack" | "bgl" | ...
    "service": "string",         # logical service, e.g. "nova-compute"
    "component": "string",       # finer emitter, e.g. "nova.compute.manager"
    "node": "string",            # host / node id, "" when unknown
    "level": "string",           # DEBUG|INFO|WARNING|ERROR|FATAL|...
    "template_id": "string",     # log template cluster id, e.g. "E42"
    "template": "string",        # masked template text
    "message": "string",         # original message body
    "entity_id": "string",       # instance / block / job id (used for labels)
    "is_error": "bool",          # level in ERROR_LEVELS
    "label": "int8",             # 1 anomalous, 0 normal, -1 unknown
    "raw_line_no": "int64",      # line number in source file (for evidence)
    "source_file": "string",
}

PARSED_COLUMNS: list[str] = list(PARSED_SCHEMA)

ERROR_LEVELS: set[str] = {
    "ERROR", "ERR", "CRITICAL", "CRIT", "FATAL", "ALERT",
    "SEVERE", "FAILURE", "EMERGENCY", "PANIC",
}
WARN_LEVELS: set[str] = {"WARN", "WARNING", "NOTICE"}

LABEL_ANOMALY = 1
LABEL_NORMAL = 0
LABEL_UNKNOWN = -1


def empty_parsed() -> pd.DataFrame:
    """An empty frame with the exact parsed schema. Use as a starting point."""
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in PARSED_SCHEMA.items()})


def coerce_parsed(df: pd.DataFrame) -> pd.DataFrame:
    """Fill missing contract columns with defaults and cast dtypes.

    Call this at the end of every parser so downstream lanes get one shape.
    """
    out = df.copy()
    defaults: dict[str, Any] = {
        "dataset": "", "service": "", "component": "", "node": "",
        "level": "INFO", "template_id": "", "template": "", "message": "",
        "entity_id": "", "source_file": "",
        "is_error": False, "label": LABEL_UNKNOWN, "raw_line_no": -1,
    }
    for col, dtype in PARSED_SCHEMA.items():
        if col not in out.columns:
            out[col] = defaults.get(col, pd.NA)
        if col == "ts":
            out[col] = pd.to_datetime(out[col], errors="coerce")
        elif dtype == "bool":
            out[col] = out[col].fillna(False).astype(bool)
        elif dtype.startswith("int"):
            out[col] = pd.to_numeric(out[col], errors="coerce").fillna(-1).astype(dtype)
        else:
            out[col] = out[col].astype("string").fillna("")
    return out[PARSED_COLUMNS]


def validate_parsed(df: pd.DataFrame, *, strict: bool = True) -> list[str]:
    """Return a list of contract violations. Empty list means valid.

    Every lane should call this in its tests. `strict` also rejects null ts.
    """
    problems: list[str] = []
    for col in PARSED_COLUMNS:
        if col not in df.columns:
            problems.append(f"missing column: {col}")
    if problems:
        return problems
    if not pd.api.types.is_datetime64_any_dtype(df["ts"]):
        problems.append("ts is not datetime64")
    if strict and df["ts"].isna().any():
        problems.append(f"{int(df['ts'].isna().sum())} rows have null ts")
    if df["service"].eq("").all() and len(df):
        problems.append("service is empty for every row - correlation will not work")
    bad_labels = set(df["label"].unique()) - {LABEL_ANOMALY, LABEL_NORMAL, LABEL_UNKNOWN}
    if bad_labels:
        problems.append(f"label has values outside -1/0/1: {sorted(bad_labels)}")
    return problems


# ===========================================================================
# LAYER 2 - windowed features.  Produced by MetricsAgent.
# One row per (service, window_start). This is what detectors score.
# ===========================================================================

FEATURE_SCHEMA: dict[str, str] = {
    "service": "string",
    "window_start": "datetime64[ns]",
    "window_end": "datetime64[ns]",
    # volume
    "log_count": "float64",
    "error_count": "float64",
    "warn_count": "float64",
    "error_rate": "float64",          # error_count / log_count
    # diversity / novelty
    "unique_templates": "float64",
    "new_template_count": "float64",  # templates unseen in the baseline period
    "template_entropy": "float64",
    # burstiness
    "max_burst_per_min": "float64",
    "inter_arrival_std": "float64",
    # severity mix
    "fatal_count": "float64",
    "distinct_components": "float64",
    "distinct_nodes": "float64",
    # derived trend features (filled by MetricsAgent.add_trend_features)
    "error_rate_delta": "float64",    # vs previous window
    "error_rate_ewma": "float64",
    "log_count_zscore": "float64",
    "error_count_zscore": "float64",
}

FEATURE_COLUMNS: list[str] = list(FEATURE_SCHEMA)

# Columns a detector may use as model input. Keep the key columns out.
FEATURE_INPUT_COLUMNS: list[str] = [
    c for c in FEATURE_COLUMNS if c not in {"service", "window_start", "window_end"}
]


def empty_features() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in FEATURE_SCHEMA.items()})


def validate_features(df: pd.DataFrame) -> list[str]:
    problems = [f"missing column: {c}" for c in FEATURE_COLUMNS if c not in df.columns]
    if problems:
        return problems
    if df[["service", "window_start"]].duplicated().any():
        problems.append("duplicate (service, window_start) rows")
    return problems


# ===========================================================================
# LAYER 3 - findings.  Produced by every detector agent, merged by the
# orchestrator, rendered by the dashboard, explained by the advisor.
# ===========================================================================

Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]

SEVERITY_ORDER: dict[str, int] = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}


def score_to_severity(score: float) -> Severity:
    """One shared mapping so every agent reports severity the same way."""
    if score >= 0.85:
        return "CRITICAL"
    if score >= 0.65:
        return "HIGH"
    if score >= 0.40:
        return "MEDIUM"
    return "LOW"


@dataclass
class Evidence:
    """Why a finding fired. The dashboard shows this verbatim; the advisor LLM
    is only ever given this, never raw logs."""
    metric: str = ""                      # e.g. "error_rate"
    observed: float = 0.0
    baseline: float = 0.0
    deviation: float = 0.0                # z-score, ratio, or model score
    sample_lines: list[str] = field(default_factory=list)   # <= 10 raw lines
    top_templates: list[dict[str, Any]] = field(default_factory=list)
    affected_components: list[str] = field(default_factory=list)
    affected_nodes: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Finding:
    """THE unit of output for Day 1. Detectors return list[Finding]."""
    service: str
    window_start: datetime
    window_end: datetime
    score: float                  # 0..1, higher = more anomalous
    detector: str                 # e.g. "zscore_error_rate", "iforest"
    title: str = ""               # one line, human readable
    severity: Severity = "LOW"
    evidence: Evidence = field(default_factory=Evidence)
    # filled on Day 2
    correlation_id: str = ""      # groups findings into one incident
    predicted: bool = False       # came from the prediction agent
    finding_id: str = ""

    def __post_init__(self) -> None:
        self.score = float(max(0.0, min(1.0, self.score)))
        if self.severity == "LOW":
            self.severity = score_to_severity(self.score)
        if not self.title:
            self.title = f"{self.detector} fired on {self.service}"
        if not self.finding_id:
            key = f"{self.service}|{self.window_start}|{self.detector}|{self.evidence.metric}"
            self.finding_id = hashlib.sha1(key.encode()).hexdigest()[:12]

    def to_row(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "service": self.service,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "detector": self.detector,
            "score": self.score,
            "severity": self.severity,
            "title": self.title,
            "metric": self.evidence.metric,
            "observed": self.evidence.observed,
            "baseline": self.evidence.baseline,
            "deviation": self.evidence.deviation,
            "correlation_id": self.correlation_id,
            "predicted": self.predicted,
            "evidence": self.evidence.to_dict(),
        }


FINDING_COLUMNS: list[str] = [
    "finding_id", "service", "window_start", "window_end", "detector",
    "score", "severity", "title", "metric", "observed", "baseline",
    "deviation", "correlation_id", "predicted", "evidence",
]


def findings_to_frame(findings: Sequence[Finding]) -> pd.DataFrame:
    """Flatten findings for the dashboard, the evaluator and Parquet."""
    if not findings:
        return pd.DataFrame(columns=FINDING_COLUMNS)
    df = pd.DataFrame([f.to_row() for f in findings])
    return df.sort_values(["window_start", "score"], ascending=[True, False]).reset_index(drop=True)
