"""Load the instrument registry CSV (Google Sheet "Registry" tab export).

- Columns are read BY HEADER NAME (whitespace / BOM tolerant).
- Row 2 of the export (first data row) is an instruction row and is skipped
  when it looks like one; otherwise it is kept and a warning is raised.
- Only rows with "Ready for server 1? - formula" = Y are used, unless
  include_not_ready=True (used by the name lookup); those rows carry ready=False.
- "Checked by" and "As-of date" are optional columns, copied as written.
- "Product Type" (exact header) is read into Product.product_type;
  RegistryLoad.has_product_type says whether the column exists. It is not an
  optional column: a file without it raises no warning. When it exists, the
  loader warns (never errors) about a value outside settings.PRODUCT_TYPES
  (any named row, Ready or not) and about a Ready = Y row that is not
  Instrument (such rows are refused by the adoption tools).
- (TM) and (R) symbols are stripped from all text.
- Every load records which file was read (RegistryInfo: file name only,
  product rows, Ready rows); each Product carries it so every result can
  state its Registry. load_registry_or_sample() falls back to the bundled
  sample file when INSTRUMENT_REGISTRY_CSV is unset and labels it
  "sample Registry".
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from lstools_common.config import ConfigError, env

from .settings import (
    ENV_REGISTRY_CSV,
    INSTRUMENT_TYPE,
    PRODUCT_TYPES,
    is_instrument_type,
    is_known_product_type,
)

COL_NAME = "Platform / product name"
COL_COMPANY = "Company (owner today)"
COL_SUBCATEGORY = "Subcategory"
COL_TECHNOLOGY = "Technology type"
COL_VARIANTS = ("Name variant 1", "Name variant 2", "Name variant 3", "Name variant 4")
COL_AMBIGUOUS = "Ambiguous name? (Y/N)"
COL_MUST_APPEAR = "Must appear with (for ambiguous names)"
COL_LAUNCH_YEAR = "Launch year"
COL_PRIORITY = "Priority (1-3)"
COL_READY = "Ready for server 1? - formula"
COL_CHECKED_BY = "Checked by"
COL_AS_OF = "As-of date"
COL_PRODUCT_TYPE = "Product Type"  # exact header (capital T)
OPTIONAL_COLUMNS = (COL_CHECKED_BY, COL_AS_OF)

REQUIRED_COLUMNS = (
    COL_NAME, COL_COMPANY, *COL_VARIANTS, COL_AMBIGUOUS,
    COL_MUST_APPEAR, COL_LAUNCH_YEAR, COL_READY,
)

INSTRUCTION_MARKERS = ("you fill in", "do not edit")
SAMPLE_REGISTRY = Path(__file__).resolve().parents[2] / "data" / "registry_sample.csv"

_QUOTED = re.compile(r'["“”]([^"“”]*)["“”]')
_OR = re.compile(r"\bOR\b", re.IGNORECASE)


class RegistryError(RuntimeError):
    pass


@dataclass(frozen=True)
class RegistryInfo:
    """Which Registry a result came from (file name only, never the full path)."""

    file: str
    is_sample: bool
    product_rows: int  # rows with a product name (instruction row excluded)
    ready_rows: int    # of those, Ready = Y

    @property
    def label(self) -> str:
        if self.is_sample:
            return f"sample Registry ({self.file}): {self.product_rows} rows, {self.ready_rows} Ready"
        return f"{self.file}: {self.product_rows} rows, {self.ready_rows} Ready"

    def to_dict(self) -> dict:
        return {"file": self.file, "is_sample": self.is_sample, "product_rows": self.product_rows,
                "ready_rows": self.ready_rows, "label": self.label}


@dataclass(frozen=True)
class Product:
    name: str
    company: str
    subcategory: str = ""
    technology_type: str = ""
    variants: tuple[str, ...] = ()
    ambiguous: bool = False
    must_appear_with: tuple[str, ...] = ()
    launch_year: int | None = None
    priority: str = ""
    row_number: int = 0  # 1-based spreadsheet row (header = row 1)
    checked_by: str = ""
    as_of_date: str = ""
    ready: bool = True
    product_type: str = ""  # "Product Type" column; "" when empty or absent
    registry: RegistryInfo | None = field(default=None, compare=False)  # set by the loader

    @property
    def all_names(self) -> tuple[str, ...]:
        """Product name followed by variants, de-duplicated case-insensitively."""
        seen: set[str] = set()
        out: list[str] = []
        for term in (self.name, *self.variants):
            key = term.casefold()
            if term and key not in seen:
                seen.add(key)
                out.append(term)
        return tuple(out)


@dataclass
class RegistryLoad:
    products: list[Product] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: RegistryInfo | None = None
    has_product_type: bool = False  # the file has a "Product Type" column


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    value = value.replace("™", "").replace("®", "").replace(" ", " ")
    return re.sub(r"\s+", " ", value).strip()


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", h.replace("﻿", "")).strip()


def _is_yes(value: str) -> bool:
    return clean_text(value).upper() in {"Y", "YES"}


def parse_must_appear(cell: str) -> tuple[list[str], list[str]]:
    """Parse '"Cytek"' or '"Agilent" OR "ACEA Biosciences"' or 'Cytek'.

    Returns (terms, warnings).
    """
    cell = clean_text(cell)
    if not cell:
        return [], []
    warnings: list[str] = []
    quoted = [clean_text(t) for t in _QUOTED.findall(cell)]
    quoted = [t for t in quoted if t]
    if quoted:
        leftover = _OR.sub(" ", _QUOTED.sub(" ", cell)).strip()
        if leftover:
            warnings.append(f"unexpected text {leftover!r} ignored in Must appear with {cell!r}")
        return quoted, warnings
    if '"' in cell or "“" in cell or "”" in cell:
        warnings.append(f"unbalanced quotes in Must appear with {cell!r}; treated as plain text")
        cell = clean_text(re.sub(r'["“”]', "", cell))
    parts = [clean_text(p) for p in _OR.split(cell)]
    parts = [p for p in parts if p]
    if len(parts) > 1:
        warnings.append(
            f"unquoted terms joined by OR in Must appear with {cell!r}; "
            "split into separate terms (quote them in the sheet to be explicit)"
        )
    return parts, warnings


def _parse_year(raw: str) -> int | None:
    raw = clean_text(raw)
    if not raw:
        return None
    m = re.fullmatch(r"(\d{4})(?:\.0+)?", raw)
    if not m:
        raise ValueError(raw)
    return int(m.group(1))


def resolve_registry_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path).expanduser()
    raw = env(ENV_REGISTRY_CSV)
    if raw is None:
        raise ConfigError(f"Environment variable {ENV_REGISTRY_CSV} is not set.")
    return Path(raw).expanduser()


def load_registry(
    path: str | Path | None = None, *, include_not_ready: bool = False,
    _is_sample: bool | None = None,
) -> RegistryLoad:
    csv_path = resolve_registry_path(path)
    is_sample = _is_sample if _is_sample is not None else _same_file(csv_path, SAMPLE_REGISTRY)
    if not csv_path.is_file():
        raise RegistryError(f"Registry CSV not found at the path in {ENV_REGISTRY_CSV}.")

    result = RegistryLoad()
    with csv_path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        try:
            raw_header = next(reader)
        except StopIteration as exc:
            raise RegistryError("Registry CSV is empty.") from exc
        header = [_norm_header(h) for h in raw_header]
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            raise RegistryError(f"Registry CSV is missing columns: {missing}")
        idx = {name: header.index(name) for name in header if name}
        result.has_product_type = COL_PRODUCT_TYPE in idx
        for col in OPTIONAL_COLUMNS:
            if col not in header:
                result.warnings.append(f"column {col!r} not found; it will be empty in results")

        def cell(row: list[str], col: str) -> str:
            i = idx.get(col)
            return row[i] if i is not None and i < len(row) else ""

        product_rows = ready_rows = 0
        for line_no, row in enumerate(reader, start=2):
            if not any(c.strip() for c in row):
                continue
            if line_no == 2:
                joined = " ".join(row).lower()
                if any(m in joined for m in INSTRUCTION_MARKERS):
                    continue
                result.warnings.append(
                    "row 2 does not look like the instruction row; it was kept as data"
                )

            ready = _is_yes(cell(row, COL_READY))
            if clean_text(cell(row, COL_NAME)):
                product_rows += 1
                ready_rows += ready
                if result.has_product_type:
                    result.warnings.extend(_product_type_warnings(
                        line_no, clean_text(cell(row, COL_NAME)),
                        clean_text(cell(row, COL_PRODUCT_TYPE)), ready))
            if not ready and not include_not_ready:
                continue

            name = clean_text(cell(row, COL_NAME))
            if not name:
                if ready:
                    result.warnings.append(
                        f"row {line_no}: Ready = Y but product name is empty; skipped")
                continue

            # Warnings are only raised for rows that will be counted.
            must, must_warn = parse_must_appear(cell(row, COL_MUST_APPEAR))
            if ready:
                result.warnings.extend(f"row {line_no} ({name}): {w}" for w in must_warn)

            try:
                launch_year = _parse_year(cell(row, COL_LAUNCH_YEAR))
            except ValueError:
                launch_year = None
                if ready:
                    result.warnings.append(
                        f"row {line_no} ({name}): Launch year {cell(row, COL_LAUNCH_YEAR)!r} "
                        "is not a 4-digit year; ignored"
                    )

            variants = tuple(v for v in (clean_text(cell(row, c)) for c in COL_VARIANTS) if v)
            result.products.append(
                Product(
                    name=name,
                    company=clean_text(cell(row, COL_COMPANY)),
                    subcategory=clean_text(cell(row, COL_SUBCATEGORY)),
                    technology_type=clean_text(cell(row, COL_TECHNOLOGY)),
                    variants=variants,
                    ambiguous=_is_yes(cell(row, COL_AMBIGUOUS)),
                    must_appear_with=tuple(must),
                    launch_year=launch_year,
                    priority=clean_text(cell(row, COL_PRIORITY)),
                    row_number=line_no,
                    checked_by=clean_text(cell(row, COL_CHECKED_BY)),
                    as_of_date=clean_text(cell(row, COL_AS_OF)),
                    ready=ready,
                    product_type=clean_text(cell(row, COL_PRODUCT_TYPE)),
                )
            )
    info = RegistryInfo(csv_path.name, is_sample, product_rows, ready_rows)
    result.info = info
    result.products = [replace(p, registry=info) for p in result.products]
    return result


def _product_type_warnings(line_no: int, name: str, ptype: str, ready: bool) -> list[str]:
    out = []
    if ptype and not is_known_product_type(ptype):
        out.append(f"row {line_no} ({name}): {ptype!r} is not a known Product Type "
                   f"(known: {', '.join(PRODUCT_TYPES)})")
    if ready and not is_instrument_type(ptype):
        shown = f"is {ptype!r}" if ptype else "is empty"
        out.append(f"row {line_no} ({name}): Ready = Y but Product Type {shown}, not "
                   f"{INSTRUMENT_TYPE}; the adoption tools do not include it")
    return out


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def load_registry_or_sample(*, include_not_ready: bool = False) -> RegistryLoad:
    """The Registry in INSTRUMENT_REGISTRY_CSV, or the bundled sample when it is
    unset. Results then say "sample Registry" (RegistryInfo.is_sample)."""
    if env(ENV_REGISTRY_CSV) is not None:
        return load_registry(include_not_ready=include_not_ready)
    load = load_registry(SAMPLE_REGISTRY, include_not_ready=include_not_ready, _is_sample=True)
    load.warnings.insert(0, f"{ENV_REGISTRY_CSV} is not set: using the sample Registry "
                            f"({SAMPLE_REGISTRY.name})")
    return load
