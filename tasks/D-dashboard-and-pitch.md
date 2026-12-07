# Card D — Dashboard, pitch and demo safety

You own what the judges actually see. A pipeline nobody can look at scores
nothing, and a demo that dies on stage scores less than that.

## Own

- `ui/app.py`
- the slide deck
- the backup demo video
- the checkpoint script (who says what, in what order)

## Do not touch

Anything under `logpulse/`. If you need a number that isn't in the parquet
files, ask E to add it rather than computing it in the UI.

## Start here (T+0) — you are not blocked on anyone

```bash
make install
make synthetic
make run-synthetic
make ui                  # http://localhost:8501
```

A working 5-tab dashboard already exists: Overview, Anomalies, Evidence,
Accuracy, Agent run. It reads only the contract files, so it works on synthetic
data now and on real data later with no change.

## Your work, in priority order

1. **Make it look like one product, not a notebook.** Set the page title and
   icon, tighten the spacing, pick one accent colour and use it everywhere. The
   `dataviz` skill in this repo's Claude setup has a palette if you want one.
   Judges score polish, and this is cheap polish.

2. **The Evidence tab is the money tab.** When a judge asks "why did you flag
   that?", you click one finding and the answer is on screen: the metric, the
   observed vs baseline number, which detectors voted, and the actual log
   lines. Make that flow smooth enough to do in 15 seconds. Practise it.

3. **Add a DEMO_MODE.** An environment variable that makes the dashboard load a
   committed run directory from `demo/` instead of `data/processed/`. Copy a
   known-good run into `demo/` once the real data works:

   ```bash
   mkdir -p demo && cp data/processed/openstack/*.parquet data/processed/openstack/*.json demo/
   ```

   `demo/` is small (findings and features only, not events) so it can be
   committed. If the venue wifi dies or someone breaks the parser at 4:55, the
   demo still runs. Do this *today*, not tomorrow.

4. **Record the backup video** as soon as the real pipeline works once. Two to
   three minutes, screen recording with your voice: problem, architecture, live
   detection, evidence, accuracy numbers. If the live demo fails, you play this
   and nobody panics.

## Slides for the Day 1 checkpoint (keep it to 5)

1. **Problem and approach** — "detection is code; the model explains, it does
   not decide". Say this sentence out loud; it is what the panel asked for.
2. **Architecture** — the agent diagram from `CLAUDE.md`. Name the six agents
   and say they run in parallel and vote.
3. **What we found in the logs** — C's charts and the five findings.
4. **How we know it's right** — C's precision/recall/F1 and the per-detector
   table showing the ensemble on top.
5. **Live dashboard** — 60 seconds, ending on the Evidence tab.

## The Day 1 checkpoint script

> "Show us how you explored the logs, what key patterns you found, and what
> early signals you detected."

Order: C talks for 90 seconds on exploration and findings → A says one sentence
on scale ("207k lines parsed, under 1% unparsed, 4.7M on BGL") → B says one
sentence per detector family → you drive the dashboard → E answers the
architecture question if it comes.

**Everyone must be able to explain their own part.** Rehearse once at 4:45.

## Done when

- [ ] dashboard runs from a single command and looks deliberate
- [ ] Evidence tab answers "why?" in under 15 seconds
- [ ] `demo/` contains a committed known-good run and DEMO_MODE works
- [ ] backup video recorded
- [ ] 5 slides done, and everyone knows their 60 seconds
