"""Server-1 settings. Non-secret defaults live here, in one place; each
can be overridden by an environment variable or a function argument."""

from __future__ import annotations

from lstools_common.config import ConfigError, env

ENV_REGISTRY_CSV = "INSTRUMENT_REGISTRY_CSV"
ENV_BASELINE_TERM = "INSTRUMENT_BASELINE_TERM"
ENV_PARTIAL_CUTOFF = "INSTRUMENT_PARTIAL_CUTOFF"
ENV_VERDICTS_DIR = "INSTRUMENT_VERDICTS_DIR"

DEFAULT_BASELINE_TERM = "flow cytometry"
DEFAULT_EARLIEST_YEAR = 2015
DEFAULT_PRELAUNCH_LOOKBACK = 3
DEFAULT_PARTIAL_CUTOFF = (7, 1)  # (month, day): previous year partial until 1 July

# Display labels and notes keyed by Registry product name (the sheet is not changed).
# "Cytek Aurora" also matches "Cytek Aurora CS", so the Aurora row counts the family.
DISPLAY_LABELS = {"Aurora": "Aurora family (incl. CS, Evo)"}
_AURORA_FAMILY = DISPLAY_LABELS["Aurora"]
# Notes per product name, shown with its counts and lookup. They do not depend on the
# Registry: "Cytek Aurora" matches CS and Evo papers whether or not those rows exist or
# are Ready. The Aurora Evo note is shown once that row is Ready (lookup and counts show
# notes only for Ready rows).
# The Borealis note explains BROAD hits that are Aurora papers; it does not change the count.
# Every entry is keyed by the exact row name: renaming the row switches its notes off, with no
# warning.
PRODUCT_NOTES: dict[str, tuple[str, ...]] = {
    "Aurora": (
        "Counts include Aurora CS papers (\"Cytek Aurora\" also matches \"Cytek Aurora CS\"). "
        "Aurora CS is also counted on its own row; never add the two.",
        "Counts include Aurora Evo papers (\"Cytek Aurora\" also matches \"Cytek Aurora "
        "Evo\"). Aurora Evo has its own Registry row; never add the two.",
    ),
    "Aurora CS": (f"Aurora CS papers are also counted in the Aurora family row "
                  f"(\"{_AURORA_FAMILY}\"); never add the two.",),
    "Aurora Evo": (f"Aurora Evo papers are also counted in the Aurora family row "
                   f"(\"{_AURORA_FAMILY}\"); never add the two.",),
    "Borealis": (
        "BROAD for Borealis also matches papers that write 'Cytek Aurora Borealis', a name some "
        "labs use for the Cytek Aurora; those are Aurora papers and are counted in the Aurora "
        "row. Checked by hand on 2 Dec 2026: 2 of the BROAD papers from 2024 (before Borealis "
        "launched in 2026) were read, and both were Aurora papers. BROAD papers from 2025 and "
        "2026 were not checked.",
    ),
}
# The same notes without "Registry" or "row", for output with the publisher name and contact
# set (adoption_mcp shows these in place of the PRODUCT_NOTES entry at the same position).
# Products not listed here keep their PRODUCT_NOTES text.
PUBLIC_PRODUCT_NOTES: dict[str, tuple[str, ...]] = {
    "Aurora": (
        "Counts include Aurora CS papers (\"Cytek Aurora\" also matches \"Cytek Aurora CS\"). "
        "Aurora CS is also counted on its own; never add the two.",
        "Counts include Aurora Evo papers (\"Cytek Aurora\" also matches \"Cytek Aurora "
        "Evo\"). Aurora Evo is also counted on its own; never add the two.",
    ),
    "Aurora CS": (f"Aurora CS papers are also counted in the Aurora family "
                  f"(\"{_AURORA_FAMILY}\"); never add the two.",),
    "Aurora Evo": (f"Aurora Evo papers are also counted in the Aurora family "
                   f"(\"{_AURORA_FAMILY}\"); never add the two.",),
    # Must equal PRODUCT_NOTES["Borealis"] with "are counted in the Aurora row" replaced by
    # "are counted under Aurora" (a test checks this): update both when the facts change.
    "Borealis": (
        "BROAD for Borealis also matches papers that write 'Cytek Aurora Borealis', a name some "
        "labs use for the Cytek Aurora; those are Aurora papers and are counted under Aurora. "
        "Checked by hand on 2 Dec 2026: 2 of the BROAD papers from 2024 (before Borealis "
        "launched in 2026) were read, and both were Aurora papers. BROAD papers from 2025 and "
        "2026 were not checked.",
    ),
}


def product_notes(name: str, *, public: bool = False) -> tuple[str, ...]:
    """The hand-written notes for a product; public=True: PUBLIC_PRODUCT_NOTES where given."""
    if public and name in PUBLIC_PRODUCT_NOTES:
        return PUBLIC_PRODUCT_NOTES[name]
    return PRODUCT_NOTES.get(name, ())


# Family row -> member rows whose papers it already counts. Never add them.
FAMILY_MEMBERS = {"Aurora": ("Aurora CS", "Aurora Evo")}
# Hand-check verdict labels meaning "real use of a family member", per family row:
# counted as real for that row and shown as "(incl. N Aurora CS)".
FAMILY_MEMBER_VERDICTS = {"Aurora": {"CS": "Aurora CS"}}

# Known values of the Registry's "Product Type" column (compared case-insensitively,
# trimmed). Only INSTRUMENT_TYPE rows are covered by counts, compare, lookup and evidence;
# this applies only when the column exists.
PRODUCT_TYPES = ("Instrument", "Module", "Software", "Consumable",
                 "Sample Prep instrument", "Bead reader")
INSTRUMENT_TYPE = PRODUCT_TYPES[0]


def is_instrument_type(value: str) -> bool:
    return value.strip().casefold() == INSTRUMENT_TYPE.casefold()


def is_known_product_type(value: str) -> bool:
    return value.strip().casefold() in {t.casefold() for t in PRODUCT_TYPES}


TTL_COMPLETE_YEAR = 7 * 24 * 3600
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
