"""Agent base class.

A LogPulse "agent" is a deterministic Python unit of work with a declared
input and output. No LLM calls happen inside a detector - that is the whole
design point. The advisor agent is the only one that may call a model, and it
is given findings, never raw logs.
"""

from __future__ import annotations

import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("logpulse")


@dataclass
class AgentResult:
    """What every agent hands back to the orchestrator."""

    agent: str
    ok: bool = True
    payload: Any = None
    findings: list = field(default_factory=list)  # list[contracts.Finding]
    stats: dict[str, Any] = field(default_factory=dict)
    duration_s: float = 0.0
    error: str = ""


FAIL_ENV = "LOGPULSE_FAIL_AGENT"


def _maybe_inject_failure(agent_name: str) -> None:
    """Graceful-degradation drill: LOGPULSE_FAIL_AGENT=ml,sequence makes those
    agents raise inside the normal isolation path, so we can prove (in a demo
    or a test) that one dead detector degrades the score instead of the run.
    Raising here, not skipping, keeps the drill honest: it exercises the exact
    except-branch a real bug would hit.
    """
    targets = {t.strip() for t in os.environ.get(FAIL_ENV, "").split(",") if t.strip()}
    if agent_name in targets:
        raise RuntimeError(f"forced failure via {FAIL_ENV}")


class Agent(ABC):
    """Subclass this. Keep `run` pure: inputs in, AgentResult out."""

    name: str = "agent"
    #: what this agent needs from the shared context, for the orchestrator to check
    requires: tuple[str, ...] = ()
    #: what this agent adds to the shared context
    provides: tuple[str, ...] = ()

    def __init__(self, **config: Any) -> None:
        self.config = config

    @abstractmethod
    def run(self, ctx: dict[str, Any]) -> AgentResult:
        """Do the work. `ctx` is the orchestrator's shared blackboard."""

    # -- plumbing ---------------------------------------------------------
    def __call__(self, ctx: dict[str, Any]) -> AgentResult:
        started = time.perf_counter()
        missing = [k for k in self.requires if k not in ctx or ctx[k] is None]
        if missing:
            return AgentResult(
                agent=self.name,
                ok=False,
                error=f"missing required context: {missing}",
                duration_s=0.0,
            )
        try:
            _maybe_inject_failure(self.name)
            result = self.run(ctx)
        except Exception as exc:  # an agent failing must not kill the pipeline
            log.exception("agent %s failed", self.name)
            return AgentResult(
                agent=self.name,
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_s=time.perf_counter() - started,
            )
        result.agent = result.agent or self.name
        result.duration_s = time.perf_counter() - started
        return result
