import json

import pytest

from scripts.check_codeql import check
from scripts.verify_sbom import verify


def test_python_inventory_includes_conditional_versions(tmp_path):
    lock = tmp_path / "example.lock"
    lock.write_text("# lock\nfoo==1.0\nbar==2.0 ; sys_platform == 'win32'\n")
    components = [{"name": "foo", "version": "1.0"}, {"name": "bar", "version": "2.0"}]
    assert verify(lock, components) == 2
    with pytest.raises(ValueError):
        verify(lock, components[:1])
    lock.write_text("foo>=1.0\n")
    with pytest.raises(ValueError):
        verify(lock, components)


def test_dashboard_inventory_checks_nested_versions(tmp_path):
    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"packages": {
        "": {}, "node_modules/@team/lib": {"version": "1"},
        "node_modules/a/node_modules/@team/lib": {"version": "2"},
    }}))
    rows = [{"name": "@team/lib", "version": v} for v in ("1", "2")]
    assert verify(lock, rows) == 2
    rows[1]["version"] = "3"
    with pytest.raises(ValueError):
        verify(lock, rows)


def test_missing_analysis_fails(tmp_path):
    with pytest.raises(ValueError):
        check(tmp_path)


@pytest.mark.parametrize("score,level,blocked", [
    ("6.9", "warning", False), ("7.0", "warning", True),
    ("9.8", "warning", True), (None, "error", True),
])
def test_codeql_gate(tmp_path, score, level, blocked):
    rule = {"id": "sample", "properties": {"security-severity": score}}
    run = {"tool": {"driver": {}, "extensions": [{"rules": [rule]}]},
           "results": [{"ruleId": "sample", "level": level, "message": {"text": "private"}}]}
    (tmp_path / "results.sarif").write_text(json.dumps({"runs": [run]}))
    if blocked:
        with pytest.raises(SystemExit, match="^Blocking CodeQL rules: sample$"):
            check(tmp_path)
    else:
        check(tmp_path)
