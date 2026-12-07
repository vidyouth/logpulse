# Card C — Exploration and evaluation

Two jobs: the Milestone 1 story ("here is what we found in the logs"), and the
numbers that make Milestone 2 credible.

**Using Gemini Pro.** You don't need Claude Code for this lane — it is pandas
and charts. Paste `CONTRACT.md` into Gemini as context when you ask for help.

## Own

- `notebooks/01_exploration.ipynb` (create it)
- `logpulse/evaluation.py`
- the Day 1 findings summary that gets presented at the checkpoint

## Do not touch

The agents, the parsers, `ui/`.

## Part 1 — exploration, due for Milestone 1 at 3:00

Start on the raw file immediately; you do not need A's parser.

```bash
make install
make synthetic          # if the real data hasn't landed yet
```

Once `events.parquet` exists:

```python
import pandas as pd
ev = pd.read_parquet('data/processed/openstack/events.parquet')

ev['ts'].agg(['min','max'])                       # time range
ev['service'].value_counts()                      # which services, how noisy
ev['level'].value_counts()                        # severity mix
ev.groupby('service')['is_error'].mean()          # error rate per service
ev['template_id'].value_counts().head(20)         # top 20 templates
ev['template_id'].nunique()                       # vocabulary size
```

Five charts, and no more — these five answer the checkpoint question:

1. Log volume per minute, lines coloured by service
2. Error rate per minute per service, with the failure period shaded
3. Top 15 log templates as a horizontal bar chart
4. Template novelty over time (count of first-seen templates per window)
5. A service-by-hour heatmap of error counts

Write 5 bullet points of findings under them. Concrete: "`nova-compute`
carries 71% of all errors and its error rate rises from 2% to 31% over the
20 minutes before the first labelled failure." That sentence is worth more at a
checkpoint than any chart.

## Part 2 — evaluation, due for Milestone 2 at 5:00

`logpulse/evaluation.py` is written and working. Your job is to run it, sanity
check it, and own the numbers.

```bash
python scripts/run_pipeline.py --dataset openstack \
    --logs 'data/raw/OpenStack/*.log' \
    --labels data/raw/OpenStack/anomaly_labels.txt \
    --out data/processed/openstack -v
cat data/processed/openstack/metrics.json
```

What it gives you:

- precision / recall / F1 on anomalous windows
- a per-detector table, so we can show the ensemble beats each detector alone
- **lead time**: minutes between our earliest high-confidence finding and the
  first labelled failure. This is the headline number of the whole project.

Checks you must do, because a wrong number is worse than no number:

1. `metrics['labelled_windows']` must be > 0. If it is 0, A's label join failed
   — tell A immediately, this blocks everything.
2. Recall of exactly 1.0 with precision near 0 means we are flagging
   everything. Raise the score threshold.
3. Try `tolerance_windows=0, 1, 2` and report which you used. Firing one window
   early is a success, not a false positive — but say which setting the number
   came from.
4. Produce the PR curve with `score_sweep` and pick the demo threshold from it.
   Then tell B and E the number you picked.

```python
from logpulse.evaluation import label_windows, per_detector_table, score_sweep
import pandas as pd
ev = pd.read_parquet('data/processed/openstack/events.parquet')
# reload findings as Finding objects, or call per_detector_table from the runner
```

## Done when

- [ ] 5 charts + 5 written findings, exported as PNGs for the deck
- [ ] `metrics.json` exists for OpenStack and for BGL
- [ ] you can state precision, recall, F1 and lead time from memory
- [ ] you have a one-line answer to "how do you know this is right?" →
      "the datasets ship ground-truth anomaly labels; these are measured
      against them, with the threshold picked off the PR curve"
- [ ] the per-detector table shows the ensemble on top (if it doesn't, tell B)

## Hand to the pitch lane

The per-detector table and the lead-time number. Those are the two slides that
separate us from a team that printed an LLM's opinion.
