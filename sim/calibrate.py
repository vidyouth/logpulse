"""Calibration hook: measure every detector's F1 on the sim scenarios.

    python -m sim.calibrate                # writes reports/calibration/detector_f1.json

Consumed by `logpulse/calibration.py`, which turns per-family F1 into the
consensus-vote weights. Documented path: reports/calibration/detector_f1.json.

Leakage rule: the weights are fitted on these sim scenarios ONLY. The planted
synthetic run (scripts/make_synthetic.py) and the real OpenStack run are never
seen here, so F1 reported on them is held-out.

Pooling: true/false positives and false negatives are summed over all scenarios
(micro-average) before computing F1. That matters for the benign scenario: it
has no anomalies, so a detector that fires on it can only add false positives,
and macro-averaging a 0/0 recall would hide exactly that.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from logpulse import evaluation  # noqa: E402
from logpulse.agents.evidence_agent import DETECTOR_WEIGHTS, detector_family  # noqa: E402
from logpulse.orchestrator import Orchestrator  # noqa: E402

from .scenarios import SCENARIOS, write_scenario  # noqa: E402

DEFAULT_OUT = ROOT / "reports" / "calibration" / "detector_f1.json"


def run_detectors(log: str, labels: str, window: str = "1min") -> dict[str, Any]:
    """Run ingest -> metrics -> the three detector families, no consensus step.

    Returns the context so callers can reuse events and raw findings. Raw (not
    ensembled) findings, because the weights being measured are what the
    ensemble will *consume*.
    """
    from logpulse.agents.ingest_agent import IngestAgent
    from logpulse.agents.metrics_agent import MetricsAgent
    from logpulse.agents.ml_agent import MLAgent
    from logpulse.agents.sequence_agent import SequenceAgent
    from logpulse.agents.statistical_agent import StatisticalAgent

    ctx: dict[str, Any] = {
        "dataset": "openstack",
        "log_paths": [log],
        "anomaly_labels_path": labels,
        "limit": None,
        "window": window,
    }
    report = Orchestrator(
        [IngestAgent(), MetricsAgent(), StatisticalAgent(), MLAgent(), SequenceAgent()]
    ).run(ctx)
    ctx["_report"] = report
    return ctx


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {
        "precision": round(p, 4),
        "recall": round(r, 4),
        "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
    }


def calibrate(
    names: list[str] | None = None, work_dir: str | Path = "data/sim"
) -> dict[str, Any]:
    names = names or list(SCENARIOS)
    per_det: dict[str, dict[str, int]] = {}
    per_fam: dict[str, dict[str, int]] = {}
    per_scenario: dict[str, Any] = {}

    for name in names:
        paths = write_scenario(SCENARIOS[name], Path(work_dir) / name)
        ctx = run_detectors(paths["log"], paths["labels"])
        failed = ctx["_report"].failed_agents
        if failed:
            raise RuntimeError(
                f"calibration needs every detector healthy; {name}: failed {failed}"
            )
        truth = evaluation.label_windows(ctx["events"], window="1min")
        raw = ctx.get("findings_raw") or []
        fam_raw = [
            dataclasses.replace(f, detector=detector_family(f.detector)) for f in raw
        ]

        scen: dict[str, Any] = {"anomalous_windows": int(truth["is_anomalous"].sum())}
        for bucket, findings, key in (
            (per_det, raw, "detector"),
            (per_fam, fam_raw, "detector"),
        ):
            for d in sorted({getattr(f, key) for f in findings}):
                m = evaluation.evaluate_findings(findings, truth, detector=d)
                acc = bucket.setdefault(d, {"tp": 0, "fp": 0, "fn": 0})
                acc["tp"] += m.tp
                acc["fp"] += m.fp
                acc["fn"] += m.fn
        per_scenario[name] = scen

    # every known family appears, even if it never fired (F1 = 0 is a measurement)
    for fam in DETECTOR_WEIGHTS:
        per_fam.setdefault(fam, {"tp": 0, "fp": 0, "fn": 0})
    return {
        "generated_by": "python -m sim.calibrate",
        "calibration_set": names,
        "window": "1min",
        "pooling": "micro (tp/fp/fn summed across scenarios)",
        "per_family": {k: {**v, **_prf(**v)} for k, v in sorted(per_fam.items())},
        "per_detector": {k: {**v, **_prf(**v)} for k, v in sorted(per_det.items())},
        "scenarios": per_scenario,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sim.calibrate", description=__doc__)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--work-dir", default="data/sim")
    args = ap.parse_args(argv)
    result = calibrate(work_dir=args.work_dir)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"calibration set: {result['calibration_set']}")
    for fam, m in sorted(result["per_family"].items(), key=lambda kv: -kv[1]["f1"]):
        print(
            f"  {fam:<22} P={m['precision']:.3f} R={m['recall']:.3f} F1={m['f1']:.3f}"
        )
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
