"""Check that on-call links and rule fixtures stay in sync."""
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_alert_runbooks_and_fixtures():
    rules = yaml.safe_load((ROOT / "monitoring/alerts.yml").read_text())
    fixtures = yaml.safe_load((ROOT / "monitoring/alerts.test.yml").read_text())
    cases = [case for test in fixtures["tests"] for case in test["alert_rule_test"]]
    alerts = [rule for group in rules["groups"] for rule in group["rules"] if "alert" in rule]
    assert alerts
    for rule in alerts:
        name = rule["alert"]
        path, anchor = rule["annotations"]["runbook"].split("#")
        runbook = (ROOT / path).read_text()
        section = runbook.split("## " + anchor.capitalize() + "\n", 1)
        assert len(section) == 2 and name in section[1].split("\n## ", 1)[0], name
        assert {bool(c["exp_alerts"]) for c in cases if c["alertname"] == name} == {True, False}, name


def test_delivery_rejects_wrong_destination_state_and_runbook():
    import pytest
    from scripts.test_alert_delivery import fixtures, validate

    alerts = fixtures()
    name = "ApertureGatewayScrapesLost"
    item = {**alerts[name], "status": "resolved"}
    body = {"receiver": "on-call", "status": "resolved", "alerts": [item]}
    assert validate("/on-call", body, alerts, "resolved") == name
    with pytest.raises(AssertionError):
        validate("/operations", body, alerts, "resolved")
    with pytest.raises(AssertionError):
        validate("/on-call", body, alerts, "firing")
    item["annotations"] = {}
    with pytest.raises(AssertionError):
        validate("/on-call", body, alerts, "resolved")


def test_alert_drill_uses_only_loopback_webhooks():
    config = yaml.safe_load((ROOT / "monitoring/alertmanager.test.yml").read_text())
    for receiver in config["receivers"]:
        assert receiver == {
            "name": receiver["name"],
            "webhook_configs": [{
                "url": "http://127.0.0.1:19094/" + receiver["name"],
                "send_resolved": True,
            }],
        }
