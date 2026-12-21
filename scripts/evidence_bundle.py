"""Index and recheck a sanitized pre-cleanup directory without network access."""

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from scripts.check_staging import REPOSITORY
from scripts.release_checks import bind_runs
from scripts.release_contract import ASSETS, GATES, unique
from scripts.staging_contract import digest, require

REQUIRED = ASSETS - {"disposition"}
IMAGE = r"[0-9]{12}\.dkr\.ecr\.[a-z]{2}-[a-z]+-[0-9]+\.amazonaws\.com/[a-z0-9_-]+(?:/[a-z0-9_-]+)*@sha256:[0-9a-f]{64}"


def checksum(path):
    require(path.stat().st_size > 0, f"empty asset {path.name}")
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def read_object(path):
    data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    require(isinstance(data, dict), "expected JSON object")
    return data


def metadata(root, sha, image, expected_runs):
    info = read_object(root / "capture.json")
    require(
        set(info) == {"sha", "image", "runs", "operator", "utc", "environment"},
        "unexpected capture fields",
    )
    require(info["sha"] == sha and re.fullmatch("[a-f0-9]{40}", sha), "wrong revision")
    require(info["image"] == image and re.fullmatch(IMAGE, image), "wrong image")
    for key in ("operator", "environment"):
        require(
            re.fullmatch("[A-Za-z0-9_.-]{1,80}", info[key]), "invalid capture label"
        )
    datetime.strptime(info["utc"], "%Y-%m-%dT%H:%M:%SZ")
    runs = info["runs"]
    bind_runs(info, expected_runs)
    bind_runs({"runs": expected_runs}, runs)
    for run in runs.values():
        require(
            set(run) == {"workflow_id", "id", "attempt"}, "unexpected workflow fields"
        )
    for field in ("workflow_id", "id"):
        require(
            runs["CI"][field] != runs["Security"][field], "duplicate workflow identity"
        )
    return info


def build(root, sha, image, expected_runs):
    require(root.is_dir() and not root.is_symlink(), "invalid bundle root")
    entries = list(root.iterdir())
    require(
        {p.name for p in entries} == REQUIRED | {"capture.json"},
        "unexpected or missing evidence",
    )
    require(
        all(not p.is_symlink() and p.is_file() for p in entries), "regular files only"
    )
    info = metadata(root, sha, image, expected_runs)
    assets = {name: checksum(root / name) for name in sorted(REQUIRED)}
    require(image.endswith("@" + assets["manifest"]), "manifest digest mismatch")
    manifest = read_object(root / "manifest")
    require(
        manifest["schemaVersion"] == 2
        and isinstance(manifest["layers"], list)
        and manifest["layers"]
        and manifest["config"]["digest"] == assets["config"],
        "invalid image manifest",
    )
    config = read_object(root / "config")
    require(
        config["os"] == "linux"
        and config["architecture"] == "amd64"
        and config["config"]["Labels"]["org.opencontainers.image.revision"] == sha,
        "wrong image build",
    )
    index = {
        "scope": "offline-pre-cleanup-v1",
        "repository": REPOSITORY,
        "capture": info,
        "capture_digest": checksum(root / "capture.json"),
        "assets": assets,
        "pending": ["disposition"],
        "gate_inputs": {
            gate: sorted(names & REQUIRED) for gate, names in GATES.items()
        },
    }
    return (json.dumps(index, sort_keys=True, indent=2) + "\n").encode()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "verify"))
    parser.add_argument("root", type=Path)
    parser.add_argument("index", type=Path)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--expected")
    args = parser.parse_args(argv)
    try:
        require(
            args.index.resolve().parent != args.root.resolve(),
            "store index outside bundle",
        )
        trusted = read_object(args.runs)
        require(
            set(trusted) == {"sha", "runs"} and trusted["sha"] == args.sha,
            "wrong checks revision",
        )
        data = build(args.root, args.sha, args.image, trusted["runs"])
        if args.mode == "prepare":
            require(args.expected is None, "expected digest only for verification")
            with args.index.open("xb") as stream:
                stream.write(data)
        else:
            require(
                args.expected == digest(data),
                "independent digest missing or mismatched",
            )
            require(
                not args.index.is_symlink()
                and args.index.is_file()
                and args.index.read_bytes() == data,
                "changed index",
            )
        print(
            f"Offline pre-cleanup index {digest(data)}. Disposition and approvals pending."
        )
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
