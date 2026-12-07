"""Environment-variable access shared by all servers.

Rule: paths, emails, keys and private URLs come ONLY from environment
variables. This module never supplies a default for them.
"""

from __future__ import annotations

import os

ENV_CACHE_DB = "LSTOOLS_CACHE_DB"
ENV_CONTACT_EMAIL = "LSTOOLS_CONTACT_EMAIL"
ENV_RATE_LIMIT = "LSTOOLS_RATE_LIMIT"
ENV_LIVE_TESTS = "LSTOOLS_LIVE_TESTS"
ENV_PUBLISHER_NAME = "LSTOOLS_PUBLISHER_NAME"
ENV_PUBLISHER_CONTACT = "LSTOOLS_PUBLISHER_CONTACT"

DEFAULT_RATE_LIMIT_PER_SEC = 3.0


class ConfigError(RuntimeError):
    """Raised when a required environment variable is missing or invalid."""


def env(name: str) -> str | None:
    """Return the stripped value of an env var, or None if unset/blank."""
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def require_env(name: str) -> str:
    value = env(name)
    if value is None:
        raise ConfigError(f"Environment variable {name} is not set.")
    return value


def rate_limit_from_env(name: str = ENV_RATE_LIMIT,
                        default: float = DEFAULT_RATE_LIMIT_PER_SEC) -> float:
    """Requests per second from the env var `name` (default: the shared setting)."""
    raw = env(name)
    if raw is None:
        return default
    try:
        rate = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}.") from exc
    if rate <= 0:
        raise ConfigError(f"{name} must be > 0, got {rate}.")
    return rate
