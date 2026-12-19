"""Offline release decision. No GitHub writes, tags, rebuilds or AWS calls."""

import json
import re
from datetime import date

from scripts.disposition import PHASES, check_disposition
from scripts.release_checks import bind_runs
from scripts.staging_contract import check_context, check_image, digest, require

GATES = {
    "G0": {"baseline"},
    "G1": {"coverage", "local"},
    "G2": {"security", "sbom"},
    "G3": {"ledger"},
    "G4": {"faults", "ledger"},
    "G5": {"cache"},
    "G6": {"staging", "restore"},
    "G7": {"provenance", "rollback"},
    "G8": {"observability"},
    "G9": {"benchmark", "ledger"},
    "G10": {"documentation", "notes"},
    "G11": {"disposition"},
}
ASSETS = {"manifest", "config", "dashboard"}.union(*GATES.values())


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate manifest field")
    return result


def validate(adapter, target, head):
    """Only produce a decision while holding the shared staging lock."""
    from scripts.staging_operations import LOCK

    with adapter.lock(LOCK):
        return _validate(adapter, target, head)


def _validate(adapter, target, head):
    context = adapter.context()
    check_context(context, target, head, environment="release")
    require(
        context["operation"] == "release" and adapter.main_sha() == head,
        "stale promotion",
    )
    current = adapter.latest_runs(head)
    raw, approved_hash = adapter.approved_manifest()
    require(digest(raw) == approved_hash, "release approval mismatch")
    manifest = json.loads(raw, object_pairs_hook=unique)
    require(
        set(manifest) == {"version", "sha", "image", "runs", "assets", "gates"}
        and manifest["sha"] == head
        and manifest["runs"] == current,
        "stale manifest",
    )
    bind_runs(manifest, current)
    version = manifest["version"]
    require(
        re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version),
        "invalid version",
    )
    require(
        set(manifest["assets"]) == ASSETS and set(manifest["gates"]) == set(GATES),
        "incomplete evidence index",
    )
    candidate, files = adapter.candidate()
    bind_runs(candidate, current)
    ref = check_image(context, target, head, candidate, files, environment="release")
    require(
        ref == manifest["image"] == adapter.resolve(head)
        and candidate["tag_digest"] == digest(files["manifest"]),
        "registry conflict",
    )
    assets = manifest["assets"]
    require(
        set(files) == ASSETS
        and all(files[name] and digest(files[name]) == assets[name] for name in ASSETS),
        "missing or altered evidence",
    )
    closures = adapter.verified_phase_closures(approved_hash)
    require(
        set(closures) == set(PHASES) and all(closures[key] is True for key in PHASES),
        "unverified phase closure",
    )
    disposition = json.loads(files["disposition"], object_pairs_hook=unique)
    observations = adapter.disposition_observations(approved_hash, target)
    archive = adapter.verified_archive(approved_hash)
    require(digest(archive) == disposition["index_digest"], "archive digest mismatch")
    index = json.loads(archive, object_pairs_hook=unique)
    require(
        index["scope"] == "offline-pre-cleanup-v1"
        and index["repository"] == context["repository"]
        and index["pending"] == ["disposition"]
        and index["capture"]["sha"] == head
        and index["capture"]["image"] == ref
        and index["capture"]["runs"] == current
        and index["assets"] == {k: assets[k] for k in ASSETS - {"disposition"}},
        "archive does not match release",
    )
    reviews = manifest["gates"]
    require(adapter.verified_reviews(approved_hash) == reviews, "unverified sign-off")
    for gate, review in reviews.items():
        require(
            review["approved"] is True
            and review["reviewer"].strip()
            and review["sha"] == head
            and review["image"] == ref
            and date.fromisoformat(review["date"]) <= adapter.today()
            and review["evidence"] == {key: assets[key] for key in GATES[gate]},
            f"invalid {gate} sign-off",
        )

    check_disposition(
        disposition,
        observations,
        target,
        head,
        ref,
        adapter.today(),
        index["capture"]["utc"],
        reviews["G11"]["date"],
    )
    tag, existing = adapter.existing_release(version)
    require(tag is None or tag == head, "version tag conflict")
    expected = {**assets, "release.json": approved_hash}
    require(
        (tag is not None or not existing)
        and all(
            name in expected and digest(data) == expected[name]
            for name, data in existing.items()
        ),
        "existing release conflict",
    )
    require(
        adapter.latest_runs(head) == current and adapter.main_sha() == head,
        "checks changed during validation",
    )
    return {
        "manifest_digest": approved_hash,
        "version": version,
        "sha": head,
        "image": ref,
        "create_tag": tag is None,
        "pending": sorted(set(expected) - set(existing)),
    }
