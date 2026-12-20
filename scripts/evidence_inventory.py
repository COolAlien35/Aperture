"""Recompute the historical P16 archives from a trusted repository root."""

from pathlib import Path

from benchmarks.archive import EARLY, EXPANDED, validate
from scripts.ledger_profile import PROFILES
from scripts.performance_report import REVISION, RUN
from scripts.provider_comparison import SETUP, SETUP_RUN
from scripts.request_profile import REQUEST
from scripts import (
    tenant_report,
    worker_report,
    transport_report,
    reservation_report,
    cpu_report,
    switch_report,
)

ROOT = Path("docs/evidence/p16")
AUDIT = "89c3a3581688cf175fffa9c82477d1046e42b95b"
AUDIT_RUN = (
    "https://github.com/COolAlien35/Aperture/actions/runs/50443871826/attempts/1"
)


def inventory(root=ROOT):
    expected = {rev[:7]: (rev, "matrix", None) for rev in (EARLY, EXPANDED)}
    for rev, run in (
        (AUDIT, AUDIT_RUN),
        (REVISION, RUN),
        (SETUP, SETUP_RUN),
        *PROFILES,
        REQUEST,
    ):
        for profile in ("smoke", "matrix"):
            expected[f"{rev[:7]}/{profile}"] = (rev, profile, run)

    found = {p.parent.relative_to(root).as_posix() for p in root.rglob("SHA256SUMS")}
    paths = set(expected) | {
        tenant_report.DIRECTORY,
        worker_report.DIRECTORY,
        transport_report.DIRECTORY,
        reservation_report.DIRECTORY,
        cpu_report.DIRECTORY,
        switch_report.DIRECTORY,
    }
    if found != paths:
        raise ValueError(f"Archive inventory mismatch: {sorted(found ^ paths)}")
    rows = []
    for path, (revision, profile, run) in expected.items():
        result = validate(root / path, profile, revision, run)
        scope = result.get("scope", "accounting")
        rows.append(f"{path}  {profile}  {scope}")
    tenant_report.validate(root / tenant_report.DIRECTORY)
    rows.append(f"{tenant_report.DIRECTORY} paired accounting")
    worker_report.validate(root / worker_report.DIRECTORY)
    rows.append(f"{worker_report.DIRECTORY} worker accounting")
    transport_report.validate(root / transport_report.DIRECTORY)
    rows.append(f"{transport_report.DIRECTORY} transport accounting")
    reservation_report.validate(root / reservation_report.DIRECTORY)
    rows.append(f"{reservation_report.DIRECTORY} reservation accounting")
    cpu_report.validate(root / cpu_report.DIRECTORY)
    rows.append(f"{cpu_report.DIRECTORY} CPU accounting")
    switch_report.validate(root / switch_report.DIRECTORY)
    rows.append(f"{switch_report.DIRECTORY} scheduling accounting")
    return rows


if __name__ == "__main__":
    print("\n".join(inventory()))
