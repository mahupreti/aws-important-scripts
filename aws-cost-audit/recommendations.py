"""Turn inventory + utilization into overspend / underspend findings."""

from __future__ import annotations

from dataclasses import dataclass

import pricing


# Thresholds — tune to taste.
IDLE_PCT_HIGH = 95.0          # ≥95% idle time over the window → effectively unused
IOPS_LOW_AVG = 1.0            # avg IOPS below this → near-zero workload
QUEUE_PRESSURE = 1.0          # sustained queue > 1 → likely under-provisioned
GP2_BURST_FLOOR = 20.0        # gp2 burst balance dipped below 20% → exhaustion
IO_HEADROOM_RATIO = 0.20      # io1/io2 using <20% of provisioned IOPS → over-provisioned


@dataclass
class Finding:
    severity: str          # "high" | "medium" | "low"
    category: str          # "overspend" | "underspend"
    code: str              # short tag
    message: str
    monthly_savings: float = 0.0  # signed estimate; negative = extra cost


def analyze(volume: dict, metrics: dict, current_cost: float) -> list[Finding]:
    findings: list[Finding] = []
    region = volume["Region"]
    vtype = volume["VolumeType"]
    state = volume["State"]
    size = volume["Size"]
    iops = volume.get("Iops") or 0

    # 1. Unattached volumes — pay 100% of cost for zero workload.
    if state == "available":
        findings.append(
            Finding(
                severity="high",
                category="overspend",
                code="UNATTACHED",
                message=f"Volume is unattached (state=available, {size} GiB {vtype}).",
                monthly_savings=current_cost,
            )
        )
        # Skip util-based checks — no instance means no meaningful CW data.
        return findings

    # 2. Idle attached volume — attached but barely touched.
    if metrics and metrics["datapoints"] > 0:
        if metrics["idle_pct"] >= IDLE_PCT_HIGH and metrics["iops_avg"] < IOPS_LOW_AVG:
            findings.append(
                Finding(
                    severity="high",
                    category="overspend",
                    code="IDLE",
                    message=(
                        f"Attached but idle {metrics['idle_pct']:.0f}% of the window "
                        f"(avg {metrics['iops_avg']:.2f} IOPS). Consider detaching/snapshotting."
                    ),
                    monthly_savings=current_cost * 0.9,
                )
            )

    # 3. gp2 → gp3 migration — gp3 is ~20% cheaper at baseline performance.
    if vtype == "gp2":
        gp3_cost = pricing.gp2_to_gp3_cost(volume, region)
        delta = current_cost - gp3_cost
        if delta > 0.01:
            findings.append(
                Finding(
                    severity="medium",
                    category="overspend",
                    code="GP2_TO_GP3",
                    message=(
                        f"gp2 → gp3 migration would save ${delta:.2f}/mo "
                        "at baseline 3000 IOPS / 125 MBps."
                    ),
                    monthly_savings=delta,
                )
            )

    # 4. io1/io2 with low IOPS utilization → drop provisioned IOPS or move to gp3.
    if vtype in ("io1", "io2") and iops > 0 and metrics and metrics["datapoints"] > 0:
        peak_ratio = metrics["iops_max"] / iops if iops else 0
        if peak_ratio < IO_HEADROOM_RATIO:
            # Quick estimate: drop to gp3 baseline (3000 IOPS).
            gp3_volume = {**volume, "VolumeType": "gp3", "Iops": 3000, "Throughput": 125}
            gp3_cost = pricing.monthly_cost(gp3_volume, region)
            delta = current_cost - gp3_cost
            findings.append(
                Finding(
                    severity="high",
                    category="overspend",
                    code="IO_OVERPROVISIONED",
                    message=(
                        f"{vtype} provisioned at {iops} IOPS but peak observed only "
                        f"{metrics['iops_max']:.0f} ({peak_ratio:.0%}). "
                        f"Consider gp3 → save ~${delta:.2f}/mo."
                    ),
                    monthly_savings=max(delta, 0.0),
                )
            )

    # 5. Underspend signals — not enough IOPS / throughput.
    if metrics and metrics["datapoints"] > 0:
        if metrics["queue_length_avg"] >= QUEUE_PRESSURE:
            findings.append(
                Finding(
                    severity="high",
                    category="underspend",
                    code="QUEUE_PRESSURE",
                    message=(
                        f"Avg queue length {metrics['queue_length_avg']:.2f} "
                        "(≥1 sustained = IO-bound). Provision more IOPS/throughput."
                    ),
                )
            )

        if (
            vtype == "gp2"
            and metrics["burst_balance_min"] is not None
            and metrics["burst_balance_min"] < GP2_BURST_FLOOR
        ):
            findings.append(
                Finding(
                    severity="medium",
                    category="underspend",
                    code="GP2_BURST_EXHAUSTED",
                    message=(
                        f"gp2 burst balance hit {metrics['burst_balance_min']:.0f}%. "
                        "Switch to gp3 with provisioned IOPS or upsize."
                    ),
                )
            )

        # gp3: if peak throughput ≥ 90% of provisioned (default 125 MBps), bump.
        if vtype == "gp3":
            provisioned_tp = volume.get("Throughput") or 125
            if metrics["throughput_mbps_max"] >= provisioned_tp * 0.9:
                findings.append(
                    Finding(
                        severity="medium",
                        category="underspend",
                        code="GP3_TP_SATURATED",
                        message=(
                            f"Peak throughput {metrics['throughput_mbps_max']:.0f} MBps "
                            f"vs provisioned {provisioned_tp} MBps. Increase throughput."
                        ),
                    )
                )

            provisioned_iops = volume.get("Iops") or 3000
            if metrics["iops_max"] >= provisioned_iops * 0.9:
                findings.append(
                    Finding(
                        severity="medium",
                        category="underspend",
                        code="GP3_IOPS_SATURATED",
                        message=(
                            f"Peak {metrics['iops_max']:.0f} IOPS vs provisioned "
                            f"{provisioned_iops}. Increase IOPS."
                        ),
                    )
                )

    return findings
