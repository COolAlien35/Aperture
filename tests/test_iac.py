import hashlib

import pytest

from scripts.check_iac import check


def report(severity="HIGH", resource="example", status="FAIL"):
    return {
        "Results": [
            {
                "Type": "terraform",
                "Misconfigurations": [
                    {
                        "Severity": severity,
                        "Status": status,
                        "ID": "AWS-0001",
                        "CauseMetadata": {"Resource": resource},
                    }
                ],
            }
        ]
    }


def test_strict_and_branch_modes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "infra" / "terraform" / "example.tf"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"original")
    baseline = [
        [
            "HIGH",
            "AWS-0001",
            "example",
            path.name,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        ]
    ]
    assert check("terraform", report(), baseline)
    assert not check("terraform", report(), [])
    assert not check("terraform", report("CRITICAL"), baseline)
    assert not check("terraform", report(resource="other"), baseline)
    assert not check("terraform", report(status="PASS"), baseline)
    assert check("terraform", report("LOW"), [])
    path.write_bytes(b"changed")
    assert not check("terraform", report(), baseline)


@pytest.mark.parametrize(
    "data", [{"Results": []}, report(status="EXCEPTION"), report("UNKNOWN")]
)
def test_reject_unusable_reports(data):
    with pytest.raises(ValueError):
        check("terraform", data, [])
