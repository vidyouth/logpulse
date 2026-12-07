# The LogPulse data contract

Five people build at once. This file is why that works: everyone codes against
these three shapes, nobody waits for anybody. The shapes live in code at
`logpulse/contracts.py` — that file is the source of truth, this one explains it.

**Rule: adding an optional field is free. Renaming a field needs a shout in the
group chat first.**

---

## Layer 1 — parsed events (`events.parquet`)

One row per log line. Produced by `IngestAgent`, read by everyone.

| column | type | meaning |
|---|---|---|
| `ts` | datetime64 | event time |
| `dataset` | str | `openstack` / `bgl` |
| `service` | str | logical service, e.g. `nova-compute`. **Correlation depends on this** |
| `component` | str | finer emitter, e.g. `nova.compute.manager` |
| `node` | str | host/node id, `""` if unknown |
| `level` | str | `INFO` / `WARNING` / `ERROR` / `FATAL` / … |
| `template_id` | str | template cluster id, e.g. `E42` |
| `template` | str | masked template text |
| `message` | str | original message body |
| `entity_id` | str | instance / block / job id used for labels |
| `is_error` | bool | level is in `ERROR_LEVELS` |
| `label` | int8 | `1` anomalous, `0` normal, `-1` unknown |
| `raw_line_no` | int64 | line number in the source file (evidence) |
| `source_file` | str | file the line came from |

Helpers: `coerce_parsed(df)` fills defaults and casts; `validate_parsed(df)`
returns a list of violations (empty means valid).

---

## Layer 2 — windowed features (`features.parquet`)

One row per `(service, window_start)`. Produced by `MetricsAgent`, scored by
every detector.

Keys: `service`, `window_start`, `window_end`.

Signals: `log_count`, `error_count`, `warn_count`, `error_rate`,
`unique_templates`, `new_template_count`, `template_entropy`,
`max_burst_per_min`, `inter_arrival_std`, `fatal_count`,
`distinct_components`, `distinct_nodes`.

Trend columns (added by `add_trend_features`): `error_rate_delta`,
`error_rate_ewma`, `log_count_zscore`, `error_count_zscore`.

Neither OpenStack nor BGL ships CPU/memory, so these derived signals are our
saturation proxies. Say that out loud at the checkpoint — it is a deliberate
choice, not a gap.

---

## Layer 3 — findings (`findings.parquet`)

The unit of output. Every detector returns `list[Finding]`.

```python
Finding(
    service="nova-compute",
    window_start=Timestamp("2026-12-07 09:52:00"),
    window_end=Timestamp("2026-12-07 09:53:00"),
    score=0.82,                      # 0..1
    detector="zscore_error_rate",
    title="error rate on nova-compute is 7.4 sigma above its baseline",
    severity="HIGH",                 # derived from score if left default
    evidence=Evidence(
        metric="error_rate",
        observed=0.31,
        baseline=0.02,
        deviation=7.4,               # z-score / ratio / model score
        sample_lines=[...],          # raw log lines, <= 10
        top_templates=[{"template_id": "E17", "count": 44, "template": "..."}],
        affected_components=[...],
        affected_nodes=[...],
        extra={...},                 # anything detector-specific
    ),
)
```

`finding_id` is derived automatically and is stable, so reruns are diffable.
Severity comes from one shared function, `score_to_severity`, so every agent
agrees on what HIGH means.

Day 2 adds `correlation_id` (groups findings into one incident) and `predicted`
(came from the prediction agent). Those fields already exist — leave them empty
on Day 1.

---

## Who writes what

| file | written by | read by |
|---|---|---|
| `events.parquet` | `IngestAgent` (person A) | everyone |
| `features.parquet` | `MetricsAgent` (person A) | persons C, D, dashboard |
| `findings_raw.parquet` | detector agents (C, D) | `EvidenceAgent`, evaluation |
| `findings.parquet` | `EvidenceAgent` (you) | dashboard, evaluation, Day 2 advisor |
| `metrics.json` | `logpulse.evaluation` (D/E) | dashboard, slides |
| `pipeline_report.json` | orchestrator | dashboard "Agent run" tab |

## The one hard rule about the LLM

The LLM never sees `events.parquet`. It is given findings — already scored,
already evidenced — and writes prose. If every API key were removed, detection,
scoring and evaluation would still work unchanged. That is the thing the panel
asked for, so protect it.
