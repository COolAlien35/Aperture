"""Offline ap-south-1 scenario, USD. See docs/STAGING_PLAN.md for exclusions."""

from decimal import Decimal as D

MONTH = 730
# Units per running hour, USD per unit, units per 730-hour month.
RATES = {
    "MSK brokers": (2, "0.221", 0),
    "MSK disks": (0, "0.114", 40),
    "Valkey": (2, "0.0328", 0),
    "NAT gateways": (2, "0.056", 0),
    "NAT GB": ("0.1", "0.056", 0),
    "Public IPv4": (4, "0.005", 0),
    "ALB": (1, "0.0239", 0),
    "ALB capacity": (1, "0.008", 0),
    "Ledger RCU": (10, "0.000148", 0),
    "Ledger WCU": (10, "0.00074", 0),
    "Secrets": (0, "0.40", 4),
    "Alarms": (0, "0.10", 13),
    "Metrics": (0, "0.30", 20),
    "Log GB": ("0.05", "0.67", 0),
    "S3 GB": (0, "0.025", 5),
}


def estimate(hours, maximum=False):
    if type(hours) is not int or hours <= 0:
        raise ValueError("Use positive whole billable hours")
    result = {
        name: (D(hourly) + D(monthly) / MONTH) * D(rate) * hours
        for name, (hourly, rate, monthly) in RATES.items()
    }
    gateway, consumer = (4, 3) if maximum else (2, 1)
    vcpu = D(gateway) + D(consumer) / 2 + D("0.5")
    result["Fargate"] = hours * vcpu * (D("0.04256") + 2 * D("0.004655"))
    return result


def table():
    cases = [estimate(hours, high) for hours in (4, MONTH) for high in (False, True)]
    rows = [
        "| USD | 4h min | 4h max | 730h min | 730h max |",
        "|---|---:|---:|---:|---:|",
    ]
    for case in cases:
        case["Subtotal"] = sum(case.values())
    for name in cases[0]:
        rows.append(
            "| " + name + " | " + " | ".join(f"{c[name]:.2f}" for c in cases) + " |"
        )
    return "\n".join(rows)


if __name__ == "__main__":
    print(table())
