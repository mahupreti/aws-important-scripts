"""CloudWatch utilization metrics for EBS volumes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

# Period must divide the lookback window cleanly. 1 hour gives ~336 datapoints
# over 14 days — enough to spot sustained pressure without hitting CW limits.
PERIOD_SECONDS = 3600


def _query(metric_name: str, volume_id: str, stat: str = "Average") -> dict:
    return {
        "Id": metric_name.lower().replace("/", "_"),
        "MetricStat": {
            "Metric": {
                "Namespace": "AWS/EBS",
                "MetricName": metric_name,
                "Dimensions": [{"Name": "VolumeId", "Value": volume_id}],
            },
            "Period": PERIOD_SECONDS,
            "Stat": stat,
        },
        "ReturnData": True,
    }


def fetch(session: boto3.Session, region: str, volumes: list[dict], days: int = 14) -> dict[str, dict]:
    """Return {volume_id: {metric_summary...}} for every volume in `volumes`.

    Summaries: avg/max read+write IOPS, avg/max throughput MBps, avg queue
    length, total idle hours, gp2 burst-balance min, gp3 throughput-pct max.
    """
    if not volumes:
        return {}

    cfg = Config(retries={"max_attempts": 5, "mode": "standard"})
    cw = session.client("cloudwatch", region_name=region, config=cfg)

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)

    out: dict[str, dict] = {}

    # GetMetricData accepts up to 500 queries per call. We issue ~7 metrics per
    # volume, so batch ~70 volumes per request to stay well under the limit.
    metrics_per_vol = [
        ("VolumeReadOps", "Sum"),
        ("VolumeWriteOps", "Sum"),
        ("VolumeReadBytes", "Sum"),
        ("VolumeWriteBytes", "Sum"),
        ("VolumeQueueLength", "Average"),
        ("VolumeIdleTime", "Sum"),
        ("BurstBalance", "Minimum"),
    ]

    BATCH = 60
    for i in range(0, len(volumes), BATCH):
        chunk = volumes[i : i + BATCH]
        queries = []
        for v in chunk:
            vid = v["VolumeId"]
            short = vid.replace("-", "_")
            for name, stat in metrics_per_vol:
                queries.append(
                    {
                        "Id": f"{name.lower()}_{short}",
                        "Label": f"{vid}|{name}",
                        "MetricStat": {
                            "Metric": {
                                "Namespace": "AWS/EBS",
                                "MetricName": name,
                                "Dimensions": [{"Name": "VolumeId", "Value": vid}],
                            },
                            "Period": PERIOD_SECONDS,
                            "Stat": stat,
                        },
                        "ReturnData": True,
                    }
                )

        try:
            paginator = cw.get_paginator("get_metric_data")
            results: dict[str, list[float]] = {}
            for page in paginator.paginate(
                MetricDataQueries=queries,
                StartTime=start,
                EndTime=end,
                ScanBy="TimestampAscending",
            ):
                for r in page["MetricDataResults"]:
                    results.setdefault(r["Label"], []).extend(r["Values"])
        except ClientError as exc:
            print(f"  ! CW {region}: {exc}")
            continue

        for v in chunk:
            vid = v["VolumeId"]
            summary = _summarize(results, vid, days)
            out[vid] = summary

    return out


def _summarize(results: dict[str, list[float]], vid: str, days: int) -> dict:
    def vals(metric: str) -> list[float]:
        return results.get(f"{vid}|{metric}", [])

    read_ops = vals("VolumeReadOps")
    write_ops = vals("VolumeWriteOps")
    read_bytes = vals("VolumeReadBytes")
    write_bytes = vals("VolumeWriteBytes")
    queue = vals("VolumeQueueLength")
    idle = vals("VolumeIdleTime")
    burst = vals("BurstBalance")

    # Per-second rates: each datapoint is a Sum over PERIOD_SECONDS.
    def per_sec(sums: list[float]) -> list[float]:
        return [s / PERIOD_SECONDS for s in sums]

    iops_per_dp = [
        (r + w) / PERIOD_SECONDS
        for r, w in zip(read_ops or [0] * len(write_ops), write_ops or [0] * len(read_ops))
    ]
    mbps_per_dp = [
        (rb + wb) / PERIOD_SECONDS / 1_048_576
        for rb, wb in zip(
            read_bytes or [0] * len(write_bytes), write_bytes or [0] * len(read_bytes)
        )
    ]

    total_idle_seconds = sum(idle) if idle else 0.0
    window_seconds = days * 86400
    idle_pct = (total_idle_seconds / window_seconds * 100) if window_seconds else 0.0

    return {
        "datapoints": len(iops_per_dp),
        "iops_avg": _avg(iops_per_dp),
        "iops_max": max(iops_per_dp) if iops_per_dp else 0.0,
        "throughput_mbps_avg": _avg(mbps_per_dp),
        "throughput_mbps_max": max(mbps_per_dp) if mbps_per_dp else 0.0,
        "queue_length_avg": _avg(queue),
        "queue_length_max": max(queue) if queue else 0.0,
        "idle_pct": idle_pct,
        "burst_balance_min": min(burst) if burst else None,
    }


def _avg(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0
