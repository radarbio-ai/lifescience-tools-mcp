"""Company-results settings. Non-secret defaults live here, in one place."""

from __future__ import annotations

# Method of get_company_reported_results (filing choice + extraction rules), shown in results.
METHOD_VERSION = "company 1.0"

# Path to the CSV exported from the company list sheet. No default, no sample fallback.
ENV_COMPANIES_CSV = "COMPANY_LIST_CSV"

# ---- SEC (EDGAR) --------------------------------------------------------------------------
# User-Agent sent to SEC only: publisher name + contact address. No default: unset or blank
# and the fetcher refuses before any SEC call. Never sent to Europe PMC or USAspending.
ENV_SEC_USER_AGENT = "SEC_USER_AGENT"
ENV_SEC_RATE_LIMIT = "SEC_RATE_LIMIT"
DEFAULT_SEC_RATE_LIMIT = 2.0   # requests per second
MAX_SEC_RATE_LIMIT = 10.0      # SEC's published fair-access limit; above it is refused
SEC_MAX_RETRIES = 2            # retries after the first attempt (429 / 5xx / transport only)

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik10}.json"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data"
SEC_SITE = "https://www.sec.gov"

# Successes only (failures are never cached). Archive documents do not change once filed.
TTL_SUBMISSIONS = 6 * 3600
TTL_ARCHIVE = 30 * 24 * 3600

# Choice of filings (decided 2026-12-07/08)
EARNINGS_FORM = "8-K"          # never 8-K/A
EARNINGS_ITEM = "2.02"         # from the submissions "items" field
FILINGS_PER_COMPANY = 4        # most recent by acceptanceDateTime, kept as filed
EXHIBIT_TYPE = "EX-99.1"
