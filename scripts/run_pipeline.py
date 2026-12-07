#!/usr/bin/env python3
"""Run the LogPulse Day 1 pipeline end to end.

Examples
--------
    # OpenStack, 1-minute windows
    python scripts/run_pipeline.py \
        --dataset openstack \
        --logs 'data/raw/OpenStack/*.log' \
        --labels data/raw/OpenStack/anomaly_labels.txt \
        --out data/processed/openstack

    # BGL, first 300k lines, 5-minute windows
    python scripts/run_pipeline.py \
        --dataset bgl --logs data/raw/BGL/BGL.log \
        --limit 300000 --window 5min \
        --out data/processed/bgl
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from logpulse import evaluation  # noqa: E402
from logpulse.agents import exploration_agent  # noqa: E402
from logpulse.orchestrator import build_day1_pipeline, save_outputs  # noqa: E402


def expand(patterns: list[str]) -> list[str]:
    paths: list[str] = []
    for pattern in patterns:
        matched = sorted(glob.glob(pattern))
        if matched:
            paths.extend(matched)
        elif Path(pattern).exists():
            paths.append(pattern)
    return paths


def main() -> int:
    ap = argparse.ArgumentParser(description="LogPulse Day 1 pipeline")
    ap.add_argument("--dataset", required=True, choices=["openstack", "bgl"])
    ap.add_argument("--logs", nargs="+", required=True, help="log file paths or globs")
    ap.add_argument(
        "--labels", default=None, help="OpenStack anomaly_labels.txt (ignored for BGL)"
    )
    ap.add_argument(
        "--out",
        default="data/processed/run",
        help="output directory for parquet + report",
    )
    ap.add_argument(
        "--window", default="1min", help="aggregation window, e.g. 1min, 5min"
    )
    ap.add_argument("--limit", type=int, default=None, help="max log lines to parse")
    ap.add_argument(
        "--min-votes",
        type=int,
        default=1,
        help="detector families that must agree for a consensus finding",
    )
    ap.add_argument("--contamination", type=float, default=0.02)
    ap.add_argument(
        "--exploration-out",
        default=None,
        help="path prefix for the exploration report (writes <prefix>.md and "
        "<prefix>.json). Default: <out>/exploration",
    )
    ap.add_argument(
        "--weights",
        default=None,
        help="path to a detector_f1.json calibration file, or 'handset'. "
        "Default: reports/calibration/detector_f1.json if it exists",
    )
    ap.add_argument("--no-eval", action="store_true", help="skip the metrics report")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    paths = expand(args.logs)
    if not paths:
        print(f"ERROR: no log files matched {args.logs}", file=sys.stderr)
        return 2
    print(
        f"parsing {len(paths)} file(s): {paths[:5]}{' ...' if len(paths) > 5 else ''}"
    )

    out_dir = Path(args.out)
    pipeline = build_day1_pipeline(
        ml={"contamination": args.contamination},
        evidence={"min_votes": args.min_votes, "weights_path": args.weights},
    )

    ctx = {
        "dataset": args.dataset,
        "log_paths": paths,
        "anomaly_labels_path": args.labels,
        "limit": args.limit,
        "window": args.window,
        "events_path": str(out_dir / "events.parquet"),
    }

    report = pipeline.run(ctx)
    print(report.summary())

    written = save_outputs(report, ctx, out_dir)
    print("\nwrote:")
    for k, v in written.items():
        print(f"  {k}: {v}")
    print(f"  events: {ctx['events_path']}")

    exploration = ctx.get("exploration")
    if exploration:
        prefix = (
            Path(args.exploration_out)
            if args.exploration_out
            else out_dir / "exploration"
        )
        prefix.parent.mkdir(parents=True, exist_ok=True)
        runtime = sum(r.duration_s for r in report.results)
        prefix.with_suffix(".json").write_text(
            json.dumps(
                {**exploration, "pipeline_runtime_s": round(runtime, 2)},
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        prefix.with_suffix(".md").write_text(
            exploration_agent.render_markdown(exploration, runtime_s=runtime),
            encoding="utf-8",
        )
        print(f"  exploration: {prefix.with_suffix('.md')}")

    if not args.no_eval and ctx.get("events") is not None:
        metrics = evaluation.report(
            report.findings,
            ctx["events"],
            window=args.window,
            raw_findings=ctx.get("findings_raw_enriched") or ctx.get("findings_raw"),
        )
        metrics["consensus_weights"] = ctx.get("consensus_weights")
        (out_dir / "metrics.json").write_text(
            json.dumps(metrics, indent=2, default=str)
        )
        print("\n" + "=" * 72)
        print("EVALUATION vs ground-truth labels")
        print("=" * 72)
        o = metrics["overall"]
        print(f"labelled windows : {metrics['labelled_windows']}")
        print(f"anomalous windows: {metrics['anomalous_windows']}")
        print(f"precision        : {o['precision']:.3f}")
        print(f"recall           : {o['recall']:.3f}")
        print(f"f1               : {o['f1']:.3f}")
        print(f"tp/fp/fn         : {o['tp']}/{o['fp']}/{o['fn']}")
        lt = metrics["lead_time"]
        if lt.get("failure_detected"):
            print(
                f"lead time        : {lt['lead_time_minutes']} min before first labelled failure"
            )
        print("\nper detector:")
        for row in metrics["per_detector"][:12]:
            print(
                f"  {row['detector']:<28} P={row['precision']:.3f} R={row['recall']:.3f} F1={row['f1']:.3f}"
            )
        print(f"\nmetrics written to {out_dir / 'metrics.json'}")

    # A dead detector degrades the run (exit 0, flagged in the report); a dead
    # ingest/metrics/evidence agent means there is nothing to show (exit 1).
    if report.degraded:
        print(
            f"WARNING: degraded run, failed agents: {report.failed_agents}",
            file=sys.stderr,
        )
    return 1 if report.critical_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
