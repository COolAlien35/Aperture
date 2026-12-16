"""Virtual keys use 256 random bits and a one-way, versioned lookup identifier."""

import asyncio
import hashlib
import re
import secrets
import time

KEY_PREFIX = "sk-gw-"
KEY_FORMAT = re.compile(r"sk-gw-[0-9a-f]{64}")


def generate_virtual_key() -> str:
    return KEY_PREFIX + secrets.token_hex(32)


def lookup_id(token: str) -> str:
    if not KEY_FORMAT.fullmatch(token):
        raise ValueError("Invalid virtual key format")
    return "v1-" + hashlib.sha256(token.encode("ascii")).hexdigest()


async def get_key_metadata(redis_client, dynamodb_client, table_name, key_id):
    if not KEY_FORMAT.fullmatch(key_id):
        return None
    identifier = lookup_id(key_id)
    result = await asyncio.to_thread(
        dynamodb_client.get_item,
        TableName=table_name,
        Key={"PK": {"S": "KEY#" + identifier}, "SK": {"S": "METADATA"}},
        ConsistentRead=True,
    )
    item = result.get("Item", {})
    status = item.get("status", {}).get("S")
    active = item.get("is_active", {}).get("BOOL")
    if status not in (None, "active") or active is False:
        return None
    if status != "active" and active is not True:
        return None
    if "expires_at_epoch" in item:
        try:
            if int(item["expires_at_epoch"]["N"]) <= int(time.time()):
                return None
        except (KeyError, TypeError, ValueError):
            return None
    return {
        "key_id": identifier,
        "monthly_limit_nano": int(item["monthly_limit_nano"]["N"])
        if "monthly_limit_nano" in item
        else None,
        "team_id": item.get("team_id", {}).get("S"),
        "role": item.get("role", {}).get("S"),
        "status": "active",
    }
