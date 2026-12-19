import json

import pytest

from scripts.evidence_bundle import REQUIRED, build, main
from scripts.release_contract import ASSETS, GATES
from scripts.staging_contract import digest
from tests.test_staging_contract import HEAD, RUNS, rehearsal as rehearsal


@pytest.fixture
def bundle(tmp_path, rehearsal):
    _, _, _, candidate, files = rehearsal
    root = tmp_path / "review"
    root.mkdir()
    image = candidate["registry_ref"]
    info = dict(
        sha=HEAD,
        image=image,
        operator="fixture",
        environment="test",
        utc="2026-12-19T00:00:00Z",
        runs=RUNS,
    )
    (root / "capture.json").write_text(json.dumps(info))
    for name in REQUIRED:
        (root / name).write_bytes(files.get(name, name.encode()))
    return root, image


def test_round_trip_and_independent_hash(bundle, tmp_path):
    root, image = bundle
    index = tmp_path / "index.json"
    runs = tmp_path / "checks.json"
    runs.write_text(json.dumps(dict(sha=HEAD, runs=RUNS)))
    args = [str(root), str(index), "--sha", HEAD, "--image", image, "--runs", str(runs)]
    main(["prepare", *args])
    saved = index.read_bytes()
    data = json.loads(saved)
    assert set(data["assets"]) == ASSETS - {"disposition"}
    assert data["pending"] == ["disposition"]
    assert data["gate_inputs"] == {
        k: sorted(v - {"disposition"}) for k, v in GATES.items()
    }
    verify = ["verify", *args, "--expected", digest(saved)]
    main(verify)
    with pytest.raises(SystemExit):
        main(["prepare", *args])
    with pytest.raises(SystemExit):
        main(["verify", *args])
    index.write_bytes(saved + b" ")
    with pytest.raises(SystemExit):
        main(verify)
    (root / "ledger").write_bytes(b"substituted")
    index.write_bytes(build(root, HEAD, image, RUNS))
    with pytest.raises(SystemExit):
        main(verify)


@pytest.mark.parametrize(
    "change", ["missing", "extra", "empty", "link", "manifest", "config", "directory"]
)
def test_reject_asset_changes(bundle, change):
    root, image = bundle
    path = root / "ledger"
    if change == "extra":
        (root / "disposition").write_bytes(b"premature")
    elif change in ("manifest", "config"):
        (root / change).write_bytes(b"{}")
    else:
        path.unlink()
        if change == "empty":
            path.touch()
        if change == "link":
            path.symlink_to(root / "coverage")
        if change == "directory":
            path.mkdir()
    with pytest.raises(ValueError):
        build(root, HEAD, image, RUNS)


@pytest.mark.parametrize(
    "change",
    ["sha", "image", "date", "duplicate", "workflow", "attempt", "field", "revision"],
)
def test_reject_mixed_identity(bundle, change):
    root, image = bundle
    path = root / "capture.json"
    info = json.loads(path.read_bytes())
    if change == "sha":
        info["sha"] = "b" * 40
    elif change == "image":
        info["image"] += "0"
    elif change == "date":
        info["utc"] = "2026-02-30T00:00:00Z"
    elif change == "workflow":
        info["runs"]["CI"]["id"] = RUNS["Security"]["id"]
    elif change == "attempt":
        info["runs"]["CI"]["attempt"] = True
    elif change == "field":
        info["extra"] = True
    elif change == "revision":
        config = (root / "config").read_bytes().replace(HEAD.encode(), b"b" * 40)
        manifest = json.loads((root / "manifest").read_bytes())
        manifest["config"]["digest"] = digest(config)
        raw = json.dumps(manifest).encode()
        (root / "config").write_bytes(config)
        (root / "manifest").write_bytes(raw)
        info["image"] = image = image.split("@")[0] + "@" + digest(raw)
    raw = json.dumps(info)
    if change == "duplicate":
        raw = '{"operator":"another",' + raw[1:]
    path.write_text(raw)
    with pytest.raises(ValueError):
        build(root, HEAD, image, RUNS)


def test_superseded_attempt(bundle):
    root, image = bundle
    renewed = RUNS | {"CI": RUNS["CI"] | {"attempt": 2}}
    with pytest.raises(ValueError, match="superseded"):
        build(root, HEAD, image, renewed)
