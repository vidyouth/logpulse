"""P0 invariants from CLAUDE.md, as tests.

1. `python scripts/run_pipeline.py` works end to end with no API key set.
2. No agent on the detection path can call an LLM.
3. One broken detector degrades the run; it does not kill it.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import API_KEY_VARS

ROOT = Path(__file__).resolve().parents[1]
LLM_MODULES = {"anthropic", "openai", "google.generativeai", "mistralai", "cohere", "langchain", "litellm"}


def _clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in API_KEY_VARS}
    env.update(extra)
    return env


def _run_pipeline(tmp_path: Path, **env_extra: str) -> subprocess.CompletedProcess[str]:
    from sim import SCENARIOS, write_scenario

    paths = write_scenario(SCENARIOS["gradual_errors"], tmp_path / "sim")
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run_pipeline.py"), "--dataset", "openstack",
         "--logs", paths["log"], "--labels", paths["labels"], "--out", str(tmp_path / "out")],
        capture_output=True, text=True, env=_clean_env(**env_extra), cwd=ROOT, timeout=300,
    )


@pytest.mark.slow
def test_pipeline_runs_end_to_end_with_every_api_key_unset(tmp_path: Path) -> None:
    proc = _run_pipeline(tmp_path)
    assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
    out = tmp_path / "out"
    for name in ("findings.parquet", "features.parquet", "pipeline_report.json", "metrics.json"):
        assert (out / name).exists(), f"missing {name}"
    report = json.loads((out / "pipeline_report.json").read_text(encoding="utf-8"))
    assert report["ok"] is True and report["degraded"] is False
    assert report["insights"]["top_anomalies"], "the dashboard summary must not be empty"
    assert report["consensus_weights"]["source"] in {"measured-f1", "hand-set"}


@pytest.mark.slow
def test_a_failed_detector_degrades_the_run_instead_of_killing_it(tmp_path: Path) -> None:
    proc = _run_pipeline(tmp_path, LOGPULSE_FAIL_AGENT="ml")
    assert proc.returncode == 0, "a dead detector must not fail the run"
    report = json.loads((tmp_path / "out" / "pipeline_report.json").read_text(encoding="utf-8"))
    assert report["degraded"] is True and report["failed_agents"] == ["ml"]
    ml = next(a for a in report["agents"] if a["agent"] == "ml")
    assert ml["ok"] is False and "forced failure" in ml["error"]
    assert report["total_findings"] > 0, "the surviving detectors must still produce findings"
    assert "DEGRADED" in proc.stdout


@pytest.mark.slow
def test_a_failed_critical_agent_fails_the_run(tmp_path: Path) -> None:
    proc = _run_pipeline(tmp_path, LOGPULSE_FAIL_AGENT="ingest")
    assert proc.returncode == 1
    assert "CRITICAL FAILURE" in proc.stdout


def test_only_the_advisor_may_import_an_llm_client() -> None:
    """Static guard for the design rule: detection is code, the LLM only explains."""
    offenders: list[str] = []
    for path in (ROOT / "logpulse").rglob("*.py"):
        if path.name == "advisor_agent.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            offenders += [f"{path.relative_to(ROOT)}: {n}" for n in names if n.split(".")[0] in LLM_MODULES
                          or n in LLM_MODULES]
    assert not offenders, offenders
