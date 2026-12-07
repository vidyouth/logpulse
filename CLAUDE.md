# CLAUDE.md — conventions for LogPulse

Read this before writing code. Two people on this team are driving Claude Code
against the same repo; this file is what keeps their output compatible.

## What we are building

LogPulse: a system of collaborating agents that reads historical application and
infrastructure logs, detects abnormal behaviour, correlates events across
services, predicts failures and recommends actions.

Dataset: loghub (`OpenStack` primary, `BGL` for scale). Both ship ground-truth
anomaly labels, so we report real precision/recall rather than impressions.

## The non-negotiable design rule

**Detection is code. The LLM only explains.**

The panel's guidance was explicit: do not build a thing that just prompts a
model and prints the answer. So:

- No agent that detects, scores or ranks may call an LLM. Detection is pandas,
  numpy, scikit-learn and SQL.
- The advisor agent (Day 2) is the only LLM caller. It receives `Finding`
  objects — already scored, already evidenced — never raw logs.
- Anything the LLM asserts must be checkable against the data. If it cites a
  timestamp or a count, a function verifies it before we show it.
- `python scripts/run_pipeline.py` must work end to end with no API key set.
  If that ever breaks, it is a P0.

## Architecture

```
raw logs
   ↓  IngestAgent        parsers/ + Drain3 template mining
events.parquet           (contract layer 1)
   ↓  MetricsAgent       per-service windowed features
features.parquet         (contract layer 2)
   ↓  StatisticalAgent ─┐
      MLAgent          ─┼─ run in parallel, each returns list[Finding]
      SequenceAgent    ─┘
   ↓  EvidenceAgent      attach raw-log proof, then weighted consensus vote
findings.parquet         (contract layer 3)
   ↓  evaluation.py      precision / recall / F1 / lead time vs dataset labels
   ↓  ui/app.py          Streamlit dashboard
```

Day 2 appends `CorrelationAgent`, `PredictionAgent`, `RecommendationAgent`,
`AdvisorAgent` (the only LLM one) to the same orchestrator.

## Code conventions

- Python 3.11, `from __future__ import annotations` at the top of every module.
- Every agent subclasses `logpulse.agents.base.Agent`, declares `requires` and
  `provides`, and returns an `AgentResult`. Never `print` from an agent — put
  numbers in `AgentResult.stats`; the orchestrator prints them.
- Agents must not raise. The base class catches and records failures, so one
  broken detector cannot kill the demo. Do not add bare `try/except` inside
  `run()` that swallows the real error.
- Detector functions are plain functions taking a DataFrame and returning a
  DataFrame or `list[Finding]`. Keep them importable and testable without the
  agent wrapper — person D's evaluation harness calls them directly.
- Type-hint public functions. Docstrings say *why*, not *what*.
- Stdlib, then third-party, then local imports. Heavy imports (sklearn) go
  inside the function that needs them so the dashboard starts fast.
- No new dependency without adding it to `requirements.txt` and saying so in
  the group chat — everyone is on the same Docker image.

## Things that will cost us the checkpoint, so don't do them

- Renaming a contract field without telling the team.
- A detector that returns findings with no `evidence` populated. An unexplained
  anomaly is worth nothing to a judge who asks "why?".
- Hardcoding absolute paths or dataset-specific hacks outside `parsers/`.
- Tuning thresholds until the demo looks good without rerunning
  `evaluation.py`. Our claim is numeric; keep it honest.
- Committing anything under `data/`. The raw logs are up to 709 MB.

## Commands

```bash
make install            # pip install -r requirements.txt
make synthetic          # generate logs with a planted failure (no download needed)
make run-synthetic      # full pipeline on the synthetic data
make run-openstack      # full pipeline on the real OpenStack logs
make ui                 # streamlit dashboard
make test               # contract + parser tests
docker compose run --rm pipeline
docker compose up ui
```

## Definition of done for a lane

1. `make test` passes.
2. The pipeline still runs end to end with no API key.
3. Your output validates against the contract (`validate_parsed` /
   `validate_features`, or `findings_to_frame` without error).
4. `metrics.json` numbers did not get worse. If they did, say so.
