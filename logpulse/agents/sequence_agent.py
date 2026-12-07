"""SequenceAgent: template-sequence anomalies.

Owner: PERSON D (second lane) or PERSON C if D is busy.

Volume and error-rate detectors miss the failure that logs *quietly but
differently*: a rare template appearing, or a normal template appearing in an
abnormal order. This agent works on the event stream rather than the window
aggregates, so it catches that class.

Detectors
---------
rare_template    template whose global frequency is below a percentile
first_seen       template never observed during the baseline period
markov_surprise  low-probability template -> template transition per service
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pandas as pd

from ..contracts import Evidence, Finding
from .base import Agent, AgentResult


def rare_templates(
    events: pd.DataFrame, *, percentile: float = 1.0, min_count: int = 1
) -> pd.DataFrame:
    """Events whose template is globally rare."""
    counts = events["template_id"].value_counts()
    if counts.empty:
        return events.iloc[0:0]
    cutoff = max(min_count, np.percentile(counts.to_numpy(), percentile))
    rare = set(counts[counts <= cutoff].index)
    return events[events["template_id"].isin(rare)]


def first_seen_templates(events: pd.DataFrame, *, baseline_fraction: float = 0.3) -> pd.DataFrame:
    """Templates that never appear in the baseline period."""
    if events.empty:
        return events
    t_min, t_max = events["ts"].min(), events["ts"].max()
    cutoff = t_min + (t_max - t_min) * baseline_fraction
    known = set(events.loc[events["ts"] <= cutoff, "template_id"].unique())
    novel = events[(events["ts"] > cutoff) & (~events["template_id"].isin(known))]
    # one finding per (service, template) first occurrence, not per line
    return novel.sort_values("ts").drop_duplicates(subset=["service", "template_id"])


def markov_surprise(
    events: pd.DataFrame, *, baseline_fraction: float = 0.3, surprise_threshold: float = 8.0
) -> pd.DataFrame:
    """Score template transitions by -log2 P(next | current), learned on the
    baseline period. High surprise = a sequence the system has not done before.
    """
    if events.empty:
        return events.iloc[0:0]

    ev = events.sort_values(["service", "ts"]).copy()
    t_min, t_max = ev["ts"].min(), ev["ts"].max()
    cutoff = t_min + (t_max - t_min) * baseline_fraction

    trans: dict[str, Counter] = defaultdict(Counter)
    totals: Counter = Counter()
    for _, g in ev[ev["ts"] <= cutoff].groupby("service", observed=True):
        seq = g["template_id"].tolist()
        for a, b in zip(seq, seq[1:]):
            trans[a][b] += 1
            totals[a] += 1

    rows = []
    for service, g in ev.groupby("service", observed=True):
        seq = g["template_id"].tolist()
        idx = g.index.tolist()
        for pos in range(1, len(seq)):
            a, b = seq[pos - 1], seq[pos]
            total = totals.get(a, 0)
            if total == 0:
                continue  # unseen source state: first_seen covers it
            p = (trans[a][b] + 0.5) / (total + 0.5 * (len(trans[a]) + 1))
            surprise = -np.log2(p)
            if surprise >= surprise_threshold:
                rows.append({"_index": idx[pos], "_surprise": float(surprise),
                             "_from": a, "_to": b})
    if not rows:
        return ev.iloc[0:0]
    hits = pd.DataFrame(rows).set_index("_index")
    out = ev.loc[hits.index].join(hits)
    # collapse to one finding per (service, transition)
    return out.sort_values("_surprise", ascending=False).drop_duplicates(
        subset=["service", "_from", "_to"]
    )


def _window_bounds(ts: pd.Timestamp, window: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    offset = pd.tseries.frequencies.to_offset(window)
    start = ts.floor(window)
    return start, start + offset


class SequenceAgent(Agent):
    name = "sequence"
    requires = ("events",)
    provides = ("findings_sequence",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        events: pd.DataFrame = ctx["events"]
        window = ctx.get("window") or self.config.get("window", "1min")
        if events.empty:
            return AgentResult(agent=self.name, findings=[], stats={"rows": 0})

        ev = events.dropna(subset=["ts"])
        findings: list[Finding] = []

        # 1. templates never seen in the baseline period
        novel = first_seen_templates(ev, baseline_fraction=self.config.get("baseline_fraction", 0.3))
        for _, row in novel.iterrows():
            w_start, w_end = _window_bounds(row["ts"], window)
            findings.append(
                Finding(
                    service=str(row["service"]),
                    window_start=w_start,
                    window_end=w_end,
                    score=0.75 if row["is_error"] else 0.5,
                    detector="first_seen_template",
                    title=f"new log template on {row['service']} never seen during normal operation",
                    evidence=Evidence(
                        metric="new_template",
                        observed=1.0,
                        baseline=0.0,
                        deviation=1.0,
                        sample_lines=[str(row["message"])[:400]],
                        top_templates=[{"template_id": str(row["template_id"]),
                                        "template": str(row["template"])}],
                        affected_components=[str(row["component"])],
                        affected_nodes=[str(row["node"])] if row["node"] else [],
                        extra={"level": str(row["level"]),
                               "source_file": str(row["source_file"]),
                               "line_no": int(row["raw_line_no"])},
                    ),
                )
            )

        # 2. globally rare templates (error-level only, to keep precision up)
        rare = rare_templates(ev[ev["is_error"]], percentile=self.config.get("rare_percentile", 1.0))
        for (service, template_id), g in rare.groupby(["service", "template_id"], observed=True):
            row = g.iloc[0]
            w_start, w_end = _window_bounds(row["ts"], window)
            findings.append(
                Finding(
                    service=str(service),
                    window_start=w_start,
                    window_end=w_end,
                    score=0.6,
                    detector="rare_template",
                    title=f"rare error template on {service} ({len(g)} occurrence(s))",
                    evidence=Evidence(
                        metric="template_frequency",
                        observed=float(len(g)),
                        baseline=0.0,
                        deviation=float(len(g)),
                        sample_lines=[str(m)[:400] for m in g["message"].head(5)],
                        top_templates=[{"template_id": str(template_id),
                                        "template": str(row["template"])}],
                        affected_nodes=sorted({str(n) for n in g["node"] if n})[:10],
                    ),
                )
            )

        # 3. improbable template transitions
        surprises = markov_surprise(
            ev, surprise_threshold=self.config.get("surprise_threshold", 8.0)
        )
        for _, row in surprises.head(self.config.get("max_markov_findings", 50)).iterrows():
            w_start, w_end = _window_bounds(row["ts"], window)
            s = float(row["_surprise"])
            findings.append(
                Finding(
                    service=str(row["service"]),
                    window_start=w_start,
                    window_end=w_end,
                    score=float(np.clip(s / 16.0, 0.0, 1.0)),
                    detector="markov_surprise",
                    title=f"improbable event sequence on {row['service']} ({s:.1f} bits of surprise)",
                    evidence=Evidence(
                        metric="transition_surprise_bits",
                        observed=s,
                        baseline=0.0,
                        deviation=s,
                        sample_lines=[str(row["message"])[:400]],
                        extra={"from_template": str(row["_from"]),
                               "to_template": str(row["_to"])},
                    ),
                )
            )

        return AgentResult(
            agent=self.name,
            findings=findings,
            stats={
                "findings": len(findings),
                "first_seen_templates": int(len(novel)),
                "rare_template_groups": int(rare.groupby(["service", "template_id"]).ngroups) if len(rare) else 0,
                "markov_surprises": int(len(surprises)),
            },
        )
