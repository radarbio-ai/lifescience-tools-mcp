"""Automatic classification of one award description. Rules only, never hand-checked.

Classes: "instrument only", "bundled", "service", "accessory / consumable", "unclear".
Decision order (first that applies):
  1. service      - a service word, not an add-on, no purchase word, no quantity
  2. bundled      - more than one unit
  3. bundled      - service as an add-on ("... WITH ... SERVICE") or with a purchase word
  4. bundled      - extras (autosampler, loader, software, ...) together with an instrument word
  5. bundled      - a consumable joined to an instrument ("... WITH REAGENT KIT")
  6. bundled      - another Registry product named
  7. unclear      - "brand name or equal" (no firm model)
  8. accessory / consumable - accessory or consumable words without an instrument
  9. unclear      - no instrument word and more than the model name
 10. unclear      - DLA text cut off by the source (would otherwise be instrument only)
 11. instrument only
The laser configuration is quoted from the text; laser_count only when the text states it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import settings
from .textmatch import normalize

BASIS = "automatic (rules), not hand-checked"

INSTRUMENT_ONLY = "instrument only"
BUNDLED = "bundled"
SERVICE = "service"
ACCESSORY = "accessory / consumable"
UNCLEAR = "unclear"

_DLA_PREFIX = re.compile(r"^(\d{10})!")

SVC = re.compile(r"\b(SERVICES?|SVC|MAINTENANCE|MAINT|PM|PREVENTIVE|PREVENTATIVE|REPAIRS?|"
                 r"WARRANT(?:Y|IES)|SUPPORT PLAN|RENEWAL|SEVERABLE|\d+\s*-?\s*MOS?)\b")
BUY = re.compile(r"\b(PURCHASE|PROCURE(?:MENT)?|ACQUIRE|ACQUISITION|BUY|NEW)\b")
INST = re.compile(r"\b(CYT\w*METERS?|ANALY[SZ]ERS?|SORTERS?|INSTRUMENTS?|SYSTEMS?|LASERS?|"
                  r"LSR|AFC)\b")
NUMBER_WORD = re.compile(r"\b(TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN)\b(?![\s-]*LASERS?\b)")
PAREN_NUMBER = re.compile(r"\((\d+)\)")
NUMBER_UNITS = re.compile(r"\b(\d+)\s*(?:CELL\s+)?(ANALY[SZ]ERS|CYTOMETERS|SORTERS|UNITS|EACH|"
                          r"INSTRUMENTS|SYSTEMS)\b")
EXTRA = re.compile(r"\b(ACCESSOR(?:Y|IES)|AUTOSAMPLER|CYTKICK|(?:PLATE\s+)?LOADER|INSTALLATION|"
                   r"TRAINING|TRADE[\s-]?IN|UPGRADE|SOFTWARE|LICENSE|COMPUTER|WORKSTATION|"
                   r"BIOSAFETY CABINET|ENCLOSURE)\b")
CONSUMABLE = re.compile(r"\b(REAGENTS?|KITS?|BEADS|FLUOROSPHERES?|MEMBRANES?|CLEANER|"
                        r"CONSUMABLES?|PARTICLES|BUFFERS?|SHEATH)\b")
JOIN = re.compile(r"\b(WITH|AND|PLUS|INCLUDING|INCL)\b")
EQUAL = re.compile(r"\b(OR EQUAL|FEATURES EQUAL TO|EQUIVALENT)\b")
FILLER = {
    "flow", "spectral", "cell", "bd", "becton", "dickinson", "cytek", "invitrogen",
    "beckman", "coulter", "sony", "biotechnology", "thermo", "fisher", "scientific",
    "biosciences", "inc", "one", "1", "a", "an", "the", "of", "for",
}

# Laser configuration patterns, in priority order.
_N_LASERS = re.compile(r"\b(\d{1,2})\s*-?\s*LASERS?\b")
_CODE = re.compile(r"\b[BRVUY]\d{1,2}(?:[\s-]+[BRVUY]\d{1,2})+\b")
_SLASH = re.compile(r"\b[A-Z0-9]+(?:/[A-Z0-9]+)+\b")
_SLASH_ITEM = re.compile(r"(UV|YG|B|R|V\d*|Y|G|BLUE|RED|VIOLET\d*|YELLOW|GREEN)")
_AFC = re.compile(r"\bAFC\s+([BRVY6]+)[\s-]*(?:LASER|LSR)\b")
_COLOURS = re.compile(r"\b(?:BLUE|RED|VIOLET\d*|YELLOW|GREEN|UV)"
                      r"(?:[\s,]+(?:BLUE|RED|VIOLET\d*|YELLOW|GREEN|UV))+\b")


@dataclass(frozen=True)
class Classification:
    label: str
    reasons: tuple[str, ...]
    configuration: str | None = None
    laser_count: int | None = None
    basis: str = BASIS


def split_dla_prefix(description: str) -> tuple[str | None, str]:
    """(10-digit prefix, text after "!"), or (None, description) when there is none."""
    m = _DLA_PREFIX.match(description or "")
    if not m:
        return None, description or ""
    return m.group(1), description[m.end():]


def dla_cut_off(description: str, awarding_sub_agency: str | None) -> bool:
    """A DLA description whose text after the prefix is exactly the source's limit."""
    prefix, text = split_dla_prefix(description)
    return (prefix is not None and (awarding_sub_agency or "") == settings.DLA_SUB_AGENCY
            and len(text) == settings.DLA_TEXT_LIMIT)


def _prep(description: str) -> str:
    _, text = split_dla_prefix(description or "")
    text = text.replace("™", "").replace("®", "").upper()
    return re.sub(r"\s+", " ", text).strip()


def laser_configuration(description: str) -> tuple[str | None, int | None]:
    """(configuration text as written, number of lasers when the text states it)."""
    text = _prep(description)
    found: list[tuple[str, int]] = []
    for m in _N_LASERS.finditer(text):
        found.append((m.group(0), int(m.group(1))))
    for m in _CODE.finditer(text):
        groups = re.findall(r"[BRVUY](\d{1,2})", m.group(0))
        found.append((m.group(0), sum(1 for g in groups if int(g) > 0)))
    for m in _SLASH.finditer(text):
        items = m.group(0).split("/")
        if all(_SLASH_ITEM.fullmatch(i) for i in items):
            found.append((m.group(0), len(items)))
    for m in _AFC.finditer(text):
        letters = [c for c in m.group(1) if c.isalpha()]
        found.append((m.group(0), len(letters)))
    if not found:
        for m in _COLOURS.finditer(text):
            found.append((m.group(0), len(re.findall(r"[A-Z]+\d*", m.group(0)))))
    if not found:
        return None, None
    found.sort(key=lambda f: text.find(f[0]))
    configuration = "; ".join(dict.fromkeys(f[0] for f in found))
    first_explicit = next((n for t, n in found if _N_LASERS.fullmatch(t)), None)
    return configuration, first_explicit if first_explicit is not None else found[0][1]


def _quantity(text: str) -> str | None:
    m = NUMBER_WORD.search(text)
    if m:
        return m.group(0)
    for m in PAREN_NUMBER.finditer(text):
        if int(m.group(1)) >= 2:
            return m.group(0)
    for m in NUMBER_UNITS.finditer(text):
        if int(m.group(1)) >= 2:
            return m.group(0)
    return None


def _service_is_add_on(text: str) -> bool:
    """The first service word comes after a join word, and nothing before the join is
    a service word ("FACSYMPHONY A5 SE WITH A5 SERVICE CONTRACT")."""
    svc = SVC.search(text)
    join = JOIN.search(text)
    return bool(svc and join and join.start() < svc.start()
                and not SVC.search(text[:join.start()]))


def _model_only(text: str, own_terms: tuple[str, ...], configuration: str | None) -> bool:
    rest = f" {normalize(text)} "
    for t in sorted(own_terms, key=len, reverse=True):
        key = normalize(t)
        if key:
            rest = rest.replace(f" {key} ", " ")
    if configuration:
        for part in configuration.split("; "):
            rest = rest.replace(f" {normalize(part)} ", " ")
    return all(w in FILLER for w in rest.split())


def classify(description: str, *, own_terms: tuple[str, ...] = (),
             other_products: tuple[str, ...] = (), cut_off: bool = False) -> Classification:
    text = _prep(description)
    configuration, laser_count = laser_configuration(description)

    def result(label: str, *reasons: str) -> Classification:
        return Classification(label, tuple(reasons), configuration, laser_count)

    svc = SVC.search(text)
    buy = BUY.search(text)
    inst = INST.search(text)
    qty = _quantity(text)
    extra = EXTRA.search(text)
    consumable = CONSUMABLE.search(text)
    join = JOIN.search(text)
    add_on = _service_is_add_on(text)

    if svc and not buy and not qty and not add_on:
        return result(SERVICE, f"service word: {svc.group(0)}")
    if qty:
        return result(BUNDLED, f"more than one unit: {qty}")
    if svc:
        why = "service as an add-on" if add_on else f"purchase word: {buy.group(0)}"
        return result(BUNDLED, f"instrument + service ({why}; service word: {svc.group(0)})")
    if extra and inst:
        return result(BUNDLED, f"with extras: {extra.group(0)} (instrument word: {inst.group(0)})")
    if consumable and inst and join:
        return result(BUNDLED, f"with consumables: {consumable.group(0)} "
                               f"(instrument word: {inst.group(0)}; joined by {join.group(0)})")
    if other_products:
        return result(BUNDLED, "another Registry product named: " + ", ".join(other_products))
    equal = EQUAL.search(text)
    if equal:
        return result(UNCLEAR, f"no firm model: {equal.group(0)}")
    if consumable or extra:
        word = (consumable or extra).group(0)
        return result(ACCESSORY, f"accessory / consumable word: {word}")
    model_only = _model_only(text, own_terms, configuration)
    if not inst and not model_only:
        return result(UNCLEAR, "no instrument word, and more than the model name")
    if cut_off:
        return result(UNCLEAR, f"{settings.CUT_OFF_FLAG}: extras may be hidden")
    if inst:
        return result(INSTRUMENT_ONLY, f"instrument word: {inst.group(0)}")
    return result(INSTRUMENT_ONLY, "model name only")
