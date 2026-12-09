# Third-party data in this repository

The Apache License 2.0 in `LICENSE` covers the code, tests, documentation and sample files
written for this project. The data listed below come from outside sources and are
not under the Apache License; they remain under their sources' own terms. They are kept as
test fixtures, unchanged except where noted.

## USAspending.gov

Award records returned by the USAspending.gov API (`api.usaspending.gov/api/v2/`).

| File | What it holds |
|---|---|
| `tests/price_aurora_records.json` | 86 contract and 18 grant search rows for the term "Cytek Aurora", FY2019 to date, fetched 2026-11-27 and 2026-11-28: award ID, description, amounts, dates, recipient, awarding agency. 14 of the grant descriptions include the grant's full project abstract. |
| `tests/price_s10_grants.json` | 4 grant records (award ID, description with the full project abstract, signed date), fetched 2026-11-27. |
| `tests/price15_descriptions.json` | 42 contract descriptions with their award IDs, as returned by USAspending; the `group`, `expected_class` and `known_gap` fields were written for this project. |
| `tests/price15_aurora_golden.json` | Award IDs from the two Aurora files above, with the class this project's code gives each one. |
| `tests/test_price_classify.py`, `tests/test_price15.py`, `tests/test_price_evidence.py`, `tests/test_price_siblings.py`, `tests/test_must_appear_status.py`, `tests/test_publisher_hide.py`, `tests/test_price_textmatch.py` | Award descriptions (and some award IDs) quoted in test cases, taken from USAspending results. |
| `README.md` | Some award descriptions and award IDs quoted as examples. |

## SEC EDGAR

Documents served by the U.S. Securities and Exchange Commission's EDGAR system
(`data.sec.gov` and `www.sec.gov/Archives/edgar/data/`), fetched 2026-12-07.

The EX-99.1 exhibits are earnings press releases written and filed by the companies named
below; the press releases belong to the companies that issued them. In each exhibit except
Waters', every email address was replaced by the text "[address removed]"; nothing else was
changed. The Waters exhibit is byte-for-byte as fetched.

| File (in `tests/fixtures/sec/`) | What it holds |
|---|---|
| `exhibit_0001193125-26-447300.htm` | Cytek Biosciences, Inc.: EX-99.1 press release, complete (2 email addresses replaced) |
| `exhibit_0001090872-26-000082.htm` | Agilent Technologies, Inc.: EX-99.1 press release, complete (2 email addresses replaced) |
| `exhibit_0001193125-26-444400.htm` | Waters Corporation: EX-99.1 press release, complete, byte-for-byte |
| `exhibit_0000313616-26-000201.htm` | Danaher Corporation: EX-99.1 press release, complete (2 email addresses replaced) |
| `exhibit_0000012208-26-000057.htm` | Bio-Rad Laboratories, Inc.: EX-99.1 press release, complete (2 email addresses replaced) |
| `exhibit_0000097745-26-000173.htm` | Thermo Fisher Scientific Inc.: EX-99.1 press release, complete (2 email addresses replaced) |
| `index_0001193125-26-447300.htm` | EDGAR filing index page of the Cytek filing above |
| `index_0000313616-26-000201.htm` | EDGAR filing index page of the Danaher filing above |
| `index_0000012208-26-000057.htm` | EDGAR filing index page of the Bio-Rad filing above |
| `submissions_CIK0000313616.json` | EDGAR submissions data for Danaher (CIK 313616): company details and list of recent filings |
| `submissions_CIK0001831915.json` | EDGAR submissions data for Cytek Biosciences (CIK 1831915): company details and list of recent filings |

Text from these documents also appears in:

| File | What it holds |
|---|---|
| `tests/fixtures/sec/` | The files above. |
| `tests/test_sec_extract.py` | Sentences quoted from the six exhibits above, and two sentences quoted from Cytek's 8-K filed 2026-02-26 (EX-99.1). |
| `tests/company_golden.json` | Sentences and short excerpts quoted from the Cytek, Danaher and Waters exhibits, as returned by this project's tool. |
| `tests/company_fakes.py`, `tests/sec_fakes.py` | Accession numbers, filing dates and SEC filer names. |

## Europe PMC

No Europe PMC content is stored in this repository: the test responses, paper titles and
sentences are made up. The tools query Europe PMC (`www.ebi.ac.uk/europepmc/webservices/rest/`)
at run time; its results are subject to Europe PMC's terms.

## Names

Company and product names in the code, tests, sample files (`data/`) and documentation are
trademarks of their owners.
