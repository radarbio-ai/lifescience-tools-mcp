"""README and .gitignore: current method wording, client setup with placeholders only,
no personal paths."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text("utf-8")


def test_readme_has_no_personal_paths():
    # written in pieces so that a grep for personal paths does not find this test itself
    for bad in ("/" + "Users/", "/" + "home/", "/full/path"):
        assert bad not in README, bad


def test_readme_price_section_is_current():
    assert 'method "price 1.5"' in README and "price 1.0\")" not in README
    for phrase in ("named_in_abstract_only", "calling again will not help",
                   "class judged on the title only", "kept_by_class",
                   "middle value of comparable records", "CS5-LASER", "MICRO-SAMPLING",
                   "10 L CUBITAINER", "CYTEK AURORA CS 4", "DIGIT_AFTER_NAME_ROWS"):
        assert phrase in README, phrase
    assert "typical award total" not in README


def test_readme_grants_group_and_title_limitation():
    assert "grants (02-05)" not in README
    assert "02, 03, 04, 05, F001, F002" in README
    assert "/references/award_types/" in README
    assert "FULL SPECTRUM FLOW CYTOMETER" in README   # the title-limitation example


def test_readme_has_reporting_rules_and_new_label():
    assert "## Reporting rules" in README and "reporting_rules" in README
    assert "Aurora family (incl. CS, Evo)" in README and "analyzer + CS" not in README
    assert "pre_launch_years_with_hits" in README and "`pre_launch_hits`" not in README
    assert "not checked: no year before launch was searched" in README


def test_readme_price_class_accuracy_section():
    assert "**Class accuracy**" in README and "class_accuracy" in README
    assert "`PRICE_HANDCHECK_DIR`" in README
    for phrase in ("non-service contracts", "random sample", "(incl. K classed unclear)",
                   "measured on price 1.3; current method price 1.5",
                   "automatic (rules); see class_accuracy",
                   "never combine an accuracy figure with counts or amounts"):
        assert phrase in README, phrase
    assert "(automatic, rules, not hand-checked)" not in README


def test_readme_accuracy_years_one_query_and_family_notes():
    for phrase in ("Accuracy was measured on 2024–2025 papers only",
                   "which were not sampled",
                   "STRICT check is also the BROAD check",
                   "A real use here means any model of this family"):
        assert phrase in README, phrase


def test_env_example_has_price_handcheck_dir():
    env_example = (ROOT / ".env.example").read_text("utf-8")
    assert "\nPRICE_HANDCHECK_DIR=\n" in env_example


def test_readme_client_setup_uses_placeholders():
    assert "## Use in Claude Desktop" in README and "## Use in Claude Code" in README
    assert "Settings → Desktop app → Extensions → Local MCP servers" in README
    assert "<path-to-uv>" in README and "<repo>" in README
    assert "Cmd+Q" in README
    assert "claude mcp add --scope local" in README
    assert "--scope project" in README  # named only to warn against it


def test_readme_says_which_ai_apps_were_tested():
    assert "## Tested AI apps" in README
    assert "They have not yet been tested with ChatGPT, Gemini or Perplexity." in README


def test_gitignore_keeps_local_client_files_out():
    lines = (ROOT / ".gitignore").read_text("utf-8").splitlines()
    assert ".mcp.json" in lines and ".claude/settings.local.json" in lines


def test_readme_price_rules_match_code_2026_11_30():
    for phrase in ("one of five classes",
                   "`accessory / consumable`",
                   "S10OD038286",
                   "No new Europe PMC or USAspending request starts after it",
                   'Renaming the "Aurora" or "Aurora CS" row switches it off',
                   "otherwise all instrument-only records of $5,000 or more",
                   "Defense Logistics Agency",
                   "has no `Product Type` column",
                   "needs a Registry with a `Product Type` column",
                   "never reports a range"):
        assert phrase in README, phrase
    assert "otherwise the whole list" not in README


def test_gitignore_has_ds_store():
    lines = (ROOT / ".gitignore").read_text("utf-8").splitlines()
    assert ".DS_Store" in lines


def test_classify_docstring_mentions_measured_accuracy():
    import ast
    source = (ROOT / "src" / "price_evidence" / "classify.py").read_text("utf-8")
    doc = ast.get_docstring(ast.parse(source)) or ""
    assert "never hand-checked" not in doc


def test_env_example_and_readme_have_publisher_vars():
    env_example = (ROOT / ".env.example").read_text("utf-8")
    for var in ("LSTOOLS_PUBLISHER_NAME", "LSTOOLS_PUBLISHER_CONTACT"):
        assert f"\n{var}=\n" in env_example, var
        assert f"`{var}`" in README, var
    for phrase in ("hand-checked by <name>",
                   "To report a missing or wrong product, contact <name> (<contact>).",
                   "give that contact to the user as written",
                   "Unchanged: server instructions,"):
        assert phrase in README, phrase


def test_readme_company_results_section():
    """Part 4: get_company_reported_results is described, with its settings and rules."""
    from .company_fakes import COMPANY_RULES, CONTACT_RULE_NEW
    assert "## Company reported results" in README
    for phrase in ("`get_company_reported_results`", 'method "company 1.0"',
                   "`COMPANY_LIST_CSV`", "`SEC_USER_AGENT`", "`SEC_RATE_LIMIT`",
                   "`LSTOOLS_LIVE_SEC_USER_AGENT`", "Item 2.02", "EX-99.1", "`report_date`",
                   "not the end of a period", "`parent_note`",
                   "To report a missing or wrong company, contact <name> (<contact>).",
                   COMPANY_RULES, CONTACT_RULE_NEW):
        assert phrase in README, phrase
    assert "flow cytometry revenue" not in README.lower()
