"""Failure reasons per call, one try for non-open-access full text, plain
titles and the hand-check CSV row."""

import ssl

import httpx

from instrument_adoption.europepmc import EuropePMC
from instrument_adoption.handcheck import CSV_COLUMNS, csv_row, describe_call, plain_title
from instrument_adoption.sampling import QUOTE_UNAVAILABLE, SampledPaper, load_paper
from lstools_common.http import failure_reason

from .conftest import make_http
from .test_http_cache import URL, sequence_handler
from .test_sampling import GOOD_XML

# ---- HTTP failure reasons ----------------------------------------------------


def test_timeout_reason_and_none_never_zero():
    h = sequence_handler([httpx.ReadTimeout("slow")])
    r = make_http(h, max_retries=2).get_json_result(URL)
    assert r.value is None and r.reason == "timeout" and r.attempts == 3


def test_http_500_reason():
    r = make_http(sequence_handler([httpx.Response(500)]), max_retries=1).get_text_result(URL)
    assert r.value is None and r.reason == "http 500" and r.attempts == 2


def test_ssl_reason():
    exc = httpx.ConnectError("handshake failed")
    exc.__cause__ = ssl.SSLError("CERTIFICATE_VERIFY_FAILED")
    r = make_http(sequence_handler([exc]), max_retries=0).get_json_result(URL)
    assert r.value is None and r.reason == "ssl" and r.attempts == 1


def test_connect_reason():
    assert failure_reason(httpx.ConnectError("refused")) == "connect"


def test_invalid_json_reason():
    r = make_http(sequence_handler([httpx.Response(200, content=b"<html>")])).get_json_result(URL)
    assert r.value is None and r.reason == "invalid JSON in 200 response"


def test_per_call_max_retries_zero_means_one_try():
    h = sequence_handler([httpx.Response(503)])
    r = make_http(h, max_retries=3).get_text_result(URL, max_retries=0)
    assert r.reason == "http 503" and len(h.calls) == 1


def test_success_has_no_reason():
    r = make_http(sequence_handler([httpx.Response(200, json={"a": 1})])).get_json_result(URL)
    assert r.value == {"a": 1} and r.reason is None and r.attempts == 1


# ---- load_paper: open access, one try, reasons --------------------------------


class Api:
    def __init__(self, *, oa="Y", fulltext=None, meta_status=200):
        self.oa, self.fulltext, self.meta_status = oa, fulltext, meta_status
        self.fulltext_calls = 0

    def __call__(self, request):
        if request.url.path.endswith("/fullTextXML"):
            self.fulltext_calls += 1
            item = self.fulltext or httpx.Response(200, text=GOOD_XML)
            if isinstance(item, Exception):
                raise item
            return item
        if self.meta_status != 200:
            return httpx.Response(self.meta_status)
        return httpx.Response(200, json={"hitCount": 1, "resultList": {"result": [{
            "id": "1", "source": "MED", "pmcid": "PMC1", "pubYear": "2023",
            "title": "T&lt;sub&gt;H&lt;/sub&gt;17 cells", "isOpenAccess": self.oa}]}})


def _selected(which="strict"):
    return SampledPaper(set=which, source="MED", id="1", pmcid=None, europepmc_url="u")


def test_non_open_access_gets_one_try_and_label(aurora):
    api = Api(oa="N", fulltext=httpx.ReadTimeout("slow"))
    p = load_paper(EuropePMC(make_http(api, max_retries=3)), aurora, _selected())
    assert api.fulltext_calls == 1
    assert p.open_access is False
    assert p.quote == QUOTE_UNAVAILABLE
    assert p.quote_note == "not open access; full text unavailable (Europe PMC: timeout)"
    assert p.calls[1]["call"] == "fulltext" and p.calls[1]["reason"] == "timeout"


def test_open_access_failure_still_retried(aurora):
    api = Api(oa="Y", fulltext=httpx.Response(500))
    p = load_paper(EuropePMC(make_http(api, max_retries=2)), aurora, _selected())
    assert api.fulltext_calls == 3
    assert p.quote_note == "full text unavailable (Europe PMC: http 500)"


def test_non_open_access_that_loads_is_used(aurora):
    p = load_paper(EuropePMC(make_http(Api(oa="N"), max_retries=3)), aurora, _selected())
    assert p.open_access is False and "Cytek Aurora" in p.quote
    assert [c["ok"] for c in p.calls] == [True, True]


def test_metadata_failure_reason_recorded(aurora):
    p = load_paper(EuropePMC(make_http(Api(meta_status=404))), aurora, _selected())
    assert "metadata unavailable (http 404)" in p.quote_note
    assert p.calls[0] == {"call": "metadata", "ok": False, "reason": "http 404",
                          "attempts": 1, "seconds": p.calls[0]["seconds"]}


# ---- titles and CSV ------------------------------------------------------------


def test_plain_title_unescapes_and_strips_tags():
    assert plain_title("T&lt;sub&gt;H&lt;/sub&gt;17 lineage") == "TH17 lineage"
    assert plain_title("<i>Tillandsia usneoides</i> Extract") == "Tillandsia usneoides Extract"
    assert plain_title("Ormdl3 &amp;amp; β-cells") == "Ormdl3 & β-cells"
    assert plain_title("αPD1/αCTLA4 < 5 and > 2") == "αPD1/αCTLA4 < 5 and > 2"
    assert plain_title(None) is None


def test_csv_row_plain_title_empty_verdict_and_call_log(aurora):
    api = Api(oa="N", fulltext=httpx.Response(500))
    p = load_paper(EuropePMC(make_http(api)), aurora, _selected())
    row = csv_row(5, p, flag_term="Aurora CS")
    assert tuple(row) == CSV_COLUMNS
    assert row["title"] == "TH17 cells"
    assert p.title == "T&lt;sub&gt;H&lt;/sub&gt;17 cells"  # raw kept on the paper / JSON
    assert row["verdict"] == "" and row["sentence"] == "" and row["open_access"] == "N"
    assert row["fulltext_call"].startswith("failed: http 500 (1 try, ")


def test_describe_call():
    assert describe_call({"ok": True, "reason": None, "attempts": 2, "seconds": 1.5}) == \
        "ok (2 tries, 1.5s)"
    assert describe_call(None) == ""
