import datetime as dt

import httpx
import pytest

from instrument_adoption import settings
from instrument_adoption.europepmc import EuropePMC
from instrument_adoption.handcheck import flag_mentions, to_markdown
from instrument_adoption.registry import Product
from instrument_adoption.sampling import QUOTE_UNAVAILABLE, sample

from .conftest import make_http

TODAY = dt.date(2026, 11, 22)

GOOD_XML = (
    "<article><body><sec sec-type='methods'><title>Methods</title>"
    "<p>Cells were acquired on a Cytek Aurora CS sorter. Data | were analysed.</p>"
    "</sec></body></article>"
)


class FakeAPI:
    """Routes Europe PMC search (idlist / lite) and fullTextXML requests."""

    def __init__(self, ids, *, page_size=2, fail_fulltext=(), fail_meta=(),
                 fail_idlist=False, no_pmcid=(), xml=GOOD_XML, reverse=False):
        self.ids = list(reversed(ids)) if reverse else list(ids)
        self.page_size = page_size
        self.fail_fulltext = set(fail_fulltext)
        self.fail_meta = set(fail_meta)
        self.fail_idlist = fail_idlist
        self.no_pmcid = set(no_pmcid)
        self.xml = xml
        self.search_queries = []
        self.fulltext_calls = []
        self.meta_calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/fullTextXML"):
            pmcid = path.split("/")[-2]
            self.fulltext_calls.append(pmcid)
            if pmcid in self.fail_fulltext:
                return httpx.Response(500, json={"status": 500})
            return httpx.Response(200, text=self.xml)
        params = request.url.params
        if params["resultType"] == "idlist":
            self.search_queries.append(params["query"])
            if self.fail_idlist:
                return httpx.Response(503)
            start = 0 if params["cursorMark"] == "*" else int(params["cursorMark"])
            page = self.ids[start:start + self.page_size]
            nxt = str(start + self.page_size) if page else params["cursorMark"]
            return httpx.Response(200, json={
                "hitCount": len(self.ids), "nextCursorMark": nxt,
                "resultList": {"result": [
                    {"id": i, "source": "MED",
                     **({} if i in self.no_pmcid else {"pmcid": f"PMC{i}"})}
                    for i in page
                ]},
            })
        if params["resultType"] == "lite":
            ext_id = params["query"].split()[0].split(":")[1]
            self.meta_calls.append(ext_id)
            if ext_id in self.fail_meta:
                return httpx.Response(500)
            return httpx.Response(200, json={"hitCount": 1, "resultList": {"result": [{
                "id": ext_id, "source": "MED", "title": f"Paper {ext_id}",
                "journalTitle": "J Test", "pubYear": "2023",
                **({"doi": f"10.1/{ext_id}"} if ext_id != "3" else {}),
                **({} if ext_id in self.no_pmcid else {"pmcid": f"PMC{ext_id}"}),
            }]}})
        raise AssertionError(f"unexpected request {request.url}")


def make_epmc(api: FakeAPI) -> EuropePMC:
    return EuropePMC(make_http(api, max_retries=1))


def run(product, which, n, year=None, api=None, seed=1, **kw):
    api = api or FakeAPI([str(i) for i in range(1, 11)])
    return sample(product, which, n, year, epmc=make_epmc(api), seed=seed,
                  today=lambda: TODAY, **kw), api


# ---- queries -----------------------------------------------------------------

def test_broad_only_query_exact(aurora):
    res, api = run(aurora, "broad_only", 3)
    assert res.query == (
        '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora" '
        'OR (METHODS:"Aurora" AND METHODS:"Cytek")) AND NOT (METHODS:"Cytek Aurora" OR '
        'METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora") AND NOT SRC:PPR'
    )
    assert api.search_queries[0] == res.query


def test_strict_query_with_year(aurora):
    res, _ = run(aurora, "strict", 3, year=2023)
    assert res.query == ('(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR '
                         'METHODS:"Cytek® Aurora") AND PUB_YEAR:2023 AND NOT SRC:PPR')


def test_pre_launch_default_years(aurora):  # launch 2017 -> window 2015, 2016
    res, _ = run(aurora, "pre_launch", 3)
    assert res.years_searched == [2015, 2016]
    assert res.query == (
        '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora" '
        'OR (METHODS:"Aurora" AND METHODS:"Cytek")) '
        "AND (PUB_YEAR:2015 OR PUB_YEAR:2016) AND NOT SRC:PPR"
    )


def test_pre_launch_single_year(aurora):
    res, _ = run(aurora, "pre_launch", 3, year=2016)
    assert "AND PUB_YEAR:2016 AND NOT SRC:PPR" in res.query


def test_pre_launch_rejects_year_at_or_after_launch(aurora):
    with pytest.raises(ValueError):
        run(aurora, "pre_launch", 3, year=2017)


def test_pre_launch_needs_launch_year():
    with pytest.raises(ValueError):
        run(Product(name="X", company="C"), "pre_launch", 3)


def test_unknown_which(aurora):
    with pytest.raises(ValueError):
        run(aurora, "everything", 3)


def test_broad_only_empty_when_strict_equals_broad():
    res, api = run(Product(name="Attune NxT", company="T"), "broad_only", 5)
    assert res.population == 0 and res.papers == [] and res.query is None
    assert api.search_queries == []
    assert any("same query" in n for n in res.notes)


# ---- sampling ----------------------------------------------------------------

def test_cursor_paging_collects_all_ids(aurora):
    res, api = run(aurora, "strict", 20)
    assert res.population == 10
    assert len(api.search_queries) == 6  # 5 pages of 2 + 1 empty page
    assert len(res.papers) == 10
    assert any("all returned" in n for n in res.notes)


def test_same_seed_same_sample_regardless_of_server_order(aurora):
    ids = [str(i) for i in range(1, 51)]
    a, _ = run(aurora, "strict", 5, api=FakeAPI(ids), seed=1)
    b, _ = run(aurora, "strict", 5, api=FakeAPI(ids, reverse=True), seed=1)
    c, _ = run(aurora, "strict", 5, api=FakeAPI(ids), seed=2)
    pick = lambda r: [p.id for p in r.papers]  # noqa: E731
    assert pick(a) == pick(b)
    assert pick(a) != pick(c)
    assert len(set(pick(a))) == 5


def test_seed_generated_and_recorded_when_none(aurora):
    res, _ = run(aurora, "strict", 2, seed=None)
    assert isinstance(res.seed, int)


def test_paper_fields(aurora):
    res, _ = run(aurora, "strict", 10)
    p = next(p for p in res.papers if p.id == "1")
    assert p.title == "Paper 1" and p.year == 2023 and p.journal == "J Test"
    assert p.europepmc_url == "https://europepmc.org/article/MED/1"
    assert p.doi_url == "https://doi.org/10.1/1"
    assert p.sentences == ["Cells were acquired on a Cytek Aurora CS sorter."]
    assert p.quote == "Cells were acquired on a Cytek Aurora CS sorter."
    assert next(p for p in res.papers if p.id == "3").doi_url is None


def test_fulltext_500_keeps_paper_with_quote_unavailable(aurora):
    api = FakeAPI(["1", "2", "3"], fail_fulltext={"PMC2"})
    res, _ = run(aurora, "strict", 3, api=api)
    assert [p.id for p in res.papers] == ["1", "2", "3"]
    p2 = res.papers[1]
    assert p2.quote == QUOTE_UNAVAILABLE and p2.sentences == []
    assert p2.title == "Paper 2"  # metadata still there
    assert "full text unavailable" in p2.quote_note
    assert api.fulltext_calls.count("PMC2") == 2  # retried once, then gave up
    assert res.papers[0].quote != QUOTE_UNAVAILABLE


def test_metadata_failure_keeps_paper(aurora):
    res, _ = run(aurora, "strict", 3, api=FakeAPI(["1", "2", "3"], fail_meta={"1"}))
    p = res.papers[0]
    assert p.title is None and p.year is None
    assert "metadata unavailable" in p.quote_note
    assert p.quote != QUOTE_UNAVAILABLE  # PMCID from idlist still gives full text


def test_no_pmcid_gives_quote_unavailable(aurora):
    res, api = run(aurora, "strict", 2, api=FakeAPI(["1", "2"], no_pmcid={"2"}))
    assert res.papers[1].quote == QUOTE_UNAVAILABLE
    assert "no PMCID" in res.papers[1].quote_note
    assert "PMC2" not in api.fulltext_calls


def test_no_matching_sentence_is_unavailable_not_guessed(aurora):
    xml = "<article><body><sec sec-type='methods'><p>Nothing relevant.</p></sec></body></article>"
    res, _ = run(aurora, "strict", 1, api=FakeAPI(["1"], xml=xml))
    assert res.papers[0].quote == QUOTE_UNAVAILABLE
    assert "no sentence" in res.papers[0].quote_note


def test_idlist_failure_returns_no_papers(aurora):
    res, _ = run(aurora, "strict", 3, api=FakeAPI(["1"], fail_idlist=True))
    assert res.population is None and res.papers == []
    assert any("unavailable" in n for n in res.notes)


def test_population_too_large(aurora):
    res, _ = run(aurora, "strict", 3, max_population=5)
    assert res.population is None and res.papers == []
    assert any("exceeds" in n for n in res.notes)


def test_broad_only_terms_include_company_sentence(aurora):
    xml = ("<article><body><sec sec-type='methods'><p>Aurora A plasmid was used. "
           "Cells were run on a Cytek FACScan.</p></sec></body></article>")
    res, _ = run(aurora, "broad_only", 1, api=FakeAPI(["1"], xml=xml))
    assert res.papers[0].sentences == ["Aurora A plasmid was used.",
                                       "Cells were run on a Cytek FACScan."]


# ---- markdown -----------------------------------------------------------------

def test_markdown_table(aurora):
    api = FakeAPI(["1", "2"], fail_fulltext={"PMC2"})
    res, _ = run(aurora, "strict", 2, api=api)
    md = to_markdown([res], title="Hand-check", flag_term="Aurora CS")
    assert "| # | set | year | title | link | sentence | my verdict | Aurora CS? |" in md
    row1 = next(line for line in md.splitlines() if line.startswith("| 1 |"))
    assert row1.endswith("| Y |")
    assert "Data \\| were" not in row1  # sentence split before the pipe text
    row2 = next(line for line in md.splitlines() if line.startswith("| 2 |"))
    assert QUOTE_UNAVAILABLE in row2 and row2.endswith("|  |  |")


def test_flag_mentions():
    assert flag_mentions(["on a Cytek Aurora CS"], "Aurora CS") == "Y"
    assert flag_mentions(["on a Cytek Aurora"], "Aurora CS") == "N"
    assert flag_mentions([], "Aurora CS") == ""


def test_completed_year_ttl_is_7_days():
    assert settings.TTL_COMPLETE_YEAR == 7 * 24 * 3600


# ---- two-phase API --------------------------------------------------------------

def test_select_makes_no_metadata_or_fulltext_calls(aurora):
    from instrument_adoption.sampling import select

    api = FakeAPI([str(i) for i in range(1, 11)])
    res = select(aurora, "strict", 3, epmc=make_epmc(api), seed=1, today=lambda: TODAY)
    assert len(res.papers) == 3
    assert api.meta_calls == [] and api.fulltext_calls == []
    assert all(p.quote == QUOTE_UNAVAILABLE and p.quote_note == "not loaded yet"
               for p in res.papers)


def test_select_then_load_matches_sample(aurora):
    from instrument_adoption.sampling import load_paper, select

    ids = [str(i) for i in range(1, 11)]
    full, _ = run(aurora, "strict", 3, api=FakeAPI(ids))
    epmc = make_epmc(FakeAPI(ids))
    picked = select(aurora, "strict", 3, epmc=epmc, seed=1, today=lambda: TODAY)
    loaded = [load_paper(epmc, aurora, p) for p in picked.papers]
    assert loaded == full.papers


def test_row_line_and_header_lines_build_same_table(aurora):
    from instrument_adoption.handcheck import header_lines, row_line

    res, _ = run(aurora, "strict", 2, api=FakeAPI(["1", "2"]))
    incremental = header_lines([res], title="T", flag_term="Aurora CS") + [
        row_line(i, p, flag_term="Aurora CS") for i, p in enumerate(res.papers, 1)
    ] + [""]
    assert "\n".join(incremental) == to_markdown([res], title="T", flag_term="Aurora CS")


# ---- several years (years=) and the query check -----------------------------------

def test_select_several_years(aurora):
    res, api = run(aurora, "strict", 3, years=[2025, 2024, 2025])
    assert res.year is None and res.years_searched == [2024, 2025]
    assert res.query.endswith("AND (PUB_YEAR:2024 OR PUB_YEAR:2025) AND NOT SRC:PPR")
    assert api.search_queries[0] == res.query


def test_one_year_in_years_is_the_same_query_as_year(aurora):
    a, _ = run(aurora, "strict", 3, years=[2024])
    b, _ = run(aurora, "strict", 3, year=2024)
    assert a.query == b.query and a.years_searched == b.years_searched == [2024]


def test_broad_only_takes_years_too(aurora):
    res, _ = run(aurora, "broad_only", 3, years=[2024, 2025])
    assert res.years_searched == [2024, 2025] and "PUB_YEAR:2024 OR PUB_YEAR:2025" in res.query


def test_pre_launch_years_must_all_be_before_launch(aurora):  # launch 2017
    res, _ = run(aurora, "pre_launch", 3, years=[2014, 2016])
    assert res.years_searched == [2014, 2016]
    with pytest.raises(ValueError, match="2017"):
        run(aurora, "pre_launch", 3, years=[2016, 2017])


@pytest.mark.parametrize("kw, message", [
    ({"year": 2024, "years": [2024]}, "not both"),
    ({"years": []}, "empty"),
    ({"years": ["2024"]}, "whole number"),
    ({"years": [2024, 2027]}, "current year"),
    ({"year": [2024, 2025]}, "whole number"),   # was sent as PUB_YEAR:[2024, 2025]
])
def test_bad_years_are_refused_before_any_call(aurora, kw, message):
    api = FakeAPI(["1", "2"])
    with pytest.raises(ValueError, match=message):
        run(aurora, "strict", 1, api=api, **kw)
    assert api.search_queries == []


def test_saved_sample_keeps_the_years(aurora, tmp_path):
    from instrument_adoption.accuracy import hand_checks
    from instrument_adoption.saved_samples import read_sample, save_sample

    res, _ = run(aurora, "strict", 2, years=[2024, 2025])
    path = save_sample(res, tmp_path, today=lambda: TODAY)
    assert read_sample(path).years_searched == [2024, 2025]
    ids = [p.id for p in res.papers]
    (tmp_path / "x_verdicts_2026-12-03.csv").write_text(
        f"id,verdict\n{ids[0]},Y\n{ids[1]},N\n", encoding="utf-8")
    text = hand_checks("Aurora", tmp_path, tmp_path).for_set("strict")[0]["text"]
    assert text.startswith("1 of 2 checked") and "years 2024, 2025" in text


def test_fetch_ids_refuses_a_malformed_query_without_sending_it():
    from instrument_adoption.europepmc import QueryRejected

    api = FakeAPI(["1"])
    with pytest.raises(QueryRejected, match="unclosed double quote"):
        make_epmc(api).fetch_ids('METHODS:"Cytek Aurora')
    assert api.search_queries == []


def test_select_says_when_the_query_is_refused():
    api = FakeAPI(["1"])
    res, _ = run(Product(name=" ".join(["Verylongword"] * 12), company="C"), "strict", 1, api=api)
    assert res.population is None and res.papers == [] and api.search_queries == []
    assert any("rejected (local check)" in n and "1500" in n for n in res.notes)
