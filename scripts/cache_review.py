"""Prepare a label-free P11 worksheet and compare an independent response."""

import argparse
import hashlib
import json
from pathlib import Path

from scripts.cache_sweep import CORPUS
from scripts.release_contract import unique
from scripts.staging_contract import require

REVIEWER = "oki-dokii"
PROTOCOL = dict(
    threshold="0.94",
    minimum_precision="0.98",
    minimum_semantic_hits=1,
    maximum_isolation_violations=0,
)


def prepare():
    raw = CORPUS.read_bytes()
    groups = json.loads(raw)
    answers = {}
    pairs = {}
    for split in ("tuning", "evaluation"):
        for index, (seed, query, expected, *scope) in enumerate(groups[split]):
            require(
                type(expected) is bool and scope in ([], ["other"]),
                "invalid corpus row",
            )
            item = dict(seed=seed, query=query, same_tenant=not scope)
            identity = hashlib.sha256(
                json.dumps([split, index, item], sort_keys=True).encode()
            ).hexdigest()[:16]
            require(identity not in pairs, "duplicate pair ID")
            pairs[identity] = dict(**item, reuse=None)
            answers[identity] = expected
    return dict(
        corpus_sha256=hashlib.sha256(raw).hexdigest(),
        protocol=PROTOCOL.copy(),
        reviewer="",
        protocol_reviewer="",
        accept_protocol=None,
        pairs=dict(sorted(pairs.items())),
    ), answers


def compare(response):
    template, answers = prepare()
    require(
        isinstance(response, dict) and response.keys() == template.keys(),
        "wrong worksheet fields",
    )
    require(
        response["corpus_sha256"] == template["corpus_sha256"]
        and json.dumps(response["protocol"], sort_keys=True)
        == json.dumps(template["protocol"], sort_keys=True),
        "corpus or protocol changed",
    )
    reviewer = response["reviewer"]
    require(
        isinstance(reviewer, str)
        and reviewer.strip().removeprefix("@").lower() == REVIEWER
        and isinstance(response["protocol_reviewer"], str)
        and response["protocol_reviewer"].strip().removeprefix("@").lower()
        == "coolalien35"
        and type(response["accept_protocol"]) is bool,
        "expected labels from oki-dokii and a protocol decision from COolAlien35",
    )
    pairs = response["pairs"]
    require(
        isinstance(pairs, dict) and pairs.keys() == answers.keys(),
        "wrong pair inventory",
    )
    differences = []
    for identity, expected in answers.items():
        row = pairs[identity]
        require(
            isinstance(row, dict)
            and type(row.get("reuse")) is bool
            and type(row.get("same_tenant")) is bool
            and row == template["pairs"][identity] | {"reuse": row["reuse"]},
            "incomplete or altered pair",
        )
        if row["reuse"] != expected:
            differences.append(identity)
    return dict(
        pairs=len(pairs),
        disagreements=sorted(differences),
        protocol_accepted=response["accept_protocol"],
        independence_verified=False,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "compare"])
    parser.add_argument("worksheet", type=Path)
    args = parser.parse_args(argv)
    if args.action == "prepare":
        with args.worksheet.open("x", encoding="utf-8") as out:
            json.dump(prepare()[0], out, indent=2)
            out.write("\n")
        return 0
    result = compare(json.loads(args.worksheet.read_bytes(), object_pairs_hook=unique))
    print(json.dumps(result, indent=2))
    return int(bool(result["disagreements"]) or not result["protocol_accepted"])


if __name__ == "__main__":
    raise SystemExit(main())
