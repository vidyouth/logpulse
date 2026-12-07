# Task cards

One card per person. Each card is self-contained: what you own, the exact
commands, what "done" means, and what you must not touch so we don't collide.

| card | lane | owns | deadline |
|---|---|---|---|
| [A](A-data-engineer.md) | data | parsers, ingest, feature table | Milestone 1 (3:00) |
| [B](B-detectors.md) | detection | statistical, ML, sequence detectors | Milestone 2 (5:00) |
| [C](C-eda-and-evaluation.md) | analysis | EDA, ground truth, metrics | M1 charts by 3:00, metrics by 5:00 |
| [D](D-dashboard-and-pitch.md) | demo | dashboard, slides, demo video | 3:00 shell, 5:00 full |
| [E](E-orchestrator.md) | integration | contract, orchestrator, consensus, merges | continuous |

## The 30-second version for everybody

- Detection is **code**, not prompting. The LLM shows up on Day 2 and only
  explains findings it is handed. `scripts/run_pipeline.py` must always work
  with no API key.
- Code against [`CONTRACT.md`](../CONTRACT.md). Three shapes: events → features
  → findings. Nobody waits for anybody.
- Don't have the real dataset yet? `make synthetic` writes logs in the real
  OpenStack and BGL formats with a planted failure. Build on that, swap later,
  no code change.
- Branch per person: `git checkout -b <yourname>/<lane>`. Push often. Small PRs.
- Never commit anything under `data/`.
