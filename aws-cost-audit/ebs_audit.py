#!/usr/bin/env python3
"""EBS cost & utilization audit.

Examples:
    python ebs_audit.py                         # all enabled regions, default profile
    python ebs_audit.py --regions us-east-1 eu-west-1
    python ebs_audit.py --profile prod --days 30 --csv report.csv
    python ebs_audit.py --json report.json --only-findings
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict

import boto3

import inventory
import metrics as metrics_mod
import pricing
import recommendations


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--profile", help="AWS profile name (default: env / default profile)")
    p.add_argument("--regions", nargs="*", help="Regions to scan (default: all enabled)")
    p.add_argument("--days", type=int, default=14, help="CloudWatch lookback window (default 14)")
    p.add_argument("--csv", help="Write per-volume report to this CSV path")
    p.add_argument("--json", dest="json_path", help="Write full report JSON to this path")
    p.add_argument("--only-findings", action="store_true", help="Print only volumes with findings")
    p.add_argument("--no-metrics", action="store_true", help="Skip CloudWatch (faster, fewer findings)")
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
    totals = defaultdict(float)
    finding_counts = defaultdict(int)

    for region in regions:
        print(f"\n[{region}] fetching volumes...")
        volumes = inventory.list_volumes(session, region)
        print(f"  {len(volumes)} volume(s)")

        if not volumes:
            continue

        if args.no_metrics:
            metrics_by_id: dict[str, dict] = {}
        else:
            print(f"  fetching {args.days}d CloudWatch metrics...")
            metrics_by_id = metrics_mod.fetch(session, region, volumes, days=args.days)

        for v in volumes:
            cost = pricing.monthly_cost(v, region)
            m = metrics_by_id.get(v["VolumeId"], {})
            findings = recommendations.analyze(v, m, cost)

            savings = sum(f.monthly_savings for f in findings if f.category == "overspend")
            totals["cost"] += cost
            totals["savings"] += savings
            for f in findings:
                finding_counts[f.code] += 1

            rows.append(
                {
                    "region": region,
                    "volume_id": v["VolumeId"],
                    "type": v["VolumeType"],
                    "size_gib": v["Size"],
                    "iops": v.get("Iops") or 0,
                    "throughput_mbps": v.get("Throughput") or 0,
                    "state": v["State"],
                    "instance_id": inventory.attached_instance(v) or "",
                    "name_tag": inventory.tag(v, "Name") or "",
                    "created": v["CreateTime"].isoformat(),
                    "monthly_cost_usd": round(cost, 2),
                    "iops_avg": round(m.get("iops_avg", 0), 2),
                    "iops_max": round(m.get("iops_max", 0), 2),
                    "throughput_mbps_avg": round(m.get("throughput_mbps_avg", 0), 2),
                    "throughput_mbps_max": round(m.get("throughput_mbps_max", 0), 2),
                    "queue_length_avg": round(m.get("queue_length_avg", 0), 3),
                    "idle_pct": round(m.get("idle_pct", 0), 1),
                    "burst_balance_min": m.get("burst_balance_min"),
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
    print("\n" + "=" * 78)
    print(f"VOLUMES: {len(rows)}   "
          f"MONTHLY COST: ${totals['cost']:.2f}   "
          f"POTENTIAL SAVINGS: ${totals['savings']:.2f}")
    print("=" * 78)

    if finding_counts:
        print("\nFindings by type:")
        for code, n in sorted(finding_counts.items(), key=lambda kv: -kv[1]):
            print(f"  {code:24s} {n}")

    flagged = [r for r in rows if r["findings"]]
    if not flagged:
        print("\nNo findings.")
        return

    flagged.sort(key=lambda r: -r["potential_monthly_savings_usd"])
    print(f"\nTop volumes with findings ({len(flagged)} total):")
    show = flagged if only_findings else flagged[:25]
    for r in show:
        print(
            f"\n  {r['region']}  {r['volume_id']}  "
            f"{r['type']} {r['size_gib']}GiB  ${r['monthly_cost_usd']}/mo  "
            f"savings=${r['potential_monthly_savings_usd']}"
            + (f"  [{r['name_tag']}]" if r["name_tag"] else "")
        )
        for f in r["findings"]:
            print(f"      [{f['severity']:6s}] {f['code']}: {f['message']}")

    if not only_findings and len(flagged) > 25:
        print(f"\n  ... {len(flagged) - 25} more (use --only-findings or --csv to see all)")


def write_csv(rows, path: str):
    if not rows:
        return
    fieldnames = [k for k in rows[0].keys() if k != "findings"] + ["finding_codes", "finding_summary"]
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
