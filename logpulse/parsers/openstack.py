"""OpenStack parser (loghub OpenStack dataset).

Raw line shape:
    nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO \
    nova.osapi_compute.wsgi.server [req-38101a0b-... 113d3a99... - - -] \
    10.11.10.1 "GET /v2/.../servers/detail HTTP/1.1" status: 200 len: 1893 time: 0.2477829

Fields: <logfile> <date> <time> <pid> <level> <component> [<addr>] <content>

Ground truth: the dataset ships `openstack_abnormal.log` / `openstack_normal*.log`
and an `anomaly_labels.txt` listing anomalous VM instance UUIDs. We label a row
anomalous when its instance UUID is in that list, or when the row came from the
abnormal log file.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Iterator

import pandas as pd

from ..contracts import (
    ERROR_LEVELS,
    LABEL_ANOMALY,
    LABEL_NORMAL,
    LABEL_UNKNOWN,
    coerce_parsed,
)

LINE_RE = re.compile(
    r"^(?P<logfile>\S+)\s+"
    r"(?P<date>\d{4}-\d{2}-\d{2})\s+"
    r"(?P<time>\d{2}:\d{2}:\d{2}[.,]\d+)\s+"
    r"(?P<pid>\d+)\s+"
    r"(?P<level>[A-Z]+)\s+"
    r"(?P<component>\S+)\s*"
    r"(?:\[(?P<addr>[^\]]*)\]\s*)?"
    r"(?P<content>.*)$"
)

UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I
)

# nova-api.log.1.2017-05-16_13:53:08 -> nova-api
SERVICE_RE = re.compile(r"^(?P<service>[a-z0-9_-]+?)\.log")


def _service_from_logfile(logfile: str) -> str:
    m = SERVICE_RE.match(logfile)
    if m:
        return m.group("service")
    return logfile.split(".")[0] or "unknown"


def load_anomaly_labels(path: str | Path | None) -> set[str]:
    """Read anomaly_labels.txt -> set of anomalous instance UUIDs."""
    if not path:
        return set()
    p = Path(path)
    if not p.exists():
        return set()
    labels: set[str] = set()
    for line in p.read_text(errors="replace").splitlines():
        labels.update(m.group(0).lower() for m in UUID_RE.finditer(line))
    return labels


def iter_lines(paths: Iterable[str | Path]) -> Iterator[tuple[str, int, str]]:
    for path in paths:
        p = Path(path)
        with p.open("r", errors="replace") as fh:
            for i, line in enumerate(fh, start=1):
                line = line.rstrip("\n")
                if line:
                    yield p.name, i, line


def parse(
    paths: Iterable[str | Path],
    *,
    anomaly_labels: str | Path | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    """Parse OpenStack logs into the LogPulse parsed-event contract."""
    anomalous_ids = load_anomaly_labels(anomaly_labels)
    rows: list[dict] = []
    unparsed = 0

    for source_file, line_no, line in iter_lines(paths):
        m = LINE_RE.match(line)
        if not m:
            unparsed += 1
            continue
        g = m.groupdict()
        level = (g["level"] or "INFO").upper()
        content = g["content"] or ""

        uuids = [u.lower() for u in UUID_RE.findall(content)]
        # req-<uuid> is a request id, not an instance id; prefer later uuids
        entity_id = ""
        for u in uuids:
            if f"req-{u}" not in content.lower():
                entity_id = u
                break

        from_abnormal_file = "abnormal" in source_file.lower()
        if entity_id and entity_id in anomalous_ids:
            label = LABEL_ANOMALY
        elif from_abnormal_file:
            label = LABEL_ANOMALY
        elif anomalous_ids or "normal" in source_file.lower():
            label = LABEL_NORMAL
        else:
            label = LABEL_UNKNOWN

        rows.append(
            {
                "ts": f"{g['date']} {g['time'].replace(',', '.')}",
                "dataset": "openstack",
                "service": _service_from_logfile(g["logfile"]),
                "component": g["component"] or "",
                "node": "",
                "level": level,
                "message": content,
                "entity_id": entity_id,
                "is_error": level in ERROR_LEVELS,
                "label": label,
                "raw_line_no": line_no,
                "source_file": source_file,
            }
        )
        if limit and len(rows) >= limit:
            break

    df = pd.DataFrame(rows)
    if not df.empty:
        df["ts"] = pd.to_datetime(df["ts"], errors="coerce")
    df = coerce_parsed(df)
    df.attrs["unparsed_lines"] = unparsed
    return df
