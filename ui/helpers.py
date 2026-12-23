"""Shared Streamlit helpers for Blutbild-Buddy.

Moved verbatim from app.py (WP1 of the app.py split). These are the cross-tab
utilities: file-upload handling, the "is a background job running?" guard,
data loading, historical-data collection for summaries, and the per-item
error-isolated bulk LLM generation loop.

Imported by app.py (which re-exports them) and by the ui.tabs.* modules.
This module must NOT import from app or ui.tabs to avoid circular imports.
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from sqlalchemy import func

import config
from database import (
    Patient, Report, DataPoint, RiskFlag, PendingUpload, upsert_biomarker_info,
    get_active_llm_jobs, add_pending_upload, get_session, measurement_date,
)
from llm_jobs import submit_job
from pdf_processor import file_hash
from translations import t


# Maximum allowed file size: 50 MB
_MAX_FILE_SIZE = 50 * 1024 * 1024


def _upload_dest_name(reports_dir: Path, name: str, data: bytes,
                      patient_id: int | None = None) -> str:
    """Choose a storage name without taking another patient's ownership.

    Identical content may reuse a name only when no report or pending upload
    owned by another patient uses that filename. Otherwise a free numbered name
    is selected, preserving patient isolation even for identical PDFs.
    """
    digest = hashlib.sha256(data).hexdigest()
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 1
    with get_session() as s:
        while True:
            candidate = name if n == 1 else f"{stem} ({n}){suffix}"
            path = reports_dir / candidate
            report = s.query(Report).filter(Report.filename == candidate).first()
            pending = s.query(PendingUpload).filter(
                PendingUpload.filename == candidate
            ).first()
            if patient_id is not None and (
                (report is not None and report.patient_id != patient_id)
                or (pending is not None and pending.patient_id != patient_id)
            ):
                n += 1
                continue
            if path.exists():
                if file_hash(path) == digest:
                    return candidate
            else:
                # A missing file can be restored only when the name is not
                # owned by another patient and no report with different
                # content would have its PDF identity changed.  In particular,
                # an existing pending row for this patient must be reused:
                # otherwise re-uploading the missing PDF creates a second
                # queue row and leaves the original one stranded.
                report_matches = report is None or (
                    patient_id is not None
                    and report.patient_id == patient_id
                    and report.file_hash == digest
                )
                pending_matches = pending is None or (
                    patient_id is not None and pending.patient_id == patient_id
                )
                if report_matches and pending_matches:
                    return candidate
            n += 1


def _handle_file_upload(patient_id: int | None = None, upload_key: str | None = None):
    """Save newly added uploads and queue them for ``patient_id``.

    The uploader key is patient-scoped. Streamlit's stable ``file_id`` identifies
    newly added files; filename/content checks still protect the shared storage.
    Existing pending uploads are never reassigned to another patient.
    """
    upload_key = upload_key or f"_uploaded_pdfs_{patient_id}"
    uploaded_files = st.session_state.get(upload_key) or []
    if not uploaded_files:
        # Removing every file is also an upload-state transition.  Forget the
        # old delta ids so re-adding the same PDF is processed as a new upload
        # (for example after its pending row was consumed or deleted).
        st.session_state[f"{upload_key}_processed_ids"] = []
        return
    if patient_id is None:
        st.session_state._upload_needs_patient = True
        return

    previous_ids = set(st.session_state.get(f"{upload_key}_processed_ids", []))
    current_ids = {getattr(f, "file_id", None) for f in uploaded_files}
    new_files = [
        f for f in uploaded_files
        if getattr(f, "file_id", None) is None
        or getattr(f, "file_id", None) not in previous_ids
    ]
    # Files without a stable ID are processed once per callback invocation;
    # they are never treated as an already-processed retained file.  Keep them
    # in the delta alongside newly added stable-id files rather than letting
    # one hide the others.
    st.session_state[f"{upload_key}_processed_ids"] = sorted(
        str(file_id) for file_id in current_ids if file_id is not None
    )

    reports_dir = Path(config.REPORTS_DIR)
    reports_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for f in new_files:
        safe_name = Path(f.name).name
        if not safe_name.lower().endswith(".pdf"):
            st.warning(f"{t('warning_invalid_file')}: {f.name}")
            continue
        if f.size > _MAX_FILE_SIZE:
            st.warning(f"{t('warning_file_too_large')}: {f.name} ({f.size / (1024*1024):.1f} MB > 50 MB)")
            continue
        data = f.read()
        stored_name = _upload_dest_name(reports_dir, safe_name, data, patient_id=patient_id)
        with open(reports_dir / stored_name, "wb") as dst:
            dst.write(data)
        saved.append(stored_name)
    if saved:
        with get_session() as s:
            queued = sum(
                1 for name in saved if add_pending_upload(s, name, patient_id)
            )
        st.session_state._files_uploaded = True
        if queued:
            st.session_state._pending_queued_count = queued


def _editor_revision(rows) -> str:
    """Return a stable identity for the rows shown by a data editor.

    A global database commit token is too broad for widget keys: an unrelated
    patient or background-job write would recreate the editor before it could
    return the user's edit.  The cached query rows are plain namedtuples, so
    their representation is deterministic and changes when the displayed data
    actually changes (including row order and disabled state).
    """
    return hashlib.sha256(repr(list(rows)).encode("utf-8")).hexdigest()[:16]


def _flash(key: str, level: str, text: str):
    """Queue a transient message to be shown on the NEXT completed run.

    Long-op fragments end with st.rerun(), which aborts the current run and
    discards everything rendered in it — including any st.success/st.error
    called just before. Queueing the result here and rendering it via
    _show_flash() on the following run makes operation results visible.
    """
    st.session_state.setdefault(f"_flash_{key}", []).append((level, text))


def _show_flash(key: str):
    """Pop and render all messages queued by _flash(key, ...) since last run."""
    for level, text in st.session_state.pop(f"_flash_{key}", []):
        getattr(st, level)(text)


def _active_job_for(session, kind: str, params: dict | None = None,
                    patient_id: int | None = None):
    """The pending/running LlmJob matching ``kind`` and (subset-matched) ``params``.

    ``patient_id`` restricts the search to that patient's jobs (plus app-level
    ones with no patient, e.g. a connection test). Subset matching on ``params``
    already keeps a patient-scoped button from locking on another patient's job,
    but the DB filter is what makes it structural: a job kind whose params happen
    to overlap (or a legacy row whose params are empty) can then never disable
    the wrong patient's button.

    ``patient_id=None`` searches across all patients — only the admin/all-patient
    paths use that.
    """
    for j in get_active_llm_jobs(session, patient_id=patient_id):
        if j.kind != kind:
            continue
        try:
            jp = json.loads(j.params_json) if j.params_json else {}
        except Exception:
            continue
        if all(jp.get(k) == v for k, v in (params or {}).items()):
            return j
    return None


def _render_job_state(label_key: str, job, button_type: str = "secondary",
                      width: str | None = None, state_key_prefix: str | None = None):
    """Render the "this job is already running" state: disabled labelled button
    plus a progress bar when the worker reports one.

    This is the click feedback for background jobs — without it the button
    looks idle while a worker thread is running, and the user re-clicks.

    ``state_key_prefix`` scopes the widget key to the call site: every tab
    renders on every rerun, so the same running job surfaced from two tabs
    (e.g. regen_summary on Overview AND Reports) would otherwise register the
    same key twice and raise StreamlitDuplicateElementKey.
    """
    kwargs = {} if width is None else {"width": width}
    st.button(
        f"⏳ {t(label_key)} — {t(f'job_status_{job.status}')}",
        key=f"_job_state_{state_key_prefix or 'shared'}_{job.id}",
        type=button_type, disabled=True, **kwargs,
    )
    if job.progress_message:
        st.progress(
            (job.progress_current or 0) / 100.0,
            # The worker's progress message is already a full sentence — don't
            # prefix it again.
            text=job.progress_message,
        )


def _job_button(session, *, label_key: str, kind: str, job_label_key: str,
                key: str, params: dict | None = None, flash_key: str | None = None,
                button_type: str = "primary", width: str | None = "stretch",
                help_key: str | None = None, preconditions: tuple = (),
                on_submit=None, config_override=None):
    """One consistent background-job button for every long-running operation.

    Behaviour (identical across the Reports, Mapping, Trends and Overview tabs):

      * while a matching job is pending/running, a disabled "⏳ label — running"
        button + progress bar is shown instead of the live button, so the click
        registers visibly and cannot double-submit;
      * on click, ``submit_job`` spawns a worker and returns immediately — the
        UI never blocks;
      * a toast (survives the rerun) plus a ``_flash`` message confirm the
        submission, and ``st.rerun()`` short-circuits the rest of the script run
        so the disabled state appears right away instead of after every tab has
        re-rendered;
      * ``preconditions`` is a tuple of (ok: bool, message: str) checks — the
        first failing one is shown and the job is not submitted. Evaluated
        BEFORE the active-job lookup: with params=None the subset match in
        _active_job_for is vacuous, so a job for ANY patient would otherwise
        render the disabled "running" state instead of the real reason
        ("select a patient first") on patient-scoped buttons.
      * ``on_submit`` runs just before the rerun. It must be a callback rather
        than code after the call: ``st.rerun()`` raises, so anything written
        after ``_job_button(...)`` in the caller never executes.

    Returns False when nothing was submitted (job already running, button not
    clicked, or a precondition failed). When a job IS submitted, ``st.rerun()``
    raises and the caller's code after this call never runs — which is why
    post-submit side effects go through ``on_submit``.
    """
    # Preconditions first: a params=None (vacuous) active-job match must not
    # mask the actual reason the button is unusable (see docstring).
    for ok, message in preconditions:
        if not ok:
            st.warning(message)
            return False

    job = _active_job_for(session, kind, params,
                          patient_id=(params or {}).get("patient_id"))
    if job is not None:
        # The button's own key doubles as the call-site scope for the disabled
        # state key, keeping both variants of one job kind unique per tab.
        _render_job_state(label_key, job, button_type=button_type, width=width,
                          state_key_prefix=key)
        return False

    kwargs = {} if width is None else {"width": width}
    if help_key:
        kwargs["help"] = t(help_key)
    clicked = st.button(t(label_key), key=key, type=button_type, **kwargs)
    if not clicked:
        return False

    submitted = submit_job(
        kind, job_label_key, params=params, config_override=config_override)
    if submitted is None:
        # Lost a race against another tab/session — the kind lock held.
        st.info(t("msg_job_already_running"))
        return False
    st.toast(t("msg_job_submitted"))
    if flash_key:
        _flash(flash_key, "info", t("msg_job_submitted"))
    if on_submit is not None:
        on_submit()
    # st.rerun() raises, so main()'s normal end-of-run session.close() never
    # runs on this path — release the DB connection here instead of leaking it
    # per click.
    session.close()
    st.rerun()


def marker_label(cname: str, unit: str | None) -> str:
    """Display label for one (canonical name, unit) measurement group.

    Appends the stored unit only when the canonical name does not already
    embed it. ``HbA1c (%)`` already says ``%``, so the old unconditional
    ``f"{cname} ({unit})"`` produced the redundant ``HbA1c (%) (%)`` — and the
    same for ``HbA1c (mmol/mol) (mmol/mol)``, ``Hämoglobin (Hb)``-style names
    where the parenthetical is an abbreviation keep their unit appended, since
    there the unit carries real information.

    Single source of truth: Overview (favorites multiselect + deviation charts),
    Trends (marker picker) and All-Values (matrix rows) all built this label
    inline and had to stay byte-identical, because the Overview favorites are
    PERSISTED as these display strings in ``Patient.favorites``.
    """
    if unit and not config.name_has_unit(cname, unit):
        return f"{cname} ({unit})"
    return cname


def marker_label_map(entries) -> dict[tuple[str, str | None], str]:
    """Return collision-free display labels for ``(canonical_name, unit)`` pairs.

    ``marker_label`` is intentionally a pure single-pair formatter. The map is
    needed when a patient has drifted rows such as ``HbA1c (%)`` with no unit
    alongside the clean ``HbA1c (%)`` / ``%`` group: both would otherwise have
    the same label and one could shadow the other in a picker or pivot.

    Existing non-colliding labels are preserved byte-for-byte (favorites rely
    on that). EVERY member of a collision receives an explicit
    stored-unit/missing-unit suffix, including the pair that would previously
    have kept the bare label. That is essential for legacy favorites: a bare
    label shared by several pairs must not silently select just one of them.
    A numeric safety net handles any remaining duplicate.
    """
    pairs = list(dict.fromkeys(entries))
    groups: dict[str, list[tuple[str, str | None]]] = {}
    for pair in pairs:
        groups.setdefault(marker_label(*pair), []).append(pair)

    labels: dict[tuple[str, str | None], str] = {}
    used: set[str] = set()
    for base, group in groups.items():
        ordered = sorted(group, key=lambda p: (p[0], p[1] is not None, p[1] or ""))
        for pair in ordered:
            cname, unit = pair
            if len(group) == 1:
                candidate = base
            elif unit is None or not str(unit).strip():
                candidate = f"{cname} — {t('label_unit_missing')}"
            else:
                # Use the stored unit for every colliding pair, even when the
                # canonical name already embeds that unit. The suffix is what
                # distinguishes this pair from a missing-unit sibling.
                candidate = f"{cname} — {t('label_unit_stored')}: {unit}"
            if candidate in used:
                n = 2
                while f"{candidate} · #{n}" in used:
                    n += 1
                candidate = f"{candidate} · #{n}"
            labels[pair] = candidate
            used.add(candidate)
    return labels


def resolve_marker_labels(stored_labels, entries) -> list[str]:
    """Resolve persisted favorite labels against the current collision map.

    Exact current labels win. If a label changed only because of collision
    handling and its legacy formatter identifies exactly one pair, migrate that
    favorite to the new label. Ambiguous legacy collisions are left for the
    user to reselect rather than guessing which measurement was intended.
    """
    pairs = list(dict.fromkeys(entries))
    labels = marker_label_map(pairs)
    current = set(labels.values())
    legacy: dict[str, list[tuple[str, str | None]]] = {}
    for pair in pairs:
        legacy.setdefault(marker_label(*pair), []).append(pair)

    resolved = []
    for stored in stored_labels or []:
        if stored in current:
            resolved.append(stored)
            continue
        candidates = legacy.get(stored, [])
        if len(candidates) == 1:
            resolved.append(labels[candidates[0]])
    return resolved


def _normalize_time_range(value, min_date, max_date):
    """Return a valid ``[start, end]`` list for the current report bounds.

    The widget's ``value=`` argument is only an initialization hint once a
    keyed slider exists, so malformed or stale state must also be written back
    to the widget key by ``_time_range_slider``.  Keeping normalization pure
    makes the edge cases testable without a Streamlit runtime.
    """
    if not min_date or not max_date:
        return None
    if min_date >= max_date:
        return [min_date, max_date]
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return [min_date, max_date]
    start, end = value
    try:
        start = min(max(start, min_date), max_date)
        end = min(max(end, min_date), max_date)
    except (TypeError, ValueError):
        return [min_date, max_date]
    if start > end:
        start, end = end, start
    return [start, end]


def _reset_time_range_state(value_key, slider_keys, value=None):
    """Clear canonical and keyed widget state when no slider can be shown."""
    st.session_state[value_key] = value
    for slider_key in slider_keys:
        st.session_state.pop(slider_key, None)
        st.session_state.pop(f"_time_range_last_{slider_key}", None)


def _time_range_value_changed(value, previous):
    """Whether a widget value differs from its last rendered snapshot.

    Comparing the raw values (rather than clamped values) is important when
    report bounds change: an unchanged old widget value must not be mistaken
    for a fresh user edit.
    """
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return True
    if not isinstance(previous, (list, tuple)) or len(previous) != 2:
        return False
    return list(value) != list(previous)


def _time_range_slider(min_date, max_date, value_key, slider_key, label):
    """Render a date range with canonical state and synchronized widget keys.

    Overview and Trends intentionally share ``value_key`` but have different
    slider keys.  All tab bodies render on every rerun, so writing the returned
    value unconditionally would let the later Trends slider overwrite an
    Overview edit.  A last-rendered snapshot distinguishes a real widget edit
    from the callback caused by programmatically synchronizing another slider.
    Chat uses a different canonical key and remains independent.

    Returns a (start_date, end_date) tuple, or (None, None) when no slider can
    be shown.  Both the canonical value and the actual keyed widget state are
    normalized/clamped, including after reports are deleted.
    """
    if not min_date or not max_date:
        _reset_time_range_state(value_key, [slider_key])
        return None, None

    if min_date >= max_date:
        # Single report (or all reports on one day): nothing to slide.  Clear
        # an old widget key so a later multi-date range cannot resurrect it.
        _reset_time_range_state(value_key, [slider_key], [min_date, max_date])
        return min_date, max_date

    last_key = f"_time_range_last_{slider_key}"
    canonical = _normalize_time_range(
        st.session_state.get(value_key), min_date, max_date)
    current_exists = slider_key in st.session_state
    current = st.session_state.get(slider_key)
    previous = st.session_state.get(last_key)
    # Callbacks run before the script and can already have updated canonical
    # from a genuine edit.  This body check also covers AppTest/frontend reruns
    # where the callback is not delivered.
    if current_exists and _time_range_value_changed(current, previous):
        canonical = _normalize_time_range(current, min_date, max_date)

    # Write BOTH the widget key and its last-rendered snapshot before creating
    # the widget.  The snapshot makes a synchronization-induced callback a
    # no-op on the next run instead of letting it overwrite the canonical value.
    # On first creation, let `value=` initialize the key; afterwards, setting
    # both `value=` and the key would only produce Streamlit's warning.
    st.session_state[value_key] = canonical
    if current_exists:
        st.session_state[slider_key] = canonical
    st.session_state[last_key] = canonical

    def _range_changed():
        current_value = st.session_state.get(slider_key)
        previous_value = st.session_state.get(last_key)
        if previous_value is None or not _time_range_value_changed(
                current_value, previous_value):
            return
        st.session_state[value_key] = _normalize_time_range(
            current_value, min_date, max_date)

    time_range = st.slider(
        label,
        min_value=min_date,
        max_value=max_date,
        format="DD.MM.YYYY",
        key=slider_key,
        on_change=_range_changed,
        **({} if current_exists else {"value": canonical}),
    )
    normalized_time_range = _normalize_time_range(
        time_range, min_date, max_date)
    # Cover a changed return value that was not visible to the callback/body
    # snapshot.  Do not write the widget key after it has rendered.
    if normalized_time_range != canonical:
        st.session_state[value_key] = normalized_time_range
        st.session_state[last_key] = normalized_time_range
    return normalized_time_range[0], normalized_time_range[1]


def load_data(session, patient_id: int | None = None):
    """Load the lists the app needs every rerun: patients, and reports.

    ``patient_id`` scopes the REPORT list to one patient. Patients themselves are
    always returned in full — the patient picker IS the identity switch (there is
    no auth), so it has to list every patient to be usable. Everything derived
    from the report list, and every other read in the app, is scoped.

    ``patient_id=None`` returns every report — used only by the admin paths and
    the tests that predate patient scoping.

    Deliberately does NOT load DataPoint/RiskFlag rows: those are by far the
    largest tables, they were fetched unfiltered (every patient) on every rerun,
    and the only consumer needed their count. Use data_point_count() for the
    total instead.
    """
    patients = session.query(Patient).all()
    q = session.query(Report)
    if patient_id is not None:
        q = q.filter(Report.patient_id == patient_id)
    reports = q.order_by(Report.report_date).all()
    return patients, reports


def data_point_count(session, patient_id: int | None = None) -> int:
    """Active data points for one patient (all patients when ``patient_id`` is None).

    A cheap COUNT, not rows. Disabled and review-quarantined rows are both
    excluded: an enabled flag alone must not make an unreviewed extraction look
    like a usable measurement. Scoped so a patient's Reports tab never shows a
    total that includes other patients' measurements.
    """
    q = (
        session.query(func.count(DataPoint.id))
        .filter(DataPoint.is_disabled == False)  # noqa: E712
        .filter(DataPoint.needs_review == False)  # noqa: E712
    )
    if patient_id is not None:
        q = q.join(Report, DataPoint.report_id == Report.id).filter(
            Report.patient_id == patient_id
        )
    return q.scalar() or 0


# R3-11: cap on historical data points per biomarker in the summary prompt.
_HISTORICAL_MAX_POINTS_PER_BIOMARKER = 12


def _collect_historical_data(session, patient_id, cutoff):
    """Collect chronically abnormal biomarkers from BEFORE the recent window (R3-11).

    The old query pulled ALL-TIME abnormal values, which both overlapped the
    recent-2-years window (duplicated context) and grew without bound for
    long-term patients. Now:
      - only biomarkers that are ALSO abnormal in the recent window qualify
        ("chronic" — a one-off old abnormality is not a long-term trend),
      - only data points strictly before `cutoff` are included (no overlap),
      - each biomarker is capped at the N most recent historical values.

    Returns the same tuple format as the recent data:
    (report_date, canonical_name, value, unit, ref_low, ref_high, is_abnormal)
    """
    measured = measurement_date()
    chronic = {
        (cname, unit)
        for cname, unit in session.query(DataPoint.canonical_name, DataPoint.unit)
        .join(Report)
        .filter(
            Report.patient_id == patient_id,
            DataPoint.value.isnot(None),
            DataPoint.is_abnormal == True,  # noqa: E712
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
            measured >= cutoff,
        )
        .distinct()
        .all()
    }
    if not chronic:
        return []

    old_dps = (
        session.query(DataPoint, measured.label("report_date"))
        .join(Report)
        .filter(
            Report.patient_id == patient_id,
            DataPoint.value.isnot(None),
            DataPoint.is_abnormal == True,  # noqa: E712
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
            measured < cutoff,
        )
        .order_by(measured.desc())
        .all()
    )

    per_biomarker = {}
    for dp, rd in old_dps:
        key = (dp.canonical_name, dp.unit)
        if key not in chronic:
            continue
        bucket = per_biomarker.setdefault(key, [])
        if len(bucket) < _HISTORICAL_MAX_POINTS_PER_BIOMARKER:
            bucket.append((rd, dp.canonical_name, dp.value, dp.unit, dp.ref_low, dp.ref_high, dp.is_abnormal))

    # Flatten, oldest first, for readability in the prompt.
    result = []
    for key in sorted(per_biomarker):
        result.extend(sorted(per_biomarker[key], key=lambda x: x[0] or datetime.min))
    return result


def _run_bulk_generation(session, p, llm, items, generate_one, upsert_field, label_key, success_key, flash_key=None):
    """Per-biomarker LLM generation loop with per-item error isolation (R3-13).

    Previously the whole loop sat in a single try/except: one hard failure
    (e.g. an LLM timeout on item 7 of 40) aborted all remaining items even
    though earlier per-item upserts had already committed. Now each item is
    isolated — failures are collected and reported, the rest still run.

    Args:
        items: list of (canonical_name, unit) tuples
        generate_one: callable(llm, item) -> str | None
        upsert_field: 'description' or 'interpretation'
        flash_key: when set, the final result message is queued via _flash()
            for the caller's fragment (whose st.rerun() would discard anything
            rendered in this run) instead of being rendered inline.

    Returns:
        (ok_count, errors) where errors is a list of "name: message" strings.
    """
    total = len(items)
    status_placeholder = st.empty()
    progress_bar = st.progress(0)
    ok_count = 0
    errors = []
    for idx, item in enumerate(items):
        cname, unit = item
        try:
            status_placeholder.info(f"{t(label_key)} ({idx + 1}/{total}): {cname}")
            result = generate_one(llm, item)
            if result:
                upsert_biomarker_info(
                    session, p.id, cname, unit=unit, **{upsert_field: result}
                )
                ok_count += 1
        except Exception as e:
            errors.append(f"{cname}: {e}")
        progress_bar.progress((idx + 1) / total)
    status_placeholder.empty()
    progress_bar.empty()
    if flash_key is not None:
        # The caller's fragment ends with st.rerun(), which discards everything
        # rendered in this run — queue the result for the next run instead.
        if not errors:
            _flash(flash_key, "success", t(success_key))
        else:
            _flash(flash_key, "warning", t("msg_bulk_partial", ok=ok_count, total=total, failed=len(errors)))
            for err in errors[:5]:
                _flash(flash_key, "info", f"⚠️ {err}")
    elif not errors:
        st.success(t(success_key))
    else:
        st.warning(t("msg_bulk_partial", ok=ok_count, total=total, failed=len(errors)))
        for err in errors[:5]:
            st.caption(f"⚠️ {err}")
    return ok_count, errors
