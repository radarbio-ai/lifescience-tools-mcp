# lifescience-tools-mcp

MCP servers for life-science tools market evidence. This repo currently has:

- `src/lstools_common/`: code shared by all servers: an HTTP client with
  rate limiting and retries (`http.py`), a small sqlite cache (`cache.py`) and
  env-var access (`config.py`).
- `src/instrument_adoption/`: the counting core for server 1, which counts
  papers that name an instrument in their Methods section, per year, using
  Europe PMC.
- `src/price_evidence/`: price evidence from USAspending.gov: award records
  whose description names a Registry instrument, with award totals (total
  obligation), never prices.
- `src/company_results/`: company reported results from SEC EDGAR: revenue
  sentences quoted from the EX-99.1 earnings releases of Form 8-K filings
  (Item 2.02) of companies in the company list.
- `src/adoption_mcp/`: the MCP server (stdio) for server 1, price evidence and
  company reported results.
  It is the only package that imports `mcp` (`mcp==2.3.0`), and only in
  `server.py`.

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
| `LSTOOLS_CONTACT_EMAIL` | no | Added to the User-Agent sent to Europe PMC and USAspending |
| `LSTOOLS_RATE_LIMIT` | no | Requests/second to Europe PMC (default 3) |
| `USASPENDING_RATE_LIMIT` | no | Requests/second to USAspending.gov (default 1) |
| `INSTRUMENT_BASELINE_TERM` | no | Baseline Methods term (default `flow cytometry`) |
| `INSTRUMENT_PARTIAL_CUTOFF` | no | `MM-DD` until which last year is "partial" (default `07-01`) |
| `INSTRUMENT_SAMPLES_DIR` | for samples and accuracy | Folder for saved sample JSON |
| `INSTRUMENT_VERDICTS_DIR` | for accuracy | Folder holding hand-check verdict files (`*_verdicts_YYYY-MM-DD.csv`) |
| `PRICE_HANDCHECK_DIR` | for price class accuracy | Folder holding the price class hand-check (verdict CSV and service sample JSON) |
| `LSTOOLS_PUBLISHER_NAME` | no | Publisher name: hand-check accuracy reads "N of M hand-checked by <name> were ..." (see "Publisher wording") |
| `LSTOOLS_PUBLISHER_CONTACT` | no | With the name: contact given in messages about products not covered |
| `COMPANY_LIST_CSV` | for company results | Path to the company list CSV export (see "Company reported results") |
| `SEC_USER_AGENT` | for company results | User-Agent sent to SEC only: publisher name and a contact address (SEC requires both) |
| `SEC_RATE_LIMIT` | no | Requests/second to SEC (default 2, at most 10) |
| `LSTOOLS_LIVE_TESTS` | no | `1` to run the live smoke tests (one Europe PMC, one USAspending, one SEC) |
| `LSTOOLS_LIVE_SEC_USER_AGENT` | for the live SEC test | User-Agent for the live SEC test (tests clear `SEC_USER_AGENT`); unset = that test is skipped |

Use full paths in `.env`. An MCP client starts the server in a folder you
don't choose, so a relative path would point somewhere else; the server
logs a warning (on stderr) for any relative path. Set `LSTOOLS_CACHE_DB`
for the server: without it, counts are cached only in memory and are lost
whenever the client restarts the server.

## Counting rules (server 1)

- Search runs on the Methods section only, one call per year
  (`PUB_YEAR:YYYY`), with preprints excluded (`NOT SRC:PPR`).
- **STRICT** uses the product name and all variants, except bare ambiguous names.
  Method 1.1: each multi-word STRICT term is also searched with ™ and with ®
  after each word but the last ("Cytek® Aurora"), because Europe PMC indexes
  the symbol as a separate word and the plain phrase misses those papers.
  Queries over 1,500 characters are refused ("rejected (local check)") and
  `validate()` warns about them in advance.
- **Aurora** is labelled "Aurora family (incl. CS, Evo)": "Cytek Aurora" also
  matches "Cytek Aurora CS" and "Cytek Aurora Evo", which have their own rows.
  Never add either of them to the Aurora row. These notes do not depend on the
  Registry; the Aurora Evo row's own note shows once that row is Ready.
- **Borealis** has a hand-written note about "Cytek Aurora Borealis" papers. It is
  keyed by the row name "Borealis": renaming the row switches it off, with no warning.
- **Families** (`families.py`) come from the Registry: when one row's name or
  variant appears, as whole words, inside another row's name or variant, the
  first row (the family row) also counts papers of the second (a member):
  "CytoFLEX" is inside "CytoFLEX S". Same rule as price siblings, except that a
  term both rows contain makes no family. Only `Instrument` rows take part when
  the Registry has a `Product Type` column. Every product keeps its own name;
  lookup, count and compare give it a `family` field (`members`, `member_of`,
  and `basis`: which name is inside which), or `null`. The family row gets a
  note per member ("Some CytoFlex S Flow Cytometer papers
  are also counted here: ... never add the two."), each member a note naming the family row,
  and compare a note when both rows are compared. Aurora, Aurora CS and Aurora
  Evo keep their hand-written label and notes above; their `family` field is
  still derived from the Registry.
- **BROAD** is STRICT OR (bare ambiguous name AND a "Must appear with" term).
  In a row with `Ambiguous = Y`, the product name and every one-word variant
  are bare. STRICT and BROAD are separate numbers and are **never added together**.
- **Baseline** is `METHODS:"<technology term>"` for the same year.
- Years run from 2015 or (Launch year − 3), whichever is later, to the current
  year. `pre_launch_years_with_hits` lists the years before the Launch year with
  a STRICT or BROAD hit, and `pre_launch_years_not_counted` the years before it
  whose count is missing (no hit seen). When no such year was looked at, it is
  a string instead: "not checked: no year before launch was searched" or "not
  checked: launch year empty". An empty list means searched, counted, no hits.
- **Partial years:** the current year always counts as partial. The previous
  year also counts as partial until 1 July.
- Every count has one of three outcomes: **counted** (a number; 0 = nothing
  found), **unavailable** (`None` + the reason: timeout, http 500, ssl, ...)
  or **rejected** (`None` + the message: a local check refuses unbalanced
  quotes/brackets and queries over 1,500 characters before sending, and
  Europe PMC's `errCode`/`errMsg` is honoured even inside a 200). Never 0
  for a failure.
- Every count result carries `method_version` ("1.1"), source name and
  endpoint, the exact query and UTC `fetched_at` per count, and the Registry
  row's "Checked by" and "As-of date".
- **Coverage:** Methods search only sees papers whose full text Europe PMC
  holds (`HAS_FT:Y`), so raw counts are a lower bound. `coverage.py` reports,
  per year, total records, papers whose full text Europe PMC holds, and the
  open-access share of those, after checking the fields live.
- **Lookup by name** (`lookup.py`): exact match on name or variant only;
  "not in Registry", "in Registry, not yet checked" (Ready = N), or several
  rows listed without choosing. With a publisher name and contact set, these
  messages change wording (see "Publisher wording").
- **Product Type exclusion:** when the Registry has a `Product Type` column,
  only rows whose Product Type is `Instrument` (any case, trimmed) are covered
  by `lookup_product`, `count_platform_adoption`, `compare_platforms`
  and `get_adoption_evidence`. Any other row is refused even if Ready = Y,
  with "in Registry, not included: Product Type is '<value>'; only Instrument
  rows are covered" (this takes precedence over "not yet checked"; an empty
  cell reads "is empty"). Lookup then also shows `product_type`. The loader
  warns, without refusing, about a value outside the known set (`Instrument`,
  `Module`, `Software`, `Consumable`, `Sample Prep instrument`, `Bead reader`;
  `settings.PRODUCT_TYPES`) and about a Ready = Y row that is not Instrument.
  A Registry without the column behaves as before.
- **Saved samples** (`saved_samples.py`): the sampled paper IDs are saved as
  JSON, and a saved sample is shown by loading those IDs (a seed alone does
  not reproduce a sample, because the result set grows).
- **Full text that is not open access:** Europe PMC usually times out or
  returns 500 for it, so it gets one try and is labelled "not open access".

`data/registry_sample.csv` is a 5-row sample (plus the sheet's "you fill in"
row) with the sheet's counting headers and, last, `Product Type` (`Instrument`
on every row), so `get_price_evidence` runs on its rows. Fields that aren't
needed for counting are left blank. The sample has no Aurora CS row, so price
evidence on the sample's Aurora row cannot exclude Aurora CS awards as siblings.

## Release check

`scripts/check_ready_rows.py` counts every Ready row in 2024 and 2025 (rows
launched in 2025 or later also in 2026) and flags rows a person should look at:
0 papers, very large counts, BROAD far above STRICT, hits before launch,
rejected queries, unavailable counts and large family overlaps. The thresholds
are constants in `instrument_adoption/release_check.py` and are repeated in
every output line. The ratios are internal checks only, never results.

```sh
uv run --env-file .env python scripts/check_ready_rows.py                      # plan only: nothing sent or written
uv run --env-file .env python scripts/check_ready_rows.py --go --limit-min 60  # live
```

Output goes to `local/release_check/` (not committed), one CSV line per row and
year plus an `_overlap.csv`, saved as each row finishes. Run the same command
again to continue after a stop: finished rows are kept and unavailable counts
are asked again. Exit codes: 0 finished, 2 stopped by the time limit or Ctrl-C,
1 could not run.

## Hand-check sheets

`scripts/handcheck_row.py <Registry row>` makes the sheet for hand-checking one
Ready Instrument row: 20 papers drawn from its STRICT set in 2024 and 2025
together (seed 1), with links and the sentence naming the product.

```sh
uv run --env-file .env python scripts/handcheck_row.py 16                      # plan only: nothing sent or written
uv run --env-file .env python scripts/handcheck_row.py 16 --go --limit-min 20  # live
```

The paper IDs are saved in `INSTRUMENT_SAMPLES_DIR` before any paper is fetched;
the sheet is `local/handcheck_rows/handcheck_row<row>_2024-2025.csv` (not
committed), saved as each row finishes. Run the same command again to continue:
the saved IDs are used and never drawn again, calls that failed are tried again,
and a row in which a person filled in `verdict`, `notes` or `model_checked`, or
pasted a sentence, is never changed. Close the sheet during a run. Exit codes are
those of the release check.

Extra columns, read from every paragraph that names the instrument:
- `s_match` (CytoFLEX S row): `S`, `'s straight` or `’s curly` (only the
  possessive "CytoFLEX's"), `S + possessive`, `S other` (other punctuation, such
  as "CytoFLEX-S"), `none`. The sentence search of this row also looks for
  "CytoFLEX"; the count query does not.
- `models_named` (CytoFLEX and FACSymphony A5 rows, whose counts include other
  models): the models the text names. `none named` does not mean the base model.
- `model_checked`: filled in by a person.

When every verdict is filled in (`Y`, `N` or `?`), save a copy as UTF-8 CSV in
`INSTRUMENT_VERDICTS_DIR` with `_verdicts_YYYY-MM-DD.csv` at the end of its name;
the counts then show "N of M" for that row.

## Hand-check results

RadarBio hand-checks samples of the tool's output. The files with these verdicts are private, so a copy of this code run by anyone else shows "not hand-checked". These are the results as of 10 Dec 2026.

Paper counts (adoption), real uses among hand-checked papers:

| Product | Set | Result | Sample | Method | Judged |
|---|---|---|---|---|---|
| Aurora | strict | 8 of 8 (2 unclear excluded) | seed 1, all years | 1.0 | 2026-11-23 |
| Aurora | broad_only | 17 of 19 (1 unclear excluded) | seed 1, all years | 1.0 | 2026-11-23 |
| Aurora | broad_only | 47 of 48 (2 unclear excluded) | seed 2, all years | 1.1 | 2026-11-24 |
| ID7000 | strict | 20 of 20 | seed 1, 2024–2025 | 1.1 | 2026-12-04 |
| CytoFLEX (family) | strict | 20 of 20 | seed 1, 2024–2025 | 1.1 | 2026-12-05 |
| CytoFLEX S | strict | 18 of 18 (2 unclear excluded) | seed 1, 2024–2025 | 1.1 | 2026-12-06 |
| Attune NxT | strict | 20 of 20 | seed 1, 2024–2025 | 1.1 | 2026-12-06 |
| FACSymphony A5 | strict | 20 of 20 | seed 1, 2024–2025 | 1.1 | 2026-12-06 |

Federal award classes (price evidence), correct automatic class among hand-checked records:

| Product | Set | Result | Method | Judged |
|---|---|---|---|---|
| Aurora | non-service contracts (all) | 25 of 25 | price 1.3 | 2026-11-28 |
| Aurora | grants (all) | 6 of 6 | price 1.3 | 2026-11-28 |
| Aurora | service contracts (sample: seed-1 draw of 20 from 58 service contracts of Aurora and Aurora CS together) | 17 of 17 | price 1.3 | 2026-11-28 |
| Aurora CS | non-service contracts (all) | 2 of 3 | price 1.3 | 2026-11-28 |
| Aurora CS | grants (all) | 2 of 2 | price 1.3 | 2026-11-28 |
| Aurora CS | service contracts (sample: seed-1 draw of 20 from 58 service contracts of Aurora and Aurora CS together) | 3 of 3 | price 1.3 | 2026-11-28 |
| Attune NxT | non-service contracts (all) | 15 of 16 (1 '?' excluded) | price 1.5 | 2026-12-10 |
| Attune NxT | service contracts (sample of 10 from 37) | 10 of 10 | price 1.5 | 2026-12-10 |
| BD FACSLyric | non-service contracts (all) | 7 of 14 (3 '?' excluded) | price 1.5 | 2026-12-09 |
| BD FACSLyric | service contracts (sample of 10 from 19) | 10 of 10 | price 1.5 | 2026-12-09 |

Class accuracy differs by product: descriptions written as catalogue entries classify well, bare model names do not.

## What it does not do

- It gives no averages, ranges, rankings or growth rates. Federal award records mix laser counts, add-ons, multi-unit orders and whole grants, and the searchable paper database grows every year; the tool gives each year's count beside the baseline instead.
- Company results cover the 4 most recent SEC earnings releases (Form 8-K, Item 2.02), sentences only; tables are not read. A company with no SEC filer listed in RadarBio's company list (for example Sony Biotechnology) is not covered. A subsidiary such as Beckman Coulter is covered only through its parent's filings, and the figures are labelled as the parent's.
- Price evidence finds awards whose description spells the instrument as in RadarBio's product list (for example "ID 7000" with a space is missed). Award classes are automatic and are hand-checked per product (see the table above); some are wrong.
- Hand-checks measure false matches only, not missed papers. Papers that write the instrument another way (for example "ID 7000", or "FACSymphony" without "A5") are not counted, and how many are missed is not measured.
- Each sample is small (usually 20 papers). 20 of 20 real uses still allows a small rate of false matches.

## MCP server (server 1)

```sh
uv run --directory <repo> --env-file <repo>/.env adoption-mcp
```

`<repo>` is the full path of this repository's folder (placeholders like this are used
throughout; put in your own full paths).

Local stdio transport. The server refuses to start (exit code 2, reason on
stderr) without `INSTRUMENT_REGISTRY_CSV`; it never falls back to the sample
Registry. The company settings never stop it: without `COMPANY_LIST_CSV`,
with an unreadable company list, or without a usable `SEC_USER_AGENT` /
`SEC_RATE_LIMIT`, it starts, logs a warning, and only
`get_company_reported_results` refuses (with a setup message). Every tool is
read-only (`readOnlyHint: true`).

| Tool | What it returns |
|---|---|
| `lookup_product` | "not in Registry", "in Registry, not yet checked", "in Registry, not included" (Product Type is not Instrument), the product, or every row when more than one matches. Exact name or variant only. Lists the product's saved sample IDs. |
| `count_platform_adoption` | Per year: STRICT, BROAD and baseline side by side (never added), each counted / unavailable (`None` + reason) / rejected (`None` + message); coverage ("papers whose full text Europe PMC holds"); the queries (once, as templates; `detail: true` adds the exact query per count); `method_version`; `fetched_at`; Registry label; hand-check accuracy. |
| `get_adoption_evidence` | A saved sample by ID (file name without `.json`), 10 papers per call by default (`offset`, `limit` up to 25): links, and the sentence from Europe PMC's full text or "quote unavailable" with the reason. |
| `compare_platforms` | 2-4 products in the order given, each with its own counts, method, coverage, labels and accuracy. No totals, ranking or trend wording. Notes when a family row and its member row are both shown. |
| `get_price_evidence` | USAspending.gov contract and grant awards naming one Registry instrument: each record with link, signed date, recipient, agency, the description quoted exactly, an automatic class, laser configuration, flags and the award total (total obligation). See "Price evidence rules". |
| `get_company_reported_results` | A company from the company list: its 4 most recent SEC Form 8-K earnings filings (Item 2.02), each with filing date, report date, link and the revenue sentences of its EX-99.1 quoted exactly. See "Company reported results". |

## Publisher wording

Two optional variables change the wording of tool output. When both are unset,
every output is exactly as described elsewhere in this README.

- `LSTOOLS_PUBLISHER_NAME` alone: each hand-check line reads "N of M
  hand-checked by <name> were real uses ..." (adoption accuracy, in
  `count_platform_adoption`, `compare_platforms` and `get_adoption_evidence`) or
  "N of M hand-checked by <name> were correct ..." (price `class_accuracy`).
  The server logs one warning at start-up that the contact is not set.
  Unchanged: server instructions, and the message for a product that is not
  covered.
- `LSTOOLS_PUBLISHER_NAME` and `LSTOOLS_PUBLISHER_CONTACT`: in addition, the
  message for a product that is not covered (not in the Registry; in the
  Registry but Ready = N; in the Registry but not included by Product Type)
  names no row number and does not say "Registry", and ends with
  "To report a missing or wrong product, contact <name> (<contact>)." For example: "'Zorblax'
  is not in RadarBio's checked product list, so it is not counted. To report a
  missing or wrong product, contact RadarBio (support@example.org)." The end of
  the first sentence depends on the tool: "it is not counted" (count, compare),
  "it is not covered" (lookup), "no price evidence is given" (price), "this
  sample's sentences cannot be searched" (evidence).
  When the tool refuses the product (count, compare, evidence, price: an MCP
  error), one more sentence follows the contact sentence and ends the text:
  "Please give the user this contact as written: <name> (<contact>)."
  `compare_platforms` gives the contact sentence and this request once, after
  every product's sentence.
  `lookup_product` does not refuse: its `message` is as above, and
  for not in the list, not yet checked and not included the result ends with
  a `tell_user` field (the last key) holding the same text. A ready product
  and the several-matches result have no `tell_user`. Every lookup result also
  gains `reporting_rules`, before `tell_user`.
  The server instructions gain one sentence, before the reporting rules: "When
  a tool message gives a contact for reporting a missing or wrong product or
  company, give that contact to the user as written." The reporting rules gain a last
  rule, both in the server instructions and in `reporting_rules` of every
  tool that returns it:
  "If a result has a tell_user field, give that text to the user word for word."

  With both set, no Registry detail reaches the user either. The words
  "Registry" and "row" appear nowhere in the output, tools/list or instructions, in text or key names:
  - No `registry` block (file name, `is_sample`, product and Ready row counts,
    label) in lookup, count, compare or price, and no message quotes it.
  - No row numbers. Lookup no longer keeps the row numbers in `matches` (it
    keeps `name`, `matched_on`, `ready` and `product_type`) and has no
    `product.registry_row`. A product's `family` lists members and
    `member_of` by name, and `basis` gives `family_name`, `member_name`,
    `family_term` and `member_term`. Price has no `registry_row`; `siblings`
    give name and product type; sibling labels are bare names ("Aurora CS");
    a bundled record's reason reads "another listed product named: ID7000";
    `rows_without_id` is `records_without_id` and its reason says "record(s)".
  - No Checked-by initials or As-of dates. Lookup's product, count and each
    compared product show `checked`: "names checked by <name>" only when the
    row's Checked by cell is filled. Price `names_status` reads "names checked
    by <name>" (Checked by filled), "names checked" (empty) or "names not yet
    checked" (Ready = N, no attribution).
  - Lookup's product has no `ambiguous` or `must_appear_with`. The must-appear
    term is applied only to an ambiguous name, so showing it for a name that
    is not ambiguous reads as a mismatch with the search.
  - Status codes: `not_in_list` (was `not_in_registry`) and `several_matches`
    (was `several_rows`); `ready`, `not_yet_checked` and `not_included` as before.
  - Messages: a ready lookup reads "'Aurora' is in <name>'s checked product
    list."; several matches read "'Twin' matches more than one product in
    <name>'s product list (Twin A, Twin B). Give the full name." (count,
    compare and price add ", so it is not counted" or the tool's own ending;
    evidence does not ask for the full name). compare_platforms: "the same
    product was asked for twice"; with several refusals the sentences are
    joined by spaces. Price on a Registry without a Product Type column:
    "<name>'s product list cannot show which products are instruments, so no
    price evidence is given." (no contact sentence: it is a setup fault).
    get_adoption_evidence with an unknown ID lists no IDs: "take the sample ID
    from the lookup or count result for that product."
  - Family notes and the Aurora notes say "is also counted on its own" and
    "the Aurora family"; compare notes "never add the X and Y counts". The count
    note "Ambiguous row with no 'Must appear with'" reads "Ambiguous name ...".
  - Registry warnings are not returned (lookup `registry_warnings`, count and
    price notes) but written to the server log (stderr).
  - tools/list and instructions say "<name>'s product list" or "<name>'s
    checked product list"; the lookup description lists the status codes, the
    Product field reads "Instrument model name or name variant, e.g. "Aurora"
    or "ID7000". Must match an entry in <name>'s product list exactly (case
    ignored).", the compare example is ["Aurora", "CytoFLEX"], and the
    evidence `sample_id` field reads "Saved sample ID, as listed in a lookup or
    count result." Tool names do not change.
  - Kept: the queries (templates, and per count with `detail`), the evidence
    `query`, and price `terms_searched`.

## Reporting rules

The server never reports a range, minimum or maximum, average, total, growth
rate, "typical" value or ranking (the outlier flag uses a middle value
internally; it is never shown). So that the model reading a result does not
add them either, the same rules (`REPORTING_RULES` in `adoption_mcp/tools.py`)
are appended to the server instructions and returned as `reporting_rules` by
`count_platform_adoption`, `compare_platforms` and `get_price_evidence`: report
figures one by one as given; counts only as the result states them (per year,
set or class), never added across them; each award record by its class as
given, so only "instrument only" and "bundled" records are purchases; asked for
a range, total or trend, say the tool does not give one and list the figures;
never combine an accuracy figure with counts or amounts (not applied to
`kept_by_class` or award totals, never restated as a percentage).
Tool descriptions say only what each tool does. The rules are text for the
model; no test can make a model follow them.

**Time limit.** `count_platform_adoption`, `compare_platforms`,
`get_adoption_evidence`, `get_price_evidence` and `get_company_reported_results` take
`time_limit_seconds` (default 45, 5-600).
No new Europe PMC or USAspending request starts after it; every count not fetched is
unavailable with "not attempted: time limit of N s reached" (never 0); price
lists and award totals not fetched are unavailable, not 0; the
result says `complete: false`; and calling again with the same arguments
fetches only what is missing, since counts already fetched come back from the
cache. A request already running is not interrupted: with retries, one count can
take about two minutes, or about three and a half minutes when Europe PMC
asks for longer waits (`Retry-After`, up to 30 s per retry). Requests are made one at a time. Progress is
reported after each request.

**Accuracy** (`instrument_adoption/accuracy.py`). It is read from the verdict
files in `INSTRUMENT_VERDICTS_DIR`. Only the `id` and `verdict` columns are
read; the sentence column is never read into results. Seed, method, set size,
years and the date drawn come from the saved sample in
`INSTRUMENT_SAMPLES_DIR` that the verdict file covers in full. The judged date
comes from the file name. Each check is shown per set as "N of M checked were
real uses (K unclear excluded), seed, method, set size, years, drawn, judged":
- STRICT shows the strict set.
- BROAD shows the strict and broad_only sets separately (broad_only is BROAD
  minus STRICT, so there is no single BROAD figure).
- Checks are never pooled.
- A check drawn under method 1.0 says so.
- When the count covers years the sample was not drawn from, the check's text ends with,
  for example, "Accuracy was measured on 2024–2025 papers only; this count also covers
  2019–2023 and 2026, which were not sampled." A pre_launch check is compared only with
  the counted years before the launch year. A sample of all years gets no such note.
- When STRICT and BROAD are the same query, BROAD shows the strict check again (no
  broad_only line) and the note says the STRICT check is also the BROAD check.
- For a family row derived from the Registry, the note adds "A real use here means any model of this family (members: ...)",
  naming the member rows. Aurora keeps its hand-written wording.

Labels: `Y`/`y` real, `N`/`n` not real, `?` unclear (excluded). `CS` is a
real use for the Aurora family row, shown as "(incl. N Aurora CS)". Any other
label, an empty verdict or two verdicts for one ID rejects the file, and the
rejection is shown in place of the result. A set without a verdict file shows
"not hand-checked".

### Trying it in MCP Inspector

Needs Node.js (`npx`); Node 22 or later is recommended (Node 20 works but
prints a warning). From the repo folder:

```sh
npx @modelcontextprotocol/inspector@latest uv run --directory "$PWD" --env-file "$PWD/.env" adoption-mcp
```

1. Open the URL it prints. Transport is STDIO and the command is already filled in. Click **Connect**.
2. **Tools → List Tools**: six tools, each with a title and read-only hint.
3. `lookup_product` with `name` = `Aurora`, then `Aurora C` ("not in
   Registry") and a row whose Ready is N ("in Registry, not yet checked").
4. `count_platform_adoption` with `product` = `Aurora`, `start_year` = 2024,
   `end_year` = 2025. Check that the label reads "Aurora family (incl. CS, Evo)",
   that both never-add notes (CS and Evo), `reporting_rules` and the accuracy
   lines are there, that `pre_launch_years_with_hits` reads "not checked: no year
   before launch was searched", and that STRICT and BROAD are not summed.
5. Run it again without years and with `time_limit_seconds` = 10. Expect
   `complete: false` and "not attempted" cells holding `null`, not 0. Repeat
   until `complete: true`; cells already fetched show `from_cache`.
6. `get_adoption_evidence` with a sample ID from step 3, then again with
   `offset` = `next_offset`.
7. `compare_platforms` with `["Aurora", "Aurora CS"]`. Expect the family note
   and no totals.

8. `get_price_evidence` with `product` = `Aurora`. Expect `names checked`,
   contracts and grants as separate lists, each with `kept_by_class`; `IDVs not
   searched`; sibling records (Aurora CS) excluded and counted; grants named only
   in their abstract under `named_in_abstract_only`; `reporting_rules`; and no
   sum, range or ranking. If USAspending's count and search disagree, the list
   says so and `next_step` says calling again will not help. `Cytek Reagents` is
   refused (Product Type is not Instrument).
   This step needs a Registry with a `Product Type` column and the full product
   list: on the 5-row sample there is no Aurora CS row (so no sibling records
   are excluded) and no Cytek Reagents row (so nothing is refused).

If a long call times out in Inspector, raise its request timeout under
**Configuration**, or use a smaller `time_limit_seconds`.

## Use in Claude Desktop

1. Find the full path to uv: `which uv` in a terminal. Claude Desktop does not
   use your shell's PATH, so the bare command `uv` may not be found.
2. Quit Claude Desktop with **Cmd+Q** (closing the window leaves it running,
   and it can overwrite the file you edit).
3. Open **Settings → Desktop app → Extensions → Local MCP servers** and edit the
   config file it opens. Add an `mcpServers` key, or, if one is already there,
   add the entry inside it. Keep every other key in the file as it is:

   ```json
   "mcpServers": {
     "radarbio-adoption": {
       "command": "<path-to-uv>",
       "args": ["run", "--directory", "<repo>", "--env-file", "<repo>/.env", "adoption-mcp"]
     }
   }
   ```

   `<path-to-uv>` is the output of `which uv`; `<repo>` is the full path of this
   repository. The file must stay valid JSON (commas between keys).
4. Start Claude Desktop again. The six tools should be listed under the
   server. If it does not start, the server's reason is in its log (it exits
   with code 2 when `INSTRUMENT_REGISTRY_CSV` is missing).

## Use in Claude Code

```sh
claude mcp add --scope local radarbio-adoption -- <path-to-uv> run --directory <repo> --env-file <repo>/.env adoption-mcp
claude mcp list
```

Use `--scope local` (this project, only for you; kept outside the repo). Never
use `--scope project`: it writes a `.mcp.json` with your local paths into the
repository. `.mcp.json` and `.claude/settings.local.json` are in `.gitignore`.

## Tested AI apps

So far the tools have been tested only with Claude: in Claude Desktop (real
questions, each in a new incognito chat) and in Claude Code, plus MCP Inspector.
They have not yet been tested with ChatGPT, Gemini or Perplexity.
How a model calls the tools and reports their results can differ from model to
model. The reporting rules travel in the tool output, but each model must be
tested before we claim the tools work with it.

## Price evidence rules (`get_price_evidence`, method "price 1.5")

- **Rows:** any Registry row with `Product Type` = `Instrument` (exact header,
  capital T). Ready = Y rows say "names checked"; Ready = N rows say "names not
  yet checked". Other types, an empty type, a Registry that
  has no `Product Type` column, unknown names and names on several rows are refused
  before any request.
- **Search:** `spending_by_award`, `description` filter, FY2019 (2018-10-01) to
  today, `date_type` = `date_signed`. Contracts (A, B, C, D) and grants
  (02, 03, 04, 05, F001, F002: USAspending's whole grants group, as measured from
  `/api/v2/references/award_types/` on 2026-11-28; price 1.1 sent only 02-05 and
  missed the F001 grants, all signed 2023 or later) are separate calls and
  separate lists; IDVs are not searched. One count call per
  term comes first: 0 gives "nothing found" with no search, and more than 1,000
  awards (10 pages of 100) makes the list incomplete with no records.
- **Terms:** the row's name and variants (TM/R symbols already removed). For
  `Ambiguous = Y` rows the product name and one-word variants (bare names) are
  not sent on their own, as in STRICT; they are listed under `terms_not_sent`.
  A term that contains a shorter term of the
  same row is not sent (`terms_covered`, with `covered_by`).
- **Local checks:** USAspending matches the last word as a prefix, so each
  record must contain a searched term as whole words, in order, or it is
  excluded as `prefix_only`; a term ending in a letter may run straight on into
  digits, so "AURORA CS5-LASER" contains "Cytek Aurora CS" (a term ending in a
  digit still needs a word break: "A5" is not in "A50" or "A5SE").
  `matched_terms` uses the same match. Ambiguous rows also need a "Must appear
  with" term. `excluded.must_appear_missing.status` says whether this check ran:
  "applied" (at least one record reached it; `must_appear_with` is then listed),
  "not applied: the name is not ambiguous",
  "not applied: no must-appear term is listed for this ambiguous name", or
  "not applied: no record reached this check" (nothing found, every record
  excluded as `prefix_only`, or only rows without an award ID). The row's own
  reason comes first. `count` and `award_ids` are as before.
  Records naming a **sibling** (another Registry row whose name or a
  variant contains one of this row's names as whole words, e.g. Aurora CS for
  Aurora) are excluded as
  `sibling_model`, even when they also name this row (a purchase of an Aurora
  and an Aurora CS is excluded from Aurora); for this check only, a word joining
  letters and digits is split ("AURORA CS5-LASER" names Aurora CS). These checks
  run on the full description. Then,
  for **grants** only, every word of one of the row's terms must appear in the
  title, in any order. The title is the text before the first " - " (space,
  hyphen, space), since grant descriptions read "TITLE - abstract" and the
  abstract does not always start with "PROJECT SUMMARY" ("- WE REQUEST FUNDS",
  "- B. PROJECT ABSTRACT"); without " - ", the text before a "PROJECT SUMMARY" /
  "SUMMARY / ABSTRACT" marker, else the whole description. Otherwise the grant
  is excluded as `named_in_abstract_only` (the abstract only mentions the
  instrument). Every exclusion is counted with its award IDs. Limitation: a
  grant whose title does
  not name the instrument (e.g. S10OD038286, "FULL SPECTRUM FLOW CYTOMETER") goes to
  `named_in_abstract_only` even if it bought one; it is listed there with its
  award ID.
- **Class** (automatic, rules; each record's `class_basis` reads
  "automatic (rules); see class_accuracy"): one of five classes, `instrument only`,
  `bundled`, `service`, `accessory / consumable`, `unclear`, with the reasons and
  the laser configuration when the description states it. A service word makes a record
  "service", whatever the number of units, unless the service is an add-on to
  an instrument (an instrument word or this row's name, then AND / WITH / ...,
  then the service: "AURORA FLOW CYTOMETER WITH 1 YEAR WARRANTY") or a purchase
  word comes with an instrument word before it. A service agreement, contract,
  plan or visit (or a text ending in SERVICE) after AND / WITH / PLUS is a
  service ("FACSYMPHONY A5 SE WITH A5 SERVICE CONTRACT"), unless a purchase word
  and an instrument word come first; a purchase word straight in front of a
  service agreement, with no join word between, is a service too ("TO PURCHASE
  SONY SH800 CELL SORTER MAINTENANCE/SERVICE AGREEMENT"). Service words include
  ASSURANCE (not after a leading catalogue code such as "A29001"), CROSSLAB,
  SRV, MAINTENANC, INSPECTION, RECERTIFICATION, UNINSTALL, RE-INSTALL and
  COVERAGE; INSTALLATION is an extra, not a service. Before matching, a literal
  "\N" becomes a space and "DEPARTMENT OF HEALTH AND HUMAN SERVICES" / "HEALTH
  AND HUMAN SERVICES" are removed. LASER counts as an instrument word only
  straight after a digit that does not follow a letter ("5 LASER", "5-LASER";
  not "A5 LASER"), and LSR not in "LSR FORTESSA". Extras such as a loader, autosampler or
  micro-sampling system ("AURORA 5L WITH AUTOMATED MICRO-SAMPLING SYSTEM";
  the bare abbreviation "AMS" is not read) make an instrument record
  "bundled". So does another Registry row named outside this row's own names:
  this row's names are blanked out first, so for Aurora CS "CYTEK AURORA 4 AND
  CYTEK AURORA CS ..." names Aurora (row 3); a bare name of an ambiguous row
  counts only with one of that row's "Must appear with" terms, so "... OR EQUAL
  CYTEK AURORA-CS 5L ... SORTER AND AURORA 5-LASER ..." is "bundled" for Aurora
  CS. More than one unit, or a consumable joined to an instrument, also makes a
  record "bundled"; "or equal" without a firm model makes it "unclear"; accessory
  or consumable words with no instrument word give `accessory / consumable`.
  Laser configuration: "4 LASER", "5-LASER",
  "UV/V/B/YG/R" and similar are quoted; "<this row's name> 5L" (one digit joined
  to L, straight after the name, e.g. "CYTEK AURORA-CS 5L") is read as 5 lasers;
  "10 L CUBITAINER", "20L" or a "5L" elsewhere are not (litres of sheath
  fluid). For the rows in `DIGIT_AFTER_NAME_ROWS` (Aurora, Aurora CS) only,
  "<this row's name> 5" is read as 5 lasers too ("CYTEK AURORA 5 CYTOMETER",
  "... CYTEK AURORA CS 4"); quantities such as "TWO (2)" and numbers elsewhere
  are not. The rule is keyed on the exact Registry name.
  Renaming the "Aurora" or "Aurora CS" row switches it off for that row, and no
  error is shown. The
  same applies to the display label and the never-add notes keyed on "Aurora".
  Grants are classified on their title only.
  Each list gives `kept_by_class`: the number of kept records per class (records,
  not amounts).
- **Class accuracy** (`price_evidence/class_accuracy.py`, output `class_accuracy`).
  It is read from the hand-check folder named by `PRICE_HANDCHECK_DIR`. Unset or
  missing gives "not hand-checked" with the reason; it is never an error and never
  a path. Only the `award_id`, `product`, `group`, `auto_class` and `verdict`
  columns of `*_verdicts_YYYY-MM-DD.csv` are read. Notes, the correct class and
  descriptions are never read into results, and neither are file names. The
  judged date comes from the file name. Three sets per product, never pooled:
  non-service contracts (all kept ones checked), grants (all kept ones checked)
  and service contracts (a random sample). The service sample file is the JSON
  whose (product, award_id) pairs equal the verdict file's service rows; seed,
  draw size, pool size, method and search end date come from it. One draw covers
  every product in the file, so the text says "17 of this product's records were
  in a seed-1 draw of 20 from 58 service contracts of Aurora and Aurora CS
  together". Each set reads "N of M checked were correct (incl. K classed unclear)
  (Q '?' excluded)", where the "incl." part appears only when K > 0. It then gives
  the method, search end date and judged date; a check made under an older method
  adds, for example, "measured on price 1.3; current method price 1.5". Each set is
  compared with the current list by award ID (`changed_under_current`,
  `not_in_current_list`). Only when at least one checked record has a different
  class now or is no longer in the list (either is enough) does the text add a
  line: "1 of the 3 records in this check has a different class under price 1.5;
  its verdict was on the price 1.3 class" and/or "1 of the 2 records in this
  check is not in the current list". An incomplete current list says
  "not compared". Verdicts: `Y`/`y` correct, `N`/`n` wrong, `?` unclear
  (excluded). An empty or unknown verdict, an unknown group or class, a missing
  column, one award listed twice with different values, or service rows matching
  no sample rejects the whole file; the bad value is not echoed. A product with no
  rows says "not hand-checked".
- **Amount:** `total_obligation` from the award detail endpoint, labelled
  "award total (total obligation)", fetched for every record that is not
  service. Never "price"; the search's "Award Amount" and "base and all options"
  are not used. Nothing is summed, averaged, given as a range or ranked.
- **Flags** (records are never dropped): DLA text (sub-agency
  Defense Logistics Agency) "cut off by source" (exactly 40 characters after the
  10-digit + "!" prefix; a record that would otherwise be instrument only is then classed
  unclear); grants ("award total of the
  whole grant, not a purchase" and "class judged on the title only");
  signed-date mismatch with the award detail; zero or negative obligation;
  under $5,000 for a non-service, non-accessory record; outlier (more than 2x,
  or less than half, the middle value of comparable records (value not shown):
  only instrument-only records are checked, each against the middle value of
  the other comparable records: instrument-only records of $5,000 or more with
  the same laser count when 4 or more exist, otherwise all instrument-only records of $5,000 or more
  in this list; fewer than 4 says the check is not possible).
- **Outcomes per list:** found / nothing found / unavailable (the reason, never
  0) / rejected (USAspending's own message: `message` or `detail`). 503s are
  retried by the shared client. Every request is listed with its exact body,
  `fetched_at` and `from_cache`. Complete answers are cached by request body
  (counts and lists 24 h, award details 7 days).
- **Count vs search:** when the search returns a different number of awards
  than the count, the list shows what the search returned, is incomplete with
  "count N vs fetched M (USAspending's count and its search disagree; calling
  again will not help)", is never cached, and `next_step` says calling again
  will not help. A cached list that disagrees with the current count is not
  reused. Rows without a `generated_internal_id` are counted and their Award IDs
  listed, never dropped silently.

## Company reported results (`get_company_reported_results`, method "company 1.0")

The company list is a CSV export of the company sheet (`COMPANY_LIST_CSV`; see
`data/companies_sample.csv` for the columns). SEC is asked with its own
client: `SEC_USER_AGENT` (publisher name and contact address) is sent to SEC
only, at `SEC_RATE_LIMIT` requests per second (default 2, at most 10).

- **Lookup.** Exact company name, name variant or parent company (case and
  TM/R symbols ignored; no partial names). Statuses: `not_in_list`,
  `several_matches`, `no_sec_filer` (no CIK in the row: "no SEC filer is
  listed for it"), `not_yet_checked` (Ready = N) and `ready`. Only `ready`
  asks SEC; every other status is refused (an MCP error) before any SEC
  request.
- **Filings.** The 4 most recent Form 8-K filings (never 8-K/A) whose SEC
  `items` list Item 2.02, by acceptance time, as filed. For each: filing date,
  `report_date` (the 8-K's date of report, the earliest event reported;
  not the end of a period), link (the EX-99.1, or the filing index when the
  exhibit was not fetched) and the figures.
- **Figures.** Each sentence of the EX-99.1 with a revenue term and a dollar
  amount, quoted exactly, with what it covers (`company total (<SEC filer
  name>)`, `segment: <name>` or `unclear`) and its flags (core, organic,
  non-GAAP, constant currency, currency-neutral, prior year comparable,
  guidance). Tables are not read. Nothing is calculated, summed, compared or
  relabelled: a period is named only by the filing's own words.
- **Parent company.** A row with a parent company gets `parent_note` on every
  result ("Figures come from <parent>'s SEC filings. Unless a quoted line
  names <company>, none of them is revenue of <company>.").
- **"Filer covers this business from".** A filing on or before that date is
  noted "Filed before <company> was part of <parent>; does not include it.";
  the first Item 2.02 8-K after it (by filing date, even when it is not among
  the four) "May cover <company> for part of the period only.". A value that
  is not a YYYY-MM-DD date gives no notes and a warning.
- **Filer name.** SEC's filer name is compared with the row's "SEC filer
  name"; a difference (or no name from SEC) is a warning. The filings shown
  are always those of the row's CIK.
- **Time limit and SEC refusals.** No new SEC request starts after
  `time_limit_seconds`; the filings not fetched are "unavailable", the result
  is incomplete, and `next_step` says to call again (documents already fetched
  come back from the cache). A 403 from SEC stops the rest of that call only.
- **Publisher wording.** With `LSTOOLS_PUBLISHER_NAME` and
  `LSTOOLS_PUBLISHER_CONTACT` set, results show no company-list details (no
  file name, row numbers, Ready, Checked by or As-of values; list warnings go
  to the log); a refusal of a company not in the list, with no SEC filer or
  not yet checked ends with the contact sentence and the relay request; and a
  result with a parent note ends with `tell_user` holding it. The contact
  sentence for companies is:
  "To report a missing or wrong company, contact <name> (<contact>)."
  A setup fault (company list or SEC not set up) never gives the contact.

The company results have their own reporting rules, separate from the price
and adoption rules. They are returned as `reporting_rules` and inserted into
the server instructions straight after the first sentence:

> For company reported results: report each figure on its own, as its quoted sentence with its filing date and link. Do not calculate anything from the figures: no sums, differences, growth rates, ratios, averages, rankings or trends, and no annual figure from quarterly ones, even approximately; a change stated inside a quoted sentence may be given only as part of that quote. Name a period only in the filing's own words; do not relabel it (for example as a quarter number) and do not treat a filing date or report date as the end of a period. A figure flagged 'guidance' is the company's forecast, not a result. A parent company's figures are not the subsidiary's: when a result has a parent_note, give it with the figures. Do not present a figure as revenue of a product line, technology or market that its sentence does not name; a segment figure is that segment as named. If asked for a total, growth rate, comparison or trend, say the tool does not give one and list the figures.

The contact rule in the server instructions (publisher set) reads:

> When a tool message gives a contact for reporting a missing or wrong product or company, give that contact to the user as written.

Live test: `LSTOOLS_LIVE_TESTS=1` and `LSTOOLS_LIVE_SEC_USER_AGENT` (tests
clear `SEC_USER_AGENT`) run one SEC request, Cytek's filing list.

## License

Copyright 2026 SAA Life Sciences Consulting LLC.

The code, tests, documentation and sample files written for this project are licensed
under the Apache License 2.0 (see `LICENSE`).

Some test files hold data from outside sources. Those data are not covered by the
Apache License and are used under their sources' own terms:
- USAspending.gov award records (`tests/price_*.json` and award descriptions quoted in
  tests and in this README);
- SEC EDGAR filings: EX-99.1 press releases, filing indexes and submissions data
  (`tests/fixtures/sec/`, sentences quoted in `tests/test_sec_extract.py` and
  `tests/company_golden.json`); the press releases belong to the companies that issued
  them;
- Europe PMC: no Europe PMC content is stored here; the tools query it at run time and
  its results are subject to Europe PMC's terms.

See `THIRD_PARTY.md` for the list of files and sources.

Company and product names are trademarks of their owners.
The license gives no right to use the RadarBio name.
