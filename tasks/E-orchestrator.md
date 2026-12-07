# Card E — Orchestrator and integration (you)

You own the seams. Your job is that four lanes land as one working system twice
today: once at 3:00 and once at 5:00.

## Own

- `logpulse/contracts.py` — only you change it
- `logpulse/orchestrator.py`
- `logpulse/agents/evidence_agent.py` (evidence + the consensus vote)
- `logpulse/agents/base.py`
- merges, and the architecture answer when a judge asks

## The schedule you are enforcing

| time | gate |
|---|---|
| T+0 | repo cloned by all 5, `make install` done, cards handed out, **download started** |
| T+20 | A has `events.parquet` from synthetic or real data |
| T+45 | first full merge. Pipeline runs end to end on real OpenStack |
| 2:30 | **freeze for Milestone 1.** Tag it. Rehearse the checkpoint |
| 3:00 | Milestone 1 checkpoint |
| 4:15 | second full merge. Detectors + metrics in |
| 4:45 | **freeze for Milestone 2.** Tag it. Rehearse |
| 5:00 | Milestone 2 checkpoint |

Tag every working state so you can always get back to one:

```bash
git tag demo-safe-m1 && git push --tags
```

Do this the moment the pipeline works. It costs five seconds and it is the
difference between a bad afternoon and a lost checkpoint.

## Your actual work

1. **Hand out the cards and start the download.** Nothing else matters until
   `bash scripts/download_data.sh data/raw` is running on A's machine. 709 MB
   over venue wifi is the longest pole in the day.

2. **Guard the contract.** If someone wants a field renamed, say no unless it
   is broken. If it is broken, change `contracts.py`, update `CONTRACT.md`, and
   announce it in the group chat. A silent rename costs 20 minutes of four
   people's time.

3. **Own the consensus vote.** `evidence_agent.ensemble` is the thing that
   makes this a multi-agent system rather than four scripts. The weights in
   `DETECTOR_WEIGHTS` are currently hand-set — once C has per-detector F1
   numbers, set each weight from its measured F1 instead. That is a two-line
   change and it turns "we guessed the weights" into "the weights are derived
   from measured per-detector accuracy", which is a much better answer.

4. **Merge every 45 minutes, not at the end.** Pull each branch, run
   `make test` and `make run-synthetic`, then merge. Never merge a branch that
   breaks the no-API-key run.

5. **Prepare the architecture answer.** You will be asked some version of
   "why is this agents and not one script?". The answer:

   > Each agent is an independent detector with its own failure mode. They run
   > in parallel over a shared context, and their findings are merged by a
   > weighted consensus vote whose weights come from each detector's measured
   > F1. One agent failing degrades the score rather than killing the run. And
   > no agent in the detection path calls a language model — the model shows up
   > only in the Day 2 advisor, which is handed findings and never sees a raw
   > log.

6. **Start Day 2 scaffolding at 4:30** if Milestone 2 is on track. Stubs for
   `CorrelationAgent`, `PredictionAgent`, `RecommendationAgent`, `AdvisorAgent`
   so tomorrow starts with four files to fill, not four files to design. The
   `correlation_id` and `predicted` fields on `Finding` already exist for this.

## What you must not do

- Write detector code. That is B's lane, and you can't review your own work.
- Let anyone build the LLM advisor today. It is a Day 2 deliverable and it is
  the one part that cannot save a weak Day 1.
- Skip the 2:30 and 4:45 freezes. A rehearsed demo on slightly worse numbers
  beats an unrehearsed demo on better ones.

## Done when

- [ ] `demo-safe-m1` and `demo-safe-m2` tags exist and both run
- [ ] detector weights derived from measured F1, not hand-set
- [ ] every teammate can explain their own lane in one sentence
- [ ] Day 2 agent stubs committed
