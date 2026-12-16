"""Resolve one flagged attempt using independently verified billing evidence."""

from typing import Literal

from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from gateway.auth.rbac import Role
from gateway.budget.ledger import encode, key_role_check, restore_hold


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    decision: Literal["confirmed_no_charge", "verified_usage"]
    evidence_ref: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,95}$")
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)

    @model_validator(mode="after")
    def check_decision(self):
        zero = self.input_tokens == self.output_tokens == 0
        if zero != (self.decision == "confirmed_no_charge"):
            raise ValueError("Token counts must agree with the billing decision")
        return self


def resolve(client, table, team, attempt, actor, decision, *, enforce_actor=False):
    key = encode({"PK": "TEAM#" + team, "SK": "ATTEMPT#" + attempt})
    result = client.get_item(TableName=table, Key=key, ConsistentRead=True)
    if "Item" not in result:
        raise HTTPException(404, "Attempt unavailable")
    decoder = TypeDeserializer()
    row = {k: decoder.deserialize(v) for k, v in result["Item"].items()}
    if row.get("state") != "held" or row.get("reason") != "provider_evidence_missing":
        raise HTTPException(409, "Attempt is not awaiting review")
    hold = restore_hold(row)
    inputs, outputs = decision.input_tokens, decision.output_tokens
    if inputs > hold.price.max_input_tokens or outputs > hold.output_limit:
        raise HTTPException(422, "Counts exceed the reserved bounds")
    audit = {
        "actor_key_id": actor,
        "decision": decision.decision,
        "evidence_ref": decision.evidence_ref,
    }
    try:
        actor_check = (
            key_role_check(table, team, actor, Role.ADMIN) if enforce_actor else None
        )
        hold.commit_settlement(client, table, inputs, outputs, audit, actor_check)
    except ClientError as exc:
        reasons = exc.response.get("CancellationReasons") or []
        if any(r.get("Code") == "ConditionalCheckFailed" for r in reasons):
            raise HTTPException(409, "Resolution conflicts with ledger state") from None
        raise
    return {
        "attempt_id": attempt,
        "state": "settled",
        "cost_nano": hold.price.charge(inputs, outputs),
    }
