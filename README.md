# aws-important-scripts

A collection of practical AWS scripts I use for auditing, cost optimization, and day-to-day operational tasks. Each subdirectory is a self-contained toolkit with its own README and usage instructions.

## Scripts

| Directory | What it does |
|---|---|
| [`aws-cost-audit/`](./aws-cost-audit) | Multi-region audit of EBS volumes and snapshots — finds idle volumes, over-/under-provisioned IOPS, orphaned snapshots, public/shared snapshots, and reports estimated monthly savings. Read-only. |

More toolkits will be added over time.

## Requirements

- Python 3.10+
- AWS credentials configured (env vars, `~/.aws/credentials`, or IAM role)
- Read-only AWS access is sufficient for everything currently in this repo

See each subdirectory's `README.md` for setup, flags, and required IAM permissions.
