"""sim: a library of planted-failure scenarios in the real OpenStack log format.

Owner: Builder B lane. Every scenario writes logs the unchanged parser reads,
plus ground-truth labels and a `scenario.json` describing what was planted.

    python -m sim --list
    python -m sim --scenario gradual_errors --out data/sim/gradual_errors
    python -m sim --scenario all --out data/sim
"""
from __future__ import annotations

from .scenarios import SCENARIOS, Scenario, write_scenario

__all__ = ["SCENARIOS", "Scenario", "write_scenario"]
