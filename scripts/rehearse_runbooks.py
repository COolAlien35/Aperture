"""Run the P17 offline checks. No deployment or remote endpoints required."""

from collections import defaultdict
import json
import sys
import time

import pytest

DRILLS = {
    "stuck_hold": (
        "ledger::recovery_after_interrupted_settlement",
        "ledger::unconfirmed_hold_is_flagged_and_can_receive_late_usage",
    ),
    "ledger_mismatch": ("ledger::independent_ledger_audit",),
    "dlq": (
        "quarantine::commit_follows_sanitized_quarantine_ack",
        "quarantine::unacknowledged_quarantine_and_revocation_cannot_skip_records",
        "quarantine::operator_replay_uses_verified_original_bytes",
        "consumer_projection::projection_and_replay",
    ),
    "provider_outage": (
        "shared_breaker::one_probe_and_fenced_completion",
        "shared_breaker::redis_outage_blocks_dispatch",
    ),
    "leaked_key": (
        "key_admin::admin_lifecycle",
        "key_admin::legacy_credential_replacement_and_forward_rotation",
    ),
    "excessive_cost": (
        "ledger::over_bound_evidence_freezes_new_admission_and_survives_recovery",
        "ledger::contending_holds",
    ),
    "broken_deploy": (
        "staging_contract::failed_rollout_always_fails_and_attempts_restore",
    ),
}
CASES = {
    "tests/test_" + test.replace("::", ".py::test_"): drill
    for drill, tests in DRILLS.items()
    for test in tests
}


class Results:
    def __init__(self):
        self.passed = set()
        self.incomplete = set()
        self.seconds = defaultdict(float)

    def pytest_runtest_logreport(self, report):
        if report.when != "call" and report.passed:
            return
        if not report.passed or hasattr(report, "wasxfail"):
            self.incomplete.add(report.nodeid)
            return
        self.passed.add(report.nodeid)
        self.seconds[CASES[report.nodeid.split("[", 1)[0]]] += report.duration

    def summary(self):
        covered = {node.split("[", 1)[0] for node in self.passed}
        if self.incomplete or covered != CASES.keys():
            raise ValueError(
                "Incomplete rehearsal. Check skips, failures and test selection."
            )
        return {
            drill: {
                "passed": sum(
                    CASES[node.split("[", 1)[0]] == drill for node in self.passed
                ),
                "call_ms": round(self.seconds[drill] * 1000, 3),
            }
            for drill in DRILLS
        }


def main():
    results = Results()
    start = time.monotonic()
    code = pytest.main(["-q", "-rs", *CASES], plugins=[results])
    if code:
        return code
    try:
        drills = results.summary()
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(
        json.dumps(
            {"wall_ms": round((time.monotonic() - start) * 1000, 3), "drills": drills},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
