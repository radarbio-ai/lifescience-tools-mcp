"""Revenue sentences from an EX-99.1 earnings release (company reported results, Part 3).

Rules (decided 2026-12-07/08):
- Built-in html.parser only. Text inside <table> is not read; script and style are ignored.
- A figure = one sentence with a revenue term (revenue, revenues, sales, net sales) AND a dollar
  amount, quoted from the decoded text with whitespace runs shown as one space and a leading
  bullet (•) dropped. A growth figure in that sentence stays in it.
- Excluded: cost of revenue/sales, expenses ("Sales and marketing expenses ..."), deferred
  revenue, proceeds from sales, non-GAAP definitions, forward-looking boilerplate, "about the
  company" lines.
- Covers: "segment: <name as written>" (a name ending in segment / Division / Group / Business
  Unit / business; a leading "The" dropped); "Revenue from X", "acquired business" and a
  subject of organic revenue ("Organic revenue ...", "..., full-year 2026 organic reported
  revenue ...") are "unclear" (organic revenue is never "company total", decided 2026-12-08);
  the company itself as subject (first word of the SEC filer name, any case), "Total ...",
  "<period> revenue", "<period> revenue ... is expected" are "company total (<SEC filer
  name>)"; else "unclear".
- Flags, in this order: core, organic, non-GAAP, constant currency, currency-neutral,
  prior year comparable (whole words, as written), then guidance (whole word; "-expected"
  compounds such as "better-than-expected" do not count). Guidance sentences are shown.
- Duplicates kept, in document order. No calculations.
- Notes always say how sentences are quoted, that tables were not read, and that growth-only
  sentences are not figures; then "no figures" or "segment revenue not found in sentences".
- Warning when a text block ends mid-sentence and the next starts lowercase; a block holding
  only a page number is skipped when finding "the next". Sentences are not joined.
"""

from __future__ import annotations

import hashlib
import re

import pytest

from company_results import extract
from company_results.extract import (
    NOTE_GROWTH_ONLY, NOTE_NO_FIGURES, NOTE_NO_SEGMENT, NOTE_QUOTED, NOTE_TABLES_NOT_READ,
    PAGE_SPLIT_WARNING, document_text, extract_figures, split_sentences,
)

from .sec_fakes import (
    EXHIBIT_BODY, EXHIBITS, FIXTURES, WATERS_ORIGINAL_SHA256, fixture_exhibit,
)

ALWAYS = [NOTE_QUOTED, NOTE_TABLES_NOT_READ, NOTE_GROWTH_ONLY]
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def page(*blocks: str) -> str:
    return "<html><body>" + "".join(f"<p>{b}</p>" for b in blocks) + "</body></html>"


def figures(html: str, sec_name: str | None = "ACME CORP") -> list[tuple]:
    return [(f.sentence, f.covers, f.flags) for f in extract_figures(html, sec_name).figures]


def company(key: str):
    return extract_figures(fixture_exhibit(key), EXHIBITS[key][1])


def tuples(result) -> list[tuple]:
    return [(f.sentence, f.covers, f.flags) for f in result.figures]


# ---- notes: wording fixed here -------------------------------------------------------------

def test_note_texts():
    assert NOTE_QUOTED == ("Sentences are quoted from the exhibit's text with HTML codes "
                           "decoded, runs of spaces shown as one space, and a leading bullet (•) "
                           "left out.")
    assert NOTE_TABLES_NOT_READ == ("Text inside tables was not read; a figure given only in a "
                                    "table is not shown.")
    assert NOTE_GROWTH_ONLY == ("A sentence with a revenue term but no dollar amount (for example "
                                "a growth rate alone) is not counted as a figure.")
    assert NOTE_NO_SEGMENT == "Segment revenue was not found in sentences."
    assert NOTE_NO_FIGURES == "No sentence with a revenue term and a dollar amount was found."
    assert PAGE_SPLIT_WARNING == ("A text block ends mid-sentence and the next begins in "
                                  "lowercase (perhaps a page break); the sentence is not joined")


# ---- parsing --------------------------------------------------------------------------------

def test_entities_and_spaces_decoded():
    html = page("Total revenue for\nthe quarter was $1.5&nbsp;million&#8194;in Q1 &#8211; up 3%.")
    assert figures(html) == [("Total revenue for the quarter was $1.5 million in Q1 – up 3%.",
                              "company total (ACME CORP)", ())]


def test_cp1252_bullet_decoded_and_leading_bullet_dropped():
    html = page("&#149;&nbsp;Total revenue was $2.0 million.", "&#8226;Net sales were $3 million.")
    assert [s for s, _, _ in figures(html)] == ["Total revenue was $2.0 million.",
                                                "Net sales were $3 million."]


def test_script_and_style_ignored():
    html = ("<html><head><style>p {color: red} Total revenue was $8 million.</style></head><body>"
            "<script>Total revenue was $9 million.</script><p>Revenue was $1 million.</p>"
            "</body></html>")
    assert [s for s, _, _ in figures(html)] == ["Revenue was $1 million."]
    assert "$9" not in document_text(html) and "$8" not in document_text(html)


def test_document_text_has_all_blocks_tables_included():
    html = ("<html><body><p>a&nbsp; b</p><table><tr><td>c</td><td>d</td></tr></table>"
            "<script>e</script></body></html>")
    assert document_text(html) == "a b\nc\nd"


def test_table_text_not_used():
    html = ("<html><body><table><tr><td>•</td><td>Total revenue was $3 million.</td></tr>"
            "</table><p>Net sales were $4 million.</p></body></html>")
    assert [s for s, _, _ in figures(html)] == ["Net sales were $4 million."]


def test_table_only_sentences_in_real_exhibits_not_used():
    cytek = " ".join(f.sentence for f in company("cytek").figures)
    waters = " ".join(f.sentence for f in company("waters").figures)
    assert "$19.1 million" not in cytek and "representing a 2% increase" not in cytek
    assert "exceeded guidance midpoint" not in waters


# ---- sentences ------------------------------------------------------------------------------

def test_split_keeps_us_inc_oct():
    text = ("Revenue in the U.S. Midwest rose. Acme Inc. (NYSE: A) reported revenue of $5 "
            "million. The quarter ended Oct. 31, 2026.")
    assert split_sentences(text) == ["Revenue in the U.S. Midwest rose.",
                                     "Acme Inc. (NYSE: A) reported revenue of $5 million.",
                                     "The quarter ended Oct. 31, 2026."]


def test_split_after_closing_quote_and_before_bullet():
    text = "Revenue rose. “We grew,” said the CEO. Sales fell.” Then more. •Next item."
    assert split_sentences(text) == ["Revenue rose.", "“We grew,” said the CEO.",
                                     "Sales fell.”", "Then more.", "•Next item."]


def test_split_keeps_decimals_and_lowercase_continuations():
    assert split_sentences("Revenue was $2.04 billion. up 3% vs. last year.") == [
        "Revenue was $2.04 billion. up 3% vs. last year."]


def test_real_sentences_not_split_inside_inc_or_oct():
    sentences = [f.sentence for f in company("agilent").figures]
    assert any(s.startswith("SANTA CLARA, California, November 23, 2026 — Agilent Technologies "
                            "Inc. (NYSE: A) today reported revenue") for s in sentences)
    assert all(not s.startswith("(NYSE") for s in sentences)


# ---- exclusions -----------------------------------------------------------------------------

def test_excludes_cost_expense_deferred_proceeds():
    html = page("Cost of revenue was $5 million.", "Costs of sales were $6 million.",
                "Deferred revenue was $4 million.",
                "Proceeds from sales of equipment were $3 million.",
                "Sales and marketing expenses were $2 million.",
                "Total revenue was $10 million and cost of revenue was $5 million.")
    assert [s for s, _, _ in figures(html)] == [
        "Total revenue was $10 million and cost of revenue was $5 million."]
    cytek = [f.sentence for f in company("cytek").figures]
    assert not any(s.startswith("Sales and marketing expenses") for s in cytek)


# Live run 2026-12-08 (Cytek 8-K filed 2026-02-26): returned as "unclear" figures because "sales"
# ("sales commission", "sales and use tax") counted as a revenue term. As quoted by the operator:
GA_AS_QUOTED = [
    "General and administrative expenses were $16.4 million ... sales commission ...",
    "General and administrative expenses were $58.9 million ...",
]
# The same two sentences in full, as in the live exhibit (public SEC text).
GA_LIVE = [
    "General and administrative expenses were $16.4 million for the fourth quarter of 2025, "
    "increasing $7.3 million compared to the fourth quarter of 2024 due primarily to increased "
    "headcount, sales commission, and litigation-related expenses, and a non-recurring benefit "
    "of $2.6 million in the prior-year quarter related to a change in estimate of an adjustment "
    "to a license and royalty settlement liability.",
    "General and administrative expenses were $58.9 million for the year ended December 31, "
    "2025, increasing 36.7% compared to the year ended December 31, 2024, due primarily to "
    "higher patent litigation expenses, higher compensation, sales and use tax, and software "
    "expenses and a lower benefit related to the change in estimate of an adjustment to a "
    "license and royalty settlement liability.",
]
EXPENSE_SUBJECT = [
    "Research and development expenses decreased $1.2 million on lower sales volume.",
    "Operating expenses for the third quarter of 2026 were $40.1 million, reflecting sales "
    "commission.",
    "Total operating expenses increased to $45.0 million, driven by sales headcount.",
    "Cost of goods sold was $3 million on revenue of $9 million.",
    "In the fourth quarter, operating expenses were $12 million as sales grew.",
]
REVENUE_SUBJECT = [
    "Total revenue was $53.2 million, while operating expenses were $40 million.",
    "Revenue grew to $9 million while operating expenses were flat.",
]


@pytest.mark.parametrize("sentence", GA_AS_QUOTED + GA_LIVE + EXPENSE_SUBJECT)
def test_excludes_a_sentence_whose_subject_is_an_expense(sentence):
    assert figures(page(sentence)) == []


def test_expense_later_in_a_revenue_sentence_is_kept():
    html = page(*GA_LIVE, *EXPENSE_SUBJECT, *REVENUE_SUBJECT)
    assert [s for s, _, _ in figures(html)] == REVENUE_SUBJECT

def test_excludes_about_company_lines():
    thermo = " ".join(f.sentence for f in company("thermo").figures)
    agilent = " ".join(f.sentence for f in company("agilent").figures)
    biorad = " ".join(f.sentence for f in company("biorad").figures)
    assert "$45 billion" not in thermo
    assert "employs approximately 18,000" not in agilent
    assert "Based in Hercules" not in biorad and "$2.6 billion" not in biorad


def test_excludes_non_gaap_definitions_and_forward_looking():
    html = page("We define core revenue as revenue of $5 million less acquisitions.",
                "Organic revenue growth, a non-GAAP measure, excludes $2 million of sales.",
                "These forward-looking statements include revenue of $7 million.",
                "Actual respiratory testing sales are rounded to the nearest $50 million.")
    assert figures(html) == []
    danaher = " ".join(f.sentence for f in company("danaher").figures)
    assert "does not reconcile" not in danaher and "nearest $50 million" not in danaher


def test_growth_only_sentences_are_not_figures():
    assert figures(page("Organic revenue growth was 6%.")) == []
    thermo = [f.sentence for f in company("thermo").figures]
    assert "Organic revenue growth was 6%." not in thermo


# ---- flags and covers -----------------------------------------------------------------------

@pytest.mark.parametrize("sentence, flags", [
    ("Core revenue was $5 million.", ("core",)),
    ("Revenue was $5 million, excluding hardcore items.", ()),
    ("Organic revenue in constant currency was $5 million.", ("organic", "constant currency")),
    ("Non-GAAP revenue was $5 million.", ("non-GAAP",)),
    ("Currency-neutral sales were $5 million.", ("currency-neutral",)),
    ("Revenue was $5 million on a prior year comparable basis.", ("prior year comparable",)),
    ("Revenue was $5 million, compared to $4 million for the prior year.", ()),
])
def test_qualifier_flags_as_written(sentence, flags):
    assert figures(page(sentence))[0][2] == flags


@pytest.mark.parametrize("sentence, flags", [
    ("Revenue is expected to be $5 million.", ("guidance",)),
    ("Full-year revenue outlook is $5 million.", ("guidance",)),
    ("The Company expects revenue of $5 million.", ("guidance",)),
    ("Revenue was better-than-expected at $5 million.", ()),
    ("Revenue of $5 million beat our expectations.", ()),
])
def test_guidance_flagged_not_dropped(sentence, flags):
    assert figures(page(sentence))[0][2] == flags


@pytest.mark.parametrize("sentence, covers", [
    ("The Widgets Division delivered revenue of $5 million.", "segment: Widgets Division"),
    ("Tools segment net sales were $5 million.", "segment: Tools segment"),
    ("The Parts and Kits Group reported revenue of $5 million.", "segment: Parts and Kits Group"),
    ("The Clinical Business Unit delivered revenue of $5 million.",
     "segment: Clinical Business Unit"),
    ("The Lab Services business delivered revenue of $5 million.",
     "segment: Lab Services business"),
    ("Revenue from Acme Tools was $5 million.", "unclear"),
    ("The Company expects acquired business revenue of $5 million.", "unclear"),
    ("Total revenue was $5 million.", "company total (ACME CORP)"),
    ("Acme reported revenue of $5 million.", "company total (ACME CORP)"),
    ("The Company’s revenue was $5 million.", "company total (ACME CORP)"),
    ("Organic revenue was $5 million.", "unclear"),
    ("Organic reported revenue was $5 million.", "unclear"),
    ("Including currency, full-year 2026 organic reported revenue is expected to be $5 million.",
     "unclear"),
    ("ACME reported revenue of $5 million.", "company total (ACME CORP)"),
    ("Total revenue was $9 million, including $5 million of organic revenue.",
     "company total (ACME CORP)"),
    ("Total revenue was $9 million, organic revenue grew 5%.", "company total (ACME CORP)"),
    ("Third quarter revenue grew 9% to $5 million.", "company total (ACME CORP)"),
    ("Fiscal year 2027 revenue is expected to be $5 million.", "company total (ACME CORP)"),
    ("Sales to hospitals were $5 million.", "unclear"),
])
def test_covers_labels_as_written(sentence, covers):
    assert figures(page(sentence))[0][1] == covers


def test_company_total_without_sec_name():
    assert figures(page("Total revenue was $5 million."), None)[0][1] == (
        "company total (SEC filer name not known)")


# ---- per company (expected lists checked by hand, 2026-12-08; Waters rows 12, 20, 23 -------
# ---- changed to "unclear" by the operator: organic revenue is never "company total") --------

CYTEK = "company total (Cytek Biosciences, Inc.)"
AGILENT = "company total (AGILENT TECHNOLOGIES, INC.)"
WATERS = "company total (WATERS CORP /DE/)"
DANAHER = "company total (DANAHER CORP /DE/)"
BIORAD = "company total (BIO-RAD LABORATORIES, INC.)"
THERMO = "company total (THERMO FISHER SCIENTIFIC INC.)"

EXPECTED = {
    "cytek": [
        ("Total revenue for the third quarter of 2026 was $53.2 million, a 2% increase compared "
         "to the third quarter of 2025.", CYTEK, ()),
        ("Cytek Biosciences is maintaining the midpoint of its revenue outlook for the full year "
         "2026 and narrowing the range to $208 million to $211 million, assuming no change in "
         "current foreign currency exchange rates.", CYTEK, ("guidance",)),
    ],
    "agilent": [
        ("Revenue of $2.04 billion for the fourth quarter ended Oct. 31, 2026, representing "
         "growth of 9.6% reported and up 8.3% core(1) compared with the fourth quarter of fiscal "
         "year 2025.", AGILENT, ("core",)),
        ("Revenue of $7.55 billion for the fiscal year ended Oct. 31, 2026, representing growth "
         "of 8.7% reported and up 6.6% core(1) compared with fiscal year 2025.",
         AGILENT, ("core",)),
        ("Fiscal year 2027 revenue is expected in the range of $8.00 billion to $8.15 billion, "
         "representing a range of up 6.0% to 8.0% reported and up 5.0% to 7.0% core(1)(5).",
         AGILENT, ("core", "guidance")),
        ("First-quarter 2027 revenue is expected in the range of $1.96 billion to $2.00 billion, "
         "growth of 8.8% to 11.0% reported and up 7.2% to 9.4% core(1)(5).",
         AGILENT, ("core", "guidance")),
        ("SANTA CLARA, California, November 23, 2026 — Agilent Technologies Inc. (NYSE: A) today "
         "reported revenue of $2.04 billion for the fourth quarter ended Oct. 31, 2026, "
         "representing growth of 9.6% reported and up 8.3% core(1) compared with the fourth "
         "quarter of fiscal year 2025.", AGILENT, ("core",)),
        ("The Life Sciences and Diagnostics Markets Group (LDG) reported fourth-quarter revenue "
         "of $843 million, growth of 12% reported and 9% core(1) year-over-year.",
         "segment: Life Sciences and Diagnostics Markets Group", ("core",)),
        ("The Agilent CrossLab Group (ACG) reported fourth-quarter revenue of $799 million, "
         "growth of 6% reported and 6% core(1) year-over-year.",
         "segment: Agilent CrossLab Group", ("core",)),
        ("The Applied Markets Group (AMG) reported fourth-quarter revenue of $398 million, "
         "growth of 13% reported and 13% core(1) year-over-year.",
         "segment: Applied Markets Group", ("core",)),
    ],
    "waters": [
        ("The Company’s reported revenue for the third quarter of 2026 was $1.767 billion, "
         "reflecting $871 million of organic revenue and $896 million of revenue from the "
         "acquired Biosciences and Diagnostic Solutions businesses.", WATERS, ("organic",)),
        ("Organic revenue for the third quarter of 2026 was $871 million, compared to $800 "
         "million for the third quarter of 2025, representing an increase of 9% as reported and "
         "10% in constant currency.", "unclear", ("organic", "constant currency")),
        ("Revenue from Biosciences and Diagnostic Solutions was $896 million for the third "
         "quarter of 2026, compared to $885 million on a prior year comparable basis.",
         "unclear", ("prior year comparable",)),
        ("With improving end market conditions and momentum accelerating across the combined "
         "company, we are raising our full year 2026 revenue guidance by $43 million at the "
         "midpoint and our fourth quarter guidance calls for double digit growth in both our "
         "organic and acquired businesses on a days adjusted basis.”",
         "unclear", ("organic", "guidance")),
        ("The Analytical Sciences Division – the former Waters Division, excluding the Clinical "
         "Business Unit – delivered reported revenue of $703 million in the quarter, compared to "
         "$649 million for the third quarter of 2025.",
         "segment: Analytical Sciences Division", ()),
        ("The Biosciences Division – formerly known as BD Biosciences – delivered reported "
         "revenue of $396 million in the quarter, compared to $387 million for the prior year "
         "comparable period.", "segment: Biosciences Division", ("prior year comparable",)),
        ("The Diagnostic Solutions business delivered reported revenue of $500 million in the "
         "quarter, compared to $498 million for the prior year comparable period.",
         "segment: Diagnostic Solutions business", ("prior year comparable",)),
        ("The Clinical Business Unit delivered reported revenue of $75 million in the quarter, "
         "compared to $64 million for the third quarter of 2025.",
         "segment: Clinical Business Unit", ()),
        ("The Materials Sciences Division – formerly known as TA Division – delivered reported "
         "revenue of $93 million in the quarter, compared to $87 million for the third quarter "
         "of 2025.", "segment: Materials Sciences Division", ()),
        ("Including the effect of currency translation, full-year 2026 organic reported revenue "
         "is expected to be in the range of $3.429 billion to $3.447 billion.",
         "unclear", ("organic", "guidance")),
        ("The Company is raising its acquired business revenue expectation and now expects "
         "full-year 2026 acquired business reported revenue of approximately $3.050 billion on "
         "an owned-period basis.", "unclear", ("guidance",)),
        ("Total Company reported revenue for full-year 2026 is expected to be in the range of "
         "$6.479 billion to $6.497 billion.", WATERS, ("guidance",)),
        ("Including the effect of currency translation, fourth quarter 2026 organic reported "
         "revenue is expected to be in the range of $984 million to $1.002 billion.",
         "unclear", ("organic", "guidance")),
        ("The Company expects acquired business reported revenue for the fourth quarter of 2026 "
         "to be approximately $817 million.", "unclear", ("guidance",)),
        ("Total Company reported revenue for the fourth quarter of 2026 is expected to be in the "
         "range of $1.801 billion to $1.819 billion.", WATERS, ("guidance",)),
    ],
    "danaher": [
        ("Revenues increased 8.5% year-over-year to $6.6 billion.", DANAHER, ()),
    ],
    "biorad": [
        ("Third-quarter 2026 total net sales were $656.4 million compared to $653.0 million "
         "reported for the third quarter of 2025, an increase of 0.5%.", BIORAD, ()),
        ("Life Science segment net sales for the third quarter were $254.6 million, a decrease "
         "of 2.8 percent compared to the same period in 2025.",
         "segment: Life Science segment", ()),
        ("Clinical Diagnostics segment net sales for the third quarter were $401.8 million, an "
         "increase of 2.7 percent compared to the same period in 2025.",
         "segment: Clinical Diagnostics segment", ()),
    ],
    "thermo": [
        ("Third quarter revenue grew 9% to $12.14 billion", THERMO, ()),
        ("Revenue for the third quarter of 2026 grew 9% to $12.14 billion, versus $11.12 "
         "billion in the same quarter of 2025.", THERMO, ()),
    ],
}


def test_cytek_figures():
    r = company("cytek")
    assert tuples(r) == EXPECTED["cytek"]
    assert r.notes == ALWAYS + [NOTE_NO_SEGMENT]


def test_agilent_figures():
    r = company("agilent")
    assert tuples(r) == EXPECTED["agilent"]
    assert r.notes == ALWAYS


def test_waters_figures():
    r = company("waters")
    assert tuples(r) == EXPECTED["waters"]
    assert r.notes == ALWAYS


def test_biorad_figures():
    r = company("biorad")
    assert tuples(r) == EXPECTED["biorad"]
    assert r.notes == ALWAYS


def test_danaher_total_only_with_segment_note():
    r = company("danaher")
    assert tuples(r) == EXPECTED["danaher"]
    assert not any(f.covers.startswith("segment") for f in r.figures)
    assert r.notes == ALWAYS + [NOTE_NO_SEGMENT]


def test_thermo_total_only_with_segment_note():
    r = company("thermo")
    assert tuples(r) == EXPECTED["thermo"]
    assert not any(f.covers.startswith("segment") for f in r.figures)
    assert r.notes == ALWAYS + [NOTE_NO_SEGMENT]


def test_duplicates_kept_in_document_order():
    agilent = [f.sentence for f in company("agilent").figures]
    both = [i for i, s in enumerate(agilent) if "$2.04 billion" in s]
    assert len(both) == 2 and agilent[both[0]].startswith("Revenue of $2.04 billion")


# ---- every quote and number comes from the document -----------------------------------------

@pytest.mark.parametrize("key", sorted(EXHIBITS))
def test_every_number_in_every_figure_is_in_document_text(key):
    html = fixture_exhibit(key)
    text = document_text(html)
    r = extract_figures(html, EXHIBITS[key][1])
    assert r.figures
    for f in r.figures:
        for n in NUMBER.findall(f.sentence):
            assert n in text and n in html, (n, f.sentence)


@pytest.mark.parametrize("key", sorted(EXHIBITS))
def test_every_sentence_is_in_document_text(key):
    html = fixture_exhibit(key)
    text = document_text(html)
    for f in extract_figures(html, EXHIBITS[key][1]).figures:
        assert f.sentence in text, f.sentence


def test_tool_text_never_says_flow_cytometry():
    assert "flow cytometry" not in open(extract.__file__, encoding="utf-8").read().lower()
    for key in EXHIBITS:
        r = company(key)
        own = r.notes + r.warnings + [f.covers for f in r.figures if not f.covers.startswith(
            "segment: ")]
        assert all("flow cytometry" not in t.lower() for t in own)


# ---- page-break warnings --------------------------------------------------------------------

def test_page_split_warned_not_joined():
    html = ("<html><body><div>Revenue rose compared to the</div><div>same period in 2025."
            "</div></body></html>")
    r = extract_figures(html, "ACME CORP")
    assert len(r.warnings) == 1
    w = r.warnings[0]
    assert w.startswith(PAGE_SPLIT_WARNING) and "compared to the" in w and "same period" in w
    assert "Revenue rose compared to the same period" not in document_text(html)


def test_page_split_across_a_page_number_block():
    html = ("<html><body><div>Revenue rose compared to the</div><div>7</div>"
            "<div>same period in 2025.</div></body></html>")
    assert len(extract_figures(html, "ACME CORP").warnings) == 1


def test_no_page_split_warning_after_full_stop_or_in_tables():
    html = ("<html><body><div>Revenue rose.</div><div>same as before.</div><table><tr>"
            "<td>Revenue rose compared to the</td></tr><tr><td>same period</td></tr></table>"
            "</body></html>")
    assert extract_figures(html, "ACME CORP").warnings == []


# Live run 2026-12-08: the press-contact block gave page-split warnings quoting a phone number and
# an email address. Made up here; the address is built in memory (no address in the repo).
AT = chr(64)
MADE_UP_ADDRESS = f"jordan.example{AT}example.invalid"
GENUINE_SPLIT = ("<div>Revenue rose compared to the</div><div>same period in 2025.</div>")


def contact_page(*blocks: str) -> str:
    return ("<html><body>" + GENUINE_SPLIT + "".join(f"<div>{b}</div>" for b in blocks)
            + "</body></html>")


def test_no_page_split_warning_for_a_contact_block():
    html = contact_page("Media Contact:", "Jordan Example", "Example Biosciences",
                        "(555) 010-0100", MADE_UP_ADDRESS,
                        "Investor Contact:", "Example Biosciences",
                        "investors&#64;example.invalid")
    warnings = extract_figures(html, "ACME CORP").warnings
    assert len(warnings) == 1 and "compared to the" in warnings[0]
    assert not any(AT in w or "example.invalid" in w or "010-0100" in w for w in warnings)


@pytest.mark.parametrize("phone", ["(555) 010-0100", "555-010-0100", "555.010.0100",
                                   "+1 555 010 0100", "+1 (555) 010-0100"])
def test_no_page_split_warning_when_an_excerpt_has_a_phone_number(phone):
    html = contact_page(f"Example Biosciences {phone}", "media relations team")
    assert len(extract_figures(html, "ACME CORP").warnings) == 1


@pytest.mark.parametrize("address", [MADE_UP_ADDRESS, "press&#64;example.invalid",
                                     "press&#x40;example.invalid"])
def test_no_page_split_warning_when_an_excerpt_has_an_email_address(address):
    html = contact_page("Example Biosciences", address)
    assert len(extract_figures(html, "ACME CORP").warnings) == 1


def test_numbers_that_are_not_phone_numbers_keep_the_warning():
    html = contact_page("Revenue of $208 million to $211 million in fiscal 2025-2026 and",
                        "expectations for 2027 remain unchanged.")
    assert len(extract_figures(html, "ACME CORP").warnings) == 2

@pytest.mark.parametrize("key, count", [("cytek", 2), ("agilent", 2), ("waters", 1),
                                        ("danaher", 1), ("biorad", 1), ("thermo", 0)])
def test_page_split_warnings_in_real_exhibits(key, count):
    assert len(company(key).warnings) == count


# ---- fixtures and the made-up body ----------------------------------------------------------

FORBIDDEN = ("@", "&#64;", "&#x40;", "mailto", "/users/", "user-agent")


def test_sec_fixtures_hold_no_addresses_or_local_details():
    files = sorted(FIXTURES.iterdir())
    assert len([f for f in files if f.name.startswith("exhibit_")]) == 6
    for f in files:
        text = f.read_text("utf-8").lower()
        assert [s for s in FORBIDDEN if s in text] == [], f.name


def test_waters_fixture_is_byte_for_byte():
    data = (FIXTURES / f"exhibit_{EXHIBITS['waters'][0]}.htm").read_bytes()
    assert hashlib.sha256(data).hexdigest() == WATERS_ORIGINAL_SHA256


def test_made_up_body_gives_no_figures():
    r = extract_figures(EXHIBIT_BODY, "ACME CORP")
    assert (r.figures, r.notes, r.warnings) == ([], ALWAYS + [NOTE_NO_FIGURES], [])
