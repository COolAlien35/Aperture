from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts.staging_operator import inspect_plan
from scripts.staging_topics import TOPICS, provision


def test_cleanup_binds_actions_resource_ids_and_ownership():
    target = {
        "account_id": "123456789012",
        "region": "ap-south-1",
        "owner": "fixture",
        "expiry": "2099-01-01T00:00:00Z",
    }
    before = {
        "id": "aperture-staging-ledger",
        "tags_all": {
            "Project": "Aperture",
            "Environment": "staging",
            "Owner": target["owner"],
            "ExpiryDate": target["expiry"],
        },
    }
    address = "aws_dynamodb_table.ledger"
    change = {"actions": ["delete"], "before": before}
    review = target | {
        "operation": "cleanup",
        "changes": {address: before["id"]},
    }
    document = {
        "terraform_version": "1.13.5",
        "applyable": True,
        "complete": True,
        "errored": False,
        "variables": {"staging": {"value": target}},
        "resource_changes": [
            {
                "address": address,
                "mode": "managed",
                "provider_name": "registry.terraform.io/hashicorp/aws",
                "change": change,
            }
        ],
    }
    inspect_plan(document, review)
    change["actions"] = ["delete", "create"]
    with pytest.raises(ValueError, match="only deletes"):
        inspect_plan(document, review)
    change["actions"] = ["delete"]
    before["id"] = "another-ledger"
    with pytest.raises(ValueError, match="approved inventory"):
        inspect_plan(document, review)
    before["tags_all"]["Owner"] = "someone-else"
    with pytest.raises(ValueError, match="ownership"):
        inspect_plan(document, review)


@pytest.mark.asyncio
async def test_topic_operator_checks_existing_topics_without_modifying_them():
    partitions = [{"error_code": 0, "leader": 1, "replicas": [1, 2], "isr": [1, 2]}] * 3
    admin = SimpleNamespace(
        start=AsyncMock(),
        close=AsyncMock(),
        list_topics=AsyncMock(return_value=list(TOPICS)),
        create_topics=AsyncMock(),
        describe_topics=AsyncMock(
            return_value=[{"error_code": 0, "partitions": partitions}]
        ),
        describe_configs=AsyncMock(
            side_effect=lambda requests: [
                SimpleNamespace(
                    resources=[
                        (0, "", 2, requests[0].name, list(requests[0].configs.items()))
                    ]
                )
            ]
        ),
    )
    await provision(admin)
    admin.create_topics.assert_not_awaited()
    admin.close.assert_awaited()
    partitions[0]["isr"] = [1]
    with pytest.raises(ValueError, match="healthy replicated"):
        await provision(admin)
