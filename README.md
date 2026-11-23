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
uv run --env-file .env python <script>   # load .env (uv's own option; no extra package)
```

`export UV_ENV_FILE=.env` makes `--env-file .env` the default for every
`uv run`. Tests clear the project's variables, so `.env` does not leak into
them, with one exception: if `.env` sets `LSTOOLS_LIVE_TESTS=1`, the live
smoke test runs. Every result states which Registry it used (file name only,
product rows, Ready rows); when `INSTRUMENT_REGISTRY_CSV` is unset, the
runners use `data/registry_sample.csv` and label it "sample Registry".

Copy `.env.example` to `.env` and fill in the values. The code has no defaults
for paths, emails or keys. The one exception is `load_registry_or_sample()`,
which falls back to the bundled `data/registry_sample.csv` and always labels
its results "sample Registry".

| Variable | Required | Meaning |
|---|---|---|
| `INSTRUMENT_REGISTRY_CSV` | yes | Path to the "Registry" tab CSV export |
| `LSTOOLS_CACHE_DB` | no | sqlite cache file; unset = in-memory |
| `LSTOOLS_CONTACT_EMAIL` | no | Added to the User-Agent sent to Europe PMC |
| `LSTOOLS_RATE_LIMIT` | no | Requests/second (default 3) |
| `INSTRUMENT_BASELINE_TERM` | no | Baseline Methods term (default `flow cytometry`) |
| `INSTRUMENT_PARTIAL_CUTOFF` | no | `MM-DD` until which last year is "partial" (default `07-01`) |
| `INSTRUMENT_SAMPLES_DIR` | for saving samples | Folder for saved sample JSON (e.g. `local/samples`) |
| `LSTOOLS_LIVE_TESTS` | no | `1` to run the single live smoke test |

## Counting rules (server 1)

- Search runs on the Methods section only, one call per year
  (`PUB_YEAR:YYYY`), with preprints excluded (`NOT SRC:PPR`).
- **STRICT** uses the product name and all variants, except bare ambiguous names.
  Method 1.1: each multi-word STRICT term is also searched with ™ and with ®
  after each word but the last ("Cytek® Aurora"), because Europe PMC indexes
  the symbol as a separate word and the plain phrase misses those papers.
  Queries over 1,500 characters are refused ("rejected (local check)") and
  `validate()` warns about them in advance.
- **Aurora** is labelled "Aurora family (analyzer + CS)": "Cytek Aurora" also
  matches "Cytek Aurora CS", which has its own row. Never add the two.
- **BROAD** is STRICT OR (bare ambiguous name AND a "Must appear with" term).
  In a row with `Ambiguous = Y`, the product name and every one-word variant
  are bare. STRICT and BROAD are separate numbers and are **never added together**.
- **Baseline** is `METHODS:"<technology term>"` for the same year.
- Years run from 2015 or (Launch year − 3), whichever is later, to the current
  year. Any hit before the Launch year sets `pre_launch_hits`.
- **Partial years:** the current year always counts as partial. The previous
  year also counts as partial until 1 July.
- Every count has one of three outcomes: **counted** (a number; 0 = nothing
  found), **unavailable** (`None` + the reason: timeout, http 500, ssl, ...)
  or **rejected** (`None` + the message: a local check refuses unbalanced
  quotes/brackets and queries over 1,500 characters before sending, and
  Europe PMC's `errCode`/`errMsg` is honoured even inside a 200). Never 0
  for a failure.
- Every count result carries `method_version` ("1.0"), source name and
  endpoint, the exact query and UTC `fetched_at` per count, and the Registry
  row's "Checked by" and "As-of date".
- **Coverage:** Methods search only sees papers whose full text Europe PMC
  holds (`HAS_FT:Y`), so raw counts are a lower bound. `coverage.py` reports,
  per year, total records, papers whose full text Europe PMC holds, and the
  open-access share of those, after checking the fields live.
- **Lookup by name** (`lookup.py`): exact match on name or variant only;
  "not in Registry", "in Registry, not yet checked" (Ready = N), or several
  rows listed without choosing.
- **Saved samples** (`saved_samples.py`): the sampled paper IDs are saved as
  JSON, and a saved sample is shown by loading those IDs (a seed alone does
  not reproduce a sample, because the result set grows).
- **Full text that is not open access:** Europe PMC usually times out or
  returns 500 for it, so it gets one try and is labelled "not open access".

`data/registry_sample.csv` is a 5-row sample with the real sheet headers.
Fields that aren't needed for counting are left blank.
