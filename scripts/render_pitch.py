#!/usr/bin/env python3
"""Render docs/PITCH.md from docs/PITCH.template.md using generated files only.

    python scripts/render_pitch.py

Placeholders look like {{ks.synthetic.ensemble.f1|.3f}}: a dotted path into one
of the source files below, then an optional format spec. A placeholder that does
not resolve is an error, so a renamed field breaks the build instead of
silently printing nothing. No number in the pitch is typed by hand.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "ks": ROOT / "reports" / "key_slide.json",  # scripts/key_slide.py
    "explore": ROOT
    / "reports"
    / "m1_exploration.json",  # ExplorationAgent, real OpenStack
    "cal": ROOT
    / "reports"
    / "calibration"
    / "detector_f1.json",  # python -m sim.calibrate
    "bgl": ROOT / "reports" / "bgl_exploration.json",  # ExplorationAgent, real BGL (1.5M-line subset)
    "bglm": ROOT / "demo" / "metrics.json",  # demo run = real BGL
    "syn": ROOT / "demo" / "metrics.json",  # demo run = planted synthetic
    "synrep": ROOT / "demo" / "pipeline_report.json",
}
PLACEHOLDER = re.compile(r"\{\{\s*([\w.\-]+)\s*(?:\|\s*([^}\s]+))?\s*\}\}")


def lookup(data: dict, path: str):
    cur = data
    for part in path.split("."):
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


def main() -> int:
    docs = {}
    for key, path in SOURCES.items():
        if not path.exists():
            print(
                f"ERROR: {path} missing; run the pipeline / key_slide / sim.calibrate first",
                file=sys.stderr,
            )
            return 2
        docs[key] = json.loads(path.read_text(encoding="utf-8"))

    def sub(m: re.Match[str]) -> str:
        src, _, rest = m.group(1).partition(".")
        spec = m.group(2) or ""
        try:
            val = lookup(docs[src], rest)
        except (KeyError, IndexError, TypeError) as exc:
            raise SystemExit(f"unresolved placeholder {m.group(0)}: {exc!r}")
        if spec == "len":
            return str(len(val))
        if spec == "join":
            return ", ".join(map(str, val))
        if spec == "pct":
            return f"{float(val) * 100:.0f}%"
        return format(val, spec) if spec else str(val)

    tpl = (ROOT / "docs" / "PITCH.template.md").read_text(encoding="utf-8")
    out = PLACEHOLDER.sub(sub, tpl)
    (ROOT / "docs" / "PITCH.md").write_text(out, encoding="utf-8")
    print(f"wrote docs/PITCH.md ({len(PLACEHOLDER.findall(tpl))} generated values)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
