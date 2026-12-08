"""Import boundaries: mcp only in adoption_mcp/server.py; cores never import the wrapper."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
SERVER = SRC / "adoption_mcp" / "server.py"
MCP_IMPORT = re.compile(r"^\s*(import mcp\b|from mcp(\.|\s))")
WRAPPER_IMPORT = re.compile(r"^\s*(import adoption_mcp\b|from adoption_mcp\b)")


def offenders(pattern, files):
    return [f"{p.relative_to(SRC)}:{n}" for p in files
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if pattern.match(line)]


def test_only_server_imports_mcp():
    files = [p for p in SRC.rglob("*.py") if p != SERVER]
    assert offenders(MCP_IMPORT, files) == []


def test_cores_do_not_import_the_wrapper():
    files = [p for pkg in ("price_evidence", "instrument_adoption", "lstools_common",
                           "company_results")
             for p in (SRC / pkg).rglob("*.py")]
    assert files and offenders(WRAPPER_IMPORT, files) == []
