"""What the tools need, built once when the server starts.

The server refuses to start without INSTRUMENT_REGISTRY_CSV (no fallback to
the bundled sample Registry). Company reported results never stop it: without
COMPANY_LIST_CSV, with an unreadable company list, or without a usable SEC User-Agent or
rate limit (company_results.edgar reads both), the server starts and that one tool
refuses with a setup message.

Paths come only from environment variables and may point anywhere; a relative path
would depend on the folder the MCP client starts the server in, so it is resolved once
at start-up and logged.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from company_results import edgar
from company_results.companies import load_companies
from company_results.settings import ENV_COMPANIES_CSV, SEC_MAX_RETRIES
from instrument_adoption import settings
from instrument_adoption.europepmc import EuropePMC
from instrument_adoption.registry import load_registry
from instrument_adoption.saved_samples import ENV_SAMPLES_DIR
from lstools_common.cache import Cache
from lstools_common.config import (
    ENV_CACHE_DB,
    ENV_PUBLISHER_CONTACT,
    ENV_PUBLISHER_NAME,
    ConfigError,
    env,
    rate_limit_from_env,
)
from lstools_common.http import HttpClient
from price_evidence import settings as price_settings
from price_evidence.usaspending import USAspending

from .publisher import Publisher

log = logging.getLogger(__name__)


@dataclass
class Deps:
    epmc: EuropePMC
    registry_path: Path
    samples_dir: Path | None = None
    verdicts_dir: Path | None = None
    today: Callable[[], dt.date] = dt.date.today
    monotonic: Callable[[], float] = time.monotonic
    cache_is_persistent: bool = False
    usaspending: USAspending | None = None  # price evidence; its own rate limit
    price_handcheck_dir: Path | None = None  # price class hand-check files
    publisher_name: str | None = None     # "hand-checked by <name>"
    publisher_contact: str | None = None  # with the name: contact line for products not covered
    companies_path: Path | None = None    # COMPANY_LIST_CSV (None: not set)
    sec_http: HttpClient | None = None    # SEC only (its own User-Agent); None: not set up
    sec_cache: Cache | None = None        # SEC answers (keys "sec:<url>")
    sec_problem: str | None = None        # why sec_http is None

    @property
    def publisher(self) -> Publisher:
        return Publisher(self.publisher_name, self.publisher_contact)


def _path_from_env(name: str) -> Path | None:
    raw = env(name)
    if raw is None:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        log.warning("%s is a relative path; it was resolved against the folder the server "
                    "started in: %s", name, path.resolve())
    return path.resolve()


def from_env() -> Deps:
    """Deps from environment variables. Raises ConfigError / RegistryError."""
    registry_path = _path_from_env(settings.ENV_REGISTRY_CSV)
    if registry_path is None:
        raise ConfigError(f"{settings.ENV_REGISTRY_CSV} is not set; the server needs the "
                          "Registry CSV and does not fall back to the sample Registry.")
    load_registry(registry_path)  # fail now, with the loader's own message, if unreadable
    cache_path = _path_from_env(ENV_CACHE_DB)
    if cache_path is None:
        log.warning("%s is not set: counts are cached in memory only and are lost when the "
                    "server stops.", ENV_CACHE_DB)
    cache = Cache(str(cache_path) if cache_path else None)
    publisher_name, publisher_contact = env(ENV_PUBLISHER_NAME), env(ENV_PUBLISHER_CONTACT)
    if publisher_name and not publisher_contact:
        log.warning("%s is set but %s is not: hand-checks are attributed to the name, but "
                    "messages about products not covered keep the Registry wording and give "
                    "no contact.", ENV_PUBLISHER_NAME, ENV_PUBLISHER_CONTACT)
    usa_rate = rate_limit_from_env(price_settings.ENV_RATE_LIMIT, price_settings.DEFAULT_RATE_LIMIT)
    companies_path = _path_from_env(ENV_COMPANIES_CSV)
    if companies_path is None:
        log.warning("%s is not set: get_company_reported_results will refuse.", ENV_COMPANIES_CSV)
    else:
        try:
            load_companies(companies_path)
        except Exception as exc:  # the tool reports it on each call; the server still starts
            log.warning("company list: %s get_company_reported_results will refuse until it is "
                        "fixed.", exc)
    sec_http, sec_problem = None, None
    try:
        ua = edgar.sec_user_agent()      # checked first, as edgar.from_env does
        sec_http = HttpClient(rate_per_sec=edgar.sec_rate_limit(), max_retries=SEC_MAX_RETRIES,
                              user_agent=ua)
    except ConfigError as exc:
        sec_problem = str(exc)
        log.warning("SEC: %s get_company_reported_results will refuse.", exc)
    return Deps(
        epmc=EuropePMC(HttpClient(), cache),
        usaspending=USAspending(HttpClient(rate_per_sec=usa_rate), cache),
        registry_path=registry_path,
        samples_dir=_path_from_env(ENV_SAMPLES_DIR),
        verdicts_dir=_path_from_env(settings.ENV_VERDICTS_DIR),
        cache_is_persistent=cache_path is not None,
        price_handcheck_dir=_path_from_env(price_settings.ENV_HANDCHECK_DIR),
        publisher_name=publisher_name,
        publisher_contact=publisher_contact,
        companies_path=companies_path,
        sec_http=sec_http,
        sec_cache=cache,
        sec_problem=sec_problem,
    )
