"""Shared fixtures for the scenario tests.

Scenario runs are cached per session: generating + running the pipeline costs a
few seconds each, and every test about one scenario reads the same run.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

API_KEY_VARS = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
    "AZURE_OPENAI_API_KEY", "MISTRAL_API_KEY", "COHERE_API_KEY",
)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "slow: runs the full pipeline on generated logs (seconds each)")


@pytest.fixture(scope="session")
def no_keys() -> None:
    """Remove every LLM key from the environment for the whole session."""
    import os

    for var in API_KEY_VARS:
        os.environ.pop(var, None)


@pytest.fixture(scope="session")
def scenario_run(tmp_path_factory: pytest.TempPathFactory, no_keys: None):
    """name -> (meta dict, PipelineReport, ctx). Generated once per session."""
    import json

    from logpulse.orchestrator import build_day1_pipeline
    from sim import SCENARIOS, write_scenario

    cache: dict[str, tuple[dict, object, dict]] = {}

    def get(name: str):
        if name not in cache:
            out = tmp_path_factory.mktemp(name)
            paths = write_scenario(SCENARIOS[name], out)
            meta = json.loads(Path(paths["meta"]).read_text(encoding="utf-8"))
            ctx = {
                "dataset": "openstack", "log_paths": [paths["log"]],
                "anomaly_labels_path": paths["labels"], "limit": None, "window": "1min",
                "events_path": str(out / "events.parquet"),
            }
            report = build_day1_pipeline().run(ctx)
            cache[name] = (meta, report, ctx)
        return cache[name]

    return get
