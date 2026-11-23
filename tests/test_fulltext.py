from instrument_adoption.fulltext import extract_sentences, split_sentences

TERMS = ["Aurora", "Cytek"]


def jats(body: str, ns: bool = False) -> str:
    xmlns = ' xmlns="http://example.invalid/jats"' if ns else ""
    return f"<article{xmlns}><front><article-meta/></front><body>{body}</body></article>"


METHODS_BODY = """
<sec id="s1"><title>Introduction</title>
  <p>Aurora kinase A is a mitotic regulator.</p></sec>
<sec sec-type="methods" id="s4"><title>MATERIALS AND METHODS</title>
  <sec id="s4_1"><title>Flow cytometry</title>
    <p>Cells were stained with CD3 (BioLegend, Inc. San Diego). Samples were acquired
       on a Cytek <italic>Aurora</italic> spectral analyser. Data were analysed in FlowJo.</p>
    <p>Plasmid Aurora A::Venus was a gift. Analysis used the Cytek FACScan cytometer.</p>
  </sec>
</sec>
"""


def test_methods_sentences_found_in_nested_subsections():
    ext = extract_sentences(jats(METHODS_BODY), TERMS)
    assert ext.in_methods and ext.methods_found
    assert ext.sentences == [
        "Samples were acquired on a Cytek Aurora spectral analyser.",
        "Plasmid Aurora A::Venus was a gift.",
        "Analysis used the Cytek FACScan cytometer.",
    ]


def test_introduction_mention_not_used_when_methods_has_one():
    ext = extract_sentences(jats(METHODS_BODY), ["Aurora"])
    assert all("mitotic regulator" not in s for s in ext.sentences)


def test_methods_detected_by_title_and_namespace():
    body = '<sec><title>2. Materials &amp; Methods</title><p>Run on the Cytek Aurora.</p></sec>'
    ext = extract_sentences(jats(body, ns=True), TERMS)
    assert ext.in_methods
    assert ext.sentences == ["Run on the Cytek Aurora."]


def test_body_fallback_is_labelled():
    body = '<sec><title>Results</title><p>We used the Cytek Aurora.</p></sec>'
    ext = extract_sentences(jats(body), TERMS)
    assert ext.sentences == ["We used the Cytek Aurora."]
    assert not ext.in_methods and not ext.methods_found


def test_no_match_returns_no_sentence():
    ext = extract_sentences(jats("<sec sec-type='methods'><p>Nothing here.</p></sec>"), TERMS)
    assert ext.sentences == [] and ext.error is None


def test_invalid_xml_is_an_error_not_a_guess():
    ext = extract_sentences("<article><body><p>broken", TERMS)
    assert ext.error and ext.sentences == []


def test_whole_word_only():
    ext = extract_sentences(jats("<sec sec-type='methods'><p>The Auroral data. "
                                 "Cytekian text.</p></sec>"), TERMS)
    assert ext.sentences == []


def test_max_sentences_prefers_both_terms_and_reports_truncation():
    paras = "".join(f"<p>Aurora item {i}.</p>" for i in range(5))
    paras += "<p>Cytek Aurora used.</p>"
    ext = extract_sentences(jats(f"<sec sec-type='methods'>{paras}</sec>"), TERMS,
                            max_sentences=2)
    assert "Cytek Aurora used." in ext.sentences
    assert len(ext.sentences) == 2 and ext.truncated == 4


def test_split_sentences_keeps_abbreviations():
    text = "Antibodies were from BD Biosciences, Inc. San Jose, USA. Cells (e.g. T cells) were sorted. Done."
    assert split_sentences(text) == [
        "Antibodies were from BD Biosciences, Inc. San Jose, USA.",
        "Cells (e.g. T cells) were sorted.",
        "Done.",
    ]
