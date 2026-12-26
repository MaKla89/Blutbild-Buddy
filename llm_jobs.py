"""Background LLM job queue (WP6).

Long-running LLM operations (PDF processing, risk refresh, summary
regeneration, bulk description/interpretation generation, reference-range
backfill, registry validation) run in daemon worker threads instead of
blocking the Streamlit script. This means:

  * a page refresh or browser close does NOT lose progress — the worker
    keeps running and writes its state to the ``llm_jobs`` table,
  * the "LLM-Jobs" tab polls that table (``list_llm_jobs``) to show recent
    and running jobs with live progress,
  * at most one job per kind runs at a time (kind lock), so two clicks can
    never double-submit the same operation.

Worker-thread rules (important):
  * workers must NEVER touch ``st.session_state`` — all settings are
    captured as a snapshot at submit time and stored in
    ``LlmJob.config_json``, applied via ``llm_client.set_job_config()``
    (thread-local) so every nested LLM call resolves the right config,
  * translations use ``t(key, lang=...)`` with the language captured at
    submit time — never the session-state-based default,
  * each worker owns its own DB session (SQLite WAL + busy_timeout make
    concurrent access with the UI safe).
"""

import json
import logging
import threading
from datetime import datetime, timedelta

_log = logging.getLogger(__name__)

import streamlit as st

import config
from openai import APIConnectionError, APITimeoutError
from sqlalchemy import func
from database import (
    Patient, Report, DataPoint, RiskFlag, PatientSummary,
    ExtractionEntry, get_session, create_llm_job, get_llm_job,
    upsert_biomarker_info, backfill_reference_ranges, create_patient_summary,
    get_registry, patient_profile_dict, collect_report_artifacts, measurement_date,
    DataQualityFinding, find_variant_candidates,
    get_chat_conversation, ReportArtifact,
)
from llm_client import (
    _build_client, set_job_config,
    generate_patient_summary, generate_biomarker_description,
    generate_biomarker_interpretation,
    run_biomarker_quality_check, run_duplicate_check,
    is_job_aborted, request_job_abort, set_current_job_id, clear_job_abort,
    chat_with_data, verify_page_extraction,
)
from analyzer import refresh_risk_flags
from extractor import process_new_pdfs, _parse_reference_range
from schemas import (
    ExtractedPage, TableColumn, BiomarkerEntry, parse_measurement_result,
    reference_bounds_error,
)
from translations import t, _get_lang

# Kinds that mutate data the main tabs render — when one of these finishes,
# the UI requests a full app rerun so the new data is picked up.
DATA_AFFECTING_KINDS = {
    "process_pdfs", "reprocess_pdfs", "verify_extraction", "refresh_risks", "regen_summary",
    "bulk_descriptions", "bulk_interpretations", "backfill",
    "data_quality_check", "gen_description", "gen_interpretation",
}

# One worker per (kind, patient): prevents duplicate submissions of the same
# operation for the same patient. Keyed by patient as well as kind because the
# lock is process-global — keyed by kind alone, patient A's running
# process_pdfs would make patient B's "Alle PDFs verarbeiten" button report
# "already running" and refuse to start, which is a cross-patient interference
# bug even though no data leaks. App-level kinds (test_connection) pass
# patient_id=None and keep a single global slot.
_active_kinds: set[tuple[str, int | None]] = set()
# Job ids with a live worker thread in THIS process — startup cleanup must
# never mark these interrupted (they are still running).
_active_job_ids: set[int] = set()
_kind_lock = threading.Lock()


def active_job_ids() -> frozenset[int]:
    """Job ids whose worker threads are alive in this process."""
    with _kind_lock:
        return frozenset(_active_job_ids)

# Job id of the currently running worker (set in _run_job) so nested loops
# can update progress without threading it through every call signature.
_current_job_id_var = threading.local()


def _capture_config_snapshot() -> dict:
    """Capture active LLM/render settings + language from session state.

    The original session keys are the active/saved values.  Settings widgets
    use separate ``draft_*`` keys, so unsubmitted edits cannot leak into this
    snapshot.  Called on the main script thread at submit time only; the
    snapshot is stored in ``LlmJob.config_json`` and applied in the worker via
    ``set_job_config()`` — workers never read session state themselves.
    """
    return {
        "base_url": st.session_state.get("llm_base_url"),
        "api_key": st.session_state.get("llm_api_key"),
        "model": st.session_state.get("llm_model"),
        "timeout": st.session_state.get("llm_timeout"),
        "dpi": st.session_state.get("pdf_dpi", 200),
        "batch_size": st.session_state.get("pdf_batch_size", 0),
        "staged_review": st.session_state.get("staged_review", False),
        "lang": _get_lang(),
    }


def submit_job(kind: str, label_key: str, params: dict | None = None, runner=None,
               patient_id: int | None = None, config_override: dict | None = None):
    """Submit a background job; returns the LlmJob row, or None if the same
    operation is already pending/running **for the same patient** (UI shows
    "already running").

    ``runner`` is a test hook: a callable(job_id) that executes the worker
    synchronously instead of spawning a daemon thread.

    ``patient_id`` is the scope of the kind lock and is stored on the job row.
    When not passed explicitly it is read from ``params["patient_id"]`` — every
    patient-scoped kind already carries it there, so a call site cannot forget
    it and accidentally share a lock slot (or a job list) with another patient.
    """
    if patient_id is None and isinstance(params, dict):
        patient_id = params.get("patient_id")
    if patient_id is None and kind == "chat_answer" and isinstance(params, dict):
        # Resolve the same ownership that create_llm_job() uses for the row.
        # Otherwise the lock is reserved as (chat_answer, None), while the
        # worker releases (chat_answer, conversation.patient_id), leaking the
        # original slot after the first answer.
        conversation_id = params.get("conversation_id")
        if conversation_id is not None:
            session = get_session()
            try:
                conversation = get_chat_conversation(session, conversation_id)
                if conversation is not None:
                    patient_id = conversation.patient_id
            finally:
                session.close()
    lock_key = (kind, patient_id)
    with _kind_lock:
        if lock_key in _active_kinds:
            return None
        _active_kinds.add(lock_key)

    lang = _get_lang()
    snapshot = _capture_config_snapshot()
    if config_override:
        # Explicit per-job values (currently Test Connection drafts) must not
        # mutate the active session settings or any previously captured job.
        snapshot.update({
            key: value for key, value in config_override.items() if key in snapshot
        })
    session = get_session()
    try:
        job = create_llm_job(session, kind, t(label_key, lang=lang),
                             config=snapshot, params=params, patient_id=patient_id)
    except Exception:
        # Job creation failed (e.g. transient DB lock): release the kind lock
        # so this kind isn't permanently blocked in this process.
        with _kind_lock:
            _active_kinds.discard(lock_key)
        raise
    finally:
        session.close()

    with _kind_lock:
        _active_job_ids.add(job.id)

    if runner is not None:
        try:
            runner(job.id)
        finally:
            with _kind_lock:
                _active_job_ids.discard(job.id)
    else:
        try:
            threading.Thread(
                target=_run_job, args=(job.id, kind, patient_id), daemon=True,
            ).start()
        except Exception as e:
            # Thread creation failed (e.g. OS thread limit): without this the
            # kind would stay in _active_kinds forever and the row would sit
            # 'pending' — the kind blocked for the whole process lifetime.
            with _kind_lock:
                _active_kinds.discard(lock_key)
                _active_job_ids.discard(job.id)
            try:
                s = get_session()
                try:
                    j = get_llm_job(s, job.id)
                    if j is not None and j.status == "pending":
                        j.status = "error"
                        j.error = f"worker could not start: {e}"
                        j.finished_at = datetime.utcnow()
                        s.commit()
                finally:
                    s.close()
            except Exception:
                _log.exception("could not mark job %s errored after thread start failure", job.id)
            raise
    return job


def abort_job(job_id: int) -> bool:
    """Abort a pending/running job (user action from the LLM-Jobs tab).

    Marks the DB row and sets the worker's abort flag. The worker checks the
    flag between steps (and cuts its in-flight LLM call short via a 1s
    timeout), then records the job as 'interrupted'. Returns True if the job
    was still active.
    """
    session = get_session()
    try:
        job = get_llm_job(session, job_id)
        if job is None or job.status not in ("pending", "running"):
            return False
        job.aborted = True
        session.commit()
    finally:
        session.close()
    request_job_abort(job_id)
    return True


def _run_job(job_id: int, kind_hint: str = "", patient_hint: int | None = None):
    """Worker entry point: run the job's work function and record the outcome.

    ``kind_hint``/``patient_hint`` are what submit_job() reserved in
    ``_active_kinds``: the finally block must release that exact slot even when
    the DB row vanished before the worker started (job is None → neither half
    can be read from the row). Test runners call this as ``runner(job_id)``, so
    both hints stay optional — the row then supplies them.
    """
    session = get_session()
    kind = kind_hint
    lock_key: tuple[str, int | None] = (kind_hint, patient_hint)
    lang = "de"  # default; overwritten from the config snapshot below
    try:
        job = get_llm_job(session, job_id)
        if job is None:
            return
        kind = job.kind
        # The lock slot is (kind, patient) — recover the patient half from the
        # row so the finally block releases exactly what submit_job reserved.
        lock_key = (kind, job.patient_id)
        cfg = json.loads(job.config_json) if job.config_json else {}
        params = json.loads(job.params_json) if job.params_json else {}
        set_job_config(cfg)
        _current_job_id_var.job_id = job_id
        set_current_job_id(job_id)
        # A SQLite rowid can be reused by a new job after the old row was
        # deleted. The DB row's aborted flag is the source of truth for THIS
        # rowid instance: if it is not aborted, any id lingering in the
        # in-memory set is stale from a deleted prior job → drop it. If it IS
        # aborted (a pending job aborted before its worker started), keep the
        # flag so the worker still sees the abort.
        if not job.aborted:
            clear_job_abort(job_id)
        lang = cfg.get("lang") or "de"

        job.status = "running"
        job.started_at = datetime.utcnow()
        session.commit()

        work_fn = _WORK_FNS.get(kind)
        if work_fn is None:
            raise ValueError(f"Unknown job kind: {kind}")
        level, text = work_fn(session, cfg, lang, params)

        job = get_llm_job(session, job_id)  # re-fetch (progress commits refreshed it)
        if is_job_aborted():
            # User aborted: partial results are kept, but the job is not "done".
            job.status = "interrupted"
            job.result_text = t("job_aborted_note", lang=lang)
        else:
            # "warning" = the work ran but part of it failed (partial
            # processing, a failed normalization chunk, an incomplete audit).
            # That is NOT a green "done" — the user must see at a glance that
            # the result is incomplete. Optional-enrichment kinds (bulk
            # generation) deliberately return "success" with the partial text
            # instead: a failed explanation is not a failed operation.
            if level == "error":
                job.status = "error"
            elif level == "warning":
                job.status = "partial"
            else:
                job.status = "done"
            job.result_text = text
            if level == "error":
                job.error = text
        job.finished_at = datetime.utcnow()
        session.commit()
    except Exception as e:
        try:
            j = get_llm_job(session, job_id)
            if j is not None:
                if is_job_aborted():
                    # The exception is (most likely) the fast-fail timeout of an
                    # aborted LLM call — surface it as interrupted, not error.
                    j.status = "interrupted"
                    j.result_text = t("job_aborted_note", lang=lang)
                else:
                    j.status = "error"
                    j.error = str(e)
                j.finished_at = datetime.utcnow()
                session.commit()
        except Exception:
            # Status write failed (e.g. SQLite lock): the row may stay
            # 'running' until the next startup stale-marking — log it so the
            # failure is at least visible in the server output.
            _log.exception("could not record final status for job %s", job_id)
    finally:
        set_job_config(None)
        _current_job_id_var.job_id = None
        set_current_job_id(None)
        clear_job_abort(job_id)
        session.close()
        with _kind_lock:
            # Unconditional: submit_job() registered the kind BEFORE spawning
            # this worker, so it must be released even when the job row
            # vanished and `kind` was never read from it (kind_hint covers).
            if kind:
                _active_kinds.discard(lock_key)
            _active_job_ids.discard(job_id)


def _update_progress(session, job_id: int, msg: str, pct: float):
    """Persist progress for the status tab. Commits are cheap (single row)."""
    if job_id is None:
        return
    try:
        j = get_llm_job(session, job_id)
        if j is None or j.status not in ("pending", "running"):
            return
        total = int(round(pct * 100))
        if j.progress_total == total and j.progress_message == msg:
            return
        j.progress_current = total
        j.progress_total = total
        j.progress_message = msg
        session.commit()
    except Exception:
        # Progress is best-effort — never let it kill the job.
        try:
            session.rollback()
        except Exception:
            pass


# ── Job work functions ───────────────────────────────────────────────────────
# Each returns (level, text) for the job's result row. level is one of
# "success" | "warning" | "info" | "error". All LLM calls resolve their config
# from the thread-local snapshot set in _run_job — no session state involved.

def _save_patient_summary(session, patient_id: int, text: str):
    """Store a generated summary against the patient's latest report."""
    latest_report = (
        session.query(Report)
        .filter(Report.patient_id == patient_id)
        .order_by(Report.report_date.desc())
        .first()
    )
    create_patient_summary(session, patient_id, latest_report.id if latest_report else None, text)


def _gather_summary_data(session, patient):
    """Collect recent (2y) + historical data points, risk flags and the patient
    profile for the summary prompt. Same logic as app._generate_summary_for_patient."""
    cutoff = datetime.now() - timedelta(days=2 * 365)
    measured = measurement_date()
    recent_dps = (
        session.query(DataPoint, measured.label("report_date"))
        .join(Report)
        .filter(
            Report.patient_id == patient.id,
            DataPoint.value.isnot(None),
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
            measured >= cutoff,
        )
        .order_by(measured)
        .all()
    )
    recent_data = [
        (rd, dp.canonical_name, dp.value, dp.unit, dp.ref_low, dp.ref_high, dp.is_abnormal)
        for dp, rd in recent_dps
    ]

    from ui.helpers import _collect_historical_data
    historical_data = _collect_historical_data(session, patient.id, cutoff)

    rf_rows = (
        session.query(RiskFlag.category, RiskFlag.description,
                      RiskFlag.severity, RiskFlag.explanation)
        .join(Report)
        .filter(Report.patient_id == patient.id)
        .all()
    )
    _urgency_by_severity = {3: "critical", 2: "long_term"}
    risk_data = [
        (rf.category, rf.description, _urgency_by_severity.get(rf.severity), rf.explanation)
        for rf in rf_rows
    ]
    profile = patient_profile_dict(patient)
    # Enabled report artifacts within the summary's recent window (same 2-year
    # cutoff as the recent data points). Disabled artifacts are excluded.
    artifacts = collect_report_artifacts(session, patient.id, start_date=cutoff)
    return recent_data, historical_data, risk_data, profile, artifacts


def _auto_summary(session, patient_id: int, lang: str, errors: list[str]):
    """Regenerate ``patient_id``'s health summary after new extraction data.

    Failures are appended to ``errors`` instead of raising — the extraction
    itself already succeeded and is committed.
    """
    p = session.query(Patient).filter(Patient.id == patient_id).first()
    if not p:
        return
    try:
        llm = _build_client()
        recent, historical, risks, profile, artifacts = _gather_summary_data(session, p)
        text = generate_patient_summary(
            llm, p.name, recent, historical, risks, lang, profile=profile,
            artifacts=artifacts,
        )
        if text:
            _save_patient_summary(session, p.id, text)
    except Exception as e:
        errors.append(f"{t('warning_summary_failed', lang=lang)}: {e}")


def _job_process_pdfs(session, cfg, lang, params):
    def progress(msg, pct):
        _update_progress(session, getattr(_current_job_id_var, "job_id", None), msg, pct)

    # The patient selected at submit time. Every upload is bound to a patient in
    # pending_uploads, so a process_pdfs job always has one; patient_id=None only
    # happens for legacy rows / the all-patient admin path, which keeps the old
    # folder scan + name-derived attribution.
    patient_id = params.get("patient_id")

    notes: list[str] = []
    staged = bool(cfg.get("staged_review", False))
    processed, errors = process_new_pdfs(
        session, progress_callback=progress,
        dpi=cfg.get("dpi"), batch_size=cfg.get("batch_size"),
        patient_id=patient_id, notes_out=notes, staged=staged,
    )
    if is_job_aborted():
        # Partial results are already committed per PDF; skip the follow-up
        # LLM steps (risk refresh, summary) — _run_job marks it interrupted.
        return "info", t("job_aborted_note", lang=lang)
    n_risks = 0
    if processed and not staged:
        try:
            # Scoped to the patient whose uploads were just processed: refreshing
            # globally here would delete and rebuild every other patient's flags.
            # Staged values are not measurements yet, so they must not trigger
            # risk analysis until the user activates them.
            n_risks = refresh_risk_flags(session, _build_client(), lang=lang,
                                         patient_id=patient_id)
        except Exception as e:
            errors.append(f"{t('error_risk_flags', lang=lang)}: {e}")

    # Auto-generate the health summary for the patient selected at submit time.
    # As with risks, summaries wait until staged values have been reviewed.
    if processed and patient_id is not None and not staged:
        _auto_summary(session, patient_id, lang, errors)

    if processed and staged and not errors:
        return "success", t("msg_staged_processed", lang=lang,
                            file_list=", ".join(processed), n=len(processed))
    if processed and not errors:
        text = t("msg_processed", lang=lang, file_list=", ".join(processed), n=n_risks)
        for note in notes:
            text += f"\nℹ️ {note}"
        return "success", text
    if processed:
        text = t("msg_partial_processing", lang=lang, count=len(processed), errors=len(errors))
        # The individual failures belong in the job detail, not just the count —
        # same as the reprocess job's partial text.
        for err in errors:
            text += f"\n⚠️ {err}"
        for note in notes:
            text += f"\nℹ️ {note}"
        # "warning" → job status "partial": some PDFs (or a normalization
        # chunk) failed — the run is incomplete, not a clean success.
        return "warning", text
    if errors:
        return "error", "\n".join(errors)
    return "info", t("msg_all_processed", lang=lang)


# ── Reprocess (re-extract existing reports with the current LLM/registry) ────

def _reprocess_dp_info(row):
    """Return the stable source fields used to match a measurement row.

    Modern rows carry ``entry_uid`` (report id + page + entry position). The
    report id is deliberately ignored here because reprocessing can insert a
    new Report row. Legacy rows fall back to the verbatim name and series; a
    caller must not guess when several rows have that same fallback identity.
    """
    from database import _parse_entry_uid

    get = row.get if isinstance(row, dict) else lambda name: getattr(row, name, None)
    page_idx = get("page_idx")
    position = get("position")
    if page_idx is None or position is None:
        parsed_page, parsed_position = _parse_entry_uid(get("entry_uid"))
        if page_idx is None:
            page_idx = parsed_page
        if position is None:
            position = parsed_position
    result_date = get("result_date")
    if hasattr(result_date, "isoformat"):
        result_date = result_date.isoformat()
    elif result_date is not None and not isinstance(result_date, str):
        result_date = str(result_date)
    return {
        "page_idx": page_idx,
        "position": position,
        "column_index": get("column_index"),
        "source": (get("original_name") or "", result_date,
                   get("column_label") or "", get("column_index")),
    }


def _reprocess_dp_match_key(row):
    """A location-aware key, or a fallback source key for legacy rows."""
    info = _reprocess_dp_info(row)
    if info["page_idx"] is not None and info["position"] is not None:
        return ("entry", info["page_idx"], info["position"], *info["source"])
    return ("source", info["source"])


def _match_reprocess_dp(old_row, new_rows, used=None):
    """Match one old row to exactly one replacement, never to a duplicate set.

    A legacy fallback is used only when it identifies one replacement row.
    ``legacy_ambiguous`` is set by the snapshot when several old rows shared
    that fallback; those rows are reported as unmatched instead of risking a
    correction or disable toggle being applied to the wrong measurement.
    """
    if isinstance(old_row, dict) and old_row.get("legacy_ambiguous"):
        return None
    old_info = _reprocess_dp_info(old_row)
    has_location = (old_info["page_idx"] is not None
                    and old_info["position"] is not None)
    candidates = []
    for new in new_rows:
        if used is not None and new.id in used:
            continue
        if has_location:
            matches = _reprocess_dp_match_key(new) == _reprocess_dp_match_key(old_row)
        else:
            matches = _reprocess_dp_info(new)["source"] == old_info["source"]
        if matches:
            candidates.append(new)
    return candidates[0] if len(candidates) == 1 else None


def _reprocess_row_get(row, name, default=None):
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _reprocess_norm_text(value) -> str:
    return str(value or "").strip().lower()


def _reprocess_identity_date(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _reprocess_base_key(row):
    """Marker + printed series metadata, deliberately excluding position.

    The verbatim source name is the primary identity because registry renames
    may legitimately change only the resolved canonical name. Canonical name
    is a fallback for legacy rows that did not retain the source spelling.
    Date/label identify a printed series; the declared index is resolved in a
    second pass so an old row without that new field can still match one
    unambiguous replacement.
    """
    original = _reprocess_norm_text(_reprocess_row_get(row, "original_name"))
    canonical = _reprocess_norm_text(_reprocess_row_get(row, "canonical_name"))
    marker = ("original", original) if original else ("canonical", canonical)
    return (
        marker,
        _reprocess_identity_date(_reprocess_row_get(row, "result_date")),
        _reprocess_norm_text(_reprocess_row_get(row, "column_label")),
    )


def _reprocess_column_index(row):
    value = _reprocess_row_get(row, "column_index")
    if value is None:
        return None
    if isinstance(value, bool):
        return ("invalid", repr(value))
    try:
        return int(value)
    except (TypeError, ValueError):
        return ("invalid", repr(value))


def _reprocess_location(row):
    info = _reprocess_dp_info(row)
    if info["page_idx"] is None or info["position"] is None:
        return None
    return info["page_idx"], info["position"]


def _match_reprocess_rows(old_rows: list, new_rows: list) -> tuple[list, list]:
    """Return one-to-one ``(old, new)`` matches and unmatched old rows.

    This is the single identity policy used for corrections, disabled state,
    review verdicts, diffs and finding relinking. Marker/series agreement is
    required first. A unique pair may move pages or positions. Multi-row
    legacy duplicates without a declared column index always fail closed:
    page/position coordinates can be reassigned when extraction rows shift.
    Declared duplicate column assignments and all shifted/ambiguous groups
    also fail closed.
    """
    old_groups = {}
    new_groups = {}
    for row in old_rows:
        old_groups.setdefault(_reprocess_base_key(row), []).append(row)
    for row in new_rows:
        new_groups.setdefault(_reprocess_base_key(row), []).append(row)

    matches = []
    matched_old = set()
    used_new = set()

    def pair(old, new):
        if id(old) in matched_old or id(new) in used_new:
            return
        matches.append((old, new))
        matched_old.add(id(old))
        used_new.add(id(new))

    for key, old_group in old_groups.items():
        new_group = new_groups.get(key, [])
        old_group = [
            row for row in old_group
            if not (isinstance(row, dict) and row.get("legacy_ambiguous"))
        ]
        if not old_group or not new_group:
            continue
        old_indices = [_reprocess_column_index(row) for row in old_group]
        new_indices = [_reprocess_column_index(row) for row in new_group]
        if any(isinstance(index, tuple) for index in old_indices + new_indices):
            continue

        # A single marker/series identity on each side is sufficient even when
        # extraction coordinates moved. If both sides declare an index, they
        # must agree; a missing legacy index is tolerated only in this unique
        # pair, never to choose between siblings.
        if len(old_group) == 1 and len(new_group) == 1:
            old_index, new_index = old_indices[0], new_indices[0]
            if old_index is not None and new_index is not None \
                    and old_index != new_index:
                continue
            pair(old_group[0], new_group[0])
            continue

        if any(index is not None for index in old_indices + new_indices):
            # With multiple rows, every row must have a declared index. Match
            # only unique index agreements; duplicate declared assignments
            # remain unmatched instead of being repaired by list position.
            if len(old_group) != len(new_group) \
                    or any(index is None for index in old_indices + new_indices):
                continue
            old_by_index = {}
            new_by_index = {}
            for row, index in zip(old_group, old_indices):
                old_by_index.setdefault(index, []).append(row)
            for row, index in zip(new_group, new_indices):
                new_by_index.setdefault(index, []).append(row)
            for index in set(old_by_index) & set(new_by_index):
                old_candidates = old_by_index[index]
                new_candidates = new_by_index[index]
                if len(old_candidates) == len(new_candidates) == 1:
                    pair(old_candidates[0], new_candidates[0])
            continue

        # Legacy duplicate rows have no declared series index.  Page/position
        # coordinates are extraction output, not stable row identity: an
        # insertion, deletion, or reorder can give the same coordinates to a
        # different reading.  Even an identical location set therefore cannot
        # prove which duplicate owns a correction or verdict.  Fail closed for
        # every remaining multi-row legacy group; only a unique pair (above)
        # or unique declared-index agreement is safe to restore.
        continue

    lost = [row for row in old_rows if id(row) not in matched_old]
    return matches, lost


def _reprocess_manual_records(value, corrected: bool):
    """Normalise new list snapshots and the old dict snapshot shape."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    records = []
    if not isinstance(value, dict):
        return records
    for key, payload in value.items():
        if not isinstance(key, tuple):
            continue
        if corrected and len(key) == 4:
            fhash, original_name, result_date, column_label = key
            row = {"original_name": original_name, "result_date": result_date,
                   "column_label": column_label or None}
            records.append({"file_hash": fhash, "dp": row, "fix": payload})
        elif not corrected and len(key) == 3:
            fhash, original_name, unit = key
            row = {"original_name": original_name, "unit": unit or None}
            records.append({"file_hash": fhash, "dp": row})
    return records


def _match_manual_reprocess_records(group, new_dps, before=None):
    """Match manual records against the complete old report row set.

    A disabled row or correction is only one subset of a report's measurements.
    Matching that subset on its own makes a duplicate group look ambiguous or
    uniquely matchable depending on which other manual records happen to be
    present.  Match the full snapshot first, then retain only the requested
    records.  The returned pairs contain the original manual record so callers
    never have to reconstruct identity from a name/unit dictionary.
    """
    old_rows = [record.get("dp", record) for record in group]
    context_rows = old_rows
    if before is not None:
        info = before.get("reports", {}).get(group[0].get("file_hash"), {})
        context_rows = info.get("dp_rows") or old_rows

    record_by_context = {}
    unmatched = []
    if context_rows is old_rows:
        record_by_context = {
            id(old): record for old, record in zip(old_rows, group)
        }
    else:
        for record in group:
            old = record.get("dp", record)
            context = next((
                row for row in context_rows
                if row is old or (
                    isinstance(old, dict) and old.get("id") is not None
                    and row.get("id") == old.get("id")
                )
            ), None)
            if context is None:
                # Without a safe link to the full snapshot there is no basis
                # for restoring this record; report it as lost instead.
                unmatched.append(record)
            else:
                record_by_context[id(context)] = record

    matches, _unmatched_context = _match_reprocess_rows(context_rows, new_dps)
    matched_records = []
    matched_context = set()
    for old, new in matches:
        record = record_by_context.get(id(old))
        if record is not None:
            matched_records.append((record, new))
            matched_context.add(id(old))
    for context_id, record in record_by_context.items():
        if context_id not in matched_context:
            unmatched.append(record)
    return matched_records, unmatched


def _finding_snapshot(finding) -> dict:
    """Complete restore payload for one data-quality finding."""
    return {
        "id": finding.id, "category": finding.category,
        "target_type": finding.target_type, "biomarker": finding.biomarker,
        "report_id": finding.report_id,
        "data_point_ids": finding.data_point_ids,
        "source_page": finding.source_page,
        "extraction_entry_id": finding.extraction_entry_id,
        "description": finding.description, "action": finding.action,
        "params_json": finding.params_json, "source": finding.source,
        "status": finding.status, "created_at": finding.created_at,
    }


def _finding_target_ids(finding) -> set[int]:
    """Return numeric data-point ids named by a finding, if well formed."""
    raw = (finding.get("data_point_ids") if isinstance(finding, dict)
           else finding.data_point_ids)
    try:
        ids = json.loads(raw) if raw else []
    except (json.JSONDecodeError, TypeError):
        return set()
    if not isinstance(ids, list):
        return set()
    result = set()
    for value in ids:
        try:
            result.add(int(value))
        except (TypeError, ValueError):
            continue
    return result


def _snapshot_reprocess(session, patient_id: int | None) -> dict:
    """Snapshot the data a reprocess is about to replace.

    Returns ``{"reports": {file_hash: {...}}, "disabled": [row records]}``.
    Everything is keyed by ``Report.file_hash``, NOT the filename: the hash is
    unique per report (DB constraint) and survives the re-extraction unchanged,
    while a filename is not unique — two patients (or one patient twice) can
    hold a report named ``Befund.pdf``. Keying by filename let a reprocess of
    one patient delete, re-extract and re-attribute another patient's report.
    The report snapshot feeds the before/after diff AND is the restore payload
    used by ``_restore_reports`` when a re-extraction fails — a failed
    reprocess must never cost the user data they already had, so every field a
    report row carries is captured here (not just the diff-relevant ones).
    The disabled list preserves one manual value-disabling record per source
    row, including its entry location; name/unit alone is not a stable identity
    when duplicate readings or series exist. Review entries are captured
    separately because staged pending/rejected rows may have no DataPoint from
    which to reproject.
    """
    q = session.query(Report).filter(Report.file_hash.isnot(None))
    if patient_id is not None:
        q = q.filter(Report.patient_id == patient_id)
    reports = {}
    for r in q.all():
        dps = (
            session.query(DataPoint)
            .filter(DataPoint.report_id == r.id)
            .all()
        )
        # Keep a full row snapshot with source-location metadata. In
        # particular, never use (original_name, unit) as a unique key: a report
        # may contain several series or duplicate readings of the same marker.
        dp_rows = []
        for dp in dps:
            info = _reprocess_dp_info(dp)
            dp_rows.append({
                "id": dp.id,
                "original_name": dp.original_name, "canonical_name": dp.canonical_name,
                "value": dp.value, "unit": dp.unit, "ref_low": dp.ref_low,
                "ref_high": dp.ref_high, "is_abnormal": dp.is_abnormal,
                "reference_raw": dp.reference_raw,
                "reference_unit": dp.reference_unit,
                "reference_status": dp.reference_status,
                "is_disabled": dp.is_disabled, "is_corrected": dp.is_corrected,
                "result_date": dp.result_date, "column_label": dp.column_label,
                "column_index": dp.column_index,
                "needs_review": dp.needs_review, "review_reason": dp.review_reason,
                "entry_uid": dp.entry_uid,
                "page_idx": info["page_idx"], "position": info["position"],
                "confidence": dp.confidence, "value_raw": dp.value_raw,
                "qualitative_value": dp.qualitative_value,
                "value_kind": dp.value_kind,
                "legacy_ambiguous": False,
            })
        # A legacy row is ambiguous when ANY old row has the same fallback
        # source identity, including a row that has a stable entry location.
        # Otherwise a located row and a legacy duplicate could both be matched
        # to the same replacement in independent restore passes.
        source_counts = {}
        location_counts = {}
        for row in dp_rows:
            info = _reprocess_dp_info(row)
            source_counts[info["source"]] = source_counts.get(info["source"], 0) + 1
            if info["page_idx"] is not None and info["position"] is not None:
                location = (info["page_idx"], info["position"])
                location_counts[location] = location_counts.get(location, 0) + 1
        for row in dp_rows:
            info = _reprocess_dp_info(row)
            if info["page_idx"] is None or info["position"] is None:
                row["legacy_ambiguous"] = source_counts[info["source"]] > 1
            else:
                location = (info["page_idx"], info["position"])
                row["legacy_ambiguous"] = location_counts[location] > 1

        reports[r.file_hash] = {
            "id": r.id,
            "filename": r.filename,
            "patient_id": r.patient_id,
            "report_date": r.report_date,
            "panel_type": r.panel_type,
            "file_hash": r.file_hash,
            "raw_text": r.raw_text,
            "result_dates": r.result_dates,
            "dps": [
                (dp.original_name or "", dp.unit or "", dp.canonical_name,
                 dp.value, dp.ref_low, dp.ref_high)
                for dp in dps
            ],
            # Restore payload: full row fidelity, including the abnormality flag
            # and the user's manual disabling.
            "dp_rows": dp_rows,
            # Review decisions are user input, not derived data.  Keep the
            # complete entry (including its old activated-DP id) so a failed
            # re-extraction can restore it verbatim and a successful one can
            # reapply the verdict to the replacement entry.
            "entries": [
                {"id": e.id, "entry_uid": e.entry_uid,
                 "page_idx": e.page_idx, "position": e.position,
                 "column_index": e.column_index, "result_date": e.result_date,
                 "column_label": e.column_label, "original_name": e.original_name,
                 "canonical_name": e.canonical_name, "value_raw": e.value_raw,
                 "value": e.value, "unit": e.unit, "ref_low": e.ref_low,
                 "ref_high": e.ref_high,
                 "qualitative_value": e.qualitative_value,
                 "value_kind": e.value_kind,
                 "reference_raw": e.reference_raw,
                 "reference_unit": e.reference_unit,
                 "reference_status": e.reference_status,
                 "confidence": e.confidence,
                 "review_status": e.review_status, "review_reason": e.review_reason,
                 "reviewed_at": e.reviewed_at,
                 "activated_dp_id": e.activated_data_point_id}
                for e in session.query(ExtractionEntry)
                .filter(ExtractionEntry.report_id == r.id).all()
            ],
            # Check-source findings survive the reprocess delete and currently
            # have their entry link nulled.  Remember their ids so restore can
            # attach them to the restored entry instead of leaving an orphan.
            # Deliberately exclude extraction/verify rows: those are deleted,
            # and their old ids may be reused by a different finding while the
            # new report is being built.
            "entry_findings": [
                {"id": f.id, "entry_id": f.extraction_entry_id}
                for f in session.query(DataQualityFinding)
                .filter(DataQualityFinding.report_id == r.id,
                        DataQualityFinding.data_point_ids.isnot(None),
                        ~DataQualityFinding.source.in_(["extraction", "verify"])).all()
                if {str(dp["id"]) for dp in dp_rows if dp.get("id") is not None}
                & {str(i) for i in _finding_target_ids(f)}
            ],
            # On-demand check findings commonly have report_id=NULL.  They
            # are not deleted by the report-scoped cleanup below, so capture
            # them explicitly: otherwise their bare ids can be reused by a
            # replacement DataPoint and accepting the old finding edits it.
            "orphan_findings": [
                _finding_snapshot(f)
                for f in session.query(DataQualityFinding)
                .filter(DataQualityFinding.patient_id == r.patient_id,
                        DataQualityFinding.report_id.is_(None),
                        DataQualityFinding.data_point_ids.isnot(None)).all()
                if {str(dp["id"]) for dp in dp_rows if dp.get("id") is not None}
                & {str(i) for i in _finding_target_ids(f)}
            ],
            # Extraction and verify findings are deleted with the old report.
            # Keep their complete rows as restore evidence for a failed
            # re-extraction; unlike check findings, they do not survive the
            # delete and therefore need fresh rows on restore.
            "restore_findings": [
                {"id": f.id, "category": f.category,
                 "target_type": f.target_type, "biomarker": f.biomarker,
                 "data_point_ids": f.data_point_ids, "source_page": f.source_page,
                 "extraction_entry_id": f.extraction_entry_id,
                 "description": f.description, "action": f.action,
                 "params_json": f.params_json, "source": f.source,
                 "status": f.status, "created_at": f.created_at}
                for f in session.query(DataQualityFinding)
                .filter(DataQualityFinding.report_id == r.id,
                        DataQualityFinding.source.in_(["extraction", "verify"])).all()
            ],
            "artifacts": [
                {"category": art.category, "text": art.text,
                 "source_excerpt": art.source_excerpt, "source_page": art.source_page,
                 "is_disabled": art.is_disabled,
                 "needs_review": art.needs_review}
                for art in session.query(ReportArtifact)
                .filter(ReportArtifact.report_id == r.id).all()
            ],
            # Risk flags are derived data, but recomputing them needs a working
            # LLM — so a failed reprocess restores them verbatim instead. Keep
            # the old DataPoint id and use the exact old-id -> new-id map during
            # restore; name/unit keys are not unique for multi-series rows.
            "risk_flags": [
                {"category": rf.category, "severity": rf.severity,
                 "rank": rf.rank, "description": rf.description,
                 "explanation": rf.explanation,
                 "dp_id": rf.data_point_id,
                 # Retained only so snapshots made by older versions can still
                 # be restored conservatively (unique keys only).
                 "dp_key": (rf.data_point and
                            (rf.data_point.original_name or "",
                             rf.data_point.unit or ""))}
                for rf in session.query(RiskFlag)
                .filter(RiskFlag.report_id == r.id).all()
            ],
            "summaries": [
                {"summary_text": ps.summary_text, "created_at": ps.created_at}
                for ps in session.query(PatientSummary)
                .filter(PatientSummary.report_id == r.id).all()
            ],
        }
    # One record per disabled source row. The row carries its entry location
    # and an ambiguity marker, so duplicate legacy rows cannot overwrite one
    # another in a dictionary keyed by name/unit.
    disabled = [
        {"file_hash": fhash, "dp": dp}
        for fhash, info in reports.items() for dp in info["dp_rows"]
        if dp.get("is_disabled")
    ]
    # Disabled artifacts, matched back after re-extraction by
    # (file_hash, category, text) — the stable identity of a written-text finding.
    aq = session.query(ReportArtifact, Report.file_hash).join(
        Report, ReportArtifact.report_id == Report.id,
    ).filter(ReportArtifact.is_disabled == True)  # noqa: E712
    if patient_id is not None:
        aq = aq.filter(Report.patient_id == patient_id)
    disabled_artifacts = {
        (fhash, art.category or "", art.text or ""): True
        for art, fhash in aq.all()
    }
    # Hand-corrected measurements are snapshot records too. Unit and canonical
    # name are intentionally not part of matching: both may be the value the
    # user corrected, while entry location (or a unique legacy source key)
    # identifies the row that must receive the correction.
    corrected = [
        {"file_hash": fhash, "dp": dp,
         "fix": {"value": dp["value"], "unit": dp["unit"],
                 "ref_low": dp["ref_low"], "ref_high": dp["ref_high"],
                 "qualitative_value": dp.get("qualitative_value"),
                 "value_kind": dp.get("value_kind"),
                 "value_raw": dp.get("value_raw"),
                 "reference_raw": dp.get("reference_raw"),
                 "reference_unit": dp.get("reference_unit"),
                 "reference_status": dp.get("reference_status")}}
        for fhash, info in reports.items() for dp in info["dp_rows"]
        if dp.get("is_corrected")
    ]
    return {"reports": reports, "disabled": disabled,
            "disabled_artifacts": disabled_artifacts, "corrected": corrected}


def _rebase_reprocess_entry_uid(uid, old_report_id: int, new_report_id: int,
                                dp_id_map: dict[int, int]):
    """Move an entry identity to a freshly inserted report row.

    ``entry_uid`` deliberately contains the report id, so it cannot be reused
    unchanged after the delete/re-insert cycle.  The suffix is stable for
    page/position entries.  For legacy synthetic ``:dp:<id>`` identities the
    embedded data-point id is remapped as well; otherwise a rejected backfilled
    entry could no longer recover its disabled measurement.
    """
    if not uid:
        return uid
    prefix = f"{old_report_id}:"
    if not uid.startswith(prefix):
        return uid
    suffix = uid[len(prefix):]
    if suffix.startswith("dp:"):
        try:
            old_dp_id = int(suffix[3:])
        except ValueError:
            return uid
        new_dp_id = dp_id_map.get(old_dp_id)
        if new_dp_id is not None:
            suffix = f"dp:{new_dp_id}"
    return f"{new_report_id}:{suffix}"


def _remap_reprocess_dp_ids(raw, id_map: dict[int, int]):
    """Relink a finding's JSON DP ids after report restore/reprocess."""
    try:
        ids = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    if not isinstance(ids, list):
        return raw
    remapped = []
    for dp_id in ids:
        try:
            key = int(dp_id)
        except (TypeError, ValueError):
            key = dp_id
        remapped.append(id_map.get(key, dp_id))
    return json.dumps(remapped)


def _restore_reports(session, before: dict, hashes: list[str]) -> int:
    """Re-insert the reports a failed re-extraction had deleted.

    ``_job_reprocess_pdfs`` must delete the old rows before extracting (the
    ``file_hash`` unique constraint rejects a second row for the same PDF), so
    a PDF whose extraction throws leaves a report that simply no longer exists.
    Restoring the snapshot makes that failure non-destructive: the user gets
    their previous data back and the job reports what could not be re-read.

    Review entries are restored from the same snapshot, rather than merely
    re-projected from DataPoints: staged pending/rejected entries have no active
    DataPoint and therefore would not be recreated by a backfill.  Surviving
    check findings are re-linked to the restored entries as well.

    Returns the number of reports restored.
    """
    if not hashes:
        return 0
    restored = 0
    for h in hashes:
        info = before["reports"].get(h)
        if not info:
            continue
        r = Report(
            patient_id=info["patient_id"], filename=info["filename"],
            file_hash=info["file_hash"], report_date=info["report_date"],
            panel_type=info["panel_type"], raw_text=info["raw_text"],
            result_dates=info.get("result_dates"),
        )
        session.add(r)
        session.flush()
        dp_id_by_key: dict[tuple[str, str | None], list[int]] = {}
        dp_id_by_old_id: dict[int, int] = {}
        restored_dp_pairs = []
        for dp in info["dp_rows"]:
            new_dp = DataPoint(
                report_id=r.id, canonical_name=dp["canonical_name"],
                original_name=dp["original_name"], value=dp["value"],
                qualitative_value=dp.get("qualitative_value"),
                value_kind=dp.get("value_kind"),
                unit=dp["unit"], ref_low=dp["ref_low"], ref_high=dp["ref_high"],
                reference_raw=dp.get("reference_raw"),
                reference_unit=dp.get("reference_unit"),
                reference_status=dp.get("reference_status"),
                is_abnormal=dp["is_abnormal"], is_disabled=dp["is_disabled"],
                is_corrected=dp.get("is_corrected", False),
                result_date=dp.get("result_date"), column_label=dp.get("column_label"),
                column_index=dp.get("column_index"),
                needs_review=dp.get("needs_review", False),
                review_reason=dp.get("review_reason"), entry_uid=dp.get("entry_uid"),
                confidence=dp.get("confidence"), value_raw=dp.get("value_raw"),
            )
            session.add(new_dp)
            session.flush()
            dp_id_by_key.setdefault(
                (dp["original_name"] or "", dp["unit"] or ""), []).append(new_dp.id)
            if dp.get("id") is not None:
                dp_id_by_old_id[dp["id"]] = new_dp.id
                restored_dp_pairs.append((dp, new_dp))
        # Rebase DataPoint identities too, so (report_id, entry_uid) remains the
        # backfill's idempotency key after the report row gets a new id.
        for old_dp, new_dp in restored_dp_pairs:
            new_dp.entry_uid = _rebase_reprocess_entry_uid(
                old_dp.get("entry_uid"), info["id"], r.id, dp_id_by_old_id)
        entry_id_by_old_id: dict[int, int] = {}
        for entry in info.get("entries", []):
            activated_dp_id = dp_id_by_old_id.get(entry.get("activated_dp_id"))
            entry_uid = _rebase_reprocess_entry_uid(
                entry.get("entry_uid"), info["id"], r.id, dp_id_by_old_id)
            if not entry_uid:
                entry_uid = f"{r.id}:dp:{activated_dp_id or entry['id']}"
            new_entry = ExtractionEntry(
                patient_id=r.patient_id, report_id=r.id, entry_uid=entry_uid,
                page_idx=entry.get("page_idx"), position=entry.get("position"),
                column_index=entry.get("column_index"),
                result_date=entry.get("result_date"),
                column_label=entry.get("column_label"),
                original_name=entry.get("original_name"),
                canonical_name=entry.get("canonical_name"),
                value_raw=entry.get("value_raw"), value=entry.get("value"),
                qualitative_value=entry.get("qualitative_value"),
                value_kind=entry.get("value_kind"),
                unit=entry.get("unit"), ref_low=entry.get("ref_low"),
                ref_high=entry.get("ref_high"),
                reference_raw=entry.get("reference_raw"),
                reference_unit=entry.get("reference_unit"),
                reference_status=entry.get("reference_status"),
                confidence=entry.get("confidence"),
                review_status=entry.get("review_status", "pending"),
                review_reason=entry.get("review_reason"),
                reviewed_at=entry.get("reviewed_at"),
                activated_data_point_id=activated_dp_id,
            )
            session.add(new_entry)
            session.flush()
            entry_id_by_old_id[entry["id"]] = new_entry.id
            if activated_dp_id is not None:
                restored_dp = session.get(DataPoint, activated_dp_id)
                if restored_dp is not None:
                    restored_dp.entry_uid = new_entry.entry_uid
        for finding in info.get("entry_findings", []):
            stored = session.get(DataQualityFinding, finding["id"])
            if stored is None:
                continue
            new_entry_id = entry_id_by_old_id.get(finding["entry_id"])
            old_entry_id = finding.get("entry_id")
            if old_entry_id is not None and new_entry_id is None:
                session.delete(stored)
                continue
            old_ids = _finding_target_ids(stored)
            if old_ids and not old_ids.issubset(dp_id_by_old_id):
                session.delete(stored)
                continue
            stored.extraction_entry_id = new_entry_id
            stored.report_id = r.id
            stored.patient_id = r.patient_id
            if stored.data_point_ids:
                stored.data_point_ids = _remap_reprocess_dp_ids(
                    stored.data_point_ids, dp_id_by_old_id)
        # Extraction/verify findings were deleted with the old report, so the
        # loop above cannot re-link them. Recreate their complete evidence rows
        # for this failed report only; a successful re-extraction keeps its own
        # fresh findings and must not resurrect stale ones.
        for finding in info.get("restore_findings", []):
            old_entry_id = finding.get("extraction_entry_id")
            new_entry_id = entry_id_by_old_id.get(old_entry_id)
            if old_entry_id is not None and new_entry_id is None:
                continue
            dp_ids = finding.get("data_point_ids")
            if dp_ids:
                dp_ids = _remap_reprocess_dp_ids(dp_ids, dp_id_by_old_id)
            session.add(DataQualityFinding(
                patient_id=r.patient_id,
                report_id=r.id,
                category=finding["category"],
                target_type=finding.get("target_type"),
                biomarker=finding.get("biomarker"),
                data_point_ids=dp_ids,
                source_page=finding.get("source_page"),
                extraction_entry_id=new_entry_id,
                description=finding["description"],
                action=finding.get("action"),
                params_json=finding.get("params_json"),
                source=finding["source"],
                status=finding.get("status", "pending"),
                created_at=finding.get("created_at"),
            ))
        # Report-NULL/check findings were removed before the old rows were
        # deleted.  Restore them only when the complete target set is known;
        # a partial remap could otherwise make one finding edit unrelated rows.
        for finding in info.get("orphan_findings", []):
            old_ids = _finding_target_ids(finding)
            if not old_ids or not old_ids.issubset(dp_id_by_old_id):
                continue
            old_entry_id = finding.get("extraction_entry_id")
            new_entry_id = entry_id_by_old_id.get(old_entry_id)
            if old_entry_id is not None and new_entry_id is None:
                continue
            if session.get(DataQualityFinding, finding["id"]) is not None:
                continue
            session.add(DataQualityFinding(
                patient_id=r.patient_id, report_id=None,
                category=finding["category"],
                target_type=finding.get("target_type"),
                biomarker=finding.get("biomarker"),
                data_point_ids=_remap_reprocess_dp_ids(
                    finding.get("data_point_ids"), dp_id_by_old_id),
                source_page=finding.get("source_page"),
                extraction_entry_id=new_entry_id,
                description=finding["description"],
                action=finding.get("action"),
                params_json=finding.get("params_json"),
                source=finding["source"],
                status=finding.get("status", "pending"),
                created_at=finding.get("created_at"),
            ))
        session.flush()
        for art in info["artifacts"]:
            session.add(ReportArtifact(
                report_id=r.id, category=art["category"], text=art["text"],
                source_excerpt=art["source_excerpt"], source_page=art["source_page"],
                is_disabled=art["is_disabled"],
                needs_review=art.get("needs_review", False),
            ))
        for rf in info["risk_flags"]:
            if "dp_id" in rf:
                target_dp_id = dp_id_by_old_id.get(rf.get("dp_id"))
            else:
                # Old snapshots have no old-id field. A name/unit key is safe
                # only when it identifies exactly one restored row.
                key = rf.get("dp_key")
                candidates = dp_id_by_key.get(key, []) if key else []
                target_dp_id = candidates[0] if len(candidates) == 1 else None
            session.add(RiskFlag(
                report_id=r.id,
                data_point_id=target_dp_id,
                category=rf["category"], severity=rf["severity"], rank=rf["rank"],
                description=rf["description"], explanation=rf["explanation"],
            ))
        for ps in info["summaries"]:
            session.add(PatientSummary(
                patient_id=info["patient_id"], report_id=r.id,
                summary_text=ps["summary_text"], created_at=ps["created_at"],
            ))
        restored += 1
    session.commit()
    return restored


def _diff_reprocess(before: dict, session, hashes: list[str]) -> dict:
    """Compare old and new rows using the same identity rules as restoration.

    A name/unit dictionary would collapse duplicate series and hide changes.
    Instead, each old row is matched to at most one new row by its extraction
    location (or a unique legacy source identity), and only matched pairs are
    compared. Ambiguous legacy rows are left alone rather than guessed.
    """
    name_changes = 0
    ref_changes = 0
    value_changes = 0
    patient_moves = 0
    missing = []
    for h in hashes:
        old = before["reports"].get(h)
        if old is None:
            continue
        report = session.query(Report).filter(Report.file_hash == h).first()
        if report is None:
            missing.append(old["filename"])
            continue
        if old["patient_id"] != report.patient_id:
            patient_moves += 1
        new_dps = (
            session.query(DataPoint).filter(DataPoint.report_id == report.id)
            .order_by(DataPoint.id).all()
        )
        old_rows = old.get("dp_rows")
        if old_rows is None:
            # Compatibility with snapshots made before full row capture.
            old_rows = [
                {"original_name": row[0], "unit": row[1] or None,
                 "canonical_name": row[2], "value": row[3],
                 "ref_low": row[4], "ref_high": row[5]}
                for row in old.get("dps", [])
            ]
        matches, _unmatched = _match_reprocess_rows(old_rows, new_dps)
        for old_dp, new_dp in matches:
            if old_dp.get("canonical_name") != new_dp.canonical_name:
                name_changes += 1
            if ((old_dp.get("ref_low"), old_dp.get("ref_high"))
                    != (new_dp.ref_low, new_dp.ref_high)):
                ref_changes += 1
            if old_dp.get("value") != new_dp.value:
                value_changes += 1
    return {
        "name_changes": name_changes,
        "ref_changes": ref_changes,
        "value_changes": value_changes,
        "patient_moves": patient_moves,
        "missing": missing,
    }


def _restore_disabled(session, disabled, hashes=None, lost_out=None, before=None) -> int:
    """Re-apply manual disabling only to unambiguously matched replacements.

    ``lost_out`` optionally receives old row records that could not be matched;
    the job can then warn loudly instead of silently dropping a user exclusion.
    Failed reports were already restored verbatim and are excluded by
    ``hashes``. The integer return remains the number of rows enabled again.
    """
    records = _reprocess_manual_records(disabled, corrected=False)
    if hashes is not None:
        allowed = set(hashes)
        records = [r for r in records if r.get("file_hash") in allowed]
    if not records:
        return 0
    by_hash = {}
    for record in records:
        by_hash.setdefault(record.get("file_hash"), []).append(record)
    restored = 0
    for fhash, group in by_hash.items():
        report = session.query(Report).filter(Report.file_hash == fhash).first()
        if report is None:
            if lost_out is not None:
                lost_out.extend(group)
            continue
        new_dps = (
            session.query(DataPoint).filter(DataPoint.report_id == report.id)
            .order_by(DataPoint.id).all()
        )
        matches, unmatched = _match_manual_reprocess_records(
            group, new_dps, before=before)
        if lost_out is not None:
            lost_out.extend(unmatched)
        for _record, dp in matches:
            if not dp.is_disabled:
                dp.is_disabled = True
                restored += 1
    session.commit()
    return restored


def _reapply_corrections(session, corrected, hashes=None, before=None) -> tuple[int, int]:
    """Re-apply each hand correction to one uniquely matched replacement row.

    Entry location is the primary identity. Legacy rows use name + series only
    when that identity is unique; if duplicate rows make the match ambiguous,
    the correction is counted as lost instead of being copied to every sibling.
    Unit and canonical name are deliberately excluded because they may be the
    fields the user corrected. ``hashes`` excludes reports that were restored
    verbatim after a failed extraction.

    Returns ``(reapplied, unmatched)``. Abnormality is recomputed from the
    restored value and bounds, matching ``database.update_data_point``.
    """
    records = _reprocess_manual_records(corrected, corrected=True)
    if hashes is not None:
        allowed = set(hashes)
        records = [r for r in records if r.get("file_hash") in allowed]
    if not records:
        return 0, 0
    by_hash = {}
    for record in records:
        by_hash.setdefault(record.get("file_hash"), []).append(record)
    reapplied = unmatched = 0
    for fhash, group in by_hash.items():
        report = session.query(Report).filter(Report.file_hash == fhash).first()
        if report is None:
            unmatched += len(group)
            continue
        new_dps = (
            session.query(DataPoint).filter(DataPoint.report_id == report.id)
            .order_by(DataPoint.id).all()
        )
        matches, unmatched_records = _match_manual_reprocess_records(
            group, new_dps, before=before)
        unmatched += len(unmatched_records)
        for record, dp in matches:
            fix = record["fix"] if "fix" in record else record
            if reference_bounds_error(fix.get("ref_low"), fix.get("ref_high")):
                # Never copy reversed stored bounds onto a replacement row.
                # Leave the fresh extraction intact and report the correction
                # as unmatched through the existing loud loss path.
                unmatched += 1
                continue
            dp.value = fix.get("value")
            dp.qualitative_value = fix.get("qualitative_value")
            dp.value_kind = fix.get("value_kind") or (
                "qualitative" if dp.qualitative_value is not None
                else ("numeric" if dp.value is not None else "missing"))
            dp.value_raw = fix.get("value_raw")
            dp.unit = fix.get("unit")
            dp.ref_low = fix.get("ref_low")
            dp.ref_high = fix.get("ref_high")
            dp.reference_raw = fix.get("reference_raw")
            dp.reference_unit = fix.get("reference_unit")
            dp.reference_status = fix.get("reference_status")
            dp.is_corrected = True
            if dp.value is not None and (dp.ref_low is not None or dp.ref_high is not None):
                dp.is_abnormal = (
                    (dp.ref_low is not None and dp.value < dp.ref_low)
                    or (dp.ref_high is not None and dp.value > dp.ref_high)
                )
            else:
                dp.is_abnormal = False
            reapplied += 1
    session.commit()
    return reapplied, unmatched


def _review_entry_key(entry, snapshot: bool = False):
    """Identity used to carry a review verdict to a replacement entry.

    Page/position is the primary key because it distinguishes repeated markers
    and series.  For legacy synthetic entries those fields are unknown; the
    caller then uses a unique marker/series fallback instead of guessing.
    """
    from database import _parse_entry_uid

    if snapshot:
        get = entry.get
    else:
        get = lambda name: getattr(entry, name, None)
    page_idx = get("page_idx")
    position = get("position")
    if page_idx is None or position is None:
        parsed_page, parsed_position = _parse_entry_uid(get("entry_uid"))
        if page_idx is None:
            page_idx = parsed_page
        if position is None:
            position = parsed_position
    result_date = get("result_date")
    return (page_idx, position, get("original_name") or "",
            result_date.isoformat() if result_date else None,
            get("column_label") or "")


def _match_review_entries(old_entries: list[dict], new_entries: list):
    """Use the same report-level identity policy as measurement restoration."""
    return _match_reprocess_rows(old_entries, new_entries)


def _restore_pending_review_entry(session, entry, old: dict) -> None:
    """Keep a previously pending entry pending and its DP quarantined."""
    from database import _entry_data_point

    entry.review_status = "pending"
    entry.review_reason = old.get("review_reason") or "pending_review"
    entry.reviewed_at = old.get("reviewed_at")
    dp = _entry_data_point(session, entry)
    if dp is not None:
        dp.needs_review = True
        dp.review_reason = entry.review_reason
        entry.activated_data_point_id = dp.id
    else:
        entry.activated_data_point_id = None


def _reapply_review_decisions(session, before: dict, hashes: list[str]) -> tuple[int, int]:
    """Carry human review decisions across a successful re-extraction.

    Confirmed/corrected readings are copied to the replacement entry and then
    activated through ``_apply_review_decision`` (the same validation, abnormal-
    flag and finding-resolution path as the Mapping tab).  Rejected entries are
    rejected again so a direct extraction cannot silently reactivate them.
    Pending entries stay pending, with any replacement DataPoint quarantined.

    Returns ``(applied, lost)``.  Legacy rows are not decisions and are left to
    the normal backfill/staging behavior.  A verdict whose source row is absent
    or ambiguous is counted as lost so the job can warn the user loudly.
    """
    from database import _apply_review_decision, _entry_data_point

    applied = lost = 0
    decision_statuses = {"pending", "confirmed", "corrected", "rejected"}
    for h in hashes:
        info = before["reports"].get(h)
        if not info:
            continue
        r = session.query(Report).filter(Report.file_hash == h).first()
        if r is None:
            lost += sum(
                old.get("review_status") in decision_statuses
                for old in info.get("entries", []))
            continue
        new_entries = session.query(ExtractionEntry).filter(
            ExtractionEntry.report_id == r.id).all()
        matches, unmatched = _match_review_entries(
            info.get("entries", []), new_entries)
        lost += sum(old.get("review_status") in decision_statuses for old in unmatched)

        # Map old DP ids to replacement ids for legacy data-point findings.
        old_dp_by_uid = {
            dp.get("entry_uid"): dp["id"] for dp in info.get("dp_rows", [])
            if dp.get("entry_uid") and dp.get("id") is not None
        }
        new_dp_by_uid = {
            dp.entry_uid: dp.id for dp in session.query(DataPoint).filter(
                DataPoint.report_id == r.id).all() if dp.entry_uid
        }
        # Build the measurement map with the same report-level matcher used
        # for corrections and disabled state. On-demand findings need it even
        # when their source row has no review entry.
        new_dps = (
            session.query(DataPoint).filter(DataPoint.report_id == r.id)
            .order_by(DataPoint.id).all()
        )
        old_dp_rows = info.get("dp_rows", [])
        dp_matches, _unmatched_dps = _match_reprocess_rows(old_dp_rows, new_dps)
        dp_id_map = {
            old_dp["id"]: new_dp.id for old_dp, new_dp in dp_matches
            if old_dp.get("id") is not None
        }
        matched_entry_ids = {}
        for old, new in matches:
            matched_entry_ids[old["id"]] = new.id
            status = old.get("review_status", "legacy")
            if status in {"confirmed", "corrected", "rejected"}:
                # Stage the reviewed reading in a savepoint. Validation happens
                # before the review API mutates its activated DataPoint; if it
                # rejects the reading, rolling back leaves the fresh extraction
                # untouched and the verdict is reported as lost.
                measurement_fields = (
                    "value_raw", "value", "unit", "ref_low", "ref_high",
                    "qualitative_value", "value_kind", "reference_raw",
                    "reference_unit", "reference_status", "confidence",
                    "result_date", "column_label",
                )
                fresh_state = {
                    field: getattr(new, field) for field in measurement_fields
                }
                fresh_state.update({
                    "review_status": new.review_status,
                    "review_reason": new.review_reason,
                    "reviewed_at": new.reviewed_at,
                    "activated_data_point_id": new.activated_data_point_id,
                    "column_index": new.column_index,
                })
                savepoint = session.begin_nested()
                try:
                    for field in measurement_fields:
                        setattr(new, field, old.get(field))
                    if old.get("column_index") is not None:
                        new.column_index = old.get("column_index")
                    new.review_status = "pending"
                    new.review_reason = None
                    action = "correct" if status == "corrected" else (
                        "reject" if status == "rejected" else "confirm")
                    result = _apply_review_decision(
                        session, new.id, r.patient_id, action)
                    if result.get("status") not in {"applied", "unchanged"}:
                        savepoint.rollback()
                        for field, value in fresh_state.items():
                            setattr(new, field, value)
                        matched_entry_ids.pop(old["id"], None)
                        lost += 1
                        continue
                    savepoint.commit()
                except Exception:
                    savepoint.rollback()
                    for field, value in fresh_state.items():
                        setattr(new, field, value)
                    raise
                new.reviewed_at = old.get("reviewed_at")
                applied += 1
            elif status == "pending":
                _restore_pending_review_entry(session, new, old)
                applied += 1

            old_dp_id = old.get("activated_dp_id")
            if old_dp_id is None and old.get("entry_uid"):
                # A rejected backfilled entry cleared its activated link; its
                # synthetic uid still names the disabled old DataPoint.
                suffix = old["entry_uid"].rsplit(":dp:", 1)
                if len(suffix) == 2 and suffix[1].isdigit():
                    old_dp_id = int(suffix[1])
            if old_dp_id is not None:
                new_dp = _entry_data_point(session, new)
                if new_dp is not None:
                    dp_id_map[old_dp_id] = new_dp.id
            elif old.get("entry_uid") in old_dp_by_uid \
                    and new.entry_uid in new_dp_by_uid:
                dp_id_map[old_dp_by_uid[old["entry_uid"]]] = new_dp_by_uid[new.entry_uid]

        # Check-source findings survive the deletion with a NULL entry link.
        # Reattach only when both the entry and every target measurement have
        # an unambiguous replacement.  Never leave a bare old id behind: SQLite
        # may have reused it for a different row in the meantime.
        for finding in info.get("entry_findings", []):
            stored = session.get(DataQualityFinding, finding["id"])
            if stored is None:
                continue
            old_entry_id = finding.get("entry_id")
            new_entry_id = matched_entry_ids.get(old_entry_id)
            if old_entry_id is not None and new_entry_id is None:
                session.delete(stored)
                continue
            old_ids = _finding_target_ids(stored)
            if old_ids and not old_ids.issubset(dp_id_map):
                session.delete(stored)
                continue
            stored.extraction_entry_id = new_entry_id
            stored.report_id = r.id
            stored.patient_id = r.patient_id
            if stored.data_point_ids:
                stored.data_point_ids = _remap_reprocess_dp_ids(
                    stored.data_point_ids, dp_id_map)
    session.commit()
    return applied, lost


def _has_pending_review_entries(session, hashes: list[str]) -> bool:
    """Whether any re-extracted report still has an unreviewed entry."""
    if not hashes:
        return False
    report_ids = [r.id for r in session.query(Report).filter(
        Report.file_hash.in_(hashes)).all()]
    if not report_ids:
        return False
    return session.query(ExtractionEntry).filter(
        ExtractionEntry.report_id.in_(report_ids),
        ExtractionEntry.review_status == "pending").count() > 0


def _restore_disabled_artifacts(session, disabled: dict, hashes=None) -> int:
    """Re-apply manual artifact disabling to re-extracted reports only.

    Matches (file_hash, category, text); a re-extraction that reproduces the
    same finding keeps the user's disabled state. Findings the new extraction
    no longer produces simply disappear (nothing to restore). This deliberately
    does not restore ``needs_review``: that is pipeline state, not a manual
    choice, so a direct-mode re-extraction must not inherit an old staged
    quarantine. Failed-report restores preserve it in the snapshot instead and
    are excluded through ``hashes`` just like manual value restoration.
    """
    if not disabled:
        return 0
    if hashes is not None:
        allowed = set(hashes)
        disabled = {key: value for key, value in disabled.items()
                    if key[0] in allowed}
    if not disabled:
        return 0
    restored = 0
    for fhash, category, text in disabled:
        arts = (
            session.query(ReportArtifact)
            .join(Report, ReportArtifact.report_id == Report.id)
            .filter(
                Report.file_hash == fhash,
                ReportArtifact.category == category,
                ReportArtifact.text == text,
            )
            .all()
        )
        for art in arts:
            if not art.is_disabled:
                art.is_disabled = True
                restored += 1
    session.commit()
    return restored


def _job_reprocess_pdfs(session, cfg, lang, params):
    """Re-extract existing reports with the current LLM + registry.

    Flow: snapshot old data (including review entries) → delete the Report
    rows whose PDF is on disk (patient identity is pinned by re-attributing
    each PDF to its previous patient) → run process_new_pdfs(force=True,
    only_files=targets) → restore any report we deleted but did not get back
    → reapply review decisions to replacement entries → restore manually
    disabled values/corrections → refresh risk flags and summaries only when
    no reviewed entry is still pending → diff old vs. new for the result text.

    The delete-then-extract order is forced by the ``file_hash`` unique
    constraint (a second row for the same PDF would be rejected), which makes
    the job destructive by construction — so the snapshot doubles as a restore
    payload and EVERY path that does not produce a replacement row (per-PDF
    extraction error, a crash before the per-PDF loop, an abort, a PDF missing
    from disk) must leave the previous data intact. A failed reprocess may
    waste time, it may never lose data.

    The registry is only READ here — reprocessing consumes improved mappings,
    it never writes them back (that stays an explicit user action).
    """
    from pdf_processor import pdf_page_count, file_hash
    from pathlib import Path as _Path

    patient_id = params.get("patient_id")
    before = _snapshot_reprocess(session, patient_id)
    if not before["reports"]:
        return "info", t("msg_reprocess_nothing", lang=lang)

    # A report whose PDF file is gone can never be re-extracted, so deleting it
    # would be pure loss with no chance of replacement — keep those rows.
    # The same holds when the file on disk is no longer the PDF this report was
    # extracted from (its hash differs): ``reports_input/`` is shared, and a
    # later upload under the same name used to overwrite it. Re-extracting that
    # file would replace this report with ANOTHER document's data — possibly
    # another patient's. ``targets`` are file hashes, the report's identity.
    pdf_dir = _Path(config.REPORTS_DIR)
    missing_files: list[str] = []
    changed_files: list[str] = []
    targets: list[str] = []
    for h, info in before["reports"].items():
        path = pdf_dir / info["filename"]
        try:
            on_disk = file_hash(path) if path.exists() else None
        except OSError:
            on_disk = None
        if on_disk is None:
            missing_files.append(info["filename"])
        elif on_disk != h:
            changed_files.append(info["filename"])
        else:
            targets.append(h)
    # The hash check makes target filenames unique (file_hash is unique), so
    # mapping process_new_pdfs' filename results back to a report is safe.
    target_by_name = {before["reports"][h]["filename"]: h for h in targets}

    # Delete old rows and everything that referenced them. Bulk Query.delete()
    # does NOT apply ORM cascades (and SQLite doesn't enforce FKs), so the
    # children must be removed explicitly — otherwise orphaned data points
    # would survive the reprocess and pollute the diff. Deleted by the
    # snapshotted report ids — never by filename, which other patients share.
    if targets:
        report_ids = [before["reports"][h]["id"] for h in targets]
        if report_ids:
            from database import PatientSummary, RiskFlag, ExtractionEntry
            # Phase 3 review records reference the reports/data points being
            # deleted. Findings linked to those entries keep their row but lose
            # the link — the snapshot restore/reapply pass attaches them to the
            # replacement entries below, and a stale link would point at a
            # deleted row. The link must be nulled BEFORE the entries are
            # deleted (the subquery reads them).
            session.query(DataQualityFinding).filter(
                DataQualityFinding.extraction_entry_id.in_(
                    session.query(ExtractionEntry.id).filter(
                        ExtractionEntry.report_id.in_(report_ids)))).update(
                {DataQualityFinding.extraction_entry_id: None}, synchronize_session=False)
            session.query(ExtractionEntry).filter(
                ExtractionEntry.report_id.in_(report_ids)).delete(synchronize_session=False)
            session.query(RiskFlag).filter(RiskFlag.report_id.in_(report_ids)).delete()
            session.query(DataPoint).filter(DataPoint.report_id.in_(report_ids)).delete()
            session.query(ReportArtifact).filter(ReportArtifact.report_id.in_(report_ids)).delete()
            session.query(PatientSummary).filter(PatientSummary.report_id.in_(report_ids)).delete()
            # Column-confusion findings produced by the OLD extraction of these
            # reports point at data points that are about to disappear. The new
            # extraction re-runs the same guards and recreates them from scratch,
            # so removing the stale ones here keeps the queue honest (and avoids
            # an accepted fix targeting rows that no longer exist). The same
            # applies to second-pass verify findings — they too reference the
            # rows being deleted, and a fresh verify run recreates them.
            session.query(DataQualityFinding).filter(
                DataQualityFinding.report_id.in_(report_ids),
                DataQualityFinding.source.in_(["extraction", "verify"]),
            ).delete(synchronize_session=False)
            # A report-NULL on-demand finding has no report ownership check to
            # protect a reused rowid.  Remove exactly the findings captured in
            # the snapshot before the old measurements disappear.  They are
            # recreated by _restore_reports only for a failed extraction, and
            # only when every target id can be mapped to a restored row.
            orphan_ids = [
                f["id"] for info in before["reports"].values()
                for f in info.get("orphan_findings", [])
            ]
            if orphan_ids:
                session.query(DataQualityFinding).filter(
                    DataQualityFinding.id.in_(orphan_ids)).delete(
                        synchronize_session=False)
            session.query(Report).filter(Report.id.in_(report_ids)).delete()
            session.commit()

    # Estimate pages for the progress bar (best-effort — missing files are
    # simply skipped by process_new_pdfs).
    total_pages = 0
    for fn in target_by_name:
        p = pdf_dir / fn
        if p.exists():
            try:
                total_pages += pdf_page_count(p)
            except Exception:
                pass

    def progress(msg, pct):
        _update_progress(session, getattr(_current_job_id_var, "job_id", None), msg, pct)

    processed: list[str] = []
    errors: list[str] = []
    notes: list[str] = []
    try:
        processed, errors = process_new_pdfs(
            session, progress_callback=progress,
            dpi=cfg.get("dpi"), batch_size=cfg.get("batch_size"),
            force=True, only_files=set(target_by_name), patient_id=patient_id,
            allowed_file_hashes=set(targets),
            notes_out=notes, staged=bool(cfg.get("staged_review", False)),
        )
    except Exception as exc:
        # process_new_pdfs builds the LLM client and the registry BEFORE its
        # per-PDF try/except. A failure there (bad config, client build error)
        # would otherwise propagate with every snapshotted report already
        # deleted — total data loss reported as a mere job error.
        session.rollback()
        errors.append(str(exc))

    # Anything we deleted but did not get back is restored from the snapshot:
    # a per-PDF extraction failure, an abort mid-run, or a crash before the
    # loop must never cost the user reports they already had.
    processed_hashes = [target_by_name[fn] for fn in processed if fn in target_by_name]
    failed = [h for h in targets if h not in processed_hashes]
    restored_reports = _restore_reports(session, before, failed) if failed else 0
    # Re-project the Phase 3 review records for every data point that now
    # exists — restored rows as well as freshly re-extracted ones
    # (process_new_pdfs already backfilled the latter; the backfill is
    # idempotent, so one patient-wide pass covers both).
    from database import backfill_extraction_entries
    backfill_extraction_entries(session, patient_id=patient_id)
    session.commit()

    # Re-attribute any report whose LLM-extracted patient name resolved to a
    # different (or new) patient — the PDF's previous attribution wins, so a
    # different LLM answer for the name can't fork a duplicate patient.
    moved_to: set[int] = set()
    for h in processed_hashes:
        expected = before["reports"][h]["patient_id"]
        r = session.query(Report).filter(Report.file_hash == h).first()
        if r is not None and r.patient_id != expected:
            moved_to.add(r.patient_id)
            r.patient_id = expected
    if processed:
        session.commit()

    # A divergent LLM name answer may have created a stray patient row that
    # is now empty again — remove it (and every row keyed to it, via the same
    # helper as the Patients tab) so the patient list stays clean and a reused
    # rowid inherits nothing.
    from database import delete_patient
    for pid in moved_to:
        p = session.get(Patient, pid)
        if p is not None and not (
            session.query(Report).filter(Report.patient_id == pid).first()
        ):
            delete_patient(session, pid)
    if moved_to:
        session.commit()

    # Re-apply human review decisions to the replacement entries.  This must
    # happen before risk/summary generation: a pending verdict keeps its values
    # out of derived analyses until the user reviews it again.
    review_reapplied = review_lost = 0
    if processed_hashes:
        review_reapplied, review_lost = _reapply_review_decisions(
            session, before, processed_hashes)
    # Check EVERY target, not only successfully re-extracted hashes. A failed
    # target was restored from the snapshot and may still carry a pending review
    # entry; excluding it here would regenerate risks/summaries despite the gate.
    pending_review = _has_pending_review_entries(session, targets)

    # Restore manual state only on rows that were actually re-extracted. A
    # failed report was restored from the snapshot with this state intact;
    # running the pass again could both miscount it and overwrite a concurrent
    # user edit. The location-aware matcher handles duplicate and NULL-unit rows.
    disabled_restored = _restore_disabled(
        session, before["disabled"], hashes=processed_hashes, before=before)
    artifact_restored = _restore_disabled_artifacts(
        session, before.get("disabled_artifacts", {}), hashes=processed_hashes)
    # Re-apply hand corrections AFTER the new extraction and BEFORE the risk
    # refresh, so the rebuilt risk cards judge the corrected numbers rather than
    # the raw re-read. Runs on the abort path too — rows that were re-extracted
    # before the abort exist now and must not sit there un-corrected.
    corrections_reapplied, corrections_lost = _reapply_corrections(
        session, before.get("corrected", {}), hashes=processed_hashes, before=before)
    # Summaries tied to the re-extracted reports were deleted with them (their
    # report_id would dangle). Re-link the snapshotted ones to the new rows so a
    # successful (or aborted) reprocess never loses them — only a failure used
    # to put them back, via _restore_reports.
    for h in processed_hashes:
        r = session.query(Report).filter(Report.file_hash == h).first()
        if r is None:
            continue
        for ps in before["reports"][h]["summaries"]:
            session.add(PatientSummary(
                patient_id=r.patient_id, report_id=r.id,
                summary_text=ps["summary_text"], created_at=ps["created_at"],
            ))
    if processed_hashes:
        session.commit()

    if is_job_aborted():
        # Partial results are kept; the reports we had deleted but not yet
        # re-extracted were put back above, so an abort is non-destructive too.
        note = t("job_aborted_note", lang=lang)
        if restored_reports:
            note += f"\n{t('reprocess_restored', lang=lang, n=restored_reports)}"
        if corrections_reapplied:
            note += f"\n{t('reprocess_corrections_reapplied', lang=lang, n=corrections_reapplied)}"
        if corrections_lost:
            note += f"\n⚠️ {t('reprocess_corrections_lost', lang=lang, n=corrections_lost)}"
        if review_reapplied:
            note += f"\n{t('reprocess_review_reapplied', lang=lang, n=review_reapplied)}"
        if review_lost:
            note += f"\n⚠️ {t('reprocess_review_lost', lang=lang, n=review_lost)}"
        return "info", note

    n_risks = 0
    if processed and not pending_review:
        try:
            # Scoped like _job_process_pdfs: a global refresh would delete and
            # rebuild every other patient's flags (and their LLM explanations).
            n_risks = refresh_risk_flags(session, _build_client(), lang=lang,
                                         patient_id=patient_id)
        except Exception as e:
            errors.append(f"{t('error_risk_flags', lang=lang)}: {e}")
    # The data changed, so regenerate the health summary like _job_process_pdfs
    # does after an upload (the re-linked old one stays as history/fallback).
    # Pending review entries are deliberately not fed into either analysis.
    if processed and not pending_review and patient_id is not None:
        _auto_summary(session, patient_id, lang, errors)

    # Diff over every snapshotted PDF that we touched (processed OR restored),
    # so a restored report is compared against itself (no changes) instead of
    # being listed as "missing". Reports skipped for a missing PDF file are
    # reported separately below.
    diff = _diff_reprocess(before, session, targets)

    if not processed:
        # Nothing could be re-extracted. The snapshot restore above means the
        # DB is exactly as it was — say so explicitly, because this is the
        # case that previously looked like "the LLM is unreachable" while the
        # real damage (all reports deleted) had already happened.
        # Raise rather than return ("error", …): the exception lands in
        # LlmJob.error, which the LLM-Jobs tab shows in red — same status
        # ("error"), but the message is guaranteed to be the error text.
        parts = [t("reprocess_failed_all", lang=lang, n=len(before["reports"]))]
        if restored_reports:
            parts.append(t("reprocess_restored", lang=lang, n=restored_reports))
        for fn in missing_files[:5]:
            parts.append(f"⚠️ {t('reprocess_missing_file', lang=lang, filename=fn)}")
        for fn in changed_files[:5]:
            parts.append(f"⚠️ {t('reprocess_file_changed', lang=lang, filename=fn)}")
        for err in errors[:5]:
            parts.append(f"⚠️ {err}")
        raise RuntimeError("\n".join(parts))

    parts = [t("msg_reprocess_done", lang=lang, n=len(processed), risks=n_risks)]
    if restored_reports:
        parts.append(t("reprocess_restored", lang=lang, n=restored_reports))
    if diff["name_changes"]:
        parts.append(t("reprocess_diff_names", lang=lang, n=diff["name_changes"]))
    if diff["ref_changes"]:
        parts.append(t("reprocess_diff_refs", lang=lang, n=diff["ref_changes"]))
    if diff["value_changes"]:
        parts.append(t("reprocess_diff_values", lang=lang, n=diff["value_changes"]))
    if not (diff["name_changes"] or diff["ref_changes"] or diff["value_changes"]):
        parts.append(t("reprocess_diff_none", lang=lang))
    if disabled_restored:
        parts.append(t("reprocess_disabled_restored", lang=lang, n=disabled_restored))
    if artifact_restored:
        parts.append(t("reprocess_artifacts_restored", lang=lang, n=artifact_restored))
    if corrections_reapplied:
        parts.append(t("reprocess_corrections_reapplied", lang=lang, n=corrections_reapplied))
    if corrections_lost:
        # Loud, not a footnote: these are hand-entered medical values that the
        # new extraction could not be matched to, so they are gone.
        parts.append(f"⚠️ {t('reprocess_corrections_lost', lang=lang, n=corrections_lost)}")
    if review_reapplied:
        parts.append(t("reprocess_review_reapplied", lang=lang, n=review_reapplied))
    if review_lost:
        parts.append(f"⚠️ {t('reprocess_review_lost', lang=lang, n=review_lost)}")
    if pending_review:
        parts.append(t("reprocess_review_pending", lang=lang))
    if diff["patient_moves"]:
        parts.append(t("reprocess_patient_pinned", lang=lang, n=diff["patient_moves"]))
    for fn in missing_files[:5]:
        parts.append(f"⚠️ {t('reprocess_missing_file', lang=lang, filename=fn)}")
    for fn in changed_files[:5]:
        parts.append(f"⚠️ {t('reprocess_file_changed', lang=lang, filename=fn)}")
    # The diff only covers the re-extracted targets; skipped reports (missing
    # or replaced PDF file) are already reported above with their own message.
    for fn in diff["missing"][:5]:
        parts.append(f"⚠️ {fn}")
    for err in errors[:5]:
        parts.append(f"⚠️ {err}")
    for note in notes:
        parts.append(f"ℹ️ {note}")

    if (processed and not errors and not diff["missing"] and not restored_reports
            and not missing_files and not changed_files):
        return "success", "\n".join(parts)
    if processed:
        # "warning" → job status "partial": something failed (a PDF, a
        # normalization chunk, a missing file) — not a clean run.
        return "warning", "\n".join(parts)
    return "error", "\n".join(parts)


def _job_refresh_risks(session, cfg, lang, params):
    # Patient-scoped: the button lives in the selected patient's Reports tab, and
    # an unscoped refresh deletes every patient's flags before rebuilding them.
    patient_id = params.get("patient_id")
    n = refresh_risk_flags(session, _build_client(), lang=lang, patient_id=patient_id)
    if patient_id is not None:
        return "success", t("msg_risks_refreshed", lang=lang, n=n)
    return "success", t("msg_risks_refreshed_all", lang=lang, n=n)


def _job_chat_answer(session, cfg, lang, params):
    """Answer one chat question in the background (see ui/tabs/chat.py).

    The question, the conversation id and the data context are passed in
    ``params`` (captured at submit time on the UI thread), so the worker never
    needs Streamlit state. The answer goes into ``result_text`` — the chat tab
    adopts it into a ChatMessage row once the job is finished, which is what
    lets an in-flight answer survive a tab switch or a page refresh.

    Deliberately NOT in DATA_AFFECTING_KINDS: the tab polls this job itself, and
    an app-wide rerun would throw the user off whatever tab they navigated to.
    """
    conversation_id = params.get("conversation_id")
    messages = params.get("messages") or []
    data_context = params.get("data_context") or ""
    if not messages:
        return "error", t("error_chat_no_question", lang=lang)
    _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                     t("chat_thinking", lang=lang), 0.3)
    answer = chat_with_data(_build_client(), data_context, messages, lang=lang)
    answer = (answer or "").strip()
    if not answer:
        return "error", t("error_chat_empty_answer", lang=lang)
    # Touch the conversation so it bubbles to the top of the history list even
    # if the user never looked at the tab while the answer was generating.
    conv = get_chat_conversation(session, conversation_id) if conversation_id else None
    if conv is not None:
        conv.updated_at = datetime.utcnow()
        session.commit()
    return "success", answer


def _job_regen_summary(session, cfg, lang, params):
    patient_id = params.get("patient_id")
    p = session.query(Patient).get(patient_id)
    if p is None:
        return "error", t("error_select_patient", lang=lang)
    # Early progress message: the Overview button shows this while the (single,
    # slow) summary LLM call is in flight — without it the job row stays blank.
    _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                     t("msg_generating_summary", lang=lang), 0.1)
    llm = _build_client()
    recent, historical, risks, profile, artifacts = _gather_summary_data(session, p)
    text = generate_patient_summary(
        llm, p.name, recent, historical, risks, lang, profile=profile,
        artifacts=artifacts,
    )
    if not text:
        return "error", t("error_summary_generation", lang=lang)
    _save_patient_summary(session, p.id, text)
    return "success", t("msg_summary_regenerated", lang=lang)


def _patient_biomarkers(session, patient_id: int):
    """Distinct (canonical_name, unit) pairs for a patient's active data points."""
    rows = (
        session.query(DataPoint.canonical_name, DataPoint.unit)
        .join(Report)
        .filter(
            Report.patient_id == patient_id,
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
        )
        .distinct()
        .order_by(DataPoint.canonical_name)
        .all()
    )
    return [tuple(r) for r in rows]


def _run_bulk(session, patient_id, llm, items, upsert_field, generate_one):
    """Per-item LLM generation loop with per-item error isolation (R3-13).

    Worker-thread version of ui.helpers._run_bulk_generation: progress goes to
    the job row instead of st.progress(), and no session state is touched.
    """
    total = len(items)
    ok = 0
    errors = []
    for idx, item in enumerate(items):
        if is_job_aborted():
            # User aborted: stop before the next LLM call; partial results kept.
            break
        cname, unit = item
        try:
            text = generate_one(llm, item)
            if text:
                upsert_biomarker_info(
                    session, patient_id, cname, unit=unit, **{upsert_field: text}
                )
                ok += 1
        except Exception as e:
            errors.append(f"{cname}: {e}")
        _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                         f"{cname} ({idx + 1}/{total})", (idx + 1) / total)
    return ok, errors


def _bulk_result(ok: int, total: int, errors: list[str], success_key: str, lang: str):
    if not errors:
        return "success", t(success_key, lang=lang)
    # Deliberately "success" (job stays green "done"), not "warning"/partial:
    # bulk explanations are optional enrichment, not required validation — a
    # failed item is visible in the result text, and the operation itself
    # completed. Required-validation kinds (process/reprocess/verify/check)
    # return "warning"/"error" so _run_job can mark the job partial/error.
    level = "success" if ok else "error"
    text = t("msg_bulk_partial", lang=lang, ok=ok, total=total, failed=len(errors))
    for err in errors[:5]:
        text += f"\n⚠️ {err}"
    return level, text


def _job_bulk_descriptions(session, cfg, lang, params):
    patient_id = params.get("patient_id")
    items = _patient_biomarkers(session, patient_id)
    if not items:
        return "info", t("info_no_biomarker_data", lang=lang)
    llm = _build_client()
    # Active registry (honors accepted proposals) for the per-biomarker
    # unit/ref-range context line — the former full canonical list is gone.
    registry = get_registry(session)
    ok, errors = _run_bulk(
        session, patient_id, llm, items, "description",
        generate_one=lambda llm_, item: generate_biomarker_description(
            llm_, item[0], item[1], lang, registry=registry,
        ),
    )
    return _bulk_result(ok, len(items), errors, "msg_all_descriptions_generated", lang)


def _related_context_lines(session, patient_id: int, cname: str) -> list[str]:
    """Latest values of clinically related markers, for the interpretation prompt.

    config.RELATED_BIOMARKERS lists which markers belong to the same panel;
    a single marker interpreted in isolation cannot be judged correctly
    (low MCV with low ferritin vs. normal ferritin are different pictures).
    Returns [] when the marker has no configured relations or the patient has
    no matching measurements.
    """
    related = config.get_related_biomarkers(cname)
    if not related:
        return []
    measured = measurement_date()
    rows = (
        session.query(
            DataPoint.canonical_name,
            DataPoint.value,
            DataPoint.unit,
            DataPoint.ref_low,
            DataPoint.ref_high,
            measured.label("report_date"),
        )
        .join(Report, DataPoint.report_id == Report.id)
        .filter(
            Report.patient_id == patient_id,
            func.lower(DataPoint.canonical_name).in_([r.lower() for r in related]),
            DataPoint.value.isnot(None),
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
        )
        .order_by(measured.desc())
        .all()
    )
    latest: dict[str, tuple] = {}
    for name, value, unit, ref_low, ref_high, rdate in rows:
        key = name.lower()
        if key not in latest:  # order_by desc → first hit is the latest
            latest[key] = (name, value, unit, ref_low, ref_high, rdate)
    lines = []
    for r in related:
        hit = latest.get(r.lower())
        if hit is None:
            continue
        _name, value, unit, ref_low, ref_high, rdate = hit
        ref_str = ""
        if ref_low is not None and ref_high is not None:
            ref_str = f" (Ref {ref_low}-{ref_high})"
        elif ref_high is not None:
            ref_str = f" (Ref < {ref_high})"
        elif ref_low is not None:
            ref_str = f" (Ref > {ref_low})"
        abnormal = (
            (ref_low is not None and value < ref_low)
            or (ref_high is not None and value > ref_high)
        )
        marker = " [ABNORMAL]" if abnormal else ""
        date_str = rdate.strftime("%d.%m.%Y") if rdate else "?"
        lines.append(f"{r} = {value} {unit or ''}{ref_str}{marker} ({date_str})")
    return lines


def _patient_profile_for_llm(session, patient_id):
    """Return a non-empty profile for interpretation calls, if one exists.

    Keeping an empty profile out of the call preserves compatibility with
    older callers/mocks and avoids adding an empty prompt section.
    """
    patient = session.get(Patient, patient_id)
    if patient is None:
        return None
    profile = patient_profile_dict(patient)
    return profile if any(value is not None for value in profile.values()) else None


def _job_bulk_interpretations(session, cfg, lang, params):
    patient_id = params.get("patient_id")
    items = _patient_biomarkers(session, patient_id)
    if not items:
        return "info", t("info_no_biomarker_data", lang=lang)
    llm = _build_client()
    profile = _patient_profile_for_llm(session, patient_id)
    profile_kwargs = {"profile": profile} if profile else {}

    def gen_one(llm_, item):
        cname, unit = item
        measured = measurement_date()
        dp_rows = (
            session.query(DataPoint, measured.label("report_date"))
            .join(Report)
            .filter(
                DataPoint.canonical_name == cname,
                DataPoint.unit == unit,
                DataPoint.value.isnot(None),
                DataPoint.is_disabled == False,  # noqa: E712
                DataPoint.needs_review == False,  # noqa: E712
                Report.patient_id == patient_id,
            )
            .order_by(measured)
            .all()
        )
        dp_tuples = [(rd, dp.value, dp.ref_low, dp.ref_high) for dp, rd in dp_rows]
        context_lines = _related_context_lines(session, patient_id, cname)
        return generate_biomarker_interpretation(
            llm_, cname, unit, dp_tuples, lang, context_lines=context_lines,
            **profile_kwargs,
        )

    ok, errors = _run_bulk(
        session, patient_id, llm, items, "interpretation",
        generate_one=gen_one,
    )
    return _bulk_result(ok, len(items), errors, "msg_all_interpretations_generated", lang)


def _job_gen_description(session, cfg, lang, params):
    """Single-biomarker explanation (Trends tab button).

    Same LLM call as the bulk job, but scoped to one (name, unit) pair so the
    user gets progress + abort for the one value they are looking at instead of
    a blocking st.spinner() in the fragment.
    """
    patient_id = params.get("patient_id")
    cname = params.get("canonical_name")
    unit = params.get("unit")
    if patient_id is None or not cname:
        return "error", t("error_select_patient", lang=lang)
    _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                     t("msg_generating_description", lang=lang), 0.1)
    llm = _build_client()
    text = generate_biomarker_description(
        llm, cname, unit, lang, registry=get_registry(session),
    )
    if not text:
        return "error", t("error_summary_generation", lang=lang)
    upsert_biomarker_info(session, patient_id, cname, unit=unit, description=text)
    return "success", t("msg_description_generated", lang=lang)


def _job_gen_interpretation(session, cfg, lang, params):
    """Single-biomarker interpretation (Trends tab button).

    The data-point window is part of the params (ISO date strings — params_json
    is plain JSON) so the worker reproduces exactly the range the user had
    selected on the Trends tab when they clicked.
    """
    patient_id = params.get("patient_id")
    cname = params.get("canonical_name")
    unit = params.get("unit")
    if patient_id is None or not cname:
        return "error", t("error_select_patient", lang=lang)
    _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                     t("msg_generating_interpretation", lang=lang), 0.1)

    measured = measurement_date()
    q = (
        session.query(DataPoint, measured.label("report_date"))
        .join(Report)
        .filter(
            DataPoint.canonical_name == cname,
            DataPoint.value.isnot(None),
            DataPoint.unit == unit,
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
            Report.patient_id == patient_id,
        )
    )
    start = _parse_param_date(params.get("start_date"))
    end = _parse_param_date(params.get("end_date"))
    if start is not None:
        q = q.filter(measured >= start)
    if end is not None:
        q = q.filter(measured <= end)
    rows = q.order_by(measured).all()
    dp_tuples = [(rd, dp.value, dp.ref_low, dp.ref_high) for dp, rd in rows]

    llm = _build_client()
    profile = _patient_profile_for_llm(session, patient_id)
    profile_kwargs = {"profile": profile} if profile else {}
    text = generate_biomarker_interpretation(
        llm, cname, unit, dp_tuples, lang,
        context_lines=_related_context_lines(session, patient_id, cname),
        **profile_kwargs,
    )
    if not text:
        return "error", t("error_summary_generation", lang=lang)
    upsert_biomarker_info(session, patient_id, cname, unit=unit, interpretation=text)
    return "success", t("msg_interpretation_generated", lang=lang)


def _parse_param_date(value):
    """params_json holds plain JSON, so dates arrive as ISO strings."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


# Upper bound for the connection-test ping. The configured LLM timeout can be
# minutes (a big report extraction legitimately needs that), but a 1-token ping
# should answer in seconds — a cold local model load is the only slow case.
# Without a cap, an unreachable base URL leaves the test "running" for the full
# configured timeout, which is exactly the unresponsiveness it is meant to
# diagnose.
_TEST_CONNECTION_MAX_TIMEOUT = 120


def _job_test_connection(session, cfg, lang, params):
    """Ping the configured LLM endpoint (LLM Settings → "Test Connection").

    Runs as a job rather than inline in the render path: an inline call blocks
    the whole Streamlit script — the app is frozen and unresponsive for the full
    configured timeout (up to 2000s) when the endpoint is unreachable.
    """
    base_url = cfg.get("base_url") or config.get_unsloth_base_url()
    model = cfg.get("model") or config.get_unsloth_model()
    timeout = int(cfg.get("timeout") or config.get_llm_timeout())
    timeout = max(1, min(timeout, _TEST_CONNECTION_MAX_TIMEOUT))

    llm = _build_client(cfg)
    try:
        llm.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "OK"}],
            max_tokens=1,
            timeout=timeout,
        )
    except (APIConnectionError, APITimeoutError) as e:
        # Raise so the job row lands in status "error" and the LLM-Jobs tab
        # renders the diagnostic in red, instead of a green "done" row.
        raise RuntimeError(
            f"{t('msg_llm_disconnected', lang=lang)} {e} — "
            f"{t('error_llm_connection_hint', lang=lang, base_url=base_url)}"
        ) from e
    except Exception as e:
        raise RuntimeError(f"{t('msg_llm_error', lang=lang)} {type(e).__name__}: {e}") from e
    note = ""
    if timeout < int(cfg.get("timeout") or config.get_llm_timeout()):
        note = f"\n{t('note_test_timeout_capped', lang=lang, timeout=timeout)}"
    return "success", f"{t('msg_llm_connected', lang=lang)}{note}"


def _job_backfill(session, cfg, lang, params):
    # Patient-scoped: writing reference ranges into another patient's
    # measurements is editing their data, not maintaining shared reference data.
    result = backfill_reference_ranges(session, patient_id=params.get("patient_id"))
    if result["updated"] > 0:
        return "success", t("msg_backfill_complete", lang=lang, n=result["updated"])
    if (result["skipped_unknown"] or result["skipped_no_range"]
            or result["skipped_unconvertible"] or result["skipped_reference"]):
        return "info", t(
            "msg_backfill_skipped", lang=lang,
            unknown=result["skipped_unknown"],
            unconvertible=result["skipped_unconvertible"],
            no_range=result["skipped_no_range"],
            reference=result["skipped_reference"],
        )
    return "info", t("msg_no_backfill_needed", lang=lang)


def _job_data_quality_check(session, cfg, lang, params):
    """Run the data-quality check for one patient.

    Phase 1: one LLM call per distinct biomarker (carrying all of its
    measurements), so within-biomarker context — e.g. unit consistency across
    visits — is preserved. Phase 2: a single duplicate check over all of the
    patient's biomarkers.

    All LLM calls happen FIRST (no DB write lock held across them). Findings
    are then persisted to the data_quality_findings table — replacing any
    findings from a previous run for this patient so stale results don't linger.
    """
    patient_id = params.get("patient_id")
    if patient_id is None:
        raise ValueError("data_quality_check requires a patient_id")

    # Build the ordered measurement list. Disabled values are included so the
    # user can review them.
    measured = measurement_date()
    dps = (
        session.query(DataPoint, measured.label("report_date"))
        .join(Report, DataPoint.report_id == Report.id)
        .filter(Report.patient_id == patient_id)
        .order_by(measured.asc(), DataPoint.id.asc())
        .all()
    )
    dp_dicts = [
        {
            "id": dp.id,
            "name": dp.canonical_name,
            "value": dp.value,
            "unit": dp.unit,
            "ref_low": dp.ref_low,
            "ref_high": dp.ref_high,
            "report_date": rd.strftime("%Y-%m-%d") if rd else "",
        }
        for dp, rd in dps
    ]

    # Group by canonical name (order-preserving) — one LLM call per biomarker.
    groups: dict[str, list[dict]] = {}
    for d in dp_dicts:
        groups.setdefault(d["name"], []).append(d)

    llm = _build_client()
    registry = get_registry(session)
    findings: list[dict] = []
    errors: list[str] = []
    completed_groups: set[str] = set()
    duplicate_completed = False
    total = len(groups)

    # Phase 1: per-biomarker quality check (sequential, abort-aware).
    for idx, (name, group) in enumerate(groups.items()):
        if is_job_aborted():
            break
        try:
            findings.extend(run_biomarker_quality_check(llm, registry, name, group, lang)["findings"])
            completed_groups.add(name)
        except Exception as e:
            errors.append(f"{name}: {e}")
        _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                         f"{name} ({idx + 1}/{total})", (idx + 1) / total)

    # Phase 2: duplicate check over all of the patient's biomarkers.
    #
    # Typo detection used to be LLM-only: the model had to spot that
    # 'Trigylceride' and 'Tryglyceride' are the same marker as 'Triglyceride'
    # while reading ~94 canonical names, and small quantised models routinely
    # return {"findings": []} — the split then survives every check. So the
    # pairs are found deterministically first (find_variant_candidates, pure
    # string similarity) and the LLM is asked to CONFIRM that short list. Any
    # candidate the LLM did not confirm is still emitted as a merge finding, so
    # a silent/failed duplicate check can no longer hide a duplicate.
    if not is_job_aborted():
        try:
            entries = [(d["name"], d["unit"]) for d in dp_dicts]
            candidates = find_variant_candidates(session, patient_id, registry)
            dup_findings = run_duplicate_check(
                llm, entries, registry, lang, candidates=candidates)["findings"]
            duplicate_completed = True
        except Exception as e:
            dup_findings = []
            errors.append(f"{t('label_duplicate_check', lang=lang)}: {e}")
        confirmed = {
            (str(f.get("biomarker", "")).strip().lower(),
             str((f.get("params") or {}).get("target", "")).strip().lower())
            for f in dup_findings if f.get("action") == "merge"
        }
        findings.extend(dup_findings)
        for cand in candidates:
            source, target = cand["source"], cand["target"]
            if (source.lower(), target.lower()) in confirmed:
                continue
            src_units = sorted({(u or "").strip() for u in cand.get("source_units") or [] if (u or "").strip()})
            tgt_units = sorted({(u or "").strip() for u in cand.get("target_units") or [] if (u or "").strip()})
            # Units are NOT part of the similarity key, so a name typo can pair
            # with a unit difference. Renaming never converts a value, so the
            # user must see the units before accepting — otherwise mg/dl and
            # mmol/l measurements of one marker end up on a single trend line.
            unit_note = ""
            if src_units and tgt_units and {u.lower() for u in src_units} != {u.lower() for u in tgt_units}:
                unit_note = t(
                    "dq_candidate_merge_unit_warning", lang=lang,
                    source_units=", ".join(src_units), target_units=", ".join(tgt_units))
            findings.append({
                "category": "merge",
                "target_type": "registry",
                "biomarker": source,
                "description": t(
                    "dq_candidate_merge_description", lang=lang,
                    source=source, target=target, ratio=cand["ratio"]) + unit_note,
                "action": "merge",
                "params": {"target": target},
                "data_points": None,
            })

    # Map each data_point finding's 1-based "#n" indices (per biomarker group)
    # to real DataPoint DB ids — the apply step resolves them via session.get().
    mapped: list[dict] = []
    for f in findings:
        if f.get("target_type") != "data_point" or not f.get("data_points"):
            mapped.append(f)
            continue
        group = groups.get(f["biomarker"], [])
        ids = [group[i - 1]["id"] for i in f["data_points"] if 1 <= i <= len(group)]
        if not ids:
            continue  # drop a finding whose indices resolve to nothing
        f["data_points"] = ids
        mapped.append(f)
    findings = mapped

    # Replace only findings whose scope was actually checked. A failed biomarker
    # call, an aborted group, or a failed duplicate check must not erase the
    # previous review evidence for that scope. Successful scopes are still
    # replaced normally, so a clean rerun remains idempotent.
    uncovered_groups = set(groups) - completed_groups

    def json_key(value):
        if value is None:
            return ""
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                return value
        try:
            return json.dumps(value, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError):
            return str(value)

    def finding_key(category, target_type, biomarker, action, data_point_ids, params):
        return (category, target_type, biomarker, action,
                json_key(data_point_ids), json_key(params))

    preserved = []
    for old in session.query(DataQualityFinding).filter(
            DataQualityFinding.patient_id == patient_id,
            DataQualityFinding.source == "check").all():
        duplicate_scope = old.action == "merge" or old.category == "merge"
        keep = (old.biomarker in uncovered_groups
                or (not duplicate_completed and duplicate_scope))
        if keep:
            preserved.append(old)
        else:
            session.delete(old)

    # If a failed duplicate call still produced deterministic candidates, do
    # not add a second copy of evidence that was preserved from the old run.
    preserved_keys = {
        finding_key(old.category, old.target_type, old.biomarker, old.action,
                    old.data_point_ids, old.params_json)
        for old in preserved
    }
    now = datetime.utcnow()
    for f in findings:
        key = finding_key(
            f["category"], f["target_type"], f["biomarker"], f.get("action"),
            f.get("data_points"), f.get("params"))
        if key in preserved_keys:
            continue
        session.add(DataQualityFinding(
            patient_id=patient_id,
            category=f["category"],
            target_type=f["target_type"],
            biomarker=f["biomarker"],
            report_id=None,
            data_point_ids=json.dumps(f["data_points"]) if f.get("data_points") else None,
            description=f["description"],
            action=f["action"],
            params_json=json.dumps(f["params"]),
            status="pending",
            created_at=now,
        ))
    session.commit()

    if not errors:
        return "success", t("msg_data_quality_checked", lang=lang, n=len(dp_dicts), s=len(findings))
    # Any successfully checked scope makes this a partial run, even when the
    # successful scopes happened to produce no findings. Only a wholly failed
    # run should be reported as an error without a partial result.
    level = "warning" if (findings or completed_groups or duplicate_completed) else "error"
    text = t("msg_data_quality_partial", lang=lang, n=total, failed=len(errors), s=len(findings))
    for err in errors[:5]:
        text += f"\n⚠️ {err}"
    return level, text


# ── Second-pass column audit (verify job) ────────────────────────────────────

def _verify_parse_number(text, unit=None):
    """Parse a printed measurement the auditor returned into a float.

    More lenient than :func:`schemas.bare_number`: accepts a comma decimal
    separator ("12,5") and German thousands dots, but rejects range-shaped strings
    (those are handled as reference ranges, not values). Returns None when the
    text is not a single number.
    """
    if text is None:
        return None
    parsed = parse_measurement_result(text, unit)
    if parsed["error"] or parsed["value_kind"] != "numeric":
        return None
    return parsed["value"]


def _parse_raw_pages(raw_text: str | None) -> list[dict]:
    """The per-page {columns, entries} dict list stored in ``Report.raw_text``.

    Returns [] for reports extracted before the column-aware pipeline (their
    raw_text is the old flat repr, not JSON) — such reports simply have no
    declared layout to audit, so the verify pass skips them.
    """
    if not raw_text:
        return []
    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    pages = data.get("pages")
    return pages if isinstance(pages, list) else []


_VERIFY_PROBLEM_DESC_KEYS = {
    "value_from_reference_column": "verify_value_from_reference_column",
    "reference_holds_result": "verify_reference_holds_result",
    "wrong_result_column": "verify_wrong_result_column",
    "missing_result_column": "verify_missing_result_column",
    "layout_mismatch": "verify_layout_mismatch",
}


def _verify_problem_to_finding(prob, dp, registry, lang, report, skip_dp_ids,
                               source_page=None, skip_entry_ids=None):
    """Turn one audit ``VerifyProblem`` into a DataQualityFinding dict, or None.

    The auditor re-read the page image and disagreed with the stored value /
    range / column. Like every column finding this is NEVER applied
    automatically — it becomes a pending finding the user accepts or dismisses.
    The fix mirrors the deterministic extractor checks where the same shape is
    involved, but the auditor often supplies the corrected value directly (it
    can see the image), which the deterministic pass cannot.

    ``source_page`` (1-based) is the page the audited entry came from, so the
    Mapping tab can show that page's image beside the finding.
    """
    problem = (prob.problem or "").strip()
    idx = prob.entry_index
    dp = dp if idx is not None else None
    name = (dp.canonical_name if dp is not None else None) or (report.panel_type or report.filename)
    desc_key = _VERIFY_PROBLEM_DESC_KEYS.get(problem)
    if desc_key is None:
        return None
    evidence = (prob.evidence or "").strip()

    def finding(category, action, params, *, target_dp=None):
        target_entry = isinstance(target_dp, ExtractionEntry)
        return {
            "category": category,
            "target_type": ("extraction_entry" if target_entry else
                            ("data_point" if target_dp is not None else "report")),
            "biomarker": name,
            "report_id": report.id,
            "source_page": source_page,
            "data_point_ids": ([target_dp.id] if target_dp is not None and not target_entry
                               else None),
            "extraction_entry_id": target_dp.id if target_entry else None,
            "description": t(desc_key, lang=lang, name=name, evidence=evidence or "—"),
            "action": action,
            "params": params,
        }

    # Layout / series problems are not machine-fixable (a value cannot be moved
    # between result series automatically) — surface them as a review note.
    if problem in ("missing_result_column", "layout_mismatch", "wrong_result_column") or dp is None:
        category = "column_layout" if problem in ("missing_result_column", "layout_mismatch") else "column_swap"
        return finding(category, "acknowledge", {}, target_dp=dp)

    # A deterministic extraction finding already targets this row — don't pile
    # a second, near-duplicate hint on the same row. DataPoint and
    # ExtractionEntry primary keys come from independent SQLite sequences, so
    # their numeric values must never be compared in one shared set.
    if isinstance(dp, ExtractionEntry):
        if skip_entry_ids is not None and dp.id in skip_entry_ids:
            return None
    elif dp.id in skip_dp_ids:
        return None

    if problem == "value_from_reference_column":
        val = _verify_parse_number(prob.value, dp.unit)
        supplied_range = bool((prob.reference_range or "").strip())
        low, high = (_parse_reference_range(prob.reference_range, dp.unit)
                     if supplied_range else (None, None))
        invalid_range = supplied_range and low is None and high is None
        unit = dp.unit
        if invalid_range:
            return finding("column_swap", "acknowledge", {}, target_dp=dp)
        if val is not None and (low is not None or high is not None):
            return finding("column_swap", "swap_value_ref_range",
                           {"value": val, "low": low, "high": high, "unit": unit}, target_dp=dp)
        if val is not None:
            return finding("column_swap", "set_value", {"value": val, "unit": unit}, target_dp=dp)
        if low is not None or high is not None:
            return finding("column_swap", "set_ref_range",
                           {"low": low, "high": high, "unit": unit}, target_dp=dp)
        return finding("column_swap", "acknowledge", {}, target_dp=dp)

    if problem == "reference_holds_result":
        d_low, d_high, _du = config.get_default_ref_range(dp.canonical_name, dp.unit, registry=registry)
        if d_low is not None or d_high is not None:
            return finding("column_swap", "set_ref_range",
                           {"low": d_low, "high": d_high, "unit": dp.unit}, target_dp=dp)
        return finding("column_swap", "clear_ref_range", {}, target_dp=dp)

    return None


def _job_verify_extraction(session, cfg, lang, params):
    """Second-pass column audit: re-send each report page to the LLM and ask it
    ONLY whether every stored value came from the right column.

    This is the safety net for the failure mode the column-first extraction
    prompt targets but cannot fully prevent: a model that mislabels a reference
    column as a result column, or reads a value from the wrong one of several
    result columns. The audit is narrower than a fresh extraction (the model
    judges the previous pass's own JSON against the image), so it stays cheap.

    Findings are NEVER applied automatically — each becomes a pending
    DataQualityFinding (source="verify") the user confirms in the Mapping tab.
    All LLM calls happen BEFORE any DB write (SQLite's single write lock must
    not be held across a slow HTTP request). Re-running is idempotent: the
    report's previous verify findings are replaced, while the deterministic
    extraction findings and on-demand check findings are left untouched.
    """
    from pdf_processor import pdf_to_base64_jpeg
    from pathlib import Path as _Path

    patient_id = params.get("patient_id")
    if patient_id is None:
        raise ValueError("verify_extraction requires a patient_id")
    report_id = params.get("report_id")

    q = session.query(Report).filter(Report.patient_id == patient_id)
    if report_id is not None:
        q = q.filter(Report.id == report_id)
    reports = q.order_by(Report.report_date).all()
    if not reports:
        return "info", t("verify_no_reports", lang=lang)

    pdf_dir = _Path(config.REPORTS_DIR)
    llm = _build_client()
    registry = get_registry(session)
    dpi = params.get("dpi") or cfg.get("dpi") or 200

    # Only reports extracted with the column-aware pipeline (JSON raw_text) and
    # whose PDF is still on disk can be audited. Missing PDFs are failed audit
    # coverage too: a green run must not hide a report that could not be checked.
    auditable = []
    missing_files: list[str] = []
    errors: list[str] = []
    failed_pages = 0
    total_pages = 0
    for r in reports:
        pages = _parse_raw_pages(r.raw_text)
        if not pages:
            continue  # pre-column report — nothing to audit
        total_pages += len(pages)
        if not (pdf_dir / r.filename).exists():
            missing_files.append(r.filename)
            failed_pages += len(pages)
            errors.append(f"{r.filename}: {t('reprocess_missing_file', lang=lang, filename=r.filename)}")
            continue
        auditable.append((r, pages))
    if not auditable and not missing_files:
        return "info", t("verify_no_auditable_reports", lang=lang)

    done_pages = 0
    new_findings: list[dict] = []
    # Per-scope audit bookkeeping: a report's previous verify findings may only
    # be replaced by scopes that were ACTUALLY re-audited. A failed page (LLM
    # error, render error, missing image) must never erase the findings a
    # previous run made for it — the old code deleted every verify finding of
    # every auditable report up front, so one failed page silently destroyed
    # last run's evidence and the job still showed a green "done".
    failed_report_ids: set[int] = set()
    ok_pages_by_report: dict[int, set[int]] = {}

    for r, pages in auditable:
        if is_job_aborted():
            # This report and every later one never ran — their findings stay.
            break
        # DataPoints in insertion order == the order the extractor wrote them
        # (per page, entry order). Empty-name entries produced no DataPoint, so
        # the non-empty entries of each page map, in order, to the next slice of
        # DataPoints — exactly the extractor's own dp_by_pos reconstruction.
        all_dps = (
            session.query(DataPoint).filter(DataPoint.report_id == r.id)
            .order_by(DataPoint.id).all()
        )
        all_entries = (
            session.query(ExtractionEntry).filter(ExtractionEntry.report_id == r.id)
            .order_by(ExtractionEntry.id).all()
        )
        entry_by_pos = {
            (e.page_idx, e.position): e for e in all_entries
            if e.page_idx is not None and e.position is not None
        }
        entry_by_dp_id = {
            e.activated_data_point_id: e.id for e in all_entries
            if e.activated_data_point_id is not None
        }
        use_entries = bool(entry_by_pos)
        # Data points whose PENDING extraction finding already proposes the SAME
        # machine fix — the auditor's duplicate would pile a second button for
        # one change onto the same row. An ``acknowledge`` finding (low
        # confidence, malformed value, layout) has NO fix to duplicate: those
        # rows are exactly the ones that most need the auditor's independent
        # image evidence, so they stay open (the old blanket skip suppressed
        # the audit precisely where it could add the most value).
        # Keep the two independent primary-key namespaces separate. A finding
        # can name a DataPoint directly, a staged entry, or both through the
        # entry's activated-DataPoint link; each representation gets its own
        # skip set so an unrelated row with the same numeric id is not hidden.
        skip_dp_ids: set[int] = set()
        skip_entry_ids: set[int] = set()
        for f in (
            session.query(DataQualityFinding)
            .filter(DataQualityFinding.report_id == r.id,
                    DataQualityFinding.status == "pending",
                    DataQualityFinding.source == "extraction")
            .all()
        ):
            if f.action == "acknowledge":
                continue
            if f.extraction_entry_id is not None:
                skip_entry_ids.add(f.extraction_entry_id)
            try:
                ids = json.loads(f.data_point_ids) if f.data_point_ids else []
                skip_dp_ids.update(ids)
                skip_entry_ids.update(
                    entry_by_dp_id[i] for i in ids if i in entry_by_dp_id)
            except (json.JSONDecodeError, TypeError):
                pass
        # Rows the user hand-corrected: the auditor must not propose overwriting
        # a value the user deliberately typed in. The audit still runs (the
        # corrected row is sent with the page), only its disagreements are
        # dropped — same skip channel as the extraction findings above.
        skip_dp_ids.update(dp.id for dp in all_dps if dp.is_corrected)
        skip_entry_ids.update(
            entry_by_dp_id[dp.id] for dp in all_dps
            if dp.is_corrected and dp.id in entry_by_dp_id)
        skip_entry_ids.update(e.id for e in all_entries if e.review_status == "corrected")
        skip_dp_ids.update(
            e.activated_data_point_id for e in all_entries
            if e.review_status == "corrected" and e.activated_data_point_id is not None)

        try:
            b64_pages = pdf_to_base64_jpeg(pdf_dir / r.filename, dpi=dpi)
        except Exception as exc:
            errors.append(f"{r.filename}: {exc}")
            failed_report_ids.add(r.id)  # whole report: keep its old verify findings
            failed_pages += len(pages)
            continue

        # A renderer may return fewer images than declared pages (or None).
        # Normalise that to an empty list so the per-page check below reports a
        # real coverage error instead of crashing or silently skipping it.
        b64_pages = b64_pages or []
        cursor = 0
        for page_idx, page in enumerate(pages):
            if is_job_aborted():
                break
            _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                             f"{r.filename} — {t('verify_progress_page', lang=lang, page=page_idx + 1, pages=len(pages))}",
                             done_pages / total_pages)
            if page_idx >= len(b64_pages):
                failed_pages += len(pages) - page_idx
                errors.append(
                    f"{r.filename} p{page_idx + 1}: rendered image missing "
                    f"({len(b64_pages)} image(s) for {len(pages)} page(s))")
                break  # later pages cannot be audited either; keep their old findings
            entries = page.get("entries") or []
            cols = page.get("columns") or []
            positions = [i for i, e in enumerate(entries) if (e.get("name") or "").strip()]
            if use_entries:
                pos_to_dp = {
                    pos: entry_by_pos[(page_idx, pos)] for pos in positions
                    if (page_idx, pos) in entry_by_pos
                }
            else:
                page_dps = all_dps[cursor:cursor + len(positions)]
                cursor += len(positions)
                pos_to_dp = dict(zip(positions, page_dps))
            try:
                ep = ExtractedPage(
                    columns=[TableColumn(**c) for c in cols if isinstance(c, dict)],
                    entries=[BiomarkerEntry(**e) for e in entries if isinstance(e, dict)],
                )
                result = verify_page_extraction(llm, b64_pages[page_idx], ep)
            except Exception as exc:
                errors.append(f"{r.filename} p{page_idx + 1}: {exc}")
                failed_pages += 1
                continue  # this page's old verify findings must survive
            # The page was genuinely re-audited — its previous verify findings
            # may now be replaced (see the per-scope delete in the write phase).
            ok_pages_by_report.setdefault(r.id, set()).add(page_idx)
            done_pages += 1
            _update_progress(session, getattr(_current_job_id_var, "job_id", None),
                             f"{r.filename} — {t('verify_progress_page', lang=lang, page=page_idx + 1, pages=len(pages))}",
                             done_pages / total_pages)
            for prob in result.problems:
                dp = pos_to_dp.get(prob.entry_index) if prob.entry_index is not None else None
                fdef = _verify_problem_to_finding(
                    prob, dp, registry, lang, r, skip_dp_ids,
                    source_page=page_idx + 1, skip_entry_ids=skip_entry_ids)
                if fdef is not None:
                    new_findings.append(fdef)

    # ── Write phase (after every LLM call) ──────────────────────────────────
    # Replace the previous verify findings PER SCOPE, not per report: only
    # pages that were actually re-audited lose their old findings (this run's
    # results supersede them). A failed or never-reached page keeps last run's
    # findings — the old blanket delete erased evidence for pages whose audit
    # had just failed. Findings with a NULL source_page (none exist for new
    # rows; every verify finding carries its page) go only when the WHOLE
    # report was re-audited.
    for r, pages in auditable:
        if r.id in failed_report_ids:
            continue
        ok = ok_pages_by_report.get(r.id)
        if not ok:
            continue  # no page of this report was audited — keep everything
        whole = len(ok) == len(pages)
        for f in (
            session.query(DataQualityFinding)
            .filter(DataQualityFinding.report_id == r.id,
                    DataQualityFinding.source == "verify")
            .all()
        ):
            if f.source_page is None:
                if whole:
                    session.delete(f)
            elif (f.source_page - 1) in ok:
                session.delete(f)
    for fdef in new_findings:
        session.add(DataQualityFinding(
            patient_id=patient_id,
            category=fdef["category"],
            target_type=fdef["target_type"],
            biomarker=fdef["biomarker"],
            report_id=fdef["report_id"],
            source_page=fdef.get("source_page"),
            data_point_ids=json.dumps(fdef["data_point_ids"]) if fdef["data_point_ids"] else None,
            extraction_entry_id=fdef.get("extraction_entry_id"),
            description=fdef["description"],
            action=fdef["action"],
            params_json=json.dumps(fdef["params"]),
            source="verify",
            status="pending",
        ))
    session.commit()

    if is_job_aborted():
        return "info", t("job_aborted_note", lang=lang)

    # Count reports/pages that were ACTUALLY audited, not merely declared.
    n_reports = sum(1 for r, _pages in auditable if ok_pages_by_report.get(r.id))
    if not errors:
        return "success", t("msg_verify_done", lang=lang,
                            n_reports=n_reports, n_pages=done_pages, n_findings=len(new_findings))
    # Any failed page makes the audit incomplete — the job must show that
    # honestly. The old "warning" level mapped to a green "done" in _run_job,
    # so a run that lost half its pages looked identical to a clean one.
    text = t("msg_verify_partial", lang=lang, n_reports=n_reports,
             failed=failed_pages, n_findings=len(new_findings))
    for err in errors[:5]:
        text += f"\n⚠️ {err}"
    return "error", text


_WORK_FNS = {
    "process_pdfs": _job_process_pdfs,
    "reprocess_pdfs": _job_reprocess_pdfs,
    "verify_extraction": _job_verify_extraction,
    "refresh_risks": _job_refresh_risks,
    "regen_summary": _job_regen_summary,
    "bulk_descriptions": _job_bulk_descriptions,
    "bulk_interpretations": _job_bulk_interpretations,
    "gen_description": _job_gen_description,
    "gen_interpretation": _job_gen_interpretation,
    "backfill": _job_backfill,
    "data_quality_check": _job_data_quality_check,
    "chat_answer": _job_chat_answer,
    "test_connection": _job_test_connection,
}
