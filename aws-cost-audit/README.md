# aws-cost-audit

Multi-region audit of EBS volumes and snapshots. Inventories resources, pulls CloudWatch utilization, applies AWS list-price pricing, and emits findings (overspend / underspend / orphaned / security) with monthly savings estimates.

All scripts are **read-only** — they never modify or delete AWS resources.

## Entrypoints

| Script | Purpose |
|---|---|
| `ebs_audit.py` | Audit live EBS volumes — idle volumes, over-/under-provisioned IOPS, gp2 burst exhaustion, gp3-migration candidates. |
| `snapshot_audit.py` | Audit EBS snapshots — orphans (source volume gone), AMI-referenced, public/shared, archive-tier candidates. |

## Supporting modules

- `inventory.py` — list regions and EBS volumes.
- `snapshot_inventory.py` — list snapshots, build AMI → snapshot map, detect sharing.
- `metrics.py` — pull CloudWatch metrics (IOPS, throughput, queue length, burst balance, idle %).
- `pricing.py` — AWS on-demand EBS / snapshot list prices per region.
- `recommendations.py` — turn volume inventory + metrics into findings.
- `snapshot_recommendations.py` — same, for snapshots.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Requires Python 3.10+ and AWS credentials (env vars, `~/.aws/credentials`, or IAM role).

## Usage

### EBS volume audit

```bash
# All enabled regions, default profile, 14-day CloudWatch lookback
python ebs_audit.py

# Specific regions / profile / longer window, write CSV + JSON
python ebs_audit.py --profile prod --regions us-east-1 eu-west-1 --days 30 \
    --csv ebs_report.csv --json ebs_report.json

# Print only volumes with findings
python ebs_audit.py --only-findings

# Skip CloudWatch (faster, fewer findings)
python ebs_audit.py --no-metrics
```

**Flags:**

| Flag | Description |
|---|---|
| `--profile` | AWS profile name (default: env / default profile) |
| `--regions` | Space-separated regions (default: all enabled) |
| `--days` | CloudWatch lookback window in days (default: 14) |
| `--csv` | Write per-volume report to CSV |
| `--json` | Write full report to JSON |
| `--only-findings` | Print only volumes with findings |
| `--no-metrics` | Skip CloudWatch (faster, fewer findings) |

### Snapshot audit

```bash
# All enabled regions, default profile
python snapshot_audit.py --profile readonly

# Restricted region set + sharing check + CSV
python snapshot_audit.py --profile readonly \
    --regions us-east-1 us-east-2 us-west-1 us-west-2 \
    --check-sharing --csv snap_report.csv
```

**Flags:**

| Flag | Description |
|---|---|
| `--profile` | AWS profile name |
| `--regions` | Space-separated regions (default: all enabled) |
| `--csv` | Write per-snapshot report to CSV |
| `--json` | Write full report to JSON |
| `--only-findings` | Print only snapshots with findings |
| `--check-sharing` | Detect public/shared snapshots (one extra API call per snapshot) |
| `--incremental-factor` | Estimated changed-block fraction for standard-tier cost (default: 0.3) |

## IAM permissions (read-only)

- `ec2:DescribeRegions`
- `ec2:DescribeVolumes`
- `ec2:DescribeSnapshots`
- `ec2:DescribeSnapshotAttribute` (only with `--check-sharing`)
- `ec2:DescribeImages`
- `cloudwatch:GetMetricData`

The AWS managed `ReadOnlyAccess` policy covers all of these.

## Output

Both audits print a summary to stdout (totals, findings-by-type, top flagged resources) and can optionally write a full row-per-resource CSV (`--csv`) and a structured JSON (`--json`) with every finding.

## Notes & caveats

- Pricing reflects public **on-demand list prices** and is region-aware. RIs, Savings Plans, EDP discounts, and private pricing are not modelled — treat savings estimates as upper bounds and verify against your actual bill.
- Snapshot cost is genuinely hard to estimate (incremental, dedup'd across snapshots in the same chain). The audit reports both `estimated_monthly_cost` (using `--incremental-factor`, default 0.3) and `max_monthly_cost` (full size × per-GB rate) so you have a range.
- The default region list comes from `ec2:DescribeRegions` for the calling account — pass `--regions` to narrow scope and reduce API volume.
- CloudWatch queries are batched per region; on accounts with thousands of volumes you may want to scan one region at a time.
