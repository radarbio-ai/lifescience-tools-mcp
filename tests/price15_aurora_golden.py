"""Golden classes of the real Aurora fixture records, captured from price 1.4 (before the
price 1.5 word-list changes), so price 1.5 can be shown to leave every one unchanged.

Records: tests/price_aurora_records.json (86 contracts and 18 grants, term "Cytek Aurora")
and tests/price_s10_grants.json (4 grants). Each record's outcome is its class, or
"excluded: <reason>" when a local check drops it. Views, as in test_price_evidence:
  - row 3 (Aurora), all records of price_aurora_records.json under "Cytek Aurora"
  - row 4 (Aurora CS), the real per-term lists CS_LISTS
  - row 3 (Aurora), the S10 grants under "Cytek Aurora"
Built offline (fake USAspending; sockets are blocked while capturing).

Regenerate (only when a change to these classes is intended; without --write it refuses
and writes nothing):
    uv run python -m tests.price15_aurora_golden --write
"""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent / "price15_aurora_golden.json"


def _outcomes(group: dict) -> dict[str, str]:
    out = {r["award_id"]: r["class"] for r in group["records"]}
    for reason, block in group["excluded"].items():
        out.update({a: f"excluded: {reason}" for a in block["award_ids"]})
    return dict(sorted(out.items()))


def capture() -> dict:
    from .test_price_evidence import AURORA_ROWS, S10, cs_awards, details_for, run, s10_row

    views: dict[str, dict] = {}
    c_rows, g_rows = AURORA_ROWS["contracts"], AURORA_ROWS["grants"]
    out, _ = run(3, {"Cytek Aurora": {"contracts": c_rows, "grants": g_rows}},
                 details_for(c_rows + g_rows))
    views["row 3 Aurora: price_aurora_records.json"] = {
        g: _outcomes(out[g]) for g in ("contracts", "grants")}

    awards = cs_awards()
    rows = [r for groups in awards.values() for lst in groups.values() for r in lst]
    out, _ = run(4, awards, details_for(rows))
    views["row 4 Aurora CS: CS_LISTS"] = {g: _outcomes(out[g]) for g in ("contracts", "grants")}

    s10 = [s10_row(a) for a in S10]
    out, _ = run(3, {"Cytek Aurora": {"grants": s10}}, details_for(s10))
    views["row 3 Aurora: price_s10_grants.json"] = {"grants": _outcomes(out["grants"])}
    return views


def _block_network() -> None:
    def blocked(*args, **kwargs):
        raise RuntimeError("Network access is blocked while capturing the golden file.")

    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked


def main(argv: list[str]) -> int:
    if argv != ["--write"]:
        print(f"refusing to overwrite {GOLDEN.name}: run with --write (only when a change to "
              "these classes is intended)", file=sys.stderr)
        return 2
    _block_network()
    result = capture()
    GOLDEN.write_text(json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    n = sum(len(v) for view in result.values() for v in view.values())
    print(f"wrote {GOLDEN.name}: {n} outcomes in {len(result)} views")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
