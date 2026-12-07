# Setup — read this first

Everything you need to go from `git clone` to a running pipeline and dashboard.
Target: **under 10 minutes**, with no dataset downloaded.

---

## 1. Clone and install

```bash
git clone https://github.com/vidyouth/logpulse.git
cd logpulse
```

Python 3.11 or newer. Check with `python --version`.

**Always use a virtual environment.** Installing globally fails on several of
our machines (see the uv note below) and we all need the same package versions.

```bash
python -m venv .venv

# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### `error: externally-managed-environment`

You hit this if your Python is managed by **uv** (common on Windows) or by your
Linux distro. It means "do not install into the global Python" — the fix is a
venv, not a flag.

With uv, which is what you already have, and much faster than pip:

```powershell
uv venv
.\.venv\Scripts\Activate.ps1
uv pip install -r requirements.txt
```

Without uv:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
```

Do **not** use `--break-system-packages` to force it. It installs into the
system Python and we end up debugging five different environments.

### `Activate.ps1 cannot be loaded because running scripts is disabled`

PowerShell's execution policy. Allow it for this terminal only:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

You should see `(.venv)` at the start of your prompt. If you don't, the install
went to the wrong Python and nothing below will work.

If `drain3` fails to install, ignore it. LogPulse has its own built-in
templater and falls back to it automatically — nothing breaks.

`pyarrow` is **not** optional: without it the pipeline cannot write Parquet.
If it fails to build, `uv pip install pyarrow` on its own usually fixes it.

## 2. Prove it works, without waiting for the dataset

```bash
python -m pytest tests/ -q
python scripts/make_synthetic.py --out data/raw/synthetic
python scripts/run_pipeline.py --dataset openstack \
    --logs data/raw/synthetic/openstack_synthetic.log \
    --labels data/raw/synthetic/anomaly_labels.txt \
    --out data/processed/synthetic -v
streamlit run ui/app.py
```

The dashboard opens at <http://localhost:8501>.

`make_synthetic.py` writes logs in the **real** OpenStack and BGL line formats,
with a planted failure and ground-truth labels, so every lane can work before
the 709 MB BGL download finishes. Switching to real data later needs no code
change — just different `--logs` and `--labels` paths.

### What the planted failure looks like

| minute | what happens | which detector should catch it |
|---|---|---|
| 20–24 | **benign** traffic burst — volume up, error rate flat, template mix unchanged | none. If a detector fires here, that's a false positive |
| 40 | `nova-compute` error rate starts climbing | `ewma_drift_error_rate` |
| 50 | brand-new error template appears | `first_seen_template` |
| 55 | errors cascade into `nova-api` (root cause still compute) | `zscore_error_count`, Day 2 correlation |
| 60 | hard failure, FATAL lines | everything |

That minute-20 benign burst is the demo moment. "Distinguish normal spikes vs
real anomalies" is in the brief, and most teams will flag it.

## 3. Real data

```bash
bash scripts/download_data.sh data/raw      # OpenStack 58 MB, BGL 709 MB
# Windows without bash: use Docker (section 4), or download manually from
# https://zenodo.org/records/8196385  ->  OpenStack.tar.gz, BGL.tar.gz

python scripts/run_pipeline.py --dataset openstack \
    --logs 'data/raw/OpenStack/*.log' \
    --labels data/raw/OpenStack/anomaly_labels.txt \
    --out data/processed/openstack -v

python scripts/run_pipeline.py --dataset bgl \
    --logs data/raw/BGL/BGL.log --limit 500000 --window 5min \
    --out data/processed/bgl -v
```

## 4. Docker (everyone on the same image)

```bash
docker compose build
docker compose run --rm fetch-data      # downloads the datasets
docker compose run --rm pipeline        # parse + detect
docker compose up ui                    # dashboard on :8501
```

Override the dataset with environment variables:

```bash
DATASET=bgl LOGS=data/raw/BGL/BGL.log OUT=data/processed/bgl \
  WINDOW=5min docker compose run --rm pipeline
```

## 5. Git workflow

One branch per person, merged by E every 45 minutes.

```bash
git checkout -b yourname/detectors
# work, commit small and often
git push -u origin yourname/detectors
```

Rules:

- **Never commit anything under `data/`.** It's gitignored — keep it that way.
- Before you push: `python -m pytest tests/ -q` must pass, and the pipeline
  must still run with no API key set.
- Don't edit `logpulse/contracts.py`. That's E's file. Need a field? Ask in the
  group chat — adding an optional one takes 30 seconds, a silent rename costs
  four people 20 minutes.
- Tag every working state: `git tag demo-safe-m1 && git push --tags`.

## 6. What goes where

```
logpulse/
  contracts.py        the three data shapes. E owns this
  orchestrator.py     runs the agent graph, isolates failures, times each agent
  templating.py       Drain3 + dependency-free fallback
  evaluation.py       precision / recall / F1 / lead time
  parsers/            openstack.py, bgl.py                    -> A
  agents/
    base.py           Agent ABC + AgentResult                 -> E
    ingest_agent.py   raw logs -> events.parquet               -> A
    metrics_agent.py  events -> features.parquet               -> A
    statistical_agent.py  z-score, MAD, EWMA drift, spike      -> B
    ml_agent.py       IsolationForest + LOF                    -> B
    sequence_agent.py templates + Markov surprise              -> B
    evidence_agent.py raw-log proof + consensus vote           -> E
    correlation_agent.py    Day 2 stub                         -> A
    prediction_agent.py     Day 2 stub                         -> B
    recommendation_agent.py Day 2 stub                         -> C
    advisor_agent.py        Day 2 stub, the ONLY LLM caller    -> E
scripts/              download_data.sh, make_synthetic.py, run_pipeline.py
ui/app.py             Streamlit dashboard                      -> D
tests/                contract + parser tests
tasks/                your work card. Read yours
notebooks/            C's exploration
demo/                 committed known-good run for DEMO_MODE   -> D
```

## 7. Troubleshooting

**`ModuleNotFoundError: No module named 'logpulse'`**
Run from the repo root, or `export PYTHONPATH=$PWD` (PowerShell:
`$env:PYTHONPATH = $PWD`). `scripts/run_pipeline.py` adds the root itself.

**`no log files matched`**
Quote your glob so the shell doesn't expand it: `--logs 'data/raw/OpenStack/*.log'`.

**`unparsed_lines` is high in the ingest stats**
The real file format differs from the regex. Find the first failing line:

```python
from logpulse.parsers.openstack import LINE_RE
for line in open('data/raw/OpenStack/openstack_normal1.log'):
    if line.strip() and not LINE_RE.match(line.rstrip('\n')):
        print(repr(line)); break
```

Then widen `LINE_RE`. Tell A — it's their lane.

**`metrics.json` shows `labelled_windows: 0`**
The label join failed, so no metric is meaningful. Check
`events['label'].value_counts()` — it must contain `1`s. This blocks C
completely, so raise it immediately.

**MLAgent is skipped**
Fewer than 20 windows. Use a smaller `--window` (try `30s`) or more log lines.

**Streamlit shows "No run found"**
Point it at a run directory that exists: the sidebar field, or
`LOGPULSE_RUN_DIR=data/processed/synthetic streamlit run ui/app.py`.

**Pipeline is slow on BGL**
Start with `--limit 500000`. Full BGL is 4.7M lines; parse it once, then work
off `events.parquet` instead of re-parsing.

## 8. The rule that decides our score

**Detection is code. The model only explains.**

The panel's guidance was explicit: don't build something that just prompts an
LLM and prints the answer. So no agent that detects, scores or ranks may call a
model. `python scripts/run_pipeline.py` must always work with no API key set.
If that ever breaks, it's a P0 — stop and fix it.

The Day 2 advisor is the single LLM caller. It receives `Finding` objects that
are already scored and already carry their evidence, and it never sees a raw
log line.
