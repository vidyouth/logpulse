"""RecommendationAgent (Day 2): map findings to concrete remediation actions.

Owner: PERSON C on Day 2.

The brief asks for "next best actions (restart service, scale up, clear queue)"
with "confidence and impact (expected recovery time)". This agent produces them
from a rulebook, not from a prompt. That matters: a rule is auditable, an
on-call engineer can read it, and it gives the same answer twice.

The LLM in the advisor agent later turns these structured recommendations into
prose. It does not invent them.

STATUS: working rulebook with a first pass of rules. Day 2 work is extending
RULEBOOK to cover the failure modes we actually observe in the data.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Sequence

from ..contracts import Finding
from .base import Agent, AgentResult


@dataclass
class Recommendation:
    action: str                     # imperative, e.g. "Restart nova-compute"
    rationale: str                  # why this action, in one sentence
    confidence: float               # 0..1
    expected_recovery_minutes: int
    impact: str                     # what it costs to do: LOW / MEDIUM / HIGH
    rule_id: str
    priority: str = "MEDIUM"        # LOW / MEDIUM / HIGH / URGENT
    runbook: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Rule:
    rule_id: str
    description: str
    matches: Callable[[Finding], bool]
    build: Callable[[Finding], Recommendation]


def _msg_has(finding: Finding, pattern: str) -> bool:
    rx = re.compile(pattern, re.I)
    return any(rx.search(line) for line in finding.evidence.sample_lines)


# ---------------------------------------------------------------------------
# the rulebook
# ---------------------------------------------------------------------------

RULEBOOK: list[Rule] = [
    Rule(
        rule_id="R001-resource-exhaustion",
        description="Resource claim failures - the host cannot satisfy requests",
        matches=lambda f: _msg_has(f, r"claim unsuccessful|free ram|no valid host|resourceclaimfailed"),
        build=lambda f: Recommendation(
            action=f"Scale out the compute pool serving {f.service}, or drain and rebalance the saturated host",
            rationale="Resource claims are failing, so new workloads cannot be placed. Adding capacity clears the backlog at the source.",
            confidence=0.85,
            expected_recovery_minutes=10,
            impact="MEDIUM",
            rule_id="R001-resource-exhaustion",
            priority="HIGH",
            runbook=[
                f"Identify the saturated hosts from the finding's affected_nodes: {f.evidence.affected_nodes[:5]}",
                "Check actual free memory and vCPU on those hosts",
                "Add a host to the aggregate, or migrate the largest instances off",
                "Re-run the pipeline and confirm the claim-failure template stops appearing",
            ],
        ),
    ),
    Rule(
        rule_id="R002-service-unavailable",
        description="Downstream service unreachable - cascade from a dependency",
        matches=lambda f: _msg_has(f, r"serviceunavailable|connection refused|timed out|unreachable|no route"),
        build=lambda f: Recommendation(
            action=f"Verify the dependency {f.service} calls is healthy before touching {f.service} itself",
            rationale="The errors are connectivity failures, so this service is most likely a victim rather than the cause. Restarting it would hide the real fault.",
            confidence=0.75,
            expected_recovery_minutes=5,
            impact="LOW",
            rule_id="R002-service-unavailable",
            priority="HIGH",
            runbook=[
                "Open the incident's root-cause ranking and check the upstream service",
                "Confirm the upstream service's own findings in the same window",
                "Fix upstream first; re-check this service afterwards",
            ],
        ),
    ),
    Rule(
        rule_id="R003-sustained-error-drift",
        description="Error rate climbing steadily - degradation before failure",
        matches=lambda f: f.detector.startswith("ewma_drift")
        or f.evidence.extra.get("pattern") == "sustained_upward_drift",
        build=lambda f: Recommendation(
            action=f"Restart {f.service} during the next safe window, and capture a heap/thread dump first",
            rationale=(
                f"The error rate has risen for {f.evidence.extra.get('consecutive_rising_windows', 'several')} "
                "consecutive windows without recovering, which is the signature of a leak or a filling queue rather than a transient spike."
            ),
            confidence=0.70,
            expected_recovery_minutes=3,
            impact="MEDIUM",
            rule_id="R003-sustained-error-drift",
            priority="MEDIUM",
            runbook=[
                "Capture diagnostics before the restart, or the evidence is lost",
                "Restart one instance and watch whether the drift resets",
                "If it resumes, the cause is upstream, not in this process",
            ],
        ),
    ),
    Rule(
        rule_id="R004-queue-backlog",
        description="Queue or message backlog",
        matches=lambda f: _msg_has(f, r"queue|amqp|rabbit|backlog|message.*timeout|reply.*timeout"),
        build=lambda f: Recommendation(
            action=f"Drain the message queue feeding {f.service} and check consumer count",
            rationale="Queue-related errors with a rising rate indicate consumers are falling behind producers.",
            confidence=0.65,
            expected_recovery_minutes=8,
            impact="MEDIUM",
            rule_id="R004-queue-backlog",
            priority="MEDIUM",
            runbook=[
                "Check queue depth and consumer count",
                "Scale consumers before purging anything",
                "Purge only after confirming the messages are safe to drop",
            ],
        ),
    ),
    Rule(
        rule_id="R005-novel-failure-mode",
        description="A log template never seen during healthy operation",
        matches=lambda f: f.detector == "first_seen_template"
        or f.evidence.extra.get("reason", "").startswith("1 previously unseen")
        or "unseen log template" in f.evidence.extra.get("reason", ""),
        build=lambda f: Recommendation(
            action=f"Escalate to a human: {f.service} is emitting a failure mode with no precedent in the baseline period",
            rationale="No automated remediation is safe for a template the system has never produced before. The right action is investigation, not a restart.",
            confidence=0.60,
            expected_recovery_minutes=30,
            impact="LOW",
            rule_id="R005-novel-failure-mode",
            priority="HIGH",
            runbook=[
                f"Read the new template: {[t.get('template') for t in f.evidence.top_templates[:2]]}",
                "Search the codebase or vendor docs for that message",
                "Add a rule to RULEBOOK once the cause is known",
            ],
        ),
    ),
    Rule(
        rule_id="R006-fatal-events",
        description="Fatal or critical level events present",
        matches=lambda f: float(f.evidence.extra.get("fatal_count", 0) or 0) > 0
        or f.severity == "CRITICAL",
        build=lambda f: Recommendation(
            action=f"Page the on-call owner for {f.service} now",
            rationale="Fatal-level events mean work is already being lost, so this is not a watch-and-wait situation.",
            confidence=0.90,
            expected_recovery_minutes=15,
            impact="HIGH",
            rule_id="R006-fatal-events",
            priority="URGENT",
            runbook=[
                "Page on-call",
                "Attach this finding's evidence block to the incident",
                "Start the service-specific runbook",
            ],
        ),
    ),
]


FALLBACK = Recommendation(
    action="Investigate manually using the finding's evidence",
    rationale="No rule in the rulebook matches this finding's signature, so no automated action is proposed.",
    confidence=0.30,
    expected_recovery_minutes=20,
    impact="LOW",
    rule_id="R000-fallback",
    priority="LOW",
)


def recommend(finding: Finding) -> list[Recommendation]:
    """All matching recommendations, highest confidence first."""
    out = [rule.build(finding) for rule in RULEBOOK if rule.matches(finding)]
    if not out:
        out = [FALLBACK]
    return sorted(out, key=lambda r: -r.confidence)


class RecommendationAgent(Agent):
    name = "recommendation"
    requires = ("findings",)
    provides = ("recommendations",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        findings: Sequence[Finding] = ctx["findings"]
        min_score = self.config.get("min_score", 0.4)

        recs: dict[str, list[dict[str, Any]]] = {}
        rule_hits: dict[str, int] = {}
        for f in findings:
            if f.score < min_score:
                continue
            items = recommend(f)
            recs[f.finding_id] = [r.to_dict() for r in items]
            for r in items:
                rule_hits[r.rule_id] = rule_hits.get(r.rule_id, 0) + 1

        ctx["recommendations"] = recs
        return AgentResult(
            agent=self.name,
            payload=recs,
            stats={
                "findings_with_recommendations": len(recs),
                "rule_hits": rule_hits,
                "unmatched": rule_hits.get("R000-fallback", 0),
                "rulebook_size": len(RULEBOOK),
            },
        )


# TODO (Day 2):
#  1. Run this over the real findings and look at `unmatched`. Every fallback is
#     a rule we are missing - add it. Aim for under 20% fallback.
#  2. Derive `expected_recovery_minutes` from the data where possible: for a
#     recurring failure mode, measure how long the error rate took to return to
#     baseline last time it happened. A measured number beats a guessed one.
#  3. Wire recommendations into the dashboard's Evidence tab.
