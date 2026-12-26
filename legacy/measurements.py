"""One shared policy for which measurements count, and which belong together.

Every analysis (risk detection, summary, history, trends, quality check, chat)
has to answer the same two questions, and used to answer them separately:

1. Which stored rows are usable?  -> :func:`usable_measurement`
2. Which rows form ONE chronological series? -> :func:`chronological_series`
"""
import math
import re

from sqlalchemy import and_, or_

from config import _norm_unit
from database import DataPoint


# ── Selection ────────────────────────────────────────────────────────────────

def has_result(numeric_only: bool = False):
    """SQL condition: the row carries a number or, unless excluded, a text result."""
    if numeric_only:
        return DataPoint.value.isnot(None)
    return or_(DataPoint.value.isnot(None), DataPoint.qualitative_value.isnot(None))


def usable_measurement(numeric_only: bool = False):
    """SQL condition for rows an analysis may use.

    Disabled rows and rows held back for review never count.  A qualitative
    result ("positiv") is a real result, so it counts unless the caller does
    arithmetic and asks for ``numeric_only``.
    """
    return and_(
        DataPoint.is_disabled.is_(False),
        DataPoint.needs_review.is_(False),
        has_result(numeric_only),
    )


def result_text(dp, lang: str = "de") -> str:
    """The reading as printed for a qualitative result, else the number."""
    if dp.value is not None:
        return f"{dp.value:g}"
    text = getattr(dp, "value_raw", None) or getattr(dp, "qualitative_value", None)
    return text or "—"


# ── Reference ranges ─────────────────────────────────────────────────────────

def format_reference_range(low, high) -> str:
    """'3.5–5.1', '< 5', '> 60' or '' — never 'None–10'."""
    if low is not None and high is not None:
        return f"{low}\u2013{high}"
    if high is not None:
        return f"< {high}"
    if low is not None:
        return f"> {low}"
    return ""


class TextResult(str):
    """A qualitative reading that knows whether it is abnormal."""

    def __new__(cls, text: str, is_abnormal: bool = False):
        self = super().__new__(cls, text)
        self.is_abnormal = is_abnormal
        return self

    def __getnewargs__(self):
        return str(self), self.is_abnormal


def prompt_row(dp, date) -> tuple:
    """One measurement as the prompt builders take it.

    ``(date, name, value, unit, ref_low, ref_high, is_abnormal)``; a result
    without a number carries its text as value and appends
    ``(qualitative_value, reference_raw)``.
    """
    row = (date, dp.canonical_name, dp.value, dp.unit,
           dp.ref_low, dp.ref_high, dp.is_abnormal)
    if dp.value is not None:
        return row
    return (row[:2] + (dp.value_raw or dp.qualitative_value,) + row[3:]
            + (dp.qualitative_value, dp.reference_raw))


def prompt_reference(row: tuple) -> str:
    """Reference range of a :func:`prompt_row`, '' when none is known."""
    text = format_reference_range(row[4], row[5])
    if text:
        return f"{text} {row[3] or ''}".rstrip()
    return (row[8] or "") if len(row) > 8 else ""


# ── Series ───────────────────────────────────────────────────────────────────

_DATE_IN_LABEL = re.compile(
    r"\b\d{1,2}[./-]\s?\d{1,2}(?:[./-]\s?(?:\d{4}|\d{2}))?\b|\b\d{4}-\d{2}-\d{2}\b")


def _label_identity(label) -> str | None:
    """A column label that says WHAT was measured ('liegend'), or None.

    A header that contains a date only says WHEN.  Comparing such headers would
    put every report into a series of its own, because each one is dated
    differently.
    """
    text = (label or "").strip().lower()
    if not text or _DATE_IN_LABEL.search(text):
        return None
    return text


def parallel_identity(dp):
    """What tells two results of the same report and date apart."""
    label = _label_identity(dp.column_label)
    return ("label", label) if label is not None else ("index", dp.column_index)


def _row_dp(row):
    """Accept both SQLAlchemy query rows and plain DataPoint objects."""
    return row.DataPoint if hasattr(row, "DataPoint") else row


def row_date(row):
    if hasattr(row, "DataPoint"):
        return row.report_date
    report = getattr(row, "report", None)
    return row.result_date or (report.report_date if report is not None else None)


def _same_value(a, b) -> bool:
    return a.value is not None and b.value is not None and math.isclose(
        a.value, b.value, rel_tol=1e-9, abs_tol=1e-12)


def _single_series(rows: list) -> list:
    """One row per date, oldest first; [] when the newest date is unclear.

    A cumulative report repeats earlier results.  The same value for the same
    date from another report is that repetition, not a second measurement.  Two
    DIFFERENT values for one date cannot be ordered, so that date is left out.
    """
    by_date: dict = {}
    for row in rows:
        by_date.setdefault(row_date(row), []).append(row)
    series = []
    newest = max(by_date) if by_date else None
    for date in sorted(by_date):
        group = sorted(by_date[date], key=lambda row: _row_dp(row).id or 0)
        latest = group[-1]
        if all(_same_value(_row_dp(row), _row_dp(latest)) for row in group):
            series.append(latest)
        elif date == newest:
            return []
    return series


def chronological_series(rows: list) -> list[list]:
    """Split one marker's numeric rows into series that may be compared in time.

    The measurement date orders a series; it is never part of its identity.
    Only when one report holds several different results for the same date
    (lying/standing, two samples) are the rows split, by what the column header
    says.  Undated rows have no place in time and are left out.  Series with
    fewer than two measurements are not returned.
    """
    dated = [row for row in rows
             if row_date(row) is not None and _row_dp(row).value is not None]
    if len(dated) < 2:
        return []
    if len({_norm_unit(_row_dp(row).unit or "") for row in dated}) != 1:
        return []

    per_report_date: dict = {}
    for row in dated:
        per_report_date.setdefault((_row_dp(row).report_id, row_date(row)), []).append(row)
    parallel = any(
        len({parallel_identity(_row_dp(row)) for row in group}) > 1
        for group in per_report_date.values()
    )
    if parallel:
        groups: dict = {}
        for row in dated:
            groups.setdefault(parallel_identity(_row_dp(row)), []).append(row)
        candidates = list(groups.values())
    else:
        candidates = [dated]
    return [series for series in map(_single_series, candidates) if len(series) >= 2]
