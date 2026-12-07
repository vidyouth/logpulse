# LogPulse - 90-second pitch

<!-- GENERATED: edit docs/PITCH.template.md, then run `python scripts/render_pitch.py`.
     Every number below is filled in from a generated file; none is typed by hand. -->

## The story (about 90 seconds)

**Problem (15s).** A modern stack emits millions of log lines. Our real OpenStack sample alone is
207,820 lines across 3 services, parsed at
100%. Failures announce themselves in those logs long before the outage, but nobody
is reading them, and a raw alert flood is noise.

**The rule (15s).** *Detection is code. The LLM only explains.* No agent that detects, scores or ranks calls a
language model. Every anomaly is pandas, numpy and scikit-learn, carries the raw log lines that triggered it, and the
whole pipeline runs with no LLM credentials at all. The model appears only on Day 2, as a writer that is handed
findings and never sees a raw log, and every number it states is re-checked against the data.

**The system (25s).** Three independent detector families run in parallel: statistical (z-score, MAD, EWMA drift),
ML (IsolationForest, LOF) and sequence (first-seen and rare templates, Markov surprise). A weighted consensus vote
merges them. The weights are not guessed: each family's weight comes from its measured F1 on
5 planted-failure scenarios (gradual_errors, saturation, cascade, latency_spike, benign_spike), which the evaluation data never
touched. If a detector crashes, the run degrades; it does not die.

**The numbers (25s).** On a held-out planted failure the ensemble reaches F1 0.819 against
0.655 for the best single detector (iforest),
fires 21.1 minutes before the first labelled failure, and suppresses
18 benign traffic spikes that a naive threshold would have paged on.

**Honest caveat, on the real data.** On the real OpenStack labels our F1 is only 0.028 and
the ensemble does not beat its best single detector. We say so, and we know why: the dataset labels *every* row of its
abnormal file anomalous (18,434 rows), but its label file lists only
4 instances, which touch just
112 lines. The abnormal period contains almost no error lines, so
windowed error detectors have little to find. That is a labelling gap, not a hidden result.

**Day 2 (10s).** Correlation to rank the root-cause service, a prediction agent for failures before they happen, a
deterministic rulebook for next-best actions, and the advisor that turns all of it into prose, with every claim
verified in code.

## Prepared answer: "Why agents and not one script?"

Each agent is an independent detector with its own failure mode. They run in parallel over a shared context, and their
findings are merged by a weighted consensus vote whose weights come from each detector's measured F1. One agent failing
degrades the score rather than killing the run - we demonstrate that live by forcing the ML agent to fail. And no agent
in the detection path calls a language model; the model shows up only in the Day 2 advisor, which is handed findings
and never sees a raw log.

## Prepared answers to the likely follow-ups

- **"Where do the weights come from?"** `python -m sim.calibrate` measures every detector on planted-failure scenarios and
  writes `reports/calibration/detector_f1.json`; `logpulse/calibration.py` turns F1 into weights. They are fitted on the
  sim scenarios only and reported on a different generator's data and on real logs.
- **"Why is real-data F1 low?"** See the caveat above. We report it instead of tuning to it.
- **"Did you tune thresholds until the demo looked good?"** No. We measured a variant that hides single-detector
  alerts and rejected it because it cost recall (see HANDOFF.md).
- **"Does it flag a benign traffic spike?"** The statistical agent suppresses it; the ML detectors still flag it. That is
  a known, measured gap, tracked as a strict xfail test.
