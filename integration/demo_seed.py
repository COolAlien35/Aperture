"""Create credentials and reporting fixtures in the disposable demo."""

import json
import os
from datetime import datetime, timezone

import boto3

from gateway.auth.key_management import lookup_id
from gateway.auth.rbac import Role
from gateway.budget.ledger import Hold, Price
from gateway.models import UsageEvent
from probe import KAFKA_BROKER
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.virtual_key import issue

TEAM = "demo-team"


def main():
    if (
        os.environ.get("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit("Requires the disposable demo network")
    now = datetime.now(timezone.utc)
    month = now.strftime("%Y-%m")
    table = get_dynamodb_client().Table(TABLE_NAME)
    table.put_item(
        Item={
            "PK": "TEAM#" + TEAM,
            "SK": "BUDGET#" + month,
            "available_nano": 1_000_000_000,
        },
        ConditionExpression="attribute_not_exists(PK)",
    )
    admin = issue(table, TEAM, Role.ADMIN)
    lead = issue(table, TEAM, Role.TEAM_LEAD)
    developer = issue(table, TEAM, Role.DEVELOPER)
    outside = issue(table, "demo-other", Role.ADMIN)
    operator = lookup_id(admin)
    client = boto3.client("dynamodb", endpoint_url=os.environ["DYNAMODB_ENDPOINT"])
    price = Price(version="fixture", input_nano=2, output_nano=7, max_input_tokens=100)
    Hold(
        TEAM,
        "demo-reserved",
        "anthropic",
        "claude-sonnet-4-6",
        month,
        10,
        price,
        operator,
    ).reserve(client, TABLE_NAME)
    with table.batch_writer() as writer:
        for index in range(26):
            occurred = now.replace(
                day=1, hour=0, minute=0, second=index, microsecond=0
            ).isoformat()
            event = UsageEvent(
                request_id=f"sample-{index:02}",
                team_id=TEAM,
                key_id=operator,
                model="gpt-4o-mini" if index % 2 else "gpt-4o",
                timestamp=occurred,
                prompt_tokens=10,
                completion_tokens=3,
            )
            writer.put_item(Item=event.to_dynamodb_usage_item())
    print(
        json.dumps(
            {
                "admin": admin,
                "lead": lead,
                "developer": developer,
                "outside": outside,
                "outsideId": lookup_id(outside),
                "month": month,
            }
        )
    )


if __name__ == "__main__":
    main()
