from decimal import Decimal

import pytest

from integration.recovery import check_projection, event
from gateway.models import UsageEvent


def projection():
    return [
        {"SK": "PROCESSED#priced"},
        {"SK": "PROCESSED#unpriced"},
        {
            "SK": "USAGE#1",
            "request_id": "priced",
            "actual_cost_usd": Decimal("0.000000041"),
        },
        {"SK": "USAGE#2", "request_id": "unpriced", "pricing_status": "pending"},
        {
            "SK": "SPEND#2026-01",
            "total_requests": 2,
            "pending_requests": 1,
            "total_tokens": 26,
            "total_spend_usd": Decimal("0.000000041"),
        },
    ]


def test_recovery_fixtures_and_projection():
    assert UsageEvent.model_validate_json(event(True)).cost_nano == 41
    pending = UsageEvent.model_validate_json(event(False))
    assert pending.cost_nano is None and pending.actual_cost_usd is None
    check_projection(projection(), True)


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("pending_requests", 2),
        ("total_spend_usd", Decimal("0.000000082")),
        ("total_tokens", 39),
    ],
)
def test_recovery_check_rejects_double_counting(field, wrong):
    rows = projection()
    rows[-1][field] = wrong
    with pytest.raises(AssertionError):
        check_projection(rows, True)


def test_unpriced_is_distinct_from_zero_cost():
    rows = projection()
    rows[3]["actual_cost_usd"] = 0
    with pytest.raises(AssertionError):
        check_projection(rows, True)
