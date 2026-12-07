# Card B — Detection engineer

You own the part the judges will probe hardest: *how* we decide something is
abnormal. Every finding you produce must carry the number that tripped it.

**Has Claude Code.** Point it at `CLAUDE.md` and `CONTRACT.md` first.

## Own

- `logpulse/agents/statistical_agent.py`
- `logpulse/agents/ml_agent.py`
- `logpulse/agents/sequence_agent.py`

## Do not touch

`logpulse/contracts.py`, the parsers, `ui/`, `logpulse/evaluation.py` (that's C).

## Start here (T+0) — don't wait for A

```bash
make install
make synthetic
make run-synthetic
```

That gives you `data/processed/synthetic/features.parquet` to work against
immediately. The synthetic data has a planted failure: a slow error-rate drift
on `nova-compute` from minute 40, a brand-new error template at minute 50, a
cascade into `nova-api` at minute 55, and fatal lines at minute 60. There is
also a **benign traffic spike at minutes 20–24** that your detectors must *not*
report. That is the "distinguish normal spikes vs real anomalies" requirement
from the brief, and it is the thing to demo.

## What is already written

Working first versions of all three agents, with:

- `rolling_zscore`, `robust_mad` — per-service rolling baselines
- `ewma_drift` — sustained upward trend, catches "errors rising before failure"
- `classify_spike` — benign spike vs real anomaly
- `MLAgent` — Isolation Forest + LOF, trained on the quiet baseline slice, with
  per-finding top feature contributors for explainability
- `SequenceAgent` — first-seen templates, rare error templates, Markov
  transition surprise

## Your work, in priority order

1. **Tune against the planted failure, then against real data.** For each
   detector, check it fires inside the failure period and stays quiet during
   the benign spike. Use:

   ```python
   import pandas as pd
   f = pd.read_parquet('data/processed/synthetic/findings_raw.parquet')
   print(f.groupby('detector')['window_start'].agg(['count','min','max']))
   ```

2. **Make `classify_spike` defensible.** Right now it is a rule ladder. Either
   keep it and justify every threshold, or replace it with something better: a
   two-sample test on the template distribution between this window and the
   baseline (chi-square or KL divergence) is a stronger answer and is a dozen
   lines. If a judge asks "how do you know that spike was benign?", the answer
   should be a statistic, not a constant.

3. **Add one seasonality-aware detector.** Error rate has a daily rhythm in
   real logs. A same-time-of-day baseline (compare this window against the same
   window in previous cycles), or STL decomposition from `statsmodels`, beats a
   flat rolling mean and is a genuinely better answer than most teams will
   have.

4. **If you have time:** per-service `DBSCAN` on the feature space, or a small
   autoencoder reconstruction error. Only after 1–3 are solid.

## Rules

- No LLM calls in these files. Ever.
- Every `Finding` needs `evidence.metric`, `observed`, `baseline`, `deviation`
  filled. A finding without them is useless at the checkpoint.
- Keep detector functions importable and callable on a plain DataFrame — C's
  evaluation harness calls them directly, not through the agent.
- Don't tune by eyeballing the dashboard. Rerun the metrics after every change:

  ```bash
  make run-synthetic | tail -30
  ```

## Done when

- [ ] all three agents run clean on OpenStack and on BGL
- [ ] the benign spike at minutes 20–24 of the synthetic data is **not** reported
- [ ] the drift detector fires before minute 60 on the synthetic data
- [ ] each detector's F1 appears in `metrics.json` per-detector table
- [ ] you can explain in one sentence, per detector, what it measures

## Talking point to hand the pitch lane

"Four independent detector families vote: rolling statistics, robust MAD,
isolation forest, and sequence surprise. None of them is a language model. The
ensemble beats every individual detector's F1 — here is the table."
