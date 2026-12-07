"""CLI: python -m sim --scenario <name|all> --out data/sim/<name>"""
from __future__ import annotations

import argparse
import sys

from .scenarios import SCENARIOS, write_scenario


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sim", description=__doc__)
    ap.add_argument("--scenario", default="all", help="scenario name or 'all'")
    ap.add_argument("--out", default="data/sim", help="output dir; with 'all', one sub-dir per scenario")
    ap.add_argument("--seed", type=int, default=None, help="override the scenario's default seed")
    ap.add_argument("--list", action="store_true", help="list scenarios and exit")
    args = ap.parse_args(argv)

    if args.list:
        for s in SCENARIOS.values():
            print(f"{s.name:<18} {s.problem_case:<4} {s.description}")
        return 0

    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        print(f"unknown scenario(s) {unknown}; choose from {list(SCENARIOS)}", file=sys.stderr)
        return 2
    from pathlib import Path

    for name in names:
        out = Path(args.out) / name if args.scenario == "all" else Path(args.out)
        paths = write_scenario(SCENARIOS[name], out, seed=args.seed)
        print(f"{name:<18} -> {paths['log']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
