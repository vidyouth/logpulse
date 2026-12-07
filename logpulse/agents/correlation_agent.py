"""CorrelationAgent (Day 2): group findings into incidents and rank root cause.

Owner: PERSON A on Day 2.

Day 1 gives us independent findings. A judge will immediately ask: "five
services are all red — which one broke?" This agent answers that, and it
answers it with graph arithmetic rather than by asking a model.

Method
------
1. Cluster findings that overlap in time into one incident (`correlation_id`).
2. Inside an incident, build a directed graph: service X -> service Y when X's
   anomaly starts before Y's and they overlap. Earliest-onset services are
   upstream.
3. Rank root-cause candidates by onset order, then by how many downstream
   services they reach, then by severity.

The dependency graph can also be seeded from observed call patterns if the logs
carry request ids - OpenStack's `req-<uuid>` makes that possible, and it is a
strong upgrade if there is time.

STATUS: skeleton. `correlate` and `rank_root_causes` work; the request-id
dependency inference is the TODO.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any, Sequence

import pandas as pd

from ..contracts import Finding
from .base import Agent, AgentResult


def correlate(
    findings: Sequence[Finding], *, gap: pd.Timedelta = pd.Timedelta("5min")
) -> list[Finding]:
    """Assign a shared `correlation_id` to findings that form one incident.

    Two findings belong to the same incident if their windows are within `gap`
    of each other. Single-linkage over a time-sorted list, so it is O(n log n).
    """
    if not findings:
        return []

    ordered = sorted(findings, key=lambda f: pd.Timestamp(f.window_start))
    incident_start = pd.Timestamp(ordered[0].window_start)
    last_end = pd.Timestamp(ordered[0].window_end)
    group: list[Finding] = []
    groups: list[list[Finding]] = []

    for f in ordered:
        start = pd.Timestamp(f.window_start)
        if group and start - last_end > gap:
            groups.append(group)
            group = []
            incident_start = start
        group.append(f)
        last_end = max(last_end, pd.Timestamp(f.window_end))
    if group:
        groups.append(group)

    out: list[Finding] = []
    for g in groups:
        first = min(pd.Timestamp(f.window_start) for f in g)
        cid = "INC-" + hashlib.sha1(str(first).encode()).hexdigest()[:8]
        for f in g:
            f.correlation_id = cid
            out.append(f)
    return out


def build_service_graph(incident: Sequence[Finding]) -> dict[str, set[str]]:
    """service -> services that went bad after it. Edges point downstream."""
    onset: dict[str, pd.Timestamp] = {}
    for f in incident:
        start = pd.Timestamp(f.window_start)
        if f.service not in onset or start < onset[f.service]:
            onset[f.service] = start

    graph: dict[str, set[str]] = defaultdict(set)
    for a, t_a in onset.items():
        for b, t_b in onset.items():
            if a != b and t_a < t_b:
                graph[a].add(b)
    return dict(graph)


def rank_root_causes(incident: Sequence[Finding]) -> list[dict[str, Any]]:
    """Rank services by how likely they are the origin of this incident."""
    if not incident:
        return []

    graph = build_service_graph(incident)
    onset: dict[str, pd.Timestamp] = {}
    severity: dict[str, float] = {}
    for f in incident:
        start = pd.Timestamp(f.window_start)
        if f.service not in onset or start < onset[f.service]:
            onset[f.service] = start
        severity[f.service] = max(severity.get(f.service, 0.0), f.score)

    first = min(onset.values())
    ranked = []
    for service, t in onset.items():
        downstream = len(graph.get(service, set()))
        lead_seconds = (t - first).total_seconds()
        # earliest onset dominates; reach and severity break ties
        confidence = (
            0.6 * (1.0 if t == first else max(0.0, 1.0 - lead_seconds / 600.0))
            + 0.25 * min(downstream / 3.0, 1.0)
            + 0.15 * severity[service]
        )
        ranked.append(
            {
                "service": service,
                "onset": str(t),
                "seconds_after_incident_start": lead_seconds,
                "downstream_services": sorted(graph.get(service, set())),
                "downstream_count": downstream,
                "max_severity_score": round(severity[service], 3),
                "root_cause_confidence": round(min(confidence, 1.0), 3),
            }
        )
    return sorted(ranked, key=lambda r: -r["root_cause_confidence"])


# TODO (Day 2): infer real dependency edges from request ids.
# OpenStack logs carry `req-<uuid>` across services for one API call, so a
# request id seen in nova-api then nova-scheduler then nova-compute gives a
# measured call graph instead of one inferred from timing alone.
def infer_dependencies_from_request_ids(events: pd.DataFrame) -> dict[str, set[str]]:
    raise NotImplementedError("Day 2: group events by req id, order by ts, emit edges")


class CorrelationAgent(Agent):
    name = "correlation"
    requires = ("findings",)
    provides = ("incidents",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        gap = pd.Timedelta(self.config.get("incident_gap", "5min"))
        findings: list[Finding] = list(ctx["findings"])
        correlated = correlate(findings, gap=gap)

        incidents: dict[str, dict[str, Any]] = {}
        by_cid: dict[str, list[Finding]] = defaultdict(list)
        for f in correlated:
            by_cid[f.correlation_id].append(f)

        for cid, group in by_cid.items():
            ranked = rank_root_causes(group)
            incidents[cid] = {
                "correlation_id": cid,
                "start": str(min(pd.Timestamp(f.window_start) for f in group)),
                "end": str(max(pd.Timestamp(f.window_end) for f in group)),
                "services": sorted({f.service for f in group}),
                "finding_count": len(group),
                "max_score": round(max(f.score for f in group), 3),
                "root_cause_ranking": ranked,
                "likely_root_cause": ranked[0]["service"] if ranked else None,
            }

        ctx["findings"] = correlated
        ctx["incidents"] = incidents
        return AgentResult(
            agent=self.name,
            findings=correlated,
            payload=incidents,
            stats={
                "incidents": len(incidents),
                "findings_correlated": len(correlated),
                "incident_gap": str(gap),
            },
        )
