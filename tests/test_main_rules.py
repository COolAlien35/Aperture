import json
import pytest
from scripts import main_rules as rules


def test_proposal_is_read_only(monkeypatch, capsys):
    def unexpected(*args):
        pytest.fail("unexpected network call")

    monkeypatch.setattr(rules, "github", unexpected)
    assert rules.main(["--proposal"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["conditions"]["ref_name"] == {
        "include": ["refs/heads/main"],
        "exclude": [],
    }
    assert plan["bypass_actors"] == []
    assert not rules.blockers(plan["rules"])
    assert len(rules.CHECKS) == 6


@pytest.mark.parametrize(
    "kind", ["non_fast_forward", "deletion", "pull_request", "required_status_checks"]
)
def test_missing_rule(kind):
    assert rules.blockers([r for r in rules.proposal()["rules"] if r["type"] != kind])


@pytest.mark.parametrize("context", rules.CHECKS)
def test_spoofed_check_source(context):
    plan = rules.proposal()["rules"]
    checks = plan[-1]["parameters"]["required_status_checks"]
    next(c for c in checks if c["context"] == context)["integration_id"] = None
    assert rules.blockers(plan) == [f"missing GitHub Actions check {context}"]


@pytest.mark.parametrize(
    "field",
    [
        "required_approving_review_count",
        "dismiss_stale_reviews_on_push",
        "require_code_owner_review",
        "strict_required_status_checks_policy",
    ],
)
def test_incomplete_review(field):
    plan = rules.proposal()["rules"]
    for rule in plan:
        if field in rule.get("parameters", {}):
            rule["parameters"][field] = False
    assert rules.blockers(plan)
