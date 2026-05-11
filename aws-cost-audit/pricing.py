"""EBS on-demand pricing (USD / month-equivalent).

Prices reflect AWS public list prices for the most common regions. Verify against
your actual bill — RIs, Savings Plans, EDP discounts, and outpost/local-zone
volumes are not modelled here. Update the PRICING table when AWS changes rates
or when you need a region not listed; the FALLBACK_REGION price is used for any
region that is missing.
"""

FALLBACK_REGION = "us-east-1"

# Per-GB-month for storage; per-IOPS-month and per-MBps-month for provisioned
# performance dimensions (gp3 above baseline, io1/io2 always).
PRICING = {
    "us-east-1": {
        "gp3": {"gb": 0.08, "iops_free": 3000, "iops": 0.005, "tp_free_mbps": 125, "tp": 0.04},
        "gp2": {"gb": 0.10},
        "io1": {"gb": 0.125, "iops": 0.065},
        "io2": {"gb": 0.125, "iops_tiers": [(32000, 0.065), (64000, 0.046), (float("inf"), 0.032)]},
        "st1": {"gb": 0.045},
        "sc1": {"gb": 0.015},
        "standard": {"gb": 0.05},
        "snapshot_gb": 0.05,
        "snapshot_archive_gb": 0.0125,
    },
    "us-east-2": {
        "gp3": {"gb": 0.08, "iops_free": 3000, "iops": 0.005, "tp_free_mbps": 125, "tp": 0.04},
        "gp2": {"gb": 0.10},
        "io1": {"gb": 0.125, "iops": 0.065},
        "io2": {"gb": 0.125, "iops_tiers": [(32000, 0.065), (64000, 0.046), (float("inf"), 0.032)]},
        "st1": {"gb": 0.045},
        "sc1": {"gb": 0.015},
        "standard": {"gb": 0.05},
        "snapshot_gb": 0.05,
        "snapshot_archive_gb": 0.0125,
    },
    "us-west-1": {
        "gp3": {"gb": 0.088, "iops_free": 3000, "iops": 0.0055, "tp_free_mbps": 125, "tp": 0.044},
        "gp2": {"gb": 0.11},
        "io1": {"gb": 0.138, "iops": 0.072},
        "io2": {"gb": 0.138, "iops_tiers": [(32000, 0.072), (64000, 0.0506), (float("inf"), 0.0352)]},
        "st1": {"gb": 0.0495},
        "sc1": {"gb": 0.0165},
        "standard": {"gb": 0.055},
        "snapshot_gb": 0.055,
        "snapshot_archive_gb": 0.01375,
    },
    "us-west-2": {
        "gp3": {"gb": 0.08, "iops_free": 3000, "iops": 0.005, "tp_free_mbps": 125, "tp": 0.04},
        "gp2": {"gb": 0.10},
        "io1": {"gb": 0.125, "iops": 0.065},
        "io2": {"gb": 0.125, "iops_tiers": [(32000, 0.065), (64000, 0.046), (float("inf"), 0.032)]},
        "st1": {"gb": 0.045},
        "sc1": {"gb": 0.015},
        "standard": {"gb": 0.05},
        "snapshot_gb": 0.05,
        "snapshot_archive_gb": 0.0125,
    },
    "eu-west-1": {
        "gp3": {"gb": 0.088, "iops_free": 3000, "iops": 0.0055, "tp_free_mbps": 125, "tp": 0.044},
        "gp2": {"gb": 0.11},
        "io1": {"gb": 0.138, "iops": 0.072},
        "io2": {"gb": 0.138, "iops_tiers": [(32000, 0.072), (64000, 0.0506), (float("inf"), 0.0352)]},
        "st1": {"gb": 0.05},
        "sc1": {"gb": 0.0168},
        "standard": {"gb": 0.055},
        "snapshot_gb": 0.05,
        "snapshot_archive_gb": 0.0138,
    },
    "ap-south-1": {
        "gp3": {"gb": 0.0912, "iops_free": 3000, "iops": 0.0057, "tp_free_mbps": 125, "tp": 0.0456},
        "gp2": {"gb": 0.114},
        "io1": {"gb": 0.1425, "iops": 0.0741},
        "io2": {"gb": 0.1425, "iops_tiers": [(32000, 0.0741), (64000, 0.05187), (float("inf"), 0.03648)]},
        "st1": {"gb": 0.051},
        "sc1": {"gb": 0.0174},
        "standard": {"gb": 0.08},
        "snapshot_gb": 0.05,
        "snapshot_archive_gb": 0.0125,
    },
    "ap-southeast-1": {
        "gp3": {"gb": 0.096, "iops_free": 3000, "iops": 0.006, "tp_free_mbps": 125, "tp": 0.048},
        "gp2": {"gb": 0.12},
        "io1": {"gb": 0.138, "iops": 0.072},
        "io2": {"gb": 0.138, "iops_tiers": [(32000, 0.072), (64000, 0.0506), (float("inf"), 0.0352)]},
        "st1": {"gb": 0.054},
        "sc1": {"gb": 0.018},
        "standard": {"gb": 0.08},
        "snapshot_gb": 0.05,
        "snapshot_archive_gb": 0.015,
    },
}


def _region(region: str) -> dict:
    return PRICING.get(region) or PRICING[FALLBACK_REGION]


def monthly_cost(volume: dict, region: str) -> float:
    """Estimate monthly USD cost for one EBS volume.

    `volume` is the dict returned by EC2 DescribeVolumes (boto3 lowercase keys).
    """
    pricing = _region(region)
    vtype = volume["VolumeType"]
    size_gb = volume["Size"]
    iops = volume.get("Iops") or 0
    throughput = volume.get("Throughput") or 0  # MBps, gp3 only

    p = pricing.get(vtype)
    if not p:
        return 0.0

    cost = size_gb * p["gb"]

    if vtype == "gp3":
        billable_iops = max(0, iops - p["iops_free"])
        billable_tp = max(0, throughput - p["tp_free_mbps"])
        cost += billable_iops * p["iops"]
        cost += billable_tp * p["tp"]
    elif vtype == "io1":
        cost += iops * p["iops"]
    elif vtype == "io2":
        remaining = iops
        prev = 0
        for ceiling, rate in p["iops_tiers"]:
            tier_iops = max(0, min(iops, ceiling) - prev)
            cost += tier_iops * rate
            prev = ceiling
            if iops <= ceiling:
                break
        _ = remaining

    return round(cost, 4)


def snapshot_monthly_cost(snapshot: dict, region: str, incremental_factor: float = 0.3) -> float:
    """Estimated monthly USD cost for one EBS snapshot.

    Snapshots are billed on changed-block size, not VolumeSize. Without paying
    for `list-snapshot-blocks` calls per snapshot we cannot know the true billed
    size, so we estimate as `VolumeSize × incremental_factor × $/GB-month`.
    Archive-tier snapshots are billed on the FULL snapshot size with no
    incremental discount, so the factor is ignored for them.
    """
    p = _region(region)
    size = snapshot.get("VolumeSize") or 0
    tier = snapshot.get("StorageTier") or "standard"
    if tier == "archive":
        return round(size * p.get("snapshot_archive_gb", 0.0125), 4)
    return round(size * incremental_factor * p["snapshot_gb"], 4)


def snapshot_max_cost(snapshot: dict, region: str) -> float:
    """Upper bound: cost if every block of the source volume were stored."""
    p = _region(region)
    size = snapshot.get("VolumeSize") or 0
    tier = snapshot.get("StorageTier") or "standard"
    rate = p.get("snapshot_archive_gb", 0.0125) if tier == "archive" else p["snapshot_gb"]
    return round(size * rate, 4)


def snapshot_archive_savings(snapshot: dict, region: str, incremental_factor: float = 0.3) -> float:
    """Estimated saving from moving a standard-tier snapshot to archive.

    Archive bills the full volume size, so the saving disappears for snapshots
    that are nearly fully-allocated. Returns 0 if archive is not cheaper.
    """
    p = _region(region)
    size = snapshot.get("VolumeSize") or 0
    tier = snapshot.get("StorageTier") or "standard"
    if tier != "standard":
        return 0.0
    standard = size * incremental_factor * p["snapshot_gb"]
    archive = size * p.get("snapshot_archive_gb", 0.0125)
    return round(max(0.0, standard - archive), 4)


def gp2_to_gp3_cost(volume: dict, region: str) -> float:
    """What this gp2 volume would cost as gp3 with matching baseline performance."""
    pricing = _region(region)
    p = pricing["gp3"]
    size_gb = volume["Size"]
    # gp3 default baseline (3000 IOPS / 125 MBps) covers any gp2 ≤ 1 TiB without
    # extra charge, and most workloads don't actually need gp2's size-linked
    # burst. Model the conservative case (no provisioned extras).
    return round(size_gb * p["gb"], 4)
