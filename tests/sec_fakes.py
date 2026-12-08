"""Offline SEC for tests (company reported results, Part 2).

Submissions and filing indexes come from tests/fixtures/sec (copied byte-for-byte from the
2026-12-07 probe; no headers, meta or report files). A filing index without a fixture is a
small made-up page with one EX-99.1 row. Every exhibit is a short made-up HTML body.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx

from company_results.companies import Company

from .conftest import FakeClock, make_http

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sec"

# Made up; no "@" on purpose (nothing that looks like a real address in tests).
UA = "test-publisher contact.example.invalid"
EXHIBIT_BODY = "<html><body><p>Exhibit 99.1 (made-up test body)</p></body></html>"

SUBMISSIONS = "https://data.sec.gov/submissions/CIK{}.json"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data"

CYTEK_CIK10 = "0001831915"
DANAHER_CIK10 = "0000313616"
CYTEK_LATEST = "0001193125-26-447300"
DANAHER_LATEST = "0000313616-26-000201"
BIORAD_LATEST = "0000012208-26-000057"

# The 4 most recent Item 2.02 8-Ks in the fixtures, newest first.
CYTEK_FOUR = ["0001193125-26-447300", "0001193125-26-335212", "0001193125-26-211948",
              "0001193125-26-076768"]
DANAHER_FOUR = ["0000313616-26-000201", "0000313616-26-000163", "0000313616-26-000109",
                "0000313616-26-000004"]
CYTEK_JAN = "0001193125-26-011748"    # 5th: filed 2026-01-13
DANAHER_JAN = "0000313616-26-000002"  # 5th: filed 2026-01-12

CYTEK_EX991_URL = f"{ARCHIVES}/1831915/000119312526447300/d186499dex991.htm"


def index_url(cik: str, accession: str) -> str:
    return f"{ARCHIVES}/{int(cik)}/{accession.replace('-', '')}/{accession}-index.htm"


def made_up_ex991_url(cik: str, accession: str) -> str:
    """Exhibit URL that synthetic_index() lists for a filing without an index fixture."""
    return f"{ARCHIVES}/{int(cik)}/{accession.replace('-', '')}/ex991.htm"


def synthetic_index(cik: str, accession: str, *, ex_type: str = "EX-99.1",
                    href: str | None = None) -> str:
    nodash = accession.replace("-", "")
    href = href or f"/Archives/edgar/data/{int(cik)}/{nodash}/ex991.htm"
    name = href.rsplit("/", 1)[-1]
    return (
        '<html><body><table class="tableFile" summary="Document Format Files">\n'
        '<tr><th scope="col">Seq</th><th scope="col">Description</th>'
        '<th scope="col">Document</th><th scope="col">Type</th><th scope="col">Size</th></tr>\n'
        f'<tr><td scope="row">1</td><td scope="row">8-K</td><td scope="row">'
        f'<a href="/ix?doc=/Archives/edgar/data/{int(cik)}/{nodash}/main8k.htm">main8k.htm</a>'
        ' &nbsp;&nbsp;<span style="color: green">iXBRL</span></td>'
        '<td scope="row">8-K</td><td scope="row">100</td></tr>\n'
        f'<tr><td scope="row">2</td><td scope="row">{ex_type}</td><td scope="row">'
        f'<a href="{href}">{name}</a></td><td scope="row">{ex_type}</td>'
        '<td scope="row">100</td></tr>\n'
        "</table></body></html>"
    )


RECENT_KEYS = ("accessionNumber", "filingDate", "reportDate", "acceptanceDateTime", "form",
               "items", "primaryDocument")


def submissions_json(name: str, rows: list[dict]) -> dict:
    """A made-up submissions answer: same shape as SEC's (column arrays in filings.recent)."""
    return {"cik": "0000000042", "name": name,
            "filings": {"recent": {k: [r.get(k, "") for r in rows] for k in RECENT_KEYS},
                        "files": []}}


def eight_k(accession: str, accepted: str, *, form: str = "8-K", items: str = "2.02,9.01",
            filing_date: str | None = None, report_date: str | None = None) -> dict:
    day = accepted[:10]
    return {"accessionNumber": accession, "acceptanceDateTime": accepted, "form": form,
            "items": items, "filingDate": filing_date or day, "reportDate": report_date or day,
            "primaryDocument": "main8k.htm"}


class FakeSEC:
    """httpx handler. overrides: full URL -> httpx.Response, or a callable(request)."""

    def __init__(self, overrides: dict | None = None) -> None:
        self.overrides = dict(overrides or {})
        self.requests: list[httpx.Request] = []

    @property
    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url in self.overrides:
            answer = self.overrides[url]
            return answer(request) if callable(answer) else answer
        host, path = request.url.host, request.url.path
        if host == "data.sec.gov":
            m = re.fullmatch(r"/submissions/CIK(\d{10})\.json", path)
            f = FIXTURES / f"submissions_CIK{m.group(1)}.json" if m else None
            if f is not None and f.is_file():
                return httpx.Response(200, content=f.read_bytes(),
                                      headers={"content-type": "application/json"})
        if host == "www.sec.gov":
            m = re.fullmatch(r"/Archives/edgar/data/(\d+)/(\d{18})/(\d{10}-\d{2}-\d{6})-index\.htm",
                             path)
            if m:
                f = FIXTURES / f"index_{m.group(3)}.htm"
                body = (f.read_text("utf-8") if f.is_file()
                        else synthetic_index(m.group(1), m.group(3)))
                return httpx.Response(200, text=body, headers={"content-type": "text/html"})
            if re.fullmatch(r"/Archives/edgar/data/\d+/\d{18}/[^/]+\.htm", path):
                return httpx.Response(200, text=EXHIBIT_BODY,
                                      headers={"content-type": "text/html"})
        return httpx.Response(404, text="not found")


def counting(status: int, then: httpx.Response | None = None, *, times: int = 10**9):
    """Answer `status` for the first `times` calls, then `then`."""
    calls = {"n": 0}

    def answer(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= times or then is None:
            return httpx.Response(status, text=f"made-up {status}")
        return then

    return answer


def make_edgar(fake: FakeSEC, clock: FakeClock | None = None, cache=None):
    from company_results.edgar import Edgar
    http = make_http(fake, clock, rate_per_sec=2.0, max_retries=2, user_agent=UA)
    return Edgar(http, cache)


def cytek(**kw) -> Company:
    base = dict(name="Cytek Biosciences", cik="1831915", ready=True, row_number=3,
                sec_filer_name="Cytek Biosciences, Inc.")
    return Company(**{**base, **kw})


def beckman(**kw) -> Company:
    base = dict(name="Beckman Coulter", parent="Danaher", cik="313616", ready=True,
                row_number=4, sec_filer_name="DANAHER CORP /DE/")
    return Company(**{**base, **kw})
