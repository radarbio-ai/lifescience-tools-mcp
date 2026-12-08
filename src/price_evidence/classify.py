"""Automatic classification of one award description. Classes come from rules; their
measured accuracy (hand-check) is reported in class_accuracy.

Classes: "instrument only", "bundled", "service", "accessory / consumable", "unclear".
Before matching (price 1.5): a literal "\\N" becomes a space, and the agency names
"DEPARTMENT OF HEALTH AND HUMAN SERVICES" and "HEALTH AND HUMAN SERVICES" are removed.
Service words include ASSURANCE (not when the text starts with a catalogue code, A + 5
digits), CROSSLAB, SRV, MAINTENANC, (PRE-)INSPECTION, RECERTIFICATION, RE-CERT, UNINSTALL,
RE-INSTALL, REINSTALLATION and COVERAGE; INSTALLATION is an extra, not a service word.
LASER / LASERS is an instrument word only straight after a digit that does not follow a
letter ("5 LASER", "5-LASER"; not "A5 LASER", "CS5-LASER"); LSR is not one in "LSR FORTESSA".

Decision order (first that applies):
  1. bundled      - a service word, and the service is an add-on to an instrument: a join
                    word before the first service word, an instrument word or this row's name
                    before the join, no service word before the join, and between the join and
                    the service word neither an extra (LOADER, ...) nor this row's model name
                    ("CYTEK AURORA FLOW CYTOMETER WITH 1 YEAR WARRANTY"). When the join is
                    AND / WITH / PLUS and AGREEMENT / CONTRACT / PLAN / VISIT follows the
                    service word (or the text ends in SERVICE), it is a service (3) unless
                    a purchase word followed by an instrument word comes first ("PURCHASE OF
                    ... CYTOMETER WITH 1 YEAR SERVICE AGREEMENT" stays bundled)
  2. bundled      - a service word, and a purchase word followed by an instrument word before
                    the first service word ("PURCHASE OF ... CYTOMETER AND 1 YEAR SERVICE"),
                    except a service agreement bought with no join word between ("TO
                    PURCHASE SONY SH800 CELL SORTER MAINTENANCE/SERVICE AGREEMENT": service)
  3. service      - any other text with a service word, whatever the number of units
                    ("FACSYMPHONY A5 SE WITH A5 SERVICE CONTRACT")
  4. bundled      - more than one unit
  5. bundled      - extras (autosampler, loader, micro-sampling system, software, ...) together
                    with an instrument word ("AURORA 5L WITH AUTOMATED MICRO-SAMPLING SYSTEM")
  6. bundled      - a consumable joined to an instrument ("... WITH REAGENT KIT")
  7. bundled      - another Registry product named outside this row's own names (they are
                    blanked out first, so "CYTEK AURORA 4 AND CYTEK AURORA CS" names Aurora
                    for the Aurora CS row); siblings do not count, and a bare ambiguous
                    name counts only with one of its row's "Must appear with" terms
  8. unclear      - "brand name or equal" (no firm model)
  9. accessory / consumable - accessory or consumable words without an instrument
 10. unclear      - no instrument word and more than the model name
 11. unclear      - DLA text cut off by the source (would otherwise be instrument only)
 12. instrument only
Grants are classified on their title only (grant_title), never on the abstract.
The laser configuration is quoted from the text; laser_count only when the text states it.
"<this row's name> 5L" (one digit joined to L, straight after the name) is read as 5 lasers;
"10 L", "20L" and a "5L" elsewhere are not (litres). For the rows in
settings.DIGIT_AFTER_NAME_ROWS only, "<this row's name> 5" (one digit, no L or LASER) is
read as 5 lasers too ("CYTEK AURORA 5 CYTOMETER", "... CYTEK AURORA CS 4").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import settings
from .textmatch import normalize, phrase_in

BASIS = "automatic (rules); see class_accuracy"

INSTRUMENT_ONLY = "instrument only"
BUNDLED = "bundled"
SERVICE = "service"
ACCESSORY = "accessory / consumable"
UNCLEAR = "unclear"

_DLA_PREFIX = re.compile(r"^(\d{10})!")
# Fallback only (grant_title cuts at the first " - " first): a summary marker written with
# other whitespace around the hyphen. Forms seen: " - PROJECT SUMMARY/ABSTRACT",
# " - SUMMARY / ABSTRACT", " - PROJECT SUMMARY".
_GRANT_ABSTRACT = re.compile(r"\s+-\s+(?:PROJECT\s+)?SUMMARY\b(?:\s*/\s*ABSTRACT\b)?",
                             re.IGNORECASE)

SVC = re.compile(r"\b(SERVIC(?:E|ES|ING)|SVC|MAINTENANCE|MAINT|PM|PREVENTIVE|PREVENTATIVE|REPAIRS?|"
                 r"WARRANT(?:Y|IES)|SUPPORT PLAN|RENEWAL|SEVERABLE|\d+\s*-?\s*MOS?|"
                 r"ASSURANCE|CROSSLAB|SRV|MAINTENANC|PRE-INSPECTION|INSPECTION|"
                 r"RECERTIFICATION|RE-CERT|UNINSTALL|RE-INSTALL|REINSTALLATION|COVERAGE)\b")
CATALOGUE_FIRST = re.compile(r"^A\d{5}\b")  # "A29001 ATTUNE NXT ... AB ASSURANCE"
NOT_AFTER_CODE = ("ASSURANCE",)             # service words that do not count after it
AGREEMENT = re.compile(r"\b(?:AGREEMENT|CONTRACT|PLAN|VISIT)S?\b|\bSERVICE\W*$")
AGREEMENT_JOINS = ("AND", "WITH", "PLUS")
HHS_NAMES = ("DEPARTMENT OF HEALTH AND HUMAN SERVICES", "HEALTH AND HUMAN SERVICES")
BUY = re.compile(r"\b(PURCHASE|PROCURE(?:MENT)?|ACQUIRE|ACQUISITION|BUY|NEW)\b")
# LASER(S) only straight after a digit that does not follow a letter ("5 LASER", "5-LASER";
# not "A5 LASER"); the lookbehinds keep the matched text "LASER". LSR not in "LSR FORTESSA".
INST = re.compile(r"\b(CYT\w*METERS?|ANALY[SZ]ERS?|SORTERS?|INSTRUMENTS?|SYSTEMS?|"
                  r"(?<![A-Z]\d[ -])(?<=\d[ -])LASERS?|LSR(?![ -]FORTESSA\b)|AFC)\b")
NUMBER_WORD = re.compile(r"\b(TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN)\b(?![\s-]*LASERS?\b)")
PAREN_NUMBER = re.compile(r"\((\d+)\)")
NUMBER_UNITS = re.compile(r"\b(\d+)\s*(?:CELL\s+)?(ANALY[SZ]ERS|CYTOMETERS|SORTERS|UNITS|EACH|"
                          r"INSTRUMENTS|SYSTEMS)\b")
EXTRA = re.compile(r"\b(ACCESSOR(?:Y|IES)|AUTOSAMPLER|CYTKICK|(?:PLATE\s+)?LOADER|INSTALLATION|"
                   r"TRAINING|TRADE[\s-]?IN|UPGRADE|SOFTWARE|LICENSE|COMPUTER|WORKSTATION|"
                   r"BIOSAFETY CABINET|ENCLOSURE|MICRO[\s-]?SAMPLING(?:\s+SYSTEM)?)\b")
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


def grant_title(description: str) -> str:
    """A grant's title: the text before the first " - " (space, hyphen, space). Grant
    descriptions read "<TITLE> - <abstract>", and the abstract does not always start with
    "PROJECT SUMMARY" (" - WE REQUEST FUNDS ...", " - B. PROJECT ABSTRACT ..."). Without
    " - ", the text before a summary marker written with other spacing (" -  PROJECT
    SUMMARY"); else the whole description (short NIH titles have no abstract)."""
    text = description or ""
    cut = text.find(" - ")
    if cut >= 0:
        return text[:cut].rstrip()
    m = _GRANT_ABSTRACT.search(text)
    return text[:m.start()] if m else text


def _prep(description: str) -> str:
    _, text = split_dla_prefix(description or "")
    text = text.replace("\\N", " ").replace("™", "").replace("®", "").upper()
    text = re.sub(r"\s+", " ", text).strip()
    for name in HHS_NAMES:  # longest first
        text = text.replace(name, " ")
    return re.sub(r"\s+", " ", text).strip()


def _svc(text: str, pos: int = 0, endpos: int | None = None) -> re.Match | None:
    """The first service word in text[pos:endpos]; ASSURANCE does not count when the text
    starts with a catalogue code."""
    code = CATALOGUE_FIRST.match(text) is not None
    for m in SVC.finditer(text, pos, len(text) if endpos is None else endpos):
        if not (code and m.group(0) in NOT_AFTER_CODE):
            return m
    return None


_NOT_AFTER_DIGIT = r"(?![\s-]*(?:L|LASERS?)\b)"  # "5 L", "5-LASER": not the bare-digit form


def _model_digit_l(text: str, own_terms: tuple[str, ...], digit_after_name: bool = False
                   ) -> list[tuple[str, int, int]]:
    """(text, lasers, position) for "<one of this row's names> 5L" as 5 lasers: one digit 1-9
    joined to L, straight after the name (spaces or hyphens between: "CYTEK AURORA-CS 5L").
    Not read: "10 L CUBITAINER" (space before L), "20L" (two digits), or "5L" anywhere else
    (litres of sheath fluid). With digit_after_name (rows in settings.DIGIT_AFTER_NAME_ROWS),
    also "<name> 5": one digit 1-9 after a space or hyphen, then a word break, not followed by
    L or LASER ("CYTEK AURORA 5 CYTOMETER"; "TWO (2)" and "(64 + 3" are not after the name)."""
    out: list[tuple[str, int, int]] = []
    for t in own_terms:
        words = re.findall(r"[A-Z0-9]+", _prep(t))
        if not words:
            continue
        name = r"\b" + r"[\s-]+".join(map(re.escape, words))
        for m in re.finditer(name + r"[\s-]*([1-9])L\b", text):
            out.append((text[m.start(1):m.end()], int(m.group(1)), m.start(1)))
        if digit_after_name:
            for m in re.finditer(name + r"[\s-]+([1-9])\b" + _NOT_AFTER_DIGIT, text):
                out.append((m.group(1), int(m.group(1)), m.start(1)))
    return out


def laser_configuration(description: str, own_terms: tuple[str, ...] = (),
                        digit_after_name: bool = False) -> tuple[str | None, int | None]:
    """(configuration text as written, number of lasers when the text states it).
    own_terms (this row's names) are needed only for "<name> 5L" and, with digit_after_name,
    "<name> 5"."""
    text = _prep(description)
    model = _model_digit_l(text, own_terms, digit_after_name)
    position = {t: p for t, _, p in model}  # "5" alone: text.find would hit any earlier 5
    model_l = [(t, n) for t, n, _ in model]
    found: list[tuple[str, int]] = list(model_l)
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
    found.sort(key=lambda f: position.get(f[0], text.find(f[0])))
    configuration = "; ".join(dict.fromkeys(f[0] for f in found))
    stated = {t for t, _ in model_l}  # "5L" / "5" after the name states it, like "5 LASER"
    first_explicit = next((n for t, n in found if _N_LASERS.fullmatch(t) or t in stated), None)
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


def _service_add_on(text: str, svc: re.Match, own_terms: tuple[str, ...]) -> re.Match | None:
    """The join word that makes the service an add-on to an instrument, or None.
    A join word before the first service word counts when no service word comes before it,
    an instrument word or this row's name comes before it ("DIAGNOSIS AND REPAIR OF ATTUNE
    NXT" is a service), and the text between it and the service word holds neither an extra
    (LOADER, ...) nor this row's model name: "AURORA FLOW CYTOMETER WITH 1 YEAR WARRANTY" is
    an add-on; "AURORA 5 LASER WITH LOADER ... SERVICE AGREEMENT" and "CX7, VEVO 3100, AND
    CYTEK AURORA 5 PREVENTATIVE MAINTENANCE" are services for what is listed."""
    found = None
    for join in JOIN.finditer(text, 0, svc.start()):
        if _svc(text, 0, join.start()):
            break
        between = text[join.end():svc.start()]
        before = text[:join.start()]
        if (not EXTRA.search(between) and not any(phrase_in(t, between) for t in own_terms)
                and (INST.search(before) or any(phrase_in(t, before) for t in own_terms))):
            found = join
    return found


def _instrument_purchase(text: str, svc: re.Match) -> re.Match | None:
    """A purchase word followed by an instrument word, both before the first service word
    ("PURCHASE OF ... CYTOMETER AND SERVICE"). "ACQUISITION IS TO PROCURE MAINTENANCE
    SERVICES" buys the service, not an instrument."""
    for buy in BUY.finditer(text, 0, svc.start()):
        if INST.search(text, buy.end(), svc.start()):
            return buy
    return None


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
             other_products: tuple[str, ...] = (), cut_off: bool = False,
             digit_after_name: bool = False) -> Classification:
    text = _prep(description)
    configuration, laser_count = laser_configuration(description, own_terms, digit_after_name)

    def result(label: str, *reasons: str) -> Classification:
        return Classification(label, tuple(reasons), configuration, laser_count)

    svc = _svc(text)
    inst = INST.search(text)
    extra = EXTRA.search(text)
    consumable = CONSUMABLE.search(text)
    join = JOIN.search(text)

    if svc:
        agreement = AGREEMENT.search(text, svc.start()) is not None
        add_on = _service_add_on(text, svc, own_terms)
        buy = _instrument_purchase(text, svc)
        bought = (f"instrument + service (purchase word: {buy.group(0)}; "
                  f"service word: {svc.group(0)})") if buy else ""
        if add_on and agreement and add_on.group(0) in AGREEMENT_JOINS:
            # a service agreement after AND / WITH / PLUS: bundled only when bought with it
            return result(BUNDLED, bought) if buy else result(
                SERVICE, f"service word: {svc.group(0)}")
        if add_on:
            return result(BUNDLED, f"instrument + service (service as an add-on: "
                                   f"{add_on.group(0)} ... {svc.group(0)})")
        # a purchase word straight in front of a service agreement (no join word): service
        if buy and not (agreement and not JOIN.search(text, buy.end(), svc.start())):
            return result(BUNDLED, bought)
        return result(SERVICE, f"service word: {svc.group(0)}")
    qty = _quantity(text)
    if qty:
        return result(BUNDLED, f"more than one unit: {qty}")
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
