"""Construct conditional changes to the authoritative monthly team balance."""

from decimal import Decimal, InvalidOperation

from gateway.budget.ledger import encode


class BudgetPolicyConflict(Exception):
    """Missing, stale, or unsafe monthly budget policy."""


def usd_to_nano(value: str) -> int:
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0:
            raise ValueError("Invalid requested limit")
        if amount.is_zero():
            return 0
        if not -9 <= amount.adjusted() <= 28:
            raise ValueError("Invalid requested limit")
        parts = amount.as_tuple()
        assert isinstance(parts.exponent, int)
        nano = Decimal((parts.sign, parts.digits, parts.exponent + 9))
        if nano != nano.to_integral_value() or nano.adjusted() > 37:
            raise ValueError("Invalid requested limit")
        return int(nano)
    except InvalidOperation as exc:
        raise ValueError("Invalid requested limit") from exc


def monthly_amounts(current):
    fields = ("available_nano", "reserved_nano", "settled_nano")
    if "available_nano" not in current:
        raise BudgetPolicyConflict("Monthly budget must be initialized first")
    previous = {
        field: int(Decimal(current[field]["N"])) if field in current else 0
        for field in fields
    }
    if any(
        field in current
        and Decimal(current[field]["N"]) != previous[field]
        or previous[field] < 0
        for field in fields
    ):
        raise BudgetPolicyConflict("Monthly budget contains invalid amounts")
    return previous


def resize_write(table, key, current, limit, *, increase_only=False):
    previous = monthly_amounts(current)
    committed = previous["reserved_nano"] + previous["settled_nano"]
    if limit < committed:
        raise BudgetPolicyConflict("Limit is below committed spend")
    if increase_only and limit <= sum(previous.values()):
        raise BudgetPolicyConflict(
            "Budget request no longer increases the current limit"
        )

    conditions = []
    values = encode({":new_available": limit - committed})
    for field in previous:
        if field in current:
            placeholder = ":" + field
            values[placeholder] = current[field]
            conditions.append(f"{field} = {placeholder}")
        else:
            conditions.append(f"attribute_not_exists({field})")
    return {
        "Update": {
            "TableName": table,
            "Key": key,
            "UpdateExpression": "SET available_nano = :new_available",
            "ConditionExpression": " AND ".join(conditions),
            "ExpressionAttributeValues": values,
        }
    }
