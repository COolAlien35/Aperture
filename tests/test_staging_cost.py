from decimal import Decimal
from pathlib import Path

import pytest

from scripts.staging_cost import estimate, table


def test_published_estimates_match_model():
    assert table() in Path("docs/STAGING_PLAN.md").read_text()
    for hours, floor, ceiling in [(4, "3.57", "4.20"), (730, "652.40", "766.00")]:
        for maximum, expected in enumerate((floor, ceiling)):
            costs = estimate(hours, bool(maximum))
            assert round(sum(costs.values()), 2) == Decimal(expected)
            assert costs["Fargate"] == hours * (3 + 3 * maximum) * Decimal("0.05187")


def test_fixed_costs_and_storage_proration():
    month = estimate(730)
    assert round(month["MSK disks"], 2) == Decimal("4.56")
    assert month["NAT gateways"] == 2 * 730 * Decimal("0.056")
    assert month["Ledger WCU"] == 10 * 730 * Decimal("0.00074")
    assert month["MSK brokers"] == estimate(730, True)["MSK brokers"]


@pytest.mark.parametrize("hours", [0, -1, 1.5, True])
def test_invalid_duration(hours):
    with pytest.raises(ValueError):
        estimate(hours)
