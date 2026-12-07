"""BGL parser (loghub Blue Gene/L supercomputer dataset).

Raw line shape (10 whitespace-separated fields, content is the remainder):
    - 1117838570 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.50.363779 \
    R02-M1-N0-C:J12-U11 RAS KERNEL INFO instruction cache parity error corrected

Fields: <label> <unix_ts> <date> <node> <time> <node_repeat> <type> \
        <component> <level> <content>

Ground truth is built in and free: the first field is "-" for a normal line,
otherwise it is an alert category such as KERNDTLB or APPREAD. That gives us a
labelled failure timeline with no extra work, which is what the brief asks for
("at least one known failure scenario for validation").
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Iterator

import pandas as pd

from ..contracts import ERROR_LEVELS, LABEL_ANOMALY, LABEL_NORMAL, coerce_parsed

N_FIELDS = 10

# BGL "component" is the real subsystem (KERNEL, APP, LINKCARD, ...).
# We use it as `service` because correlation across subsystems is the story.
TIME_FMT = "%Y-%m-%d-%H.%M.%S.%f"


def iter_lines(paths: Iterable[str | Path]) -> Iterator[tuple[str, int, str]]:
    for path in paths:
        p = Path(path)
        with p.open("r", errors="replace") as fh:
            for i, line in enumerate(fh, start=1):
                line = line.rstrip("\n")
                if line.strip():
                    yield p.name, i, line


def parse(paths: Iterable[str | Path], *, limit: int | None = None) -> pd.DataFrame:
    """Parse BGL logs into the LogPulse parsed-event contract."""
    rows: list[dict] = []
    unparsed = 0

    for source_file, line_no, line in iter_lines(paths):
        parts = line.split(maxsplit=N_FIELDS - 1)
        if len(parts) < N_FIELDS:
            unparsed += 1
            continue
        (
            raw_label,
            _unix_ts,
            _date,
            node,
            time_str,
            _node_repeat,
            log_type,
            component,
            level,
            content,
        ) = parts[:N_FIELDS]

        level = level.upper()
        is_alert = raw_label != "-"

        rows.append(
            {
                "ts": time_str,
                "dataset": "bgl",
                "service": component or "UNKNOWN",   # KERNEL / APP / LINKCARD / ...
                "component": f"{log_type}.{component}",
                "node": node,
                "level": level,
                "message": content,
                "entity_id": node,
                "is_error": level in ERROR_LEVELS or is_alert,
                "label": LABEL_ANOMALY if is_alert else LABEL_NORMAL,
                "raw_line_no": line_no,
                "source_file": source_file,
            }
        )
        # keep the alert category for root-cause storytelling
        rows[-1]["alert_category"] = "" if raw_label == "-" else raw_label

        if limit and len(rows) >= limit:
            break

    df = pd.DataFrame(rows)
    if not df.empty:
        df["ts"] = pd.to_datetime(df["ts"], format=TIME_FMT, errors="coerce")
        # a few BGL lines carry a malformed timestamp; fall back to generic parse
        bad = df["ts"].isna()
        if bad.any():
            df.loc[bad, "ts"] = pd.to_datetime(
                df.loc[bad, "ts"], errors="coerce", format="mixed"
            )

    extra = df[["alert_category"]] if "alert_category" in df.columns else None
    df = coerce_parsed(df)
    if extra is not None:
        df["alert_category"] = extra["alert_category"].astype("string").fillna("")
    df.attrs["unparsed_lines"] = unparsed
    return df
