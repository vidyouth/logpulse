"""Log template mining: turn free-text messages into template ids.

Two backends:
  * Drain3 (preferred, incremental tree-based clustering)
  * a built-in masking templater (no dependency, always available)

Both expose `fit_transform(messages) -> (template_ids, templates)`.
The masking backend is deterministic, which matters for a demo.
"""
from __future__ import annotations

import hashlib
import re
from typing import Sequence

# Order matters: most specific first.
MASK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<UUID>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<IP>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<HEX>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<HEX>"),
    (re.compile(r"\b[A-Za-z]:\\[^\s]+"), "<PATH>"),
    (re.compile(r"(?<![\w.])/(?:[\w.\-+@]+/)+[\w.\-+@]*"), "<PATH>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\b"), "<TIME>"),
    (re.compile(r"\b\d+\.\d+\b"), "<FLOAT>"),
    (re.compile(r"\b\d+\b"), "<NUM>"),
    (re.compile(r"\bR\d{2}-M\d-N\d+(?:-[CI]:J\d+-U\d+)?\b"), "<NODE>"),
]

_SPLIT_RE = re.compile(r"\s+")


def mask(message: str) -> str:
    """Replace variable parts of a message with placeholders."""
    out = message
    for pattern, placeholder in MASK_PATTERNS:
        out = pattern.sub(placeholder, out)
    return _SPLIT_RE.sub(" ", out).strip()


def _template_id(template: str) -> str:
    return "E" + hashlib.sha1(template.encode()).hexdigest()[:8]


class MaskingTemplater:
    """Dependency-free templater. Good enough and fully deterministic."""

    name = "masking"

    def __init__(self) -> None:
        self.templates: dict[str, str] = {}

    def fit_transform(self, messages: Sequence[str]) -> tuple[list[str], list[str]]:
        ids: list[str] = []
        tpls: list[str] = []
        for msg in messages:
            tpl = mask(msg or "")
            tid = _template_id(tpl)
            self.templates.setdefault(tid, tpl)
            ids.append(tid)
            tpls.append(tpl)
        return ids, tpls


class Drain3Templater:
    """Drain3 backend. Falls back to masking if drain3 is not installed."""

    name = "drain3"

    def __init__(self, *, sim_th: float = 0.4, depth: int = 4) -> None:
        from drain3 import TemplateMiner  # noqa: PLC0415
        from drain3.template_miner_config import TemplateMinerConfig  # noqa: PLC0415

        config = TemplateMinerConfig()
        config.drain_sim_th = sim_th
        config.drain_depth = depth
        config.profiling_enabled = False
        self._miner = TemplateMiner(config=config)
        self.templates: dict[str, str] = {}

    def fit_transform(self, messages: Sequence[str]) -> tuple[list[str], list[str]]:
        ids: list[str] = []
        tpls: list[str] = []
        for msg in messages:
            result = self._miner.add_log_message(mask(msg or ""))
            tid = f"E{result['cluster_id']}"
            tpl = result["template_mined"]
            self.templates[tid] = tpl
            ids.append(tid)
            tpls.append(tpl)
        return ids, tpls


def get_templater(backend: str = "auto"):
    """backend: "auto" | "drain3" | "masking"."""
    if backend in ("auto", "drain3"):
        try:
            return Drain3Templater()
        except Exception:
            if backend == "drain3":
                raise
    return MaskingTemplater()
