"""Findings for EBS snapshots: orphans, AMI usage, sharing, archive candidates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import pricing


VERY_OLD_DAYS = 365
ARCHIVE_AGE_DAYS = 90
ARCHIVE_MIN_SIZE_GIB = 50


@dataclass
class Finding:
    severity: str          # "high" | "medium" | "low" | "info"
    category: str          # "overspend" | "security" | "info"
    code: str
    message: str
    monthly_savings: float = 0.0


def age_days(start_time) -> int:
    if not start_time:
        return 0
    now = datetime.now(timezone.utc)
    if start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=timezone.utc)
    return (now - start_time).days


def analyze(
    snapshot: dict,
    ami_ids: list[str],
    source_exists: bool,
    sharing: dict | None,
    est_cost: float,
) -> list[Finding]:
    findings: list[Finding] = []
    region = snapshot["Region"]
    size = snapshot.get("VolumeSize") or 0
    tier = snapshot.get("StorageTier") or "standard"
    days = age_days(snapshot.get("StartTime"))

    if sharing:
        if sharing.get("public"):
            findings.append(
                Finding(
                    severity="high",
                    category="security",
                    code="SHARED_PUBLIC",
                    message=(
                        "Snapshot is PUBLIC — anyone with an AWS account can "
                        "create a volume from it. Review immediately."
                    ),
                )
            )
        elif sharing.get("accounts"):
            accts = sharing["accounts"]
            preview = ", ".join(accts[:5]) + ("..." if len(accts) > 5 else "")
            findings.append(
                Finding(
                    severity="low",
                    category="info",
                    code="SHARED_EXTERNAL",
                    message=f"Shared with {len(accts)} external account(s): {preview}",
                )
            )

    if ami_ids:
        preview = ", ".join(ami_ids[:3]) + ("..." if len(ami_ids) > 3 else "")
        findings.append(
            Finding(
                severity="info",
                category="info",
                code="IN_USE_BY_AMI",
                message=f"Referenced by {len(ami_ids)} AMI(s): {preview}. Cannot delete until AMI is deregistered.",
            )
        )

    if not ami_ids and not source_exists:
        findings.append(
            Finding(
                severity="high",
                category="overspend",
                code="ORPHANED",
                message=(
                    f"Source volume gone, no AMI reference, {days}d old. "
                    f"Safe to delete (saves ~${est_cost:.2f}/mo)."
                ),
                monthly_savings=est_cost,
            )
        )

    if days >= VERY_OLD_DAYS:
        findings.append(
            Finding(
                severity="medium" if not ami_ids else "low",
                category="info",
                code="VERY_OLD",
                message=f"Snapshot is {days} days old. Review retention policy.",
            )
        )

    if (
        tier == "standard"
        and days >= ARCHIVE_AGE_DAYS
        and size >= ARCHIVE_MIN_SIZE_GIB
        and not ami_ids
    ):
        savings = pricing.snapshot_archive_savings(snapshot, region)
        if savings > 0.10:
            findings.append(
                Finding(
                    severity="low",
                    category="overspend",
                    code="ARCHIVE_CANDIDATE",
                    message=(
                        f"Standard tier, {days}d old, {size} GiB, no AMI ref. "
                        f"Archiving could save ~${savings:.2f}/mo "
                        "(assumes ~30% incremental; verify before moving)."
                    ),
                    monthly_savings=savings,
                )
            )

    return findings
