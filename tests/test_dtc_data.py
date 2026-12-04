from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_dtc_database_copies_match() -> None:
    root_copy = REPO_ROOT / "data" / "dtc_codes.json"
    package_copy = REPO_ROOT / "src" / "open_mechanic" / "data" / "dtc_codes.json"

    assert root_copy.read_bytes() == package_copy.read_bytes()
