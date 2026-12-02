"""Golden output for Aurora and Aurora CS (lookup, count, compare), captured from the code
before generic families were added, so the Aurora rows can be checked field by field.

Built with the server tests' offline fixtures (registry_rows, saved samples, verdicts, the
fake Europe PMC). Volatile fields (fetch and run times, cache flags) are dropped and saved
sample IDs are sorted. The "family" key is dropped too: it is new and checked separately.

Regenerate (only when a change to Aurora output is intended; without --write it refuses
and writes nothing):
    uv run python -m tests.aurora_golden --write
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import anyio

GOLDEN = Path(__file__).resolve().parent / "aurora_golden.json"
VOLATILE = {"fetched_at", "run_started_at", "from_cache", "family"}


def build_dirs(root: Path):
    """The same files as the env_dirs fixture in test_mcp_server."""
    from .test_mcp_server import registry_rows, save_sample_json, write_verdicts
    from .test_registry import write_csv

    reg = write_csv(root / "registry.csv", registry_rows())
    samples = root / "samples"
    samples.mkdir()
    verdicts = root / "verdicts"
    verdicts.mkdir()
    save_sample_json(samples, "Aurora_strict_seed1_2026-11-23", "Aurora", "strict", 1,
                     ["s1", "s2", "s3", "s4"], method="1.0", size=3616)
    save_sample_json(samples, "Aurora_broad_only_seed2_2026-11-23", "Aurora", "broad_only", 2,
                     ["b1", "b2", "s4"], size=1409)
    write_verdicts(verdicts / "handcheck_aurora_verdicts_2026-11-23.csv",
                   [("s1", "Y"), ("s2", "y"), ("s3", "CS"), ("s4", "?")])
    write_verdicts(verdicts / "handcheck_aurora_seed2_verdicts_2026-11-24.csv",
                   [("b1", "y"), ("b2", "n"), ("s4", "Y")])
    return reg, samples, verdicts


def scrub(value):
    if isinstance(value, dict):
        out = {k: scrub(v) for k, v in value.items() if k not in VOLATILE}
        if isinstance(out.get("saved_sample_ids"), list):
            out["saved_sample_ids"] = sorted(out["saved_sample_ids"])
        return out
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


CALLS = [
    ("lookup Aurora", "lookup_registry_product", {"name": "Aurora"}),
    ("lookup Aurora CS", "lookup_registry_product", {"name": "Aurora CS"}),
    ("count Aurora", "count_platform_adoption",
     {"product": "Aurora", "start_year": 2024, "end_year": 2024}),
    ("count Aurora CS", "count_platform_adoption",
     {"product": "Aurora CS", "start_year": 2024, "end_year": 2024}),
    ("compare Aurora, Aurora CS", "compare_platforms",
     {"products": ["Aurora", "Aurora CS"], "start_year": 2024, "end_year": 2024}),
]


async def capture(dirs) -> dict:
    from .test_mcp_server import call, make_deps

    out = {}
    for key, tool, args in CALLS:
        r = await call(make_deps(dirs), tool, args)
        assert not r.is_error, key
        out[key] = scrub(r.structured_content)
    return out


def main(argv: list[str]) -> int:
    if argv != ["--write"]:
        print(f"refusing to overwrite {GOLDEN.name}: run with --write (only when a change to "
              "Aurora output is intended)", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        result = anyio.run(capture, build_dirs(Path(tmp)))
    GOLDEN.write_text(json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    print(f"wrote {GOLDEN.name}: {', '.join(result)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
