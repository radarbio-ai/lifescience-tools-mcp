"""Aurora and Aurora CS output (lookup, count, compare) is unchanged, field by field, from
before generic families were added (tests/aurora_golden.json; "family" is not compared)."""

from __future__ import annotations

import json

import pytest

from .aurora_golden import GOLDEN, capture
from .test_mcp_server import env_dirs  # noqa: F401 (fixture)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_aurora_output_matches_the_golden_file(env_dirs):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert await capture(env_dirs) == golden
