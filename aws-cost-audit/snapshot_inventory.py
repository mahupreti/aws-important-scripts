"""EBS snapshot inventory + usage detection (AMIs, sharing, source volume)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError


def _client(session: boto3.Session, region: str):
    cfg = Config(retries={"max_attempts": 5, "mode": "standard"})
    return session.client("ec2", region_name=region, config=cfg)


def list_snapshots(session: boto3.Session, region: str) -> list[dict]:
    """Return all snapshots OWNED by the calling account in `region`."""
    ec2 = _client(session, region)
    paginator = ec2.get_paginator("describe_snapshots")
    snapshots: list[dict] = []
    try:
        for page in paginator.paginate(OwnerIds=["self"]):
            for s in page["Snapshots"]:
                s["Region"] = region
                snapshots.append(s)
    except (ClientError, EndpointConnectionError) as exc:
        print(f"  ! {region}: {exc}")
    return snapshots


def build_ami_snapshot_map(session: boto3.Session, region: str) -> dict[str, list[str]]:
    """Map each snapshot ID to the AMI(s) we own that reference it.

    Includes deprecated/disabled AMIs, since those still pin the snapshot and
    block its deletion until the AMI is deregistered.
    """
    ec2 = _client(session, region)
    mapping: dict[str, list[str]] = {}
    kwargs = {"Owners": ["self"], "IncludeDeprecated": True, "IncludeDisabled": True}
    try:
        try:
            resp = ec2.describe_images(**kwargs)
        except ClientError:
            # Older API surface in some regions/partitions.
            resp = ec2.describe_images(Owners=["self"])
        for image in resp.get("Images", []):
            ami_id = image["ImageId"]
            for bdm in image.get("BlockDeviceMappings", []):
                snap_id = (bdm.get("Ebs") or {}).get("SnapshotId")
                if snap_id:
                    mapping.setdefault(snap_id, []).append(ami_id)
    except ClientError as exc:
        print(f"  ! AMIs in {region}: {exc}")
    return mapping


def list_existing_volume_ids(session: boto3.Session, region: str) -> set[str]:
    """Volume IDs currently present in `region`. Used to detect orphan snapshots."""
    ec2 = _client(session, region)
    ids: set[str] = set()
    try:
        paginator = ec2.get_paginator("describe_volumes")
        for page in paginator.paginate():
            for v in page["Volumes"]:
                ids.add(v["VolumeId"])
    except ClientError as exc:
        print(f"  ! volumes in {region}: {exc}")
    return ids


def get_sharing_info(
    session: boto3.Session,
    region: str,
    snapshot_ids: list[str],
    max_workers: int = 16,
) -> dict[str, dict]:
    """Concurrently fetch createVolumePermission for each snapshot.

    Returns `{snapshot_id: {"public": bool, "accounts": [str, ...]}}`.
    Issues one DescribeSnapshotAttribute call per snapshot, so use sparingly.
    """
    ec2 = _client(session, region)
    results: dict[str, dict] = {}

    def fetch(sid: str) -> tuple[str, dict]:
        try:
            attr = ec2.describe_snapshot_attribute(
                SnapshotId=sid, Attribute="createVolumePermission"
            )
            perms = attr.get("CreateVolumePermissions") or []
            public = any(p.get("Group") == "all" for p in perms)
            accounts = [p["UserId"] for p in perms if "UserId" in p]
            return sid, {"public": public, "accounts": accounts}
        except ClientError as exc:
            return sid, {"error": str(exc)}

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = [ex.submit(fetch, sid) for sid in snapshot_ids]
        for fut in as_completed(futures):
            sid, info = fut.result()
            results[sid] = info
    return results


def tag(snapshot: dict, key: str) -> str | None:
    for t in snapshot.get("Tags") or []:
        if t["Key"] == key:
            return t["Value"]
    return None
