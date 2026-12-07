"""Orchestrator: runs the agent graph over a shared blackboard context.

This is the "system of collaborating agents" the brief asks for, and it is
ordinary Python: a dependency-ordered run with a shared context dict, per-agent
timing, and failure isolation so one broken agent cannot sink the demo.

Detector agents can run concurrently because they only read `features`/`events`
and write their own findings list.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import pandas as pd

from .agents.base import Agent, AgentResult
from .contracts import Finding, findings_to_frame

log = logging.getLogger("logpulse")


@dataclass
class PipelineReport:
    results: list[AgentResult] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    context_keys: list[str] = field(default_factory=list)

    #: agents whose failure means there is no usable output at all. Every other
    #: agent failing degrades the result but the run still completes.
    CRITICAL_AGENTS = ("ingest", "metrics", "evidence")

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    @property
    def failed_agents(self) -> list[str]:
        return [r.agent for r in self.results if not r.ok]

    @property
    def degraded(self) -> bool:
        """True when something failed but the run still produced findings."""
        return bool(self.failed_agents) and not self.critical_failure

    @property
    def critical_failure(self) -> bool:
        return any(a in self.CRITICAL_AGENTS for a in self.failed_agents)

    def insights(self, *, top: int = 5) -> dict[str, Any]:
        """Short "what happened and where" summary for the dashboard.

        Derived purely from the consensus findings, so it can never disagree
        with findings.parquet. Highest score first for the top list; services
        ranked by their worst finding.
        """
        fs = sorted(self.findings, key=lambda f: (-f.score, f.window_start))
        services: dict[str, dict[str, Any]] = {}
        for f in sorted(self.findings, key=lambda f: f.window_start):
            s = services.setdefault(
                f.service,
                {
                    "service": f.service,
                    "findings": 0,
                    "max_score": 0.0,
                    "first_window": str(f.window_start),
                    "last_window": str(f.window_start),
                    "by_severity": {},
                },
            )
            s["findings"] += 1
            s["max_score"] = round(max(s["max_score"], f.score), 3)
            s["last_window"] = str(f.window_start)
            s["by_severity"][f.severity] = s["by_severity"].get(f.severity, 0) + 1
        return {
            "total_findings": len(fs),
            "by_severity": {
                k: sum(1 for f in fs if f.severity == k)
                for k in ("CRITICAL", "HIGH", "MEDIUM", "LOW")
            },
            "top_anomalies": [
                {
                    "finding_id": f.finding_id,
                    "service": f.service,
                    "window_start": str(f.window_start),
                    "window_end": str(f.window_end),
                    "severity": f.severity,
                    "score": round(f.score, 3),
                    "title": f.title,
                    "detectors": f.evidence.extra.get("voting_detectors", [f.detector]),
                    "metric": f.evidence.metric,
                    "observed": round(float(f.evidence.observed), 4),
                    "baseline": round(float(f.evidence.baseline), 4),
                    "sample_line": (
                        f.evidence.sample_lines[0][:240]
                        if f.evidence.sample_lines
                        else ""
                    ),
                }
                for f in fs[:top]
            ],
            "affected_services": sorted(
                services.values(), key=lambda s: -s["max_score"]
            ),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "degraded": self.degraded,
            "critical_failure": self.critical_failure,
            "failed_agents": self.failed_agents,
            "agents": [
                {
                    "agent": r.agent,
                    "ok": r.ok,
                    "duration_s": round(r.duration_s, 3),
                    "findings": len(r.findings),
                    "error": r.error,
                    "stats": r.stats,
                }
                for r in self.results
            ],
            "total_findings": len(self.findings),
            "insights": self.insights(),
            "context_keys": self.context_keys,
        }

    def summary(self) -> str:
        lines = ["", "=" * 72, "LogPulse pipeline report", "=" * 72]
        for r in self.results:
            flag = "ok " if r.ok else "FAIL"
            lines.append(
                f"[{flag}] {r.agent:<12} {r.duration_s:6.2f}s  findings={len(r.findings):<5} {r.error}"
            )
            for k, v in r.stats.items():
                if isinstance(v, (list, dict)) and len(str(v)) > 160:
                    v = str(v)[:157] + "..."
                lines.append(f"        {k}: {v}")
        lines.append("-" * 72)
        if self.failed_agents:
            mode = (
                "CRITICAL FAILURE"
                if self.critical_failure
                else "DEGRADED RUN (completed without them)"
            )
            lines.append(f"{mode}: failed agents = {self.failed_agents}")
        lines.append(f"total consensus findings: {len(self.findings)}")
        lines.append("=" * 72)
        return "\n".join(lines)


class Orchestrator:
    """Run a list of agents. Agents whose `provides` start with 'findings_'
    are treated as detectors and may run in parallel."""

    def __init__(
        self, agents: Sequence[Agent], *, parallel_detectors: bool = True
    ) -> None:
        self.agents = list(agents)
        self.parallel_detectors = parallel_detectors

    @staticmethod
    def _is_detector(agent: Agent) -> bool:
        return any(p.startswith("findings_") for p in agent.provides)

    def run(self, ctx: dict[str, Any] | None = None) -> PipelineReport:
        ctx = ctx if ctx is not None else {}
        report = PipelineReport()
        pending_detectors: list[Agent] = []

        for agent in self.agents:
            if self._is_detector(agent):
                pending_detectors.append(agent)
                continue
            if pending_detectors:
                self._run_detectors(pending_detectors, ctx, report)
                pending_detectors = []
            log.info("running agent %s", agent.name)
            result = agent(ctx)
            ctx.setdefault("agent_stats", {})[result.agent] = result.stats
            report.results.append(result)
            report.findings.extend(result.findings)
            if not result.ok:
                log.warning("agent %s failed: %s", agent.name, result.error)

        if pending_detectors:
            self._run_detectors(pending_detectors, ctx, report)

        # the evidence agent publishes the final consensus list
        if "findings" in ctx and isinstance(ctx["findings"], list):
            report.findings = ctx["findings"]
        report.context_keys = sorted(ctx.keys())
        return report

    def _run_detectors(
        self, detectors: list[Agent], ctx: dict[str, Any], report: PipelineReport
    ) -> None:
        if self.parallel_detectors and len(detectors) > 1:
            with ThreadPoolExecutor(max_workers=len(detectors)) as pool:
                results = list(pool.map(lambda a: a(ctx), detectors))
        else:
            results = [a(ctx) for a in detectors]

        raw: list[Finding] = list(ctx.get("findings_raw") or [])
        for agent, result in zip(detectors, results):
            report.results.append(result)
            ctx.setdefault("agent_stats", {})[result.agent] = result.stats
            raw.extend(result.findings)
            for key in agent.provides:
                if key.startswith("findings_"):
                    ctx[key] = result.findings
            if not result.ok:
                log.warning("detector %s failed: %s", agent.name, result.error)
        ctx["findings_raw"] = raw


# ---------------------------------------------------------------------------
# default Day 1 pipeline
# ---------------------------------------------------------------------------


def build_day1_pipeline(**config: Any) -> Orchestrator:
    from .agents.evidence_agent import EvidenceAgent
    from .agents.exploration_agent import ExplorationAgent
    from .agents.ingest_agent import IngestAgent
    from .agents.metrics_agent import MetricsAgent
    from .agents.ml_agent import MLAgent
    from .agents.sequence_agent import SequenceAgent
    from .agents.statistical_agent import StatisticalAgent

    return Orchestrator(
        [
            IngestAgent(**config.get("ingest", {})),
            MetricsAgent(**config.get("metrics", {})),
            StatisticalAgent(**config.get("statistical", {})),
            MLAgent(**config.get("ml", {})),
            SequenceAgent(**config.get("sequence", {})),
            EvidenceAgent(**config.get("evidence", {})),
            ExplorationAgent(**config.get("exploration", {})),
        ]
    )


def save_outputs(
    report: PipelineReport, ctx: dict[str, Any], out_dir: str | Path
) -> dict[str, str]:
    """Write everything the dashboard and the evaluator need."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}

    findings_df = findings_to_frame(report.findings)
    if not findings_df.empty:
        flat = findings_df.copy()
        flat["evidence"] = flat["evidence"].apply(json.dumps, default=str)
        flat.to_parquet(out / "findings.parquet", index=False)
        written["findings"] = str(out / "findings.parquet")

    raw = ctx.get("findings_raw_enriched") or ctx.get("findings_raw") or []
    raw_df = findings_to_frame(raw)
    if not raw_df.empty:
        flat = raw_df.copy()
        flat["evidence"] = flat["evidence"].apply(json.dumps, default=str)
        flat.to_parquet(out / "findings_raw.parquet", index=False)
        written["findings_raw"] = str(out / "findings_raw.parquet")

    feats: pd.DataFrame | None = ctx.get("features")
    if feats is not None and not feats.empty:
        feats.to_parquet(out / "features.parquet", index=False)
        written["features"] = str(out / "features.parquet")

    payload = report.to_dict()
    payload["consensus_weights"] = ctx.get(
        "consensus_weights"
    )  # which weights, and where from
    (out / "pipeline_report.json").write_text(
        json.dumps(payload, indent=2, default=str)
    )
    written["report"] = str(out / "pipeline_report.json")
    return written
