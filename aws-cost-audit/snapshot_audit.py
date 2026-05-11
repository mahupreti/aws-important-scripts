#!/usr/bin/env python3
"""EBS snapshot cost & usage audit.

Examples:
    python snapshot_audit.py --profile readonly
    python snapshot_audit.py --profile readonly --regions us-east-1 us-east-2 us-west-1 us-west-2
    python snapshot_audit.py --profile readonly --check-sharing --csv snap_report.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict

import boto3

import inventory  # for list_regions only
import pricing
import snapshot_inventory
import snapshot_recommendations as recs


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--profile", help="AWS profile name (default: env / default profile)")
    p.add_argument("--regions", nargs="*", help="Regions to scan (default: all enabled)")
    p.add_argument("--csv", help="Write per-snapshot report to this CSV path")
    p.add_argument("--json", dest="json_path", help="Write full report JSON to this path")
    p.add_argument("--only-findings", action="store_true", help="Print only snapshots with findings")
    p.add_argument(
        "--check-sharing",
        action="store_true",
        help="Detect public/shared snapshots (one extra API call per snapshot)",
    )
    p.add_argument(
        "--incremental-factor",
        type=float,
        default=0.3,
        help="Estimated changed-block fraction for standard-tier cost (default 0.3)",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    session = boto3.Session(profile_name=args.profile) if args.profile else boto3.Session()

    try:
        regions = args.regions or inventory.list_regions(session)
    except Exception as exc:
        print(f"Failed to list regions: {exc}", file=sys.stderr)
        return 2

    print(f"Scanning {len(regions)} region(s): {', '.join(regions)}")

    rows: list[dict] = []
    totals: dict[str, float] = defaultdict(float)
    finding_counts: dict[str, int] = defaultdict(int)

    for region in regions:
        print(f"\n[{region}] fetching snapshots...")
        snaps = snapshot_inventory.list_snapshots(session, region)
        print(f"  {len(snaps)} snapshot(s)")
        if not snaps:
            continue

        print("  building AMI -> snapshot map...")
        ami_map = snapshot_inventory.build_ami_snapshot_map(session, region)

        print("  collecting existing volume IDs...")
        existing_vols = snapshot_inventory.list_existing_volume_ids(session, region)

        sharing: dict[str, dict] = {}
        if args.check_sharing:
            print(f"  checking sharing for {len(snaps)} snapshot(s)...")
            sharing = snapshot_inventory.get_sharing_info(
                session, region, [s["SnapshotId"] for s in snaps]
            )

        for s in snaps:
            sid = s["SnapshotId"]
            est_cost = pricing.snapshot_monthly_cost(s, region, args.incremental_factor)
            max_cost = pricing.snapshot_max_cost(s, region)
            ami_ids = ami_map.get(sid, [])
            source_id = s.get("VolumeId") or ""
            source_exists = bool(source_id) and source_id in existing_vols
            sh = sharing.get(sid) or {}

            findings = recs.analyze(s, ami_ids, source_exists, sh, est_cost)

            savings = sum(f.monthly_savings for f in findings)
            totals["est_cost"] += est_cost
            totals["max_cost"] += max_cost
            totals["savings"] += savings
            for f in findings:
                finding_counts[f.code] += 1

            rows.append(
                {
                    "region": region,
                    "snapshot_id": sid,
                    "source_volume_id": source_id,
                    "source_volume_exists": source_exists,
                    "volume_size_gib": s.get("VolumeSize") or 0,
                    "storage_tier": s.get("StorageTier") or "standard",
                    "state": s.get("State"),
                    "encrypted": s.get("Encrypted"),
                    "start_time": s["StartTime"].isoformat() if s.get("StartTime") else "",
                    "age_days": recs.age_days(s.get("StartTime")),
                    "description": (s.get("Description") or "")[:140],
                    "name_tag": snapshot_inventory.tag(s, "Name") or "",
                    "ami_count": len(ami_ids),
                    "ami_ids": "|".join(ami_ids),
                    "is_public": sh.get("public"),
                    "shared_account_count": len(sh.get("accounts", [])) if sh else None,
                    "shared_with_accounts": "|".join(sh.get("accounts", [])) if sh else "",
                    "estimated_monthly_cost_usd": est_cost,
                    "max_monthly_cost_usd": max_cost,
                    "potential_monthly_savings_usd": round(savings, 2),
                    "findings": [
                        {
                            "severity": f.severity,
                            "category": f.category,
                            "code": f.code,
                            "message": f.message,
                            "monthly_savings": round(f.monthly_savings, 2),
                        }
                        for f in findings
                    ],
                }
            )

    print_summary(rows, totals, finding_counts, only_findings=args.only_findings)

    if args.csv:
        write_csv(rows, args.csv)
        print(f"\nCSV written: {args.csv}")
    if args.json_path:
        with open(args.json_path, "w") as fh:
            json.dump(rows, fh, indent=2, default=str)
        print(f"JSON written: {args.json_path}")

    return 0


def print_summary(rows, totals, finding_counts, only_findings: bool):
    print("\n" + "=" * 84)
    print(
        f"SNAPSHOTS: {len(rows)}   "
        f"EST MONTHLY: ${totals['est_cost']:.2f}   "
        f"MAX MONTHLY: ${totals['max_cost']:.2f}   "
        f"SAVINGS: ${totals['savings']:.2f}"
    )
    print("=" * 84)

    if finding_counts:
        print("\nFindings by type:")
        for code, n in sorted(finding_counts.items(), key=lambda kv: -kv[1]):
            print(f"  {code:24s} {n}")

    flagged = [r for r in rows if r["findings"]]
    if not flagged:
        print("\nNo findings.")
        return

    flagged.sort(key=lambda r: -r["potential_monthly_savings_usd"])
    show = flagged if only_findings else flagged[:25]
    print(f"\nTop snapshots with findings ({len(flagged)} total):")
    for r in show:
        print(
            f"\n  {r['region']}  {r['snapshot_id']}  "
            f"{r['volume_size_gib']}GiB {r['storage_tier']}  age={r['age_days']}d  "
            f"est=${r['estimated_monthly_cost_usd']}/mo  "
            f"savings=${r['potential_monthly_savings_usd']}"
            + (f"  [{r['name_tag']}]" if r["name_tag"] else "")
        )
        for f in r["findings"]:
            print(f"      [{f['severity']:6s}] {f['code']}: {f['message']}")

    if not only_findings and len(flagged) > 25:
        print(f"\n  ... {len(flagged) - 25} more (use --only-findings or --csv)")


def write_csv(rows, path: str):
    if not rows:
        return
    fieldnames = [k for k in rows[0].keys() if k != "findings"] + [
        "finding_codes",
        "finding_summary",
    ]
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            flat = {k: v for k, v in r.items() if k != "findings"}
            flat["finding_codes"] = "|".join(f["code"] for f in r["findings"])
            flat["finding_summary"] = " || ".join(f["message"] for f in r["findings"])
            w.writerow(flat)


if __name__ == "__main__":
    sys.exit(main())
