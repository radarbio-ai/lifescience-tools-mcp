"""Price-evidence settings. Non-secret defaults live here, in one place."""

from __future__ import annotations

METHOD_VERSION = "price 1.4"
SOURCE_NAME = "USAspending.gov"

API = "https://api.usaspending.gov/api/v2"
SEARCH_URL = f"{API}/search/spending_by_award/"
COUNT_URL = f"{API}/search/spending_by_award_count/"
AWARD_URL = f"{API}/awards/{{id}}/"
AWARD_PAGE_URL = "https://www.usaspending.gov/award/{id}"

ENV_RATE_LIMIT = "USASPENDING_RATE_LIMIT"
ENV_HANDCHECK_DIR = "PRICE_HANDCHECK_DIR"  # folder with class hand-check files; no default
DEFAULT_RATE_LIMIT = 1.0  # requests per second

START_DATE = "2018-10-01"  # FY2019
DATE_TYPE = "date_signed"  # base transaction date; drops awards brought in by later mods

# One award-type group per search call (USAspending answers 422 to mixed groups).
# Measured from GET /api/v2/references/award_types/ on 2026-11-28. The count endpoint's
# "grants" bucket covers the whole group; F001 ("Grant") and F002 ("Cooperative
# Agreement") are newer codes (the 8 "Cytek Aurora" F001 grants are all signed 2023+).
GROUPS: dict[str, tuple[str, ...]] = {
    "contracts": ("A", "B", "C", "D"),
    "grants": ("02", "03", "04", "05", "F001", "F002"),
}

SEARCH_FIELDS = [
    "Award ID", "Description", "Award Amount", "Start Date", "End Date",
    "Base Obligation Date", "Recipient Name", "Awarding Agency", "Awarding Sub Agency",
    "generated_internal_id",
]
SORT_FIELD = "Award ID"  # stable order while paging
PAGE_SIZE = 100          # the API maximum
PAGE_CAP = 10            # pages per term and group (1,000 records)

TTL_COUNT = 24 * 3600
TTL_SEARCH = 24 * 3600
TTL_DETAIL = 7 * 24 * 3600

AMOUNT_LABEL = "award total (total obligation)"
NEVER = ("Each amount is one award's total obligation, not a price. Amounts are listed one "
         "by one and are never combined or ranked.")
GRANT_FLAG = "grant: award total of the whole grant, not a purchase"
GRANT_TITLE_FLAG = "grant: class judged on the title only (text before the abstract)"
CUT_OFF_FLAG = "cut off by source"
DLA_SUB_AGENCY = "Defense Logistics Agency"
DLA_TEXT_LIMIT = 40  # characters after the 10-digit + "!" prefix
SIGNED_DATE_FIELD = "Base Obligation Date"
# Registry rows (by name) where "<this row's name> 5" (one digit, no L / LASER) states the
# laser count: Cytek names Aurora models by laser number ("CYTEK AURORA 5", "CYTEK AURORA
# CS 4"). Not general: for other rows the digit can be a model or parameter number (Guava
# "easyCyte 8"). "<name> 5L" is read for every row.
DIGIT_AFTER_NAME_ROWS = ("Aurora", "Aurora CS")
IDVS_NOTE = "IDVs not searched"
AMOUNT_NOTE = ("Award totals come from the award detail endpoint (total_obligation); the "
               "search's 'Award Amount' and 'base and all options' are not used.")
NAMES_CHECKED = "names checked"
NAMES_NOT_CHECKED = "names not yet checked"
WHY_BARE = ("ambiguous name: the product name and one-word variants are not searched on "
            "their own")
ALL_BARE_REASON = ("rejected (local check): no term to search; every name of this product is "
                   "an ambiguous name, which is not searched on its own")
# excluded.must_appear_missing.status (decided 2026-12-07). "applied" only when at least one
# record reached the check; the row's own reason comes before "no record reached this check".
MUST_APPEAR_APPLIED = "applied"
MUST_APPEAR_NOT_AMBIGUOUS = "not applied: the name is not ambiguous"
MUST_APPEAR_NO_TERM = "not applied: no must-appear term is listed for this ambiguous name"
MUST_APPEAR_NO_RECORD = "not applied: no record reached this check"
INSTRUMENT = "Instrument"
CALL_AGAIN = ("Call again with the same arguments: lists and award totals already fetched "
              "are cached and come back without a new request. A list over the page cap "
              "stays incomplete.")
MISMATCH_REASON = ("USAspending's count and its search disagree; calling again will not help")
MISMATCH_NEXT = ("Calling again will not help: USAspending's count and its search return "
                 "different numbers of awards (see incomplete_reason). The records listed are "
                 "the ones the search returned; such a list is never cached.")

# Outlier rule (decided 2026-11-27, before any results were seen).
OUTLIER_MIN_GROUP = 4
OUTLIER_HIGH = 2.0
OUTLIER_LOW = 0.5
SMALL_AMOUNT = 5000.0
OUTLIER_BASIS = "the middle value of comparable records (value not shown)"
