"""Durable attempt holds. All ledger amounts are integer nano-USD."""
import asyncio
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal

from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, PositiveInt, Field


class Price(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    version: str = Field(min_length=1)
    input_nano: PositiveInt
    output_nano: PositiveInt
    max_input_tokens: PositiveInt

    def charge(self, inputs, outputs):
        return inputs * self.input_nano + outputs * self.output_nano


def get_price(provider, model):
    try:
        catalog = json.loads(os.environ["APERTURE_PRICES"])
        return Price.model_validate(catalog[provider][model])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(503, "Missing or invalid provider price") from None


def encode(values):
    serializer = TypeSerializer()
    return {key: serializer.serialize(value) for key, value in values.items()}


@dataclass(frozen=True)
class Hold:
    team: str
    attempt: str
    provider: str
    model: str
    month: str
    output_limit: int
    price: Price
    key_id: str

    @property
    def amount(self):
        return self.price.charge(self.price.max_input_tokens, self.output_limit)

    @property
    def dollars(self):
        return Decimal(self.amount).scaleb(-9)

    def key(self, suffix):
        return {"PK": "TEAM#" + self.team, "SK": suffix}

    def reserve(self, client, table):
        now = datetime.now(timezone.utc).isoformat()
        item = {
            **self.key("ATTEMPT#" + self.attempt),
            **asdict(self), "price": self.price.model_dump(),
            "held_nano": self.amount, "created_at": now, "state": "held",
            "reason": "awaiting_provider_confirmation", "recovery_owner": "billing-operations",
        }
        update = {
            "TableName": table, "Key": encode(self.key("BUDGET#" + self.month)),
            "UpdateExpression": "ADD available_nano :debit, reserved_nano :amount",
            "ConditionExpression": "available_nano >= :amount",
            "ExpressionAttributeValues": encode({":amount": self.amount, ":debit": -self.amount}),
        }
        put = {"TableName": table, "Item": encode(item),
               "ConditionExpression": "attribute_not_exists(PK)"}
        try:
            client.transact_write_items(TransactItems=[{"Update": update}, {"Put": put}])
        except ClientError as exc:
            reasons = exc.response.get("CancellationReasons") or []
            if reasons and reasons[0].get("Code") == "ConditionalCheckFailed":
                raise HTTPException(402, "Monthly budget unavailable or exhausted") from None
            raise

    def settle(self, client, table, inputs, outputs):
        if any(type(n) is not int or n < 0 for n in (inputs, outputs)):
            return None
        if inputs > self.price.max_input_tokens or outputs > self.output_limit:
            return None
        # Persist the provider evidence independently so a failed transaction
        # can be retried after a gateway restart without repeating inference.
        client.update_item(
            TableName=table, Key=encode(self.key("ATTEMPT#" + self.attempt)),
            UpdateExpression="SET reported_input = :i, reported_output = :o, reason = :reason",
            ConditionExpression=(
                "#s = :held AND held_nano = :amount AND #m = :month AND "
                "((attribute_not_exists(reported_input) AND attribute_not_exists(reported_output)) "
                "OR (reported_input = :i AND reported_output = :o))"
            ),
            ExpressionAttributeNames={"#s": "state", "#m": "month"},
            ExpressionAttributeValues=encode({
                ":held": "held", ":amount": self.amount, ":month": self.month,
                ":i": inputs, ":o": outputs, ":reason": "settlement_pending",
            }),
        )
        return self.commit_settlement(client, table, inputs, outputs)

    def commit_settlement(self, client, table, inputs, outputs, audit=None):
        cost = self.price.charge(inputs, outputs)
        update = {
            "TableName": table, "Key": encode(self.key("BUDGET#" + self.month)),
            "UpdateExpression": "ADD reserved_nano :debit, settled_nano :cost, available_nano :refund",
            "ConditionExpression": "reserved_nano >= :held AND attribute_exists(available_nano)",
            "ExpressionAttributeValues": encode({
                ":held": self.amount, ":debit": -self.amount,
                ":cost": cost, ":refund": self.amount - cost,
            }),
        }
        attempt = {
            "TableName": table, "Key": encode(self.key("ATTEMPT#" + self.attempt)),
            "UpdateExpression": "SET #s = :done, cost_nano = :cost, input_tokens = :i, output_tokens = :o REMOVE reason",
            "ConditionExpression": "#s = :held AND held_nano = :amount AND #m = :month AND reported_input = :i AND reported_output = :o",
            "ExpressionAttributeNames": {"#s": "state", "#m": "month"},
            "ExpressionAttributeValues": encode({
                ":held": "held", ":done": "settled", ":cost": cost, ":amount": self.amount,
                ":i": inputs, ":o": outputs, ":month": self.month,
            }),
        }
        outbox = {
            "TableName": table,
            "ConditionExpression": "attribute_not_exists(PK)",
            "Item": encode({
                **self.key("OUTBOX#" + self.attempt),
                "event_id": self.attempt + "#settled", "attempt_id": self.attempt,
                "team_id": self.team, "month": self.month, "provider": self.provider,
                "key_id": self.key_id, "held_nano": self.amount,
                "model": self.model, "price_version": self.price.version,
                "cost_nano": cost, "input_tokens": inputs, "output_tokens": outputs,
                "created_at": datetime.now(timezone.utc).isoformat(), "state": "pending",
            }),
        }
        writes = [{"Update": update}, {"Update": attempt}, {"Put": outbox}]
        if audit is not None:
            attempt["ConditionExpression"] = (
                "#s = :held AND held_nano = :amount AND #m = :month AND "
                "reason = :missing AND attribute_exists(flagged_at) AND "
                "attribute_not_exists(reported_input) AND attribute_not_exists(reported_output)"
            )
            attempt["ExpressionAttributeValues"][":missing"] = {"S": "provider_evidence_missing"}
            outbox["Item"]["usage_source"] = {"S": "admin"}
            writes.append({"Put": {
                "TableName": table, "ConditionExpression": "attribute_not_exists(PK)",
                "Item": encode({
                    **self.key("RESOLUTION#" + self.attempt), **audit,
                    "month": self.month, "held_nano": self.amount, "cost_nano": cost,
                    "input_tokens": inputs, "output_tokens": outputs,
                    "resolved_at": datetime.now(timezone.utc).isoformat(),
                }),
            }})
        client.transact_write_items(TransactItems=writes)
        return Decimal(cost).scaleb(-9)


def integer(value):
    if value != int(value) or value < 0:
        raise ValueError("Invalid ledger integer")
    return int(value)


def restore_hold(row):
    rates = row["price"]
    price = Price(
        version=rates["version"], input_nano=integer(rates["input_nano"]),
        output_nano=integer(rates["output_nano"]),
        max_input_tokens=integer(rates["max_input_tokens"]),
    )
    hold = Hold(row["team"], row["attempt"], row["provider"], row["model"],
                row["month"], integer(row["output_limit"]), price, row["key_id"])
    if hold.key("ATTEMPT#" + hold.attempt) != {"PK": row["PK"], "SK": row["SK"]}:
        raise ValueError("Mismatched attempt identity")
    if hold.amount != row["held_nano"]:
        raise ValueError("Mismatched reservation amount")
    return hold


async def settle_usage(request, inputs, outputs):
    hold = getattr(request.state, "budget_hold", None)
    if not isinstance(hold, Hold):
        return
    try:
        cost = await asyncio.to_thread(hold.settle, request.app.state.dynamo,
                                       request.state.budget_table, inputs, outputs)
    except Exception:
        # A lost transaction response requires a consistent ledger read by recovery.
        request.state.settlement_pending = True
        return
    request.state.actual_cost = cost
    request.state.settlement_pending = cost is None
