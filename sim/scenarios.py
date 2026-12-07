"""Scenario library: one planted-failure generator per problem-statement case.

Why this exists: the real OpenStack dataset has a single failure style (and a
file-level label), so it cannot tell us whether each *kind* of failure from the
brief is detectable. Each scenario plants exactly one case, with ground truth
we control, in the exact line format the real parser reads.

Reuse: line formatting and the benign message pools come from
`scripts/make_synthetic.py` so the two generators cannot drift apart.

Labelling contract (parser is unchanged): the parser marks a row anomalous when
an instance UUID in its message is listed in `anomaly_labels.txt`. So every
planted line carries a UUID in its message, and that UUID goes in the label file.
Benign scenarios list one sentinel UUID that never appears in the log, because
an empty label file would make the parser mark every row "unknown".
"""

from __future__ import annotations

import importlib.util
import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

_ROOT = Path(__file__).resolve().parents[1]


def _load_synthetic():
    """Import scripts/make_synthetic.py (a script, not a package) by path."""
    spec = importlib.util.spec_from_file_location(
        "make_synthetic", _ROOT / "scripts" / "make_synthetic.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


ms = _load_synthetic()

START = datetime(2017, 5, 16, 9, 0, 0)
SENTINEL_UUID = "00000000-0000-4000-8000-000000000000"

API_C, COMP_C, SCHED_C = (
    "nova.osapi_compute.wsgi.server",
    "nova.compute.manager",
    "nova.scheduler.filter_scheduler",
)
BASE_RATES = {"nova-api": 18, "nova-compute": 14, "nova-scheduler": 8}  # lines / minute
UUID_COMPUTE = [
    t for t in ms.NORMAL_COMPUTE if "{uuid}" in t
]  # templates that can carry a label
BENIGN_WARNING = "Unknown base file: /var/lib/nova/instances/_base/a489c868f0c37da93b76227c91bb03908ac0e742"


@dataclass
class Scenario:
    name: str
    problem_case: str  # (a)..(e) from the problem statement
    description: str
    minutes: int
    build: Callable[["Sim"], None]
    seed: int = 11
    expect_flagged: bool = True  # False for the benign scenario
    # filled by build():
    meta: dict = field(default_factory=dict)


class Sim:
    """Accumulates lines for one scenario and remembers which are planted."""

    def __init__(self, sc: Scenario, seed: int) -> None:
        self.sc = sc
        self.rng = random.Random(seed)
        self.rows: list[tuple[datetime, str]] = []
        self.bad: set[str] = set()
        self.planted: list[dict] = []
        self.meta: dict = {}

    # -- time helpers -----------------------------------------------------
    def at(self, minute: int) -> datetime:
        return START + timedelta(minutes=minute)

    def jitter(self, minute: int) -> datetime:
        return self.at(minute) + timedelta(
            seconds=self.rng.uniform(0, 59), microseconds=self.rng.randint(0, 999999)
        )

    def count(self, mean: float) -> int:
        return max(0, round(self.rng.gauss(mean, mean**0.5)))

    # -- emitters ---------------------------------------------------------
    def emit(
        self,
        minute: int,
        service: str,
        level: str,
        component: str,
        content: str,
        *,
        planted: bool = False,
        uuid: str | None = None,
    ) -> None:
        if planted and (not uuid or uuid not in content):
            # a planted line the parser cannot label would silently become "normal"
            raise ValueError(
                f"planted line must carry its instance uuid so it can be labelled: {content!r}"
            )
        ts = self.jitter(minute)
        self.rows.append(
            (ts, ms.openstack_line(ts, service, level, component, content, self.rng))
        )
        if planted and uuid:
            self.bad.add(uuid)

    def api_line(
        self,
        minute: int,
        *,
        status: int = 200,
        latency: float | None = None,
        planted: bool = False,
    ) -> None:
        uuid = ms.uuid4ish(self.rng)
        lat = latency if latency is not None else max(0.02, self.rng.gauss(0.25, 0.05))
        verb, tail = self.rng.choice(
            [("GET", "servers/detail"), ("GET", "flavors/detail"), ("POST", "servers")]
        )
        # planted requests address one instance, so the parser can label them
        path = f"servers/{uuid}" if planted else tail
        self.emit(
            minute,
            "nova-api",
            "INFO" if status < 500 else "ERROR",
            API_C if status < 500 else "nova.api.openstack.wsgi",
            f'10.11.10.1 "{verb} /v2/{self.rng.choice(ms.TENANTS)}/{path} HTTP/1.1" '
            f"status: {status} len: {self.rng.randint(180, 1900)} time: {lat:.7f}",
            planted=planted,
            uuid=uuid,
        )

    def baseline(self, minute: int, multiplier: float = 1.0) -> None:
        """Healthy traffic, with a trickle of benign warnings so error/warn
        columns are not all-zero (an all-zero baseline makes any z-score absurd)."""
        for _ in range(self.count(BASE_RATES["nova-api"] * multiplier)):
            self.api_line(minute)
        for _ in range(self.count(BASE_RATES["nova-compute"] * multiplier)):
            if self.rng.random() < 0.04:
                self.emit(
                    minute,
                    "nova-compute",
                    "WARNING",
                    "nova.virt.libvirt.imagecache",
                    BENIGN_WARNING,
                )
            else:
                self.emit(
                    minute,
                    "nova-compute",
                    "INFO",
                    COMP_C,
                    ms.fmt(
                        self.rng.choice(ms.NORMAL_COMPUTE),
                        self.rng,
                        ms.uuid4ish(self.rng),
                    ),
                )
        for _ in range(self.count(BASE_RATES["nova-scheduler"] * multiplier)):
            self.emit(
                minute,
                "nova-scheduler",
                "INFO",
                SCHED_C,
                ms.fmt(
                    self.rng.choice(ms.NORMAL_SCHED), self.rng, ms.uuid4ish(self.rng)
                ),
            )

    def planted_line(
        self, minute: int, service: str, level: str, component: str, template: str
    ) -> None:
        uuid = ms.uuid4ish(self.rng)
        self.emit(
            minute,
            service,
            level,
            component,
            ms.fmt(template, self.rng, uuid),
            planted=True,
            uuid=uuid,
        )

    def note(self, what: str, service: str, from_min: int, to_min: int) -> None:
        self.planted.append(
            {
                "what": what,
                "service": service,
                "from": str(self.at(from_min)),
                "to": str(self.at(to_min)),
            }
        )


# ---------------------------------------------------------------------------
# the five cases
# ---------------------------------------------------------------------------


def _gradual(s: Sim) -> None:
    ramp_from, fail_at = 30, 60
    for m in range(s.sc.minutes):
        s.baseline(m)
        if ramp_from <= m < fail_at:
            for _ in range(1 + int(20 * (m - ramp_from) / (fail_at - ramp_from))):
                s.planted_line(
                    m,
                    "nova-compute",
                    "ERROR",
                    "nova.compute.resource_tracker",
                    "[instance: {uuid}] Instance failed to spawn: retrying in 5 seconds",
                )
        if m >= fail_at:
            for _ in range(s.rng.randint(15, 25)):
                s.planted_line(
                    m,
                    "nova-compute",
                    "ERROR",
                    "nova.compute.resource_tracker",
                    "[instance: {uuid}] Instance failed to spawn: retrying in 5 seconds",
                )
            for _ in range(s.rng.randint(3, 8)):
                s.planted_line(
                    m, "nova-compute", "CRITICAL", COMP_C, ms.FATAL_COMPUTE[0]
                )
    s.note(
        "compute error rate ramps from ~0 upward", "nova-compute", ramp_from, fail_at
    )
    s.note("hard failure: FATAL build aborts", "nova-compute", fail_at, s.sc.minutes)
    s.meta.update(
        failure_minute=fail_at,
        detect_from=ramp_from,
        detect_to=fail_at,
        services=["nova-compute"],
    )


def _saturation(s: Sim) -> None:
    ramp_from, novel_at, fail_at = 35, 50, 65
    for m in range(s.sc.minutes):
        ramp = (
            max(0.0, min(1.0, (m - ramp_from) / (fail_at - ramp_from)))
            if m >= ramp_from
            else 0.0
        )
        s.baseline(m)
        if m >= ramp_from and m < fail_at:
            # proxies only: more volume, more warnings, more retries, then novelty
            for _ in range(int(9 * ramp) + 1):
                s.planted_line(
                    m, "nova-compute", "INFO", COMP_C, s.rng.choice(UUID_COMPUTE)
                )
            for _ in range(int(10 * ramp) + 1):
                s.planted_line(
                    m,
                    "nova-compute",
                    "WARNING",
                    "nova.compute.resource_tracker",
                    "[instance: {uuid}] Claim unsuccessful: free ram 512MB < requested 2048MB",
                )
            for _ in range(int(8 * ramp) + 1):
                s.planted_line(
                    m,
                    "nova-compute",
                    "WARNING",
                    "nova.compute.manager",
                    "[instance: {uuid}] Retrying build after resource claim failure, attempt 2",
                )
        if novel_at <= m < fail_at:
            for _ in range(s.rng.randint(2, 4)):
                s.planted_line(
                    m,
                    "nova-compute",
                    "WARNING",
                    "nova.compute.resource_tracker",
                    "[instance: {uuid}] Memory pressure on compute-{node}: free_ram_mb=311 below reserved_host_memory_mb=512",
                )
        if m >= fail_at:
            for _ in range(s.rng.randint(12, 20)):
                s.planted_line(
                    m,
                    "nova-compute",
                    "ERROR",
                    "nova.virt.libvirt.driver",
                    ms.NEW_TEMPLATE_COMPUTE[0],
                )
            for _ in range(s.rng.randint(2, 5)):
                s.planted_line(
                    m, "nova-compute", "CRITICAL", COMP_C, ms.FATAL_COMPUTE[1]
                )
    s.note(
        "warnings, retries, volume and a novel template rise (no CPU/mem fields exist)",
        "nova-compute",
        ramp_from,
        fail_at,
    )
    s.note(
        "degradation: claim failures and FATAL", "nova-compute", fail_at, s.sc.minutes
    )
    s.meta.update(
        failure_minute=fail_at,
        detect_from=ramp_from,
        detect_to=fail_at,
        services=["nova-compute"],
    )


def _cascade(s: Sim) -> None:
    onset = {"nova-scheduler": 40, "nova-compute": 46, "nova-api": 52}
    for m in range(s.sc.minutes):
        s.baseline(m)
        if m >= onset["nova-scheduler"]:
            for _ in range(s.rng.randint(3, 6)):
                s.planted_line(
                    m,
                    "nova-scheduler",
                    "ERROR",
                    SCHED_C,
                    "[instance: {uuid}] Filter retry exhausted: NoValidHost, no host passed the RamFilter",
                )
        if m >= onset["nova-compute"]:
            for _ in range(s.rng.randint(6, 10)):
                s.planted_line(
                    m,
                    "nova-compute",
                    "ERROR",
                    "nova.compute.manager",
                    "[instance: {uuid}] Build aborted: scheduler returned no host, rescheduling failed",
                )
        if m >= onset["nova-api"]:
            for _ in range(s.rng.randint(8, 14)):
                s.api_line(m, status=500, latency=s.rng.uniform(5, 14), planted=True)
    for svc, m0 in onset.items():
        s.note("error onset (cascade)", svc, m0, s.sc.minutes)
    s.meta.update(
        failure_minute=onset["nova-scheduler"],
        detect_from=onset["nova-scheduler"],
        detect_to=onset["nova-api"] + 3,
        services=list(onset),
        root_cause_service="nova-scheduler",
        onset_order=sorted(onset, key=onset.get),
        onset_minutes={k: int(v) for k, v in onset.items()},
    )


def _latency(s: Sim) -> None:
    ramp_from, fail_at = 40, 60
    for m in range(s.sc.minutes):
        s.baseline(m)
        if ramp_from <= m < fail_at:
            frac = (m - ramp_from) / (fail_at - ramp_from)
            for _ in range(
                s.rng.randint(3, 6)
            ):  # slow requests, still HTTP 200, still INFO
                s.api_line(
                    m,
                    status=200,
                    latency=0.6 + 11.0 * frac**2 + s.rng.uniform(0, 0.3),
                    planted=True,
                )
        if m >= fail_at:
            for _ in range(s.rng.randint(10, 16)):
                s.api_line(m, status=500, latency=s.rng.uniform(10, 30), planted=True)
    s.note(
        "nova-api response time climbs; every line is INFO/200 - only `time:` shows it",
        "nova-api",
        ramp_from,
        fail_at,
    )
    s.note("outage: HTTP 500s", "nova-api", fail_at, s.sc.minutes)
    s.meta.update(
        failure_minute=fail_at,
        detect_from=ramp_from,
        detect_to=fail_at,
        services=["nova-api"],
        needs_latency_feature=True,
    )


def _benign(s: Sim) -> None:
    lo, hi = 30, 37
    for m in range(s.sc.minutes):
        s.baseline(m, multiplier=4.0 if lo <= m < hi else 1.0)
    s.note("traffic x4 with unchanged mix and error rate (benign)", "all", lo, hi)
    s.meta.update(
        failure_minute=None,
        detect_from=None,
        detect_to=None,
        services=list(BASE_RATES),
        benign_window=[str(s.at(lo)), str(s.at(hi))],
    )


SCENARIOS: dict[str, Scenario] = {
    sc.name: sc
    for sc in [
        Scenario(
            "gradual_errors",
            "(a)",
            "errors increase gradually before a failure",
            80,
            _gradual,
            seed=11,
        ),
        Scenario(
            "saturation",
            "(b)",
            "log-visible resource saturation proxies before degradation",
            80,
            _saturation,
            seed=12,
        ),
        Scenario(
            "cascade",
            "(c)",
            "multi-service errors, root cause in one service (scheduler>compute>api)",
            75,
            _cascade,
            seed=13,
        ),
        Scenario(
            "latency_spike",
            "(d)",
            "nova-api response-time spike before an outage",
            75,
            _latency,
            seed=14,
        ),
        Scenario(
            "benign_spike",
            "(e)",
            "benign traffic spike that must NOT be flagged",
            70,
            _benign,
            seed=15,
            expect_flagged=False,
        ),
    ]
}


def write_scenario(
    sc: Scenario, out_dir: str | Path, *, seed: int | None = None
) -> dict[str, str]:
    """Generate one scenario. Returns the paths written."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    seed = sc.seed if seed is None else seed
    sim = Sim(sc, seed)
    sc.build(sim)

    log_path = out / f"openstack_{sc.name}.log"
    labels_path = out / "anomaly_labels.txt"
    log_path.write_text(
        "\n".join(line for _, line in sorted(sim.rows)) + "\n", encoding="utf-8"
    )
    labels = sorted(sim.bad) or [SENTINEL_UUID]
    labels_path.write_text(
        "# ground truth: instance UUIDs of planted anomalous lines"
        + (
            ""
            if sim.bad
            else " (none planted; sentinel UUID keeps the parser from marking rows 'unknown')"
        )
        + "\n"
        + "\n".join(labels)
        + "\n",
        encoding="utf-8",
    )

    m = sim.meta

    def iso(minute: int | None) -> str | None:
        return None if minute is None else str(sim.at(minute))

    meta = {
        "name": sc.name,
        "problem_case": sc.problem_case,
        "description": sc.description,
        "seed": seed,
        "minutes": sc.minutes,
        "start": str(START),
        "window": "1min",
        "log": log_path.name,
        "labels": labels_path.name,
        "lines": len(sim.rows),
        "planted_anomalous_lines": len(sim.bad),
        "planted": sim.planted,
        "expect_flagged": sc.expect_flagged,
        "first_failure": iso(m.get("failure_minute")),
        "expected_detection_window": {
            "start": iso(m.get("detect_from")),
            "end": iso(m.get("detect_to")),
        },
        **{
            k: v
            for k, v in m.items()
            if k not in {"failure_minute", "detect_from", "detect_to"}
        },
    }
    meta_path = out / "scenario.json"
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"log": str(log_path), "labels": str(labels_path), "meta": str(meta_path)}
