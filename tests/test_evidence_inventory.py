from pathlib import Path
import re

import pytest

from scripts.evidence_inventory import ROOT, inventory


def test_historical_evidence_scopes():
    rows = inventory()
    assert len(rows) == 14
    page = Path("docs/RELEASE_EVIDENCE.md").read_text()
    for row in rows:
        revision = row.split()[0].split("/")[0]
        assert f"(evidence/p16/{revision}/)" in page
    assert sum(row.endswith("reports only") for row in rows) == 2
    assert sum(row.endswith("accounting") for row in rows) == 12


@pytest.mark.parametrize("extra", [True, False])
def test_inventory_requires_exact_manifest_set(tmp_path, extra):
    paths = [p.relative_to(ROOT) for p in ROOT.rglob("SHA256SUMS")]
    if extra:
        paths.append(Path("unknown/SHA256SUMS"))
    else:
        paths.pop()
    for path in paths:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).touch()
    with pytest.raises(ValueError, match="inventory mismatch"):
        inventory(tmp_path)


@pytest.mark.parametrize(
    "name",
    [
        "README.md",
        "docs/ARCHITECTURE.md",
        "docs/RELEASE_EVIDENCE.md",
        "docs/ATTRIBUTION.md",
        "docs/DEPENDENCIES.md",
    ],
)
def test_release_document_links(name):
    page = Path(name)
    for target in re.findall(r"\]\(([^)]+)\)", page.read_text()):
        if not target.startswith("https://"):
            assert (page.parent / target.split("#")[0]).exists(), target
