#!/usr/bin/env python3
"""Generate synthetic logs in the real OpenStack / BGL formats.

Why this exists: the BGL download is 709 MB. Nobody should sit idle waiting for
it. This writes a small file in the exact raw format, containing a planted
failure scenario, so the detector, dashboard and evaluation lanes can all work
from minute one and swap in the real data later with no code change.

Planted scenario (OpenStack):
    t+0            normal traffic across nova-api / nova-compute / nova-scheduler
    t+40min        nova-compute error rate begins climbing (slow drift)
    t+50min        new error template appears (resource claim failures)
    t+55min        nova-api latency errors cascade from the compute failure
    t+60min        hard failure: instance build failures, FATAL lines

Usage:
    python scripts/make_synthetic.py --out data/raw/synthetic --minutes 90
"""
from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta
from pathlib import Path

NORMAL_API = [
    '10.11.10.1 "GET /v2/{tenant}/servers/detail HTTP/1.1" status: 200 len: 1893 time: 0.247',
    '10.11.10.1 "POST /v2/{tenant}/servers HTTP/1.1" status: 202 len: 780 time: 0.431',
    '10.11.10.1 "GET /v2/{tenant}/flavors/detail HTTP/1.1" status: 200 len: 1215 time: 0.112',
]
NORMAL_COMPUTE = [
    "[instance: {uuid}] VM Started (Lifecycle Event)",
    "[instance: {uuid}] VM Resumed (Lifecycle Event)",
    "[instance: {uuid}] Took 2.11 seconds to spawn the instance on the hypervisor.",
    "Final resource view: name=compute-{node} phys_ram=64409MB used_ram=2560MB",
]
NORMAL_SCHED = [
    "Attempting to build 1 instance(s) uuids=[{uuid}]",
    "Filtered [host 'compute-{node}' free_ram_mb=61849]",
]

DRIFT_COMPUTE = [
    "[instance: {uuid}] Instance failed to spawn: retrying in 5 seconds",
    "[instance: {uuid}] Claim unsuccessful: free ram 512MB < requested 2048MB",
]
NEW_TEMPLATE_COMPUTE = [
    "[instance: {uuid}] ResourceClaimFailed: unable to reserve pci device slot 0x3f",
]
CASCADE_API = [
    '10.11.10.1 "POST /v2/{tenant}/servers HTTP/1.1" status: 500 len: 203 time: 12.884',
    "Unexpected exception in API method: ComputeServiceUnavailable",
]
FATAL_COMPUTE = [
    "[instance: {uuid}] Build of instance aborted: Host is unavailable",
    "[instance: {uuid}] nova.exception.NoValidHost: No valid host was found",
]

TENANTS = ["54fadb412c4e40cdbaed9335e4c35a9e", "113d3a99c3da401fbd62cc2caa5b96d2"]


def uuid4ish(rng: random.Random) -> str:
    h = "%032x" % rng.getrandbits(128)
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def fmt(template: str, rng: random.Random, uuid: str) -> str:
    return template.format(
        uuid=uuid, tenant=rng.choice(TENANTS), node=rng.randint(1, 8)
    )


def openstack_line(ts: datetime, service: str, level: str, component: str, content: str,
                   rng: random.Random) -> str:
    logfile = f"{service}.log.1.2017-05-16_13:53:08"
    stamp = ts.strftime("%Y-%m-%d %H:%M:%S.") + f"{ts.microsecond // 1000:03d}"
    req = f"req-{uuid4ish(rng)}"
    addr = f"{req} {rng.choice(TENANTS)} {rng.choice(TENANTS)} - - -"
    return f"{logfile} {stamp} {rng.randint(20000, 29999)} {level} {component} [{addr}] {content}"


def generate_openstack(out_dir: Path, minutes: int, seed: int) -> tuple[Path, Path]:
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "openstack_synthetic.log"
    labels_path = out_dir / "anomaly_labels.txt"

    start = datetime(2026, 12, 7, 9, 0, 0)
    drift_start, novel_start, cascade_start, fatal_start = 40, 50, 55, 60
    lines: list[str] = []
    bad_uuids: set[str] = set()

    for minute in range(minutes):
        now = start + timedelta(minutes=minute)
        # normal baseline traffic, with a benign mid-run traffic spike that the
        # spike classifier must NOT report (volume up, error mix unchanged)
        rate = 40
        if 20 <= minute < 24:
            rate = 160  # benign burst
        for _ in range(rate):
            ts = now + timedelta(seconds=rng.uniform(0, 59), microseconds=rng.randint(0, 999999))
            uuid = uuid4ish(rng)
            roll = rng.random()
            if roll < 0.45:
                lines.append(openstack_line(ts, "nova-api", "INFO",
                                            "nova.osapi_compute.wsgi.server",
                                            fmt(rng.choice(NORMAL_API), rng, uuid), rng))
            elif roll < 0.8:
                lines.append(openstack_line(ts, "nova-compute", "INFO",
                                            "nova.compute.manager",
                                            fmt(rng.choice(NORMAL_COMPUTE), rng, uuid), rng))
            else:
                lines.append(openstack_line(ts, "nova-scheduler", "INFO",
                                            "nova.scheduler.filter_scheduler",
                                            fmt(rng.choice(NORMAL_SCHED), rng, uuid), rng))

        # slow drift: compute errors ramp up
        if minute >= drift_start:
            ramp = min(1.0, (minute - drift_start) / 20.0)
            for _ in range(int(30 * ramp)):
                ts = now + timedelta(seconds=rng.uniform(0, 59))
                uuid = uuid4ish(rng)
                bad_uuids.add(uuid)
                lines.append(openstack_line(ts, "nova-compute", "ERROR",
                                            "nova.compute.resource_tracker",
                                            fmt(rng.choice(DRIFT_COMPUTE), rng, uuid), rng))

        # a template that never appeared during the healthy period
        if minute >= novel_start:
            for _ in range(rng.randint(2, 6)):
                ts = now + timedelta(seconds=rng.uniform(0, 59))
                uuid = uuid4ish(rng)
                bad_uuids.add(uuid)
                lines.append(openstack_line(ts, "nova-compute", "ERROR",
                                            "nova.virt.libvirt.driver",
                                            fmt(rng.choice(NEW_TEMPLATE_COMPUTE), rng, uuid), rng))

        # cascade into the API tier - root cause is still compute
        if minute >= cascade_start:
            for _ in range(rng.randint(5, 20)):
                ts = now + timedelta(seconds=rng.uniform(0, 59))
                uuid = uuid4ish(rng)
                bad_uuids.add(uuid)
                lines.append(openstack_line(ts, "nova-api", "ERROR",
                                            "nova.api.openstack.wsgi",
                                            fmt(rng.choice(CASCADE_API), rng, uuid), rng))

        # hard failure
        if minute >= fatal_start:
            for _ in range(rng.randint(3, 10)):
                ts = now + timedelta(seconds=rng.uniform(0, 59))
                uuid = uuid4ish(rng)
                bad_uuids.add(uuid)
                lines.append(openstack_line(ts, "nova-compute", "CRITICAL",
                                            "nova.compute.manager",
                                            fmt(rng.choice(FATAL_COMPUTE), rng, uuid), rng))

    log_path.write_text("\n".join(lines) + "\n")
    labels_path.write_text("\n".join(sorted(bad_uuids)) + "\n")
    return log_path, labels_path


def generate_bgl(out_dir: Path, minutes: int, seed: int) -> Path:
    """BGL-format file: '-' label for normal, alert category for anomalies."""
    rng = random.Random(seed + 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "bgl_synthetic.log"
    start = datetime(2026, 12, 7, 9, 0, 0)
    lines: list[str] = []

    normal = [
        ("KERNEL", "INFO", "instruction cache parity error corrected"),
        ("APP", "INFO", "ciod: Executing program /home/user/app.rts"),
        ("KERNEL", "INFO", "generating core.{n}"),
    ]
    alerts = [
        ("KERNDTLB", "KERNEL", "FATAL", "data TLB error interrupt"),
        ("APPREAD", "APP", "FATAL", "ciod: failed to read message prefix on control stream"),
        ("KERNSTOR", "KERNEL", "FATAL", "rts panic! - stopping execution"),
    ]

    for minute in range(minutes):
        now = start + timedelta(minutes=minute)
        for _ in range(30):
            ts = now + timedelta(seconds=rng.uniform(0, 59), microseconds=rng.randint(0, 999999))
            comp, level, msg = rng.choice(normal)
            node = f"R{rng.randint(0,7):02d}-M{rng.randint(0,1)}-N{rng.randint(0,9)}-C:J{rng.randint(1,18):02d}-U{rng.randint(1,11):02d}"
            stamp = ts.strftime("%Y-%m-%d-%H.%M.%S.%f")
            lines.append(
                f"- {int(ts.timestamp())} {ts.strftime('%Y.%m.%d')} {node} {stamp} {node} "
                f"RAS {comp} {level} {msg.format(n=rng.randint(1,9999))}"
            )
        if minute >= 45:
            for _ in range(int(min(1.0, (minute - 45) / 15.0) * 25)):
                ts = now + timedelta(seconds=rng.uniform(0, 59), microseconds=rng.randint(0, 999999))
                cat, comp, level, msg = rng.choice(alerts)
                node = f"R0{rng.randint(0,1)}-M0-N{rng.randint(0,3)}-C:J0{rng.randint(1,9)}-U0{rng.randint(1,9)}"
                stamp = ts.strftime("%Y-%m-%d-%H.%M.%S.%f")
                lines.append(
                    f"{cat} {int(ts.timestamp())} {ts.strftime('%Y.%m.%d')} {node} {stamp} {node} "
                    f"RAS {comp} {level} {msg}"
                )

    path.write_text("\n".join(lines) + "\n")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/raw/synthetic")
    ap.add_argument("--minutes", type=int, default=90)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    out = Path(args.out)
    log_path, labels_path = generate_openstack(out, args.minutes, args.seed)
    bgl_path = generate_bgl(out, args.minutes, args.seed)

    print(f"OpenStack-format log : {log_path}  ({log_path.stat().st_size // 1024} KB)")
    print(f"anomaly labels       : {labels_path}")
    print(f"BGL-format log       : {bgl_path}  ({bgl_path.stat().st_size // 1024} KB)")
    print()
    print("Run the pipeline on it:")
    print(f"  python scripts/run_pipeline.py --dataset openstack \\")
    print(f"      --logs {log_path} --labels {labels_path} \\")
    print(f"      --out data/processed/synthetic --window 1min -v")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
