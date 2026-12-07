"""IngestAgent: raw log files -> parsed Parquet matching the contract.

Owner: PERSON A (data engineer). This is the critical path for Milestone 1.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from ..contracts import coerce_parsed, validate_parsed
from ..parsers import bgl, openstack
from ..templating import get_templater
from .base import Agent, AgentResult

PARSERS = {
    "openstack": openstack.parse,
    "bgl": bgl.parse,
}


class IngestAgent(Agent):
    name = "ingest"
    provides = ("events",)

    def run(self, ctx: dict[str, Any]) -> AgentResult:
        dataset: str = ctx.get("dataset") or self.config.get("dataset", "openstack")
        paths: list[str] = list(ctx.get("log_paths") or self.config.get("log_paths", []))
        limit: int | None = ctx.get("limit") or self.config.get("limit")
        out_path = ctx.get("events_path") or self.config.get("events_path")
        templater_backend = self.config.get("templater", "auto")

        if dataset not in PARSERS:
            return AgentResult(agent=self.name, ok=False,
                               error=f"no parser for dataset {dataset!r}; have {list(PARSERS)}")
        if not paths:
            return AgentResult(agent=self.name, ok=False, error="no log_paths given")

        parse = PARSERS[dataset]
        kwargs: dict[str, Any] = {"limit": limit}
        if dataset == "openstack":
            kwargs["anomaly_labels"] = ctx.get("anomaly_labels_path") or \
                self.config.get("anomaly_labels_path")

        events = parse(paths, **kwargs)
        unparsed = int(events.attrs.get("unparsed_lines", 0))

        # template mining
        templater = get_templater(templater_backend)
        if len(events):
            ids, tpls = templater.fit_transform(events["message"].tolist())
            events["template_id"] = pd.Series(ids, dtype="string")
            events["template"] = pd.Series(tpls, dtype="string")
        events = coerce_parsed(events)
        events = events.sort_values("ts").reset_index(drop=True)

        problems = validate_parsed(events, strict=False)

        # publish to the context BEFORE persisting: a disk or engine problem
        # must not cost us the parse, or every downstream agent starves.
        ctx["events"] = events

        write_error = ""
        if out_path:
            try:
                Path(out_path).parent.mkdir(parents=True, exist_ok=True)
                events.to_parquet(out_path, index=False)
            except Exception as exc:
                write_error = f"could not write {out_path}: {type(exc).__name__}: {exc}"
        if write_error:
            problems.append(write_error)
        return AgentResult(
            agent=self.name,
            ok=not problems,
            payload=events,
            error="; ".join(problems),
            stats={
                "dataset": dataset,
                "rows": len(events),
                "unparsed_lines": unparsed,
                "templater": templater.name,
                "unique_templates": int(events["template_id"].nunique()) if len(events) else 0,
                "services": sorted(events["service"].unique().tolist())[:50] if len(events) else [],
                "time_range": [
                    str(events["ts"].min()) if len(events) else None,
                    str(events["ts"].max()) if len(events) else None,
                ],
                "labelled_anomalous_rows": int((events["label"] == 1).sum()) if len(events) else 0,
                "written_to": str(out_path) if out_path else None,
            },
        )
