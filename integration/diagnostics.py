"""Keep only known operation names, outcomes and error classes from Compose logs."""

import json
import re
import sys


def summarize(line):
    service, _, message = line.partition("|")
    if not re.fullmatch(r"[a-z0-9-]+", service.strip()):
        return
    try:
        record = json.loads(message)
    except ValueError:
        error = re.search(r"\b([A-Z][a-zA-Z]*(?:Error|Exception)):", message)
        if error:
            return f"{service.strip()} {error[1]}"
        return
    if not isinstance(record, dict):
        return
    if record.get("operation") in (
        "chat",
        "redis.preflight",
        "dynamodb.reserve",
        "dynamodb.settle",
        "usage.publish",
        "usage.consume",
        "dynamodb.project",
        "anthropic.json",
        "anthropic.stream",
    ) and record.get("outcome") in (
        "success",
        "rejected",
        "error",
        "partial",
        "pending",
    ):
        return f"{service.strip()} {record['operation']} {record['outcome']}"


if __name__ == "__main__":
    for line in sys.stdin:
        summary = summarize(line)
        if summary:
            print(summary)
