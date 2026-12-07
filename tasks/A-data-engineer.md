# Card A — Data engineer (ingest + features)

You are the critical path. Everyone else is blocked on you producing
`events.parquet`, so ship a rough version early rather than a perfect one late.

**Has Claude Code.** Point it at `CLAUDE.md` and `CONTRACT.md` first.

## Own

- `logpulse/parsers/openstack.py`, `logpulse/parsers/bgl.py`
- `logpulse/agents/ingest_agent.py`
- `logpulse/agents/metrics_agent.py`
- `logpulse/templating.py`

## Do not touch

`logpulse/contracts.py` (ask E), the detector agents, `ui/`.

## Step 1 — start the download now, before anything else (T+0)

```bash
bash scripts/download_data.sh data/raw          # OpenStack 58 MB, BGL 709 MB
```

Let it run in a second terminal. Don't wait for it.

## Step 2 — work on synthetic data while it downloads (T+5)

```bash
make install
make synthetic                                  # realistic logs, planted failure
python scripts/run_pipeline.py --dataset openstack \
    --logs data/raw/synthetic/openstack_synthetic.log \
    --labels data/raw/synthetic/anomaly_labels.txt \
    --out data/processed/synthetic -v
```

The parsers and agents are already written and working. Your job is to make
them correct on the *real* files, which always differ from the spec.

## Step 3 — real OpenStack (T+20)

```bash
ls data/raw/OpenStack/                          # see what actually shipped
head -3 data/raw/OpenStack/openstack_normal1.log

python scripts/run_pipeline.py --dataset openstack \
    --logs 'data/raw/OpenStack/*.log' \
    --labels data/raw/OpenStack/anomaly_labels.txt \
    --out data/processed/openstack -v
```

Watch `unparsed_lines` in the ingest stats. **It must be under 1% of rows.**
If it is higher, print the lines that failed and widen `LINE_RE`:

```python
from logpulse.parsers.openstack import LINE_RE
for line in open('data/raw/OpenStack/openstack_normal1.log'):
    if not LINE_RE.match(line.rstrip('\n')) and line.strip():
        print(repr(line)); break
```

Then check the label join actually worked — this is the single most common
silent failure, and it decides whether C can produce metrics at all:

```python
import pandas as pd
ev = pd.read_parquet('data/processed/openstack/events.parquet')
print(ev['label'].value_counts())          # must contain some 1s
print(ev['service'].value_counts())        # nova-api / nova-compute / nova-scheduler
print(ev['ts'].min(), ev['ts'].max())
print(ev['template_id'].nunique(), 'templates')
```

If every label is `-1` or `0`, the UUID join is failing. Check whether
`anomaly_labels.txt` holds instance UUIDs and whether those UUIDs appear in
`message`.

## Step 4 — BGL (T+45)

BGL labels are free: field 1 is `-` for normal, otherwise an alert category.

```bash
python scripts/run_pipeline.py --dataset bgl \
    --logs data/raw/BGL/BGL.log --limit 500000 --window 5min \
    --out data/processed/bgl -v
```

Start with `--limit 500000` so the loop is fast. Remove the limit once it works.
If full BGL is slow, say so early and we demo on the subset.

## Step 5 — window size sweep (T+70)

The window length changes every downstream number. Run `1min`, `5min`, `10min`
on OpenStack and tell C and B which gives the most usable feature table
(enough rows to learn a baseline, not so many that each is near-empty).

## Done when

- [ ] `events.parquet` exists for OpenStack with <1% unparsed lines
- [ ] `ev['label'].value_counts()` contains `1`s — ground truth is joined
- [ ] `service` has more than one distinct value
- [ ] `features.parquet` exists and `validate_features` returns `[]`
- [ ] BGL runs on at least 500k lines
- [ ] you posted the chosen window size in the group chat

## If you get stuck

Post the first 3 raw lines of the file and the ingest `stats` block in the
group chat. Don't spend more than 10 minutes alone on a regex.
