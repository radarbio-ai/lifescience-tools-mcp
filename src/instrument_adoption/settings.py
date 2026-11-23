"""Server-1 settings. Non-secret defaults live here, in one place; each
can be overridden by an environment variable or a function argument."""

from __future__ import annotations

from lstools_common.config import ConfigError, env

ENV_REGISTRY_CSV = "INSTRUMENT_REGISTRY_CSV"
ENV_BASELINE_TERM = "INSTRUMENT_BASELINE_TERM"
ENV_PARTIAL_CUTOFF = "INSTRUMENT_PARTIAL_CUTOFF"

DEFAULT_BASELINE_TERM = "flow cytometry"
DEFAULT_EARLIEST_YEAR = 2015
DEFAULT_PRELAUNCH_LOOKBACK = 3
DEFAULT_PARTIAL_CUTOFF = (7, 1)  # (month, day): previous year partial until 1 July

TTL_COMPLETE_YEAR = 30 * 24 * 3600
TTL_PARTIAL_YEAR = 24 * 3600


def resolve_baseline_term(explicit: str | None = None) -> str:
    return explicit or env(ENV_BASELINE_TERM) or DEFAULT_BASELINE_TERM


def resolve_partial_cutoff(explicit: tuple[int, int] | None = None) -> tuple[int, int]:
    if explicit is not None:
        return explicit
    raw = env(ENV_PARTIAL_CUTOFF)
    if raw is None:
        return DEFAULT_PARTIAL_CUTOFF
    try:
        month_s, day_s = raw.split("-")
        month, day = int(month_s), int(day_s)
        if not (1 <= month <= 12 and 1 <= day <= 31):
            raise ValueError
    except ValueError as exc:
        raise ConfigError(f"{ENV_PARTIAL_CUTOFF} must be MM-DD, got {raw!r}.") from exc
    return (month, day)
