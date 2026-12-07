"""Measured accuracy of the counts, from hand-check verdict files.

A verdict file is a hand-check CSV (from handcheck.csv_row) with the verdict
column filled in, saved as <anything>_verdicts_<YYYY-MM-DD>.csv in the
folder named by INSTRUMENT_VERDICTS_DIR (no default). The date in the name
is the date it was judged.

Only the "id" and "verdict" columns are read. Every other column, in
particular "sentence" (some sentences were pasted by hand from papers that
are not open access), is dropped as each row is read and never returned.

Seed, method version, set size, years and the date drawn come from the saved
sample JSON (INSTRUMENT_SAMPLES_DIR), not from the verdict file. A verdict
file belongs to every saved sample whose paper IDs it holds in full. Linking
by whole sample, not by single ID, matters because one paper can be in two
samples.

Verdict labels: Y/y = real use, N/n = not a real use, ? = unclear (excluded
from the count). A family row may allow extra labels that mean "real use of
a family member" (settings.FAMILY_MEMBER_VERDICTS: "CS" for the Aurora
family row), shown as "(incl. N Aurora CS)". Any other label, an empty
verdict, or one ID with two different verdicts rejects the file.

Separate checks of the same set are listed separately; they are never pooled.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lstools_common.config import ConfigError, env

from . import settings
from .europepmc import METHOD_VERSION

SETS = ("strict", "broad_only", "pre_launch")
SET_MEANING = {
    "strict": "papers matched by STRICT",
    "broad_only": "papers matched by BROAD but not by STRICT (BROAD minus STRICT)",
    "pre_launch": "papers matched by BROAD in years before the launch year",
}
NOT_HAND_CHECKED = "not hand-checked"
BASE_LABELS = {"Y": "real", "y": "real", "N": "not_real", "n": "not_real", "?": "unclear"}
VERDICT_FILE_GLOB = "*_verdicts_*.csv"
_JUDGED = re.compile(r"_verdicts_(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.csv$")
_MAX_LABEL_SHOWN = 20


def _show_label(raw: str) -> str:
    """A verdict value for an error message, cut short so a mistyped cell can't
    copy text into the output."""
    return repr(raw if len(raw) <= _MAX_LABEL_SHOWN else raw[:_MAX_LABEL_SHOWN] + "…")


def resolve_verdicts_dir(directory: str | Path | None = None) -> Path:
    if directory is not None:
        return Path(directory).expanduser()
    raw = env(settings.ENV_VERDICTS_DIR)
    if raw is None:
        raise ConfigError(f"Environment variable {settings.ENV_VERDICTS_DIR} is not set.")
    return Path(raw).expanduser()


@dataclass
class VerdictFile:
    name: str                      # file name only; internal, never in tool output
    judged: str | None             # date from the file name
    label: str = "a verdict file"  # how output text names it: by date, never by file name
    verdicts: dict[str, str] = field(default_factory=dict)  # paper id -> raw label
    problems: list[str] = field(default_factory=list)       # any problem rejects the file


def read_verdict_file(path: Path) -> VerdictFile:
    """id -> verdict for one file. Reads no other column."""
    m = _JUDGED.search(path.name)
    vf = VerdictFile(path.name, m.group(1) if m else None)
    if vf.judged is None:
        vf.problems.append(f"{vf.label}: no _verdicts_YYYY-MM-DD date in the file name")
    else:
        vf.label = f"verdict file judged {vf.judged}" + (f" (#{m.group(2)})" if m.group(2) else "")
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            names = reader.fieldnames or []
            missing = [c for c in ("id", "verdict") if c not in names]
            if missing:
                vf.problems.append(f"{vf.label}: missing column(s) {missing}")
                return vf
            for line_no, row in enumerate(reader, start=2):
                paper_id = (row.get("id") or "").strip()
                label = (row.get("verdict") or "").strip()
                row.clear()  # nothing but id and verdict leaves this loop
                if not paper_id:
                    vf.problems.append(f"{vf.label} line {line_no}: id is empty")
                    continue
                if not label:  # kept, so the file still links to its sample and is rejected
                    vf.problems.append(f"{vf.label} line {line_no} (id {paper_id}): "
                                       "verdict is empty")
                old = vf.verdicts.get(paper_id)
                if old is not None and old != label:
                    vf.problems.append(f"{vf.label}: id {paper_id} has two verdicts "
                                       f"({_show_label(old)} and {_show_label(label)})")
                vf.verdicts[paper_id] = label
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        vf.problems.append(f"{vf.label}: could not be read ({type(exc).__name__})")
    return vf


@dataclass(frozen=True)
class SampleInfo:
    sample_id: str      # file stem; what get_adoption_evidence takes
    product: str
    set: str
    seed: int
    method_version: str
    set_size: int
    drawn: str
    years_searched: tuple[int, ...] | None
    ids: frozenset[str]


def read_sample_info(path: Path) -> SampleInfo:
    """Header and paper IDs of one saved sample JSON. Raises ValueError."""
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"a saved sample file is not readable as JSON ({type(exc).__name__})") from exc
    if not isinstance(rec, dict):
        raise ValueError("a saved sample file is not a saved sample (not a JSON object)")
    missing = [k for k in ("product", "set", "seed", "date", "set_size", "papers") if k not in rec]
    if missing:
        raise ValueError(f"a saved sample file is not a saved sample (missing {missing})")
    years = rec.get("years_searched")
    return SampleInfo(
        sample_id=path.stem, product=str(rec["product"]), set=str(rec["set"]),
        seed=rec["seed"], method_version=str(rec.get("method_version", "unknown")),
        set_size=rec["set_size"], drawn=str(rec["date"]),
        years_searched=tuple(years) if years else None,
        ids=frozenset(str(p["id"]) for p in rec["papers"] if isinstance(p, dict) and "id" in p),
    )


def list_samples(directory: Path) -> tuple[list[SampleInfo], list[str]]:
    """All saved samples in a folder (not recursive), and problems with any file."""
    samples: list[SampleInfo] = []
    problems: list[str] = []
    for path in sorted(directory.glob("*.json")):
        try:
            samples.append(read_sample_info(path))
        except ValueError as exc:
            problems.append(str(exc))
    return samples, problems


@dataclass
class CheckEntry:
    set: str
    measures: str
    sample_id: str
    verdict_file: str
    status: str                     # "measured" | "rejected"
    text: str
    real: int | None = None         # includes family-member real uses
    checked: int | None = None      # real + not real (unclear excluded)
    unclear: int | None = None
    incl_members: dict[str, int] = field(default_factory=dict)  # e.g. {"Aurora CS": 1}
    seed: int | None = None
    method_version: str | None = None
    set_size: int | None = None
    drawn: str | None = None
    judged: str | None = None
    years_searched: list[int] | None = None

    def to_dict(self) -> dict:
        """For tool output: verdict_file (a file name) is left out."""
        return {k: v for k, v in asdict(self).items()
                if v is not None and v != {} and k != "verdict_file"}


@dataclass
class AccuracyReport:
    product: str
    by_set: dict[str, list[CheckEntry]] = field(default_factory=dict)
    not_checked_text: str = NOT_HAND_CHECKED
    problems: list[str] = field(default_factory=list)

    def for_set(self, which: str) -> list[dict]:
        entries = self.by_set.get(which) or []
        if not entries:
            return [{"set": which, "measures": SET_MEANING.get(which, which),
                     "status": "not_hand_checked", "text": self.not_checked_text}]
        return [e.to_dict() for e in entries]


def checked_phrase(checked_by: str | None) -> str:
    """"checked", or "hand-checked by <name>" when the publisher name is set."""
    return f"hand-checked by {checked_by}" if checked_by else "checked"


def describe(real: int, checked: int, unclear: int, members: dict[str, int], s: SampleInfo,
             judged: str | None, current_method: str = METHOD_VERSION,
             checked_by: str | None = None) -> str:
    incl = "".join(f" (incl. {n} {name})" for name, n in members.items() if n)
    method = f"method {s.method_version}"
    if s.method_version != current_method:
        method += f" (counts now use method {current_method})"
    years = ("all years" if s.years_searched is None
             else "years " + ", ".join(str(y) for y in s.years_searched))
    return (f"{real} of {checked} {checked_phrase(checked_by)} were real uses{incl} "
            f"({unclear} unclear excluded), "
            f"seed {s.seed}, {method}, set size {s.set_size}, {years}, "
            f"drawn {s.drawn}, judged {judged or 'date unknown'}")


def _year_runs(years: list[int]) -> str:
    """2019, 2020, 2021, 2026 -> "2019–2021 and 2026"."""
    runs: list[list[int]] = []
    for y in sorted(set(years)):
        if runs and y == runs[-1][1] + 1:
            runs[-1][1] = y
        else:
            runs.append([y, y])
    parts = [str(a) if a == b else f"{a}–{b}" for a, b in runs]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def years_note(sampled: list[int] | None, counted: list[int]) -> str | None:
    """The note for a check whose sample did not cover every counted year; None when the
    sample covers them all or was drawn from all years (sampled is None)."""
    if not sampled:
        return None
    outside = [y for y in counted if y not in sampled]
    if not outside:
        return None
    verb = "was" if len(set(outside)) == 1 else "were"
    return (f"Accuracy was measured on {_year_runs(sampled)} papers only; this count also "
            f"covers {_year_runs(outside)}, which {verb} not sampled.")


def _entry(s: SampleInfo, vf: VerdictFile, product: str, current_method: str,
           checked_by: str | None = None) -> CheckEntry:
    base = dict(set=s.set, measures=SET_MEANING.get(s.set, s.set), sample_id=s.sample_id,
                verdict_file=vf.name, seed=s.seed, method_version=s.method_version,
                set_size=s.set_size, drawn=s.drawn, judged=vf.judged,
                years_searched=list(s.years_searched) if s.years_searched else None)
    family = settings.FAMILY_MEMBER_VERDICTS.get(product, {})
    every_family_label = {lab for fam in settings.FAMILY_MEMBER_VERDICTS.values() for lab in fam}
    problems = list(vf.problems)
    real = not_real = unclear = 0
    members: dict[str, int] = {}
    for paper_id in sorted(s.ids):
        label = vf.verdicts[paper_id]
        if not label:
            continue  # already in vf.problems
        if label in BASE_LABELS:
            kind = BASE_LABELS[label]
            real += kind == "real"
            not_real += kind == "not_real"
            unclear += kind == "unclear"
        elif label in family:
            real += 1
            members[family[label]] = members.get(family[label], 0) + 1
        elif label in every_family_label:
            allowed = [f for f, labs in settings.FAMILY_MEMBER_VERDICTS.items() if label in labs]
            problems.append(f"{vf.label} (id {paper_id}): verdict {_show_label(label)} is only "
                            f"allowed for the {', '.join(allowed)} family row, and this sample "
                            f"is of {product!r}")
        else:
            problems.append(f"{vf.label} (id {paper_id}): unknown verdict {_show_label(label)} "
                            "(allowed: Y, y, N, n, ?"
                            + "".join(f", {lab}" for lab in family) + ")")
    if problems:
        return CheckEntry(**base, status="rejected",
                          text="hand-check file rejected: " + "; ".join(problems))
    checked = real + not_real
    return CheckEntry(**base, status="measured", real=real, checked=checked, unclear=unclear,
                      incl_members=members,
                      text=describe(real, checked, unclear, members, s, vf.judged,
                                    current_method, checked_by))


def hand_checks(
    product: str, samples_dir: Path | None, verdicts_dir: Path | None, *,
    current_method: str = METHOD_VERSION, checked_by: str | None = None,
) -> AccuracyReport:
    """Measured accuracy for one product, per set, from verdict files only. checked_by:
    the publisher name; the text then reads "N of M hand-checked by <name> were ..."."""
    report = AccuracyReport(product)
    if verdicts_dir is None:
        report.not_checked_text = (f"{NOT_HAND_CHECKED} (no verdict folder: "
                                   f"{settings.ENV_VERDICTS_DIR} is not set)")
        return report
    if samples_dir is None:
        report.not_checked_text = (f"{NOT_HAND_CHECKED} (verdicts cannot be linked to samples: "
                                   "INSTRUMENT_SAMPLES_DIR is not set)")
        return report
    for folder, var in ((verdicts_dir, settings.ENV_VERDICTS_DIR),
                        (samples_dir, "INSTRUMENT_SAMPLES_DIR")):
        if not folder.is_dir():
            report.not_checked_text = f"{NOT_HAND_CHECKED} (the {var} folder does not exist)"
            report.problems.append(f"the {var} folder does not exist")
            return report

    samples, sample_problems = list_samples(samples_dir)
    report.problems.extend(sample_problems)
    mine = [s for s in samples if s.product.casefold() == product.casefold()]
    for path in sorted(verdicts_dir.glob(VERDICT_FILE_GLOB)):
        vf = read_verdict_file(path)
        covered = [s for s in mine if s.ids and s.ids <= vf.verdicts.keys()]
        if vf.problems and not covered:
            report.problems.append("verdict file not used: " + "; ".join(vf.problems))
        for s in covered:
            report.by_set.setdefault(s.set, []).append(_entry(s, vf, product, current_method,
                                                                 checked_by))
    for entries in report.by_set.values():
        entries.sort(key=lambda e: (e.drawn or "", e.seed or 0, e.verdict_file))
    return report
