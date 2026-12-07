"""Dataset parsers. Each `parse()` returns the parsed-event contract.

To add a dataset: write a module with `parse(paths, *, limit=None) -> DataFrame`
that ends with `coerce_parsed(df)`, then register it in
`logpulse.agents.ingest_agent.PARSERS`.
"""

from . import bgl, openstack  # noqa: F401

__all__ = ["openstack", "bgl"]
