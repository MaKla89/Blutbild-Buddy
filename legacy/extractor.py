from datetime import datetime
import json
from pathlib import Path
import re

import streamlit as st
from sqlalchemy.orm import Session as SASession

from config import (
    REPORTS_DIR, resolve_canonical, get_default_ref_range,
    marker_fits_specimen, specimen_marker_name, specimen_of,
    sanitize_unit, canonicalize_unit, unit_known_for_marker,
    resolve_unit_qualified_variant, STRUCTURAL_REVIEW_REASONS,
    _norm_unit, _convert_ref_range,
)
from database import (
    Report, DataPoint, Patient, ReportArtifact, DataQualityFinding, PendingUpload,
    ExtractionEntry, get_or_create_patient, _canonical_base, get_registry,
    list_pending_uploads, remove_pending_upload, backfill_extraction_entries,
    recompute_abnormal,
)
from pdf_processor import pdf_to_base64_jpeg, file_hash
from llm_client import (
    _build_client, extract_page, extract_pages_batch, is_job_aborted,
    normalize_names, LLMBatchOrderError,
)
from schemas import (
    bare_number, looks_like_range, parse_range_parts, value_comparison_operator,
    is_scale_reading, qualitative_result_is_abnormal, reference_bounds_error,
)
from translations import t, _get_lang


def _normalize_name(name: str, unit: str | None, mappings: list[dict], canonical_list: list[str], registry: dict | None = None) -> str:
    # 1) LLM mapping (if available from batch call). A mapping applies when the
    # name matches case-insensitively AND the units are compatible: a mapping
    # with null/missing unit applies to any unit, otherwise both units must be
    # equal case-insensitively. An exact-unit match wins over a unit-less one.
    name_lower = name.strip().lower()
    unit_lower = unit.strip().lower() if isinstance(unit, str) and unit.strip() else None
    fallback_mapping = None
    for m in mappings:
        if m["original"].strip().lower() != name_lower:
            continue
        m_unit = m.get("unit")
        m_unit_lower = m_unit.strip().lower() if isinstance(m_unit, str) and m_unit.strip() else None
        if m_unit_lower is None:
            # Unit-less mapping: applies to any unit (kept as fallback only)
            if fallback_mapping is None:
                fallback_mapping = m
        elif m_unit_lower == unit_lower:
            return m["canonical"]  # exact-unit match — best possible
    if fallback_mapping is not None:
        return fallback_mapping["canonical"]

    # 2) Deterministic alias lookup — no LLM needed
    resolved = resolve_canonical(name, unit, registry=registry)
    if resolved:
        return resolved

    # 3) Fallback: try exact canonical name match (case-insensitive)
    name_lower = name.strip().lower()
    for canonical in canonical_list:
        if _canonical_base(canonical).lower() == name_lower:
            return canonical

    # 4) Nothing matched — return original name as-is
    return name


def _parse_reference_range(ref_str: str | None, unit: str | None = None) -> tuple[float | None, float | None]:
    """'4,2-6,1' → (4.2, 6.1); '< 5.2' / '≤ 5' / 'bis 5' → (None, high);
    '> 120' / '≥ 5' → (low, None); '-3 - 3' → (-3.0, 3.0); a trailing unit is
    ignored. German thousands dots ('150.000 - 400.000') are honoured — see
    schemas.parse_number; ``unit`` disambiguates a lone 'x.yyy' bound.
    """
    parts = parse_range_parts(ref_str, unit)
    if parts is None:
        return None, None
    return parts[0], parts[1]


def _qualitative_reading(entry) -> bool:
    """Whether an entry is a qualitative result rather than a lost number."""
    if entry.value is not None:
        return False
    raw = (entry.value_raw or "").strip()
    if not raw or is_scale_reading(raw):
        return True
    return not any(char.isdigit() for char in raw)


def _reference_details(entry, canonical: str | None, unit: str | None) -> dict:
    """Return printed reference metadata and bounds safe for this measurement.

    Bounds are converted to the measurement unit when the printed reference
    carries another unit.  A measurement without a unit is valid: ratios,
    indices, and other dimensionless readings do not need an invented unit.
    A unitless printed range is therefore usable as printed.  If the printed
    reference explicitly carries a unit while the measurement does not, its
    numeric bounds are withheld and an issue is returned for review instead of
    comparing numbers from different unit contexts.  The raw reference and its
    printed status remain available for audit either way.
    """
    raw = (entry.reference_raw or entry.reference_range or "").strip() or None
    status = entry.reference_status or "missing"
    parsed = parse_range_parts(raw, entry.reference_unit or unit)
    low, high = (parsed[0], parsed[1]) if parsed else (None, None)
    # The schema has already normalised structured bounds. Prefer a supplied
    # bound over the raw text, while retaining a one-sided None bound. Also
    # check here so legacy/directly constructed entries cannot bypass the
    # schema's reversed-bound guard.
    invalid_reference = bool(getattr(entry, "reference_invalid", False))
    if reference_bounds_error(entry.reference_low, entry.reference_high) \
            or (looks_like_range(raw) and parsed is None):
        invalid_reference = True
    if entry.reference_low is not None:
        low = entry.reference_low
    if entry.reference_high is not None:
        high = entry.reference_high
    if invalid_reference:
        low = high = None
        status = "unparseable"
    printed_unit = entry.reference_unit or (parsed[2] if parsed else None)
    reference_unit = sanitize_unit(printed_unit) if printed_unit else None
    has_numeric = low is not None or high is not None
    printed = bool(raw) or status in {"qualitative", "unparseable"}
    issue = "reference_unparseable" if invalid_reference else None
    if printed_unit and reference_unit is None:
        issue = "reference_unit"
    if has_numeric:
        if issue is None:
            if not unit:
                if reference_unit:
                    # The value is dimensionless, but the printed range names
                    # a unit. Keep the raw evidence and ask for a correction
                    # rather than silently dropping or converting the bounds.
                    issue = "reference_unit"
                # With no reference unit either, the range and value share a
                # dimensionless context and need no conversion.
            elif reference_unit is None:
                # Legacy/reference text without a suffix uses the measurement unit.
                reference_unit = unit
            elif _norm_unit(reference_unit) != _norm_unit(unit):
                converted_low, converted_high = _convert_ref_range(
                    canonical, low, high, reference_unit, unit)
                if converted_low is None and converted_high is None:
                    issue = "reference_unit"
                else:
                    low, high = converted_low, converted_high
    elif printed and not _qualitative_reading(entry) and issue is None:
        issue = ("reference_qualitative" if status == "qualitative"
                 else "reference_unparseable")
    if invalid_reference:
        # Contradictory or reversed reference evidence must not be downgraded
        # to a unit/qualitative hint; it always needs review.
        issue = "reference_unparseable"
    if has_numeric and issue is None:
        status = "numeric"
    return {
        "low": low if issue is None else None,
        "high": high if issue is None else None,
        "raw": raw,
        "status": status,
        "reference_unit": reference_unit,
        "printed": printed,
        "had_numeric": has_numeric,
        "usable_printed": has_numeric and issue is None,
        "issue": issue,
    }


def _row_name(entry) -> str:
    """Identity of a table row within one page: printed name plus material.

    'Leukozyten' in the blood section and in the urine section are two rows.
    """
    name = (entry.name or "").strip().lower()
    specimen = getattr(entry, "specimen", None)
    if not name or specimen in (None, "blood"):
        return name
    return f"{name}\0{specimen}"


def _is_value_abnormal(value: float | None, ref_low: float | None, ref_high: float | None) -> bool:
    """Return True if value is outside the reference range.

    One-sided bounds count too (R3-08): "< 5.2" → high only, "> 120" → low
    only. A value beyond the single bound is abnormal. With no usable bound
    (or a non-numeric value) nothing can be flagged.
    """
    if value is None or reference_bounds_error(ref_low, ref_high):
        return False
    if ref_low is not None and value < ref_low:
        return True
    if ref_high is not None and value > ref_high:
        return True
    return False


# ── Table layout / column-confusion guards ───────────────────────────────────
# A lab report table has one name column, ONE reference column, and often
# SEVERAL result columns (one per draw date, or a lying/standing pair). The two
# failure modes this guards:
#   (a) the reference cell is read as the measurement (or vice versa) — the
#       reference and result columns are swapped;
#   (b) a multi-column report is collapsed into one series, silently keeping
#       only one of its measurements.
# The extraction prompt now forces the model to declare the layout first
# ("columns", each with a role) and to tag every entry with its result column
# ("column_index"). Everything below validates that declaration deterministically
# and turns a violation into a DataQualityFinding the user confirms — a detected
# swap is NEVER applied silently, because "which cell was right" cannot always be
# decided from the data alone.

_DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%Y/%m/%d", "%d/%m/%Y", "%d %b %Y", "%d %B %Y")

# Thresholds for check (7) — the systematic ``value == reference bound`` pattern.
# A single value landing exactly on a limit is ordinary; a whole page where a
# third of the rows do is a column misread (the model grabbed the reference
# cell's first/second number as the measurement). Both a minimum count and a
# minimum fraction are required so a short page with one coincidence never fires.
_MIN_BOUND_MATCHES = 4
_MIN_BOUND_FRACTION = 0.3

# Confidence below which the extractor surfaces a "the reader wasn't sure about
# this cell" finding (check C). The prompt asks the model to emit a confidence
# ONLY for a cell it had to guess at, so a value this low is an explicit signal,
# not a default. 0.5 keeps it strictly on the "more likely wrong than right" side
# of the scale — a model that merely felt "pretty good" (0.7) stays silent.
_LOW_CONFIDENCE_THRESHOLD = 0.5

# Structural column errors are not ordinary review hints: dismissing their
# finding must never make an unreviewed value visible in charts, risks,
# summaries, chat or exports again. The row stays disabled and quarantined
# until the staged review API explicitly confirms/corrects it.
_DISABLED_QUARANTINE_REASONS = STRUCTURAL_REVIEW_REASONS

# These findings concern the measurement or its series/layout identity. Even
# when an individual rule does not spell out a quarantine key, accepting or
# dismissing one must not silently make an unreviewed value active.
_QUARANTINE_CATEGORIES = frozenset({"column_swap", "column_layout"})


def _fmt_reading(entry) -> str:
    """The value exactly as the reader produced it, for a finding description.

    A low-confidence finding is only actionable if the user can see WHAT was
    read and compare it against the source page — naming the marker and the
    confidence but hiding the number makes the page image useless (there is
    nothing to check the scan against). Prefers ``value_raw`` (the verbatim
    printed string, e.g. '13,18' — kept whenever the model returned a string)
    so the description shows the SAME text the scan shows; falls back to the
    parsed number, then to a dash for a qualitative/empty cell.
    """
    raw = (getattr(entry, "value_raw", "") or "").strip()
    if raw:
        return raw
    v = getattr(entry, "value", None)
    if v is None:
        return "—"
    return str(int(v)) if float(v).is_integer() else str(v)


def _parse_result_date(text: str | None) -> datetime | None:
    """Parse a result column's header into a date, when it is one.

    Only numeric/ISO shapes are accepted — a header like "lying"/"standing" or
    "Vor Behandlung" is a series label, not a date, and stays in
    ``DataPoint.column_label`` instead.
    """
    if not text:
        return None
    s = text.strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _page_layout(page) -> dict:
    """Normalise the layout the LLM declared for one page.

    Returns ``{"declared": bool, "result_cols": {index: (result_date, label)},
    "ref_indexes": [int], "has_ref": bool, "index_repairs": [...],
    "duplicate_result_indexes": [...]}``. ``declared`` is False when the model
    returned no layout at all — every check below then degrades to the old flat
    behaviour instead of failing, so a weaker model still produces data.

    Result columns are keyed by a unique index. If the model repeats an index
    (or omits one and collides with an earlier declaration), the later column is
    assigned the first free positional index instead of overwriting the earlier
    series. The repair is recorded and _column_findings quarantines the page's
    entries: positional recovery preserves both values, but the ambiguous
    declaration still requires human review.
    """
    cols = list(getattr(page, "columns", None) or [])
    if not cols:
        return {"declared": False, "result_cols": {}, "ref_indexes": [],
                "has_ref": False, "index_repairs": [],
                "duplicate_result_indexes": []}

    # Include name/reference indices in the occupied set: a repaired result
    # column must not be assigned the same index as another declared column.
    declared_indices = [col.index if isinstance(col.index, int) else pos
                        for pos, col in enumerate(cols)]
    occupied = set(declared_indices)
    result_cols: dict[int, tuple[datetime | None, str | None]] = {}
    ref_indexes: list[int] = []
    index_repairs: list[dict] = []
    duplicate_result_indexes: set[int] = set()
    for pos, col in enumerate(cols):
        idx = declared_indices[pos]
        header = (col.header or "").strip() or None
        if col.role == "result":
            if idx in result_cols:
                duplicate_result_indexes.add(idx)
                candidate = pos
                if candidate in occupied:
                    candidate = 0
                    while candidate in occupied:
                        candidate += 1
                index_repairs.append({
                    "position": pos,
                    "declared_index": idx,
                    "assigned_index": candidate,
                })
                idx = candidate
                occupied.add(idx)
            rdate = _parse_result_date(col.result_date) or _parse_result_date(header)
            result_cols[idx] = (rdate, header)
        elif col.role == "reference":
            ref_indexes.append(idx)
    return {
        "declared": True,
        "result_cols": result_cols,
        "ref_indexes": ref_indexes,
        "has_ref": bool(ref_indexes),
        "index_repairs": index_repairs,
        "duplicate_result_indexes": sorted(duplicate_result_indexes),
    }


def _entry_series(layout: dict, column_index: int | None) -> tuple[datetime | None, str | None]:
    """The (result_date, column_label) a page's layout assigns to an entry.

    Single-result-column pages get the series identity even when the entry does
    not echo ``column_index`` — there is only one candidate, so it is
    unambiguous. With several result columns an entry without ``column_index``
    cannot be placed and stays unlabelled (the layout check flags it instead).
    """
    result_cols = layout.get("result_cols") or {}
    if not result_cols:
        return None, None
    if column_index is not None and column_index in result_cols:
        return result_cols[column_index]
    if len(result_cols) == 1:
        return next(iter(result_cols.values()))
    return None, None


def _column_findings(
    page, layout: dict, entries: list, canonicals: list[str | None],
    units: list[str | None], ref_pairs: list[tuple[float | None, float | None]],
    from_pdf_ref: list[bool], registry: dict, lang: str,
    reference_issues: list[str | None] | None = None,
) -> list[dict]:
    """Deterministic column-confusion checks for ONE page.

    Returns finding dicts (category/description/action/params + the 0-based
    positions of the affected entries on this page). Deliberately narrow: every
    rule fires on a shape that cannot occur in a correctly read table, because a
    false positive costs the user a review click on every report.
    """
    findings: list[dict] = []
    n_result = len(layout.get("result_cols") or {})

    # (D) Duplicate result-column declarations. _page_layout preserves every
    # declaration by assigning a free positional index, but the LLM's original
    # mapping was ambiguous. Quarantine every named entry on the page rather
    # than silently trusting the repair; the distinct series identities keep a
    # later review from collapsing the values again.
    if layout.get("index_repairs"):
        positions = [pos for pos, entry in enumerate(entries)
                     if (entry.name or "").strip()]
        first_name = next(((entry.name or "").strip() for entry in entries
                           if (entry.name or "").strip()), "—")
        findings.append({
            "category": "column_layout",
            "entry_positions": positions,
            "quarantine": "duplicate_result_column",
            "description": t("dq_duplicate_result_columns", lang=lang,
                             name=first_name,
                             indexes=", ".join(str(i) for i in layout["duplicate_result_indexes"])),
            "action": "acknowledge", "params": {},
        })

    # (6) A table has at most one reference column. Two of them means the model
    # mislabelled a result column as the reference — every range on the page is
    # then suspect.
    if len(layout.get("ref_indexes") or []) > 1:
        # This is page-wide evidence: every range on the page is suspect, so
        # attach it to every named row rather than leaving a report-level hint
        # that no measurement is quarantined by.
        positions = [pos for pos, entry in enumerate(entries)
                     if (entry.name or "").strip()]
        findings.append({
            "category": "column_layout",
            "entry_positions": positions,
            "quarantine": "multiple_reference_columns",
            "description": t("dq_multiple_reference_columns", lang=lang,
                             indexes=", ".join(str(i) for i in layout["ref_indexes"])),
            "action": "acknowledge", "params": {},
        })

    for pos, entry in enumerate(entries):
        name = (entry.name or "").strip()
        if not name:
            continue
        canonical = canonicals[pos]
        ref_text = (entry.reference_raw or entry.reference_range or "").strip()
        low, high = ref_pairs[pos]

        # A comparison prefix is not an exact measurement.  Keep the raw text
        # for review but never let the numeric part be classified as normal.
        operator = (value_comparison_operator(entry.value, entry.value_raw)
                    or entry.value_operator)
        if operator:
            findings.append({
                "category": "value",
                "entry_positions": [pos],
                "quarantine": "comparison_value",
                "description": t("dq_comparison_value", lang=lang,
                                 name=name, raw=entry.value_raw or str(entry.value),
                                 operator=operator),
                "action": "acknowledge", "params": {},
            })
            continue

        issue = reference_issues[pos] if reference_issues and pos < len(reference_issues) else None
        # These two shapes already have a precise, deterministic swap finding
        # below.  Do not replace that actionable correction with a generic
        # "unparseable reference" hint.
        dedicated_swap_shape = looks_like_range(entry.value_raw or "") or (
            layout.get("has_ref") and bare_number(ref_text, units[pos]) is not None)
        invalid_reference = bool(getattr(entry, "reference_invalid", False)) \
            or reference_bounds_error(entry.reference_low, entry.reference_high) \
            or (looks_like_range(ref_text)
                and parse_range_parts(ref_text, entry.reference_unit or units[pos]) is None)
        if issue and (not dedicated_swap_shape
                      or (issue == "reference_unparseable" and invalid_reference)):
            findings.append({
                "category": "reference" if issue != "missing_unit" else "unit",
                "entry_positions": [pos],
                "quarantine": issue,
                "description": t(f"dq_{issue}", lang=lang, name=name,
                                 raw=ref_text or (entry.value_raw or "—")),
                "action": "acknowledge", "params": {},
            })
            continue

        # (1) The value field holds a range ("4.2-6.1"): _parse_value coerced it
        # to None and kept the text in value_raw. A result cell is never a range,
        # so the row was read one column off. The fix is fully determined: the
        # range text becomes the reference range, and if the reference field
        # holds a bare number that number is the measurement that was displaced.
        if entry.value is None and looks_like_range(entry.value_raw or ""):
            new_low, new_high = _parse_reference_range(entry.value_raw, entry.unit)
            new_value = bare_number(ref_text, units[pos])
            if new_low is not None or new_high is not None:
                findings.append({
                    "category": "column_swap",
                    "entry_positions": [pos],
                    "quarantine": "column_swap",
                    "description": t("dq_swap_value_is_range", lang=lang,
                                     name=name, raw=entry.value_raw),
                    "action": "swap_value_ref_range",
                    "params": {"value": new_value, "low": new_low, "high": new_high,
                               "unit": units[pos]},
                })
                continue
            # A reversed range is not a usable swap proposal. Fall through to
            # the malformed-value quarantine rather than silently dropping the
            # range or applying a correction with no bounds.

        # (M) Malformed value. The cell held something with digits in it that
        # parsed to NOTHING ("13.18.5", "7,,5", "13,18 mg/l" glued together) and
        # is not range-shaped (check (1) took those). Storing value=None silently
        # loses the measurement — the cell visibly contained a number, so either
        # the reading failed or the cell is not a number at all; only the user
        # can tell. A purely alphabetic reading ("negativ", "unauffällig",
        # "n.a.") has no digits and is a legitimate QUALITATIVE result — value
        # None is correct for it and no finding fires. A semi-quantitative grade
        # ("2+", "3+") is qualitative too — the digits are a scale step, not a
        # measurement, so it stays silent.
        if entry.value is None:
            raw_val = (entry.value_raw or "").strip()
            if raw_val and any(c.isdigit() for c in raw_val) \
                    and not is_scale_reading(raw_val):
                findings.append({
                    "category": "value",
                    "entry_positions": [pos],
                    "quarantine": "malformed_value",
                    "description": t("dq_malformed_value", lang=lang,
                                     name=name, raw=raw_val),
                    "action": "acknowledge", "params": {},
                })
                continue

        # (2) The reference field holds a single bare number. Reference cells are
        # ranges, one-sided bounds or qualitative words — a lone number there is
        # almost always a measurement read from the wrong column (typically the
        # second result column of a multi-column report).
        stray = bare_number(ref_text, units[pos])
        if stray is not None and layout.get("has_ref"):
            d_low, d_high, _du = get_default_ref_range(canonical, units[pos], registry=registry)
            fix = ({"action": "set_ref_range",
                    "params": {"low": d_low, "high": d_high, "unit": units[pos]}}
                   if (d_low is not None or d_high is not None)
                   else {"action": "clear_ref_range", "params": {}})
            findings.append({
                "category": "column_swap",
                "entry_positions": [pos],
                "quarantine": "column_swap",
                "description": t("dq_swap_ref_holds_result", lang=lang,
                                 name=name, ref=ref_text),
                **fix,
            })

        # (3) ref_low == ref_high: one cell was copied into both bounds. A real
        # reference range is never a single point.
        if low is not None and high is not None and low == high and from_pdf_ref[pos]:
            d_low, d_high, _du = get_default_ref_range(canonical, units[pos], registry=registry)
            if (d_low is not None or d_high is not None) and (d_low, d_high) != (low, high):
                fix = {"action": "set_ref_range",
                       "params": {"low": d_low, "high": d_high, "unit": units[pos]}}
            else:
                fix = {"action": "clear_ref_range", "params": {}}
            findings.append({
                "category": "column_swap",
                "entry_positions": [pos],
                "quarantine": "column_swap",
                "description": t("dq_degenerate_ref_range", lang=lang, name=name, value=low),
                **fix,
            })

        # (4) The entry names a column that is not a declared result column —
        # e.g. it points at the reference column, so the stored "measurement" is
        # a reference value.
        if layout.get("declared") and n_result and entry.column_index is not None \
                and entry.column_index not in (layout.get("result_cols") or {}):
            findings.append({
                "category": "column_swap",
                "entry_positions": [pos],
                "quarantine": "invalid_column_index",
                "description": t("dq_column_index_invalid", lang=lang,
                                 name=name, column_index=entry.column_index,
                                 valid=", ".join(str(i) for i in sorted(layout["result_cols"])) or "—"),
                "action": "disable_value", "params": {},
            })

        # (U) Unit category error. The unit is a recognised lab unit for SOME
        # marker but incompatible with THIS one — ALT/AST printed in 'mg/dl'
        # (an enzyme is measured in U/l), Glukose/Harnsäure in 'U/l' (a
        # concentration, not an enzyme). ``canonicalize_unit`` already reconciled
        # mere notation drift ('Tsd/µl' vs '10³/µl'), so anything still failing
        # here is a genuine mix-up worth a review click. Ambiguous fragments
        # ('/l', '/ml') and unknown strings return True and stay silent, so this
        # never fires on a marker the registry simply doesn't cover. The fix
        # proposes the marker's own first registry unit; applying it relabels
        # (and converts only when the stored value is implausible under the old
        # unit — see _apply_measurement_fix).
        marker_unit = units[pos]
        if marker_unit and canonical and not unit_known_for_marker(canonical, marker_unit, registry):
            reg_units = list((registry.get(canonical) or {}).get("units") or [])
            if reg_units:
                findings.append({
                    "category": "unit",
                    "entry_positions": [pos],
                    "quarantine": "unit_mismatch",
                    "description": t("dq_unit_mismatch", lang=lang,
                                     name=name, unit=marker_unit,
                                     expected=", ".join(reg_units)),
                    "action": "set_unit", "params": {"unit": reg_units[0]},
                })

        # (C) Low extraction confidence. The model flagged THIS cell as a guess
        # (blurry, overlapping columns, an unclear digit). Nothing is determinable
        # from the stored data — the point is to surface exactly the cells the
        # reader itself was unsure about, so the user eyeballs the source page.
        # Only fires when the model actually emitted a confidence below the
        # threshold; a clean read (no confidence field) stays silent.
        # The description MUST quote the reading that is in doubt: without the
        # number there is nothing to compare the source page against, and the
        # user is left staring at a scan with no idea which cell the pipeline
        # is even asking about.
        if entry.confidence is not None and entry.confidence < _LOW_CONFIDENCE_THRESHOLD:
            findings.append({
                "category": "value",
                "entry_positions": [pos],
                "quarantine": "low_confidence",
                "description": t("dq_low_confidence", lang=lang,
                                 name=name, confidence=int(round(entry.confidence * 100)),
                                 reading=_fmt_reading(entry),
                                 ref=ref_text or "—"),
                "action": "acknowledge", "params": {},
            })

    # (5) With several result columns, every row should contribute one entry per
    # column. A name appearing fewer times than that means a result column was
    # dropped for that row — the series then looks complete but is not.
    if n_result >= 2:
        by_name: dict[str, list[int]] = {}
        for pos, entry in enumerate(entries):
            nm = _row_name(entry)
            if nm:
                by_name.setdefault(nm, []).append(pos)
        for nm, positions in by_name.items():
            if 0 < len(positions) < n_result:
                findings.append({
                    "category": "column_layout",
                    "entry_positions": positions,
                    "quarantine": "missing_result_column",
                    "description": t("dq_missing_result_column", lang=lang,
                                     name=entries[positions[0]].name,
                                     found=len(positions), expected=n_result),
                    "action": "acknowledge", "params": {},
                })

    # (8) Duplicate (name, result column) assignment. Two entries of the SAME
    # marker claiming the SAME result column cannot both be right — and both
    # would be stored with one series identity, so the All-Values matrix (and
    # every (marker, series) consumer) silently keeps only the last one. This
    # is the exact collapse the series feature exists to prevent, so the rows
    # are quarantined (needs_review) until the user says which one belongs
    # where — a machine cannot pick.
    if layout.get("declared"):
        by_name_col: dict[tuple[str, int], list[int]] = {}
        for pos, entry in enumerate(entries):
            nm = _row_name(entry)
            ci = entry.column_index
            if not nm or ci is None or ci not in (layout.get("result_cols") or {}):
                continue  # invalid indices are check (4)'s job
            by_name_col.setdefault((nm, ci), []).append(pos)
        for (nm, ci), positions in by_name_col.items():
            if len(positions) > 1:
                findings.append({
                    "category": "column_layout",
                    "entry_positions": positions,
                    "quarantine": "duplicate_series",
                    "description": t("dq_duplicate_column_assignment", lang=lang,
                                     name=entries[positions[0]].name, column_index=ci,
                                     count=len(positions)),
                    "action": "acknowledge", "params": {},
                })

    # (9) Several result columns but an entry without column_index: the entry
    # cannot be placed into a series (_entry_series leaves it unlabelled), so
    # it collides with its siblings exactly like check (8). Require the tag
    # whenever more than one result column is declared. Positions already
    # flagged above (e.g. by check (5)) are skipped to avoid double findings.
    if layout.get("declared") and n_result >= 2:
        flagged9 = {p for f in findings for p in f["entry_positions"]}
        for pos, entry in enumerate(entries):
            if pos in flagged9 or not (entry.name or "").strip():
                continue
            if entry.column_index is None:
                findings.append({
                    "category": "column_layout",
                    "entry_positions": [pos],
                    "quarantine": "missing_column_index",
                    "description": t("dq_missing_column_index", lang=lang,
                                     name=entry.name,
                                     valid=", ".join(str(i) for i in sorted(layout["result_cols"])) or "—"),
                    "action": "acknowledge", "params": {},
                })

    # (10) No declared layout at all, but one marker appears several times:
    # without a layout none of the entries can be assigned to a series, so the
    # duplicates collapse onto each other. A weaker model still degrades to
    # flat extraction (a single entry per marker stays clean — that is the
    # ordinary case), but a COLLISION without layout is unverifiable and must
    # not silently lose a measurement.
    if not layout.get("declared"):
        by_name10: dict[str, list[int]] = {}
        for pos, entry in enumerate(entries):
            nm = _row_name(entry)
            if nm:
                by_name10.setdefault(nm, []).append(pos)
        for nm, positions in by_name10.items():
            if len(positions) > 1:
                findings.append({
                    "category": "column_layout",
                    "entry_positions": positions,
                    "quarantine": "undeclared_layout",
                    "description": t("dq_undeclared_layout", lang=lang,
                                     name=entries[positions[0]].name,
                                     count=len(positions)),
                    "action": "acknowledge", "params": {},
                })


    # (7) Systematic value == reference bound. The signature failure of a
    # low-resolution render: the model reads the REFERENCE cell's first number as
    # the measurement, so ``value`` equals the lower bound of its own stored range
    # (or the upper bound, when it grabbed the second number). A single value
    # sitting exactly on a limit is normal — a whole page where a third of the
    # rows do is a column misread. This is the shape checks (1)-(4) cannot see:
    # the value is a bare number, the ref is a valid range, the column_index is
    # correct — only the AGGREGATE is wrong. It is also the only detector for
    # this failure that works without the LLM verify pass, so it fires on ingest.
    # Positions already flagged above are excluded to avoid duplicate findings.
    flagged = {p for f in findings for p in f["entry_positions"]}
    bound_hits: list[int] = []
    ref_rows = 0
    for pos, entry in enumerate(entries):
        if pos in flagged or not (entry.name or "").strip():
            continue
        low, high = ref_pairs[pos]
        if entry.value is None or not from_pdf_ref[pos]:
            continue  # a default ref range matching the value is not a misread
        ref_rows += 1
        if (low is not None and abs(entry.value - low) <= 1e-9) or \
                (high is not None and abs(entry.value - high) <= 1e-9):
            bound_hits.append(pos)
    if len(bound_hits) >= _MIN_BOUND_MATCHES and ref_rows and \
            len(bound_hits) / ref_rows >= _MIN_BOUND_FRACTION:
        sample = ", ".join((entries[p].name or "").strip() for p in bound_hits[:5])
        findings.append({
            "category": "column_swap",
            "entry_positions": bound_hits,
            "quarantine": "column_swap",
            "description": t("dq_value_matches_ref_bound", lang=lang,
                             count=len(bound_hits), total=ref_rows, names=sample),
            "action": "acknowledge", "params": {},
        })

    return findings





_NORMALIZE_CHUNK = 40  # deduplicated name entries per normalization LLM call


def _unresolved_canonical_names(dps, registry: dict) -> list[str]:
    """Canonical names among ``dps`` the registry does not know.

    Mirrors the Mapping tab's ``_unregistered_markers`` tiers: a name counts
    as registered when ``resolve_canonical`` matches it (exact canonical or
    alias) OR its base name (unit suffix in parens stripped) matches a
    canonical's base. Unregistered markers have no default ref range and are
    invisible to risk detection, so the job result must name them.
    """
    bases = {_canonical_base(c).lower() for c in registry}
    return sorted({
        dp.canonical_name for dp in dps
        if dp.canonical_name
        and not resolve_canonical(dp.canonical_name, registry=registry)
        and _canonical_base(dp.canonical_name).lower() not in bases
    })


def _extract_report_pages(llm, b64_pages: list[str], batch_size: int) -> list:
    """Extract every page of ONE report.

    ``batch_size`` <= 0 → ONE LLM call carrying all pages of the report
    ("one report = one call"). Measured on the local endpoint: 4 pages in a
    single request ≈ 60 s, the same 4 pages as 4 separate calls ≈ 200 s —
    batching is both cheaper and faster, so it is the default.
    ``batch_size`` >= 1 → that many pages per call, for models that choke on
    many images at once. A one-page report always uses the single-page call.

    A batch whose response cannot be mapped back to the page images
    (``LLMBatchOrderError``: no page_index, or a short/duplicate/mismatched
    set) is retried page-by-page instead of failing the report: a single-page
    call needs no index, so the page data is still recoverable — only the
    batching is. Every other error propagates unchanged.
    """
    if len(b64_pages) == 1:
        return [extract_page(llm, b64_pages[0])]
    if batch_size <= 0 or batch_size >= len(b64_pages):
        try:
            return extract_pages_batch(llm, b64_pages)
        except LLMBatchOrderError:
            return [extract_page(llm, b64) for b64 in b64_pages]
    results: list = []
    for i in range(0, len(b64_pages), batch_size):
        chunk = b64_pages[i:i + batch_size]
        try:
            results.extend(extract_pages_batch(llm, chunk))
        except LLMBatchOrderError:
            results.extend(extract_page(llm, b64) for b64 in chunk)
    return results


def _apply_global_normalization(
    session: SASession, llm, entries: list[dict], report_ids: list[int],
    registry: dict, canonical_names: list[str], progress_callback=None,
    lang: str | None = None, staged: bool = False,
) -> tuple[int, list[str], list[str]]:
    """Map extracted names to canonical names in bounded GLOBAL LLM calls.

    Runs AFTER every report has been extracted and committed, so no single
    request ever carries the whole batch: the deduplicated (name, unit) entries
    of all newly processed reports are split into chunks of
    ``_NORMALIZE_CHUNK`` and each chunk gets its own call (the old code sent
    every entry of every report in one request, which grows unbounded with the
    number of PDFs and times out). Data points whose canonical name changes get
    a reference range that came from the registry default re-derived, and their
    abnormality flag recomputed.

    Returns ``(changed, errors, unresolved)``:
      * ``changed``  — number of data points renamed by the mapping pass.
      * ``errors``   — one line per FAILED normalization chunk. A failed chunk
        keeps that chunk's deterministic resolution (strictly better than
        losing the whole run), but the caller must surface it: silently
        swallowing it let a dead LLM masquerade as a clean run while every
        name stayed unresolved.
      * ``unresolved`` — canonical names still unknown to the registry after
        the pass (no default ref range, invisible to risk detection). Not an
        error — an informational note for the job result; the Mapping tab is
        the recovery path.

    A rename can newly expose a unit category error: the phase-1 guard ran
    against the OLD name — often an unregistered verbatim name, where it stays
    silent by design — so after the pass the unit guard is re-run on every
    renamed row and a matching ``set_unit`` finding is recorded (the same
    shape the extractor's check (U) produces).
    """
    if lang is None:
        lang = _get_lang()
    if not entries or not report_ids:
        return 0, [], []
    mappings: list[dict] = []
    norm_errors: list[str] = []
    n_chunks = (len(entries) + _NORMALIZE_CHUNK - 1) // _NORMALIZE_CHUNK
    for ci in range(0, len(entries), _NORMALIZE_CHUNK):
        if is_job_aborted():
            break
        chunk_no = ci // _NORMALIZE_CHUNK + 1
        if progress_callback:
            progress_callback(
                f"Normalizing biomarker names ({chunk_no}/{n_chunks})",
                0.85 + 0.15 * chunk_no / n_chunks,
            )
        try:
            norm = normalize_names(
                llm, entries[ci:ci + _NORMALIZE_CHUNK], canonical_names, registry=registry
            )
            mappings.extend(norm.mappings)
        except Exception as exc:
            # A failed chunk keeps that chunk's deterministic resolution —
            # strictly better than losing the whole run. But it is NOT a
            # success: record it so the job reports partial, not green.
            norm_errors.append(f"chunk {chunk_no}/{n_chunks}: {exc}")

    if staged:
        dps = session.query(ExtractionEntry).filter(
            ExtractionEntry.report_id.in_(report_ids)).all()
    else:
        dps = session.query(DataPoint).filter(DataPoint.report_id.in_(report_ids)).all()
    # Names still unknown to the registry after the whole pass — the LLM
    # mapping (if any) did not resolve them either. Informational: these rows
    # have no default ref range and are invisible to risk detection until the
    # user registers or renames them (Mapping tab). Computed even when the
    # mapping produced nothing — a dead LLM is exactly when names stay stuck.
    unresolved = _unresolved_canonical_names(dps, registry)
    if not mappings:
        return 0, norm_errors, unresolved
    # Report → patient map for any finding this pass records.
    patient_by_report = {
        r.id: r.patient_id
        for r in session.query(Report).filter(Report.id.in_(report_ids)).all()
    }
    sex_by_report = dict(
        session.query(Report.id, Patient.sex)
        .join(Patient, Report.patient_id == Patient.id)
        .filter(Report.id.in_(report_ids)).all())
    # Rows a pending finding already targets with set_unit — no duplicates.
    already_flagged: set[int] = set()
    for f in (
        session.query(DataQualityFinding)
        .filter(DataQualityFinding.report_id.in_(report_ids),
                DataQualityFinding.status == "pending",
                DataQualityFinding.action == "set_unit")
        .all()
    ):
        if staged:
            if f.extraction_entry_id is not None:
                already_flagged.add(f.extraction_entry_id)
            continue
        try:
            already_flagged.update(json.loads(f.data_point_ids) if f.data_point_ids else [])
        except (json.JSONDecodeError, TypeError):
            pass
    # A measurement and its review entry describe the same reading, so a new
    # name has to reach both.
    partners: dict[int, list] = {}
    if staged:
        activated = {dp.activated_data_point_id: dp.id for dp in dps
                     if dp.activated_data_point_id is not None}
        for row in session.query(DataPoint).filter(DataPoint.id.in_(activated)):
            partners.setdefault(activated[row.id], []).append(row)
    else:
        for row in session.query(ExtractionEntry).filter(
                ExtractionEntry.report_id.in_(report_ids),
                ExtractionEntry.activated_data_point_id.isnot(None)):
            partners.setdefault(row.activated_data_point_id, []).append(row)
    unit_findings: list[DataQualityFinding] = []
    changed = 0
    for dp in dps:
        if not dp.original_name:
            continue
        new_canon = _normalize_name(dp.original_name, dp.unit, mappings, canonical_names, registry=registry)
        # A canonical name that embeds its unit ('HbA1c (%)' vs 'HbA1c (mmol/mol)')
        # is a VARIANT of one marker. The LLM mapping can pick the wrong variant for
        # a bare 'HbA1c' — the live DB stored rows named 'HbA1c (mmol/mol)' whose
        # value/unit/reference range were all in '%'. Re-derive the variant from the
        # unit the row actually carries BEFORE the equality check below, so a mapping
        # that would only move the row to the wrong sibling collapses to a no-op (the
        # Phase 1 name already matches), and BEFORE the ref-range re-derivation, which
        # must use the corrected name. Renames only — value/unit/range never converted.
        new_canon = resolve_unit_qualified_variant(new_canon, dp.unit, registry=registry)
        if new_canon == dp.canonical_name:
            continue
        if not marker_fits_specimen(
                new_canon, specimen_of(dp.canonical_name) or specimen_of(dp.original_name),
                registry):
            continue
        old_canon = dp.canonical_name
        partner_rows = partners.get(dp.id, [])
        for row in (dp, *partner_rows):
            row.canonical_name = new_canon
        # Only a range that was filled from the registry default (not read off
        # the PDF) follows the new canonical name; a PDF-provided range stays,
        # and so does whatever a reprocess carried over from the user's review.
        reviewed = any(
            getattr(row, "is_corrected", False)
            or getattr(row, "review_status", None) in ("confirmed", "corrected")
            for row in (dp, *partner_rows))
        d_low, d_high, _du = get_default_ref_range(old_canon, dp.unit, registry=registry)
        if not reviewed and (dp.ref_low, dp.ref_high) == (d_low, d_high):
            n_low, n_high, _nu = get_default_ref_range(
                new_canon, dp.unit, registry=registry,
                sex=sex_by_report.get(dp.report_id))
            for row in (dp, *partner_rows):
                row.ref_low, row.ref_high = n_low, n_high
        for row in (dp, *partner_rows):
            if isinstance(row, DataPoint):
                recompute_abnormal(row)
        changed += 1
        # Re-run the unit category guard against the NEW name. Phase 1 ran it
        # against the old name — for an unregistered verbatim name it stays
        # silent by design (no registry units to contradict), so a row the LLM
        # has just mapped onto a real marker can carry a unit that is a
        # category error for that marker and never got flagged. Same shape as
        # the extractor's check (U); never applied silently.
        if (dp.unit and dp.id not in already_flagged
                and not reviewed and not unit_known_for_marker(new_canon, dp.unit, registry)):
            reg_units = list((registry.get(new_canon) or {}).get("units") or [])
            if reg_units:
                unit_findings.append(DataQualityFinding(
                    patient_id=patient_by_report.get(dp.report_id),
                    category="unit",
                    target_type="extraction_entry" if staged else "data_point",
                    biomarker=new_canon, report_id=dp.report_id,
                    data_point_ids=None if staged else json.dumps([dp.id]),
                    extraction_entry_id=dp.id if staged else None,
                    description=t("dq_unit_mismatch", lang=lang,
                                  name=new_canon, unit=dp.unit,
                                  expected=", ".join(reg_units)),
                    action="set_unit",
                    params_json=json.dumps({"unit": reg_units[0]}),
                    source="extraction", status="pending",
                ))
                already_flagged.add(dp.id)
    # Recompute after the rename loop (it mutates dp.canonical_name in place),
    # so a name the LLM DID resolve no longer shows as unresolved.
    unresolved = _unresolved_canonical_names(dps, registry)
    if changed or unit_findings:
        session.add_all(unit_findings)
        session.commit()
    return changed, norm_errors, unresolved


def _date_from_filename(stem: str) -> str | None:
    """Fallback report date from a file name; None unless it clearly has one.

    Any other digits (a lab number, a case id) must not become a date: the
    report would be sorted into the wrong year of the patient's history.
    """
    full = re.search(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", stem)
    if full:
        try:
            date = datetime(*map(int, full.groups()))
        except ValueError:
            return None
        return date.strftime("%Y-%m-%d") if 1900 <= date.year <= datetime.utcnow().year + 1 else None
    year = re.match(r"(\d{4})(?!\d)", stem)
    if year and 1900 <= int(year.group(1)) <= datetime.utcnow().year + 1:
        return f"{year.group(1)}-01-01"
    return None


def process_new_pdfs(session: SASession, progress_callback=None, dpi: int | None = None, batch_size: int | None = None, force: bool = False, only_files: set[str] | None = None, lang: str | None = None, patient_id: int | None = None, notes_out: list[str] | None = None, staged: bool = False, allowed_file_hashes: set[str] | None = None, replacement=None) -> tuple[list[str], list[str]]:
    """Process the PDFs waiting for extraction.

    Two phases, so no single LLM request grows with the number of PDFs:
      Phase 1 — extraction: ONE LLM call per report (all of its pages in one
        request; ``batch_size`` > 0 splits big reports into page batches).
        Canonical names are resolved deterministically from the registry and
        each report is committed immediately, so an abort or restart keeps
        everything processed so far.
      Phase 2 — normalization: a global pass over the deduplicated names of all
        newly processed reports, split into bounded LLM calls, updating the
        stored data points. Risk assessment and the health summary run
        afterwards as their own calls (llm_jobs._job_process_pdfs).

    Args:
        session: DB session (commits per PDF; rolls back on failure).
        progress_callback: optional callable(msg, pct) for UI/job progress.
        dpi: PDF render DPI; falls back to the app setting (session state).
        batch_size: pages per extraction call; 0 = all pages of a report in one
            call. Falls back to the app setting.
        force: re-extract even when the file hash already exists in the DB;
            used by the "reprocess" job. ``replacement`` must then remove the
            stored report (``file_hash`` is unique).
        replacement: optional object that swaps a stored report for the new
            one: ``prepare(session, file_hash)`` runs after the PDF was read
            and before the first write, ``finalize(session, report)`` right
            before the commit. Both belong to the transaction of the new rows.
        only_files: restrict processing to this set of PDF filenames. A filename
            is a storage locator, NOT proof of ownership. For a patient-scoped
            run, each selected file must additionally have an owned pending
            upload, an owned report with the same hash (non-force), or an
            explicit hash in ``allowed_file_hashes``. The reprocess job passes
            both the snapshotted filenames and their hashes; without the
            filename restriction, ``force=True`` would also touch unrelated
            files and fail on the ``file_hash`` unique constraint.
        allowed_file_hashes: explicit SHA-256 allowlist for a patient-scoped
            reprocess. The file's
            current hash must match the snapshotted hash. This is deliberately
            separate from ``only_files`` so a caller cannot turn an arbitrary
            filename list into an ownership bypass.
        lang: language for the column-confusion findings this run creates.
            Background workers MUST pass it (from their config snapshot) —
            they run outside the Streamlit script context, where reading
            session state is not safe.
        staged: when True, write ExtractionEntry review records instead of
            active DataPoint rows. Deterministic findings link to those entries;
            activation happens only through the patient-scoped review API.
        patient_id: the patient whose uploads this run processes. This is the
            normal path and it changes two things structurally:
              * **Which files are read** — the patient's rows in
                ``pending_uploads``, never the whole ``reports_input/`` folder.
                Scanning the folder meant one patient's "Alle PDFs verarbeiten"
                would pick up another patient's freshly uploaded PDF.
              * **Who owns the report** — the report is created for this
                patient, and the name the LLM reads off the PDF is ignored.
                Deriving the owner from the PDF text was the single biggest
                cross-patient leak in the app: a misread name handed one
                patient's measurements to another patient (or invented a
                duplicate patient).
            ``None`` keeps the legacy folder-scan + name-derived assignment for
            explicit admin/test paths. Reprocessing uses ``patient_id`` with
            ``only_files`` and ``allowed_file_hashes`` instead.

    Returns:
        (processed, errors) — processed is a list of filenames, errors a list
        of "filename: message" strings. Per-PDF failures never abort the rest.
        A failed normalization chunk appears here too — the run is partial,
        not clean. ``notes_out``: optional list the caller passes to receive
        informational notes (e.g. markers still unregistered after
        normalization) that belong in the job result text, not in ``errors``.

    A patient-scoped request must resolve its patient before any files are
    selected. A deleted patient must never turn into the legacy folder scan or
    PDF-name attribution path.
    """
    processed = []
    errors = []
    forced_patient = None
    if patient_id is not None:
        forced_patient = session.get(Patient, patient_id)
        if forced_patient is None:
            return processed, [f"Patient {patient_id} does not exist; extraction refused"]

    if allowed_file_hashes is not None and (
            patient_id is None or only_files is None or not force):
        return processed, [
            "allowed_file_hashes requires patient_id, only_files, and force=True; "
            "extraction refused"
        ]

    llm = _build_client()
    # Active registry from the DB (honors accepted LLM proposals); falls back
    # to the config baseline for names not yet seeded.
    registry = get_registry(session)
    canonical_names = sorted(registry.keys())
    if lang is None:
        lang = _get_lang()
    # Resolve render settings once: explicit params (background jobs pass a
    # snapshot captured at submit time) win over the live app settings.
    if dpi is None:
        dpi = st.session_state.get("pdf_dpi", 100)
    if batch_size is None:
        batch_size = int(st.session_state.get("pdf_batch_size", 0))
    batch_size = max(0, batch_size)

    pdf_dir = Path(REPORTS_DIR)
    # Which PDFs this run may touch. A patient-scoped run reads exactly that
    # patient's pending uploads — never the shared folder — so processing can
    # neither see nor steal another patient's upload (see the docstring).
    if only_files is not None:
        # Not glob("*.pdf"): a stored name may end in ".PDF".
        pdf_files = [pdf_dir / fn for fn in only_files if (pdf_dir / fn).is_file()]
    elif forced_patient is not None:
        pending = [
            p.filename for p in list_pending_uploads(session, patient_id)
        ]
        pdf_files = [pdf_dir / fn for fn in pending if (pdf_dir / fn).exists()]
    else:
        pdf_files = sorted(p for p in pdf_dir.glob("*.pdf") if not p.name.startswith("_"))
    pdf_files = sorted(pdf_files, key=lambda p: p.name)

    # A filename allowlist alone is not an ownership check, so the reprocess
    # job carries the snapshot's hashes explicitly. For ordinary scoped
    # processing, accept only the selected patient's pending upload (or an
    # owned report with the same hash for a non-force duplicate check).
    file_hashes: dict[str, str] = {}
    if forced_patient is not None and only_files is not None:
        allowed_hashes = (
            set(allowed_file_hashes) if allowed_file_hashes is not None else None
        )
        authorized_files = []
        for pdf_path in pdf_files:
            try:
                fhash = file_hash(pdf_path)
            except OSError as exc:
                errors.append(f"{pdf_path.name}: {exc}")
                continue
            file_hashes[pdf_path.name] = fhash
            if allowed_hashes is not None:
                if fhash not in allowed_hashes:
                    errors.append(
                        f"{pdf_path.name}: file hash is outside the explicit "
                        "reprocess scope; extraction refused"
                    )
                    continue
                authorized_files.append(pdf_path)
                continue
            if force:
                errors.append(
                    f"{pdf_path.name}: forced patient-scoped reprocessing "
                    "requires an explicit hash scope; extraction refused"
                )
                continue
            own_pending = session.query(PendingUpload).filter_by(
                filename=pdf_path.name, patient_id=patient_id).first()
            if own_pending is not None:
                authorized_files.append(pdf_path)
                continue
            owned_report = session.query(Report).filter_by(
                filename=pdf_path.name, patient_id=patient_id).first()
            if owned_report is not None and owned_report.file_hash == fhash:
                authorized_files.append(pdf_path)
                continue
            errors.append(
                f"{pdf_path.name}: file is not owned by patient {patient_id}; "
                "extraction refused"
            )
        pdf_files = authorized_files

    total = len(pdf_files)
    # Phase 1 collects the deduplicated (name, unit) entries and the new report
    # ids so Phase 2 can normalize them in bounded global calls.
    pending_entries: dict[tuple[str, str], dict] = {}
    new_report_ids: list[int] = []

    for idx, pdf_path in enumerate(pdf_files):
        if is_job_aborted():
            # User aborted the job: stop before starting the next PDF. Partial
            # results so far are kept; the worker marks the job interrupted.
            break
        try:
            fhash = file_hashes.get(pdf_path.name) or file_hash(pdf_path)
            if not force:
                existing = session.query(Report).filter(Report.file_hash == fhash).first()
                if existing:
                    pending = session.query(PendingUpload).filter(
                        PendingUpload.filename == pdf_path.name
                    ).first()
                    if patient_id is not None and existing.patient_id != patient_id:
                        errors.append(
                            f"{pdf_path.name}: duplicate of another patient's report; "
                            "upload conflict requires review"
                        )
                    elif pending is not None and pending.patient_id != existing.patient_id:
                        errors.append(
                            f"{pdf_path.name}: pending upload belongs to another patient; "
                            "upload conflict requires review"
                        )
                    else:
                        remove_pending_upload(
                            session, pdf_path.name, patient_id=patient_id)
                        if progress_callback:
                            progress_callback(
                                f"Skipping {pdf_path.name} (duplicate)",
                                (idx + 1) / total * 0.85,
                            )
                    continue

            if progress_callback:
                progress_callback(f"Processing {pdf_path.name} ({idx + 1}/{total})", (idx + 1) / total * 0.85)

            b64_pages = pdf_to_base64_jpeg(pdf_path, dpi=dpi)

            # Per-page grouping is needed because the column checks are per page
            # (each page declares its own layout) and their findings address
            # entries by position within that page. ``page_columns`` keeps the
            # raw declared layout for raw_text, so a later audit pass can be run
            # without re-extracting.
            pages_entries: list[list] = []
            page_layouts: list[dict] = []
            page_columns: list[list[dict]] = []
            patient_name = None
            report_date = None
            panel_type = None
            # Non-numeric findings from the written text, deduplicated per
            # report by (category, text) — the same note often repeats across
            # pages of one report, and we want ONE artifact carrying the first
            # page it appeared on. Key → (text, source_excerpt, page).
            artifact_by_key: dict[tuple[str, str], tuple[str, str | None, int]] = {}

            for page_idx, page_data in enumerate(_extract_report_pages(llm, b64_pages, batch_size)):
                # A blank marker name cannot become a valid DataPoint (its
                # canonical name is required), and silently dropping it would
                # consume the upload while losing the measurement. Fail this
                # PDF visibly instead: the outer per-file handler rolls back the
                # report and leaves the pending upload available for retry.
                # Strip ordinary names at the same boundary so whitespace-only
                # names cannot slip through as invalid active rows.
                for entry in page_data.entries or []:
                    name = (entry.name or "").strip()
                    if not name:
                        raise ValueError(
                            f"page {page_idx + 1}: biomarker entry has a blank name"
                        )
                    entry.name = name
                if page_data.patient_name and not patient_name:
                    patient_name = page_data.patient_name
                if page_data.report_date and not report_date:
                    report_date = page_data.report_date
                if page_data.panel_type and not panel_type:
                    panel_type = page_data.panel_type
                pages_entries.append(list(page_data.entries))
                page_layouts.append(_page_layout(page_data))
                page_columns.append([c.model_dump() for c in (page_data.columns or [])])
                page_no = page_idx + 1  # 1-based, matches how pages are shown to the user
                for art in getattr(page_data, "artifacts", []) or []:
                    text = (art.text or "").strip()
                    if not text:
                        continue
                    category = (art.category or "general_insight").strip() or "general_insight"
                    key = (category.lower(), text.lower())
                    if key not in artifact_by_key:
                        excerpt = (art.source_excerpt or "").strip() or None
                        artifact_by_key[key] = (category, text, excerpt, page_no)

            if not patient_name:
                parts = pdf_path.stem.split("-")
                patient_name = parts[1].strip() if len(parts) > 1 else pdf_path.stem

            if not report_date:
                report_date = _date_from_filename(pdf_path.stem)

            parsed_date = None
            if report_date:
                for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y", "%d %B %Y", "%d.%m.%y"):
                    try:
                        parsed_date = datetime.strptime(report_date, fmt)
                        break
                    except ValueError:
                        continue

            if is_job_aborted():
                # Aborted while the model was reading: nothing of this PDF is
                # stored yet, so it stays pending (or unchanged).
                session.rollback()
                break
            if replacement is not None:
                replacement.prepare(session, fhash)

            # Owner of the report. A patient-scoped run assigns to that patient
            # and ignores the name read off the PDF — the uploader chose the
            # patient, and a misread name must never move data to someone else.
            # Otherwise fall back to the historical name-derived attribution.
            if forced_patient is not None:
                patient = forced_patient
            else:
                patient = get_or_create_patient(session, patient_name or "Unknown")

            # Extra measurement series this report carries: the result columns
            # whose header was a date. A single-column report has none of these,
            # so result_dates stays null and nothing downstream changes.
            extra_series: list[str] = []
            for layout in page_layouts:
                for rdate, label in (layout.get("result_cols") or {}).values():
                    if rdate is not None:
                        iso = rdate.strftime("%Y-%m-%d")
                        if iso != (parsed_date.strftime("%Y-%m-%d") if parsed_date else None) \
                                and iso not in extra_series:
                            extra_series.append(iso)

            # raw_text is stored as JSON, grouped per page (each page declares
            # its own column layout and its entries are addressed by position
            # within that page). Nothing parses it for display — it exists so a
            # later audit pass (the verify job) can re-send the exact layout +
            # entries the model produced, without re-extracting.
            report = Report(
                patient_id=patient.id,
                filename=pdf_path.name,
                file_hash=fhash,
                report_date=parsed_date,
                panel_type=panel_type,
                result_dates=json.dumps(extra_series) if extra_series else None,
                raw_text=json.dumps(
                    {"pages": [
                        {"columns": cols,
                         "entries": [e.model_dump(mode="json") for e in ents]}
                        for cols, ents in zip(page_columns, pages_entries)
                    ]},
                    default=str,
                ),
            )
            session.add(report)
            session.flush()

            # Insert per PAGE so a finding's entry positions map to the right
            # data point ids, and so each entry picks up its page's layout.
            for page_idx, entries in enumerate(pages_entries):
                layout = page_layouts[page_idx]
                canonicals: list[str | None] = []
                units: list[str | None] = []
                ref_pairs: list[tuple[float | None, float | None]] = []
                from_pdf_ref: list[bool] = []
                reference_issues: list[str | None] = []
                dp_by_pos: dict[int, DataPoint] = {}

                for pos, entry in enumerate(entries):
                    if not entry.name:
                        canonicals.append(None)
                        units.append(None)
                        ref_pairs.append((None, None))
                        from_pdf_ref.append(False)
                        reference_issues.append(None)
                        continue
                    # Sanitize the extracted unit at ingestion: collapse stray
                    # internal whitespace ('ml/ min' → 'ml/min') AND drop garbage
                    # the vision model emits — a leaked column-header word
                    # ("Unit", "Einheit", "Referenzbereich") or a punctuation-only
                    # placeholder. A header word is never a real unit, so dropping
                    # it to None is safe for the label: a dimensionless reading
                    # remains valid, while unit-qualified registry defaults stay
                    # withheld. (The live DB had the literal string "Unit" stored
                    # as a unit.)
                    unit = sanitize_unit(entry.unit)
                    # Deterministic registry resolution only — the LLM name mapping
                    # happens once for ALL reports in Phase 2, not once per PDF.
                    canonical = (
                        specimen_marker_name(entry.name, entry.specimen, registry)
                        or _normalize_name(entry.name, unit, [], canonical_names, registry=registry))
                    # Snap the unit to the marker's own registry spelling when the
                    # rewrite is value-preserving (case drift 'ML/MIN' → 'ml/min',
                    # notation variant 'Tsd/µl' → '10³/µl', 'ng/l' → 'pg/ml'). This
                    # keeps one marker on one spelling so merge grouping, the
                    # ref-range default and dedup all stay aligned.
                    unit = canonicalize_unit(canonical, unit, registry=registry)
                    # A canonical name that embeds its unit ('HbA1c (%)' vs
                    # 'HbA1c (mmol/mol)') is a VARIANT of one marker, not a marker
                    # of its own. A bare 'HbA1c' resolves through the alias table to
                    # whichever variant is listed first, and an LLM name mapping can
                    # pick the wrong one — the live DB stored rows named
                    # 'HbA1c (mmol/mol)' whose value, unit and reference range were
                    # all in '%', so the name contradicted the data and the marker
                    # pickers showed a phantom entry. Re-derive the variant from the
                    # unit the row actually carries, then re-snap the unit to that
                    # variant's registry spelling. Renames only — the number, its
                    # unit and its range are never converted here.
                    snapped = resolve_unit_qualified_variant(canonical, unit, registry=registry)
                    if snapped != canonical:
                        canonical = snapped
                        unit = canonicalize_unit(canonical, unit, registry=registry)
                    comparison_operator = (
                        value_comparison_operator(entry.value, entry.value_raw)
                        or entry.value_operator)
                    # Do not store a comparison as an exact numeric measurement.
                    # The raw text remains on the row/review entry for correction.
                    # If the model supplied a structured operator but no raw
                    # string, reconstruct the qualifier so the audit row does
                    # not lose the fact that this was a bound, not a measurement.
                    stored_value_raw = entry.value_raw or None
                    if comparison_operator and (
                            not stored_value_raw
                            or value_comparison_operator(stored_value_raw) is None):
                        numeric_text = (
                            f"{entry.value:g}" if entry.value is not None
                            else (stored_value_raw or ""))
                        stored_value_raw = (
                            f"{comparison_operator}{numeric_text}".strip()
                            or None)
                    stored_value = None if comparison_operator else entry.value
                    qualitative_value = entry.qualitative_value
                    value_kind = entry.value_kind or (
                        "numeric" if stored_value is not None else "missing")
                    if comparison_operator:
                        # A bound is not an exact measurement or a qualitative
                        # state; keep its raw text for manual correction.
                        qualitative_value = None
                        value_kind = "invalid"
                    reference = _reference_details(entry, canonical, unit)
                    ref_low, ref_high = reference["low"], reference["high"]
                    had_pdf_ref = reference["usable_printed"]
                    reference_issue = reference["issue"]

                    # A registry default is a fallback only for a genuinely
                    # absent reference, a numeric reading, and a compatible unit.
                    # Printed qualitative/unparseable references and unitless
                    # numeric readings never receive an invented default.
                    if not reference["printed"] and not reference["had_numeric"] \
                            and stored_value is not None and unit and reference_issue is None:
                        def_ref_low, def_ref_high, _def_unit = get_default_ref_range(
                            canonical, unit, registry=registry, sex=patient.sex)
                        if def_ref_low is not None or def_ref_high is not None:
                            ref_low, ref_high = def_ref_low, def_ref_high

                    # One-sided bounds count too (R3-08): "< 5.2" → high only,
                    # "> 120" → low only. A value beyond the single bound is abnormal.
                    # Qualitative readings are compared only with a printed
                    # qualitative reference; otherwise abnormality stays unknown.
                    if stored_value is None and qualitative_value:
                        is_abnormal = qualitative_result_is_abnormal(
                            qualitative_value, reference["raw"])
                    else:
                        is_abnormal = _is_value_abnormal(stored_value, ref_low, ref_high)

                    # Which measurement series this value belongs to, from the
                    # page's declared layout. (None, None) for the ordinary
                    # single-column report, which keeps every existing consumer
                    # on the (marker, unit, report_date) key.
                    series_date, series_label = _entry_series(layout, entry.column_index)

                    if staged:
                        review_entry = ExtractionEntry(
                            patient_id=patient.id,
                            report_id=report.id,
                            entry_uid=f"{report.id}:{page_idx}:{pos}",
                            page_idx=page_idx,
                            position=pos,
                            column_index=entry.column_index,
                            result_date=series_date,
                            column_label=series_label,
                            original_name=entry.name,
                            canonical_name=canonical,
                            value_raw=stored_value_raw,
                            value=stored_value,
                            qualitative_value=qualitative_value,
                            value_kind=value_kind,
                            unit=unit,
                            ref_low=ref_low,
                            ref_high=ref_high,
                            reference_raw=reference["raw"],
                            reference_unit=reference["reference_unit"],
                            reference_status=reference["status"],
                            confidence=entry.confidence,
                            review_status="pending",
                        )
                        session.add(review_entry)
                        dp_by_pos[pos] = review_entry
                    else:
                        dp = DataPoint(
                            report_id=report.id,
                            canonical_name=canonical,
                            original_name=entry.name,
                            value=stored_value,
                            qualitative_value=qualitative_value,
                            value_kind=value_kind,
                            unit=unit,
                            ref_low=ref_low,
                            ref_high=ref_high,
                            is_abnormal=is_abnormal,
                            result_date=series_date,
                            column_label=series_label,
                            column_index=entry.column_index,
                            # Stable identity of this extraction entry: the verify
                            # auditor and the review UI address rows by this id
                            # instead of positional order (which breaks whenever an
                            # entry produced no row, e.g. an empty name).
                            entry_uid=f"{report.id}:{page_idx}:{pos}",
                            # The model's own doubt and its verbatim reading, kept
                            # on the row so the Mapping tab can show the number
                            # beside the scan without re-parsing raw_text. None
                            # confidence = the model did not rate this cell —
                            # unknown, deliberately NOT treated as a clean read.
                            confidence=entry.confidence,
                            value_raw=stored_value_raw,
                            reference_raw=reference["raw"],
                            reference_unit=reference["reference_unit"],
                            reference_status=reference["status"],
                        )
                        session.add(dp)
                        dp_by_pos[pos] = dp

                    canonicals.append(canonical)
                    units.append(unit)
                    ref_pairs.append((ref_low, ref_high))
                    from_pdf_ref.append(had_pdf_ref)
                    reference_issues.append(reference_issue)

                    # Deduplicate by (name case-insensitive, cleaned unit or "") so
                    # the LLM sees units — needed to disambiguate unit-qualified
                    # variants. The cleaned unit also collapses 'ml/min' vs 'ml/ min'
                    # into one pending entry.
                    key = (entry.name.strip().lower(), unit or "")
                    if key not in pending_entries and specimen_marker_name(
                            entry.name, entry.specimen, registry) is None:
                        pending_entries[key] = {"name": entry.name, "unit": unit}

                # Flush so every DataPoint on this page has a real id BEFORE the
                # findings below reference ``dp_by_pos[p].id``. Without this the
                # ids are still None, the finding's data_point_ids becomes
                # "[null]", and an accepted swap could never be applied.
                session.flush()

                # Column-confusion checks for this page. Findings are stored as
                # pending DataQualityFindings — a detected swap is NEVER applied
                # silently, because which cell was correct cannot always be
                # decided from the stored data alone; the user confirms in the
                # Mapping tab.
                try:
                    page_findings = _column_findings(
                        pages_entries[page_idx], layout, entries, canonicals, units,
                        ref_pairs, from_pdf_ref, registry, lang,
                        reference_issues=reference_issues,
                    )
                except Exception as exc:
                    # A broken check must never lose a report — but it must not
                    # silently pretend the page WAS validated either. The old
                    # behaviour (swallow, empty findings) let a validator bug hide
                    # every real problem on that page. Instead: quarantine the
                    # page's rows (nothing was checked), record a finding the
                    # user sees in the Mapping tab (dismissing it lifts the
                    # quarantine), and add to errors so the job reports the run
                    # as partial instead of clean.
                    page_findings = []
                    description = t("dq_validator_error", lang=lang,
                                    page=page_idx + 1, error=exc)
                    if staged:
                        for row in dp_by_pos.values():
                            row.review_reason = "validator_error"
                            session.add(DataQualityFinding(
                                patient_id=patient.id,
                                category="validation_error",
                                target_type="extraction_entry",
                                biomarker=panel_type or pdf_path.name,
                                report_id=report.id,
                                extraction_entry_id=row.id,
                                source_page=page_idx + 1,
                                description=description,
                                action="acknowledge",
                                params_json="{}",
                                source="extraction",
                                status="pending",
                            ))
                    else:
                        ids_all = [dp.id for dp in dp_by_pos.values() if dp.id is not None]
                        session.add(DataQualityFinding(
                            patient_id=patient.id,
                            category="validation_error",
                            target_type="data_point" if ids_all else "report",
                            biomarker=panel_type or pdf_path.name,
                            report_id=report.id,
                            data_point_ids=json.dumps(ids_all) if ids_all else None,
                            source_page=page_idx + 1,
                            description=description,
                            action="acknowledge",
                            params_json="{}",
                            source="extraction",
                            status="pending",
                        ))
                        for dp in dp_by_pos.values():
                            dp.needs_review = True
                            dp.review_reason = "validator_error"
                    errors.append(
                        f"{pdf_path.name}: page {page_idx + 1} validation failed: {exc}")
                for fdef in page_findings:
                    # A measurement/layout finding with no explicit positions
                    # is page-wide evidence. Attach it to the page's rows so it
                    # cannot remain a report-only hint while values stay active.
                    positions = list(fdef["entry_positions"])
                    if not positions and fdef["category"] in _QUARANTINE_CATEGORIES:
                        positions = list(dp_by_pos)
                    qreason = fdef.get("quarantine")
                    if not qreason and fdef["category"] in _QUARANTINE_CATEGORIES:
                        qreason = fdef["category"]
                    if staged:
                        rows = [dp_by_pos[p] for p in positions
                                if p in dp_by_pos and dp_by_pos[p].id is not None]
                        biomarker = (entries[positions[0]].name
                                     if positions and positions[0] < len(entries)
                                     else (panel_type or pdf_path.name))
                        # One entry-linked finding per affected row keeps each
                        # review decision independent of its siblings.
                        if rows:
                            for row in rows:
                                if not row.review_reason:
                                    row.review_reason = qreason or fdef["category"]
                                session.add(DataQualityFinding(
                                    patient_id=patient.id,
                                    category=fdef["category"],
                                    target_type="extraction_entry",
                                    biomarker=biomarker,
                                    report_id=report.id,
                                    extraction_entry_id=row.id,
                                    source_page=page_idx + 1,
                                    description=fdef["description"],
                                    action=fdef["action"],
                                    params_json=json.dumps(fdef["params"]),
                                    source="extraction",
                                    status="pending",
                                ))
                        else:
                            session.add(DataQualityFinding(
                                patient_id=patient.id,
                                category=fdef["category"],
                                target_type="report",
                                biomarker=biomarker,
                                report_id=report.id,
                                source_page=page_idx + 1,
                                description=fdef["description"],
                                action=fdef["action"],
                                params_json=json.dumps(fdef["params"]),
                                source="extraction",
                                status="pending",
                            ))
                        continue
                    ids = [dp_by_pos[p].id for p in positions
                           if p in dp_by_pos and dp_by_pos[p].id is not None]
                    # A finding carrying a "quarantine" reason marks the
                    # affected rows as needing review: they stay OUT of every
                    # chart, risk analysis, summary, chat and export until the
                    # user resolves the finding. Column/layout findings get the
                    # same fail-closed default even without an explicit key.
                    # Ordinary findings may be dismissed or hand-edited;
                    # structural column errors keep the flag until an explicit
                    # staged-review verdict. The value itself is still stored
                    # for Mapping/review display.
                    if qreason:
                        for p in positions:
                            dp = dp_by_pos.get(p)
                            if dp is not None:
                                dp.needs_review = True
                                # Keep the structural reason sticky when another
                                # check on the same page adds a finding later;
                                # otherwise dismissal could forget why the row
                                # must remain fail-closed.
                                if qreason in _DISABLED_QUARANTINE_REASONS \
                                        or dp.review_reason not in _DISABLED_QUARANTINE_REASONS:
                                    dp.review_reason = qreason
                                if qreason in _DISABLED_QUARANTINE_REASONS:
                                    # A dismissed finding is not proof that the
                                    # value belongs to the declared column.
                                    # Keep it out of every analysis until the
                                    # explicit staged-review verdict reactivates it.
                                    dp.is_disabled = True
                    session.add(DataQualityFinding(
                        patient_id=patient.id,
                        category=fdef["category"],
                        target_type="data_point" if ids else "report",
                        biomarker=(entries[positions[0]].name
                                   if positions and positions[0] < len(entries)
                                   else (panel_type or pdf_path.name)),
                        report_id=report.id,
                        data_point_ids=json.dumps(ids) if ids else None,
                        # Which page of the report the affected entries came from
                        # (1-based, matching how pages are shown). The Mapping tab
                        # renders this page's image next to the finding so the
                        # user can eyeball the source cell instead of guessing.
                        source_page=page_idx + 1,
                        description=fdef["description"],
                        action=fdef["action"],
                        params_json=json.dumps(fdef["params"]),
                        source="extraction",
                        status="pending",
                    ))

            # Store the deduplicated written-text findings for this report.
            # Staged extraction applies the same fail-closed review rule to
            # narrative findings as to numeric entries: they stay visible in
            # the administrative Detail tab, but cannot enter risk, summary,
            # or chat context until a person explicitly enables them.
            for category, text_val, excerpt, page_no in artifact_by_key.values():
                session.add(ReportArtifact(
                    report_id=report.id,
                    category=category,
                    text=text_val,
                    source_excerpt=excerpt,
                    source_page=page_no,
                    needs_review=bool(staged),
                ))

            if is_job_aborted():
                session.rollback()
                break
            if replacement is not None:
                replacement.finalize(session, report)
            session.commit()
            new_report_ids.append(report.id)
            processed.append(pdf_path.name)
            # The upload has become a report — its pending marker is spent.
            # Only the extracting patient's row may be removed: an explicit
            # reprocess can share a filename with another patient's upload.
            # Failed extraction leaves the queue entry for retry.
            remove_pending_upload(session, pdf_path.name, patient_id=patient_id)

        except Exception as exc:
            session.rollback()
            error_msg = f"{pdf_path.name}: {exc}"
            errors.append(error_msg)
            if progress_callback:
                progress_callback(f"Error processing {pdf_path.name}", (idx + 1) / total * 0.85)

    # Phase 2 — global name normalization in bounded LLM calls (see helper).
    if new_report_ids and not is_job_aborted():
        try:
            _changed, norm_errors, unresolved = _apply_global_normalization(
                session, llm, list(pending_entries.values()), new_report_ids,
                registry, canonical_names, progress_callback=progress_callback,
                lang=lang, staged=staged,
            )
            # A failed normalization chunk is a real (partial) failure: the
            # affected names keep their deterministic resolution, but the run
            # must not look green. (The old code swallowed every chunk error.)
            errors.extend(norm_errors)
            if unresolved and notes_out is not None:
                notes_out.append(t("msg_norm_unresolved", lang=lang,
                                   names=", ".join(unresolved[:10]),
                                   n=len(unresolved)))
        except Exception as exc:
            # Normalization is a refinement on top of already-committed data —
            # never fail the whole run for it.
            session.rollback()
            errors.append(f"Normalization: {exc}")

    # Phase 3.1: project a review record for every active data point that does
    # not have one yet (idempotent). Step 3.2 replaces this direct-to-active
    # write with staging entries; until then every extraction keeps the
    # review-record projection complete.
    if patient_id is not None and not staged:
        backfill_extraction_entries(session, patient_id=patient_id)
        session.commit()

    return processed, errors
