# demo/ — a committed known-good run

This is a complete pipeline run on the synthetic dataset, committed so the
dashboard works the moment you clone, with nothing installed and no dataset
downloaded:

```bash
LOGPULSE_RUN_DIR=demo streamlit run ui/app.py
```

`events.parquet` is deliberately absent — it is large and the evidence is
already baked into `findings.parquet`.

**Owner: PERSON D.** Replace these with a run on the real OpenStack data as
soon as the pipeline works on it, and keep them current. This folder is the
demo safety net: if the venue wifi dies or someone breaks the parser at 4:55,
the demo still runs from here.

Numbers in this run (synthetic data, planted failure):

| metric | value |
|---|---|
| precision | 0.615 |
| recall | 0.842 |
| F1 | 0.711 |
| lead time before first labelled failure | 21.1 min |
| benign traffic spikes suppressed | 18 |
| best single detector F1 | 0.500 (`ewma_drift_error_rate`) |
