# LogPulse

**Predictive incident intelligence over system logs.** Understand the logs,
predict the failure, prevent the incident.

Bosch BGSW AI Hackathon, 7–9 December 2026.

---

## The one thing that makes this different

**Detection is code. The language model only explains.**

Every anomaly LogPulse reports is found by statistics, machine learning or
sequence analysis over a structured log table. The pipeline runs end to end
with no API key configured. The LLM appears once, in the Day 2 advisor, and it
is handed already-scored findings — it never sees a raw log line and it never
decides what is anomalous.

```
raw logs
   │
   ├─ IngestAgent        regex parsers + Drain3 template mining    → events.parquet
   ├─ MetricsAgent       per-service windowed features             → features.parquet
   │
   ├─ StatisticalAgent ──┐  rolling z-score, robust MAD, EWMA drift,
   ├─ MLAgent          ──┤  Isolation Forest, LOF,
   ├─ SequenceAgent    ──┘  first-seen templates, Markov surprise
   │                        (run in parallel, each returns Findings)
   │
   ├─ EvidenceAgent      raw-log proof + weighted consensus vote   → findings.parquet
   ├─ evaluation.py      precision / recall / F1 / lead time       → metrics.json
   └─ ui/app.py          Streamlit dashboard
```

Day 2 appends `CorrelationAgent`, `PredictionAgent`, `RecommendationAgent` and
`AdvisorAgent` to the same orchestrator.

## Quick start

```bash
git clone https://github.com/vidyouth/logpulse && cd logpulse
make install

# no dataset yet? generate logs in the real OpenStack/BGL formats,
# with a planted failure scenario and ground-truth labels
make synthetic
make run-synthetic
make ui                       # http://localhost:8501
```

With Docker:

```bash
docker compose build
docker compose run --rm fetch-data        # downloads OpenStack + BGL
docker compose run --rm pipeline
docker compose up ui
```

## Real data

[loghub](https://github.com/logpai/loghub), Zenodo record 8196385.

| dataset | size | lines | labels | used for |
|---|---|---|---|---|
| OpenStack | 58 MB | 207,820 | yes | primary — multiple services, so cross-service correlation works |
| BGL | 709 MB | 4,747,963 | yes | scale, and prediction on Day 2 |

```bash
bash scripts/download_data.sh data/raw

python scripts/run_pipeline.py --dataset openstack \
    --logs 'data/raw/OpenStack/*.log' \
    --labels data/raw/OpenStack/anomaly_labels.txt \
    --out data/processed/openstack -v
```

Neither dataset ships CPU or memory metrics, so LogPulse derives its own
saturation proxies — log volume, error rate, template novelty, template
entropy, burstiness and node/component spread. That is a deliberate choice, and
the features generalise to any log source.

## How we know it works

Both datasets carry ground-truth anomaly labels, so the claims are measured,
not asserted. `metrics.json` reports:

- precision, recall and F1 over anomalous windows
- a per-detector breakdown, showing the consensus ensemble beating every
  individual detector
- **lead time** — how many minutes before the first labelled failure our
  earliest high-confidence finding fires

`logpulse/evaluation.py` also produces a precision/recall sweep, so the demo
threshold is chosen off a curve rather than by taste.

## Normal spike vs real anomaly

The brief asks for this explicitly, and it is where naive detectors fail. A
benign traffic spike is *more of the same*: volume rises, the error rate holds,
the template mix is unchanged. A real anomaly changes the mix — new templates
appear, the error rate climbs, entropy shifts, fatal levels show up.
`statistical_agent.classify_spike` separates the two and records which it
decided and why, so the dashboard can show the reasoning.

## Repository layout

```
logpulse/
  contracts.py        the three data shapes every lane codes against
  orchestrator.py     runs the agent graph, isolates failures, times each agent
  templating.py       Drain3 with a dependency-free fallback
  evaluation.py       precision / recall / F1 / lead time
  parsers/            openstack.py, bgl.py
  agents/             ingest, metrics, statistical, ml, sequence, evidence
scripts/
  download_data.sh    fetch loghub datasets
  make_synthetic.py   realistic logs with a planted failure, no download needed
  run_pipeline.py     end-to-end runner
ui/app.py             Streamlit dashboard
tasks/                one work card per team member
CONTRACT.md           the data contract, explained
CLAUDE.md             conventions for the two Claude Code drivers on the team
```

## Team

Five people, five lanes, one contract — see [`tasks/`](tasks/). The contract in
`logpulse/contracts.py` is what lets all five build at once without waiting on
each other.

## Commands

```bash
make install          make synthetic       make run-synthetic
make run-openstack    make run-bgl         make ui
make test             make clean
```
