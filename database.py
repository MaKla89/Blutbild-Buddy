from collections import namedtuple
from datetime import datetime, timezone
import difflib
import json
import logging
from pathlib import Path
import re

from sqlalchemy import (
    create_engine, event, Column, Integer, Float, String, Text, DateTime,
    ForeignKey, Boolean, inspect, text, func, select, UniqueConstraint,
)
from sqlalchemy.orm import (
    declarative_base, relationship, sessionmaker, Session as SASession,
)
from sqlalchemy.exc import IntegrityError

import config as _config
from schemas import (
    canonical_qualitative_value, is_qualitative_reference, is_scale_reading,
    looks_like_range, parse_measurement_result,
    parse_number, qualitative_result_is_abnormal, reference_bounds_error,
    parse_range_parts,
)

_logger = logging.getLogger(__name__)

_base = declarative_base()
_engine = None
_SessionLocal = None
# Monotonic counter bumped on EVERY commit made through any ORM Session in this
# process (UI code and LLM job workers alike). The UI caches read-only query
# results keyed on it, so a cached result is dropped as soon as anything writes.
# Single-process app → reliable; a second app instance writing to the same file
# is additionally covered by SQLite's PRAGMA data_version (see ui.helpers).
_commit_version = 0


@event.listens_for(SASession, "after_commit")
def _bump_commit_version(_session):
    global _commit_version
    _commit_version += 1


def commit_version() -> int:
    """Current in-process commit counter (see _commit_version)."""
    return _commit_version


def data_version() -> int:
    """SQLite ``PRAGMA data_version`` — changes when ANOTHER connection writes
    the file (see ui.queries.cache_token for why it is combined with
    commit_version()). Runs on a raw pooled connection on purpose: the value
    is a single integer, and every cached UI query read used to pay for a full
    ORM Session (identity map, transaction bookkeeping) just to read it.
    """
    with _ensure_engine().connect() as conn:
        return conn.execute(text("PRAGMA data_version")).scalar()
# DB path the current engine was created for. Streamlit re-executes app.py
# (and thus init_db()) on every rerun; when the path is unchanged we can skip
# engine recreation and all migration checks entirely.
_engine_db_path = None


def _ensure_engine():
    """Ensure the SQLAlchemy engine is created once and reused."""
    global _engine
    if _engine is None:
        from sqlalchemy import event

        _engine = create_engine(f"sqlite:///{_config.DB_PATH}", echo=False, connect_args={"check_same_thread": False})

        @event.listens_for(_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return _engine


def _ensure_session_local():
    """Ensure the sessionmaker is bound to the shared engine."""
    global _SessionLocal
    engine = _ensure_engine()
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=engine)
    return _SessionLocal


def normalize_patient_name(raw: str) -> str:
    """Normalize a patient name to 'LastName, FirstName' canonical form.

    Heuristic: the LAST whitespace-separated word is the surname and
    everything before it is the first name (PDFs frequently list names as
    "First Last" or "First L."). A name that already contains a comma is
    treated as "Last, First" and left in that order.

    Examples:
      'Doe J.'  → 'J., Doe'    (last word "J." = surname)
      'J. Doe'  → 'Doe, J.'
      'J., Doe' → 'J., Doe'    (already Last, First)
      'Doe_J.'  → 'J., Doe'    (underscore → space)
      'Doe J'   → 'J, Doe'
    """
    if not raw:
        return raw

    # Replace underscores with spaces
    name = raw.replace("_", " ")

    # Replace non-breaking spaces and collapse multiple spaces
    name = re.sub(r"\s+", " ", name).strip()
    # Degenerate input such as '_', whitespace, or punctuation-only text has
    # no patient identity. Return an empty normalized value rather than
    # indexing an empty parts list or creating a meaningless name.
    if not any(char.isalnum() for char in name):
        return ""

    # Already in "Last, First" format (contains a comma)
    if "," in name:
        parts = [p.strip() for p in name.split(",", 1)]
        last_name = parts[0] if parts else ""
        first_name = parts[1] if len(parts) > 1 else ""
        return f"{last_name}, {first_name}".strip()

    # Split by space — last word is last name, rest is first name
    parts = name.split()
    if not parts:
        return ""
    if len(parts) == 1:
        return f"{parts[0]}, "
    if len(parts) == 2:
        return f"{parts[1]}, {parts[0]}"
    # More than 2 words: last word = last name, rest = first name
    return f"{parts[-1]}, {' '.join(parts[:-1])}"


def _get_engine():
    """Return the shared engine instance. Created once, reused."""
    return _ensure_engine()


def _get_session_local():
    """Return the shared sessionmaker. Created once, reused."""
    return _ensure_session_local()


Base = _base


class Patient(Base):
    __tablename__ = "patients"

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, index=True)
    name_normalized = Column(String(255), nullable=False, index=True, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    favorites = Column(Text, nullable=True)
    # Demographics feed the LLM prompts: reference ranges are age- and
    # sex-dependent, and "overall health" reasoning is impossible without them.
    birth_date = Column(DateTime, nullable=True)
    sex = Column(String(10), nullable=True)  # "m" | "f" | "d" | None
    # Free-text clinical context (conditions, medication, symptoms) — optional,
    # user-maintained, injected verbatim into summary/interpretation prompts.
    clinical_context = Column(Text, nullable=True)
    # General measurements, stored per patient. Units are fixed by the UI and
    # prompt context: weight in kilograms, height in centimetres.
    weight = Column(Float, nullable=True)
    height = Column(Float, nullable=True)

    reports = relationship("Report", back_populates="patient", cascade="all, delete-orphan")
    # Deleting a patient also drops its saved chat conversations (and their
    # messages) — chats are patient data, not shared objects.
    chat_conversations = relationship(
        "ChatConversation", back_populates="patient", cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<Patient {self.id}: {self.name}>"


class Report(Base):
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    filename = Column(String(500), nullable=False)
    file_hash = Column(String(64), nullable=False, unique=True)
    report_date = Column(DateTime, nullable=True)
    panel_type = Column(String(255), nullable=True)
    raw_text = Column(Text, nullable=True)
    # JSON list of the extra measurement series this report carries, i.e. the
    # result columns whose header was a date and which therefore have their own
    # ``DataPoint.result_date``. A plain single-column report has none, so this
    # stays null — the Reports tab uses it to show a "N Messreihen" badge.
    result_dates = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    patient = relationship("Patient", back_populates="reports")
    data_points = relationship("DataPoint", back_populates="report", cascade="all, delete-orphan")
    risk_flags = relationship("RiskFlag", back_populates="report", cascade="all, delete-orphan")
    artifacts = relationship("ReportArtifact", back_populates="report", cascade="all, delete-orphan")
    # Phase 3 review records go with their report on an ORM delete (bulk
    # deletes — reprocess, delete_patient — remove them explicitly instead).
    extraction_entries = relationship(
        "ExtractionEntry", back_populates="report", cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<Report {self.id}: {self.filename}>"


class DataPoint(Base):
    __tablename__ = "data_points"

    id = Column(Integer, primary_key=True)
    report_id = Column(Integer, ForeignKey("reports.id"), nullable=False)
    canonical_name = Column(String(255), nullable=False, index=True)
    original_name = Column(String(255), nullable=True)
    value = Column(Float, nullable=True)
    unit = Column(String(100), nullable=True)
    ref_low = Column(Float, nullable=True)
    ref_high = Column(Float, nullable=True)
    is_abnormal = Column(Boolean, default=False)
    # Which measurement series this value belongs to when ONE report printed
    # several result columns (e.g. two draw dates on one page). Null for the
    # common single-column report, so existing data and every single-series
    # consumer keep working unchanged. Without it, two values of the same marker
    # in one report collapse into each other in the All-Values matrix (the
    # (marker, unit, date) key is overwritten) and one measurement is lost.
    result_date = Column(DateTime, nullable=True)
    # The printed header of the result column this value came from
    # ("02.05.2024", "lying", …) — kept verbatim so the user can always tell
    # which column a value was read from, even when the header is not a date.
    column_label = Column(String(120), nullable=True)
    # The declared result-column index from the extraction layout. This is
    # nullable for legacy/single-column rows, but unlike a date or label it
    # distinguishes parallel columns whose headers happen to be identical.
    column_index = Column(Integer, nullable=True)
    # Disabled values are excluded from all charts and LLM analyses
    # (e.g. measurements distorted by medical procedures).
    is_disabled = Column(Boolean, default=False)
    # The user hand-corrected this row (value / unit / reference range). Set by
    # ``update_data_point`` and honoured by the extraction pipeline: a reprocess
    # re-applies the correction instead of letting a fresh LLM reading overwrite
    # it, and the second-pass auditor stops proposing fixes for it. Without this
    # flag, a manual correction is silently destroyed by the next reprocess.
    is_corrected = Column(Boolean, default=False)
    # Stable identity of the extraction entry this row came from, formatted
    # ``{report_id}:{page_index}:{entry_position}``. The verify auditor and any
    # future review pass map their per-entry results back to stored rows by
    # THIS id instead of trusting insertion order (the positional slice the
    # auditor used broke whenever an entry produced no row). Null for rows
    # extracted before the column-aware pipeline stored entry identities.
    entry_uid = Column(String(120), nullable=True, index=True)
    # Quarantine flag: a deterministic extraction check (duplicate column
    # assignment, unassignable series, malformed value, low confidence, a
    # crashed validator) could not clear this row, so it is held OUT of every
    # chart, risk analysis, summary, chat context and export until the user
    # reviews it (accepting/dismissing the finding, or hand-editing the row,
    # clears it). Distinct from ``is_disabled`` — that is the user's own
    # exclusion toggle, this one is the pipeline's and always has a pending
    # finding pointing at it.
    needs_review = Column(Boolean, default=False, nullable=False)
    # Short machine key naming WHY the row is quarantined ("duplicate_series",
    # "missing_column_index", "undeclared_layout", "malformed_value",
    # "low_confidence", "validator_error") — shown in the Mapping tab badge.
    review_reason = Column(String(60), nullable=True)
    # The model's self-reported confidence (0..1) that THIS value came from the
    # right cell, kept verbatim from the extraction entry. NULL means the model
    # did not report one — an honest "unknown", NOT a clean read: confidence is
    # opt-in, so absence carries no information either way. Persisted so the
    # Mapping tab can show the number beside the source page and a later review
    # pass can rank rows without re-parsing Report.raw_text.
    confidence = Column(Float, nullable=True)
    # The value exactly as the model printed it, before numeric coercion
    # ("13,18", "13.18.5", "negativ"). Kept so a review shows the SAME text the
    # scan shows beside the parsed number — and so a malformed reading stays
    # recoverable after the row is re-saved.
    value_raw = Column(String(120), nullable=True)
    # Canonical qualitative result (for example "positive" or "negative").
    # value remains NULL for this representation; value_raw keeps the verbatim
    # printed/entered text for audit and review.
    qualitative_value = Column(String(120), nullable=True)
    # numeric | qualitative | missing | invalid. NULL on legacy rows is
    # backfilled once; numeric queries can continue to use value IS NOT NULL.
    value_kind = Column(String(20), nullable=True)
    # Printed reference metadata is kept separately from the numeric bounds:
    # bounds may be converted to the measurement unit, while these fields retain
    # exactly what the report said (including qualitative/unparseable text).
    reference_raw = Column(Text, nullable=True)
    reference_unit = Column(String(100), nullable=True)
    reference_status = Column(String(20), nullable=True)

    report = relationship("Report", back_populates="data_points")
    risk_flags = relationship("RiskFlag", back_populates="data_point", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<DataPoint {self.canonical_name}: {self.value} {self.unit}>"


def measurement_date():
    """Return the effective date of a measurement as a SQL expression.

    A report can contain several result series, each with its own
    ``DataPoint.result_date``.  Ordinary single-column reports leave it NULL
    and use ``Report.report_date``.  Keeping this rule in one place prevents
    charts, Chat context and background analyses from disagreeing about which
    date identifies a measurement.  A NULL result means that the value has no
    timestamp at all and must not be placed in a dated view.
    """
    return func.coalesce(DataPoint.result_date, Report.report_date)


class RiskFlag(Base):
    __tablename__ = "risk_flags"

    id = Column(Integer, primary_key=True)
    report_id = Column(Integer, ForeignKey("reports.id"), nullable=False)
    data_point_id = Column(Integer, ForeignKey("data_points.id"), nullable=True)
    # Stable identity for narrative artifact flags. NULL on legacy flags and on
    # non-artifact flags; never use report_id alone to delete these rows.
    artifact_id = Column(Integer, ForeignKey("report_artifacts.id"), nullable=True, index=True)
    category = Column(String(50), nullable=False)  # out-of-range, trending, volatility, missing
    severity = Column(Integer, default=1)  # 1=info, 2=warning, 3=critical
    criticality_score = Column(Float, nullable=True)  # legacy — no longer written, kept for old DBs
    rank = Column(Integer, nullable=True)  # LLM-assigned urgency rank (1 = most urgent)
    description = Column(Text, nullable=False)
    explanation = Column(Text, nullable=True)

    report = relationship("Report", back_populates="risk_flags")
    data_point = relationship("DataPoint", back_populates="risk_flags")

    def __repr__(self):
        return f"<RiskFlag {self.category} severity={self.severity}>"


class ReportArtifact(Base):
    """A non-biomarker artifact extracted from a report's written text.

    Qualitative results ("Urinkultur negativ"), clinical observations,
    conditions or general health insights that carry no numeric value and
    therefore do not fit the DataPoint model. Each artifact is tied to the
    report it came from (so its date/provenance are the report's) and can be
    individually disabled — disabled artifacts are excluded from every LLM
    analysis (summary, risk assessment, chat), exactly like disabled values.

    ``category`` is a free-form label from the extractor
    ("qualitative_result", "clinical_observation", "condition", ...).
    ``source_excerpt`` / ``source_page`` preserve the report wording the
    artifact was derived from, so the user can verify it and the LLM can see
    the original phrasing rather than only a paraphrase.
    """
    __tablename__ = "report_artifacts"

    id = Column(Integer, primary_key=True)
    report_id = Column(Integer, ForeignKey("reports.id"), nullable=False)
    category = Column(String(60), nullable=False)
    text = Column(Text, nullable=False)
    source_excerpt = Column(Text, nullable=True)
    source_page = Column(Integer, nullable=True)
    # Disabled artifacts are excluded from all LLM analyses (same rule as
    # DataPoint.is_disabled for measurements).
    is_disabled = Column(Boolean, default=False, nullable=False)
    # Staged extraction quarantines narrative findings until a person enables
    # them. This is deliberately separate from the manual disable toggle:
    # reprocessing must not turn an old staged quarantine into a user choice.
    needs_review = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    report = relationship("Report", back_populates="artifacts")

    def __repr__(self):
        return f"<ReportArtifact {self.category}: {self.text[:30]}>"


class CustomBiomarker(Base):
    __tablename__ = "custom_biomarkers"

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True, index=True)

    def __repr__(self):
        return f"<CustomBiomarker {self.name}>"


class PatientSummary(Base):
    __tablename__ = "patient_summaries"

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    report_id = Column(Integer, ForeignKey("reports.id"), nullable=True)
    summary_text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<PatientSummary patient_id={self.patient_id} created_at={self.created_at}>"

class BiomarkerInfo(Base):
    __tablename__ = "biomarker_infos"

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    canonical_name = Column(String(255), nullable=False, index=True)
    # NULL preserves legacy marker-level text. New generated text is unit-scoped.
    unit = Column(String(100), nullable=True, index=True)
    # Legacy description copy; new general explanations live in
    # BiomarkerExplanation and are shared globally. Reads prefer that table.
    description = Column(Text, nullable=True)
    interpretation = Column(Text, nullable=True)  # Patient-specific interpretation from LLM
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<BiomarkerInfo patient_id={self.patient_id} name={self.canonical_name}>"


class BiomarkerExplanation(Base):
    """General, patient-independent explanation of a biomarker.

    Explanations describe what a marker measures and what abnormal values can
    mean. They do not contain measurements or a patient profile, so one row can
    be shared by every patient. Interpretations deliberately remain on
    ``BiomarkerInfo``, which is keyed by patient.
    """

    __tablename__ = "biomarker_explanations"

    id = Column(Integer, primary_key=True)
    canonical_name = Column(String(255), nullable=False, index=True)
    # NULL is the legacy marker-level scope; otherwise this is the unit/variant
    # for which the explanation was generated.
    unit = Column(String(100), nullable=True, index=True)
    description = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def __repr__(self):
        return f"<BiomarkerExplanation name={self.canonical_name} unit={self.unit}>"


# A read-only, detached view used when a patient's interpretation and the
# shared explanation live in different tables. It keeps the old
# ``get_biomarker_info(...).description/.interpretation`` UI contract without
# returning an ORM object owned by another patient's row.
BiomarkerInfoView = namedtuple(
    "BiomarkerInfoView",
    "id patient_id canonical_name unit description interpretation created_at",
)


class BiomarkerRegistry(Base):
    """Active biomarker registry — the single source of truth at runtime.

    Seeded from config._CANONICAL_BIOMARKERS on init (fresh installs and
    new baseline entries), then mutable: accepted LLM validation proposals
    and manual edits update rows here instead of touching config.py or
    historical data_points.
    """
    __tablename__ = "biomarker_registry"

    id = Column(Integer, primary_key=True)
    canonical_name = Column(String(255), nullable=False, unique=True, index=True)
    units = Column(Text, nullable=False, default="[]")  # JSON list of str
    aliases = Column(Text, nullable=False, default="[]")  # JSON list of str
    ref_low = Column(Float, nullable=True)
    ref_high = Column(Float, nullable=True)
    ref_unit = Column(String(100), nullable=True)
    source = Column(String(50), nullable=False, default="seed")  # seed | llm_accepted | manual
    updated_at = Column(DateTime, nullable=True)

    def __repr__(self):
        return f"<BiomarkerRegistry {self.canonical_name}>"


# A NULL patient_id is safe to share only for kinds that genuinely operate
# without patient data. All other NULL rows are legacy/unresolved: they must
# not be shown to, or cleared by, an arbitrary patient's UI.
APP_LEVEL_JOB_KINDS = frozenset({"test_connection"})


class LlmJob(Base):
    """A background LLM job (see llm_jobs.py).

    Jobs run in worker threads OUTSIDE the Streamlit script lifecycle, so a
    page refresh or close never loses progress. Status/progress/result are
    persisted here; the UI polls this table via an auto-refreshing fragment.
    """
    __tablename__ = "llm_jobs"

    id = Column(Integer, primary_key=True)
    kind = Column(String(50), nullable=False, index=True)  # process_pdfs | refresh_risks | ...
    label = Column(String(255), nullable=False)  # human-readable description (translated at submit time)
    # The patient a job belongs to, denormalised out of ``params_json`` at submit
    # time. Every patient-scoped kind MUST set it: the LLM-Jobs tab filters on it
    # so one patient never sees (or clears) another patient's job history, and the
    # kind lock is keyed by (kind, patient_id) so patient A's run cannot block
    # patient B's button. NULL only for genuinely app-level kinds
    # (test_connection) and legacy rows.
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=True, index=True)
    status = Column(String(20), nullable=False, default="pending", index=True)  # pending|running|done|error|interrupted
    progress_current = Column(Integer, nullable=True)
    progress_total = Column(Integer, nullable=True)
    progress_message = Column(Text, nullable=True)  # human-readable current step (translated at update time)
    params_json = Column(Text, nullable=True)  # job parameters (JSON): patient_id, patient name, ...
    result_text = Column(Text, nullable=True)  # translated summary on success
    error = Column(Text, nullable=True)
    aborted = Column(Boolean, nullable=False, default=False)  # user-initiated abort (LLM-Jobs tab)
    config_json = Column(Text, nullable=True)  # LLM/render settings snapshot (JSON) captured at submit time
    created_at = Column(DateTime, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)

    def __repr__(self):
        return f"<LlmJob {self.id} {self.kind} {self.status}>"


class PendingUpload(Base):
    """An uploaded PDF that is waiting to be processed, bound to one patient.

    Before this table existed, an upload landed in the shared ``reports_input/``
    folder with no owner, and the patient was only decided later by reading the
    name off the PDF. That meant every patient's Reports tab listed every other
    patient's pending uploads, and "Alle PDFs verarbeiten" could hand another
    patient's document to whichever name the LLM happened to read. A pending
    upload now carries its ``patient_id`` from the moment it is saved, so the
    file list a patient sees is exactly their own, and extraction assigns to the
    patient who uploaded it instead of guessing.

    The row is removed once the PDF is extracted; a failed extraction keeps it so
    the upload is retried on the next run.
    """
    __tablename__ = "pending_uploads"

    id = Column(Integer, primary_key=True)
    filename = Column(String(500), nullable=False, unique=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<PendingUpload {self.filename} patient={self.patient_id}>"


class DataQualityFinding(Base):
    """One finding from the data-quality check (see llm_client.run_biomarker_quality_check / run_duplicate_check).

    Unlike LLM registry suggestions (stored per patient+biomarker in
    BiomarkerInfo), a quality finding may target individual DATA POINTS as
    well as registry rows, so it lives in its own table. Each finding carries
    a machine-applicable fix (action + params) that the user can accept from
    the mapping tab; apply_data_quality_finding() validates and executes it.

    status: pending | applied | dismissed
    """
    __tablename__ = "data_quality_findings"

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)  # run context (the check runs per selected patient)
    category = Column(String(50), nullable=False)  # ref_range | unit | name | merge | value | missing
    target_type = Column(String(20), nullable=False)  # registry | data_point
    biomarker = Column(String(255), nullable=False)  # canonical name the finding is about
    report_id = Column(Integer, ForeignKey("reports.id"), nullable=True)  # set for data_point findings
    data_point_ids = Column(Text, nullable=True)  # JSON list of DataPoint ids (data_point findings)
    # Which page of the report the affected entries came from (1-based). Set by
    # the extraction/verify producers so the Mapping tab can show the source
    # page image beside the finding — the user eyeballs the actual cell instead
    # of guessing which column was misread. NULL for the on-demand check (which
    # reasons over stored data, not a page) and for report-level findings.
    source_page = Column(Integer, nullable=True)
    # Links the finding to the Phase 3 review entry it concerns (set when the
    # finding targets exactly one extraction entry; NULL otherwise). The
    # Mapping tab uses it to show raw + parsed values beside the finding
    # instead of only the activated data point.
    extraction_entry_id = Column(Integer, ForeignKey("extraction_entries.id"), nullable=True, index=True)
    description = Column(Text, nullable=False)  # human-readable explanation (translated at creation)
    action = Column(String(50), nullable=True)  # machine-applicable fix, e.g. set_ref_range | set_unit | disable_value | registry_ref_range | ...
    params_json = Column(Text, nullable=True)  # JSON params for the fix (e.g. {"low":..,"high":..,"unit":..})
    # Who produced the finding: "check" = the on-demand data-quality check,
    # "extraction" = the deterministic column-confusion guards inside
    # process_new_pdfs. The check re-run clears a patient's findings before
    # storing fresh ones, and must NOT wipe findings that extraction created —
    # they belong to a report, not to that check.
    source = Column(String(20), nullable=False, default="check")
    status = Column(String(20), nullable=False, default="pending", index=True)  # pending|applied|dismissed
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<DataQualityFinding {self.id} {self.category}/{self.target_type} {self.status}>"


class ExtractionEntry(Base):
    """One extracted lab entry in the Phase 3 staged-review pipeline.

    Phase 2 stores the review seed on the active DataPoint itself
    (``entry_uid`` / ``needs_review`` / ``confidence`` / ``value_raw``).
    Phase 3 moves extraction into a staging area: every extracted entry gets
    ITS OWN row here with a stable identity, the raw and parsed reading, the
    source location and a review status. Nothing becomes an active DataPoint
    until the user confirms it (steps 3.2/3.3); pending and rejected entries
    are excluded from every chart, risk analysis, summary, chat and export.

    ``review_status``:
      pending   — extracted, awaiting the user's Confirm / Correct / Reject
      confirmed — user confirmed the reading (active DataPoint linked)
      corrected — user corrected the reading, then confirmed
      rejected  — user rejected the reading (no active DataPoint)
      legacy    — active measurement that was never individually confirmed by
                  the user: either migrated from a pre-Phase-3 DataPoint or
                  projected by ``backfill_extraction_entries`` for a
                  pipeline-activated row

    ``entry_uid`` is the same stable identity Phase 2 put on DataPoint
    (``{report_id}:{page_index}:{entry_position}``); rows without one get a
    synthetic ``{report_id}:dp:{data_point_id}`` id. The pair
    (report_id, entry_uid) is unique.

    ``activated_data_point_id`` links the entry to the measurement it
    produced — NULL while the entry is still pending or was rejected.
    ``DataQualityFinding.extraction_entry_id`` links a finding to the entry
    it concerns.
    """
    __tablename__ = "extraction_entries"
    __table_args__ = (
        UniqueConstraint("report_id", "entry_uid", name="uq_extraction_entry_uid"),
    )

    id = Column(Integer, primary_key=True)
    # Every write is patient-scoped, like every other patient-keyed table
    # (merge/delete handle this table explicitly; SQLite does not enforce FKs).
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    report_id = Column(Integer, ForeignKey("reports.id"), nullable=False, index=True)
    # Stable identity — see the class docstring for the format.
    entry_uid = Column(String(120), nullable=False, index=True)
    # Source location: 0-based page index + entry position within that page.
    # NULL for legacy rows whose identity predates the column-aware pipeline.
    page_idx = Column(Integer, nullable=True)
    position = Column(Integer, nullable=True)
    # Which measurement series the entry belongs to (multi-column reports).
    column_index = Column(Integer, nullable=True)
    result_date = Column(DateTime, nullable=True)
    column_label = Column(String(120), nullable=True)
    # Verbatim PDF spelling + resolved canonical name (NULL until resolved).
    original_name = Column(String(255), nullable=True)
    canonical_name = Column(String(255), nullable=True, index=True)
    # Raw reading exactly as printed + the parsed values.
    value_raw = Column(String(120), nullable=True)
    value = Column(Float, nullable=True)
    # Canonical qualitative result and explicit state for staged review.
    qualitative_value = Column(String(120), nullable=True)
    value_kind = Column(String(20), nullable=True)
    unit = Column(String(100), nullable=True)
    ref_low = Column(Float, nullable=True)
    ref_high = Column(Float, nullable=True)
    reference_raw = Column(Text, nullable=True)
    reference_unit = Column(String(100), nullable=True)
    reference_status = Column(String(20), nullable=True)
    # The model's self-reported confidence (0..1); NULL = unknown, NOT clean.
    confidence = Column(Float, nullable=True)
    # pending | confirmed | corrected | rejected | legacy — see docstring.
    review_status = Column(String(20), nullable=False, default="pending", index=True)
    # Short machine key naming why the entry is pending ("low_confidence",
    # "malformed_value", …) — carried over from DataPoint.review_reason.
    review_reason = Column(String(60), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    # The activated measurement this entry produced (NULL while pending or
    # rejected). ORM deletes of a report cascade to its entries; bulk deletes
    # (reprocess, delete_patient) remove them explicitly.
    activated_data_point_id = Column(Integer, ForeignKey("data_points.id"), nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    report = relationship("Report", back_populates="extraction_entries")
    activated_data_point = relationship("DataPoint")

    def __repr__(self):
        return f"<ExtractionEntry {self.entry_uid} {self.review_status}>"


class ChatConversation(Base):
    """A saved chat conversation with the patient's data (see ui/tabs/chat.py).

    Chats live in the DB rather than in ``st.session_state`` so a conversation
    survives a page refresh (F5), a Streamlit restart, and tab switches — and
    so a patient can keep several conversations, like any mainstream chat UI.
    The pending LLM answer is NOT stored here: it runs as an ``LlmJob``
    (kind ``chat_answer``) whose ``result_text`` the tab adopts once finished,
    which is what makes an in-flight answer survive a refresh too.
    """
    __tablename__ = "chat_conversations"

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    title = Column(String(255), nullable=False, default="")  # first question, truncated
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, index=True)  # last message — list order

    patient = relationship("Patient", back_populates="chat_conversations")
    messages = relationship(
        "ChatMessage", back_populates="conversation",
        cascade="all, delete-orphan", order_by="ChatMessage.id",
    )

    def __repr__(self):
        return f"<ChatConversation {self.id} patient={self.patient_id}>"


class ChatMessage(Base):
    """One turn of a ChatConversation, in insertion order (``id`` ascending).

    ``role`` is "user" or "assistant". An assistant row is written only once
    the answer is available — an unanswered question stays a lone user row and
    is surfaced as "no answer" in the UI (mirrors the old inline error).

    ``(conversation_id, job_id)`` is unique — SQLite treats NULL as distinct,
    so the many job-less user rows are unaffected — which means two sessions
    polling the same finished answer can never insert the turn twice.
    """
    __tablename__ = "chat_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "job_id", name="uq_chat_messages_job"),
    )

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id"), nullable=False, index=True)
    role = Column(String(20), nullable=False)  # user | assistant
    content = Column(Text, nullable=False)
    # The LlmJob that produced this answer — lets the tab detect an answer that
    # arrived while the user was on another tab and adopt it into this row.
    job_id = Column(Integer, nullable=True)
    # Regeneration keeps the old row for audit/idempotence but hides it once a
    # replacement answer is adopted.  replaces_job_id also suppresses a stale
    # old job even when that old answer was never adopted before regeneration.
    superseded_at = Column(DateTime, nullable=True)
    superseded_by_job_id = Column(Integer, nullable=True)
    replaces_job_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    conversation = relationship("ChatConversation", back_populates="messages")

    def __repr__(self):
        return f"<ChatMessage {self.id} {self.role}>"


def init_db():
    """Create tables, run migrations, and seed the biomarker registry.

    Idempotent and cheap on repeat calls: when the engine already points at
    the same DB file (the normal case — Streamlit re-executes app.py, which
    calls init_db(), on every rerun), all work is skipped. A path change
    (tests create several temp DBs per process) forces a full re-init.
    """
    global _engine, _SessionLocal, _engine_db_path
    db_path = str(_config.DB_PATH)
    if _engine is not None and _engine_db_path == db_path:
        return
    _engine = None
    _SessionLocal = None
    engine = _ensure_engine()
    _engine_db_path = db_path
    Base.metadata.create_all(engine)
    # This migration uses raw SQL only and runs before any ORM backfill: old
    # databases do not yet have these columns, while the models do.
    _migrate_reference_metadata(engine)
    _migrate_qualitative_results(engine)
    _migrate_risk_flags_explanation(engine)
    _migrate_risk_flags_criticality_score(engine)
    _migrate_risk_flags_rank(engine)
    _migrate_patient_favorites(engine)
    _migrate_custom_biomarkers(engine)
    _migrate_patient_summaries(engine)
    _migrate_biomarker_infos(engine)
    _migrate_data_point_disabled(engine)
    _migrate_biomarker_registry(engine)
    _migrate_llm_jobs(engine)
    _migrate_data_quality_findings(engine)
    _migrate_fix_implausible_ref_ranges(engine)
    _migrate_patient_demographics(engine)
    _migrate_clean_unit_whitespace(engine)
    _migrate_unit_notation_cleanup(engine)
    _migrate_chat_conversations(engine)
    _migrate_chat_message_supersession(engine)
    _migrate_report_artifacts(engine)
    _migrate_risk_flags_artifact_id(engine)
    _migrate_data_point_result_columns(engine)
    _migrate_patient_scoped_jobs(engine)
    _migrate_legacy_job_ownership(engine)
    _migrate_data_point_corrected(engine)
    _migrate_biomarker_info_unit(engine)
    _migrate_biomarker_explanations(engine)
    _migrate_data_point_review(engine)
    _migrate_extraction_entries(engine)
    _backfill_qualitative_results()
    _backfill_data_point_column_indices()
    # Invalidate the registry cache — init_db() may have pointed the engine
    # at a different DB file (tests create several temp DBs per process).
    _registry_cache_invalidate()


def _backfill_data_point_column_indices():
    """Recover declared column indices only from an exact existing entry link.

    Older active rows have dates/labels but no declared index. A review entry
    with the same activated DataPoint id, or the same report/entry-uid pair,
    is an exact identity link and is therefore safe to copy. Position, value,
    and marker order are deliberately not used: those can change on reprocess.
    """
    session = _get_session_local()()
    try:
        entries = session.query(ExtractionEntry).all()
        changed = False
        for dp in session.query(DataPoint).all():
            if dp.column_index is not None:
                continue
            candidates = [
                entry for entry in entries
                if entry.activated_data_point_id == dp.id
            ]
            if len(candidates) != 1 and dp.entry_uid:
                candidates = [
                    entry for entry in entries
                    if entry.report_id == dp.report_id
                    and entry.entry_uid == dp.entry_uid
                ]
            if len(candidates) == 1 and candidates[0].column_index is not None:
                dp.column_index = candidates[0].column_index
                changed = True
        if changed:
            session.commit()
    except Exception:
        session.rollback()
        _logger.exception("Could not backfill DataPoint column indices")
    finally:
        session.close()


def _migrate_qualitative_results(engine):
    """Add qualitative result columns to databases created by older versions.

    This runs with raw SQL before ORM backfills because the mapped models now
    contain the columns.  Fresh databases already have them through
    ``Base.metadata.create_all``; an extraction_entries table created later by
    its own migration also contains them.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.connect() as conn:
        for table in ("data_points", "extraction_entries"):
            if table not in tables:
                continue
            columns = {c["name"] for c in inspector.get_columns(table)}
            if "qualitative_value" not in columns:
                conn.execute(text(
                    f"ALTER TABLE {table} ADD COLUMN qualitative_value VARCHAR(120)"))
            if "value_kind" not in columns:
                conn.execute(text(
                    f"ALTER TABLE {table} ADD COLUMN value_kind VARCHAR(20)"))
        conn.commit()


def _backfill_qualitative_results():
    """Derive result state for legacy rows without changing their raw text."""
    session = _get_session_local()()
    try:
        for model in (DataPoint, ExtractionEntry):
            for row in session.query(model).all():
                if (row.value == 1.0 and is_scale_reading(row.value_raw)
                        and ":" in row.value_raw
                        and not getattr(row, "is_corrected", False)):
                    # Earlier versions stored every titer '1:320' as the number 1.
                    row.value = None
                    row.value_kind = None
                if row.value is not None:
                    if row.value_kind != "numeric" or row.qualitative_value is not None:
                        row.value_kind = "numeric"
                        row.qualitative_value = None
                    continue
                if row.value_kind not in (None, "qualitative", "invalid", "missing"):
                    continue
                parsed = parse_measurement_result(
                    row.value_raw, allow_free_form=True)
                if parsed["value_kind"] == "qualitative":
                    row.qualitative_value = parsed["qualitative_value"]
                    row.value_kind = "qualitative"
                elif parsed["value_kind"] == "missing":
                    row.qualitative_value = None
                    row.value_kind = "missing"
                elif row.value_kind is None:
                    # A numeric-looking raw cell with no numeric value is not
                    # silently promoted to a measurement; retain invalid state.
                    row.value_kind = "invalid" if row.value_raw else "missing"
                    row.qualitative_value = None
                if isinstance(row, DataPoint):
                    recompute_abnormal(row)
        session.commit()
    except Exception:
        session.rollback()
        _logger.exception("Could not backfill qualitative measurement state")
    finally:
        session.close()


def _migrate_reference_metadata(engine):
    """Add printed-reference metadata without guessing legacy values.

    Runs before ORM migrations/backfills because the mapped models already
    contain these attributes.  Existing rows deliberately keep NULL raw text,
    unit and status; their numeric bounds remain untouched.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    definitions = {
        "data_points": {
            "reference_raw": "TEXT",
            "reference_unit": "VARCHAR(100)",
            "reference_status": "VARCHAR(20)",
        },
        "extraction_entries": {
            "reference_raw": "TEXT",
            "reference_unit": "VARCHAR(100)",
            "reference_status": "VARCHAR(20)",
        },
    }
    with engine.connect() as conn:
        for table, fields in definitions.items():
            if table not in tables:
                continue
            columns = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl_type in fields.items():
                if name not in columns:
                    conn.execute(text(
                        f"ALTER TABLE {table} ADD COLUMN {name} {ddl_type}"))
        conn.commit()


def _migrate_risk_flags_explanation(engine):
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("risk_flags")]
    if "explanation" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE risk_flags ADD COLUMN explanation TEXT"))
            conn.commit()


def _migrate_risk_flags_criticality_score(engine):
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("risk_flags")]
    if "criticality_score" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE risk_flags ADD COLUMN criticality_score FLOAT"))
            conn.commit()


def _migrate_risk_flags_rank(engine):
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("risk_flags")]
    if "rank" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE risk_flags ADD COLUMN rank INTEGER"))
            conn.commit()


def _migrate_risk_flags_artifact_id(engine):
    """Add the nullable artifact link without rewriting legacy flag rows."""
    inspector = inspect(engine)
    if "risk_flags" not in inspector.get_table_names():
        return
    columns = [c["name"] for c in inspector.get_columns("risk_flags")]
    if "artifact_id" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE risk_flags ADD COLUMN artifact_id INTEGER"))
            conn.commit()


def _migrate_patient_favorites(engine):
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("patients")]
    if "favorites" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE patients ADD COLUMN favorites TEXT"))
            conn.commit()


def _migrate_custom_biomarkers(engine):
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "custom_biomarkers" not in tables:
        CustomBiomarker.__table__.create(engine)


def _migrate_patient_summaries(engine):
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "patient_summaries" not in tables:
        PatientSummary.__table__.create(engine)


def _migrate_biomarker_infos(engine):
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "biomarker_infos" not in tables:
        BiomarkerInfo.__table__.create(engine)
        return
    # Migrate: drop legacy validation columns (removed with the registry-
    # validation feature) from databases created before that change.
    columns = [col["name"] for col in inspector.get_columns("biomarker_infos")]
    with engine.connect() as conn:
        for col in ("validation_comment", "validated_at", "validation_suggestions"):
            if col in columns:
                conn.execute(text(f"ALTER TABLE biomarker_infos DROP COLUMN {col}"))
        conn.commit()


def _migrate_data_point_disabled(engine):
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("data_points")]
    if "is_disabled" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE data_points ADD COLUMN is_disabled BOOLEAN DEFAULT 0"))
            conn.commit()


def _migrate_data_point_corrected(engine):
    """Add ``data_points.is_corrected`` — the manual-correction marker.

    Nullable-free with a 0 default, so every pre-existing row reads as
    "not corrected" and behaves exactly as before. Existing rows can never have
    been hand-edited (no edit UI existed), so the default is truthful rather
    than merely convenient.
    """
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("data_points")]
    if "is_corrected" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE data_points ADD COLUMN is_corrected BOOLEAN DEFAULT 0"))
            conn.commit()


def _migrate_biomarker_info_unit(engine):
    """Add unit scope to generated biomarker text without changing legacy rows."""
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("biomarker_infos")]
    if "unit" not in columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE biomarker_infos ADD COLUMN unit VARCHAR(100)"))
            conn.commit()


def _migrate_biomarker_explanations(engine):
    """Copy legacy general explanations into the shared reference table.

    ``BiomarkerInfo.description`` predates the split between general
    explanations and patient-specific interpretations. Keep those rows intact
    for compatibility, but make the first stored explanation for each
    (name, unit) available globally as well. The correlated ``MIN(id)`` makes
    the choice deterministic when several patients have different legacy
    texts; subsequent LLM generations update the shared row.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "biomarker_explanations" not in tables:
        BiomarkerExplanation.__table__.create(engine)
    if "biomarker_infos" not in tables:
        return
    columns = {c["name"] for c in inspector.get_columns("biomarker_infos")}
    if "description" not in columns or "unit" not in columns:
        return

    with engine.connect() as conn:
        conn.execute(text("""
            INSERT INTO biomarker_explanations
                (canonical_name, unit, description, created_at, updated_at)
            SELECT bi.canonical_name, bi.unit, bi.description,
                   bi.created_at, bi.created_at
            FROM biomarker_infos AS bi
            WHERE bi.description IS NOT NULL
              AND TRIM(bi.description) <> ''
              AND bi.id = (
                  SELECT MIN(bi2.id)
                  FROM biomarker_infos AS bi2
                  WHERE bi2.canonical_name = bi.canonical_name
                    AND bi2.unit IS bi.unit
                    AND bi2.description IS NOT NULL
                    AND TRIM(bi2.description) <> ''
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM biomarker_explanations AS be
                  WHERE be.canonical_name = bi.canonical_name
                    AND be.unit IS bi.unit
              )
            ORDER BY bi.id
        """))
        conn.commit()


def _migrate_data_point_review(engine):
    """Add the extraction-review fields to ``data_points`` (Phase 2).

    ``entry_uid`` is the stable identity of the extraction entry a row came
    from (``{report_id}:{page}:{position}``), so the verify auditor and the
    review UI can address rows without positional guessing. ``needs_review``
    quarantines a row a deterministic check could not clear, and
    ``review_reason`` names the check. All three default to NULL/0, so every
    pre-existing row reads as "clean, no identity" and behaves exactly as
    before — legacy rows are never quarantined retroactively.

    The index on ``entry_uid`` is created explicitly because ALTER TABLE ADD
    COLUMN does not apply the ORM's ``index=True`` to an existing table.
    """
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("data_points")]
    ddls = []
    if "entry_uid" not in columns:
        ddls.append("ALTER TABLE data_points ADD COLUMN entry_uid VARCHAR(120)")
    if "needs_review" not in columns:
        ddls.append("ALTER TABLE data_points ADD COLUMN needs_review BOOLEAN DEFAULT 0 NOT NULL")
    if "review_reason" not in columns:
        ddls.append("ALTER TABLE data_points ADD COLUMN review_reason VARCHAR(60)")
    if "confidence" not in columns:
        ddls.append("ALTER TABLE data_points ADD COLUMN confidence FLOAT")
    if "value_raw" not in columns:
        ddls.append("ALTER TABLE data_points ADD COLUMN value_raw VARCHAR(120)")
    with engine.connect() as conn:
        for ddl in ddls:
            conn.execute(text(ddl))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_data_points_entry_uid ON data_points (entry_uid)"))
        conn.commit()


def _parse_entry_uid(uid: str | None) -> tuple[int | None, int | None]:
    """Split ``{report_id}:{page}:{position}`` into (page, position).

    Synthetic legacy ids (``{report_id}:dp:{data_point_id}``) and malformed
    values yield (None, None) — the source location is simply unknown.
    """
    if not uid:
        return None, None
    parts = uid.split(":")
    if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        return int(parts[1]), int(parts[2])
    return None, None


def backfill_extraction_entries(session: SASession, patient_id: int | None = None,
                                report_ids: list[int] | None = None) -> int:
    """Project every active DataPoint that lacks a review record into
    ``extraction_entries`` (Phase 3.1 migration + ongoing projection).

    Idempotent: a DataPoint that already has an entry (matched by
    ``activated_data_point_id`` or by (report_id, entry_uid)) is skipped, so
    calling this after every extraction and reprocess is safe. Clean rows
    become "legacy" (active, never individually user-confirmed); quarantined
    rows (``needs_review``) become "pending" with their quarantine reason —
    the review gate can then pick them up instead of leaving them
    half-active. Step 3.2 replaces this projection with real staging
    entries written by the extractor; the backfill then only fills gaps.

    Returns the number of entries created.
    """
    q = session.query(DataPoint).join(Report, DataPoint.report_id == Report.id)
    if patient_id is not None:
        q = q.filter(Report.patient_id == patient_id)
    if report_ids is not None:
        q = q.filter(DataPoint.report_id.in_(report_ids))
    # Prefetch the existing links once instead of one existence query per row.
    eq = session.query(ExtractionEntry)
    if patient_id is not None:
        eq = eq.filter(ExtractionEntry.patient_id == patient_id)
    if report_ids is not None:
        eq = eq.filter(ExtractionEntry.report_id.in_(report_ids))
    entries = eq.all()
    linked_dp_ids = {
        e.activated_data_point_id for e in entries
        if e.activated_data_point_id is not None
    }
    known_uids = {(e.report_id, e.entry_uid) for e in entries}
    created = 0
    for dp in q.all():
        if dp.id in linked_dp_ids:
            continue
        if dp.entry_uid and (dp.report_id, dp.entry_uid) in known_uids:
            continue
        uid = dp.entry_uid or f"{dp.report_id}:dp:{dp.id}"
        page_idx, position = _parse_entry_uid(dp.entry_uid)
        session.add(ExtractionEntry(
            patient_id=dp.report.patient_id,
            report_id=dp.report_id,
            entry_uid=uid,
            page_idx=page_idx,
            position=position,
            column_index=dp.column_index,
            result_date=dp.result_date,
            column_label=dp.column_label,
            original_name=dp.original_name,
            canonical_name=dp.canonical_name,
            value_raw=dp.value_raw,
            value=dp.value,
            qualitative_value=dp.qualitative_value,
            value_kind=dp.value_kind,
            unit=dp.unit,
            ref_low=dp.ref_low,
            ref_high=dp.ref_high,
            reference_raw=dp.reference_raw,
            reference_unit=dp.reference_unit,
            reference_status=dp.reference_status,
            confidence=dp.confidence,
            review_status="pending" if dp.needs_review else "legacy",
            review_reason=dp.review_reason,
            activated_data_point_id=dp.id,
        ))
        created += 1
    return created


def backfill_finding_entry_links(session: SASession, patient_id: int | None = None) -> int:
    """Link existing findings to their review entry where unambiguous.

    A finding whose ``data_point_ids`` JSON names exactly ONE data point gets
    that point's entry id in ``extraction_entry_id``. Multi-point and
    report-level findings stay NULL — their scope is genuinely ambiguous.
    Idempotent; only findings with a NULL link are considered. Returns the
    number of links created.
    """
    q = session.query(DataQualityFinding).filter(
        DataQualityFinding.extraction_entry_id.is_(None),
        DataQualityFinding.data_point_ids.isnot(None),
    )
    if patient_id is not None:
        q = q.filter(DataQualityFinding.patient_id == patient_id)
    linked = 0
    for f in q.all():
        try:
            ids = json.loads(f.data_point_ids)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(ids, list) or len(ids) != 1:
            continue
        row = session.query(ExtractionEntry.id).filter(
            ExtractionEntry.activated_data_point_id == ids[0]).first()
        if row is None:
            continue
        f.extraction_entry_id = row[0]
        linked += 1
    return linked


def _migrate_extraction_entries(engine):
    """Create the extraction_entries staging table and link findings (Phase 3.1).

    Fresh DBs get the table from ``Base.metadata.create_all``; existing DBs
    need the explicit create below (same pattern as the chat/artifact tables).
    Also adds ``data_quality_findings.extraction_entry_id`` — nullable, so
    every pre-existing finding is unaffected — and backfills one review record
    per existing measurement: clean rows as "legacy", quarantined rows as
    "pending". The backfill is idempotent and also runs after extractions and
    reprocess restores, so it doubles as the ongoing projection helper.
    """
    inspector = inspect(engine)
    if "extraction_entries" not in inspector.get_table_names():
        ExtractionEntry.__table__.create(engine)
    finding_columns = [c["name"] for c in inspector.get_columns("data_quality_findings")]
    with engine.connect() as conn:
        if "extraction_entry_id" not in finding_columns:
            conn.execute(text(
                "ALTER TABLE data_quality_findings ADD COLUMN extraction_entry_id INTEGER"))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_data_quality_findings_extraction_entry_id "
                "ON data_quality_findings (extraction_entry_id)"))
        conn.commit()
    session = _get_session_local()()
    try:
        backfill_extraction_entries(session)
        backfill_finding_entry_links(session)
        session.commit()
    finally:
        session.close()


def _migrate_biomarker_registry(engine):
    """Create the biomarker_registry table and seed it from config.

    Seeding is idempotent: only canonical names that have no row yet are
    inserted, so customized rows (accepted LLM proposals, manual edits)
    are never overwritten — even if the baseline in config.py changes.
    New baseline entries added to config.py in later versions are picked
    up automatically on the next init.
    """
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "biomarker_registry" not in tables:
        BiomarkerRegistry.__table__.create(engine)

    session = _get_session_local()()
    try:
        existing = {r.canonical_name for r in session.query(BiomarkerRegistry.canonical_name).all()}
        now = datetime.utcnow()
        inserted = 0
        for name, info in _config._CANONICAL_BIOMARKERS.items():
            if name in existing:
                continue
            default_ref = info.get("default_ref") or {}
            session.add(BiomarkerRegistry(
                canonical_name=name,
                units=json.dumps(info.get("units", [])),
                aliases=json.dumps(info.get("aliases", [])),
                ref_low=default_ref.get("low"),
                ref_high=default_ref.get("high"),
                ref_unit=default_ref.get("unit") or None,
                source="seed",
                updated_at=now,
            ))
            inserted += 1
        if inserted:
            session.commit()
    finally:
        session.close()


def _migrate_llm_jobs(engine):
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "llm_jobs" not in tables:
        LlmJob.__table__.create(engine)
        return
    columns = [c["name"] for c in inspector.get_columns("llm_jobs")]
    missing = {
        col: ddl for col, ddl in (
            ("progress_message", "ALTER TABLE llm_jobs ADD COLUMN progress_message TEXT"),
            ("params_json", "ALTER TABLE llm_jobs ADD COLUMN params_json TEXT"),
            ("config_json", "ALTER TABLE llm_jobs ADD COLUMN config_json TEXT"),
            ("aborted", "ALTER TABLE llm_jobs ADD COLUMN aborted BOOLEAN NOT NULL DEFAULT 0"),
        ) if col not in columns
    }
    if missing:
        with engine.connect() as conn:
            for ddl in missing.values():
                conn.execute(text(ddl))
            conn.commit()


def _migrate_data_quality_findings(engine):
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "data_quality_findings" not in tables:
        DataQualityFinding.__table__.create(engine)
        return
    columns = [c["name"] for c in inspector.get_columns("data_quality_findings")]
    if "source" not in columns:
        # NOT NULL with a DEFAULT so existing rows (all produced by the
        # on-demand check) become 'check' rather than NULL.
        with engine.connect() as conn:
            conn.execute(text(
                "ALTER TABLE data_quality_findings ADD COLUMN source VARCHAR(20) "
                "NOT NULL DEFAULT 'check'"
            ))
            conn.commit()
    if "source_page" not in columns:
        # Nullable — only the extraction/verify producers set it; the on-demand
        # check and any existing row stay NULL (no page to show).
        with engine.connect() as conn:
            conn.execute(text(
                "ALTER TABLE data_quality_findings ADD COLUMN source_page INTEGER"
            ))
            conn.commit()


def _migrate_patient_demographics(engine):
    """Add the patient profile columns used by the LLM context.

    Reference ranges are age- and sex-dependent, so the summary and risk
    assessment prompts need these to reason about overall health. Weight and
    height are general patient measurements (kg and cm respectively). All
    columns are nullable — existing patients simply have no profile yet.
    """
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns("patients")]
    missing = {
        col: ddl for col, ddl in (
            ("birth_date", "ALTER TABLE patients ADD COLUMN birth_date DATETIME"),
            ("sex", "ALTER TABLE patients ADD COLUMN sex VARCHAR(10)"),
            ("clinical_context", "ALTER TABLE patients ADD COLUMN clinical_context TEXT"),
            ("weight", "ALTER TABLE patients ADD COLUMN weight FLOAT"),
            ("height", "ALTER TABLE patients ADD COLUMN height FLOAT"),
        ) if col not in columns
    }
    if missing:
        with engine.connect() as conn:
            for ddl in missing.values():
                conn.execute(text(ddl))
            conn.commit()


def _migrate_fix_implausible_ref_ranges(engine):
    """Clean only known legacy name/unit/reference-range corruption signatures.

    A value far below a lower bound is not, by itself, evidence of corruption:
    it can be a genuine severe-low result.  The old migration erased those
    bounds and cleared ``is_abnormal`` using only that magnitude heuristic.

    Restrict cleanup to the exact legacy signatures described by the old
    fallback bug: Testosterone in ng/ml carrying the ng/dl default 280–800,
    and COHb/MetHb in % carrying the Hämoglobin g/dl range 12–17.5.  The
    name, unit, and both bounds must all match; a severe-low leukocyte or any
    other valid row is deliberately left alone.  Clearing the bounds lets a
    later backfill/re-extraction supply a unit-consistent range.
    """
    inspector = inspect(engine)
    if "data_points" not in inspector.get_table_names():
        return

    known_signatures = {
        ("testosteron gesamt", "ng/ml", 280.0, 800.0),
        ("cohb", "%", 12.0, 17.5),
        ("methb", "%", 12.0, 17.5),
    }
    # Keep the query small, but do the signature comparison in Python so unit
    # whitespace/case cleanup cannot turn a near-match into a data rewrite.
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, canonical_name, unit, ref_low, ref_high FROM data_points "
            "WHERE ref_low IS NOT NULL AND ref_high IS NOT NULL"
        )).fetchall()
        ids = []
        for dp_id, name, unit, ref_low, ref_high in rows:
            signature = (
                (name or "").strip().lower(),
                _config._norm_unit(unit or ""),
                float(ref_low), float(ref_high),
            )
            if signature in known_signatures:
                ids.append(dp_id)
                _logger.info(
                    "Fixing known legacy reference-range corruption on "
                    "data_point %s (%s): resetting bounds to NULL",
                    dp_id, name,
                )
        if not ids:
            return
        conn.execute(text(
            "UPDATE data_points SET ref_low = NULL, ref_high = NULL, "
            "is_abnormal = 0 WHERE id IN ({})".format(
                ",".join(str(int(dp_id)) for dp_id in ids)
            )
        ))
        conn.commit()


def _migrate_clean_unit_whitespace(engine):
    """One-time cleanup of units with stray internal whitespace.

    OCR/LLM extraction sometimes emits a unit with a space inside it
    ('ml/ min' instead of 'ml/min'). Because biomarker merge grouping keys on
    the unit (get_unique_biomarker_groups) and the trends/all-values tabs list
    DISTINCT (canonical_name, unit), such a typo shows the SAME biomarker twice
    (e.g. "eGFR (CKD-EPI) (ml/min)" and "eGFR (CKD-EPI) (ml/ min)") and the
    auto-merge never groups them.

    Lab units never contain meaningful internal spaces, so collapsing every
    whitespace run is safe. Only rows whose cleaned form differs are touched,
    so the migration is idempotent (once fixed, no row matches). The cleaned
    rows then share one (canonical_name, unit) and collapse to a single entry
    in every view.
    """
    inspector = inspect(engine)
    if "data_points" not in inspector.get_table_names():
        return
    with engine.connect() as conn:
        # LIKE '% %' matches any unit containing a space; leading/trailing-only
        # spaces are already handled by normalize_unit, but clean them too.
        rows = conn.execute(text(
            "SELECT id, unit FROM data_points "
            "WHERE unit IS NOT NULL AND unit LIKE '% %'"
        )).fetchall()
        cleaned_any = False
        for dp_id, unit in rows:
            cleaned = clean_unit(unit)
            if cleaned is not None and cleaned != unit:
                _logger.info(
                    "Cleaning unit on data_point %s: %r -> %r", dp_id, unit, cleaned
                )
                conn.execute(
                    text("UPDATE data_points SET unit = :u WHERE id = :i"),
                    {"u": cleaned, "i": dp_id},
                )
                cleaned_any = True

        # The registry can carry spaced units too: accepted LLM 'registry_unit'
        # proposals (pre-fix) and merged unit lists. Clean the JSON list and the
        # ref_unit column so registry-side comparisons never see 'ml/ min'.
        if "biomarker_registry" in inspector.get_table_names():
            reg_rows = conn.execute(text(
                "SELECT id, units, ref_unit FROM biomarker_registry "
                "WHERE units LIKE '% %' OR ref_unit LIKE '% %'"
            )).fetchall()
            for reg_id, units_json, ref_unit in reg_rows:
                try:
                    units = json.loads(units_json) if units_json else []
                except (json.JSONDecodeError, TypeError):
                    units = []
                if not isinstance(units, list):
                    units = []
                new_units = []
                seen = set()
                for u in units:
                    cu = clean_unit(str(u))
                    if cu is None:
                        continue
                    if cu.lower() in seen:
                        continue
                    seen.add(cu.lower())
                    new_units.append(cu)
                new_ref_unit = clean_unit(ref_unit)
                if new_units != units or new_ref_unit != ref_unit:
                    _logger.info(
                        "Cleaning units on biomarker_registry %s: %r -> %r, ref %r -> %r",
                        reg_id, units_json, new_units, ref_unit, new_ref_unit,
                    )
                    conn.execute(
                        text("UPDATE biomarker_registry SET units = :u, "
                             "ref_unit = :r WHERE id = :i"),
                        {"u": json.dumps(new_units), "r": new_ref_unit, "i": reg_id},
                    )
                    cleaned_any = True
        if cleaned_any:
            conn.commit()


def _migrate_unit_notation_cleanup(engine):
    """One-time, value-preserving relabel of stored units to registry spelling.

    The live DB accumulated the same marker under several spellings: 'Tsd/µl'
    beside '10³/µl', '/pl' beside 'Mio./µl', 'mU/l' beside 'µIU/ml',
    'ml/min/1.73' beside 'ml/min/1.73m²', '10^3/µl' beside '10³/µl'. All are
    numerically identical — only the label drifted — yet every view keys on
    (canonical_name, unit), so one marker showed up as two rows and the trends
    chart split one series in half.

    ``config.canonicalize_unit`` rewrites a unit to the marker's own registry
    spelling ONLY when the rewrite is value-preserving (same unit modulo case,
    spacing, or notation group). It never touches a genuine category error
    (ALT in 'mg/dl') or an ambiguous fragment ('/l') — those are left for the
    ingestion guard / the Mapping tab to flag, because fixing them is NOT
    value-preserving. Rows whose label is unchanged are skipped, so the
    migration is idempotent.
    """
    inspector = inspect(engine)
    if "data_points" not in inspector.get_table_names():
        return
    registry = _config._CANONICAL_BIOMARKERS
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, canonical_name, unit FROM data_points "
            "WHERE unit IS NOT NULL"
        )).fetchall()
        changed_any = False
        for dp_id, canonical_name, unit in rows:
            new_unit = _config.canonicalize_unit(canonical_name, unit, registry=registry)
            if new_unit is not None and new_unit != unit:
                _logger.info(
                    "Canonicalising unit on data_point %s (%s): %r -> %r",
                    dp_id, canonical_name, unit, new_unit,
                )
                conn.execute(
                    text("UPDATE data_points SET unit = :u WHERE id = :i"),
                    {"u": new_unit, "i": dp_id},
                )
                changed_any = True
        if changed_any:
            conn.commit()


def _migrate_chat_conversations(engine):
    """Create the chat tables (conversations + messages).

    ``Base.metadata.create_all`` already handles a fresh DB; this explicit
    create keeps existing databases (where create_all ran before the feature
    existed) on the same code path as every other table here.
    """
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "chat_conversations" not in tables:
        ChatConversation.__table__.create(engine)
    if "chat_messages" not in tables:
        ChatMessage.__table__.create(engine)


def _migrate_chat_message_supersession(engine):
    """Add regeneration/supersession metadata to existing chat databases."""
    inspector = inspect(engine)
    if "chat_messages" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("chat_messages")}
    with engine.connect() as conn:
        if "superseded_at" not in columns:
            conn.execute(text("ALTER TABLE chat_messages ADD COLUMN superseded_at DATETIME"))
        if "superseded_by_job_id" not in columns:
            conn.execute(text("ALTER TABLE chat_messages ADD COLUMN superseded_by_job_id INTEGER"))
        if "replaces_job_id" not in columns:
            conn.execute(text("ALTER TABLE chat_messages ADD COLUMN replaces_job_id INTEGER"))
        conn.commit()


def _migrate_report_artifacts(engine):
    """Create/migrate report_artifacts (qualitative / narrative findings).

    Fresh DBs get the table from ``Base.metadata.create_all``; existing DBs
    created before the feature need the table added here. The review flag is
    added separately because ``create_all`` does not alter an existing table.
    Existing artifacts start with ``needs_review=False``: they were extracted
    before staged review existed and must retain their previous visibility.
    """
    inspector = inspect(engine)
    if "report_artifacts" not in inspector.get_table_names():
        ReportArtifact.__table__.create(engine)
    columns = [c["name"] for c in inspect(engine).get_columns("report_artifacts")]
    if "needs_review" not in columns:
        with engine.connect() as conn:
            conn.execute(text(
                "ALTER TABLE report_artifacts "
                "ADD COLUMN needs_review BOOLEAN DEFAULT 0 NOT NULL"
            ))
            conn.commit()


def _migrate_data_point_result_columns(engine):
    """Add the multi-result-column fields to data_points / reports.

    A lab report can print several result columns (one per draw date, or a
    lying/standing pair) plus one reference column. Before these columns existed
    such a report collapsed into a single series and the All-Values matrix
    silently kept only the last value per marker. All fields are nullable, so
    a single-column report (the overwhelming majority, and every existing
    row) is unaffected. ``column_index`` is the declared layout index; date and
    label remain useful display metadata but are not unique identifiers.
    """
    inspector = inspect(engine)
    dp_columns = [c["name"] for c in inspector.get_columns("data_points")]
    r_columns = [c["name"] for c in inspector.get_columns("reports")]
    ddls = [
        ddl for ddl, existing in (
            ("ALTER TABLE data_points ADD COLUMN result_date DATETIME", dp_columns),
            ("ALTER TABLE data_points ADD COLUMN column_label VARCHAR(120)", dp_columns),
            ("ALTER TABLE data_points ADD COLUMN column_index INTEGER", dp_columns),
            ("ALTER TABLE reports ADD COLUMN result_dates TEXT", r_columns),
        )
        if ddl.split()[5] not in existing
    ]
    if ddls:
        with engine.connect() as conn:
            for ddl in ddls:
                conn.execute(text(ddl))
            conn.commit()


def _migrate_patient_scoped_jobs(engine):
    """Add ``llm_jobs.patient_id`` and create the ``pending_uploads`` table.

    Both exist so patient data never crosses between patients: the job row
    carries its patient so the LLM-Jobs list can be filtered, and an upload
    carries its patient so the pending-file list is scoped and extraction never
    has to guess an owner from the PDF text.

    Existing rows deliberately start with ``patient_id`` NULL. A NULL value is
    not automatically app-level: only kinds in ``APP_LEVEL_JOB_KINDS`` may be
    shared by patient-scoped views. The follow-up migration backfills an active
    row only when ``params_json`` contains an explicit, valid patient id;
    finished or ambiguous rows stay unscoped instead of being guessed.
    """
    inspector = inspect(engine)
    job_columns = [c["name"] for c in inspector.get_columns("llm_jobs")]
    if "patient_id" not in job_columns:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE llm_jobs ADD COLUMN patient_id INTEGER"))
            conn.commit()
    if "pending_uploads" not in inspector.get_table_names():
        PendingUpload.__table__.create(engine)


def backfill_legacy_job_owners(session: SASession) -> int:
    """Backfill ownership only for active legacy jobs with explicit evidence.

    Older rows can have ``patient_id IS NULL`` while their ``params_json`` still
    contains the patient id used by the worker. That is sufficient evidence for
    an *active* job, because rebinding the row does not change the worker's
    parameters and the patient still exists. Finished history is not changed:
    reattributing it could expose one patient's old result to another patient.

    Invalid JSON, missing/non-integer ids, deleted patients, and app-level kinds
    are left NULL. Such rows are unresolved, not app-level; callers must fail
    closed rather than assigning them to a patient. Returns the number changed.
    """
    jobs = (
        session.query(LlmJob)
        .filter(
            LlmJob.patient_id.is_(None),
            LlmJob.status.in_(["pending", "running"]),
            ~LlmJob.kind.in_(APP_LEVEL_JOB_KINDS),
        )
        .all()
    )
    changed = 0
    for job in jobs:
        try:
            params = json.loads(job.params_json) if job.params_json else {}
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(params, dict):
            continue
        owner = params.get("patient_id")
        # bool is an int subclass in Python; it is not a patient identifier.
        if type(owner) is not int or session.get(Patient, owner) is None:
            continue
        job.patient_id = owner
        changed += 1
    if changed:
        session.commit()
    return changed


def _migrate_legacy_job_ownership(_engine):
    """Run the conservative active-legacy-job ownership backfill at startup."""
    session = _get_session_local()()
    try:
        backfill_legacy_job_owners(session)
    finally:
        session.close()


# ── Registry loader (cached) ─────────────────────────────────────────────────

_registry_cache_key = None
_registry_cache_value: dict | None = None


def _registry_cache_invalidate():
    """Drop the cached registry. Called by init_db() and every registry write."""
    global _registry_cache_key, _registry_cache_value
    _registry_cache_key = None
    _registry_cache_value = None


def get_registry(session: SASession) -> dict:
    """Load the active biomarker registry from the DB.

    Returns the same shape as config._CANONICAL_BIOMARKERS:
        {name: {"units": [...], "aliases": [...],
                "default_ref": {"low": float|None, "high": float|None, "unit": str}}}

    Cached per DB file (config.DB_PATH) because tests create several temp
    DBs in one process; invalidated by init_db() and registry writes.
    """
    global _registry_cache_key, _registry_cache_value
    db_path = str(_config.DB_PATH)
    if _registry_cache_key == db_path and _registry_cache_value is not None:
        return _registry_cache_value

    registry: dict[str, dict] = {}
    for row in session.query(BiomarkerRegistry).order_by(BiomarkerRegistry.canonical_name).all():
        try:
            units = json.loads(row.units) if row.units else []
        except (json.JSONDecodeError, TypeError):
            units = []
        try:
            aliases = json.loads(row.aliases) if row.aliases else []
        except (json.JSONDecodeError, TypeError):
            aliases = []
        registry[row.canonical_name] = {
            "units": units,
            "aliases": aliases,
            "default_ref": {
                "low": row.ref_low,
                "high": row.ref_high,
                "unit": row.ref_unit or "",
            },
        }

    _registry_cache_key = db_path
    _registry_cache_value = registry
    return registry


def get_registry_names(session: SASession) -> list[str]:
    """Sorted list of canonical names in the active registry."""
    return sorted(get_registry(session).keys())


def set_data_point_disabled(session, dp_id: int, disabled: bool, *,
                            patient_id: int) -> DataPoint | None:
    """Enable/disable one measurement owned by ``patient_id``.

    Disabled values are excluded from all charts and LLM analyses.
    Risk flags that reference the data point are removed immediately;
    remaining flags are regenerated on the next risk refresh. The report
    ownership check is mandatory: a bare DataPoint id is not a patient identity.
    """
    dp = session.get(DataPoint, dp_id)
    if dp is None:
        return None
    report = session.get(Report, dp.report_id)
    if report is None or report.patient_id != patient_id:
        return None
    dp.is_disabled = bool(disabled)
    if disabled:
        session.query(RiskFlag).filter(RiskFlag.data_point_id == dp_id).delete()
    session.commit()
    return dp


# Sentinel distinguishing "field not supplied" from "field supplied as None" —
# a manual edit must be able to CLEAR a value or a bound, so None is meaningful.
_UNSET = object()


def _parse_single_value(text, unit=None):
    """Parse a numeric cell for legacy callers. Returns (value, error).

    Qualitative cells are deliberately not returned as numbers. The full
    result parser is used by measurement edit APIs, which can store them in
    ``qualitative_value`` instead of rejecting them.
    """
    parsed = parse_measurement_result(text, unit)
    if parsed["error"]:
        return None, parsed["error"]
    if parsed["value_kind"] == "numeric":
        return parsed["value"], None
    if parsed["value_kind"] == "missing":
        return None, None
    return None, "not_a_number"


def _parse_result_for_edit(text, unit, registry=None, canonical_name=None, *,
                           free_text: bool = False):
    """Parse a manual result, including registry-declared qualitative values.

    ``free_text`` accepts any wording. It is set when the caller names the
    field ``qualitative_value`` or when the row holds no number: then text is
    what belongs there, while 'abc' over an existing number stays a typo.
    """
    allowed = None
    if registry and canonical_name:
        info = registry.get(canonical_name) or {}
        allowed = info.get("qualitative_values")
    return parse_measurement_result(
        text, unit, allowed_qualitative=allowed, user_entered=free_text)


def _parse_reference_bound(text, unit=None):
    """Parse one Min/Max cell; blank clears that bound."""
    if text is None:
        return None, None
    if isinstance(text, bool):
        return None, "not_a_number"
    if isinstance(text, (int, float)):
        return float(text), None
    raw = str(text).strip()
    if not raw or raw in {"—", "-", "–", "n.a", "n.a.", "n.n"}:
        return None, None
    if re.match(r"^[<>≤≥]", raw) or looks_like_range(raw):
        return None, "range_not_a_bound"
    parsed = parse_number(raw, unit)
    if parsed is None:
        return None, "not_a_number"
    return parsed, None


def _format_reference_bounds(low, high):
    """Canonical text for a manually entered pair of numeric bounds."""
    def fmt(value):
        number = float(value)
        return str(int(number)) if number.is_integer() else str(number)
    if low is not None and high is not None:
        return f"{fmt(low)}–{fmt(high)}"
    if high is not None:
        return f"< {fmt(high)}"
    if low is not None:
        return f"> {fmt(low)}"
    return None


def _set_dp_unit(dp: DataPoint, new_unit: str, *,
                 convert_value: bool = True, convert_range: bool = True) -> bool:
    """Change one data point's unit, converting or relabelling as appropriate.

    Shared by the LLM ``set_unit`` fix and the manual editor so the two paths
    can never drift apart on the question that matters most: when a unit change
    is a relabel (keep the number) versus a conversion (rewrite it). Returns
    False when the point must be skipped rather than given a wrong number.

    ``convert_value`` and ``convert_range`` apply to the STORED numeric fields.
    A manual edit uses them to exclude fields it explicitly replaces: those
    replacement cells are already expressed in the target unit. The defaults
    preserve the finding path's original all-fields conversion behavior.
    """
    import config as _config
    old_unit = clean_unit(dp.unit) or ""
    if old_unit and old_unit.lower() == new_unit.lower():
        # Same unit — nothing to convert, just normalize the label.
        dp.unit = new_unit
        recompute_abnormal(dp)
        return True
    if not convert_value and not convert_range:
        # Both numeric cells were explicitly supplied in the target unit. Do
        # not try to convert the old stored numbers before replacing them.
        dp.unit = new_unit
        recompute_abnormal(dp)
        return True
    # Notation variant of the SAME physical unit ('/nl' → '10^3/µl',
    # 'ng/l' → 'pg/ml', 'Tsd/µl' → '10³/µl'): numerically identical, so
    # relabel WITHOUT touching the value or the stored range.
    if _config._units_equivalent(old_unit, new_unit):
        dp.unit = new_unit
        recompute_abnormal(dp)
        return True
    if convert_value and dp.value is None:
        # A qualitative value itself has nothing to convert. Relabelling is
        # harmless only when there is no numeric range left to convert; a
        # qualitative result can still carry numeric reference bounds.
        if not convert_range or (dp.ref_low is None and dp.ref_high is None):
            dp.unit = new_unit
            recompute_abnormal(dp)
            return True
    # A genuine unit change. Before converting, check whether the stored value
    # is even PLAUSIBLE under the old unit: if it is wildly off the marker's
    # registry range under the old unit but lands in range under the new one,
    # the number was almost certainly printed in the NEW unit and the old label
    # is the error (the live DB's ALT/AST stored in 'mg/dl' while the values are
    # enzyme-scale). Converting such a value would invent a wrong number, so
    # relabel it instead. When the value IS plausible under the old unit
    # (Glukose 100 mg/dl), convert. An explicitly replaced value must not
    # influence this decision.
    if convert_value and _value_implausible_under_old_unit(
            dp, old_unit, new_unit, _config):
        dp.unit = new_unit
        recompute_abnormal(dp)
        return True

    # Calculate every required conversion before mutating the row. This keeps
    # a rejected selective edit atomic even when a later field fails.
    converted_value = dp.value
    if convert_value and dp.value is not None:
        conv_value, _ = _config._convert_ref_range(
            dp.canonical_name, dp.value, dp.value, old_unit, new_unit
        )
        if conv_value is None:
            return False
        converted_value = float(conv_value)

    converted_low, converted_high = dp.ref_low, dp.ref_high
    if convert_range and (dp.ref_low is not None or dp.ref_high is not None):
        c_low, c_high = _config._convert_ref_range(
            dp.canonical_name, dp.ref_low, dp.ref_high, old_unit, new_unit
        )
        if c_low is None and c_high is None:
            if not convert_value:
                # The value is replaced explicitly, so the range is the only
                # stored number left to convert. Dropping it would silently
                # delete data; reject the whole edit instead.
                return False
            # Preserve the finding path's existing behavior for an unsupported
            # range conversion: its bounds are dropped.
            c_low = c_high = None
        converted_low, converted_high = c_low, c_high

    if reference_bounds_error(converted_low, converted_high):
        return False
    dp.value = converted_value
    dp.ref_low, dp.ref_high = converted_low, converted_high
    dp.unit = new_unit
    recompute_abnormal(dp)
    return True


def update_data_point(session: SASession, dp_id: int, patient_id: int, *,
                      value=_UNSET, unit=_UNSET, ref_range=_UNSET,
                      ref_low=_UNSET, ref_high=_UNSET,
                      qualitative_value=_UNSET) -> dict:
    """Hand-correct ONE measurement: its result, unit and/or reference range.

    The manual counterpart to accepting an LLM finding — same effect on the row,
    but the user supplies the correct number instead of the model. Deliberately
    narrow:
      * ``patient_id`` is required and the row's report must belong to that
        patient. Editing another patient's measurement through a widget that
        only ever shows the selected patient is the leak the multi-user rework
        closed everywhere else; a write primitive must enforce it too rather
        than trust its caller.
      * ``original_name`` is NOT editable. It is the verbatim PDF spelling and
        the identity a reprocess uses to find this row again after deleting it
        (see ``llm_jobs._reapply_corrections``). Editing it would silently
        orphan the correction.
      * the biomarker NAME is not editable here either, on purpose. A name
        belongs to the rename path, which records the old name as a registry
        ALIAS — so the next extraction resolves the PDF spelling to the
        corrected name on its own and the fix is durable. A per-row name edit
        has no such anchor and would be undone by the next reprocess.

    Returns {'status': applied|unchanged|skipped|not_found, 'detail': str,
    'changed': [field names]}. Commits only when something changed.
    """
    dp = session.get(DataPoint, dp_id)
    if dp is None:
        return {"status": "not_found", "detail": "data point not found", "changed": []}
    report = session.get(Report, dp.report_id)
    if report is None or report.patient_id != patient_id:
        return {"status": "skipped", "detail": "data point belongs to another patient",
                "changed": []}

    changed: list[str] = []
    registry = get_registry(session)

    # Validate EVERY field before touching the row. A rejected field returns
    # "skipped", but an earlier field's mutation (a unit conversion rewrites
    # value and range) would stay staged on the ORM object — and the caller's
    # next commit in the same session would persist the half edit the user was
    # told was rejected.
    new_unit = _UNSET
    if unit is not _UNSET:
        raw_unit = "" if unit is None else str(unit)
        if raw_unit.strip():
            cleaned = _config.sanitize_unit(raw_unit)
            if cleaned is None:
                return {"status": "skipped",
                        "detail": f"'{raw_unit.strip()}' is not a unit", "changed": changed}
            new_unit = _config.canonicalize_unit(dp.canonical_name, cleaned,
                                                 registry=registry)
        else:
            new_unit = None

    # Explicit value/range cells are entered in the requested target unit when
    # a unit edit is supplied at the same time. Otherwise they use the stored
    # unit. This makes simultaneous edits deterministic instead of parsing
    # some fields with the old unit and others with the new one.
    target_unit = dp.unit if new_unit is _UNSET else new_unit

    new_range = _UNSET
    new_reference_raw = dp.reference_raw
    new_reference_unit = dp.reference_unit
    new_reference_status = dp.reference_status
    separate_bounds = ref_low is not _UNSET or ref_high is not _UNSET
    if separate_bounds and ref_range is not _UNSET:
        return {"status": "skipped",
                "detail": "supply either ref_range or separate ref bounds, not both",
                "changed": changed}
    if separate_bounds:
        low, high = dp.ref_low, dp.ref_high
        if ref_low is not _UNSET:
            low, err = _parse_reference_bound(ref_low, target_unit)
            if err:
                return {"status": "skipped",
                        "detail": f"invalid reference minimum: {ref_low}", "changed": changed}
        if ref_high is not _UNSET:
            high, err = _parse_reference_bound(ref_high, target_unit)
            if err:
                return {"status": "skipped",
                        "detail": f"invalid reference maximum: {ref_high}", "changed": changed}
        if reference_bounds_error(low, high):
            return {"status": "skipped",
                    "detail": "reference minimum must not exceed maximum", "changed": changed}
        new_range = (low, high)
        new_reference_raw = _format_reference_bounds(low, high)
        new_reference_unit = None
        new_reference_status = "missing" if low is None and high is None else "numeric"
    elif ref_range is not _UNSET:
        low = high = None
        new_reference_raw = None
        new_reference_unit = None
        new_reference_status = "missing" if ref_range is None else "numeric"
        if isinstance(ref_range, (tuple, list)):
            raw_low, raw_high = (list(ref_range) + [None, None])[:2]
            low, err_low = _parse_reference_bound(raw_low, target_unit)
            high, err_high = _parse_reference_bound(raw_high, target_unit)
            if err_low or err_high:
                return {"status": "skipped",
                        "detail": "reference bounds must be numbers", "changed": changed}
            if reference_bounds_error(low, high):
                return {"status": "skipped",
                        "detail": "reference minimum must not exceed maximum", "changed": changed}
            new_reference_raw = _format_reference_bounds(low, high)
            new_reference_status = "missing" if low is None and high is None else "numeric"
        else:
            raw = "" if ref_range is None else str(ref_range)
            if raw.strip():
                if is_qualitative_reference(raw):
                    new_reference_raw = raw
                    new_reference_status = "qualitative"
                else:
                    low, high, range_unit = _parse_ref_range(raw, target_unit)
                    if low is None and high is None:
                        return {"status": "skipped",
                                "detail": f"could not read a range from '{raw.strip()}'",
                                "changed": changed}
                    new_reference_raw = raw
                    new_reference_unit = range_unit
                    if range_unit:
                        if not target_unit:
                            return {"status": "skipped",
                                    "detail": ("the range names a unit but the measurement "
                                               "has no unit; supply the unit explicitly"),
                                    "changed": changed}
                        if normalize_unit(range_unit) != normalize_unit(target_unit) \
                                and not _config._units_equivalent(range_unit, target_unit):
                            converted_low, converted_high = _config._convert_ref_range(
                                dp.canonical_name, low, high, range_unit, target_unit)
                            if converted_low is None and converted_high is None:
                                return {"status": "skipped",
                                        "detail": (f"cannot convert the reference range from "
                                                   f"'{range_unit}' to '{target_unit}'"),
                                        "changed": changed}
                            low, high = converted_low, converted_high
            if reference_bounds_error(low, high):
                return {"status": "skipped",
                        "detail": "reference minimum must not exceed maximum", "changed": changed}
        new_range = (low, high)

    if new_range is _UNSET and reference_bounds_error(dp.ref_low, dp.ref_high):
        return {"status": "skipped",
                "detail": "stored reference bounds are reversed", "changed": changed}

    new_value = _UNSET
    new_qualitative_value = _UNSET
    new_value_kind = _UNSET
    new_value_raw = _UNSET
    if value is not _UNSET and qualitative_value is not _UNSET:
        return {"status": "skipped",
                "detail": "supply either value or qualitative_value, not both",
                "changed": changed}
    if qualitative_value is not _UNSET:
        parsed = _parse_result_for_edit(
            qualitative_value, target_unit, registry, dp.canonical_name,
            free_text=True)
        if parsed["error"] or parsed["value_kind"] == "numeric":
            return {"status": "skipped",
                    "detail": "qualitative_value must be a qualitative result",
                    "changed": changed}
        new_value = parsed["value"]
        new_qualitative_value = parsed["qualitative_value"]
        new_value_kind = parsed["value_kind"]
        new_value_raw = parsed["value_raw"]
    elif value is not _UNSET:
        parsed = _parse_result_for_edit(
            value, target_unit, registry, dp.canonical_name,
            free_text=dp.value is None)
        if parsed["error"]:
            return {"status": "skipped",
                    "detail": ("a range belongs in the reference field, not the value"
                               if parsed["error"] == "range_not_a_value"
                               else "value is not a number or known qualitative result"),
                    "changed": changed}
        new_value = parsed["value"]
        new_qualitative_value = parsed["qualitative_value"]
        new_value_kind = parsed["value_kind"]
        # Preserve the existing no-op behavior for a clean numeric edit. When
        # the numeric value changes, retain the exact newly entered text.
        new_value_raw = (parsed["value_raw"]
                         if parsed["value_kind"] != "numeric" or dp.value != parsed["value"]
                         else dp.value_raw)

    # Use a transient probe for the unit conversion. Explicit range cells are
    # already in the target unit, so the old stored range is excluded from the
    # probe; an explicit value likewise replaces the converted old value below.
    # Nothing on the persistent row is mutated until every field has passed.
    probe = DataPoint(
        canonical_name=dp.canonical_name,
        value=dp.value,
        unit=dp.unit,
        ref_low=None if new_range is not _UNSET else dp.ref_low,
        ref_high=None if new_range is not _UNSET else dp.ref_high,
    )
    if new_unit is not _UNSET:
        if new_unit is not None and new_unit != (clean_unit(dp.unit) or ""):
            if not _set_dp_unit(
                    probe, new_unit,
                    convert_value=new_value is _UNSET,
                    convert_range=new_range is _UNSET):
                return {"status": "skipped",
                        "detail": f"cannot convert to '{new_unit}'",
                        "changed": changed}
            dp.unit = probe.unit
            if new_value is _UNSET:
                dp.value = probe.value
            if new_range is _UNSET:
                dp.ref_low, dp.ref_high = probe.ref_low, probe.ref_high
            changed.append("unit")
        elif new_unit is None and dp.unit:
            dp.unit = None
            changed.append("unit")
        elif new_unit is not None and dp.unit != new_unit:
            dp.unit = new_unit
            changed.append("unit")

    if new_range is not _UNSET:
        low, high = new_range
        reference_changed = (
            dp.reference_raw != new_reference_raw
            or dp.reference_unit != new_reference_unit
            or dp.reference_status != new_reference_status
        )
        if (dp.ref_low, dp.ref_high) != (low, high) or reference_changed:
            dp.ref_low = float(low) if low is not None else None
            dp.ref_high = float(high) if high is not None else None
            dp.reference_raw = new_reference_raw
            dp.reference_unit = new_reference_unit
            dp.reference_status = new_reference_status
            changed.append("ref_range")

    if new_value is not _UNSET:
        old_value_kind = dp.value_kind or (
            "numeric" if dp.value is not None else "missing")
        result_changed = (
            dp.value != new_value
            or dp.qualitative_value != new_qualitative_value
            or old_value_kind != new_value_kind
            or dp.value_raw != new_value_raw
        )
        if result_changed:
            dp.value = new_value
            dp.qualitative_value = new_qualitative_value
            dp.value_kind = new_value_kind
            dp.value_raw = new_value_raw
            changed.append("value")

    if not changed:
        return {"status": "unchanged", "detail": "", "changed": []}

    recompute_abnormal(dp)
    _record_user_correction(session, dp)
    # A hand-edit supersedes any pending machine suggestion about the same row:
    # leaving it pending would offer to overwrite the value the user just typed.
    _dismiss_findings_for_data_points(session, [dp.id], patient_id)
    session.commit()
    return {"status": "applied", "detail": ", ".join(changed), "changed": changed}


def _dismiss_findings_for_data_points(
        session: SASession, dp_ids: list[int], patient_id: int) -> int:
    """Dismiss pending data-point findings owned by ``patient_id``.

    Used after a manual correction. The finding stays in the table as
    'dismissed' rather than being deleted, so the history still shows that the
    pipeline suspected this cell — and the Mapping tab's 'clear resolved'
    housekeeping removes it on the user's next explicit click.

    Both the finding owner and each target row are checked. A stale finding
    whose id now refers to another patient's row must not be dismissed or used
    to keep that row quarantined.

    A hand-edit is also a review verdict: the extraction quarantine
    (``needs_review``) is lifted from every row that no OTHER pending finding
    still targets (see :func:`_clear_review_for_data_points`).
    """
    if not dp_ids:
        return 0
    wanted = {i for i in dp_ids if isinstance(i, int)}
    dismissed = 0
    for f in (
        session.query(DataQualityFinding)
        .filter(DataQualityFinding.status == "pending",
                DataQualityFinding.target_type == "data_point",
                DataQualityFinding.patient_id == patient_id)
        .all()
    ):
        try:
            ids = json.loads(f.data_point_ids) if f.data_point_ids else []
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(ids, list):
            continue
        owned_ids = {
            dp.id for dp in _finding_data_points_owned(session, f, ids)
        }
        if wanted & owned_ids:
            f.status = "dismissed"
            dismissed += 1
    _clear_review_for_data_points(session, dp_ids, patient_id)
    return dismissed


def _clear_review_for_data_points(
        session: SASession, dp_ids: list[int], patient_id: int) -> int:
    """Lift one patient's extraction quarantine when no pending finding remains.

    A quarantined row (``needs_review``) is held out of every analysis while a
    pending finding explains WHY. Once that finding is resolved — accepted,
    dismissed, or superseded by a hand-edit — the verdict is in and the row
    rejoins the analyses. A row several findings target stays quarantined until
    the LAST one is resolved, so one dismiss cannot silently re-activate a row
    another check still disputes. Structural column errors are the exception:
    they require an explicit staged-review verdict because dismissing their
    finding does not establish a trustworthy series identity. Caller commits.

    ``patient_id`` is mandatory: pending findings and target rows from other
    patients must never influence this decision.
    """
    if not dp_ids:
        return 0
    wanted = {i for i in dp_ids if isinstance(i, int)}
    still_pending: set[int] = set()
    for f in (
        session.query(DataQualityFinding)
        .filter(DataQualityFinding.status == "pending",
                DataQualityFinding.target_type == "data_point",
                DataQualityFinding.patient_id == patient_id)
        .all()
    ):
        try:
            ids = json.loads(f.data_point_ids) if f.data_point_ids else []
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(ids, list):
            continue
        owned_ids = {
            dp.id for dp in _finding_data_points_owned(session, f, ids)
        }
        still_pending.update(owned_ids & wanted)
    # The same doubt can be recorded on the review entry instead of the row.
    still_pending.update(
        dp_id for (dp_id,) in session.query(ExtractionEntry.activated_data_point_id)
        .join(DataQualityFinding,
              DataQualityFinding.extraction_entry_id == ExtractionEntry.id)
        .filter(DataQualityFinding.status == "pending",
                DataQualityFinding.target_type == "extraction_entry",
                DataQualityFinding.patient_id == patient_id,
                ExtractionEntry.patient_id == patient_id,
                ExtractionEntry.activated_data_point_id.in_(wanted)))
    cleared = 0
    for dp_id in wanted - still_pending:
        dp = session.get(DataPoint, dp_id)
        if dp is None or not dp.needs_review:
            continue
        report = session.get(Report, dp.report_id)
        if report is None or report.patient_id != patient_id:
            continue
        # Structural column errors need an explicit staged-review verdict,
        # not merely dismissal of the machine finding or a value-only edit.
        # Otherwise a dismiss could reactivate a value whose series identity
        # is untrustworthy, including rows that were not separately disabled.
        if dp.review_reason in _config.STRUCTURAL_REVIEW_REASONS:
            continue
        dp.needs_review = False
        dp.review_reason = None
        cleared += 1
    return cleared


def _owned_extraction_entry(session: SASession, entry_id: int, patient_id: int):
    """Return an entry only when BOTH its denormalised owner and its report
    belong to ``patient_id``.  The report check matters for imported or manually
    repaired rows whose patient_id and report.patient_id have drifted apart.
    """
    return (
        session.query(ExtractionEntry)
        .join(Report, ExtractionEntry.report_id == Report.id)
        .filter(
            ExtractionEntry.id == entry_id,
            ExtractionEntry.patient_id == patient_id,
            Report.patient_id == patient_id,
        )
        .first()
    )


def _entry_data_point(session: SASession, entry: ExtractionEntry):
    """Find the measurement activated by an entry, including rows projected by
    the Phase 3.1 backfill.  A rejected entry deliberately has a NULL link; its
    disabled DataPoint is then recovered by the stable (report, entry_uid) key.
    """
    dp = None
    if entry.activated_data_point_id is not None:
        candidate = session.get(DataPoint, entry.activated_data_point_id)
        if candidate is not None and candidate.report_id == entry.report_id:
            dp = candidate
    if dp is None and entry.entry_uid:
        dp = (
            session.query(DataPoint)
            .filter(DataPoint.report_id == entry.report_id,
                    DataPoint.entry_uid == entry.entry_uid)
            .first()
        )
    if dp is None and entry.entry_uid:
        # Phase 3.1 synthetic ids are ``{report_id}:dp:{data_point_id}``.
        # A rejected backfilled row has its activated link cleared, so use the
        # id embedded in that synthetic identity to recover the disabled row.
        prefix = f"{entry.report_id}:dp:"
        if entry.entry_uid.startswith(prefix):
            try:
                candidate = session.get(DataPoint, int(entry.entry_uid[len(prefix):]))
            except ValueError:
                candidate = None
            if candidate is not None and candidate.report_id == entry.report_id:
                dp = candidate
    return dp


def _dismiss_entry_findings(session: SASession, entry: ExtractionEntry, dp) -> int:
    """Resolve the machine suggestions superseded by a human review verdict."""
    dismissed = (
        session.query(DataQualityFinding)
        .filter(DataQualityFinding.status == "pending",
                DataQualityFinding.extraction_entry_id == entry.id,
                DataQualityFinding.patient_id == entry.patient_id)
        .update({"status": "dismissed"}, synchronize_session=False)
    )
    if dp is not None:
        dismissed += _dismiss_findings_for_data_points(
            session, [dp.id], entry.patient_id)
    return dismissed


def _review_corrected_values(session: SASession, entry: ExtractionEntry,
                             value, unit, ref_range, ref_low=_UNSET,
                             ref_high=_UNSET, qualitative_value=_UNSET):
    """Validate a staged correction using the active editor's semantics.

    Returns the complete replacement measurement fields and an error. No
    entry or active DataPoint is mutated until every supplied field validates.
    """
    probe = DataPoint(
        canonical_name=entry.canonical_name or entry.original_name or "",
        value=entry.value,
        unit=entry.unit,
        ref_low=entry.ref_low,
        ref_high=entry.ref_high,
    )
    registry = get_registry(session)

    new_unit = _UNSET
    if unit is not _UNSET:
        raw_unit = "" if unit is None else str(unit)
        if raw_unit.strip():
            cleaned = _config.sanitize_unit(raw_unit)
            if cleaned is None:
                return None, f"'{raw_unit.strip()}' is not a unit"
            new_unit = _config.canonicalize_unit(
                probe.canonical_name, cleaned, registry=registry)
        else:
            new_unit = None

    target_unit = probe.unit if new_unit is _UNSET else new_unit
    new_range = _UNSET
    new_reference_raw = entry.reference_raw
    new_reference_unit = entry.reference_unit
    new_reference_status = entry.reference_status
    separate_bounds = ref_low is not _UNSET or ref_high is not _UNSET
    if separate_bounds and ref_range is not _UNSET:
        return None, "supply either ref_range or separate ref bounds, not both"
    if separate_bounds:
        low, high = entry.ref_low, entry.ref_high
        if ref_low is not _UNSET:
            low, err = _parse_reference_bound(ref_low, target_unit)
            if err:
                return None, f"invalid reference minimum: {ref_low}"
        if ref_high is not _UNSET:
            high, err = _parse_reference_bound(ref_high, target_unit)
            if err:
                return None, f"invalid reference maximum: {ref_high}"
        if reference_bounds_error(low, high):
            return None, "reference minimum must not exceed maximum"
        new_range = (low, high)
        new_reference_raw = _format_reference_bounds(low, high)
        new_reference_unit = None
        new_reference_status = "missing" if low is None and high is None else "numeric"
    elif ref_range is not _UNSET:
        low = high = None
        new_reference_raw = None
        new_reference_unit = None
        new_reference_status = "missing" if ref_range is None else "numeric"
        if isinstance(ref_range, (tuple, list)):
            raw_low, raw_high = (list(ref_range) + [None, None])[:2]
            low, err_low = _parse_reference_bound(raw_low, target_unit)
            high, err_high = _parse_reference_bound(raw_high, target_unit)
            if err_low or err_high:
                return None, "reference bounds must be numbers"
            if reference_bounds_error(low, high):
                return None, "reference minimum must not exceed maximum"
            new_reference_raw = _format_reference_bounds(low, high)
            new_reference_status = "missing" if low is None and high is None else "numeric"
        else:
            raw = "" if ref_range is None else str(ref_range)
            if raw.strip():
                if is_qualitative_reference(raw):
                    new_reference_raw = raw
                    new_reference_status = "qualitative"
                else:
                    low, high, range_unit = _parse_ref_range(raw, target_unit)
                    if low is None and high is None:
                        return None, f"could not read a range from '{raw.strip()}'"
                    new_reference_raw = raw
                    new_reference_unit = range_unit
                    if range_unit:
                        if not target_unit:
                            return None, ("the range names a unit but the measurement "
                                          "has no unit; supply the unit explicitly")
                        if normalize_unit(range_unit) != normalize_unit(target_unit) \
                                and not _config._units_equivalent(range_unit, target_unit):
                            converted_low, converted_high = _config._convert_ref_range(
                                probe.canonical_name, low, high, range_unit, target_unit)
                            if converted_low is None and converted_high is None:
                                return None, (f"cannot convert the reference range from "
                                              f"'{range_unit}' to '{target_unit}'")
                            low, high = converted_low, converted_high
            if reference_bounds_error(low, high):
                return None, "reference minimum must not exceed maximum"
        new_range = (low, high)

    if new_range is _UNSET and reference_bounds_error(probe.ref_low, probe.ref_high):
        return None, "stored reference bounds are reversed"

    new_value = _UNSET
    new_qualitative_value = _UNSET
    new_value_kind = _UNSET
    new_value_raw = _UNSET
    if value is not _UNSET and qualitative_value is not _UNSET:
        return None, "supply either value or qualitative_value, not both"
    if qualitative_value is not _UNSET:
        parsed = _parse_result_for_edit(
            qualitative_value, target_unit, registry, probe.canonical_name,
            free_text=True)
        if parsed["error"] or parsed["value_kind"] == "numeric":
            return None, "qualitative_value must be a qualitative result"
        new_value = parsed["value"]
        new_qualitative_value = parsed["qualitative_value"]
        new_value_kind = parsed["value_kind"]
        new_value_raw = parsed["value_raw"]
    elif value is not _UNSET:
        parsed = _parse_result_for_edit(
            value, target_unit, registry, probe.canonical_name,
            free_text=entry.value is None)
        if parsed["error"]:
            return None, ("a range belongs in the reference field, not the value"
                          if parsed["error"] == "range_not_a_value"
                          else "value is not a number or known qualitative result")
        new_value = parsed["value"]
        new_qualitative_value = parsed["qualitative_value"]
        new_value_kind = parsed["value_kind"]
        new_value_raw = (parsed["value_raw"]
                         if parsed["value_kind"] != "numeric" or entry.value != parsed["value"]
                         else entry.value_raw)

    if new_range is not _UNSET:
        probe.ref_low = probe.ref_high = None
    if new_unit is not _UNSET:
        if new_unit is not None and new_unit != (clean_unit(probe.unit) or ""):
            if not _set_dp_unit(
                    probe, new_unit,
                    convert_value=new_value is _UNSET,
                    convert_range=new_range is _UNSET):
                return None, f"cannot convert to '{new_unit}'"
        elif new_unit is None and probe.unit:
            probe.unit = None
        elif new_unit is not None:
            probe.unit = new_unit

    if new_value is not _UNSET:
        probe.value = new_value
    if new_range is not _UNSET:
        probe.ref_low = float(new_range[0]) if new_range[0] is not None else None
        probe.ref_high = float(new_range[1]) if new_range[1] is not None else None
    result_kind = (new_value_kind if new_value_kind is not _UNSET
                   else entry.value_kind or (
                       "qualitative" if entry.qualitative_value
                       else ("numeric" if probe.value is not None else "missing")))
    result_qualitative = (new_qualitative_value if new_qualitative_value is not _UNSET
                          else entry.qualitative_value)
    result_raw = new_value_raw if new_value_raw is not _UNSET else entry.value_raw
    return (probe.value, probe.unit, probe.ref_low, probe.ref_high,
            new_reference_raw, new_reference_unit, new_reference_status,
            result_qualitative, result_kind, result_raw), None


def _parse_result_column_date(value) -> datetime | None:
    """Parse the date forms accepted in a declared result-column header."""
    if value is None or isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%Y/%m/%d",
                "%d/%m/%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _raw_result_column_options(columns: list) -> list[dict]:
    """Recover result-column choices from a raw declared layout.

    The extractor assigns a free positional index when two result declarations
    reuse an index.  The raw JSON retains the original declarations, so using
    only unique declared indices would hide the very repaired column a reviewer
    needs to select.  Mirror that deterministic assignment here, while keeping
    the ``repaired`` marker for the UI to explain the choice.  No entry identity
    or list position is inferred; this only describes columns declared on the
    page.
    """
    declared_indices = []
    for pos, column in enumerate(columns):
        raw_index = column.get("index") if isinstance(column, dict) else None
        declared_indices.append(
            raw_index if isinstance(raw_index, int) and not isinstance(raw_index, bool)
            else pos
        )
    occupied = set(declared_indices)
    result_columns = {}
    for pos, column in enumerate(columns):
        if not isinstance(column, dict) or column.get("role") != "result":
            continue
        declared_index = declared_indices[pos]
        assigned_index = declared_index
        if assigned_index in result_columns:
            candidate = pos
            if candidate in occupied:
                candidate = 0
                while candidate in occupied:
                    candidate += 1
            assigned_index = candidate
            occupied.add(assigned_index)
        header = (column.get("header") or "").strip() or None
        raw_date = column.get("result_date") or header
        result_columns[assigned_index] = {
            "index": assigned_index,
            "result_date": _parse_result_column_date(raw_date),
            "column_label": header,
            "declared_index": declared_index,
            "repaired": assigned_index != declared_index,
        }
    return list(result_columns.values())


def _entry_result_column_options(session: SASession, entry: ExtractionEntry) -> list[dict]:
    """Return declared result columns for this entry's own report page.

    Raw extraction JSON is authoritative when available. For older/manual
    fixtures without that JSON, a unique stored sibling assignment is a safe
    fallback. Duplicate declarations are represented by the extractor's
    deterministic free-index repair, not silently discarded.
    """
    report = session.get(Report, entry.report_id)
    if report is None:
        return []
    raw_options = []
    if report.raw_text:
        try:
            payload = json.loads(report.raw_text)
            pages = payload.get("pages") if isinstance(payload, dict) else None
            page = pages[entry.page_idx] if isinstance(pages, list) \
                and isinstance(entry.page_idx, int) \
                and 0 <= entry.page_idx < len(pages) else None
            columns = page.get("columns") if isinstance(page, dict) else None
        except (json.JSONDecodeError, TypeError, AttributeError):
            columns = None
        if isinstance(columns, list):
            raw_options = _raw_result_column_options(columns)
    if raw_options:
        return raw_options

    # Legacy fallback: only a single, consistent stored assignment per index.
    siblings = (
        session.query(ExtractionEntry)
        .filter(
            ExtractionEntry.report_id == entry.report_id,
            ExtractionEntry.page_idx == entry.page_idx,
            ExtractionEntry.column_index.isnot(None),
        )
        .all()
    )
    by_index = {}
    for sibling in siblings:
        by_index.setdefault(sibling.column_index, set()).add(
            (sibling.result_date, sibling.column_label))
    return [
        {"index": index, "result_date": next(iter(values))[0],
         "column_label": next(iter(values))[1],
         "declared_index": index, "repaired": False}
        for index, values in by_index.items() if len(values) == 1
    ]


def extraction_entry_series_options(session: SASession, entry_id: int,
                                    patient_id: int) -> list[dict]:
    """Return safe series-repair choices for one patient-owned entry.

    The ownership check is deliberately repeated here because this function is
    the UI boundary; a foreign entry id must not expose another patient's raw
    report layout.
    """
    entry = _owned_extraction_entry(session, entry_id, patient_id)
    if entry is None:
        return []
    return _entry_result_column_options(session, entry)


def _review_series_update(session: SASession, entry: ExtractionEntry,
                          column_index, result_date, column_label) -> tuple[dict | None, str | None]:
    """Validate a series repair before any review mutation takes place."""
    if column_index is _UNSET and result_date is _UNSET and column_label is _UNSET:
        return {}, None
    if column_index is _UNSET:
        return None, "a declared result column index is required for series repair"
    if column_index is None:
        if result_date not in (_UNSET, None) or column_label not in (_UNSET, None):
            return None, "clearing a series requires empty date and label"
        if _entry_result_column_options(session, entry):
            return None, "a declared result column must be selected"
        return {"column_index": None, "result_date": None, "column_label": None}, None
    if isinstance(column_index, bool) or not isinstance(column_index, int) or column_index < 0:
        return None, "result column index must be a non-negative integer"
    options = _entry_result_column_options(session, entry)
    matches = [option for option in options if option["index"] == column_index]
    if len(matches) != 1:
        return None, "the selected column is not unambiguously declared on this report page"
    option = matches[0]
    if result_date is not _UNSET:
        supplied_date = _parse_result_column_date(result_date)
        if supplied_date != option["result_date"]:
            return None, "the supplied result date does not match the declared column"
    if column_label is not _UNSET:
        supplied_label = (column_label or "").strip() or None
        if supplied_label != option["column_label"]:
            return None, "the supplied column label does not match the declared column"
    update = {
        "column_index": option["index"],
        "result_date": option["result_date"],
        "column_label": option["column_label"],
    }

    # A repair must not create a new duplicate series.  Check both staged
    # entries and active measurements: staged rows have no DataPoint yet, while
    # legacy/backfilled rows may already have one.  Rejected entries and
    # disabled/quarantined measurements do not occupy an active series.
    proposed_index = update["column_index"]
    if proposed_index is not None:
        def marker_keys(row):
            return {
                str(value).strip().lower()
                for value in (getattr(row, "canonical_name", None),
                              getattr(row, "original_name", None))
                if value
            }

        own_keys = marker_keys(entry)
        siblings = session.query(ExtractionEntry).filter(
            ExtractionEntry.report_id == entry.report_id,
            ExtractionEntry.page_idx == entry.page_idx,
            ExtractionEntry.column_index == proposed_index,
            ExtractionEntry.id != entry.id,
            ExtractionEntry.review_status != "rejected",
        ).all()
        if any(marker_keys(sibling) & own_keys for sibling in siblings):
            return None, "another entry already uses this result column for the same marker"
        active_dps = session.query(DataPoint).filter(
            DataPoint.report_id == entry.report_id,
            DataPoint.column_index == proposed_index,
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
        ).all()
        for dp in active_dps:
            if dp.id == entry.activated_data_point_id or dp.entry_uid == entry.entry_uid:
                continue
            if marker_keys(dp) & own_keys:
                return None, "an active measurement already uses this result column for the same marker"
    return update, None


def _apply_review_decision(session: SASession, entry_id: int, patient_id: int,
                           action: str, value=_UNSET, unit=_UNSET,
                           ref_range=_UNSET, ref_low=_UNSET, ref_high=_UNSET,
                           qualitative_value=_UNSET, column_index=_UNSET,
                           result_date=_UNSET, column_label=_UNSET) -> dict:
    """Apply one review verdict without committing (shared by single + bulk)."""
    entry = _owned_extraction_entry(session, entry_id, patient_id)
    if entry is None:
        return {"status": "not_found", "detail": "extraction entry not found",
                "entry_id": entry_id, "data_point_id": None}
    if action not in {"confirm", "correct", "reject"}:
        return {"status": "skipped", "detail": "unknown review action",
                "entry_id": entry.id, "data_point_id": None}
    if action == "confirm" and entry.review_status == "confirmed":
        return {"status": "unchanged", "detail": "already confirmed",
                "entry_id": entry.id,
                "data_point_id": entry.activated_data_point_id}
    if action == "confirm" and entry.review_reason == "malformed_value" \
            and entry.value is None:
        return {"status": "skipped",
                "detail": "correct the malformed value before confirming",
                "entry_id": entry.id, "data_point_id": None}
    if action == "confirm" and reference_bounds_error(entry.ref_low, entry.ref_high):
        return {"status": "skipped",
                "detail": "correct the reversed reference bounds before confirming",
                "entry_id": entry.id, "data_point_id": None}
    series_supplied = not (
        column_index is _UNSET and result_date is _UNSET and column_label is _UNSET)
    if action in {"confirm", "correct"} and not series_supplied \
            and entry.review_reason in _config.STRUCTURAL_REVIEW_REASONS:
        # A structural series finding must not be confirmed merely by clicking
        # Confirm.  The UI supplies a declared-column choice; direct API callers
        # must supply the same validated repair rather than bypassing it.
        options = _entry_result_column_options(session, entry)
        if options or entry.column_index is not None:
            return {"status": "skipped",
                    "detail": "select a declared result column before confirming or correcting",
                    "entry_id": entry.id, "data_point_id": None}
    series_update, series_error = _review_series_update(
        session, entry, column_index, result_date, column_label)
    if series_error:
        return {"status": "skipped", "detail": series_error,
                "entry_id": entry.id, "data_point_id": None}
    if action == "reject" and series_update:
        return {"status": "skipped",
                "detail": "reject the entry before changing its series; repair it with Correct instead",
                "entry_id": entry.id, "data_point_id": None}

    corrected_values = None
    if action == "correct":
        corrected_values, error = _review_corrected_values(
            session, entry, value, unit, ref_range,
            ref_low=ref_low, ref_high=ref_high,
            qualitative_value=qualitative_value)
        if error:
            return {"status": "skipped", "detail": error,
                    "entry_id": entry.id, "data_point_id": None}

    dp = _entry_data_point(session, entry)
    now = datetime.utcnow()

    if action == "reject":
        # Resolve suggestions first: _dismiss_findings_for_data_points lifts
        # needs_review, but a rejected legacy row must remain excluded.
        _dismiss_entry_findings(session, entry, dp)
        if dp is not None:
            # Keep the disabled row consistent with the rejected review entry.
            # This matters when reprocess reapplies a rejection to a fresh DP:
            # leaving the fresh number here would make the inactive row disagree
            # with the reading the user actually rejected.
            dp.canonical_name = entry.canonical_name or dp.canonical_name
            dp.original_name = entry.original_name
            dp.value = entry.value
            dp.unit = entry.unit
            dp.ref_low = entry.ref_low
            dp.ref_high = entry.ref_high
            dp.reference_raw = entry.reference_raw
            dp.reference_unit = entry.reference_unit
            dp.reference_status = entry.reference_status
            dp.result_date = entry.result_date
            dp.column_label = entry.column_label
            dp.column_index = entry.column_index
            dp.confidence = entry.confidence
            dp.value_raw = entry.value_raw
            dp.qualitative_value = entry.qualitative_value
            dp.value_kind = entry.value_kind
            dp.is_disabled = True
            dp.needs_review = True
            dp.review_reason = entry.review_reason or "rejected"
        entry.review_status = "rejected"
        entry.review_reason = None
        entry.reviewed_at = now
        entry.activated_data_point_id = None
        return {"status": "applied", "detail": "rejected",
                "entry_id": entry.id,
                "data_point_id": dp.id if dp is not None else None}

    if corrected_values is not None:
        (entry.value, entry.unit, entry.ref_low, entry.ref_high,
         entry.reference_raw, entry.reference_unit, entry.reference_status,
         entry.qualitative_value, entry.value_kind, entry.value_raw) = corrected_values
    if series_update:
        for field, value in series_update.items():
            setattr(entry, field, value)

    if dp is None:
        dp = DataPoint(
            report_id=entry.report_id,
            canonical_name=entry.canonical_name or entry.original_name or "",
            original_name=entry.original_name,
            value=entry.value,
            unit=entry.unit,
            ref_low=entry.ref_low,
            ref_high=entry.ref_high,
            reference_raw=entry.reference_raw,
            reference_unit=entry.reference_unit,
            reference_status=entry.reference_status,
            result_date=entry.result_date,
            column_label=entry.column_label,
            column_index=entry.column_index,
            entry_uid=entry.entry_uid,
            confidence=entry.confidence,
            value_raw=entry.value_raw,
            qualitative_value=entry.qualitative_value,
            value_kind=entry.value_kind,
            is_corrected=(action == "correct"),
        )
        session.add(dp)
        session.flush()  # activated_data_point_id needs the real id
    else:
        # Synchronise a backfilled/previously rejected row with the reviewed
        # entry.  This also reactivates a row disabled by an earlier Reject.
        dp.canonical_name = entry.canonical_name or dp.canonical_name
        dp.original_name = entry.original_name
        dp.value = entry.value
        dp.unit = entry.unit
        dp.ref_low = entry.ref_low
        dp.ref_high = entry.ref_high
        dp.reference_raw = entry.reference_raw
        dp.reference_unit = entry.reference_unit
        dp.reference_status = entry.reference_status
        dp.result_date = entry.result_date
        dp.column_label = entry.column_label
        dp.column_index = entry.column_index
        dp.confidence = entry.confidence
        dp.value_raw = entry.value_raw
        dp.qualitative_value = entry.qualitative_value
        dp.value_kind = entry.value_kind
        dp.is_disabled = False
        dp.needs_review = False
        dp.review_reason = None
        if action == "correct":
            dp.is_corrected = True

    recompute_abnormal(dp)
    _dismiss_entry_findings(session, entry, dp)
    entry.review_status = "corrected" if action == "correct" else "confirmed"
    entry.review_reason = None
    entry.reviewed_at = now
    entry.activated_data_point_id = dp.id
    return {"status": "applied",
            "detail": "corrected and activated" if action == "correct" else "confirmed and activated",
            "entry_id": entry.id, "data_point_id": dp.id}


def review_extraction_entry(session: SASession, entry_id: int, patient_id: int,
                            action: str, *, value=_UNSET, unit=_UNSET,
                            ref_range=_UNSET, ref_low=_UNSET, ref_high=_UNSET,
                            qualitative_value=_UNSET, column_index=_UNSET,
                            result_date=_UNSET, column_label=_UNSET) -> dict:
    """Confirm, correct or reject one patient-owned staging entry.

    Confirmation creates (or reactivates) exactly one DataPoint, recomputes its
    abnormality and resolves the findings superseded by the verdict.  The write
    is patient-scoped and committed only when a change was applied.
    """
    result = _apply_review_decision(
        session, entry_id, patient_id, action,
        value=value, unit=unit, ref_range=ref_range,
        ref_low=ref_low, ref_high=ref_high,
        qualitative_value=qualitative_value, column_index=column_index,
        result_date=result_date, column_label=column_label)
    if result["status"] == "applied":
        session.commit()
    return result


def bulk_review_extraction_entries(session: SASession, entry_ids: list[int],
                                   patient_id: int, action: str = "confirm") -> dict:
    """Apply several review verdicts in ONE transaction.

    Invalid entries are reported as skipped without blocking valid siblings;
    an unexpected exception rolls back the whole bulk operation.
    """
    results = []
    applied = 0
    try:
        for entry_id in entry_ids:
            result = _apply_review_decision(session, entry_id, patient_id, action)
            results.append(result)
            applied += result["status"] == "applied"
        if applied:
            session.commit()
    except Exception:
        session.rollback()
        raise
    return {"applied": applied, "results": results}


def set_report_artifact_disabled(session, artifact_id: int, disabled: bool, *,
                                 patient_id: int) -> ReportArtifact | None:
    """Enable/disable one report artifact owned by ``patient_id``.

    Disabled artifacts are excluded from every LLM analysis (summary, risk
    assessment, chat) — the same rule as disabled measurements. Enabling is
    also the explicit review verdict for a staged artifact: it clears the
    pipeline's review quarantine. Any artifact-derived risk flag is removed
    immediately so the Risks tab reflects the change without waiting for a full
    refresh. The report ownership check is mandatory.
    """
    art = session.get(ReportArtifact, artifact_id)
    if art is None:
        return None
    report = session.get(Report, art.report_id)
    if report is None or report.patient_id != patient_id:
        return None
    art.is_disabled = bool(disabled)
    if not disabled:
        art.needs_review = False
    if disabled:
        # Delete only flags belonging to this artifact. New flags carry the
        # stable artifact_id; legacy NULL links are considered only when the
        # report has exactly one artifact, where attribution is unambiguous.
        flags = (
            session.query(RiskFlag)
            .filter(
                RiskFlag.report_id == art.report_id,
                RiskFlag.category == "report_artifact",
                RiskFlag.data_point_id.is_(None),
            )
            .all()
        )
        linked_ids = [flag.id for flag in flags if flag.artifact_id == art.id]
        artifact_count = session.query(ReportArtifact).filter(
            ReportArtifact.report_id == art.report_id
        ).count()
        if not linked_ids and artifact_count == 1:
            linked_ids = [flag.id for flag in flags if flag.artifact_id is None]
        if linked_ids:
            session.query(RiskFlag).filter(RiskFlag.id.in_(linked_ids)).delete(
                synchronize_session=False
            )
    session.commit()
    return art


def get_custom_biomarkers(session: SASession) -> list[str]:
    return [cb.name for cb in session.query(CustomBiomarker).order_by(CustomBiomarker.name).all()]


def add_custom_biomarker(session: SASession, name: str) -> bool:
    name = name.strip()
    if not name:
        return False
    existing = session.query(CustomBiomarker).filter(CustomBiomarker.name == name).first()
    if existing:
        return False
    session.add(CustomBiomarker(name=name))
    session.commit()
    return True


def _canonical_base(name: str) -> str:
    """Extract the base name from a canonical biomarker name by stripping the unit suffix in parens.

    'Hämoglobin (Hb)' → 'Hämoglobin'
    'HbA1c (%)' → 'HbA1c'
    'CRP' → 'CRP'
    """
    if "(" in name and name.endswith(")"):
        return name[:name.rfind("(")].strip()
    return name


def normalize_canonical_name(name: str) -> str:
    """Normalize a canonical name for case-insensitive comparison."""
    return _canonical_base(name.strip().lower())


def clean_unit(unit: str | None) -> str | None:
    """Collapse stray internal whitespace in a unit for storage.

    OCR/LLM extraction sometimes emits a unit with a space inside it
    ('ml/ min' instead of 'ml/min'). Lab units never contain meaningful
    internal spaces, so removing every whitespace run is safe. Case is
    preserved for display (case-insensitive matching is normalize_unit's
    job); an all-whitespace unit becomes None.
    """
    if unit is None:
        return None
    cleaned = re.sub(r"\s+", "", unit)
    return cleaned or None


def normalize_unit(unit: str | None) -> str | None:
    """Normalize a unit for case-insensitive comparison.

    Lower-cases AND collapses internal whitespace, so 'ml/ min', 'ml /min'
    and 'ml/min' all compare equal. Without the whitespace collapse a stray
    space inside a unit splits one biomarker into two merge groups (the
    grouping key in get_unique_biomarker_groups includes the unit), so the
    auto-merge never even sees them as candidates.
    """
    if unit is None:
        return None
    return re.sub(r"\s+", "", unit).lower()


def get_unique_biomarker_groups(session: SASession, patient_id: int) -> list[dict]:
    """Get groups of biomarker names that should potentially be merged.

    Groups by (lowered base name, lowered unit) to ensure only truly
    duplicate variants are grouped. Variants with genuinely different
    units (e.g. '%' vs 'mmol/mol' for HbA1c) are kept in separate groups
    and will NOT be merged.

    A merge is only suggested when:
    - The base name (canonical name without unit suffix) matches case-insensitively AND
    - The unit is the same when lowered (only casing differences allowed)

    This means:
    - "HB" (g/dl) and "Hb" (g/dl) → 2 variants, same base + same unit → MERGE suggested
    - "HbA1c (%)" and "HbA1c (%)" (MG/dl) → 2 variants, same base + same unit → MERGE suggested
    - "HbA1c (%)" and "HbA1c (mmol/mol)" → 2 groups, different units → NO MERGE
    - "Glucose" (mg/dl) and "Glucose" (mmol/l) → 2 groups, different units → NO MERGE
    - "Glucose" (mg/dl) and "Glu" (mg/dl) → 2 variants, same base + same unit → MERGE suggested
    """
    # Get all distinct (canonical_name, unit) pairs with counts
    pairs = (
        session.query(
            DataPoint.canonical_name,
            DataPoint.unit,
            func.count(DataPoint.id).label("cnt"),
        )
        .join(Report)
        .filter(Report.patient_id == patient_id)
        .group_by(DataPoint.canonical_name, DataPoint.unit)
        .all()
    )

    # Group by (lowered base name, lowered unit) — only group when both match
    groups: dict[str, dict] = {}
    for canon_name, unit, cnt in pairs:
        base = _canonical_base(canon_name).lower()
        norm_unit = normalize_unit(unit)
        group_key = f"{base}|{norm_unit}"
        if group_key not in groups:
            groups[group_key] = {"base_key": base, "variants": [], "total_count": 0}
        groups[group_key]["variants"].append({
            "name": canon_name,
            "unit": unit,
            "count": cnt,
        })
        groups[group_key]["total_count"] += cnt

    return [g for g in groups.values() if len(g["variants"]) > 1]


# ── Deterministic typo/variant detection (no LLM) ────────────────────────────
#
# Name resolution at extraction time is exact-or-alias only, so an OCR typo
# ('Trigylceride' for 'Triglyceride') becomes its own canonical name and splits
# one biomarker across several entries. get_unique_biomarker_groups() cannot
# help: its grouping key is the exact base name, so the variants never even land
# in one group. The only detector was the LLM duplicate check, which has to
# notice the pair itself among ~94 canonical names — small models routinely
# return nothing. find_variant_candidates() replaces that guesswork with a
# string-similarity pre-pass: it always produces the candidate pairs, and the
# LLM (when available) only has to CONFIRM a short list instead of finding it.

# Similarity below this is not treated as a plausible typo. 0.80 catches
# 'Trigylceride' (0.83) and 'Tryglyceride' (0.92) while staying clear of
# deliberately distinct names; the curated-name guard below is what actually
# protects near-identical-but-different markers like HDL/LDL-Cholesterin.
VARIANT_MIN_RATIO = 0.80
# Below this length, single-character differences are far too common between
# genuinely different markers (abbreviations, 'T3'/'T4') to be worth flagging.
VARIANT_MIN_KEY_LEN = 5


def _variant_key(name: str) -> str:
    """Comparison key for similarity matching: base name, lowercased, alnum only.

    Strips the unit suffix in parens and every non-alphanumeric character, so
    casing, spacing and punctuation ('HDL-Cholesterin' vs 'hdl cholesterin')
    never affect the ratio — only the letters do.
    """
    return re.sub(r"[^0-9a-z]", "", _canonical_base(name).lower())


def _is_qualifier_pair(key_a: str, key_b: str) -> bool:
    """True when one key simply contains the other — a qualifier, not a typo.

    A typo changes characters in place ('trigylceride' vs 'triglyceride':
    neither contains the other). Appending a qualifier produces a different
    analyte, and string similarity scores those pairs very high precisely
    because most of the string is shared:
      'testosteron' ⊂ 'testosteronfrei'   (0.85) — total vs free testosterone
      'vitamind2'   ⊂ 'vitamind25oh'      (0.94) — D2 vs 25-OH-D
      'ldlcholesterin' ⊂ 'vldlcholesterin' (0.97) — LDL vs VLDL
    Rejecting containment removes that whole class of false positives.
    """
    return key_a in key_b or key_b in key_a


def _is_numbered_variant_pair(key_a: str, key_b: str) -> bool:
    """True when the two keys differ in their digits — numbered analytes.

    Subscript-style names are a family of distinct markers that share almost
    their entire string, so similarity alone cannot separate them:
      'interleukin6' vs 'interleukin8' (0.92) — and only IL-6 is curated, so the
        curated guard would let IL-8 be folded into IL-6
      'freiest3' vs 'freiest4', 'vitamind2' vs 'vitamind3', 'hemoglobina1c' vs
        'hemoglobina2c'
    Comparing the digit runs rejects every one of them. A typo that happens to
    corrupt a digit ('HbA1c' → 'HbA2c') is rejected too — deliberately, since
    HbA2 is a real, different marker.
    """
    return re.findall(r"\d+", key_a) != re.findall(r"\d+", key_b)


def _curated_name_keys() -> set[str]:
    """Comparison keys of the curated baseline registry (names + aliases).

    These are the deliberately distinct, human-curated markers. A name matching
    one is never used as a merge SOURCE: 'HDL-Cholesterin' and
    'LDL-Cholesterin' differ by ONE character (ratio 0.93) and string
    similarity must never propose folding one into the other. A name NOT in this
    set is either unregistered (a pipeline miss / typo) or a user- or
    LLM-created registry row — both fair game as merge candidates.
    """
    keys = set()
    for canonical, info in _config._CANONICAL_BIOMARKERS.items():
        keys.add(_variant_key(canonical))
        for alias in info.get("aliases", []):
            keys.add(_variant_key(alias))
    keys.discard("")
    return keys


def find_variant_candidates(
    session: SASession,
    patient_id: int,
    registry: dict | None = None,
    min_ratio: float = VARIANT_MIN_RATIO,
) -> list[dict]:
    """Find likely typo/variant duplicates among a patient's stored names — deterministically.

    For every distinct canonical name the patient actually has measurements for,
    compute the closest other name by string similarity and keep the pair when
    the ratio clears ``min_ratio``. Three guards keep genuinely different
    markers out of the results, because raw similarity alone cannot:
      1. at least one side must be a NON-curated name (see _curated_name_keys) —
         HDL-/LDL-/VLDL-Cholesterin or Freies T3/T4 are curated, so they can
         never be proposed as a merge source;
      2. neither key may contain the other (_is_qualifier_pair) — 'Testosteron'
         vs 'Testosteron frei' scores 0.85 but they are different analytes;
      3. the digit runs must match (_is_numbered_variant_pair) — 'Interleukin 8'
         vs 'Interleukin 6' scores 0.92 and only IL-6 is curated;
      4. names measured in the SAME report are distinct markers and are never
         paired (a panel reports Vitamin D2 and D3 side by side).

    Units are deliberately NOT part of the comparison key: an OCR typo can
    co-occur with a unit difference ('Trigylceride' in mmol/l vs 'Triglyceride'
    in mg/dl) and is still the same marker. The units each side was measured in
    are returned alongside the pair so the caller can show them — accepting a
    merge renames data points only and never converts or overwrites a unit.

    Merge targets are the active registry's canonical names first (so a typo
    folds into the correctly spelled entry even when that spelling never
    appears in the patient's data), then the patient's other stored names (so
    two typos of a marker that is missing from the registry still pair up).

    Returns a list of {'source', 'target', 'ratio', 'source_units',
    'target_units'} sorted by descending ratio. Advisory only — callers turn
    these into data-quality findings the user accepts or dismisses; nothing
    here mutates the DB.
    """
    if registry is None:
        registry = get_registry(session)

    rows = (
        session.query(DataPoint.canonical_name, func.count(DataPoint.id))
        .join(Report)
        .filter(Report.patient_id == patient_id)
        .group_by(DataPoint.canonical_name)
        .all()
    )
    # Distinct stored names, keyed by comparison key; measurement count breaks
    # ties when two typos of each other are the only candidates.
    stored: dict[str, tuple[str, int]] = {}
    for name, cnt in rows:
        if not name:
            continue
        key = _variant_key(name)
        if len(key) < VARIANT_MIN_KEY_LEN:
            continue
        prev = stored.get(key)
        if prev is None or cnt > prev[1]:
            stored[key] = (name, cnt)
    if len(stored) < 2:
        return []

    # Which reports each stored name appears in. Two names measured in the SAME
    # report are almost certainly distinct markers — a lab panel reports
    # HDL-/LDL-/VLDL-Cholesterin or Vitamin D2/D3 side by side, but never the
    # same marker twice under two spellings. This is the guard that string
    # similarity alone cannot provide: LDL vs VLDL-Cholesterin scores 0.966.
    report_ids_by_key: dict[str, set[int]] = {}
    units_by_key: dict[str, list[str]] = {}
    for name, rid, unit in (
        session.query(DataPoint.canonical_name, Report.id, DataPoint.unit)
        .join(Report, DataPoint.report_id == Report.id)
        .filter(Report.patient_id == patient_id)
        .distinct()
        .all()
    ):
        if not name:
            continue
        key = _variant_key(name)
        report_ids_by_key.setdefault(key, set()).add(rid)
        u = (unit or "").strip()
        if u and u not in units_by_key.setdefault(key, []):
            units_by_key[key].append(u)

    curated = _curated_name_keys()

    # Candidate targets: registry canonicals (correct spellings, real rows) plus
    # the patient's own stored names. Registry entries win ties.
    target_keys: dict[str, str] = {}
    for canonical in registry:
        key = _variant_key(canonical)
        if len(key) >= VARIANT_MIN_KEY_LEN:
            target_keys.setdefault(key, canonical)
    for key, (name, _cnt) in stored.items():
        target_keys.setdefault(key, name)

    candidates: dict[str, dict] = {}
    for key, (source, _cnt) in stored.items():
        if key in curated:
            continue  # curated marker — never fold a real marker into another
        src_reports = report_ids_by_key.get(key, set())
        best_key, best_ratio = None, 0.0
        for tkey, target_name in target_keys.items():
            if tkey == key:
                continue
            # One name is the other plus a qualifier → different analyte.
            if _is_qualifier_pair(key, tkey):
                continue
            # Numbered family (Interleukin 6/8, T3/T4) → different analyte.
            if _is_numbered_variant_pair(key, tkey):
                continue
            # Both sides measured in the same report → distinct markers.
            if src_reports & report_ids_by_key.get(tkey, set()):
                continue
            ratio = difflib.SequenceMatcher(None, key, tkey).ratio()
            if ratio > best_ratio:
                best_key, best_ratio = tkey, ratio
        if best_key is None or best_ratio < min_ratio:
            continue
        pair_id = "|".join(sorted((key, best_key)))
        entry = {
            "source": source,
            "target": target_keys[best_key],
            "ratio": round(best_ratio, 3),
            "source_units": sorted(units_by_key.get(key, [])),
            "target_units": sorted(units_by_key.get(best_key, [])),
            "_target_curated": best_key in curated,
            "_source_count": _cnt,
            "_pair": pair_id,
        }
        # One finding per unordered pair — two non-curated typos of each other
        # are each other's best match, so the pair is generated twice. Prefer
        # keeping the curated side as the target, then the name with more
        # measurements as the source (the rarer spelling is the typo).
        existing = candidates.get(pair_id)
        if existing is None or (entry["_target_curated"], entry["_source_count"]) > (
            existing["_target_curated"], existing["_source_count"]
        ):
            candidates[pair_id] = entry

    out = sorted(candidates.values(), key=lambda c: (-c["ratio"], c["source"]))
    for c in out:
        for internal in ("_target_curated", "_source_count", "_pair"):
            c.pop(internal, None)
    return out


def merge_canonical_names(session: SASession, patient_id: int, source_names: list[str], target_name: str) -> int:
    """Merge all data points matching any of source_names (case-insensitive) into target_name.

    Returns total count of updated rows.
    """
    source_lower = [n.strip().lower() for n in source_names if n.strip()]
    if not source_lower:
        return 0

    # Use a subquery to avoid join+update conflict in SQLAlchemy
    subq = (
        select(DataPoint.id)
        .join(Report)
        .where(
            Report.patient_id == patient_id,
            func.lower(DataPoint.canonical_name).in_(source_lower),
        )
    ).scalar_subquery()

    count = (
        session.query(DataPoint)
        .filter(DataPoint.id.in_(subq))
        .update({DataPoint.canonical_name: target_name}, synchronize_session="fetch")
    )
    session.commit()
    return count


def merge_two_biomarkers(session: SASession, patient_id: int, source_name: str, target_name: str) -> int:
    """Merge all data points from source_name (case-insensitive) into target_name.

    Returns count of updated rows.
    """
    source_lower = source_name.strip().lower()

    subq = (
        select(DataPoint.id)
        .join(Report)
        .where(
            Report.patient_id == patient_id,
            func.lower(DataPoint.canonical_name) == source_lower,
        )
    ).scalar_subquery()

    count = (
        session.query(DataPoint)
        .filter(DataPoint.id.in_(subq))
        .update({DataPoint.canonical_name: target_name}, synchronize_session="fetch")
    )
    session.commit()
    return count


def auto_merge_biomarkers(session: SASession, patient_id: int, llm_client=None) -> dict:
    """Perform automatic biomarker merging using the LLM to suggest canonical targets.

    All variant groups are sent to the LLM in a SINGLE call (see
    llm_client.suggest_merge_targets); per-group gaps fall back to
    _fallback_target/_fallback_unit heuristics.

    Returns a dict with:
        - groups: list of {variants, suggested_target} dicts (before merging)
        - merge_plan: list of {"variants", "suggested_target", "suggested_unit"}
        - merged_count: total data points migrated (after merging; 0 here —
          apply_merge_plan() performs the actual migration)
    """
    groups = get_unique_biomarker_groups(session, patient_id)
    if not groups:
        return {"groups": [], "merged_count": 0}

    from llm_client import _build_client, suggest_merge_targets

    if llm_client is None:
        llm_client = _build_client()

    # Active registry (honors accepted LLM proposals) for the canonical list
    registry = get_registry(session)
    canonical_names = sorted(registry.keys())

    # One LLM call for ALL groups; per-group gaps come back as None.
    try:
        llm_results = suggest_merge_targets(llm_client, groups, canonical_names)
    except Exception:
        llm_results = [None] * len(groups)

    merge_plan = []
    for group, suggestion in zip(groups, llm_results):
        units = list({v["unit"] for v in group["variants"] if v["unit"]})
        if suggestion is not None:
            target = suggestion["target"]
            # The LLM may echo a unit with a stray internal space; clean it so
            # the merge target matches the (already cleaned) stored units.
            target_unit = clean_unit(suggestion.get("unit")) or ""
        else:
            # Fallback: use the most common variant's base name matched to canonical list
            target = _fallback_target([v["name"] for v in group["variants"]], canonical_names)
            target_unit = _fallback_unit(units)

        if target and target in canonical_names:
            merge_plan.append({
                "variants": group["variants"],
                "suggested_target": target,
                "suggested_unit": target_unit,
            })

    return {"groups": groups, "merge_plan": merge_plan, "merged_count": 0}


def _fallback_target(variant_names: list[str], canonical_names: list[str] | None = None) -> str:
    """Fallback: try to match variant base names to the canonical list."""
    if canonical_names is None:
        canonical_names = _config.CANONICAL_BIOMARKERS
    for variant in variant_names:
        base = _canonical_base(variant).lower()
        for canonical in canonical_names:
            if _canonical_base(canonical).lower() == base:
                return canonical
    # Last resort: return the first variant as-is
    return variant_names[0] if variant_names else ""


def _fallback_unit(units: list[str]) -> str:
    """Fallback: pick the most common unit or empty string."""
    if not units:
        return ""
    # Return the first non-empty unit
    for u in units:
        if u:
            return u
    return ""


# Units that represent fundamentally different measurement systems for the same biomarker
# If variants contain units from different groups, the merge is rejected
_INCOMPATIBLE_UNIT_GROUPS = [
    {"mg/dl", "mg%", "mg/dl"},
    {"mmol/l", "mmol/L"},
    {"mmol/mol", "%"},       # HbA1c: different systems
    {"IU/l", "IE/l", "U/l"}, # International vs. units
    {"ng/ml", "μg/l"},       # ng/ml = μg/l (same, kept together)
    {"μg/l", "ng/ml", "mcg/l"},
    {"g/dl", "g/100ml"},
    {"mmol/l", "mEq/l"},     # sometimes equivalent, sometimes not — keep separate
]


def _units_compatible(units: list[str]) -> bool:
    """Check whether all given units are compatible (same measurement system).

    Returns True if all units belong to the same compatibility group,
    or if there is only one non-empty unit, or if all units are empty.
    Returns False if units span different incompatible groups.
    """
    normalized = {normalize_unit(u).lower().strip() for u in units if u and u.strip()}
    if len(normalized) <= 1:
        return True

    for group in _INCOMPATIBLE_UNIT_GROUPS:
        group_lower = {g.lower() for g in group}
        has_in_group = bool(normalized & group_lower)
        has_out_group = bool(normalized - group_lower)
        if has_in_group and has_out_group:
            return False
    return True


def apply_merge_plan(session: SASession, patient_id: int, merge_plan: list[dict]) -> int:
    """Apply a merge plan generated by auto_merge_biomarkers.

    Merges both canonical_name and unit for each group.
    Only merges names when they are truly different (case-insensitive).
    Only merges units when they are truly different (case-insensitive).
    Returns total count of updated rows.
    """
    total = 0
    for plan in merge_plan:
        variants = plan["variants"]
        source_units = [v["unit"] for v in variants if v["unit"]]
        target = plan["suggested_target"]
        # Clean the target unit so a stray internal space in a plan (LLM- or
        # caller-supplied) can never be written into the DB.
        target_unit = clean_unit(plan.get("suggested_unit", "")) or ""

        # Validate unit compatibility before merging
        if source_units and not _units_compatible(source_units):
            # Skip this merge group — variants have incompatible measurement units
            continue

        # Group sources by lowered canonical name — only merge names that differ
        name_groups: dict[str, list[str]] = {}
        for v in variants:
            ln = v["name"].strip().lower()
            if ln not in name_groups:
                name_groups[ln] = []
            name_groups[ln].append(v["name"])

        # Only merge names if there are truly different canonical names
        if len(name_groups) > 1:
            all_sources = [n for names in name_groups.values() for n in names]
            total += merge_canonical_names(session, patient_id, all_sources, target)
        elif len(name_groups) == 1:
            # All names are the same (case-insensitive), update them to target casing
            original_names = list(name_groups.values())[0]
            if target not in original_names:
                total += merge_canonical_names(session, patient_id, original_names, target)

        # Merge units if there are truly different units (case-insensitive)
        # Also merge when original casing differs from target
        unique_units = set()
        all_source_units = []
        for u in source_units:
            lu = u.strip().lower()
            unique_units.add(lu)
            all_source_units.append(u)

        if target_unit and len(unique_units) > 1:
            _merge_units(session, patient_id, all_source_units, target_unit)
            total += len(unique_units)  # count unit merges
        elif target_unit and all_source_units:
            # Check if any source unit differs from target (case-insensitive)
            target_lower = target_unit.strip().lower()
            needs_merge = any(u.strip().lower() != target_lower for u in all_source_units)
            if needs_merge:
                _merge_units(session, patient_id, all_source_units, target_unit)
                total += 1
            else:
                # All normalize to same value as target — still count as merge
                # since original casing may differ (normalization)
                _merge_units(session, patient_id, all_source_units, target_unit)
                total += 1

    return total


def _merge_units(session: SASession, patient_id: int, source_units: list[str], target_unit: str) -> int:
    """Merge units for data points matching source units into target unit."""
    source_lower = [u.strip().lower() for u in source_units if u.strip()]
    if not source_lower:
        return 0
    subq = (
        select(DataPoint.id)
        .join(Report)
        .where(
            Report.patient_id == patient_id,
            func.lower(DataPoint.unit).in_(source_lower),
        )
    ).scalar_subquery()
    count = (
        session.query(DataPoint)
        .filter(DataPoint.id.in_(subq))
        .update({DataPoint.unit: target_unit}, synchronize_session="fetch")
    )
    session.commit()
    return count


def rename_canonical_name(session: SASession, patient_id: int, old_name: str,
                          new_name: str, *, include_entries: bool = False) -> int:
    """Rename one patient's custom marker without a joined bulk update.

    SQLAlchemy cannot reliably issue an UPDATE through a JOIN here. Loading the
    owned rows and assigning the ORM attributes keeps the operation
    transactional and also repairs staged review entries. By default the
    returned count is the number of active DataPoints changed, preserving the
    existing API. ``include_entries=True`` lets the Mapping tab also recognize
    an entry-only staged rename and report it as a successful change.
    """
    new_name = (new_name or "").strip()
    if not new_name:
        raise ValueError("biomarker name is empty")
    dp_rows = (
        session.query(DataPoint)
        .join(Report, DataPoint.report_id == Report.id)
        .filter(
            Report.patient_id == patient_id,
            DataPoint.canonical_name == old_name,
        )
        .all()
    )
    entry_rows = (
        session.query(ExtractionEntry)
        .join(Report, ExtractionEntry.report_id == Report.id)
        .filter(
            ExtractionEntry.patient_id == patient_id,
            Report.patient_id == patient_id,
            ExtractionEntry.canonical_name == old_name,
        )
        .all()
    )
    # A staged row can still have NULL canonical_name when resolution failed.
    # Its verbatim name is the only available rename handle in that case.
    unresolved_entries = (
        session.query(ExtractionEntry)
        .join(Report, ExtractionEntry.report_id == Report.id)
        .filter(
            ExtractionEntry.patient_id == patient_id,
            Report.patient_id == patient_id,
            ExtractionEntry.canonical_name.is_(None),
            ExtractionEntry.original_name == old_name,
        )
        .all()
    )
    info_rows = (
        session.query(BiomarkerInfo)
        .filter(
            BiomarkerInfo.patient_id == patient_id,
            BiomarkerInfo.canonical_name == old_name,
        )
        .all()
    )
    for row in dp_rows:
        row.canonical_name = new_name
    for row in entry_rows + unresolved_entries:
        row.canonical_name = new_name
    for row in info_rows:
        row.canonical_name = new_name
    session.commit()
    if include_entries:
        return len(dp_rows) + len(entry_rows) + len(unresolved_entries)
    return len(dp_rows)


def _active_job_count_for_patients(session: SASession, patient_ids: list[int]) -> int:
    """Count active jobs that could still touch these patients.

    Owned jobs are counted normally. An active NULL row outside
    ``APP_LEVEL_JOB_KINDS`` is unresolved legacy state: even if its params look
    like they name another patient, its worker may still use an unscoped
    folder/patient path. It therefore blocks every patient merge/delete rather
    than allowing an ownership guess to make a destructive action look safe.
    Genuine app-level connection tests do not block patient operations.
    """
    if not patient_ids:
        return 0
    owned = (
        session.query(LlmJob)
        .filter(
            LlmJob.patient_id.in_(patient_ids),
            LlmJob.status.in_(["pending", "running"]),
        )
        .count()
    )
    unresolved = (
        session.query(LlmJob)
        .filter(
            LlmJob.patient_id.is_(None),
            LlmJob.status.in_(["pending", "running"]),
            ~LlmJob.kind.in_(APP_LEVEL_JOB_KINDS),
        )
        .count()
    )
    return owned + unresolved


def merge_patients(session: SASession, source_patient_id: int, target_patient_id: int) -> dict:
    """Merge source patient into target patient.

    Moves all reports (and their data points + risk flags) from source to target,
    re-points every other patient-keyed row (summaries, biomarker info, chats,
    pending uploads, data-quality findings, extraction entries, LLM jobs) onto
    the target, then deletes the source patient row.

    Active jobs are refused because their workers retain the original patient
    ID in ``params_json``; rebinding only the denormalized column would not make
    an in-flight operation safe.

    Returns a dict with merge stats: { 'reports_moved': int, 'dps_moved': int,
    'flags_moved': int, 'summaries_moved': int, 'infos_moved': int,
    'source_deleted': bool }
    """
    # The source and target are distinct patients by definition. Without this
    # guard the same ORM row is loaded twice and session.delete(source) deletes
    # the patient itself. Fail closed before any query/mutation can commit.
    if source_patient_id == target_patient_id:
        return {"error": "source_and_target_are_identical", "source_deleted": False}

    source = session.query(Patient).filter(Patient.id == source_patient_id).first()
    target = session.query(Patient).filter(Patient.id == target_patient_id).first()
    if not source or not target:
        return {"error": "One or both patients not found"}
    active_jobs = _active_job_count_for_patients(
        session, [source_patient_id, target_patient_id]
    )
    if active_jobs:
        return {"error": "active_jobs", "active_jobs": active_jobs}

    # Count data points and risk flags BEFORE moving reports
    dps_moved = (
        session.query(func.count(DataPoint.id))
        .join(Report)
        .filter(Report.patient_id == source_patient_id)
        .scalar()
    ) or 0

    flags_moved = (
        session.query(func.count(RiskFlag.id))
        .join(Report)
        .filter(Report.patient_id == source_patient_id)
        .scalar()
    ) or 0

    # Move all reports from source to target (in place — report ids are kept,
    # so PatientSummary.report_id references stay valid).
    reports_moved = (
        session.query(Report)
        .filter(Report.patient_id == source_patient_id)
        .update({Report.patient_id: target_patient_id}, synchronize_session="fetch")
    )

    # Move LLM-generated summaries and biomarker info from source to target so
    # they are not orphaned when the source patient row is deleted below. SQLite
    # does not enforce the FKs, so without this the rows would silently point at
    # a non-existent patient (unreachable data).
    summaries_moved = (
        session.query(PatientSummary)
        .filter(PatientSummary.patient_id == source_patient_id)
        .update({PatientSummary.patient_id: target_patient_id}, synchronize_session="fetch")
    )

    # Saved chat conversations move with the patient for the same reason as
    # the summaries above (SQLite does not enforce FKs → orphans otherwise).
    conversations_moved = (
        session.query(ChatConversation)
        .filter(ChatConversation.patient_id == source_patient_id)
        .update({ChatConversation.patient_id: target_patient_id}, synchronize_session="fetch")
    )

    # BiomarkerInfo is keyed by patient, marker, and unit. Where the target
    # already has the same key, the target's row wins; otherwise move the row.
    target_info_keys = {
        (name, unit)
        for name, unit in session.query(BiomarkerInfo.canonical_name, BiomarkerInfo.unit)
        .filter(BiomarkerInfo.patient_id == target_patient_id)
        .all()
    }
    infos_moved = 0
    for info in (
        session.query(BiomarkerInfo)
        .filter(BiomarkerInfo.patient_id == source_patient_id)
        .all()
    ):
        # Preserve a legacy general description before a patient row is merged
        # or removed. Interpretations still follow the patient merge rules below.
        if info.description:
            _ensure_shared_explanation(
                session, info.canonical_name, info.unit, info.description
            )
        if (info.canonical_name, info.unit) in target_info_keys:
            session.delete(info)
        else:
            info.patient_id = target_patient_id
            infos_moved += 1

    # Every remaining patient-keyed table moves too. Left behind, these rows
    # point at the deleted source id — and SQLite reuses the highest rowid, so
    # the NEXT patient created would inherit the source's pending uploads
    # ("process all" would extract them into the wrong person), its data-quality
    # findings and its job history. Findings keep their report/data-point ids,
    # which stay valid because the reports above were moved in place.
    for model in (PendingUpload, DataQualityFinding, LlmJob, ExtractionEntry):
        session.query(model).filter(model.patient_id == source_patient_id).update(
            {model.patient_id: target_patient_id}, synchronize_session="fetch")

    # Inherit demographics from the source when the target has none — the
    # merged data belongs to one physical person, and silently losing the
    # profile would degrade the LLM prompts.
    if target.birth_date is None and source.birth_date is not None:
        target.birth_date = source.birth_date
    if not target.sex and source.sex:
        target.sex = source.sex
    if not target.clinical_context and source.clinical_context:
        target.clinical_context = source.clinical_context
    if target.weight is None and source.weight is not None:
        target.weight = source.weight
    if target.height is None and source.height is not None:
        target.height = source.height

    # Delete the source patient — cascade will remove its reports, dps, and flags.
    # We already moved those above, so this is safe.
    session.delete(source)
    session.commit()

    return {
        "reports_moved": reports_moved,
        "dps_moved": dps_moved,
        "flags_moved": flags_moved,
        "summaries_moved": summaries_moved,
        "infos_moved": infos_moved,
        "conversations_moved": conversations_moved,
        "source_deleted": True,
    }


def delete_patient(session: SASession, patient_id: int, delete_pdf_files: bool = False) -> dict:
    """Delete a patient and EVERYTHING belonging to them.

    The counterpart to :func:`merge_patients`: merging re-homes a patient's data
    onto another patient, this destroys it. Both are admin actions in the
    Patients tab, and both must be explicit — a patient's reports are medical
    data, so the UI wraps this in a confirmation dialog naming the blast radius.

    SQLite does not enforce the foreign keys and the ORM cascade only covers the
    relationships declared on ``Patient`` (reports, chat conversations), so every
    other table keyed by ``patient_id`` is removed explicitly. Missing one would
    leave unreachable rows that still count in statistics and could resurface if
    the rowid were ever reused:

      reports → data_points, risk_flags, report_artifacts (bulk deletes do NOT
      apply ORM cascades, so the children are deleted by report id first),
      patient_summaries, biomarker_infos, data_quality_findings,
      extraction_entries, chat_conversations (+ messages), pending_uploads,
      llm_jobs. General ``biomarker_explanations`` rows have no patient key and
      deliberately survive; only the patient's interpretation rows are removed.

    ``delete_pdf_files`` additionally removes the patient's PDFs from
    ``REPORTS_DIR``. Off by default: the file may be shared with another patient
    (the same PDF processed twice is rejected by the unique ``file_hash``, so a
    duplicate upload never created a second row, but a report re-attributed by a
    merge can share one), and deleting a source document is irreversible.

    Returns a dict of delete counts plus ``pdf_files_deleted`` /
    ``pdf_files_kept`` so the UI can report exactly what happened.
    """
    patient = session.query(Patient).filter(Patient.id == patient_id).first()
    if patient is None:
        return {"error": "patient not found"}
    active_jobs = _active_job_count_for_patients(session, [patient_id])
    if active_jobs:
        return {"error": "active_jobs", "active_jobs": active_jobs}

    report_ids = [
        rid for (rid,) in session.query(Report.id).filter(Report.patient_id == patient_id).all()
    ]
    # Capture the report filenames NOW, before the report rows are deleted below.
    # The PDF-cleanup loop at the end re-queries Report.filename — but by then the
    # rows are gone, so it would find nothing and silently keep every PDF even when
    # delete_pdf_files is set. The filename list is the only record of which files
    # belonged to this patient once the rows are deleted.
    # Uploads that were never processed belong to the patient just as much.
    report_filenames = sorted({
        fn for model in (Report, PendingUpload)
        for (fn,) in session.query(model.filename)
        .filter(model.patient_id == patient_id).all()
    })
    # Every count key is seeded with 0 so the returned dict ALWAYS has the full
    # shape. The conditional deletes below only write a key when there is
    # something to delete — a patient with no reports (created by mistake, or
    # uploaded-but-never-processed) has none of them, and the Patients tab's
    # success message reads result["data_points"] unconditionally, which raised
    # KeyError and hid the fact that the delete had already succeeded.
    counts: dict[str, int] = {
        "risk_flags": 0, "data_points": 0, "artifacts": 0, "findings": 0,
        "chat_messages": 0, "chat_conversations": 0, "summaries": 0,
        "biomarker_infos": 0, "pending_uploads": 0, "llm_jobs": 0, "reports": 0,
        "extraction_entries": 0,
    }

    def _delete(q, key):
        counts[key] = q.delete(synchronize_session=False)

    if report_ids:
        _delete(session.query(RiskFlag).filter(RiskFlag.report_id.in_(report_ids)), "risk_flags")
        _delete(session.query(DataPoint).filter(DataPoint.report_id.in_(report_ids)), "data_points")
        _delete(session.query(ReportArtifact).filter(ReportArtifact.report_id.in_(report_ids)),
                "artifacts")
    # Findings reference reports and data points that are about to disappear;
    # an accepted fix targeting dead rows could never be applied anyway.
    _delete(session.query(DataQualityFinding).filter(
        DataQualityFinding.patient_id == patient_id), "findings")
    # Review records reference the same reports/data points (and findings link
    # to them) — they cannot outlive the patient either.
    _delete(session.query(ExtractionEntry).filter(
        ExtractionEntry.patient_id == patient_id), "extraction_entries")
    # Chat messages go with their conversations — the ORM cascade covers this for
    # a Patient delete, but the explicit conversation delete keeps the count
    # honest and works regardless of cascade configuration.
    conv_ids = [
        cid for (cid,) in session.query(ChatConversation.id)
        .filter(ChatConversation.patient_id == patient_id).all()
    ]
    if conv_ids:
        _delete(session.query(ChatMessage).filter(
            ChatMessage.conversation_id.in_(conv_ids)), "chat_messages")
    _delete(session.query(ChatConversation).filter(
        ChatConversation.patient_id == patient_id), "chat_conversations")
    _delete(session.query(PatientSummary).filter(
        PatientSummary.patient_id == patient_id), "summaries")
    # General descriptions are reference data, not patient-owned medical data.
    # Preserve any legacy copy before deleting the patient's interpretation rows.
    for info in (
        session.query(BiomarkerInfo)
        .filter(
            BiomarkerInfo.patient_id == patient_id,
            BiomarkerInfo.description.isnot(None),
        )
        .all()
    ):
        _ensure_shared_explanation(
            session, info.canonical_name, info.unit, info.description
        )
    _delete(session.query(BiomarkerInfo).filter(
        BiomarkerInfo.patient_id == patient_id), "biomarker_infos")
    _delete(session.query(PendingUpload).filter(
        PendingUpload.patient_id == patient_id), "pending_uploads")
    _delete(session.query(LlmJob).filter(LlmJob.patient_id == patient_id), "llm_jobs")
    counts["reports"] = len(report_ids)
    _delete(session.query(Report).filter(Report.patient_id == patient_id), "reports")

    pdf_deleted = pdf_kept = 0
    if delete_pdf_files and report_filenames:
        pdf_dir = Path(_config.REPORTS_DIR)
        for filename in report_filenames:
            # Only drop a PDF no other patient still references.
            still_used = (
                session.query(Report.id)
                .filter(Report.filename == filename, Report.patient_id != patient_id)
                .first()
            )
            pending_used = (
                session.query(PendingUpload.id)
                .filter(
                    PendingUpload.filename == filename,
                    PendingUpload.patient_id != patient_id,
                )
                .first()
            )
            if still_used is not None or pending_used is not None:
                pdf_kept += 1
                continue
            try:
                (pdf_dir / filename).unlink()
                pdf_deleted += 1
            except FileNotFoundError:
                continue  # nothing on disk: neither deleted nor kept
            except OSError:
                pdf_kept += 1

    session.delete(patient)  # cascade covers any report rows not already deleted
    session.commit()
    counts["patient_deleted"] = True
    counts["pdf_files_deleted"] = pdf_deleted
    counts["pdf_files_kept"] = pdf_kept
    return counts


_IDENTITY_TOKEN_UNSET = object()


class ActiveJobsError(RuntimeError):
    """A destructive action was refused because jobs still use the data."""

    def __init__(self, count: int):
        super().__init__(f"{count} active job(s) use this patient's data")
        self.count = count


def delete_report(session: SASession, report_id: int, patient_id: int,
                  expected_file_hash: str | None = None,
                  expected_created_at=_IDENTITY_TOKEN_UNSET) -> str | None:
    """Delete one of ``patient_id``'s reports with its measurements and findings.

    Returns the deleted report's filename, or None when no such report belongs
    to that patient. ``expected_file_hash`` and ``expected_created_at`` make a
    confirmation dialog replacement-safe: if the row was deleted and SQLite
    reused its numeric id for another document, the stale confirmation refuses
    to delete the new row even when the replacement happens to have the same
    file hash. Omitting ``expected_created_at`` preserves legacy callers;
    explicitly passing ``None`` refuses the deletion instead of disabling the
    replacement check. Besides the report-keyed children (data points, risk flags,
    artifacts) this removes the data-quality findings about the report: those
    raised on it (``report_id``) and pending data-point findings of the same
    patient that name one of its measurements (the on-demand check stores
    ``report_id=NULL``). Left behind, a finding keeps bare data-point ids that
    SQLite hands out again — accepting it would rewrite whatever row inherits
    the id, possibly another patient's.

    Raises ``ActiveJobsError`` while a job of the patient is pending or running:
    its worker may hold ids of the rows this would delete.
    """
    active = _active_job_count_for_patients(session, [patient_id])
    if active:
        raise ActiveJobsError(active)
    report = session.query(Report).filter(
        Report.id == report_id, Report.patient_id == patient_id).first()
    if report is None:
        return None
    if expected_file_hash is not None and report.file_hash != expected_file_hash:
        return None
    if expected_created_at is not _IDENTITY_TOKEN_UNSET:
        # An explicit null is identity evidence too: for a legacy row it cannot
        # prove that the confirmation belongs to this row instance.
        if expected_created_at is None:
            return None
        expected = expected_created_at
        if isinstance(expected, str):
            try:
                expected = datetime.fromisoformat(expected.replace("Z", "+00:00"))
            except (TypeError, ValueError):
                return None
        if (not isinstance(expected, datetime) or report.created_at is None
                or _naive_utc(report.created_at) != _naive_utc(expected)):
            return None
    filename = report.filename
    dp_ids = {str(i) for (i,) in session.query(DataPoint.id)
              .filter(DataPoint.report_id == report_id).all()}
    session.query(DataQualityFinding).filter(
        DataQualityFinding.report_id == report_id).delete(synchronize_session=False)
    if dp_ids:
        for f in (session.query(DataQualityFinding)
                  .filter(DataQualityFinding.patient_id == patient_id,
                          DataQualityFinding.target_type == "data_point",
                          DataQualityFinding.status == "pending")
                  .all()):
            try:
                ids = json.loads(f.data_point_ids) if f.data_point_ids else []
            except (json.JSONDecodeError, TypeError):
                continue
            if dp_ids & {str(i) for i in ids}:
                session.delete(f)
    entry_ids = {i for (i,) in session.query(ExtractionEntry.id)
                 .filter(ExtractionEntry.report_id == report_id).all()}
    if entry_ids:
        # Findings can outlive their report through the on-demand check path.
        # Remove entry-linked findings before deleting the entries they point at;
        # otherwise SQLite would leave dangling ids that can be reused later.
        session.query(DataQualityFinding).filter(
            DataQualityFinding.extraction_entry_id.in_(entry_ids)).delete(
                synchronize_session=False)
    for model in (RiskFlag, DataPoint, ReportArtifact, PatientSummary):
        session.query(model).filter(model.report_id == report_id).delete(
            synchronize_session=False)
    session.query(ExtractionEntry).filter(
        ExtractionEntry.report_id == report_id).delete(synchronize_session=False)
    session.query(Report).filter(Report.id == report_id).delete(synchronize_session=False)
    session.commit()
    return filename


# ── Pending uploads (uploaded PDFs bound to a patient — see ui/tabs/reports.py)

def add_pending_upload(session: SASession, filename: str, patient_id: int) -> bool:
    """Record that ``filename`` was uploaded for ``patient_id``.

    Returns False for an existing row. Pending filenames are never reassigned:
    the uploader must choose a new storage name instead of stealing another
    patient's queue entry.
    """
    existing = (
        session.query(PendingUpload).filter(PendingUpload.filename == filename).first()
    )
    if existing is not None:
        return False
    session.add(PendingUpload(filename=filename, patient_id=patient_id))
    session.commit()
    return True


def list_pending_uploads(session: SASession, patient_id: int | None = None) -> list[PendingUpload]:
    """Pending uploads, oldest first — one patient's own, or all when unscoped."""
    q = session.query(PendingUpload)
    if patient_id is not None:
        q = q.filter(PendingUpload.patient_id == patient_id)
    return q.order_by(PendingUpload.created_at, PendingUpload.id).all()


def remove_pending_upload(session: SASession, filename: str,
                          patient_id: int | None = None) -> bool:
    """Drop a pending marker once its PDF has been extracted.

    ``patient_id`` is required for patient-scoped extraction: filenames are
    shared storage names, not ownership identities, and an explicit reprocess
    must never consume another patient's queued upload. The optional unscoped
    form remains for legacy/admin callers.
    """
    query = session.query(PendingUpload).filter(PendingUpload.filename == filename)
    if patient_id is not None:
        query = query.filter(PendingUpload.patient_id == patient_id)
    went = bool(query.delete(synchronize_session=False))
    if went:
        session.commit()
    return went


def get_session() -> SASession:
    return _get_session_local()()


def get_or_create_patient(session: SASession, name: str) -> Patient:
    normalized = normalize_patient_name(name)
    if normalized is None or not normalized.strip():
        raise ValueError("patient name is empty")

    # Try to find existing patient by normalized name first
    patient = session.query(Patient).filter(Patient.name_normalized == normalized).first()
    if patient is None:
        patient = Patient(name=name, name_normalized=normalized)
        session.add(patient)
        session.flush()
    return patient


def create_patient(session: SASession, name: str) -> tuple[Patient | None, str]:
    """Create a patient explicitly from the UI. Returns (patient, status).

    Status is "created" or "duplicate" — a name whose normalized form already
    belongs to another patient is refused, the same rule ``rename_patient``
    enforces: ``get_or_create_patient`` matches on ``name_normalized``, so a
    second patient with the same normalized name would be unreachable for
    extraction and indistinguishable in every picker. The caller must merge
    instead of creating a twin.

    This is the ONLY UI entry point for new patients: since uploads became
    patient-scoped, extraction never creates patients anymore, so without it
    a fresh database would have no way to get a first patient at all.
    """
    name = (name or "").strip()
    if not name:
        return None, "empty"
    normalized = normalize_patient_name(name)
    if not normalized or not normalized.strip():
        return None, "empty"
    clash = session.query(Patient.id).filter(Patient.name_normalized == normalized).first()
    if clash is not None:
        return None, "duplicate"
    patient = Patient(name=name, name_normalized=normalized)
    session.add(patient)
    session.commit()
    return patient, "created"


def update_patient_profile(
    session: SASession,
    patient_id: int,
    birth_date=_UNSET,
    sex: str | None = None,
    clinical_context: str | None = None,
    weight=_UNSET,
    height=_UNSET,
) -> bool:
    """Update a patient's demographic/clinical profile (LLM prompt context).

    For sex and clinical context ``None`` means "leave alone" and an empty
    string clears the field. Birth date, weight and height use ``_UNSET`` so an omitted value leaves the
    stored value unchanged while an explicit ``None`` clears it. This lets
    the profile form save blank inputs without affecting other patients.
    """
    patient = session.query(Patient).filter(Patient.id == patient_id).first()
    if patient is None:
        return False
    if birth_date is not _UNSET:
        patient.birth_date = birth_date
    if sex is not None:
        patient.sex = sex or None
    if clinical_context is not None:
        patient.clinical_context = clinical_context.strip() or None
    if weight is not _UNSET:
        patient.weight = weight
    if height is not _UNSET:
        patient.height = height
    session.commit()
    return True


def patient_age_years(patient, reference_date=None) -> int | None:
    """Age in whole years at ``reference_date`` (default: today), or None."""
    if patient is None or getattr(patient, "birth_date", None) is None:
        return None
    ref = reference_date or datetime.now()
    bd = patient.birth_date
    age = ref.year - bd.year - ((ref.month, ref.day) < (bd.month, bd.day))
    return age if age >= 0 else None


def patient_profile_dict(patient, reference_date=None) -> dict:
    """Return the profile fields shared by every LLM context builder.

    Age is calculated rather than sending the raw birth date: the prompts need
    the patient's current clinical context, not a second date to interpret.
    ``getattr`` keeps this helper usable with lightweight patient-like objects
    in tests and callers from older schemas.
    """
    if patient is None:
        return {}
    return {
        "age": patient_age_years(patient, reference_date=reference_date),
        "sex": getattr(patient, "sex", None),
        "clinical_context": getattr(patient, "clinical_context", None),
        "weight": getattr(patient, "weight", None),
        "height": getattr(patient, "height", None),
    }


def rename_patient(session: SASession, patient_id: int, new_name: str) -> str:
    """Rename a patient. Returns "renamed", "not_found", "duplicate" or "empty".

    Keyed by id, not by the display name: names were never unique, so a
    name lookup could rename the wrong one of two same-named patients. A new
    name whose normalized form already belongs to ANOTHER patient is refused
    ("duplicate") — get_or_create_patient matches on ``name_normalized``, so a
    second patient with the same normalized name would be unreachable for
    extraction and indistinguishable in every picker. Merge them instead.
    """
    patient = session.get(Patient, patient_id)
    if patient is None:
        return "not_found"
    normalized = normalize_patient_name(new_name)
    if not normalized or not normalized.strip():
        return "empty"
    clash = (
        session.query(Patient.id)
        .filter(Patient.name_normalized == normalized, Patient.id != patient_id)
        .first()
    )
    if clash is not None:
        return "duplicate"

    patient.name = new_name
    patient.name_normalized = normalized
    session.commit()
    return "renamed"


def get_latest_patient_summary(session: SASession, patient_id: int):
    """Get the most recent summary for a patient."""
    return (
        session.query(PatientSummary)
        .filter(PatientSummary.patient_id == patient_id)
        .order_by(PatientSummary.created_at.desc())
        .first()
    )


def create_patient_summary(session: SASession, patient_id: int, report_id: int | None, text: str):
    """Store a new patient summary."""
    summary = PatientSummary(
        patient_id=patient_id,
        report_id=report_id,
        summary_text=text,
    )
    session.add(summary)
    session.commit()
    return summary


def collect_report_artifacts(
    session: SASession, patient_id: int,
    start_date=None, end_date=None,
) -> list[tuple]:
    """Active report artifacts of a patient, as (date, category, text, excerpt, page).

    The shared source for every LLM analysis (health summary, risk assessment,
    chat). Mirrors the review-value rule used everywhere else: disabled and
    review-pending artifacts are excluded from all analyses. When a date window
    is given, only artifacts whose REPORT date falls inside it are returned —
    an artifact's date is its report's date (artifacts have no date of their
    own), and an artifact on an undated report is excluded whenever a window is
    applied (there is no timestamp to place it). Ordered oldest-first.

    Returns ``(report_date, category, text, source_excerpt, source_page)``
    tuples — the shape every prompt builder consumes.
    """
    query = (
        session.query(ReportArtifact, Report.report_date)
        .join(Report, ReportArtifact.report_id == Report.id)
        .filter(
            Report.patient_id == patient_id,
            ReportArtifact.is_disabled == False,  # noqa: E712
            ReportArtifact.needs_review == False,  # noqa: E712
        )
    )
    if start_date is not None:
        query = query.filter(Report.report_date >= start_date)
    if end_date is not None:
        query = query.filter(Report.report_date <= end_date)
    rows = query.order_by(Report.report_date).all()
    return [
        (rd, a.category, a.text, a.source_excerpt, a.source_page)
        for a, rd in rows
    ]


# ── LlmJob CRUD (background jobs — see llm_jobs.py) ─────────────────────────

def create_llm_job(session: SASession, kind: str, label: str,
                   config: dict | None = None, params: dict | None = None,
                   patient_id: int | None = None) -> LlmJob:
    """Insert a new job row in 'pending' state and return it.

    ``config`` is the LLM/render settings snapshot (base_url, model, api_key,
    timeout, dpi, batch_size, lang) captured at submit time — workers run
    outside the Streamlit script context and must not read session state.
    ``params`` holds job-specific inputs (patient_id, patient name, ...).

    ``patient_id`` is stored as its own column rather than left inside
    ``params_json`` so the LLM-Jobs list can filter it in SQL. When it is not
    passed explicitly it is taken from ``params["patient_id"]`` — every
    patient-scoped job already carries it there, so forgetting to pass it
    separately cannot leak a job into another patient's list.
    """
    conversation = None
    if kind == "chat_answer" and isinstance(params, dict):
        # A conversation id alone is not a stable identity: SQLite may reuse it
        # after deletion. Bind new answer jobs to the conversation's creation
        # timestamp so an old job can never be adopted into a replacement chat.
        params = dict(params)
        conversation_id = params.get("conversation_id")
        if conversation_id is not None:
            conversation = get_chat_conversation(session, conversation_id)
            if conversation is not None and conversation.created_at is not None:
                params["conversation_created_at"] = conversation.created_at.isoformat()
    if patient_id is None and isinstance(params, dict):
        patient_id = params.get("patient_id")
    if patient_id is None and conversation is not None:
        # The conversation is the authoritative owner for new chat jobs. This
        # also keeps direct callers (and older callers that omit patient_id)
        # from creating ambiguous active rows that block patient merges.
        patient_id = conversation.patient_id
    job = LlmJob(kind=kind, label=label, status="pending", patient_id=patient_id,
                 config_json=json.dumps(config) if config else None,
                 params_json=json.dumps(params) if params else None)
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def get_llm_job(session: SASession, job_id: int) -> LlmJob | None:
    return session.query(LlmJob).filter(LlmJob.id == job_id).first()


def _scope_llm_jobs(q, patient_id: int | None, app_only: bool):
    """Apply the same patient/app scope to list, active, and clear queries.

    A patient sees their own rows and genuine app-level rows. A NULL row of any
    other kind is legacy/unresolved and is deliberately excluded: showing or
    clearing it could disclose or destroy another patient's history. With no
    scope at all, the query remains unscoped for explicit admin callers.
    """
    if app_only:
        return q.filter(
            LlmJob.patient_id.is_(None),
            LlmJob.kind.in_(APP_LEVEL_JOB_KINDS),
        )
    if patient_id is not None:
        return q.filter(
            (LlmJob.patient_id == patient_id)
            | (
                LlmJob.patient_id.is_(None)
                & LlmJob.kind.in_(APP_LEVEL_JOB_KINDS)
            )
        )
    return q


def list_llm_jobs(session: SASession, limit: int = 20,
                  patient_id: int | None = None, app_only: bool = False) -> list[LlmJob]:
    """Most recent jobs first (newest id = newest job).

    ``patient_id`` restricts the list to one patient's jobs plus genuine
    app-level rows. ``app_only=True`` is the explicit no-patient scope and also
    includes only genuine app-level kinds. Unresolved legacy NULL rows are not
    shared with either view. The default remains unscoped for admin callers.
    """
    q = _scope_llm_jobs(session.query(LlmJob), patient_id, app_only)
    return q.order_by(LlmJob.id.desc()).limit(limit).all()


def get_active_llm_jobs(session: SASession,
                        patient_id: int | None = None, app_only: bool = False) -> list[LlmJob]:
    """Jobs in 'pending' or 'running' state with an explicit scope."""
    q = _scope_llm_jobs(
        session.query(LlmJob).filter(LlmJob.status.in_(["pending", "running"])),
        patient_id,
        app_only,
    )
    return q.order_by(LlmJob.id).all()


def clear_finished_llm_jobs(session: SASession, patient_id: int | None = None,
                            app_only: bool = False) -> int:
    """Delete finished job rows (done/partial/error/interrupted); returns the count.

    User action from the LLM-Jobs tab — keeps the list short. Pending/running
    jobs are never touched. ``patient_id`` restricts the cleanup to one patient's
    rows (plus genuine app-level rows), so clearing the list can never destroy
    another patient's job history. Unresolved legacy NULL rows are excluded
    from both patient and app-only cleanup; an unscoped admin call remains the
    explicit way to remove them.

    A finished ``chat_answer`` job whose answer has not been adopted into its
    conversation yet is adopted FIRST (the chat tab's poll may not have run
    since the answer landed): the answer text is the only copy, so clearing
    the job row without this would silently discard it.
    """
    finished = _scope_llm_jobs(
        session.query(LlmJob).filter(
            LlmJob.status.in_(["done", "partial", "error", "interrupted"])
        ),
        patient_id,
        app_only,
    )
    # Adoption is ordered so an older answer is visible before a replacement
    # that targets it.  The replacement links also make the reverse order safe,
    # but deterministic ordering keeps the audit trail predictable.
    finished = finished.order_by(LlmJob.id).all()
    for job in finished:
        if job.kind != "chat_answer" or job.status != "done" or not job.result_text:
            continue
        try:
            params = json.loads(job.params_json) if job.params_json else {}
        except (json.JSONDecodeError, TypeError):
            continue
        conv_id = params.get("conversation_id")
        if conv_id is None:
            continue
        # Use the same replacement-aware adoption as the chat tab.  In
        # particular, an old job must not append after a regenerated answer.
        adopt_chat_answer_message(session, conv_id, job)
    result = _scope_llm_jobs(
        session.query(LlmJob).filter(
            LlmJob.status.in_(["done", "partial", "error", "interrupted"])
        ),
        patient_id,
        app_only,
    )
    result = result.delete(synchronize_session=False)
    session.commit()
    return result


# ── Chat conversation CRUD ("chat with your data" — see ui/tabs/chat.py) ─────

# A conversation title is the (truncated) first question — cheap and useful,
# and matches what mainstream chat UIs show in their history list.
_CHAT_TITLE_MAX_LEN = 60


def create_chat_conversation(session: SASession, patient_id: int, title: str = "") -> ChatConversation:
    """Insert a new (empty) conversation for a patient and return it."""
    conv = ChatConversation(
        patient_id=patient_id,
        title=(title or "").strip()[:_CHAT_TITLE_MAX_LEN],
    )
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv


def get_chat_conversation(session: SASession, conversation_id: int) -> ChatConversation | None:
    return session.query(ChatConversation).filter(ChatConversation.id == conversation_id).first()


def _naive_utc(value: datetime) -> datetime:
    """Compare naive database timestamps and aware ISO tokens consistently."""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def chat_answer_job_matches_conversation(
    session: SASession, conversation_id: int, job: LlmJob | None,
    conversation: ChatConversation | None = None,
) -> bool:
    """Whether ``job`` belongs to this exact conversation instance.

    New jobs carry ``conversation_created_at`` in their parameters. Legacy jobs
    only have the id, so their creation time must not predate the conversation;
    this rejects the common SQLite rowid-reuse case while retaining old jobs.
    Invalid or missing identity evidence fails closed.
    """
    if job is None or job.kind != "chat_answer":
        return False
    conv = conversation or get_chat_conversation(session, conversation_id)
    if conv is None:
        return False
    if job.patient_id is not None and job.patient_id != conv.patient_id:
        return False
    try:
        params = json.loads(job.params_json) if job.params_json else {}
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(params, dict) or params.get("conversation_id") != conversation_id:
        return False

    token = params.get("conversation_created_at")
    if token is not None:
        try:
            token_time = datetime.fromisoformat(str(token).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return False
        if conv.created_at is None:
            return False
        return _naive_utc(token_time) == _naive_utc(conv.created_at)

    # Compatibility for jobs created before the token was introduced. A job
    # created before this conversation cannot belong to it, even if SQLite
    # reused the conversation's id.
    if job.created_at is None or conv.created_at is None:
        return False
    return _naive_utc(job.created_at) >= _naive_utc(conv.created_at)


def list_chat_conversations(session: SASession, patient_id: int) -> list[ChatConversation]:
    """A patient's conversations, most recently active first."""
    return (
        session.query(ChatConversation)
        .filter(ChatConversation.patient_id == patient_id)
        .order_by(ChatConversation.updated_at.desc(), ChatConversation.id.desc())
        .all()
    )


def add_chat_message(session: SASession, conversation_id: int, role: str, content: str,
                     job_id: int | None = None,
                     replaces_job_id: int | None = None) -> ChatMessage:
    """Append one turn and bump the conversation's updated_at (list order).

    Concurrent adoption of the SAME answer job (two browser sessions polling)
    is rejected by the uq_chat_messages_job constraint and surfaces as an
    IntegrityError — the caller (adopt_chat_answer) treats that as "someone
    else already wrote it".
    """
    conv = get_chat_conversation(session, conversation_id)
    if conv is None:
        raise ValueError("chat conversation does not exist")
    msg = ChatMessage(
        conversation_id=conversation_id, role=role, content=content, job_id=job_id,
        replaces_job_id=replaces_job_id,
    )
    session.add(msg)
    conv.updated_at = datetime.utcnow()
    if role == "user" and not conv.title:
        conv.title = content.strip()[:_CHAT_TITLE_MAX_LEN]
    session.commit()
    session.refresh(msg)
    return msg


def get_chat_messages(session: SASession, conversation_id: int) -> list[ChatMessage]:
    """All turns of a conversation, oldest first."""
    return (
        session.query(ChatMessage)
        .filter(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.id)
        .all()
    )


def adopt_chat_answer_message(session: SASession, conversation_id: int,
                              job: LlmJob) -> bool:
    """Adopt a finished answer, including safe regeneration replacement.

    The optional ``replace_message_id``/``replace_job_id`` job params identify
    the answer being regenerated.  A successful replacement marks that old
    assistant row superseded and writes the new row with ``replaces_job_id``.
    The persistent link also prevents an older, previously unadopted job from
    appending later.  All adoption paths share this function so cleanup cannot
    bypass replacement semantics.
    """
    if job is None or job.status != "done" or not job.result_text:
        return False
    conversation = get_chat_conversation(session, conversation_id)
    if conversation is None or not chat_answer_job_matches_conversation(
            session, conversation_id, job, conversation=conversation):
        return False
    messages = get_chat_messages(session, conversation_id)
    if any(m.job_id == job.id for m in messages):
        return False
    # A newer adopted answer (possibly itself later superseded) replaces this
    # job.  Check all rows, not only visible ones, to preserve the whole chain.
    if any(getattr(m, "replaces_job_id", None) == job.id for m in messages):
        return False
    try:
        params = json.loads(job.params_json) if job.params_json else {}
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(params, dict):
        return False
    replace_message_id = params.get("replace_message_id")
    replace_job_id = params.get("replace_job_id")
    visible = [m for m in messages if m.superseded_at is None]
    target = None
    if replace_message_id is not None:
        target = session.get(ChatMessage, replace_message_id)
        # An explicit target is part of the replacement contract.  A deleted
        # or otherwise missing row must fail closed, never turn into a second
        # visible answer.
        if target is None:
            return False
    elif replace_job_id is not None:
        # Older callers may identify only the old job.  Resolve its message
        # when it was already adopted.  If the old answer was never adopted,
        # a trailing user row is the only safe case: this replacement can be
        # the first visible answer to that question.  Never append after an
        # unrelated visible assistant answer.
        target = next((m for m in messages if m.job_id == replace_job_id), None)
        if target is None and (not visible or visible[-1].role != "user"):
            return False
    if target is not None:
        if target.conversation_id != conversation_id or target.role != "assistant":
            return False
        if replace_job_id is not None and target.job_id != replace_job_id:
            return False
        if target.superseded_at is not None:
            return False
        if not visible or visible[-1].id != target.id:
            return False
        target.superseded_at = datetime.utcnow()
        target.superseded_by_job_id = job.id
    try:
        add_chat_message(
            session, conversation_id, "assistant", job.result_text,
            job_id=job.id, replaces_job_id=replace_job_id,
        )
    except IntegrityError:
        # Another poller adopted the same job concurrently.  Roll back any
        # target supersession from this attempt and treat it as idempotent.
        session.rollback()
        return False
    return True


def delete_chat_conversation(session: SASession, conversation_id: int,
                             patient_id: int | None = None,
                             expected_created_at=_IDENTITY_TOKEN_UNSET) -> bool:
    """Delete a conversation and its messages, failing closed on stale IDs.

    ``patient_id`` scopes the row when supplied. ``expected_created_at`` is the
    immutable creation token captured when the confirmation dialog opened; a
    replacement conversation that reuses the numeric id is not deleted. ISO
    strings are accepted so UI fragments can capture a plain value. Omitting
    the token preserves legacy two-argument callers; an explicit ``None``
    token fails closed.
    """
    query = session.query(ChatConversation).filter(
        ChatConversation.id == conversation_id)
    if patient_id is not None:
        query = query.filter(ChatConversation.patient_id == patient_id)
    conv = query.first()
    if conv is None:
        return False
    if expected_created_at is not _IDENTITY_TOKEN_UNSET:
        # Unlike legacy two-argument callers, an explicitly supplied null token
        # must not silently disable replacement protection.
        if expected_created_at is None:
            return False
        expected = expected_created_at
        if isinstance(expected, str):
            try:
                expected = datetime.fromisoformat(expected.replace("Z", "+00:00"))
            except (TypeError, ValueError):
                return False
        # A missing database timestamp is not evidence that the row is the
        # same instance. Refuse rather than raising or deleting a replacement.
        if (not isinstance(expected, datetime) or conv.created_at is None
                or _naive_utc(conv.created_at) != _naive_utc(expected)):
            return False
    session.delete(conv)
    session.commit()
    return True


def rename_chat_conversation(session: SASession, conversation_id: int, title: str) -> bool:
    conv = get_chat_conversation(session, conversation_id)
    if conv is None:
        return False
    conv.title = (title or "").strip()[:_CHAT_TITLE_MAX_LEN]
    session.commit()
    return True


def mark_stale_llm_jobs_interrupted(session: SASession, exclude_ids=None) -> int:
    """Mark pending/running jobs as 'interrupted' (app restart cleanup).

    Called at startup (and on reruns): any job that was active when the
    previous process died can no longer be running, so it is surfaced as
    interrupted instead of spinning forever in the UI. ``exclude_ids`` are
    job ids with a live worker thread in THIS process — they must never be
    marked interrupted (Streamlit re-runs the script on every interaction,
    so this runs while jobs are legitimately running). Returns the number of
    affected rows.

    Usually there are no stale rows.  A zero-row update must not be committed:
    every SQLAlchemy commit triggers the ``after_commit`` hook, and incrementing
    ``commit_version`` would invalidate token-keyed editors before they can
    process the user's widget edit.
    """
    now = datetime.utcnow()
    q = session.query(LlmJob).filter(LlmJob.status.in_(["pending", "running"]))
    if exclude_ids:
        q = q.filter(~LlmJob.id.in_(list(exclude_ids)))
    result = q.update(
        {LlmJob.status: "interrupted", LlmJob.finished_at: now},
        synchronize_session=False,
    )
    if result:
        session.commit()
    else:
        session.rollback()
    return result


# ── Biomarker explanations & interpretations ─────────────────────────────────

def _patient_biomarker_info(session: SASession, patient_id: int,
                            canonical_name: str, unit: str | None = None):
    """Return only the selected patient's interpretation row."""
    q = session.query(BiomarkerInfo).filter_by(
        patient_id=patient_id, canonical_name=canonical_name
    )
    if unit is not None:
        return q.filter(BiomarkerInfo.unit == unit).first()
    return q.filter(BiomarkerInfo.unit.is_(None)).first()


def _shared_explanation_row(session: SASession, canonical_name: str,
                            unit: str | None):
    q = session.query(BiomarkerExplanation).filter_by(
        canonical_name=canonical_name
    )
    if unit is not None:
        return q.filter(BiomarkerExplanation.unit == unit).first()
    return q.filter(BiomarkerExplanation.unit.is_(None)).first()


def _ensure_shared_explanation(session: SASession, canonical_name: str,
                               unit: str | None, description: str):
    """Create a shared row if needed, without replacing an existing text."""
    explanation = _shared_explanation_row(session, canonical_name, unit)
    if explanation is None:
        explanation = BiomarkerExplanation(
            canonical_name=canonical_name, unit=unit, description=description
        )
        session.add(explanation)
    return explanation


def get_biomarker_explanation(session: SASession, canonical_name: str,
                              unit: str | None = None):
    """Return the shared general explanation for a marker/unit, if present.

    The legacy fallback is intentional: databases created before the shared
    table existed can still share their existing LLM descriptions even if the
    migration has not run yet. Only ``description`` is read from these rows;
    interpretations are never used as a cross-patient fallback.
    """
    explanation = _shared_explanation_row(session, canonical_name, unit)
    if explanation is not None and explanation.description:
        return explanation

    legacy_q = session.query(BiomarkerInfo).filter(
        BiomarkerInfo.canonical_name == canonical_name,
        BiomarkerInfo.description.isnot(None),
        func.trim(BiomarkerInfo.description) != "",
    )
    if unit is not None:
        legacy_q = legacy_q.filter(BiomarkerInfo.unit == unit)
    else:
        legacy_q = legacy_q.filter(BiomarkerInfo.unit.is_(None))
    return legacy_q.order_by(BiomarkerInfo.id).first()


def get_biomarker_info(session: SASession, patient_id: int, canonical_name: str,
                       unit: str | None = None):
    """Get a patient's interpretation plus the shared general explanation.

    A unit-specific request never falls back to legacy marker-level text: that
    could show an interpretation generated for a different unit. With no unit,
    only legacy marker-level records are returned. The patient row remains the
    source of ``interpretation``; ``description`` always comes from the shared
    explanation whenever one exists.
    """
    patient_info = _patient_biomarker_info(
        session, patient_id, canonical_name, unit=unit
    )
    explanation = get_biomarker_explanation(
        session, canonical_name, unit=unit
    )
    if explanation is None:
        return patient_info
    if patient_info is None:
        return BiomarkerInfoView(
            None, patient_id, canonical_name, unit,
            explanation.description, None, explanation.created_at,
        )
    if patient_info.description == explanation.description:
        return patient_info
    return BiomarkerInfoView(
        patient_info.id, patient_info.patient_id, patient_info.canonical_name,
        patient_info.unit, explanation.description, patient_info.interpretation,
        patient_info.created_at,
    )


def _upsert_biomarker_explanation(session: SASession, canonical_name: str,
                                  unit: str | None, description: str):
    """Insert/update the global explanation without committing."""
    explanation = _shared_explanation_row(session, canonical_name, unit)
    if explanation is None:
        explanation = BiomarkerExplanation(
            canonical_name=canonical_name, unit=unit, description=description
        )
        session.add(explanation)
    else:
        explanation.description = description
        explanation.updated_at = datetime.utcnow()
    return explanation


def _copy_shared_explanations_for_rename(session: SASession, old_name: str,
                                         new_name: str):
    """Keep the general text available under both names during a rename.

    Patient-scoped registry edits deliberately leave other patients' data under
    the old name. Copying (rather than moving) the global explanation preserves
    that behavior while making the explanation available under the new canonical
    name too. An existing target explanation is never overwritten.
    """
    if old_name == new_name:
        return
    sources = (
        session.query(BiomarkerExplanation)
        .filter(BiomarkerExplanation.canonical_name == old_name)
        .all()
    )
    for source in sources:
        _ensure_shared_explanation(
            session, new_name, source.unit, source.description
        )


def upsert_biomarker_info(
    session: SASession,
    patient_id: int,
    canonical_name: str,
    description: str | None = None,
    interpretation: str | None = None,
    unit: str | None = None,
):
    """Insert or update generated text for a patient/marker/unit.

    ``description`` is general reference content and is written to the shared
    explanation table. ``interpretation`` is written only to this patient's
    row. The patient row also retains a legacy description copy for compatibility
    with older direct ``BiomarkerInfo`` consumers; reads prefer the shared row.
    """
    info = _patient_biomarker_info(
        session, patient_id, canonical_name, unit=unit
    )
    if info is None:
        info = BiomarkerInfo(
            patient_id=patient_id,
            canonical_name=canonical_name,
            unit=unit,
        )
        session.add(info)
    if description is not None:
        info.description = description
        _upsert_biomarker_explanation(
            session, canonical_name, unit, description
        )
    if interpretation is not None:
        info.interpretation = interpretation
    session.commit()
    return get_biomarker_info(
        session, patient_id, canonical_name, unit=unit
    )


def delete_biomarker_info(session: SASession, patient_id: int, canonical_name: str,
                          unit: str | None = None):
    """Delete one patient's interpretation row, not the shared explanation."""
    info = _patient_biomarker_info(
        session, patient_id, canonical_name, unit=unit
    )
    if info:
        session.delete(info)
        session.commit()


def delete_all_biomarker_infos(session: SASession, patient_id: int):
    """Delete all patient-owned interpretation rows for a patient.

    Shared explanations are reference data and deliberately survive patient
    deletion, just as they do in ``delete_patient``.
    """
    session.query(BiomarkerInfo).filter_by(patient_id=patient_id).delete()
    session.commit()


def _parse_ref_range(proposed: str, unit: str | None = None
                     ) -> tuple[float | None, float | None, str | None]:
    """Parse a proposed ref range string into (low, high, unit).

    Supported forms (separators: en-dash –, em-dash —, hyphen -, tilde ~, bis):
      "100–200 U/l"  -> (100.0, 200.0, "U/l")
      "< 5.2 mg/dl"  -> (None, 5.2, "mg/dl")   (also <=, ≤, bis)
      "> 90 %"       -> (90.0, None, "%")      (also >=, ≥)
      "-3 - 3"       -> (-3.0, 3.0, None)
    Numbers are read German-aware via schemas.parse_number ("150.000 - 400.000
    /µl" -> 150000/400000); ``unit`` is context for an ambiguous "x.yyy" bound
    when the string carries no unit itself.
    Returns (None, None, None) when the string cannot be parsed.
    """
    parts = parse_range_parts(proposed, unit)
    if parts is None:
        return (None, None, None)
    low, high, rest = parts
    return (low, high, clean_unit(rest))


def _migrate_name_rows(session: SASession, old_name: str, new_name: str,
                       patient_id: int | None) -> tuple[int, int]:
    """Rename ``old_name`` → ``new_name`` on all patient-owned identity rows.

    The registry itself is shared reference data, but stored measurements and
    staged review entries are patient data. A patient-scoped rename therefore
    updates DataPoint, ExtractionEntry and BiomarkerInfo rows only when both
    their denormalised owner and their report owner match. Other patients keep
    the old name as an alias-resolvable row for their own Mapping decision.

    ``patient_id=None`` is reserved for administrative/global migrations. The
    return shape remains ``(data_points, infos)`` for existing callers; review
    entries are migrated in the same transaction without changing that API.
    """
    # Resolve joined ids first; SQLAlchemy refuses UPDATE on a joined Query.
    dp_q = session.query(DataPoint).join(
        Report, DataPoint.report_id == Report.id).filter(
            DataPoint.canonical_name == old_name)
    entry_q = session.query(ExtractionEntry).join(
        Report, ExtractionEntry.report_id == Report.id).filter(
            ExtractionEntry.canonical_name == old_name)
    unresolved_entry_q = session.query(ExtractionEntry).join(
        Report, ExtractionEntry.report_id == Report.id).filter(
            ExtractionEntry.canonical_name.is_(None),
            ExtractionEntry.original_name == old_name)
    if patient_id is not None:
        dp_q = dp_q.filter(Report.patient_id == patient_id)
        entry_q = entry_q.filter(
            ExtractionEntry.patient_id == patient_id,
            Report.patient_id == patient_id,
        )
        unresolved_entry_q = unresolved_entry_q.filter(
            ExtractionEntry.patient_id == patient_id,
            Report.patient_id == patient_id,
        )
    # Assign through the ORM rather than a bulk UPDATE with
    # synchronize_session=False.  A registry edit may already have loaded an
    # entry in this session; leaving that identity-mapped object stale would
    # let a later Confirm write the old canonical name back.
    dp_rows = dp_q.all()
    entry_rows = entry_q.all() + unresolved_entry_q.all()
    info_q = session.query(BiomarkerInfo).filter(BiomarkerInfo.canonical_name == old_name)
    if patient_id is not None:
        info_q = info_q.filter(BiomarkerInfo.patient_id == patient_id)
    info_rows = info_q.all()
    for row in dp_rows:
        row.canonical_name = new_name
    for row in entry_rows:
        row.canonical_name = new_name
    for row in info_rows:
        row.canonical_name = new_name
    _copy_shared_explanations_for_rename(session, old_name, new_name)
    return len(dp_rows), len(info_rows)


def _mutate_registry_row(session: SASession, row: BiomarkerRegistry, field: str, proposed: str,
                         patient_id: int | None = None) -> tuple[bool, str]:
    """Apply one field change to a registry row (no commit).

    Shared by the manual edit path (update_biomarker_registry) and the
    data-quality fix path (_apply_registry_fix) so both behave identically.
    All validation happens before any mutation, so a failure leaves the row
    unchanged. Returns (ok, detail).
    """
    if field == "ref_range":
        low, high, unit = _parse_ref_range(proposed)
        if low is None and high is None:
            return False, f"unparseable ref range '{proposed}'"
        row.ref_low = low
        row.ref_high = high
        if unit:
            row.ref_unit = unit
    elif field == "unit":
        proposed = clean_unit(proposed) or ""
        if not proposed:
            return False, "unit is empty after cleaning whitespace"
        units = json.loads(row.units) if row.units else []
        if not isinstance(units, list):
            units = []
        # Whitespace/case-insensitive replace-or-append so re-applying a
        # corrected unit doesn't accumulate duplicates ('ml/ min' == 'ml/min').
        new_units = [u for u in units if normalize_unit(str(u)) != normalize_unit(proposed)]
        new_units.append(proposed)
        row.units = json.dumps(new_units)
    elif field == "name":
        old_name = row.canonical_name
        if proposed.lower() != old_name.lower():
            clash = (
                session.query(BiomarkerRegistry)
                .filter(
                    func.lower(BiomarkerRegistry.canonical_name) == proposed.lower(),
                    BiomarkerRegistry.id != row.id,
                )
                .first()
            )
            if clash is not None:
                return False, f"registry already contains '{proposed}'"
        # Rename the data points and biomarker info rows. Scoped to the patient
        # who triggered the edit when one is known — see _migrate_name_rows().
        _migrate_name_rows(session, old_name, proposed, patient_id)
        # Keep the old name resolvable as an alias for incoming PDF names.
        aliases = json.loads(row.aliases) if row.aliases else []
        if not isinstance(aliases, list):
            aliases = []
        if old_name.lower() not in [str(a).lower() for a in aliases]:
            aliases.append(old_name)
        row.aliases = json.dumps(aliases)
        row.canonical_name = proposed
    else:
        return False, "invalid field"
    return True, proposed


def _merge_registry_rows(session: SASession, source_name: str, target_row: BiomarkerRegistry,
                         patient_id: int | None = None) -> tuple[bool, str]:
    """Fold a biomarker name into another registry row (no commit).

    Used by the data-quality "merge" fix (_apply_registry_fix) to resolve
    cross-entry duplicates/typos. Everything named after ``source_name`` is
    migrated onto the target:
      - the DataPoint and BiomarkerInfo rows named ``source_name`` are renamed
        to the target — scoped to ``patient_id`` when given, across all patients
        otherwise (see :func:`_migrate_name_rows`);
      - if a registry row exists for ``source_name``, its units are merged into
        the target's (case-insensitive dedup) and the row is deleted;
      - ``source_name`` is appended to the target's aliases so
        resolve_canonical() still maps incoming PDF names onto the survivor.

    A missing source registry row is NOT an error: the duplicate check feeds the
    LLM the patient's raw data-point names, so a variant often has data points
    but no registry row yet — only the canonical target does. Returns (ok, detail).
    """
    # Migrate data points and info rows, source -> target (patient-scoped).
    _migrate_name_rows(session, source_name, target_row.canonical_name, patient_id)

    # Merge units into the target (case-insensitive dedup, keep target order).
    def _as_list(raw):
        try:
            val = json.loads(raw) if raw else []
        except (json.JSONDecodeError, TypeError):
            return []
        return val if isinstance(val, list) else []

    source_row = (
        session.query(BiomarkerRegistry)
        .filter(func.lower(BiomarkerRegistry.canonical_name) == source_name.lower())
        .first()
    )
    target_units = _as_list(target_row.units)
    source_units = _as_list(source_row.units) if source_row is not None else []
    have = {str(u).strip().lower() for u in target_units}
    for u in source_units:
        key = str(u).strip().lower()
        if key and key not in have:
            target_units.append(u)
            have.add(key)
    target_row.units = json.dumps(target_units)

    # Keep the source name resolvable as an alias of the survivor.
    aliases = _as_list(target_row.aliases)
    if source_name.lower() not in {str(a).lower() for a in aliases}:
        aliases.append(source_name)
    target_row.aliases = json.dumps(aliases)

    if source_row is not None:
        session.delete(source_row)
    return True, target_row.canonical_name


def update_biomarker_registry(session: SASession, canonical_name: str, field: str, proposed: str,
                              patient_id: int | None = None) -> dict:
    """Manually edit one field of a registry row (source='manual').

    If the name has no registry row yet (e.g. a custom biomarker), 'unit' and
    'ref_range' edits create the row; 'name' edits still require an existing
    row. Returns {'status': 'applied'|'skipped', 'field': str, 'detail': str}.

    ``patient_id`` scopes the DATA migration of a 'name' edit to one patient.
    The registry row itself is always global — it is shared reference data — but
    a rename must never rewrite measurements belonging to a different patient.
    """
    field = str(field).strip()
    proposed = str(proposed).strip()
    if field not in ("name", "unit", "ref_range") or not proposed:
        return {"status": "skipped", "field": field, "detail": "invalid suggestion"}

    row = (
        session.query(BiomarkerRegistry)
        .filter(func.lower(BiomarkerRegistry.canonical_name) == canonical_name.lower())
        .first()
    )
    if row is None:
        if field == "name":
            return {
                "status": "skipped", "field": field,
                "detail": f"registry row not found for '{canonical_name}' — rename requires an existing registry entry",
            }
        # Promote the name to a full registry row so unit/ref_range can be set.
        row = BiomarkerRegistry(
            canonical_name=canonical_name,
            units="[]",
            aliases="[]",
            source="manual",
            updated_at=datetime.utcnow(),
        )
        session.add(row)

    ok, detail = _mutate_registry_row(session, row, field, proposed, patient_id=patient_id)
    if not ok:
        return {"status": "skipped", "field": field, "detail": detail}

    row.source = "manual"
    row.updated_at = datetime.utcnow()
    session.commit()
    _registry_cache_invalidate()
    return {"status": "applied", "field": field, "detail": proposed}


# ── Reference Range Backfill ──────────────────────────────────────────────────

def backfill_reference_ranges(session: SASession, patient_id: int | None = None) -> dict:
    """Backfill missing ref_low/ref_high for DataPoints using registry defaults.

    ``patient_id`` restricts the pass to one patient's measurements — the
    button that triggers it always belongs to the selected patient, and writing
    reference ranges into another patient's rows is editing their data. The
    registry it reads from stays global (reference data), only the writes are
    scoped. ``None`` keeps the all-patient pass for callers that genuinely want
    it (none in the UI today).

    For each DataPoint where either ref_low or ref_high is None, looks up the
    canonical name in the active DB registry (seeded from config, mutable via
    accepted LLM proposals) by exact name or alias, ignoring case. A name that
    merely CONTAINS a known marker is a different one: "Kreatinin im Urin" must
    not get the range for blood.

    Applies the default_ref range (with unit conversion if needed).

    Returns a dict with 'updated', 'skipped_unknown', 'skipped_no_range',
    'skipped_unconvertible', 'skipped_missing_unit', and 'skipped_reference'.
    A missing unit is not enough context to assume the registry's default unit,
    so those rows stay untouched rather than receiving potentially false abnormal
    flags.  Printed numeric, qualitative, unparseable and one-sided references
    are also left alone: a default must never overwrite their semantics.
    """
    import config as _config

    registry = get_registry(session)
    updated = 0
    skipped_unknown = 0
    skipped_no_range = 0
    skipped_unconvertible = 0
    skipped_missing_unit = 0
    skipped_reference = 0

    # Find all DataPoints where EITHER ref_low OR ref_high is NULL
    missing_q = session.query(DataPoint).filter(
        DataPoint.ref_low.is_(None) | DataPoint.ref_high.is_(None)
    )
    if patient_id is not None:
        missing_q = missing_q.join(Report, DataPoint.report_id == Report.id).filter(
            Report.patient_id == patient_id
        )
    missing_dps = missing_q.all()

    for dp in missing_dps:
        # A printed reference is evidence, not a missing value waiting for a
        # registry fallback.  This includes structured one-sided bounds (raw
        # text may be NULL), and a missing reference whose default already
        # supplied one bound.  Legacy rows have no status/raw metadata and keep
        # the historical backfill behavior.
        printed_reference = (
            dp.reference_raw is not None
            or dp.reference_status in {"numeric", "qualitative", "unparseable"}
            or (dp.reference_status == "missing"
                and (dp.ref_low is not None or dp.ref_high is not None))
        )
        if printed_reference:
            skipped_reference += 1
            continue

        # Try flexible lookup: exact match, alias match, or partial match
        info = _find_biomarker_info(dp.canonical_name, registry, exact_only=True)
        if not info or not _config.default_range_applies(
                dp.canonical_name, dp.report.patient.sex if dp.report.patient else None):
            skipped_unknown += 1
            continue

        default_ref = info.get("default_ref")
        if not default_ref:
            skipped_no_range += 1
            continue

        ref_unit = default_ref.get("unit", "")
        ref_low = default_ref.get("low")
        ref_high = default_ref.get("high")

        # Skip biomarkers with no meaningful range (e.g., urine dipsticks)
        if ref_low is None and ref_high is None:
            skipped_no_range += 1
            continue

        dp_unit = clean_unit(dp.unit) or ""
        if not dp_unit and ref_unit:
            # The number and the registry range do not share a known unit
            # context. Do not invent one during an automatic backfill.
            skipped_missing_unit += 1
            continue

        # Convert units if the DataPoint's unit differs from the default.
        # Uses the single name-aware converter in config.py. If the conversion is
        # unsupported we skip rather than applying a range in the wrong unit
        # (which would produce false abnormal flags).
        if dp_unit and ref_unit and normalize_unit(dp_unit) != normalize_unit(ref_unit):
            converted_low, converted_high = _config._convert_ref_range(
                dp.canonical_name, ref_low, ref_high, ref_unit, dp_unit
            )
            if converted_low is None and converted_high is None:
                skipped_unconvertible += 1
                continue
            ref_low = converted_low
            ref_high = converted_high

        # Only set values that are actually None (preserve existing partial data).
        new_low = dp.ref_low if dp.ref_low is not None else ref_low
        new_high = dp.ref_high if dp.ref_high is not None else ref_high
        if reference_bounds_error(new_low, new_high):
            skipped_reference += 1
            continue
        if (new_low, new_high) == (dp.ref_low, dp.ref_high):
            continue
        dp.ref_low, dp.ref_high = new_low, new_high
        recompute_abnormal(dp)
        updated += 1

    if updated > 0:
        session.commit()

    return {
        "updated": updated,
        "skipped_unknown": skipped_unknown,
        "skipped_no_range": skipped_no_range,
        "skipped_unconvertible": skipped_unconvertible,
        "skipped_missing_unit": skipped_missing_unit,
        "skipped_reference": skipped_reference,
    }


def _find_biomarker_info(canonical_name: str, biomarkers_dict: dict, *,
                         exact_only: bool = False) -> dict | None:
    """Find biomarker info using flexible matching.

    Tries in order:
      1. Exact key match (case-insensitive)
      2. Alias match (case-insensitive)
      3. Partial/substring match of the name against config keys
      4. Partial/substring match of the name against aliases

    Substring tiers (3 and 4) require BOTH sides to have length >= 3 so that
    short lab abbreviations (e.g. "Cr" for creatinine) cannot accidentally
    match unrelated entries such as "CRP". When a substring tier matches
    multiple candidates, the LONGEST candidate wins (most specific name);
    ties are broken by first-seen order. Tier 3 logs a warning naming all
    ambiguous keys; tier 4 logs a warning when multiple distinct registry
    entries matched.
    """
    name_lower = canonical_name.strip().lower()

    # 1. Exact match
    for key, info in biomarkers_dict.items():
        if key.lower() == name_lower:
            return info

    # 2. Alias match
    for key, info in biomarkers_dict.items():
        for alias in info.get("aliases", []):
            if alias.lower() == name_lower:
                return info

    if exact_only:
        return None

    # 3. Partial match - check if the DB name is a substring of a config key or vice versa.
    # Both sides must be >= 3 chars so short abbreviations ("Cr") can't hit
    # unrelated entries ("CRP"). Collect ALL matches; the longest key wins.
    if len(name_lower) >= 3:
        matches = []  # (key, info), first-seen order
        for key, info in biomarkers_dict.items():
            key_lower = key.lower()
            if len(key_lower) >= 3 and (name_lower in key_lower or key_lower in name_lower):
                matches.append((key, info))
        if len(matches) == 1:
            return matches[0][1]
        if len(matches) > 1:
            best_key, best_info = max(matches, key=lambda m: len(m[0]))
            _logger.warning(
                "Ambiguous substring match for %r against keys %s; using longest key %r",
                canonical_name, [k for k, _ in matches], best_key,
            )
            return best_info

    # 4. Abbreviation match - check if DB name matches any alias abbreviation.
    # Same minimum-length rule as tier 3: both sides >= 3 chars. Collect all
    # matches across all registry entries; the longest alias wins (ties broken
    # by first-seen order).
    if len(name_lower) >= 3:
        matches = []  # (alias, key, info), first-seen order
        for key, info in biomarkers_dict.items():
            for alias in info.get("aliases", []):
                alias_lower = alias.lower()
                if len(alias_lower) >= 3 and (name_lower in alias_lower or alias_lower in name_lower):
                    matches.append((alias, key, info))
        if len(matches) == 1:
            return matches[0][2]
        if len(matches) > 1:
            best_alias, best_key, best_info = max(matches, key=lambda m: len(m[0]))
            if len({k for _, k, _ in matches}) > 1:
                _logger.warning(
                    "Ambiguous alias substring match for %r against aliases %s; using longest alias %r (key %r)",
                    canonical_name, [a for a, _, _ in matches], best_alias, best_key,
                )
            return best_info

    return None


# ── Data Quality Findings ─────────────────────────────────────────────────────

def get_data_quality_findings(
    session: SASession,
    patient_id: int | None = None,
    status: str | None = "pending",
) -> list[DataQualityFinding]:
    """Return data-quality findings, optionally filtered by patient and status."""
    q = session.query(DataQualityFinding)
    if patient_id is not None:
        q = q.filter(DataQualityFinding.patient_id == patient_id)
    if status:
        q = q.filter(DataQualityFinding.status == status)
    return q.order_by(DataQualityFinding.id).all()


def clear_patient_data_quality_findings(session: SASession, patient_id: int, source: str | None = "check") -> int:
    """Delete a patient's findings (used before re-running the check so stale
    findings from a previous run don't linger).

    ``source`` scopes the delete: the on-demand check clears only its own
    findings (``"check"``) and leaves the column-confusion findings that
    extraction produced (``"extraction"``) alone — those belong to a report, and
    re-running the quality check must not silently discard them. Pass ``None``
    to clear every finding for the patient.
    """
    q = session.query(DataQualityFinding).filter(DataQualityFinding.patient_id == patient_id)
    if source:
        q = q.filter(DataQualityFinding.source == source)
    n = q.delete(synchronize_session=False)
    if n:
        session.commit()
    return n


def _get_owned_data_quality_finding(
        session: SASession, finding_id: int,
        patient_id: int | None = None) -> DataQualityFinding | None:
    """Return a finding only when its complete ownership chain is valid.

    Patient-facing callers must pass the selected ``patient_id``.  The optional
    form is kept for legacy administrative/test callers: it uses the finding's
    own patient as the mutation scope rather than guessing a UI identity.
    Report and extraction-entry checks also cover imported rows whose
    denormalised patient id and report owner have drifted apart.
    """
    f = session.get(DataQualityFinding, finding_id)
    if f is None:
        return None
    scope = f.patient_id if patient_id is None else patient_id
    if scope is None or f.patient_id != scope:
        return None
    if f.report_id is not None:
        report = session.get(Report, f.report_id)
        if report is None or report.patient_id != scope:
            return None
    if f.extraction_entry_id is not None:
        entry = session.get(ExtractionEntry, f.extraction_entry_id)
        if entry is None or entry.patient_id != scope:
            return None
        if f.report_id is not None and entry.report_id != f.report_id:
            return None
        entry_report = session.get(Report, entry.report_id)
        if entry_report is None or entry_report.patient_id != scope:
            return None
    return f


def dismiss_data_quality_finding(
        session: SASession, finding_id: int,
        patient_id: int | None = None) -> bool:
    """Mark one owned pending finding as dismissed.

    Dismissing is a review verdict: the extraction quarantine on the finding's
    owned data points is lifted once no other pending finding for the same
    patient targets them (see :func:`_clear_review_for_data_points`). A finding
    id from another patient is refused when ``patient_id`` is supplied.
    """
    f = _get_owned_data_quality_finding(session, finding_id, patient_id)
    if f is None or f.status != "pending":
        return False
    f.status = "dismissed"
    if f.target_type == "data_point" and f.data_point_ids:
        try:
            ids = json.loads(f.data_point_ids)
        except (json.JSONDecodeError, TypeError):
            ids = []
        if not isinstance(ids, list):
            ids = []
        owned_ids = [
            dp.id for dp in _finding_data_points_owned(
                session, f, [i for i in ids if isinstance(i, int)])
        ]
        _clear_review_for_data_points(session, owned_ids, f.patient_id)
    elif f.target_type == "extraction_entry" and f.extraction_entry_id is not None:
        entry = _owned_extraction_entry(session, f.extraction_entry_id, f.patient_id)
        # An entry still waiting for review is decided there, not here.
        if entry is not None and entry.review_status != "pending" \
                and entry.activated_data_point_id is not None:
            session.flush()
            _clear_review_for_data_points(
                session, [entry.activated_data_point_id], f.patient_id)
    session.commit()
    return True


def clear_resolved_data_quality_findings(session: SASession, patient_id: int | None = None) -> int:
    """Delete applied/dismissed findings (optionally scoped to one patient).

    Pending findings are never touched."""
    q = session.query(DataQualityFinding).filter(
        DataQualityFinding.status.in_(["applied", "dismissed"])
    )
    if patient_id is not None:
        q = q.filter(DataQualityFinding.patient_id == patient_id)
    n = q.delete(synchronize_session=False)
    if n:
        session.commit()
    return n


def recompute_abnormal(dp: DataPoint) -> None:
    """Recompute is_abnormal from the stored result and its reference.

    Numeric rows use the existing one-sided bounds. Qualitative rows are only
    comparable when the printed reference is qualitative too; otherwise the
    flag is cleared instead of inventing a normal/abnormal judgement.
    """
    if reference_bounds_error(dp.ref_low, dp.ref_high):
        dp.is_abnormal = False
        return
    if dp.value is None:
        dp.is_abnormal = bool(
            dp.qualitative_value
            and qualitative_result_is_abnormal(dp.qualitative_value, dp.reference_raw)
        )
        return
    if dp.ref_low is None and dp.ref_high is None:
        dp.is_abnormal = False
        return
    below = dp.ref_low is not None and dp.value < dp.ref_low
    above = dp.ref_high is not None and dp.value > dp.ref_high
    dp.is_abnormal = below or above


def _set_numeric_result(dp: DataPoint, value: float) -> None:
    """Make a row a numeric measurement: number, kind and reading together.

    Setting only ``value`` on a row that held 'positiv' left a row that was
    both at once. The report's original reading stays in ``Report.raw_text``.
    """
    dp.value = float(value)
    dp.qualitative_value = None
    dp.value_kind = "numeric"
    dp.value_raw = f"{dp.value:g}"


# What a DataPoint and its ExtractionEntry both say about one measurement.
_MEASUREMENT_FIELDS = (
    "canonical_name", "value", "unit", "ref_low", "ref_high", "reference_raw",
    "reference_unit", "reference_status", "value_raw", "qualitative_value",
    "value_kind",
)


def _entry_for_data_point(session: SASession, dp: DataPoint):
    """The review entry a measurement was activated from, if there is one."""
    entry = session.query(ExtractionEntry).filter(
        ExtractionEntry.activated_data_point_id == dp.id,
        ExtractionEntry.report_id == dp.report_id).first()
    if entry is None and dp.entry_uid:
        entry = session.query(ExtractionEntry).filter(
            ExtractionEntry.entry_uid == dp.entry_uid,
            ExtractionEntry.report_id == dp.report_id).first()
    return entry


def _record_user_correction(session: SASession, dp: DataPoint) -> None:
    """Mark an accepted or typed change as the user's own word.

    The review entry is what a reprocess and a later confirmation copy back, so
    it has to say the same as the row. Otherwise the old number returns.
    """
    dp.is_corrected = True
    entry = _entry_for_data_point(session, dp)
    if entry is None or entry.review_status == "rejected":
        return
    for field in _MEASUREMENT_FIELDS:
        setattr(entry, field, getattr(dp, field))
    if entry.review_status == "confirmed":
        entry.review_status = "corrected"
        entry.reviewed_at = datetime.utcnow()


def _unit_matches_marker_units(unit: str, reg_units: list[str]) -> bool:
    """Strict: is ``unit`` one of (or a notation variant of) the marker's OWN units?

    Unlike ``config.unit_known_for_marker`` (lenient — True for unknown/ambiguous
    fragments), this returns True ONLY when the unit matches a unit the marker
    itself lists. Used both by the relabel-vs-convert plausibility check and by
    the stale-proposal guard in ``_apply_measurement_fix``.
    """
    if not unit or not reg_units:
        return False
    u = _config._norm_unit(unit)
    return any(_config._norm_unit(ru) == u
               or _config._units_equivalent(u, _config._norm_unit(ru))
               for ru in reg_units)


def _value_implausible_under_old_unit(dp: DataPoint, old_unit: str, new_unit: str,
                                      _config) -> bool:
    """True when a ``set_unit`` fix should RELABEL (keep the number) not CONVERT.

    The category-error signature the live DB showed: ALT/AST stored in 'mg/dl'
    while the values are enzyme-scale (they belong in U/l), or Harnsäure in 'U/l'
    while the values are mg/dl-scale. The stored LABEL is the error, not the
    number — converting such a value invents a wrong measurement.

    Fires only when ALL hold, so a legitimate conversion (Glukose 100 mg/dl →
    mmol/l) still converts:
      1. the OLD unit is NOT a unit this marker is ever reported in (foreign →
         the label itself is the mistake);
      2. the NEW unit IS one of the marker's registry units;
      3. the value fits the marker's default range under the NEW unit within a
         wide tolerance (right order of magnitude, so the number really was
         printed in the new unit).
    """
    if not old_unit or not new_unit or dp.value is None:
        return False
    info = (_config._CANONICAL_BIOMARKERS.get(dp.canonical_name)
            if dp.canonical_name else None)
    reg_units = list((info or {}).get("units") or [])
    if not reg_units:
        return False

    # (1) old unit foreign to the marker, (2) new unit native to it.
    if _unit_matches_marker_units(old_unit, reg_units) \
            or not _unit_matches_marker_units(new_unit, reg_units):
        return False

    # (3) value plausible under the new unit's default range (wide tolerance so a
    # genuinely pathological-but-right-magnitude value still relabels).
    d_low, d_high, _du = _config.get_default_ref_range(
        dp.canonical_name, new_unit, registry=_config._CANONICAL_BIOMARKERS
    )
    if d_low is None and d_high is None:
        return False
    value = dp.value
    if d_low is not None and value < d_low / 10.0:
        return False
    if d_high is not None and value > d_high * 10.0:
        return False
    return True


def _finding_data_points_owned(session: SASession, finding: DataQualityFinding,
                               ids: list) -> list[DataPoint]:
    """The DataPoints among ``ids`` that really belong to ``finding``, in id order.

    A finding stores bare data-point ids, and SQLite reuses ids once their rows
    are deleted (a report delete or reprocess). An id is only honoured when its
    row sits in a report of ``finding.patient_id`` — and in ``finding.report_id``
    when the finding names one — so a stale finding can never touch a row that
    inherited the id, least of all another patient's. Foreign or missing ids
    are dropped.
    """
    dps = []
    for i in ids:
        dp = session.get(DataPoint, i)
        if dp is None:
            continue
        if finding.report_id is not None and dp.report_id != finding.report_id:
            continue
        report = session.get(Report, dp.report_id)
        if report is None or report.patient_id != finding.patient_id:
            continue
        dps.append(dp)
    return dps


def _apply_measurement_fix(session: SASession, action: str | None, params: dict,
                           dps: list[DataPoint]) -> tuple[bool, str]:
    """Apply one fix to measurement rows. Returns (ok, detail). No commit.

    ``dps`` may hold rows that are not in the session: the fix for a staged
    entry is worked out on a copy first.

    Supported actions:
      - set_ref_range: correct the stored ref bounds on the named data points
        (converting to each point's own unit when the proposed range is in a
        different unit), then recompute is_abnormal. The measured value is
        never touched.
      - set_unit: change the stored unit of the named data points, converting
        the measured value and any stored ref bounds with the name-aware
        conversion table; unsupported conversions skip the point. Recomputes
        is_abnormal afterwards.
      - disable_value: mark the measurements disabled so they are excluded from
        charts and analyses; their risk flags are removed immediately.

    ``reference_raw``/``reference_unit``/``reference_status`` describe what the
    source report printed; they are deliberately NOT rewritten when a finding
    corrects ``ref_low``/``ref_high`` or converts a unit. The corrected numeric
    bounds and the original printed evidence answer different questions, and
    the report's raw extraction JSON remains the audit trail for both.
    """
    if action == "set_ref_range":
        low = params.get("low")
        high = params.get("high")
        unit = clean_unit(str(params.get("unit", "") or "")) or ""
        if low is None and high is None:
            return False, "no ref range bounds provided"
        if reference_bounds_error(low, high):
            return False, "reference minimum must not exceed maximum"
        import config as _config
        updated = 0
        for dp in dps:
            c_low, c_high = low, high
            # If the proposed range is in a different unit than this data point,
            # convert it (name-aware). An unsupported conversion skips the point
            # rather than stamping a range in the wrong unit.  A missing stored
            # unit is not a safe context for a unit-qualified proposal either.
            if unit and not dp.unit:
                return False, "data point has no unit for the proposed range"
            if unit and normalize_unit(unit) != normalize_unit(dp.unit):
                conv_low, conv_high = _config._convert_ref_range(
                    dp.canonical_name, low, high, unit, dp.unit
                )
                if conv_low is None and conv_high is None:
                    # The finding is all-or-nothing. Returning false makes the
                    # caller roll back conversions already staged for siblings.
                    return False, "no data point could be updated (unsupported unit conversion?)"
                c_low, c_high = conv_low, conv_high
            # A one-sided proposal is a complete replacement, not a patch:
            # ``< 5`` means high=5 and low=None, and ``> 90`` means low=90 and
            # high=None. Leaving a non-None old bound in place would silently
            # turn the corrected one-sided range into a different range.
            if reference_bounds_error(c_low, c_high):
                return False, "reference minimum must not exceed maximum"
            dp.ref_low = float(c_low) if c_low is not None else None
            dp.ref_high = float(c_high) if c_high is not None else None
            recompute_abnormal(dp)
            updated += 1
        if not updated:
            return False, "no data point could be updated (unsupported unit conversion?)"
        return True, f"{updated} data point(s) updated"

    if action == "set_unit":
        new_unit = clean_unit(str(params.get("unit", "") or "")) or ""
        if not new_unit:
            return False, "no target unit provided"
        import config as _config
        updated = 0
        stale = 0
        for dp in dps:
            if reference_bounds_error(dp.ref_low, dp.ref_high):
                return False, "stored reference bounds are reversed"
            old_unit = clean_unit(dp.unit) or ""
            if old_unit and old_unit.lower() == new_unit.lower():
                # Same unit — nothing to convert, just normalize the label.
                dp.unit = new_unit
                recompute_abnormal(dp)
                updated += 1
                continue
            if dp.value is None:
                # Qualitative measurements have nothing numeric to convert, but
                # their unit label can still be corrected through the shared
                # relabel implementation.
                if not _set_dp_unit(dp, new_unit):
                    return False, f"cannot convert to '{new_unit}'"
                updated += 1
                continue
            # Notation variant of the SAME physical unit ('/nl' → '10^3/µl',
            # 'ng/l' → 'pg/ml', 'Tsd/µl' → '10³/µl'): numerically identical, so
            # relabel WITHOUT touching the value or the stored range.
            if _config._units_equivalent(old_unit, new_unit):
                dp.unit = new_unit
                recompute_abnormal(dp)
                updated += 1
                continue
            # A genuine unit change. Before converting, check whether the stored
            # value is even PLAUSIBLE under the old unit: if it is wildly off the
            # marker's registry range under the old unit but lands in range under
            # the new one, the number was almost certainly printed in the NEW unit
            # and the old label is the error (the live DB's ALT/AST stored in
            # 'mg/dl' while the values are enzyme-scale). Converting such a value
            # would invent a wrong number, so relabel it instead. When the value
            # IS plausible under the old unit (Glukose 100 mg/dl), convert.
            if _value_implausible_under_old_unit(dp, old_unit, new_unit, _config):
                dp.unit = new_unit
                recompute_abnormal(dp)
                updated += 1
                continue
            # Convert the measured value (name-aware). An unsupported
            # conversion skips the point rather than storing a value in the
            # wrong unit.
            conv_value, _ = _config._convert_ref_range(
                dp.canonical_name, dp.value, dp.value, old_unit, new_unit
            )
            if conv_value is None:
                # Classify the failure. When the value already sits in a unit
                # this marker IS measured in, but the proposed unit is foreign
                # to it, the proposal was computed against a DIFFERENT (wrong)
                # name — almost always a rename after the finding was raised.
                # The live case: an ambiguous 'Testosteron' resolved to
                # 'Testosteron gesamt' (units ng/dl, nmol/l), so the unit guard
                # flagged the row's 'pg/ml' and proposed set_unit→ng/dl; the user
                # then renamed it to 'Testosteron frei' (units pg/ml, pmol/l),
                # where 'pg/ml' is correct and 'ng/dl' is not a unit this marker
                # is ever measured in. Converting would move a correctly-labelled
                # value into a foreign unit (and there is no pg/ml→ng/dl factor,
                # so it just fails). Count it as stale so the message says so
                # plainly — the manual correction form is the way out — instead of
                # implying a broken conversion table.
                reg_units = list(
                    (get_registry(session).get(dp.canonical_name) or {}).get("units") or []
                )
                if reg_units and _unit_matches_marker_units(old_unit, reg_units) \
                        and not _unit_matches_marker_units(new_unit, reg_units):
                    return False, ("the proposed unit is not a unit this marker is "
                                   "measured in — the marker was likely renamed after "
                                   "this finding was created. The stored unit looks "
                                   "correct; use the manual correction below instead.")
                # A later sibling must not be left converted while this finding
                # is reported as skipped; the caller rolls back the transaction.
                return False, "no data point could be updated (unsupported unit conversion?)"
            dp.value = float(conv_value)
            # Convert stored ref bounds when present (assumed to be in the
            # old unit); an unsupported conversion drops them.
            if dp.ref_low is not None or dp.ref_high is not None:
                c_low, c_high = _config._convert_ref_range(
                    dp.canonical_name, dp.ref_low, dp.ref_high, old_unit, new_unit
                )
                if reference_bounds_error(c_low, c_high):
                    return False, "reference minimum must not exceed maximum"
                dp.ref_low, dp.ref_high = c_low, c_high
            dp.unit = new_unit
            recompute_abnormal(dp)
            updated += 1
        if not updated:
            if stale:
                # The proposal no longer fits the marker's current name — almost
                # always because the marker was renamed after the finding was
                # raised. Tell the user plainly rather than implying a broken
                # conversion table; the manual correction form is the way out.
                return False, ("the proposed unit is not a unit this marker is "
                               "measured in — the marker was likely renamed after "
                               "this finding was created. The stored unit looks "
                               "correct; use the manual correction below instead.")
            return False, "no data point could be updated (unsupported unit conversion?)"
        return True, f"{updated} data point(s) updated"

    if action == "disable_value":
        for dp in dps:
            dp.is_disabled = True
            session.query(RiskFlag).filter(RiskFlag.data_point_id == dp.id).delete()
        return True, f"{len(dps)} value(s) disabled"

    if action == "set_value":
        # The second-pass auditor re-read the measurement off the correct column
        # and supplied it, without disputing the reference range. Only the value
        # changes; the stored bounds stay. (A value/reference swap that also
        # re-states the range uses swap_value_ref_range instead.)
        value = params.get("value")
        if value is None:
            return False, "no value provided"
        for dp in dps:
            if reference_bounds_error(dp.ref_low, dp.ref_high):
                return False, "stored reference bounds are reversed"
            parsed_value = parse_measurement_result(value, dp.unit)
            if parsed_value["error"] or parsed_value["value_kind"] != "numeric" \
                    or parsed_value["value"] is None:
                return False, "value is not a single numeric measurement"
            _set_numeric_result(dp, parsed_value["value"])
            recompute_abnormal(dp)
        return True, f"{len(dps)} value(s) corrected"

    if action == "clear_ref_range":
        # A reference range that turned out to be a stray measurement (or a
        # degenerate single-point range) with no usable registry default to
        # replace it with: drop the bounds rather than keep a wrong range. The
        # measured value is untouched; abnormality is recomputed (no bounds →
        # not abnormal, exactly like a report that printed no range at all).
        for dp in dps:
            dp.ref_low = None
            dp.ref_high = None
            recompute_abnormal(dp)
        return True, f"{len(dps)} reference range(s) cleared"

    if action == "swap_value_ref_range":
        # Undo a value/reference column mix-up: the stored bounds are replaced by
        # the range that was misread as the measurement, and the number that was
        # sitting in the reference field becomes the measurement. Fully determined
        # by the finding's params, so no unit conversion is attempted — the range
        # and the value came off the same printed row and share its unit.
        #
        # The second-pass auditor (verify job) may supply only a corrected value
        # (the printed measurement, read off the right column) without re-stating
        # the range, or only a corrected range without a value — either half is a
        # valid fix on its own, so the guard rejects only an entirely empty fix.
        low = params.get("low")
        high = params.get("high")
        value = params.get("value")
        if low is None and high is None and value is None:
            return False, "no reference range bounds or value provided"
        if reference_bounds_error(low, high):
            return False, "reference minimum must not exceed maximum"
        unit = clean_unit(str(params.get("unit", "") or "")) or ""
        import config as _config
        updated = 0
        for dp in dps:
            if low is not None or high is not None:
                # The fix restates the reference range, so swap it in. When the
                # proposed range was printed in a different unit than this point,
                # convert it (name-aware) rather than stamping a wrong-unit range.
                if unit and not dp.unit:
                    return False, "data point has no unit for the proposed range"
                if unit and normalize_unit(unit) != normalize_unit(dp.unit):
                    c_low, c_high = _config._convert_ref_range(
                        dp.canonical_name, low, high, unit, dp.unit
                    )
                    if c_low is None and c_high is None:
                        return False, "no data point could be updated (unsupported unit conversion?)"
                else:
                    c_low, c_high = low, high
                if reference_bounds_error(c_low, c_high):
                    return False, "reference minimum must not exceed maximum"
                dp.ref_low = float(c_low) if c_low is not None else None
                dp.ref_high = float(c_high) if c_high is not None else None
            # A value-only fix (auditor re-read the correct measurement) must keep
            # the existing range untouched — only restate the bounds when given.
            if value is not None:
                parsed_value = parse_measurement_result(value, dp.unit)
                if parsed_value["error"] or parsed_value["value_kind"] != "numeric" \
                        or parsed_value["value"] is None:
                    return False, "value is not a single numeric measurement"
                _set_numeric_result(dp, parsed_value["value"])
            recompute_abnormal(dp)
            updated += 1
        if not updated:
            return False, "no data point could be updated (unsupported unit conversion?)"
        return True, f"{updated} data point(s) updated"

    return False, f"unknown action '{action}'"


def _apply_entry_fix(session: SASession, finding: DataQualityFinding,
                     params: dict) -> tuple[bool, str]:
    """Apply a fix to one staged entry and the measurement activated from it.

    Accepting a proposal is the review verdict for the entry: the corrected
    reading becomes the active measurement. A series problem still needs the
    explicit column choice, so such an entry is refused here.
    """
    entry = session.get(ExtractionEntry, finding.extraction_entry_id) \
        if finding.extraction_entry_id is not None else None
    if entry is None:
        return False, "the extraction entry no longer exists"
    if entry.review_status == "rejected":
        return False, "the entry was rejected"
    if finding.action == "disable_value":
        result = _apply_review_decision(session, entry.id, entry.patient_id, "reject")
        return result["status"] == "applied", result["detail"]

    dp = _entry_data_point(session, entry)
    if dp is not None:
        ok, detail = _apply_measurement_fix(session, finding.action, params, [dp])
        if ok:
            _record_user_correction(session, dp)
            finding.status = "applied"
            _clear_review_for_data_points(session, [dp.id], entry.patient_id)
        return ok, detail

    copy = DataPoint(**{field: getattr(entry, field) for field in _MEASUREMENT_FIELDS})
    ok, detail = _apply_measurement_fix(session, finding.action, params, [copy])
    if not ok:
        return ok, detail
    for field in _MEASUREMENT_FIELDS:
        setattr(entry, field, getattr(copy, field))
    # The proposal answers the doubt about the reading, not about its column.
    if entry.review_reason not in _config.STRUCTURAL_REVIEW_REASONS:
        entry.review_reason = None
    result = _apply_review_decision(session, entry.id, entry.patient_id, "confirm")
    if result["status"] != "applied":
        return False, result["detail"]
    entry.review_status = "corrected"
    session.get(DataPoint, result["data_point_id"]).is_corrected = True
    return True, detail


def _apply_registry_fix(session: SASession, finding: DataQualityFinding, params: dict) -> tuple[bool, str]:
    """Apply a registry-level fix by reusing the existing mutation helpers.

    Returns (ok, detail). No commit — the caller commits once both the mutation
    and the status update are staged.

    ``finding.patient_id`` is passed down as the scope for every DataPoint /
    BiomarkerInfo migration. A finding is always raised in one patient's context
    (the data-quality check, the extractor guards, the verify audit), so
    accepting it may only rewrite that patient's measurements — never another
    patient's, which is what the unscoped global migration used to do.
    """
    scope = finding.patient_id
    if finding.action == "merge":
        target = str(params.get("target", "") or "").strip()
        source_name = finding.biomarker
        # The source (the redundant variant) often has data points but no
        # registry row — only the canonical target does. A missing source row
        # is fine: its data points are still migrated and the name becomes an
        # alias of the survivor.
        if not source_name or source_name.lower() == target.lower():
            return False, "merge source and target are identical"
        target_row = (
            session.query(BiomarkerRegistry)
            .filter(func.lower(BiomarkerRegistry.canonical_name) == target.lower())
            .first()
        )
        if target_row is None:
            # The LLM proposes merge targets from the patient's measurement
            # names, so a target that isn't a registry row yet may still be a
            # real biomarker (e.g. two Borrelia spellings, neither seeded).
            # Promote it to a registry row so the merge can run and the
            # survivor becomes a proper canonical entry. A target with no
            # measurements at all is a hallucination — skip it.
            has_measurements = (
                session.query(DataPoint.id)
                .join(Report, DataPoint.report_id == Report.id)
                .filter(
                    func.lower(DataPoint.canonical_name) == target.lower(),
                    Report.patient_id == scope,
                )
                .first()
                is not None
            )
            if not has_measurements:
                return False, f"merge target '{target}' not found in registry"
            target_row = BiomarkerRegistry(
                canonical_name=target, units="[]", aliases="[]",
                source="llm_accepted", updated_at=datetime.utcnow(),
            )
            session.add(target_row)
        ok, detail = _merge_registry_rows(session, source_name, target_row, patient_id=scope)
        if ok:
            target_row.source = "llm_accepted"
            target_row.updated_at = datetime.utcnow()
        return ok, detail

    if finding.action == "register_biomarker":
        # Promote a marker the extraction pipeline kept verbatim (no registry
        # row) to a proper canonical entry, so it gets a default reference
        # range and enters risk detection (critical values, trends, patterns).
        # Only names that actually have measurements qualify — a name with no
        # data points at all is a hallucination (mirrors the merge-target
        # guard above).
        name = (finding.biomarker or "").strip()
        if not name:
            return False, "no biomarker name"
        existing = (
            session.query(BiomarkerRegistry)
            .filter(func.lower(BiomarkerRegistry.canonical_name) == name.lower())
            .first()
        )
        if existing is not None:
            return False, f"'{name}' already has a registry row"
        has_measurements = (
            session.query(DataPoint.id)
            .join(Report, DataPoint.report_id == Report.id)
            .filter(
                func.lower(DataPoint.canonical_name) == name.lower(),
                Report.patient_id == scope,
            )
            .first()
            is not None
        )
        if not has_measurements:
            return False, f"'{name}' has no measurements — refusing to register"
        row = BiomarkerRegistry(
            canonical_name=name, units="[]", aliases="[]",
            source="llm_accepted", updated_at=datetime.utcnow(),
        )
        # Optional ref-range hint from the LLM ("0.5–5.0 mg/l"). Unparseable
        # hints are ignored — the row is still worth creating without a range.
        hint = str(params.get("ref_range", "") or "").strip()
        detail = f"registered '{name}'"
        if hint:
            low, high, unit = _parse_ref_range(hint)
            if low is not None or high is not None:
                row.ref_low, row.ref_high, row.ref_unit = low, high, unit or None
                detail = f"registered '{name}' (ref {hint})"
        session.add(row)
        return True, detail

    field_map = {
        "registry_ref_range": ("ref_range", str(params.get("proposed", "") or "")),
        "registry_unit": ("unit", str(params.get("proposed", "") or "")),
        "registry_name": ("name", str(params.get("proposed", "") or "")),
    }
    mapped = field_map.get(finding.action)
    if mapped is None:
        return False, f"unknown registry action '{finding.action}'"
    field, proposed = mapped
    if not proposed:
        return False, "no proposed value"

    row = (
        session.query(BiomarkerRegistry)
        .filter(func.lower(BiomarkerRegistry.canonical_name) == finding.biomarker.lower())
        .first()
    )
    if row is None:
        # Promote the name to a registry row so unit/ref_range can be set,
        # mirroring update_biomarker_registry(). 'name' needs an existing row.
        if field in ("unit", "ref_range"):
            row = BiomarkerRegistry(
                canonical_name=finding.biomarker, units="[]", aliases="[]",
                source="manual", updated_at=datetime.utcnow(),
            )
            session.add(row)
        else:
            return False, f"registry row not found for '{finding.biomarker}'"

    ok, detail = _mutate_registry_row(session, row, field, proposed, patient_id=scope)
    if ok:
        row.source = "llm_accepted"
        row.updated_at = datetime.utcnow()
    return ok, detail


def apply_data_quality_finding(
        session: SASession, finding_id: int,
        patient_id: int | None = None) -> dict:
    """Apply one accepted, owned data-quality finding to the DB.

    Validates before mutating and commits only on success. Returns
    {'status': 'applied'|'skipped'|'error', 'detail': str}. A skipped or
    errored finding stays pending so the user can retry or dismiss it; an
    error means the fix and its review verdict were rolled back together.
    When ``patient_id`` is supplied, a finding owned by another patient is
    refused before any change; the optional form is the legacy administrative/
    test entry point described by :func:`_get_owned_data_quality_finding`.
    """
    f = _get_owned_data_quality_finding(session, finding_id, patient_id)
    if f is None or f.status != "pending":
        return {"status": "skipped", "detail": "finding not found, resolved, or owned by another patient"}

    try:
        params = json.loads(f.params_json) if f.params_json else {}
    except (json.JSONDecodeError, TypeError):
        params = {}
    if not isinstance(params, dict):
        params = {}

    # Resolve the owned target rows before applying the fix. Besides avoiding
    # a second query after the mutation, this lets the review verdict and the
    # quarantine update participate in the SAME transaction as the fix.
    target_dps: list[DataPoint] = []
    if f.target_type == "data_point":
        try:
            ids = json.loads(f.data_point_ids) if f.data_point_ids else []
        except (json.JSONDecodeError, TypeError):
            ids = []
        if not isinstance(ids, list):
            ids = []
        target_dps = _finding_data_points_owned(
            session, f, [i for i in ids if isinstance(i, int)])
        if not target_dps:
            return {"status": "skipped",
                    "detail": "no matching data points (already removed?)"}
        if len(target_dps) != len(ids):
            return {"status": "skipped",
                    "detail": "one or more target data points are missing or not owned"}
    owned_ids = [dp.id for dp in target_dps]

    try:
        if f.target_type == "data_point":
            ok, detail = _apply_measurement_fix(session, f.action, params, target_dps)
            if ok and f.action != "disable_value":
                for dp in target_dps:
                    _record_user_correction(session, dp)
        elif f.target_type == "extraction_entry":
            ok, detail = _apply_entry_fix(session, f, params)
        elif f.target_type == "registry":
            ok, detail = _apply_registry_fix(session, f, params)
        else:
            session.rollback()
            return {"status": "skipped",
                    "detail": f"unknown target_type '{f.target_type}'"}

        if not ok:
            # A fix helper may have staged changes for an earlier target before
            # discovering that a later target cannot be converted. Never let a
            # rejected finding leave those partial changes for a later commit.
            session.rollback()
            _registry_cache_invalidate()
            return {"status": "skipped", "detail": detail}

        # Accepting the fix is the review verdict for a quarantined row. Mark
        # the finding and lift the quarantine before ONE commit: previously the
        # fix was committed first, so a failure here could leave a corrected
        # value with a permanently pending finding.
        f.status = "applied"
        if owned_ids:
            _clear_review_for_data_points(session, owned_ids, f.patient_id)
        session.commit()
    except Exception as exc:
        # Do not expose a half-applied medical-data edit. The caller can show
        # the error and retry; SQLite rolls back both the fix and its verdict.
        session.rollback()
        _registry_cache_invalidate()
        return {"status": "error",
                "detail": f"could not apply finding atomically: {exc}"}

    _registry_cache_invalidate()
    return {"status": "applied", "detail": detail}
