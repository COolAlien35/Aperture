"""Synthetic main pushes, candidate files and independently supplied approvals."""

from contextlib import nullcontext
import copy
import json
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from scripts.disposition import PHASES
from scripts.check_staging import REPOSITORY
from scripts.release_checks import FAULTS, JOBS, WORKFLOWS, latest_runs
from scripts.release_contract import ASSETS, GATES, validate
from scripts.staging_contract import digest
from tests.test_staging_contract import HEAD, RUNS, TARGET, rehearsal as rehearsal


@pytest.fixture
def pages():
    replies = {}
    passed = dict(conclusion="success", status="completed")
    for name, filename in WORKFLOWS.items():
        ids = RUNS[name]
        prefix = f"actions/workflows/{filename}"
        path = ".github/workflows/" + filename
        replies[prefix] = dict(id=ids["workflow_id"], path=path, state="active")
        run = dict(
            **passed,
            id=ids["id"],
            workflow_id=ids["workflow_id"],
            path=path,
            run_attempt=1,
            repository={"full_name": REPOSITORY},
            event="push",
            head_sha=HEAD,
            head_branch="main",
        )
        replies[f"{prefix}/runs?branch=main&event=push&head_sha={HEAD}&per_page=1"] = {
            "workflow_runs": [run]
        }
        jobs = [
            dict(
                **passed,
                name=job,
                run_id=ids["id"],
                run_attempt=1,
                head_sha=HEAD,
                steps=[dict(**passed, name=step) for step in FAULTS]
                if job == "Isolated settlement integration"
                else [],
            )
            for job in JOBS[name]
        ]
        replies[f"actions/runs/{ids['id']}/attempts/1/jobs?per_page=100"] = dict(
            jobs=jobs, total_count=len(jobs)
        )
    return replies


def test_required_names_match_current_workflows(pages):
    assert latest_runs(HEAD, pages.__getitem__) == RUNS
    for name, filename in WORKFLOWS.items():
        jobs = yaml.load(
            (Path(".github/workflows") / filename).read_text(), Loader=yaml.BaseLoader
        )["jobs"]
        expected = set()
        for key, job in jobs.items():
            if key == "codeql":
                continue  # Only the publishing matrix is active on main pushes.
            matrix = job.get("strategy", {}).get("matrix", {})
            if matrix:
                ((field, variants),) = matrix.items()
                for value in variants:
                    expected.add(
                        job["name"].replace("${{ matrix." + field + " }}", value)
                    )
            else:
                expected.add(job["name"])
        assert expected == JOBS[name]
        if name == "CI":
            composite = yaml.safe_load(
                Path(".github/actions/runtime-integration/action.yml").read_text()
            )["runs"]["steps"]
            assert FAULTS == {
                s["name"]
                for s in composite
                if s.get("if") == "env.FULL_FAULTS == 'true'"
            } | {
                "Remove disposable stack and volumes",
                "Save sanitized integration evidence",
            }
            assert (
                jobs["integration"]["steps"][1]["name"] == "Verify runtime integration"
            )


def test_main_checks_require_successful_shared_runtime_action(pages):
    ci = RUNS["CI"]
    jobs = pages[f"actions/runs/{ci['id']}/attempts/{ci['attempt']}/jobs?per_page=100"][
        "jobs"
    ]
    integration = next(
        job for job in jobs if job["name"] == "Isolated settlement integration"
    )
    integration["steps"] = [
        {"name": name, "status": "completed", "conclusion": "success"}
        for name in (
            "Verify runtime integration",
            "Save sanitized integration evidence",
        )
    ]
    assert latest_runs(HEAD, pages.__getitem__) == RUNS
    integration["steps"][0]["conclusion"] = "failure"
    with pytest.raises(ValueError, match="Verify runtime integration"):
        latest_runs(HEAD, pages.__getitem__)


@pytest.mark.parametrize(
    "key,value",
    [
        ("path", "other.yml"),
        ("workflow_id", 99),
        ("head_sha", "b" * 40),
        ("event", "pull_request"),
        ("head_branch", "feature"),
        ("repository", {"full_name": "fork/Aperture"}),
        ("status", "in_progress"),
        ("conclusion", "cancelled"),
        ("run_attempt", False),
    ],
)
def test_untrusted_runs(pages, key, value):
    run = next(reply for reply in pages.values() if "workflow_runs" in reply)[
        "workflow_runs"
    ][0]
    run[key] = value
    with pytest.raises(ValueError):
        latest_runs(HEAD, pages.__getitem__)


def test_reject_incomplete_jobs_or_faults(pages):
    for page in pages.values():
        if "jobs" not in page:
            continue
        for job in page["jobs"]:
            for row in [job, *job["steps"]]:
                row["conclusion"] = "skipped"
                with pytest.raises(ValueError):
                    latest_runs(HEAD, pages.__getitem__)
                row["conclusion"] = "success"
        page["jobs"][0]["run_attempt"] = 2
        with pytest.raises(ValueError):
            latest_runs(HEAD, pages.__getitem__)
        page["jobs"][0]["run_attempt"] = 1
        page["total_count"] += 1
        with pytest.raises(ValueError):
            latest_runs(HEAD, pages.__getitem__)
        page["total_count"] -= 1


@pytest.fixture
def promotion(rehearsal):
    context, _, _, candidate, files = rehearsal
    context.update(environment="release", operation="release")
    files.update({name: name.encode() for name in ASSETS - files.keys()})
    image = candidate["registry_ref"]
    candidate["tag_digest"] = digest(files["manifest"])
    index = dict(
        scope="offline-pre-cleanup-v1",
        repository=REPOSITORY,
        pending=["disposition"],
        capture=dict(sha=HEAD, image=image, runs=RUNS, utc="2026-12-17T10:00:00Z"),
        assets={k: digest(v) for k, v in files.items() if k != "disposition"},
    )
    archive = json.dumps(index).encode()
    disposition = dict(
        sha=HEAD,
        image=image,
        account=TARGET.account,
        region=TARGET.region,
        index_digest=digest(archive),
        started_utc="2026-12-17T11:00:00Z",
        finished_utc="2026-12-17T11:15:00Z",
        removed=["gateway"],
        retained={
            "backup": dict(
                owner="ops", monthly_budget_usd_cents=200, review_date="2027-01-01"
            )
        },
        billing_owner="ops",
        billing_review="2026-12-23",
        posted_cost_usd_cents=100,
    )
    files["disposition"] = json.dumps(disposition).encode()
    assets = {key: digest(data) for key, data in files.items()}
    gates = {
        key: dict(
            approved=True,
            reviewer="fixture",
            sha=HEAD,
            image=image,
            date="2026-12-17",
            evidence={name: assets[name] for name in GATES[key]},
        )
        for key in GATES
    }
    manifest = dict(
        version="v1.0.0",
        sha=HEAD,
        image=image,
        runs=copy.deepcopy(RUNS),
        assets=assets,
        gates=gates,
    )
    adapter = Mock()
    adapter.verified_phase_closures.return_value = dict.fromkeys(PHASES, True)
    adapter.verified_archive.return_value = archive
    adapter.disposition_observations.return_value = dict(
        index_digest=digest(archive),
        before=["gateway", "backup"],
        after=["backup"],
        approved_removals=["gateway"],
        approved_retention=disposition["retained"],
        posted_cost_usd_cents=100,
    )
    adapter.lock.side_effect = (
        lambda key: nullcontext() if key == "aperture-staging-mutations" else None
    )
    adapter.main_sha.return_value = HEAD
    adapter.today.return_value = date(2026, 12, 18)
    adapter.context.return_value = context
    adapter.latest_runs.return_value = RUNS
    adapter.candidate.return_value = candidate, files
    adapter.verified_reviews.return_value = copy.deepcopy(gates)
    adapter.resolve.return_value = image
    adapter.existing_release.return_value = None, {}

    def approved():
        data = json.dumps(manifest).encode()
        return data, digest(data)

    adapter.approved_manifest.side_effect = approved
    return adapter, manifest, files


def test_new_release_partial_retry_and_complete_retry(promotion):
    adapter, manifest, files = promotion
    decision = validate(adapter, TARGET, HEAD)
    assert decision["create_tag"] and set(decision["pending"]) == ASSETS | {
        "release.json"
    }
    adapter.existing_release.return_value = HEAD, {"notes": files["notes"]}
    retry = validate(adapter, TARGET, HEAD)
    assert not retry["create_tag"] and "notes" not in retry["pending"]
    adapter.existing_release.return_value = (
        HEAD,
        files | {"release.json": adapter.approved_manifest()[0]},
    )
    assert validate(adapter, TARGET, HEAD)["pending"] == []
    adapter.publish.assert_not_called()


@pytest.mark.parametrize("asset", sorted(ASSETS))
def test_missing_or_modified_assets(promotion, asset):
    adapter, _, files = promotion
    files[asset] += b"modified"
    with pytest.raises(ValueError):
        validate(adapter, TARGET, HEAD)
    del files[asset]
    with pytest.raises((ValueError, KeyError)):
        validate(adapter, TARGET, HEAD)


@pytest.mark.parametrize(
    "problem",
    [
        "tag",
        "bytes",
        "extra",
        "orphan",
        "registry",
        "rerun",
        "approval",
        "gate",
        "review",
        "version",
        "source",
        "environment",
        "duplicate",
        "stale",
    ],
)
def test_block_publication(promotion, problem):
    adapter, manifest, _ = promotion
    if problem == "tag":
        adapter.existing_release.return_value = "b" * 40, {}
    elif problem == "bytes":
        adapter.existing_release.return_value = HEAD, {"notes": b"wrong"}
    elif problem == "extra":
        adapter.existing_release.return_value = HEAD, {"extra": b"unreviewed"}
    elif problem == "orphan":
        adapter.existing_release.return_value = None, {"notes": b"notes"}
    elif problem == "registry":
        adapter.resolve.return_value = "different"
    elif problem == "rerun":
        adapter.latest_runs.side_effect = [RUNS, {}]
    elif problem in ("approval", "duplicate"):
        raw = adapter.approved_manifest()[0]
        if problem == "duplicate":
            raw = b'{"version":"v1.0.1",' + raw[1:]
        adapter.approved_manifest.side_effect = None
        adapter.approved_manifest.return_value = (
            raw,
            digest(raw) if problem == "duplicate" else digest(b"other"),
        )
    elif problem == "gate":
        del manifest["gates"]["G11"]
    elif problem == "review":
        adapter.verified_reviews.return_value["G1"]["approved"] = False
    elif problem == "version":
        manifest["version"] = "latest"
    elif problem == "source":
        manifest["sha"] = "c" * 40
    elif problem == "environment":
        adapter.context.return_value["environment"] = "staging"
    elif problem == "stale":
        manifest["runs"]["Security"]["attempt"] = 2
    with pytest.raises(ValueError):
        validate(adapter, TARGET, HEAD)
    adapter.publish.assert_not_called()


@pytest.mark.parametrize("gate", sorted(GATES))
def test_even_verified_reviews_require_gate_specific_evidence(promotion, gate):
    adapter, manifest, _ = promotion
    manifest["gates"][gate]["evidence"] = {"dashboard": manifest["assets"]["dashboard"]}
    adapter.verified_reviews.return_value = copy.deepcopy(manifest["gates"])
    with pytest.raises(ValueError, match="sign-off"):
        validate(adapter, TARGET, HEAD)


@pytest.mark.parametrize(
    "key,value",
    [
        ("reviewer", " "),
        ("approved", False),
        ("date", "2027-01-01"),
        ("sha", "d" * 40),
        ("image", "wrong"),
    ],
)
def test_invalid_gate_metadata(promotion, key, value):
    adapter, manifest, _ = promotion
    manifest["gates"]["G0"][key] = value
    adapter.verified_reviews.return_value = copy.deepcopy(manifest["gates"])
    with pytest.raises(ValueError, match="sign-off"):
        validate(adapter, TARGET, HEAD)


def test_live_audit_rechecks_protection_and_current_head(pages):
    from scripts.release_checks import audit

    branch = dict(name="main", protected=True, commit={"sha": HEAD})
    pages["branches/main"] = branch
    assert audit(pages.__getitem__) == dict(sha=HEAD, runs=RUNS)
    for change in (dict(protected=False), dict(commit={"sha": "a" * 39 + "b"})):
        snapshots = iter([branch, branch | change])
        with pytest.raises(ValueError):
            audit(lambda key: next(snapshots) if key == "branches/main" else pages[key])
    with pytest.raises(ValueError):
        audit(
            lambda key: branch | {"protected": False}
            if key == "branches/main"
            else pages[key]
        )


@pytest.mark.parametrize("phase", PHASES)
def test_open_phase_blocks_release(promotion, phase):
    adapter, _, _ = promotion
    adapter.verified_phase_closures.return_value[phase] = False
    with pytest.raises(ValueError, match="phase closure"):
        validate(adapter, TARGET, HEAD)


def replace_disposition(promotion, record):
    """Update every checksum and signature fixture so semantic checks must reject it."""
    adapter, manifest, files = promotion
    files["disposition"] = json.dumps(record).encode()
    checksum = digest(files["disposition"])
    manifest["assets"]["disposition"] = checksum
    manifest["gates"]["G11"]["evidence"]["disposition"] = checksum
    adapter.verified_reviews.return_value = copy.deepcopy(manifest["gates"])


@pytest.mark.parametrize(
    "change",
    [
        {"account": "000000000000"},
        {"region": "us-east-1"},
        {"sha": "b" * 40},
        {"image": "other"},
        {"removed": ["gateway", "gateway"]},
        {"removed": []},
        {"removed": ["backup"]},
        {"finished_utc": "2026-12-16T11:00:00Z"},
        {"started_utc": "2026-12-17T09:00:00Z"},
        {"finished_utc": "2026-12-18T12:00:00Z"},
        {"billing_owner": " "},
        {"billing_review": "2026-12-18"},
        {"posted_cost_usd_cents": False},
        {"posted_cost_usd_cents": 101},
        {"retained": {}},
        {"index_digest": digest(b"other")},
    ],
)
def test_rehashed_invalid_disposition(promotion, change):
    adapter, _, files = promotion
    replace_disposition(promotion, json.loads(files["disposition"]) | change)
    with pytest.raises(ValueError):
        validate(adapter, TARGET, HEAD)


@pytest.mark.parametrize(
    "problem", ["unexpected", "unapproved", "missing", "archive", "ledger", "rerun"]
)
def test_inconsistent_external_observations(promotion, problem):
    adapter, _, files = promotion
    observations = adapter.disposition_observations.return_value
    if problem == "unexpected":
        observations["after"].append("unlisted")
    elif problem == "unapproved":
        observations["approved_retention"]["backup"]["monthly_budget_usd_cents"] = 1
    elif problem == "missing":
        observations["before"].append("missing")
    elif problem == "archive":
        adapter.verified_archive.return_value += b" "
    else:
        index = json.loads(adapter.verified_archive.return_value)
        if problem == "ledger":
            index["assets"]["ledger"] = digest(b"other")
        else:
            index["capture"]["runs"]["CI"]["attempt"] += 1
        raw = json.dumps(index).encode()
        adapter.verified_archive.return_value = raw
        observations["index_digest"] = digest(raw)
        replace_disposition(
            promotion, json.loads(files["disposition"]) | {"index_digest": digest(raw)}
        )
    with pytest.raises(ValueError):
        validate(adapter, TARGET, HEAD)


@pytest.mark.parametrize(
    "change",
    [
        {"monthly_budget_usd_cents": -1},
        {"monthly_budget_usd_cents": True},
        {"review_date": "2026-12-17"},
        {"owner": " "},
    ],
)
def test_incomplete_retention_even_when_approved(promotion, change):
    adapter, _, files = promotion
    report = json.loads(files["disposition"])
    report["retained"]["backup"].update(change)
    adapter.disposition_observations.return_value["approved_retention"] = report[
        "retained"
    ]
    replace_disposition(promotion, report)
    with pytest.raises(ValueError, match="retention policy"):
        validate(adapter, TARGET, HEAD)


def test_complete_removal_still_requires_billing_review(promotion):
    adapter, _, files = promotion
    report = json.loads(files["disposition"])
    report.update(removed=["gateway", "backup"], retained={})
    adapter.disposition_observations.return_value.update(
        after=[], approved_removals=report["removed"], approved_retention={}
    )
    replace_disposition(promotion, report)
    assert validate(adapter, TARGET, HEAD)["create_tag"]
    del report["billing_review"]
    replace_disposition(promotion, report)
    with pytest.raises(ValueError, match="disposition fields"):
        validate(adapter, TARGET, HEAD)


def test_tracker_inventory():
    from scripts.disposition import tracker_review

    text = Path("docs/APERTURE_EXECUTION_TRACKER.md").read_text()
    tracker_review(text, GATES)
    with pytest.raises(ValueError, match="tracker rows"):
        tracker_review(text + "\n- [x] G0 duplicate", GATES)
    with pytest.raises(ValueError, match="tracker rows"):
        tracker_review(text.replace("**Close P17**", ""), GATES)
    assert not tracker_review(text.replace("- [ ]", "- [x]"), GATES)
    assert tracker_review(text.replace("- [x]", "- [ ]"), GATES) == [*PHASES, *GATES]


@pytest.mark.parametrize("field", ["budget", "cost"])
def test_boolean_observations_cannot_approve_one_cent(promotion, field):
    adapter, _, files = promotion
    report = json.loads(files["disposition"])
    observed = adapter.disposition_observations.return_value
    if field == "budget":
        report["retained"]["backup"]["monthly_budget_usd_cents"] = 1
        observed["approved_retention"]["backup"]["monthly_budget_usd_cents"] = True
    else:
        report["posted_cost_usd_cents"] = 1
        observed["posted_cost_usd_cents"] = True
    replace_disposition(promotion, report)
    with pytest.raises(ValueError, match="retention policy|billing evidence"):
        validate(adapter, TARGET, HEAD)
