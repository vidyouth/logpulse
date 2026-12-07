"""AdvisorAgent (Day 2): the ONLY agent in LogPulse that calls a language model.

Owner: PERSON E on Day 2.

Read this before you touch it
-----------------------------
Everything upstream is deterministic. This agent's job is to turn structured
findings, incidents and recommendations into prose an engineer can act on, and
to answer natural-language questions about them.

Three hard rules, in order of importance:

1. **It never sees raw logs.** Its input is `Finding` objects and the
   recommendation rulebook's output - already scored, already evidenced. It is
   a writer, not a detector.

2. **Everything it says is verified against the data before we show it.**
   `verify_claims` re-checks every number and timestamp the model mentions.
   An unverified claim is labelled as such in the UI. This is the single most
   impressive thing we can show a panel that is suspicious of LLM output:
   we check the model's work with code.

3. **No API key means no crash.** `fallback_summary` renders the same
   information from templates. `scripts/run_pipeline.py` must keep working
   with every key unset. If that breaks, it is a P0.

STATUS: skeleton. `fallback_summary`, `build_context` and `verify_claims` are
written. The provider call is the TODO.
"""
from __future__ import annotations

import os
import re
from typing import Any, Sequence

import pandas as pd

from ..contracts import Finding
from .base import Agent, AgentResult

SYSTEM_PROMPT = """You are an SRE assistant inside LogPulse, a log anomaly
detection system. You are given findings that were detected by statistical and
machine-learning detectors, with their evidence, plus remediation
recommendations from a rulebook.

Rules you must follow:
- Explain only what the evidence supports. Never introduce a service, metric,
  timestamp or count that does not appear in the context.
- Quote numbers exactly as given.
- If the evidence is insufficient to answer, say so plainly.
- Be concise: an on-call engineer is reading this at 3am.
- You do not decide what is anomalous. That decision has already been made by
  the detectors. Do not second-guess their scores.
"""


# ---------------------------------------------------------------------------
# context construction: findings in, compact text out
# ---------------------------------------------------------------------------

def build_context(
    findings: Sequence[Finding],
    incidents: dict[str, Any] | None = None,
    recommendations: dict[str, list[dict[str, Any]]] | None = None,
    *,
    max_findings: int = 12,
) -> str:
    """Serialize the top findings into a compact, factual block.

    Deliberately excludes raw log lines beyond two samples per finding: the
    model should reason over the measured signals, not over log text.
    """
    top = sorted(findings, key=lambda f: -f.score)[:max_findings]
    parts: list[str] = []

    if incidents:
        parts.append("INCIDENTS")
        for cid, inc in list(incidents.items())[:5]:
            parts.append(
                f"- {cid}: {inc['start']} to {inc['end']}, services={inc['services']}, "
                f"likely_root_cause={inc.get('likely_root_cause')}, "
                f"max_score={inc['max_score']}"
            )
        parts.append("")

    parts.append("FINDINGS")
    for f in top:
        ev = f.evidence
        parts.append(
            f"- [{f.severity}] {f.service} {f.window_start} to {f.window_end}\n"
            f"  detector={f.detector} score={f.score:.3f}\n"
            f"  metric={ev.metric} observed={ev.observed:.4g} "
            f"baseline={ev.baseline:.4g} deviation={ev.deviation:.3g}\n"
            f"  components={ev.affected_components[:4]} nodes={ev.affected_nodes[:4]}"
        )
        if ev.extra.get("voting_detectors"):
            parts.append(f"  detectors_that_agreed={ev.extra['voting_detectors']}")
        if ev.extra.get("spike_classification"):
            parts.append(
                f"  spike_classification={ev.extra['spike_classification']} "
                f"({ev.extra.get('reason', '')})"
            )
        for line in ev.sample_lines[:2]:
            parts.append(f"  sample: {line[:200]}")
        if recommendations and f.finding_id in recommendations:
            for r in recommendations[f.finding_id][:2]:
                parts.append(
                    f"  recommended_action={r['action']!r} "
                    f"confidence={r['confidence']} rule={r['rule_id']}"
                )
        parts.append("")

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# verification: check the model's output against the data
# ---------------------------------------------------------------------------

NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")
TIME_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?\b")


def verify_claims(
    text: str, findings: Sequence[Finding], events: pd.DataFrame | None = None
) -> dict[str, Any]:
    """Check every service name, timestamp and number the model mentions.

    Returns a verification report the UI renders next to the prose. This is
    what makes LLM output defensible rather than decorative.
    """
    known_services = {f.service for f in findings}
    if events is not None and not events.empty:
        known_services |= set(events["service"].astype(str).unique())

    known_numbers: set[str] = set()
    for f in findings:
        ev = f.evidence
        for value in (f.score, ev.observed, ev.baseline, ev.deviation):
            known_numbers.add(f"{float(value):.4g}")
            known_numbers.add(f"{float(value):.2f}")
            known_numbers.add(str(int(round(float(value)))))

    known_times: set[str] = set()
    for f in findings:
        for t in (f.window_start, f.window_end):
            ts = pd.Timestamp(t)
            known_times.add(ts.strftime("%Y-%m-%d %H:%M"))
            known_times.add(ts.strftime("%Y-%m-%d %H:%M:%S"))
            known_times.add(ts.strftime("%Y-%m-%dT%H:%M"))

    # service names the model invented
    mentioned_services = {
        w for w in re.findall(r"\b[a-z][a-z0-9_.-]{2,}\b", text)
        if "-" in w or "." in w
    }
    unknown_services = sorted(
        s for s in mentioned_services
        if s not in known_services and not any(s in k or k in s for k in known_services)
    )

    unverified_times = sorted(
        t for t in TIME_RE.findall(text) if t.replace("T", " ")[:16] not in
        {k[:16] for k in known_times}
    )

    numbers = NUMBER_RE.findall(text)
    unverified_numbers = sorted(
        n for n in numbers
        if n.rstrip("%") not in known_numbers and len(n.rstrip("%")) > 2
    )

    problems = len(unknown_services) + len(unverified_times)
    return {
        "verified": problems == 0,
        "unknown_services": unknown_services[:10],
        "unverified_timestamps": unverified_times[:10],
        "unverified_numbers": unverified_numbers[:10],
        "note": (
            "All service names and timestamps in the explanation appear in the findings."
            if problems == 0
            else "The explanation mentions entities not present in the findings; treat it with caution."
        ),
    }


# ---------------------------------------------------------------------------
# fallback: full functionality with no model at all
# ---------------------------------------------------------------------------

def fallback_summary(
    findings: Sequence[Finding],
    incidents: dict[str, Any] | None = None,
    recommendations: dict[str, list[dict[str, Any]]] | None = None,
) -> str:
    """Template-rendered summary. Used when no API key is configured.

    This is not a degraded mode we apologise for - it is proof that the system
    does not depend on a model.
    """
    if not findings:
        return "No anomalies were detected above the configured threshold."

    top = sorted(findings, key=lambda f: -f.score)[:5]
    by_service: dict[str, int] = {}
    for f in findings:
        by_service[f.service] = by_service.get(f.service, 0) + 1
    worst = max(by_service.items(), key=lambda kv: kv[1])

    lines = [
        f"{len(findings)} anomalies across {len(by_service)} service(s). "
        f"{worst[0]} accounts for {worst[1]} of them.",
        "",
    ]

    if incidents:
        for cid, inc in list(incidents.items())[:3]:
            lines.append(
                f"Incident {cid} ran from {inc['start']} to {inc['end']} across "
                f"{', '.join(inc['services'])}. Most likely origin: "
                f"{inc.get('likely_root_cause', 'undetermined')}."
            )
        lines.append("")

    lines.append("Highest-scoring findings:")
    for f in top:
        ev = f.evidence
        lines.append(
            f"- [{f.severity}] {f.service} at {f.window_start}: {ev.metric} was "
            f"{ev.observed:.4g} against a baseline of {ev.baseline:.4g} "
            f"(deviation {ev.deviation:.3g}), flagged by {f.detector}."
        )
        if recommendations and f.finding_id in recommendations:
            r = recommendations[f.finding_id][0]
            lines.append(
                f"  Recommended: {r['action']} "
                f"(confidence {r['confidence']:.0%}, rule {r['rule_id']})"
            )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# the agent
# ---------------------------------------------------------------------------

def _provider_available() -> str | None:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return None


def call_model(provider: str, context: str, question: str, *, model: str | None = None) -> str:
    """TODO (Day 2): one call, low temperature, SYSTEM_PROMPT + context + question.

    Keep it boring. Wrap it in try/except and return "" on any failure so the
    agent falls back to templates rather than breaking the demo.
    """
    raise NotImplementedError("Day 2: implement the single provider call")


class AdvisorAgent(Agent):
    name = "advisor"
    requires = ("findings",)
    provides = ("advice",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        findings: list[Finding] = list(ctx["findings"])
        incidents = ctx.get("incidents")
        recommendations = ctx.get("recommendations")
        question = ctx.get("question") or self.config.get(
            "question", "Summarise what went wrong, the likely root cause, and what to do."
        )

        context = build_context(findings, incidents, recommendations)
        provider = _provider_available() if self.config.get("use_llm", True) else None

        text = ""
        source = "template"
        if provider:
            try:
                text = call_model(provider, context, question)
                source = provider
            except Exception:
                text = ""
                source = "template (model call failed)"

        if not text:
            text = fallback_summary(findings, incidents, recommendations)
            source = source if source.startswith("template") else "template"

        verification = verify_claims(text, findings, ctx.get("events"))

        ctx["advice"] = {
            "question": question,
            "answer": text,
            "source": source,
            "verification": verification,
            "context_findings": len(findings),
        }
        return AgentResult(
            agent=self.name,
            payload=ctx["advice"],
            stats={
                "source": source,
                "verified": verification["verified"],
                "unknown_services": len(verification["unknown_services"]),
                "unverified_timestamps": len(verification["unverified_timestamps"]),
            },
        )


# TODO (Day 2):
#  1. Implement call_model for one provider. One is enough; two is a distraction.
#  2. Add a chat box to the dashboard that sets ctx["question"] and shows the
#     answer alongside the verification report.
#  3. Demo the verification deliberately: show a case where the model says
#     something the data does not support and the UI flags it. A panel that was
#     worried about LLM hand-waving will remember that.
