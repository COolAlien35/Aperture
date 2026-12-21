import json
from pathlib import Path
import pytest

from scripts.release_contract import GATES
from scripts.release_readiness import main, review

TRACKER = Path("docs/APERTURE_EXECUTION_TRACKER.md").read_text()
PAGE = Path("docs/RELEASE_EVIDENCE.md").read_text()


def test_readiness_reports_current_blockers(capsys):
    assert main([]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["historical_archives"] == 20
    assert report["accounting_archives"] == 18
    assert "P18" in report["open_tasks"]
    assert set(report["open_gates"]) <= set(GATES)
    assert "branches" not in report


@pytest.mark.parametrize(
    "error", ["missing", "duplicate", "archive", "closed", "premature_release"]
)
def test_inconsistent_readiness(error):
    tracker = TRACKER
    page = PAGE
    gate = next(line for line in page.splitlines() if line.startswith("| G0 "))
    if error == "missing":
        page = page.replace(gate, "")
    elif error == "duplicate":
        page += "\n" + gate
    elif error == "archive":
        page = page.replace("evidence/p16/a129ecf/", "absent")
    elif error == "closed":
        tracker = (
            TRACKER.replace("- [ ] **Close P11**", "- [x] **Close P11**")
            + "\n- [ ] P11.99 synthetic task"
        )
    else:
        tracker = (
            TRACKER.replace("- [ ] **Close P18**", "- [x] **Close P18**")
            + "\n- [ ] P18.99 synthetic task"
        )
    with pytest.raises(ValueError):
        review(tracker, page, "", ["a129ecf reports only"])
