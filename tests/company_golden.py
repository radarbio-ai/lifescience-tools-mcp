"""Golden output of get_company_reported_results (company reported results, Part 4), with the
publisher unset and set: every lookup status, Cytek, Beckman Coulter (parent Danaher), Waters
(4 filings, coverage notes), a time-limited call, an SEC refusal and the setup faults, plus the
tool's tools/list entry and the server instructions in both modes.

Built offline from tests/fixtures/sec (company_fakes.sec_fake) and the company rows in
company_fakes.company_rows; fixed clocks, fresh Deps and an empty in-memory cache per case.
Paths never appear: the capture refuses to write if the temporary folder's path shows up.

Success results are stored as structured content; error results as their text.

Regenerate (only when a change to the output is intended; without --write it refuses):
    uv run python -m tests.company_golden --write
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import anyio
import httpx

GOLDEN = Path(__file__).resolve().parent / "company_golden.json"
UNSET, PUBLIC = "unset", "publisher set"

# (case name, company, extra arguments, setup)
#   setup: sec = the fake SEC; slow = 2 s per SEC request; refused = SEC answers 403;
#          no_list = COMPANY_LIST_CSV not set; no_sec = SEC_USER_AGENT not set
CASES = [
    ("Cytek (variant)", "Cytek", {}, "sec"),
    ("Beckman Coulter (parent Danaher)", "Beckman Coulter", {}, "sec"),
    ("Waters (4 filings, coverage notes)", "Waters Biosciences (formerly BD Biosciences)", {},
     "sec"),
    ("Danaher (several matches)", "Danaher", {}, "sec"),
    ("Zorblax (not in list)", "Zorblax", {}, "sec"),
    ("Miltenyi Biotec (no SEC filer)", "Miltenyi Biotec", {}, "sec"),
    ("Bio-Rad (not yet checked)", "Bio-Rad", {}, "sec"),
    ("empty name", " ", {}, "sec"),
    ("Cytek, time limit 5 s (cut short)", "Cytek", {"time_limit_seconds": 5}, "slow"),
    ("Cytek, SEC refused (403)", "Cytek", {}, "refused"),
    ("Cytek, company list not set", "Cytek", {}, "no_list"),
    ("Cytek, SEC not set", "Cytek", {}, "no_sec"),
    ("Zorblax, SEC not set", "Zorblax", {}, "no_sec"),
]


def _deps(root: Path, companies: Path, setup: str, public: bool):
    from .company_fakes import SEC_UA_UNSET, AdvancingSEC, company_deps, sec_fake
    from .conftest import FakeClock
    from .sec_fakes import CYTEK_CIK10, SUBMISSIONS

    clock = FakeClock()
    if setup == "no_list":
        return company_deps(root, None, sec_fake(), clock=clock, public=public)
    if setup == "no_sec":
        return company_deps(root, companies, None, clock=clock, sec_problem=SEC_UA_UNSET,
                            public=public)
    if setup == "slow":
        return company_deps(root, companies, AdvancingSEC(clock), clock=clock, public=public)
    extra = ({SUBMISSIONS.format(CYTEK_CIK10): httpx.Response(403, text="made-up 403")}
             if setup == "refused" else {})
    return company_deps(root, companies, sec_fake(extra), clock=clock, public=public)


async def capture(root: Path) -> dict:
    """Every case in both modes, the tools/list entry and the instructions in both modes, from
    files written under root (an empty folder). Raises if root's path appears in any output."""
    from mcp import Client

    from adoption_mcp.server import build_server

    from .company_fakes import TOOL, call, write_companies

    companies = write_companies(root / "companies.csv")
    out: dict = {"cases": {}, "tools_list": {}, "instructions": {}}
    for mode, public in ((UNSET, False), (PUBLIC, True)):
        for name, company, args, setup in CASES:
            r = await call(_deps(root / "srv", companies, setup, public), company, **args)
            entry = {"company": company, "args": args, "setup": setup, "is_error": r.is_error}
            if r.is_error:
                entry["text"] = " ".join(getattr(b, "text", "") for b in r.content)
            else:
                entry["structured"] = r.structured_content
            out["cases"][f"{mode}: {name}"] = entry
        async with Client(build_server(_deps(root / "srv", companies, "sec", public))) as c:
            t = {t.name: t for t in (await c.list_tools()).tools}[TOOL]
            out["tools_list"][mode] = {"name": t.name, "title": t.title,
                                       "description": t.description,
                                       "input_schema": t.input_schema,
                                       "annotations": t.annotations.model_dump(
                                           by_alias=True, exclude_none=True)}
            out["instructions"][mode] = c.instructions
    dumped = json.dumps(out, ensure_ascii=False)
    for path in {str(root), str(root.resolve())}:
        if path in dumped:
            raise AssertionError(f"a local path appears in the output: {path}")
    return out


def dumps(result: dict) -> str:
    return json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    from .all_tools_golden import _block_sockets

    if argv != ["--write"]:
        print(f"refusing to overwrite {GOLDEN.name}: run with --write (only when a change to "
              "the output is intended)", file=sys.stderr)
        return 2
    _block_sockets()
    with tempfile.TemporaryDirectory() as tmp:
        result = anyio.run(capture, Path(tmp))
    GOLDEN.write_text(dumps(result), encoding="utf-8")
    print(f"wrote {GOLDEN.name}: {len(result['cases'])} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
