"""Durable attempt holds. All ledger amounts are integer nano-USD."""

import asyncio
import hashlib
from typing import Any, Protocol
import json
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from gateway.telemetry import operation
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, PositiveInt, Field
from gateway.auth.rbac import Role


class LedgerClient(Protocol):
    def transact_write_items(self, **kwargs: Any) -> object: ...
    def update_item(self, **kwargs: Any) -> object: ...
    def query(self, **kwargs: Any) -> dict[str, Any]: ...


OUTBOX_CAPACITY = "OUTBOX_CAPACITY"
OUTBOX_AGE_PREFIX = "OUTBOX_AGE#"
OUTBOX_INDEX = "team_id-index"
OUTBOX_INDEX_PARTITIONS = tuple(f"OUTBOX_PENDING#{shard}" for shard in range(4))


def outbox_due_key(epoch: int) -> str:
    return f"PENDING#{epoch:020d}"


def outbox_index_keys(attempt: str) -> dict[str, str]:
    shard = hashlib.sha256(attempt.encode()).digest()[0] % len(OUTBOX_INDEX_PARTITIONS)
    return {"GSI1PK": OUTBOX_INDEX_PARTITIONS[shard], "GSI1SK": outbox_due_key(0)}


def outbox_limit(name, default):
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


class Price(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    version: str = Field(min_length=1)
    input_nano: PositiveInt
    output_nano: PositiveInt
    max_input_tokens: PositiveInt

    def charge(self, inputs: int, outputs: int) -> int:
        return inputs * self.input_nano + outputs * self.output_nano


def get_price(provider: str, model: str) -> Price:
    try:
        catalog = json.loads(os.environ["APERTURE_PRICES"])
        return Price.model_validate(catalog[provider][model])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(503, "Missing or invalid provider price") from None


def encode(values):
    serializer = TypeSerializer()
    return {key: serializer.serialize(value) for key, value in values.items()}


def key_role_check(table, team, identifier, role: Role):
    return {
        "ConditionCheck": {
            "TableName": table,
            "Key": encode({"PK": "KEY#" + identifier, "SK": "METADATA"}),
            "ConditionExpression": (
                "team_id = :team AND #role IN (:role, :legacy_role) AND #status = :active "
                "AND (attribute_not_exists(is_active) OR is_active = :yes) "
                "AND (attribute_not_exists(expires_at_epoch) OR expires_at_epoch > :key_now)"
            ),
            "ExpressionAttributeNames": {"#role": "role", "#status": "status"},
            "ExpressionAttributeValues": encode(
                {
                    ":team": team,
                    ":role": role.value,
                    ":legacy_role": role.name.lower(),
                    ":active": "active",
                    ":yes": True,
                    ":key_now": int(time.time()),
                }
            ),
        }
    }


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
    track_key: bool = True
    traceparent: str | None = None
    track_delivery: bool = True
    authorized_role: str | None = None
    request_id: str | None = None

    @property
    def amount(self) -> int:
        return self.price.charge(self.price.max_input_tokens, self.output_limit)

    @property
    def dollars(self) -> Decimal:
        return Decimal(self.amount).scaleb(-9)

    def key(self, suffix: str) -> dict[str, str]:
        return {"PK": "TEAM#" + self.team, "SK": suffix}

    def key_balance(
        self, table: str, delta: int, limit: int | None = None
    ) -> dict[str, Any]:
        names = {"#used": "committed_" + self.month}
        values = {":delta": delta, ":team": self.team}
        condition = "team_id = :team"
        if delta > 0:
            names["#status"] = "status"
            values.update({":active": "active", ":yes": True})
            condition += " AND #status = :active AND (attribute_not_exists(is_active) OR is_active = :yes)"
            if self.authorized_role:
                role = Role(self.authorized_role)
                names["#role"] = "role"
                values.update(
                    {
                        ":role": role.value,
                        ":legacy_role": role.name.lower(),
                        ":key_now": int(time.time()),
                    }
                )
                condition += (
                    " AND #role IN (:role, :legacy_role)"
                    " AND (attribute_not_exists(expires_at_epoch) OR expires_at_epoch > :key_now)"
                )
            if limit is None:
                condition += " AND attribute_not_exists(monthly_limit_nano)"
            else:
                if delta > limit:
                    raise HTTPException(402, "Key budget exceeded")
                values.update({":limit": limit, ":remaining": limit - delta})
                condition += (
                    " AND monthly_limit_nano = :limit AND "
                    "(attribute_not_exists(#used) OR #used <= :remaining)"
                )
        else:
            values[":held"] = self.amount
            condition += " AND #used >= :held"
        return {
            "Update": {
                "TableName": table,
                "Key": encode({"PK": "KEY#" + self.key_id, "SK": "METADATA"}),
                "UpdateExpression": "ADD #used :delta",
                "ConditionExpression": condition,
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": encode(values),
            }
        }

    def reserve(
        self, client: LedgerClient, table: str, key_limit: int | None = None
    ) -> None:
        now = datetime.now(timezone.utc)
        if self.track_delivery:
            self.check_outbox_age(client, table, now)
        item = {
            **self.key("ATTEMPT#" + self.attempt),
            **asdict(self),
            "price": self.price.model_dump(),
            "held_nano": self.amount,
            "created_at": now.isoformat(),
            "state": "held",
            "provider_outcome": "reserved",
            "reservation_version": 2,
            "reason": "awaiting_provider_confirmation",
            "recovery_owner": "billing-operations",
        }
        update = {
            "TableName": table,
            "Key": encode(self.key("BUDGET#" + self.month)),
            "UpdateExpression": "ADD available_nano :debit, reserved_nano :amount",
            "ConditionExpression": "available_nano >= :amount AND attribute_not_exists(admission_frozen_at)",
            "ExpressionAttributeValues": encode(
                {":amount": self.amount, ":debit": -self.amount}
            ),
        }
        put = {
            "TableName": table,
            "Item": encode(item),
            "ConditionExpression": "attribute_not_exists(PK)",
        }
        writes = [
            {"Update": update},
            {"Put": put},
            self.key_balance(table, self.amount, key_limit),
        ]
        if self.track_delivery:
            limit = outbox_limit("APERTURE_OUTBOX_MAX_PENDING", 256)
            writes.append(
                {
                    "Update": {
                        "TableName": table,
                        "Key": encode(self.key(OUTBOX_CAPACITY)),
                        "UpdateExpression": "ADD outstanding :one",
                        "ConditionExpression": (
                            "attribute_not_exists(outstanding) OR (outstanding >= :zero AND outstanding < :limit)"
                        ),
                        "ExpressionAttributeValues": encode(
                            {":one": 1, ":zero": 0, ":limit": limit}
                        ),
                    }
                }
            )
        try:
            client.transact_write_items(TransactItems=writes)
        except ClientError as exc:
            reasons = exc.response.get("CancellationReasons") or []
            if len(reasons) > 2 and reasons[2].get("Code") == "ConditionalCheckFailed":
                raise HTTPException(
                    402, "Key budget or authorization changed"
                ) from None
            if reasons and reasons[0].get("Code") == "ConditionalCheckFailed":
                raise HTTPException(
                    402, "Monthly budget unavailable or exhausted"
                ) from None
            if len(reasons) > 3 and reasons[3].get("Code") == "ConditionalCheckFailed":
                raise HTTPException(503, "Usage reporting backlog is full") from None
            raise

    def check_outbox_age(self, client: LedgerClient, table: str, now: datetime):
        cutoff = now - timedelta(
            seconds=outbox_limit("APERTURE_OUTBOX_MAX_AGE_SECONDS", 900)
        )
        # The sort key indexes settled, unpublished entries across UTC months.
        oldest = client.query(
            TableName=table,
            KeyConditionExpression="PK = :team AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=encode(
                {":team": self.key(OUTBOX_CAPACITY)["PK"], ":prefix": OUTBOX_AGE_PREFIX}
            ),
            ConsistentRead=True,
            ProjectionExpression="created_at",
            Limit=1,
        )
        for item in oldest["Items"]:
            if datetime.fromisoformat(item["created_at"]["S"]) <= cutoff:
                raise HTTPException(503, "Usage reporting backlog is too old")

    def mark_dispatch(self, client: LedgerClient, table: str) -> None:
        client.update_item(
            TableName=table,
            Key=encode(self.key("ATTEMPT#" + self.attempt)),
            UpdateExpression="SET dispatch_intent_at = :now, provider_outcome = :unknown",
            ConditionExpression=(
                "#state = :held AND held_nano = :amount AND attribute_not_exists(dispatch_intent_at)"
            ),
            ExpressionAttributeNames={"#state": "state"},
            ExpressionAttributeValues=encode(
                {
                    ":now": datetime.now(timezone.utc).isoformat(),
                    ":held": "held",
                    ":amount": self.amount,
                    ":unknown": "unknown",
                }
            ),
        )

    def settle(
        self, client: LedgerClient, table: str, inputs: int | None, outputs: int | None
    ) -> Decimal | None:
        if (
            type(inputs) is not int
            or type(outputs) is not int
            or inputs < 0
            or outputs < 0
        ):
            return None
        if inputs > self.price.max_input_tokens or outputs > self.output_limit:
            self.freeze_over_bound(client, table, inputs, outputs)
            return None
        # Persist the provider evidence independently so a failed transaction
        # can be retried after a gateway restart without repeating inference.
        client.update_item(
            TableName=table,
            Key=encode(self.key("ATTEMPT#" + self.attempt)),
            UpdateExpression=(
                "SET reported_input = :i, reported_output = :o, "
                "reason = :reason, provider_outcome = :confirmed"
            ),
            ConditionExpression=(
                "#s = :held AND held_nano = :amount AND #m = :month AND attribute_not_exists(over_bound_input) AND "
                "((attribute_not_exists(reported_input) AND attribute_not_exists(reported_output)) "
                "OR (reported_input = :i AND reported_output = :o))"
            ),
            ExpressionAttributeNames={"#s": "state", "#m": "month"},
            ExpressionAttributeValues=encode(
                {
                    ":held": "held",
                    ":amount": self.amount,
                    ":month": self.month,
                    ":i": inputs,
                    ":o": outputs,
                    ":reason": "settlement_pending",
                    ":confirmed": "usage_confirmed",
                }
            ),
        )
        return self.commit_settlement(client, table, inputs, outputs)

    def freeze_over_bound(
        self, client: LedgerClient, table: str, inputs: int, outputs: int
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        client.transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": table,
                        "Key": encode(self.key("ATTEMPT#" + self.attempt)),
                        "UpdateExpression": (
                            "SET reason = :reason, flagged_at = :now, "
                            "over_bound_input = :inputs, over_bound_output = :outputs, "
                            "over_bound_cost_nano = :cost, provider_outcome = :confirmed"
                        ),
                        "ConditionExpression": (
                            "#state = :held AND attribute_not_exists(reported_input) "
                            "AND attribute_not_exists(reported_output) AND attribute_not_exists(over_bound_input)"
                        ),
                        "ExpressionAttributeNames": {"#state": "state"},
                        "ExpressionAttributeValues": encode(
                            {
                                ":held": "held",
                                ":reason": "provider_usage_over_bound",
                                ":now": now,
                                ":inputs": inputs,
                                ":outputs": outputs,
                                ":cost": self.price.charge(inputs, outputs),
                                ":confirmed": "usage_confirmed",
                            }
                        ),
                    }
                },
                {
                    "Update": {
                        "TableName": table,
                        "Key": encode(self.key("BUDGET#" + self.month)),
                        "UpdateExpression": "SET admission_frozen_at = if_not_exists(admission_frozen_at, :now)",
                        "ConditionExpression": "attribute_exists(available_nano)",
                        "ExpressionAttributeValues": encode({":now": now}),
                    }
                },
            ]
        )

    def commit_settlement(
        self,
        client: LedgerClient,
        table: str,
        inputs: int,
        outputs: int,
        audit: dict[str, Any] | None = None,
        actor_check: dict[str, Any] | None = None,
    ) -> Decimal:
        cost = self.price.charge(inputs, outputs)
        created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        update = {
            "TableName": table,
            "Key": encode(self.key("BUDGET#" + self.month)),
            "UpdateExpression": "ADD reserved_nano :debit, settled_nano :cost, available_nano :refund",
            "ConditionExpression": "reserved_nano >= :held AND attribute_exists(available_nano)",
            "ExpressionAttributeValues": encode(
                {
                    ":held": self.amount,
                    ":debit": -self.amount,
                    ":cost": cost,
                    ":refund": self.amount - cost,
                }
            ),
        }
        attempt = {
            "TableName": table,
            "Key": encode(self.key("ATTEMPT#" + self.attempt)),
            "UpdateExpression": "SET #s = :done, cost_nano = :cost, input_tokens = :i, output_tokens = :o REMOVE reason",
            "ConditionExpression": "#s = :held AND held_nano = :amount AND #m = :month AND reported_input = :i AND reported_output = :o",
            "ExpressionAttributeNames": {"#s": "state", "#m": "month"},
            "ExpressionAttributeValues": encode(
                {
                    ":held": "held",
                    ":done": "settled",
                    ":cost": cost,
                    ":amount": self.amount,
                    ":i": inputs,
                    ":o": outputs,
                    ":month": self.month,
                }
            ),
        }
        outbox = {
            "TableName": table,
            "ConditionExpression": "attribute_not_exists(PK)",
            "Item": encode(
                {
                    **self.key("OUTBOX#" + self.attempt),
                    **outbox_index_keys(self.attempt),
                    **({"traceparent": self.traceparent} if self.traceparent else {}),
                    **({"request_id": self.request_id} if self.request_id else {}),
                    "event_id": self.attempt + "#settled",
                    "attempt_id": self.attempt,
                    "team_id": self.team,
                    "month": self.month,
                    "provider": self.provider,
                    "key_id": self.key_id,
                    "held_nano": self.amount,
                    "model": self.model,
                    "price_version": self.price.version,
                    "cost_nano": cost,
                    "input_tokens": inputs,
                    "output_tokens": outputs,
                    "created_at": created_at,
                    "state": "pending",
                }
            ),
        }
        writes = [{"Update": update}, {"Update": attempt}, {"Put": outbox}]
        if self.track_delivery:
            age_key = OUTBOX_AGE_PREFIX + created_at + "#" + self.attempt
            outbox["Item"]["delivery_age_key"] = {"S": age_key}
            writes.append(
                {
                    "Put": {
                        "TableName": table,
                        "Item": encode({**self.key(age_key), "created_at": created_at}),
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                }
            )
        if self.track_key:
            key_write = self.key_balance(table, cost - self.amount)
            if (
                actor_check
                and actor_check["ConditionCheck"]["Key"] == key_write["Update"]["Key"]
            ):
                actor = actor_check["ConditionCheck"]
                update_key = key_write["Update"]
                update_key["ConditionExpression"] += (
                    " AND " + actor["ConditionExpression"]
                )
                update_key["ExpressionAttributeNames"].update(
                    actor["ExpressionAttributeNames"]
                )
                update_key["ExpressionAttributeValues"].update(
                    actor["ExpressionAttributeValues"]
                )
                actor_check = None
            writes.append(key_write)
        if actor_check is not None:
            writes.append(actor_check)
        if audit is not None:
            attempt["ConditionExpression"] = (
                "#s = :held AND held_nano = :amount AND #m = :month AND "
                "reason = :missing AND attribute_exists(flagged_at) AND "
                "attribute_not_exists(reported_input) AND attribute_not_exists(reported_output)"
            )
            attempt["ExpressionAttributeValues"][":missing"] = {
                "S": "provider_evidence_missing"
            }
            outbox["Item"]["usage_source"] = {"S": "admin"}
            writes.append(
                {
                    "Put": {
                        "TableName": table,
                        "ConditionExpression": "attribute_not_exists(PK)",
                        "Item": encode(
                            {
                                **self.key("RESOLUTION#" + self.attempt),
                                **audit,
                                "month": self.month,
                                "held_nano": self.amount,
                                "cost_nano": cost,
                                "input_tokens": inputs,
                                "output_tokens": outputs,
                                "resolved_at": datetime.now(timezone.utc).isoformat(),
                            }
                        ),
                    }
                }
            )
        client.transact_write_items(TransactItems=writes)
        return Decimal(cost).scaleb(-9)


def integer(value):
    if value != int(value) or value < 0:
        raise ValueError("Invalid ledger integer")
    return int(value)


def restore_hold(row: dict[str, Any]) -> Hold:
    rates = row["price"]
    price = Price(
        version=rates["version"],
        input_nano=integer(rates["input_nano"]),
        output_nano=integer(rates["output_nano"]),
        max_input_tokens=integer(rates["max_input_tokens"]),
    )
    hold = Hold(
        row["team"],
        row["attempt"],
        row["provider"],
        row["model"],
        row["month"],
        integer(row["output_limit"]),
        price,
        row["key_id"],
        row.get("track_key", False),
        row.get("traceparent"),
        row.get("track_delivery", False),
        row.get("authorized_role"),
        row.get("request_id"),
    )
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
        with operation(
            "gateway", "dynamodb.settle", request_id=hold.request_id or hold.attempt
        ) as record:
            cost = await asyncio.to_thread(
                hold.settle,
                request.app.state.dynamo,
                request.state.budget_table,
                inputs,
                outputs,
            )
            if cost is None:
                record["outcome"] = "pending"
    except Exception:
        # A lost transaction response requires a consistent ledger read by recovery.
        request.state.settlement_pending = True
        return
    request.state.actual_cost = cost
    request.state.settlement_pending = cost is None
