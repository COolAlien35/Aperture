import json
import pytest
from scripts.cache_review import prepare, compare, main


def completed():
    sheet, answers = prepare()
    sheet.update(
        reviewer="oki-dokii", protocol_reviewer="COolAlien35", accept_protocol=True
    )
    for key, answer in answers.items():
        sheet["pairs"][key]["reuse"] = answer
    return sheet


def test_worksheet(tmp_path):
    path = tmp_path / "review.json"
    assert main(["prepare", str(path)]) == 0
    sheet = json.loads(path.read_bytes())
    assert len(sheet["pairs"]) == 46
    assert all(
        set(row) == {"seed", "query", "same_tenant", "reuse"} and row["reuse"] is None
        for row in sheet["pairs"].values()
    )
    with pytest.raises(FileExistsError):
        main(["prepare", str(path)])
    result = compare(completed())
    assert result["disagreements"] == [] and not result["independence_verified"]


@pytest.mark.parametrize(
    "change",
    [
        "reviewer",
        "same_person",
        "protocol",
        "digest",
        "missing",
        "edited",
        "blank",
        "numeric",
    ],
)
def test_incomplete_review(change):
    sheet = completed()
    key = next(iter(sheet["pairs"]))
    row = sheet["pairs"][key]
    if change == "reviewer":
        sheet["reviewer"] = "COolAlien35"
    elif change == "same_person":
        sheet["protocol_reviewer"] = "oki-dokii"
    elif change == "protocol":
        sheet["protocol"]["threshold"] = "0.90"
    elif change == "digest":
        sheet["corpus_sha256"] = "other"
    elif change == "missing":
        del sheet["pairs"][key]
    elif change == "edited":
        row["seed"] = "other"
    elif change == "blank":
        row["reuse"] = None
    else:
        row["reuse"] = 1
    with pytest.raises(ValueError):
        compare(sheet)


def test_disagreements_are_preserved(tmp_path):
    sheet = completed()
    key = next(k for k, row in sheet["pairs"].items() if not row["same_tenant"])
    sheet["pairs"][key]["reuse"] = True
    assert compare(sheet)["disagreements"] == [key]
    path = tmp_path / "review.json"
    path.write_text(json.dumps(sheet))
    assert main(["compare", str(path)]) == 1
    sheet = completed()
    sheet["accept_protocol"] = False
    path.write_text(json.dumps(sheet))
    assert main(["compare", str(path)]) == 1


def test_checked_in_worksheet_matches_corpus():
    from pathlib import Path

    assert json.loads(Path("docs/cache-review-v2.json").read_bytes()) == prepare()[0]
