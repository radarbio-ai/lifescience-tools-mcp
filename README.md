# lifescience-tools-mcp

MCP servers for life-science tools market evidence. This repo currently has:

- `src/lstools_common/`: code shared by all servers: an HTTP client with
  rate limiting and retries (`http.py`), a small sqlite cache (`cache.py`) and
  env-var access (`config.py`).
- `src/instrument_adoption/`: the counting core for server 1, which counts
  papers that name an instrument in their Methods section, per year, using
  Europe PMC.

The MCP wrapper isn't built yet. Only the wrapper package will import `mcp`.

## Setup

```sh
uv sync            # Python 3.12, pinned in .python-version / pyproject
uv run pytest      # offline tests (network is blocked in tests)
```

Copy `.env.example` to `.env` and fill in the values. The code has no defaults
for paths, emails or keys.

| Variable | Required | Meaning |
|---|---|---|
| `INSTRUMENT_REGISTRY_CSV` | yes | Path to the "Registry" tab CSV export |
| `LSTOOLS_CACHE_DB` | no | sqlite cache file; unset = in-memory |
| `LSTOOLS_CONTACT_EMAIL` | no | Added to the User-Agent sent to Europe PMC |
| `LSTOOLS_RATE_LIMIT` | no | Requests/second (default 3) |
| `INSTRUMENT_BASELINE_TERM` | no | Baseline Methods term (default `flow cytometry`) |
| `INSTRUMENT_PARTIAL_CUTOFF` | no | `MM-DD` until which last year is "partial" (default `07-01`) |
| `LSTOOLS_LIVE_TESTS` | no | `1` to run the single live smoke test |

## Counting rules (server 1)

- Search runs on the Methods section only, one call per year
  (`PUB_YEAR:YYYY`), with preprints excluded (`NOT SRC:PPR`).
- **STRICT** uses the product name and all variants, except bare ambiguous names.
- **BROAD** is STRICT OR (bare ambiguous name AND a "Must appear with" term).
  In a row with `Ambiguous = Y`, the product name and every one-word variant
  are bare. STRICT and BROAD are separate numbers and are **never added together**.
- **Baseline** is `METHODS:"<technology term>"` for the same year.
- Years run from 2015 or (Launch year − 3), whichever is later, to the current
  year. Any hit before the Launch year sets `pre_launch_hits`.
- **Partial years:** the current year always counts as partial. The previous
  year also counts as partial until 1 July.
- A failed call gives `None` ("unavailable"), never 0.
- **Coverage:** Methods search only sees full-text articles in Europe PMC,
  mostly open access, so raw counts are a lower bound. Read them alongside
  the baseline.

`data/registry_sample.csv` is a 5-row sample with the real sheet headers.
Fields that aren't needed for counting are left blank.
