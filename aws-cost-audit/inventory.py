"""EBS volume inventory across AWS regions."""

from __future__ import annotations

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError


def list_regions(session: boto3.Session) -> list[str]:
    ec2 = session.client("ec2", region_name="us-east-1")
    resp = ec2.describe_regions(AllRegions=False)
    return sorted(r["RegionName"] for r in resp["Regions"])


def list_volumes(session: boto3.Session, region: str) -> list[dict]:
    """Return all EBS volumes in `region`, each enriched with `Region`."""
    cfg = Config(retries={"max_attempts": 5, "mode": "standard"})
    ec2 = session.client("ec2", region_name=region, config=cfg)
    paginator = ec2.get_paginator("describe_volumes")
    volumes: list[dict] = []
    try:
        for page in paginator.paginate():
            for v in page["Volumes"]:
                v["Region"] = region
                volumes.append(v)
    except (ClientError, EndpointConnectionError) as exc:
        print(f"  ! {region}: {exc}")
    return volumes


def attached_instance(volume: dict) -> str | None:
    atts = volume.get("Attachments") or []
    return atts[0]["InstanceId"] if atts else None


def tag(volume: dict, key: str) -> str | None:
    for t in volume.get("Tags") or []:
        if t["Key"] == key:
            return t["Value"]
    return None
