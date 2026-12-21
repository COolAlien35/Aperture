"""Read-only replay preflight for an isolated, dense usage topic."""

from collections import Counter

from consumer.quarantine import decode_usage
from gateway.models import UsageEvent
from relay.main import payload
from scripts.staging_contract import require


def replay_plan(topic, checkpoint, retained, records, outboxes):
    """Validate every record in trusted [start, stop) windows before replay.

    Both maps use integer partitions. Checkpoints come from the backup drill,
    never from the current consumer group's potentially newer offsets.
    """
    require(
        isinstance(topic, str)
        and topic
        and checkpoint
        and checkpoint.keys() == retained.keys(),
        "partition inventory mismatch",
    )
    expected = {}
    for row in outboxes:
        identity = (row["team_id"], row["attempt_id"])
        require(
            row["state"] == "sent"
            and identity not in expected
            and row["PK"] == "TEAM#" + identity[0]
            and row["SK"] == "OUTBOX#" + identity[1],
            "invalid restored outbox",
        )
        expected[identity] = row
    require(expected, "empty restored outbox inventory")
    cursors = {}
    for partition, (start, stop) in checkpoint.items():
        low, high = retained[partition]
        require(
            all(type(n) is int and n >= 0 for n in (partition, start, stop, low, high))
            and low <= start <= stop <= high,
            "unsafe offset window",
        )
        cursors[partition] = start

    seen = Counter()
    for message in records:
        p = message.partition
        require(
            message.topic == topic
            and type(p) is int
            and p in cursors
            and type(message.offset) is int
            and message.offset == cursors[p]
            and message.offset < checkpoint[p][1],
            "unexpected replay record",
        )
        event = decode_usage(message.value)
        identity = (event.team_id, event.attempt_id or event.request_id)
        require(
            identity in expected
            and message.key == event.team_id.encode()
            and event == UsageEvent.model_validate(payload(expected[identity])),
            "record differs from restored outbox",
        )
        seen[identity] += 1
        cursors[p] += 1
    require(
        all(cursors[p] == stop for p, (_, stop) in checkpoint.items()),
        "incomplete replay range",
    )
    require(seen.keys() == expected.keys(), "missing settlement in replay")
    return dict(
        windows=dict(checkpoint),
        records=sum(seen.values()),
        settlements=len(seen),
        duplicates=sum(seen.values()) - len(seen),
    )
