"""Patients management tab (moved verbatim from app.py, WP2).

Renders the Patients tab: patient list with report/value counts, rename,
merge, profile editing, and full deletion.

This tab is deliberately the ONE place that is not scoped to the selected
patient for its administrative actions: it has to see every patient to rename,
merge or delete them. Those actions use explicit, confirmed pickers and never
show another patient's measurements, reports or job history. The profile form
is the exception: it follows the app's global patient selection so its values
and saves have the same patient scope as the rest of the app. Deleting a patient
destroys their data, so it goes through a confirmation dialog that names the
blast radius (see database.delete_patient for what that covers).
"""

from datetime import datetime

import pandas as pd
import streamlit as st
from sqlalchemy import func

from database import (
    Report, DataPoint, rename_patient, merge_patients, delete_patient,
    get_session, update_patient_profile, create_patient,
)
from translations import t, _get_lang
from ui.helpers import _flash, _show_flash


def render_patients_tab(session, patients, selected_patient=None):
    """Render the Patients management tab.

    The profile form follows the app's selected patient so changing the global
    patient selector also changes the demographics being viewed and saved.
    The optional picker fallback keeps this tab usable by direct callers that
    do not provide a global selection.
    """
    st.subheader(t("subheader_patients_manage"))
    st.caption(t("caption_patients_manage"))

    # ── Create patient section ───────────────────────────────────────────────
    # This is the ONLY entry point for new patients: since uploads became
    # patient-scoped (an upload needs a selected patient, and extraction files
    # reports under the uploader and ignores the name on the PDF), nothing
    # creates a patient implicitly anymore. Without this form a fresh database
    # could never get a first patient — the Reports tab refuses uploads
    # without one. It therefore renders BEFORE the "no patients" early exit.
    _show_flash("patient_create")
    st.markdown(f"➕ **{t('subheader_create_patient')}**")
    st.caption(t("caption_create_patient"))
    col_new1, col_new2 = st.columns([3, 1])
    with col_new1:
        new_patient_name = st.text_input(
            t("label_new_patient_name"),
            key="_new_patient_name_input",
            placeholder=t("placeholder_new_patient_name"),
            label_visibility="collapsed",
        )
    with col_new2:
        st.write("")  # align the button with the input baseline
        if st.button(t("btn_create_patient"), type="primary",
                     width="stretch", key="btn_create_patient_action"):
            name = (new_patient_name or "").strip()
            if not name:
                st.error(t("error_create_patient_empty"))
            else:
                _, status = create_patient(session, name)
                if status == "created":
                    # The patient list, the top picker and has_patient all come
                    # from the data loaded before this run — reload via the
                    # app-level rerun and show the result on the next run
                    # (st.rerun() discards anything rendered in this one).
                    _flash("patient_create", "success",
                           t("msg_patient_created", name=name))
                    st.session_state._rerun_requested = True
                elif status == "duplicate":
                    st.error(t("msg_rename_duplicate", name=name))
                elif status == "empty":
                    st.error(t("error_create_patient_empty"))

    if not patients:
        st.info(t("msg_no_patients"))
        return

    # Patient list with rename and merge options
    _plural = "" if len(patients) == 1 else ("e" if _get_lang() == "de" else "s")
    st.markdown(f"**{t('heading_patients_list', n=len(patients), plural=_plural)}**")

    # Every picker below selects a patient ID and only DISPLAYS the name:
    # names are not unique in older databases, and a name-keyed dict silently
    # collapsed two same-named patients into one entry (rename/merge/delete
    # then hit whichever row the name resolved to). A name shared by several
    # patients is shown with its id so the entries stay distinguishable.
    _name_counts: dict[str, int] = {}
    for p in patients:
        _name_counts[p.name] = _name_counts.get(p.name, 0) + 1
    patient_options = {
        p.id: (p.name if _name_counts[p.name] == 1 else f"{p.name} (#{p.id})")
        for p in patients
    }
    patient_names = {p.id: p.name for p in patients}
    current_options = list(patient_options.keys())

    # Table-style display of patients.
    # Two grouped queries for all per-patient counts (was N+1: two queries per
    # patient).
    report_counts = dict(
        session.query(Report.patient_id, func.count(Report.id))
        .group_by(Report.patient_id)
        .all()
    )
    dp_counts = dict(
        session.query(Report.patient_id, func.count(DataPoint.id))
        .join(Report)
        .group_by(Report.patient_id)
        .all()
    )
    patient_rows = []
    for p in patients:
        report_count = report_counts.get(p.id, 0)
        dp_count = dp_counts.get(p.id, 0)
        patient_rows.append({
            "name": p.name,
            "reports": report_count,
            "values": dp_count,
            "patient_id": p.id,
        })

    df_patients = pd.DataFrame(patient_rows)
    st.dataframe(
        df_patients.drop(columns=["patient_id"], errors="ignore"),
        column_config={
            "name": st.column_config.TextColumn(t("select_patient")),
            "reports": st.column_config.NumberColumn(t("metric_reports"), format="%d"),
            "values": st.column_config.NumberColumn(t("col_biomarker_count"), format="%d"),
        },
        hide_index=True,
        width='stretch',
    )

    # Rename patient section
    st.divider()
    st.markdown(f"✏️ **{t('rename_patient')}**")

    # The rename below sets _rerun_requested, which aborts this run and discards
    # anything rendered in it — so its result is queued via _flash and shown here
    # on the following run.
    _show_flash("patient_rename")

    col_rename1, col_rename2 = st.columns(2)
    with col_rename1:
        rename_id = st.selectbox(
            t("select_patient"),
            options=current_options,
            format_func=patient_options.get,
            key="_rename_patient_select",
        )
    selected_for_rename = patient_names[rename_id]
    with col_rename2:
        # Keyed per patient (like the profile fields below): with a fixed key,
        # Streamlit keeps the session-state value once the widget exists and
        # ignores `value=`, so switching the rename picker from A to B left A's
        # name in the box — renaming B to A's name on the next click.
        new_name = st.text_input(t("rename_patient"), value=selected_for_rename,
                                 key=f"rename_patient_input_{rename_id}")

    if st.button(t("rename_patient"), type="secondary", width='stretch', key="btn_rename_patient_action"):
        if new_name != selected_for_rename and not (new_name or "").strip():
            _flash("patient_rename", "error", t("error_create_patient_empty"))
        elif new_name and new_name != selected_for_rename:
            outcome = rename_patient(session, rename_id, new_name)
            if outcome == "renamed":
                _flash("patient_rename", "success", t("msg_renamed", old=selected_for_rename, new=new_name))
                st.session_state._rerun_requested = True
            elif outcome == "duplicate":
                _flash("patient_rename", "error", t("msg_rename_duplicate", name=new_name))
            elif outcome == "empty":
                _flash("patient_rename", "error", t("error_create_patient_empty"))
            else:
                _flash("patient_rename", "error", t("msg_rename_error"))
        elif new_name == selected_for_rename:
            _flash("patient_rename", "info", t("warning_same_name"))

    # Patient profile section (demographics + clinical context).
    # Feeds the LLM prompts: reference ranges are age/sex dependent and
    # known conditions/medication change how values must be interpreted.
    st.divider()
    st.markdown(f"🧑 **{t('subheader_patient_profile')}**")
    st.caption(t("caption_patient_profile"))

    selected_id = getattr(selected_patient, "id", None)
    if selected_id in patient_names:
        profile_patient = next(p for p in patients if p.id == selected_id)
    else:
        # Direct callers without the global selection still get an explicit
        # patient picker; the normal app path always uses the selection above.
        profile_id = st.selectbox(
            t("select_patient"),
            options=current_options,
            format_func=patient_options.get,
            key="_profile_patient_select",
        )
        profile_patient = next(p for p in patients if p.id == profile_id)
    st.caption(t("caption_profile_patient", name=profile_patient.name))

    _SEX_OPTIONS = ["", "f", "m", "d"]
    _SEX_LABELS = {
        "": t("sex_none"), "f": t("sex_female"),
        "m": t("sex_male"), "d": t("sex_diverse"),
    }
    col_p1, col_p2 = st.columns(2)
    with col_p1:
        birth_val = st.date_input(
            t("label_birth_date"),
            value=profile_patient.birth_date.date() if profile_patient.birth_date else None,
            # Streamlit's date_input defaults min_value to today-10y — patients
            # older than 10 would be unselectable ("Date set outside allowed
            # range"). Set an explicit lower bound.
            min_value=datetime(1900, 1, 1).date(),
            max_value=datetime.now().date(),
            key=f"_profile_birth_{profile_patient.id}",
        )
    with col_p2:
        sex_val = st.selectbox(
            t("label_sex"),
            options=_SEX_OPTIONS,
            format_func=lambda s: _SEX_LABELS[s],
            index=_SEX_OPTIONS.index(profile_patient.sex or ""),
            key=f"_profile_sex_{profile_patient.id}",
        )
    col_p3, col_p4 = st.columns(2)
    weight_key = f"_profile_weight_{profile_patient.id}"
    height_key = f"_profile_height_{profile_patient.id}"
    # Initialise keyed optional numbers once. The constant value=None is
    # intentional: it preserves a blank state instead of letting Streamlit
    # substitute the minimum (or restore the stored value) on the next rerun.
    if weight_key not in st.session_state:
        st.session_state[weight_key] = profile_patient.weight
    if height_key not in st.session_state:
        st.session_state[height_key] = profile_patient.height
    with col_p3:
        weight_val = st.number_input(
            t("label_weight"),
            min_value=0.0,
            max_value=500.0,
            value=None,
            step=0.1,
            format="%.1f",
            key=weight_key,
        )
    with col_p4:
        height_val = st.number_input(
            t("label_height"),
            min_value=0.0,
            max_value=300.0,
            value=None,
            step=0.1,
            format="%.1f",
            key=height_key,
        )
    context_val = st.text_area(
        t("label_clinical_context"),
        value=profile_patient.clinical_context or "",
        placeholder=t("placeholder_clinical_context"),
        height=80,
        key=f"_profile_context_{profile_patient.id}",
    )
    if st.button(t("btn_save"), type="secondary",
                 width='stretch', key="btn_profile_save"):
        update_patient_profile(
            session,
            profile_patient.id,
            birth_date=datetime.combine(birth_val, datetime.min.time()) if birth_val else None,
            sex=sex_val,
            clinical_context=context_val,
            weight=weight_val,
            height=height_val,
        )
        st.success(t("msg_profile_updated"))

    # Merge patients section
    st.divider()
    st.markdown(f"🔗 **{t('subheader_merge_patients')}**")
    st.warning(t("warning_confirm_merge"))

    col_merge1, col_merge2 = st.columns(2)
    with col_merge1:
        default_source = 0
        if "_merge_source" in st.session_state:
            saved_source = st.session_state._merge_source
            if saved_source in patient_options:
                default_source = current_options.index(saved_source)
        source_id = st.selectbox(
            t("select_source_patient"),
            options=current_options,
            format_func=patient_options.get,
            index=default_source,
            key="_merge_source",
        )
    with col_merge2:
        default_target = 1 if len(current_options) > 1 else 0
        if "_merge_target" in st.session_state:
            saved_target = st.session_state._merge_target
            if saved_target in patient_options:
                default_target = current_options.index(saved_target)
            elif default_target >= len(current_options):
                default_target = len(current_options) - 1
        target_id = st.selectbox(
            t("select_target_patient"),
            options=current_options,
            format_func=patient_options.get,
            index=default_target,
            key="_merge_target",
        )

    @st.dialog(t("dialog_confirm_merge_title"), width="medium")
    def _confirm_merge():
        st.markdown(
            t(
                "dialog_confirm_merge_text",
                source=patient_options[source_id],
                target=patient_options[target_id],
            )
        )
        col_c1, col_c2 = st.columns([1, 1])
        with col_c1:
            if st.button(t("btn_cancel"), key="dlg_merge_cancel", width='stretch'):
                st.rerun()
        with col_c2:
            if st.button(t("btn_confirm_merge"), type="secondary", key="dlg_merge_confirm", width='stretch'):
                # The dialog re-runs independently of main(), so it owns its
                # own DB session (same pattern as the long-op fragments).
                with get_session() as op_session:
                    result = merge_patients(op_session, source_id, target_id)
                if "error" in result:
                    if result["error"] == "active_jobs":
                        message = t("error_patient_active_jobs", n=result["active_jobs"])
                    else:
                        message = result["error"]
                    st.session_state._flash_merge = ("error", message)
                else:
                    st.session_state._flash_merge = (
                        "success",
                        t("msg_merge_success", reports=result["reports_moved"], dps=result["dps_moved"]),
                    )
                    # Clear merge selections so they reset on rerun
                    for key in ["_merge_source", "_merge_target"]:
                        if key in st.session_state:
                            del st.session_state[key]
                st.rerun()

    if st.button(t("btn_confirm_merge"), type="secondary", width='stretch', key="btn_merge_patients_action"):
        if source_id == target_id:
            st.error(t("error_merge_same_patient"))
        else:
            _confirm_merge()

    # Result toast: rendered on the run AFTER the dialog's st.rerun(), at the
    # bottom of the page. No _rerun_requested needed — the app-scope rerun
    # already reloaded all data.
    if _merge_msg := st.session_state.pop("_flash_merge", None):
        getattr(st, _merge_msg[0])(_merge_msg[1])

    # ── Delete patient section ───────────────────────────────────────────────
    # The destructive counterpart to merge: merge re-homes a patient's data onto
    # another patient, this destroys it. Because a patient's reports are medical
    # data, the dialog spells out the blast radius (report/value/chat counts) and
    # asks for the patient's name to be typed back before deleting — a selectbox
    # alone is one mis-click away from an irreversible loss.
    st.divider()
    st.markdown(f"🗑️ **{t('subheader_delete_patient')}**")
    st.warning(t("warning_delete_patient"))

    _show_flash("patient_delete")

    col_del1, col_del2 = st.columns([3, 1])
    with col_del1:
        delete_id = st.selectbox(
            t("select_patient"),
            options=current_options,
            format_func=patient_options.get,
            key="_delete_patient_select",
        )

    @st.dialog(t("dialog_confirm_delete_patient_title"), width="medium")
    def _confirm_delete_patient(patient_id: int):
        patient_name = patient_names[patient_id]
        st.markdown(
            t("dialog_confirm_delete_patient_text",
              name=patient_name,
              reports=report_counts.get(patient_id, 0),
              values=dp_counts.get(patient_id, 0))
        )
        st.caption(t("dialog_delete_patient_scope"))
        delete_files = st.checkbox(t("label_delete_pdf_files"), value=False,
                                   key="dlg_delete_patient_files")
        confirm_text = st.text_input(t("label_confirm_patient_name"),
                                     key="dlg_delete_patient_confirm_text",
                                     placeholder=patient_name)
        col_c1, col_c2 = st.columns([1, 1])
        with col_c1:
            if st.button(t("btn_cancel"), key="dlg_del_patient_cancel", width="stretch"):
                st.rerun()
        with col_c2:
            if st.button(t("btn_confirm_delete_patient"), type="secondary",
                         key="dlg_del_patient_confirm", width="stretch"):
                if confirm_text.strip() != patient_name:
                    # Stay in the dialog: the user needs to see why nothing happened.
                    st.error(t("error_confirm_name_mismatch"))
                    return
                with get_session() as op_session:
                    result = delete_patient(op_session, patient_id,
                                            delete_pdf_files=delete_files)
                if "error" in result:
                    if result["error"] == "active_jobs":
                        message = t("error_patient_active_jobs", n=result["active_jobs"])
                    else:
                        message = result["error"]
                    _flash("patient_delete", "error", message)
                else:
                    # The deleted patient may be the one currently selected — drop
                    # the picker state so the next rerun re-defaults instead of
                    # holding a stale Patient object.
                    selected = st.session_state.get("_selected_patient")
                    if selected is not None and getattr(selected, "id", None) == patient_id:
                        del st.session_state._selected_patient
                    _flash("patient_delete", "success",
                           t("msg_patient_deleted", name=patient_name,
                             reports=result["reports"], values=result["data_points"],
                             pdfs=result["pdf_files_deleted"]))
                    # Every picker on this tab holds a patient id in its widget
                    # state — the deleted id is no longer among their options,
                    # which leaves a stale selection at best and raises
                    # StreamlitAPIException at worst. Drop them all so each
                    # selectbox re-defaults on the next run (the per-patient
                    # rename/profile field keys are keyed by id and simply
                    # become unreachable, like the patient itself).
                    for key in ("_delete_patient_select",
                                "dlg_delete_patient_confirm_text",
                                "_rename_patient_select",
                                "_profile_patient_select",
                                "_merge_source", "_merge_target"):
                        st.session_state.pop(key, None)
                st.rerun()

    with col_del2:
        if st.button(t("btn_delete_patient"), type="secondary", width="stretch",
                     key="btn_delete_patient_action"):
            _confirm_delete_patient(delete_id)

    if _del_msg := st.session_state.pop("_flash_patient_delete", None):
        getattr(st, _del_msg[0])(_del_msg[1])
