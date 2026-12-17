from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.tools.make_fixture_wad import build_fixtures

FIXTURE_DIR = ROOT / "tests" / "fixtures"


@pytest.fixture(scope="session", autouse=True)
def ensure_fixtures() -> None:
    needed = FIXTURE_DIR / "minimal_pwad.wad"
    if not needed.exists():
        build_fixtures(FIXTURE_DIR)


@pytest.fixture()
def fixture_dir() -> Path:
    return FIXTURE_DIR
