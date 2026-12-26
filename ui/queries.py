"""Cached read-only queries for the UI (performance layer).

Every helper here replaces a query the tabs used to issue inline on *every*
Streamlit rerun. Streamlit re-executes the whole script on each interaction (and
the LLM-Jobs/Chat fragments re-run every 2 s), so a patient with a few thousand
measurements paid for the same SELECTs over and over — a measurable share of the
"janky" feeling.

Two rules make the caching safe:

1. **Plain data only.** Nothing here returns ORM objects. A cached ORM object
   would outlive its ``Session`` and raise on attribute access (or silently
   serve detached, stale rows). Everything comes back as ``NamedTuple`` rows,
   tuples or dicts, which stay valid after the session closes. Field names match
   the model attributes the UI already reads, so call sites barely change.
2. **Explicit invalidation.** Each cached helper takes a *cache token* as its
   first argument, built by :func:`cache_token`. The token changes as soon as
   anything in the database changes, so the next rerun re-queries.

Cache token
-----------
``database.commit_version()`` counts every commit made through an ORM session in
this process (UI code *and* the LLM job worker threads), which covers all writes
the app itself performs. ``PRAGMA data_version`` additionally changes when a
*different* process writes the file — measured to be unreliable on its own for
commits made through the same session/connection pool, which is why both are
combined.
"""

from collections import namedtuple
from datetime import datetime
import json
from pathlib import Path

import streamlit as st
from sqlalchemy import func

import config
from database import (
    DataPoint, DataQualityFinding, ExtractionEntry, LlmJob, Report, RiskFlag,
    _finding_data_points_owned, _get_owned_data_quality_finding,
    commit_version, data_version, get_session, measurement_date,
)
from measurements import TextResult, has_result, usable_measurement

# Lightweight, ORM-free stand-ins for the rows the tabs render.
ReportRow = namedtuple("ReportRow", "id filename report_date panel_type")
ValueRow = namedtuple(
    "ValueRow",
    "id report_id canonical_name original_name value unit ref_low ref_high is_abnormal "
    "is_disabled column_label result_date value_raw needs_review review_reason "
    "reference_raw reference_unit reference_status qualitative_value value_kind",
)
# ``report_date`` is retained as the public field name for compatibility with
# the existing Trends/Overview call sites.  It contains the effective
# measurement date (result_date, falling back to the report date).
SeriesRow = namedtuple(
    "SeriesRow", "report_date value unit ref_low ref_high is_abnormal",
)
RiskRow = namedtuple(
    "RiskRow", "rank severity category description explanation report_date canonical_name",
)
MappingRow = namedtuple(
    "MappingRow",
    "id report_date filename original_name canonical_name value unit ref_low ref_high "
    "is_disabled is_corrected needs_review review_reason confidence value_raw "
    "result_date column_label reference_raw reference_unit reference_status "
    "qualitative_value value_kind",
)
# The measurements a data-point finding points at, for the Mapping tab's review
# row: the user needs to SEE the current stored value beside the source-page
# image (otherwise the scan has nothing to be checked against) and edit it in
# place when the pipeline misread it. ORM-free so st.cache_data can copy it.
FindingValueRow = namedtuple(
    "FindingValueRow",
    "id canonical_name original_name value unit ref_low ref_high result_date column_label "
    "value_raw reference_raw reference_unit reference_status qualitative_value value_kind",
)
ReviewFindingRow = namedtuple(
    "ReviewFindingRow",
    "id category action source source_page description params_json biomarker",
)
ReviewEntryRow = namedtuple(
    "ReviewEntryRow",
    "id report_id filename report_date panel_type entry_uid page_idx position "
    "column_index result_date column_label original_name canonical_name value_raw "
    "value unit ref_low ref_high confidence review_status review_reason "
    "activated_data_point_id reference_raw reference_unit reference_status "
    "qualitative_value value_kind findings",
)


def cache_token() -> tuple:
    """Token that changes whenever the database changed.

    Pass it as the first argument of every cached helper below. Cheap: one
    in-process counter read plus one PRAGMA round-trip on a raw pooled
    connection (``database.data_version`` — no ORM Session per cached read).
    """
    return (commit_version(), data_version())


# ── Reports ───────────────────────────────────────────────────────────────────

@st.cache_data(max_entries=32, show_spinner=False)
def _reports(token, patient_id: int):
    with get_session() as s:
        return [
            ReportRow(r.id, r.filename, r.report_date, r.panel_type)
            for r in s.query(Report)
            .filter(Report.patient_id == patient_id)
            .order_by(Report.report_date)
            .all()
        ]


def patient_reports(patient_id: int) -> list:
    """All reports of a patient, oldest first."""
    return _reports(cache_token(), patient_id)


@st.cache_data(max_entries=8, show_spinner=False)
def _report_stats(token):
    with get_session() as s:
        return {
            pid: (count, latest)
            for pid, count, latest in s.query(
                Report.patient_id, func.count(Report.id), func.max(Report.report_date)
            )
            .filter(Report.patient_id.isnot(None))
            .group_by(Report.patient_id)
            .all()
        }


def report_stats() -> dict:
    """patient_id → (report count, latest report date) for the sidebar labels."""
    return _report_stats(cache_token())


@st.cache_data(max_entries=32, show_spinner=False)
def _date_range(token, patient_id: int):
    with get_session() as s:
        measured = measurement_date()
        row = (
            s.query(func.min(measured), func.max(measured))
            .select_from(DataPoint)
            .join(Report, DataPoint.report_id == Report.id)
            .filter(Report.patient_id == patient_id, measured.isnot(None))
            .first()
        )
        # Artifact-only patients have no measurement timestamps.  Keep their
        # report-date bounds so the existing sliders still have a useful range.
        if row is None or (row[0] is None and row[1] is None):
            row = (
                s.query(func.min(Report.report_date), func.max(Report.report_date))
                .filter(Report.patient_id == patient_id)
                .filter(Report.report_date.isnot(None))
                .first()
            )
    return (row[0], row[1]) if row else (None, None)


def patient_date_range(patient_id: int):
    """(earliest, latest) effective measurement date, with report fallback."""
    return _date_range(cache_token(), patient_id)


@st.cache_data(max_entries=32, show_spinner=False)
def _report_dates(token, patient_id: int):
    with get_session() as s:
        return [
            r[0]
            for r in s.query(Report.report_date)
            .filter(Report.patient_id == patient_id, Report.report_date.isnot(None))
            .distinct()
            .order_by(Report.report_date)
            .all()
        ]


def report_dates(patient_id: int) -> list:
    """Distinct non-null report dates of a patient, ascending."""
    return _report_dates(cache_token(), patient_id)


# ── Biomarker option lists ────────────────────────────────────────────────────

@st.cache_data(max_entries=32, show_spinner=False)
def _biomarkers(token, patient_id: int, include_disabled: bool, numeric_only: bool = True):
    with get_session() as s:
        q = s.query(DataPoint.canonical_name, DataPoint.unit).join(Report).filter(
            Report.patient_id == patient_id, has_result(numeric_only))
        if not include_disabled:
            q = q.filter(usable_measurement(numeric_only))
        return q.distinct().order_by(DataPoint.canonical_name).all()


def biomarkers(patient_id: int, include_disabled: bool = False,
               numeric_only: bool = True) -> list:
    """(canonical_name, unit) pairs a patient has measurements for.

    ``numeric_only`` fits the charts; tables pass False to list results such
    as "negativ" as well.
    """
    return _biomarkers(cache_token(), patient_id, include_disabled, numeric_only)


@st.cache_data(max_entries=32, show_spinner=False)
def _out_of_range(token, patient_id: int, since):
    with get_session() as s:
        q = (
            s.query(DataPoint.canonical_name, DataPoint.unit)
            .join(Report)
            .filter(
                Report.patient_id == patient_id,
                usable_measurement(numeric_only=True),
                ((DataPoint.ref_high.isnot(None)) & (DataPoint.value > DataPoint.ref_high))
                | ((DataPoint.ref_low.isnot(None)) & (DataPoint.value < DataPoint.ref_low)),
            )
        )
        if since is not None:
            q = q.filter(measurement_date() >= since)
        return set(q.distinct().all())


def out_of_range_biomarkers(patient_id: int, since) -> set:
    """(canonical_name, unit) pairs with at least one out-of-range value since `since`."""
    return _out_of_range(cache_token(), patient_id, since)


# ── Measurements ──────────────────────────────────────────────────────────────

@st.cache_data(max_entries=32, show_spinner=False)
def _patient_values(token, patient_id: int):
    with get_session() as s:
        return [
            ValueRow(dp.id, dp.report_id, dp.canonical_name, dp.original_name, dp.value,
                     dp.unit, dp.ref_low, dp.ref_high, dp.is_abnormal, dp.is_disabled,
                     dp.column_label, dp.result_date, dp.value_raw, dp.needs_review,
                     dp.review_reason, dp.reference_raw, dp.reference_unit,
                     dp.reference_status, dp.qualitative_value, dp.value_kind)
            for dp in s.query(DataPoint)
            .join(Report)
            .filter(Report.patient_id == patient_id,
                    DataPoint.is_disabled == False,  # noqa: E712
                    DataPoint.needs_review == False)  # noqa: E712
            .all()
        ]


def patient_values(patient_id: int) -> list:
    """Every enabled measurement of a patient (Overview metric cards)."""
    return _patient_values(cache_token(), patient_id)


@st.cache_data(max_entries=32, show_spinner=False)
def _report_values(token, report_id: int, patient_id: int):
    with get_session() as s:
        return [
            ValueRow(dp.id, dp.report_id, dp.canonical_name, dp.original_name, dp.value,
                     dp.unit, dp.ref_low, dp.ref_high, dp.is_abnormal, dp.is_disabled,
                     dp.column_label, dp.result_date, dp.value_raw, dp.needs_review,
                     dp.review_reason, dp.reference_raw, dp.reference_unit,
                     dp.reference_status, dp.qualitative_value, dp.value_kind)
            for dp in s.query(DataPoint)
            .join(Report, DataPoint.report_id == Report.id)
            .filter(DataPoint.report_id == report_id,
                    Report.patient_id == patient_id)
            # Marker first, then the result series: a report with several result
            # columns repeats each marker once per series, and the Detail editor
            # diffs rows by position, so the order must be stable.
            .order_by(DataPoint.canonical_name, DataPoint.result_date,
                      DataPoint.column_label, DataPoint.id)
            .all()
        ]


def report_values(report_id: int, *, patient_id: int) -> list:
    """Measurements of one report owned by ``patient_id``, ordered by marker.

    The patient scope is part of both the query and the cache identity. A foreign
    or reused report id therefore returns an empty list instead of another
    patient's measurements. Disabled values are deliberately included because
    the Detail tab is where they can be re-enabled.
    """
    return _report_values(cache_token(), report_id, patient_id)


@st.cache_data(max_entries=256, show_spinner=False)
def _series(token, patient_id: int, cname, unit):
    with get_session() as s:
        measured = measurement_date()
        return [
            SeriesRow(r.report_date, r.value, r.unit, r.ref_low, r.ref_high,
                      r.is_abnormal)
            for r in s.query(measured.label("report_date"), DataPoint.value,
                             DataPoint.unit, DataPoint.ref_low, DataPoint.ref_high,
                             DataPoint.is_abnormal)
            .select_from(Report)
            .join(DataPoint, DataPoint.report_id == Report.id)
            .filter(
                Report.patient_id == patient_id,
                DataPoint.canonical_name == cname,
                DataPoint.unit == unit,
                usable_measurement(numeric_only=True),
            )
            .order_by(measured, DataPoint.id)
            .all()
        ]


def biomarker_series(patient_id: int, cname, unit) -> list:
    """One marker's time series (oldest first) — Trends and Overview charts."""
    return _series(cache_token(), patient_id, cname, unit)


@st.cache_data(max_entries=32, show_spinner=False)
def _matrix_rows(token, patient_id: int):
    """Value/disabled/ref lookups + matrix columns for the All-Values grid.

    A report can carry several result columns (``DataPoint.result_date`` /
    ``column_label``), e.g. two blood draws in one PDF, and two reports can even
    share a date. The old ``(cname, unit, report_date)`` key silently overwrote
    one measurement when two landed on the same cell. Here every measurement is
    placed in a *column slot* unique to its report — ``col_key = (report_id,
    slot)`` where ``slot`` is the ordinal of the measurement's result series
    (``(result_date, column_label)``) within that report — so nothing collides.

    Column labels are the series' own date when it has one, otherwise the report
    date; when several columns would share a label they get a `` (2)``, `` (3)``
    suffix in date order. Returns ``(lookup, disabled_lookup, ref_lookup,
    columns, labels)`` where ``columns`` is the ordered list of ``col_key`` and
    ``labels`` maps each ``col_key`` to its display string.

    Every value/disabled/reference key includes the DataPoint id:
    ``(canonical_name, unit, col_key, dp_id)``. A report can contain two readings
    for the same marker in one series; those are distinct measurements and must
    not overwrite one another. Reference bounds are per measurement as well,
    so historical cells never inherit a range from a different report.

    A result without a number is a ``TextResult``: its text plus the stored
    verdict, because no bounds can be compared with it.
    """
    with get_session() as s:
        rows = (
            s.query(DataPoint.id, DataPoint.canonical_name, DataPoint.unit, Report.id,
                    Report.report_date, DataPoint.result_date, DataPoint.column_label,
                    DataPoint.value, DataPoint.is_disabled,
                    DataPoint.ref_low, DataPoint.ref_high, DataPoint.value_raw,
                    DataPoint.qualitative_value, DataPoint.is_abnormal)
            .join(Report)
            .filter(Report.patient_id == patient_id, has_result(),
                    # Quarantined rows stay out of the matrix AND its XLSX
                    # export until reviewed (same rule as every analysis).
                    DataPoint.needs_review == False)  # noqa: E712
            .order_by(Report.report_date, Report.id, DataPoint.id)
            .all()
        )

    # Assign each report's distinct result series a stable slot ordinal.
    series_by_report: dict[int, set] = {}
    for _dp_id, _c, _u, rid, _rd, rdate, clabel, *_ in rows:
        series_by_report.setdefault(rid, set()).add((rdate, clabel))
    slot_by_report = {
        rid: {series: i for i, series in enumerate(sorted(
            series, key=lambda x: (x[0] is None, x[0] or datetime.min, x[1] or "")))}
        for rid, series in series_by_report.items()
    }

    lookup = {}
    disabled_lookup = {}
    ref_lookup = {}
    col_base: dict[tuple, datetime] = {}  # col_key -> date used for its label
    for (dp_id, cname, unit, rid, rdate, result_date, clabel, value, is_dis,
         ref_low, ref_high, value_raw, qualitative, abnormal) in rows:
        effective_date = result_date or rdate
        if effective_date is None:
            continue  # no timestamp at all — no matrix column to place it in
        slot = slot_by_report[rid][(result_date, clabel)]
        col_key = (rid, slot)
        key = (cname, unit, col_key, dp_id)
        lookup[key] = (value if value is not None else
                       TextResult(value_raw or qualitative, bool(abnormal)))
        disabled_lookup[key] = bool(is_dis)
        ref_lookup[key] = (ref_low, ref_high)
        col_base.setdefault(col_key, effective_date)

    columns = sorted(col_base, key=lambda k: (col_base[k], k[0], k[1]))
    # Deduplicate labels: identical base dates get a " (2)"-style suffix in order.
    labels: dict[tuple, str] = {}
    seen: dict[str, int] = {}
    for col_key in columns:
        base = col_base[col_key].strftime("%d.%m.%Y")
        n = seen.get(base, 0) + 1
        seen[base] = n
        labels[col_key] = base if n == 1 else f"{base} ({n})"
    return lookup, disabled_lookup, ref_lookup, columns, labels


def measurement_matrix(patient_id: int):
    """(value, disabled, ref lookups, ordered columns, col_key→label) for All-Values."""
    return _matrix_rows(cache_token(), patient_id)


@st.cache_data(max_entries=32, show_spinner=False)
def _mapping_rows(token, patient_id: int, report_id):
    with get_session() as s:
        q = (
            s.query(DataPoint.id, Report.report_date, Report.filename,
                    DataPoint.original_name, DataPoint.canonical_name, DataPoint.value,
                    DataPoint.unit, DataPoint.ref_low, DataPoint.ref_high,
                    DataPoint.is_disabled, DataPoint.is_corrected,
                    DataPoint.needs_review, DataPoint.review_reason,
                    DataPoint.confidence, DataPoint.value_raw,
                    DataPoint.result_date, DataPoint.column_label,
                    DataPoint.reference_raw, DataPoint.reference_unit,
                    DataPoint.reference_status, DataPoint.qualitative_value,
                    DataPoint.value_kind)
            .join(Report, DataPoint.report_id == Report.id)
            .filter(Report.patient_id == patient_id)
        )
        if report_id is not None:
            q = q.filter(DataPoint.report_id == report_id)
        return [
            MappingRow(*r)
            for r in q.order_by(DataPoint.canonical_name, measurement_date(),
                                DataPoint.id).all()
        ]


def mapping_rows(patient_id: int, report_id=None) -> list:
    """Rows of the Mapping tab (all reports, or one when `report_id` is given)."""
    return _mapping_rows(cache_token(), patient_id, report_id)


# ── Pending staged-extraction review queue (Mapping tab) ─────────────────────

@st.cache_data(max_entries=32, show_spinner=False)
def _review_entries(token, patient_id: int, report_id, status):
    """Pending extraction entries plus their pending, entry-linked findings.

    Both ownership columns are checked: a drifted denormalised patient id must
    not make a report readable through the wrong patient. The returned rows and
    nested finding rows are plain namedtuples, safe for ``st.cache_data``.
    """
    with get_session() as s:
        q = (
            s.query(ExtractionEntry, Report.filename, Report.report_date, Report.panel_type)
            .join(Report, ExtractionEntry.report_id == Report.id)
            .filter(
                ExtractionEntry.patient_id == patient_id,
                Report.patient_id == patient_id,
            )
        )
        if report_id is not None:
            q = q.filter(ExtractionEntry.report_id == report_id)
        if status is not None:
            q = q.filter(ExtractionEntry.review_status == status)
        entries = q.order_by(
            Report.report_date, Report.id, ExtractionEntry.page_idx,
            ExtractionEntry.position, ExtractionEntry.id,
        ).all()
        if not entries:
            return []
        entry_ids = [entry.id for entry, _filename, _date, _panel in entries]
        finding_rows = (
            s.query(DataQualityFinding)
            .filter(
                DataQualityFinding.patient_id == patient_id,
                # Legacy backfill can link a data_point finding to its entry
                # without changing target_type; include both representations.
                DataQualityFinding.extraction_entry_id.in_(entry_ids),
                DataQualityFinding.status == "pending",
            )
            .order_by(DataQualityFinding.id)
            .all()
        )
        findings_by_entry = {}
        for finding in finding_rows:
            findings_by_entry.setdefault(finding.extraction_entry_id, []).append(
                ReviewFindingRow(
                    finding.id, finding.category, finding.action, finding.source,
                    finding.source_page, finding.description, finding.params_json,
                    finding.biomarker,
                )
            )
        rows = []
        for entry, filename, report_date, panel_type in entries:
            rows.append(ReviewEntryRow(
                entry.id, entry.report_id, filename, report_date, panel_type,
                entry.entry_uid, entry.page_idx, entry.position, entry.column_index,
                entry.result_date, entry.column_label, entry.original_name,
                entry.canonical_name, entry.value_raw, entry.value, entry.unit,
                entry.ref_low, entry.ref_high, entry.confidence, entry.review_status,
                entry.review_reason, entry.activated_data_point_id,
                entry.reference_raw, entry.reference_unit, entry.reference_status,
                entry.qualitative_value, entry.value_kind,
                tuple(findings_by_entry.get(entry.id, [])),
            ))
        return rows


def review_entries(patient_id: int, report_id=None, status="pending") -> list:
    """ORM-free staged entries for one patient, optionally by report/status."""
    return _review_entries(cache_token(), patient_id, report_id, status)


# ── Measurements behind a data-quality finding (Mapping tab review) ──────────

@st.cache_data(max_entries=64, show_spinner=False)
def _finding_data_points(token, finding_id: int, patient_id: int):
    """The owned DataPoints a data-point finding points at, as plain rows.

    The Mapping tab shows these beside the source-page image so the user can
    compare the stored value against the scan (a finding that only says
    'unsicher' with no number gives the image nothing to be checked against),
    and edits them in place when the reading is wrong. Returns ORM-free
    ``FindingValueRow``s in the finding's own id order. Empty for a report- or
    registry-level finding (no data points), when the rows were since removed,
    or when ``patient_id`` is not the finding's owner.
    """
    with get_session() as s:
        f = _get_owned_data_quality_finding(s, finding_id, patient_id)
        if f is None or not f.data_point_ids:
            return []
        try:
            ids = json.loads(f.data_point_ids)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(ids, list):
            return []
        rows = []
        # Ownership-checked: a stale finding's reused id must not show (and
        # offer to edit) a row of another report or patient.
        for dp in _finding_data_points_owned(s, f, ids):
            rows.append(FindingValueRow(
                dp.id, dp.canonical_name, dp.original_name, dp.value, dp.unit,
                dp.ref_low, dp.ref_high, dp.result_date, dp.column_label,
                dp.value_raw, dp.reference_raw, dp.reference_unit, dp.reference_status,
                dp.qualitative_value, dp.value_kind,
            ))
        return rows


def finding_data_points(finding_id: int, patient_id: int) -> list:
    """Return measurements only when ``patient_id`` owns the finding."""
    return _finding_data_points(cache_token(), finding_id, patient_id)


# ── Report page images (for the Mapping tab's finding review) ─────────────────

@st.cache_data(max_entries=16, show_spinner=False)
def _report_page_image(report_id: int, filename: str, page: int,
                       file_hash: str, patient_id: int,
                       file_token: str | None = None) -> str | None:
    """Render ONE page of a report PDF as base64 JPEG, or None when unavailable.

    The cache identity is the immutable report content (``file_hash``), its
    owner, and the on-disk file token, not just its numeric rowid. SQLite may
    reuse a deleted report id, and an uploaded file may be replaced under the
    same filename without changing the database hash; without all of these in
    the key, one patient's cached scan could be served to another patient or a
    replaced scan could remain stale. Unrelated database writes deliberately do
    not invalidate this content-addressed cache. ``page`` is 1-based. Returns
    None when the file is gone or the page number is out of range.
    """
    from pdf_processor import pdf_to_base64_jpeg
    path = Path(config.REPORTS_DIR) / filename
    if not path.exists():
        return None
    try:
        pages = pdf_to_base64_jpeg(path, dpi=150)
    except Exception:
        return None
    if page < 1 or page > len(pages):
        return None
    return pages[page - 1]


def report_page_image(report_id: int, filename: str, page: int,
                      patient_id: int | None = None) -> str | None:
    """Return a page image only for the current report owned by ``patient_id``.

    Ownership is mandatory: an unscoped caller fails closed rather than being
    able to render a reused report id belonging to another patient. The
    ownership, database content, and on-disk content checks happen before
    consulting the cache. This also fails closed when a stale fragment names a
    deleted report or when a reused numeric id now belongs to a different
    patient/document.
    """
    if patient_id is None:
        return None
    with get_session() as session:
        report = session.query(Report).filter(
            Report.id == report_id, Report.filename == filename,
            Report.patient_id == patient_id).first()
        if report is None:
            return None
        current_hash = report.file_hash
        current_patient_id = report.patient_id

    # The database hash identifies the extracted report, but a PDF can be
    # replaced on disk without a corresponding database write. Hash the actual
    # file as part of the cache identity so such a replacement cannot reuse a
    # previously rendered image. This is cheaper than rendering and does not
    # invalidate the cache for unrelated database commits.
    from pdf_processor import file_hash as disk_file_hash
    try:
        file_token = disk_file_hash(Path(config.REPORTS_DIR) / filename)
    except OSError:
        return None
    return _report_page_image(
        report_id, filename, page, current_hash, current_patient_id, file_token)


# ── Risk flags ────────────────────────────────────────────────────────────────

@st.cache_data(max_entries=32, show_spinner=False)
def _risk_flags(token, patient_id: int):
    with get_session() as s:
        return [
            RiskRow(rf.rank, rf.severity, rf.category, rf.description, rf.explanation,
                    rdate, cname)
            for rf, rdate, cname in s.query(
                RiskFlag, measurement_date().label("report_date"),
                DataPoint.canonical_name
            )
            .join(Report, RiskFlag.report_id == Report.id)
            .outerjoin(DataPoint, RiskFlag.data_point_id == DataPoint.id)
            .filter(Report.patient_id == patient_id)
            .order_by(RiskFlag.rank.asc().nullslast(), RiskFlag.severity.desc())
            .all()
        ]


def risk_flags(patient_id: int) -> list:
    """All risk flags of a patient, ranked (Risks tab and Overview counters)."""
    return _risk_flags(cache_token(), patient_id)


# ── LLM job timestamps ────────────────────────────────────────────────────────

@st.cache_data(max_entries=32, show_spinner=False)
def _risk_flags_updated_at(token, patient_id: int):
    with get_session() as s:
        return (
            s.query(func.max(LlmJob.finished_at))
            .filter(
                LlmJob.patient_id == patient_id,
                LlmJob.kind.in_(["refresh_risks", "process_pdfs", "reprocess_pdfs"]),
                # A "partial" extraction job still refreshed the flags for
                # everything it did process — as truthful a timestamp as a
                # clean run (the result text names what failed).
                LlmJob.status.in_(["done", "partial"]),
            )
            .scalar()
        )


def risk_flags_updated_at(patient_id: int):
    """Newest time this patient's risk flags were (re)computed, or None.

    Extraction jobs refresh the flags automatically after processing, so a
    finished process_pdfs/reprocess_pdfs job is as truthful a timestamp as an
    explicit refresh — not only the refresh button counts.
    """
    return _risk_flags_updated_at(cache_token(), patient_id)
