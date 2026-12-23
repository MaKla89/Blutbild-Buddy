"""Detail tab (moved verbatim from app.py main(), WP3b).

Renders the patient Detailansicht tab: report selectbox and a compact,
editable table of the report's values with an "active" checkbox per row.
"""

import pandas as pd
import streamlit as st

from analyzer import refresh_patient_risk_flags
from database import ReportArtifact, set_data_point_disabled, set_report_artifact_disabled
from translations import t, _get_lang
from ui import queries
from ui.helpers import _editor_revision, _flash, _show_flash


# Friendly label + icon per artifact category (the extractor's free-form labels).
_ARTIFACT_CATEGORY_LABELS = {
    "qualitative_result": ("🔬", "Qualitativer Befund", "Qualitative result"),
    "clinical_observation": ("👀", "Klinische Beobachtung", "Clinical observation"),
    "condition": ("🩺", "Zustand / Medikation", "Condition / medication"),
    "general_insight": ("💡", "Allgemeiner Hinweis", "General insight"),
}


def _artifact_category_label(category: str, de: bool) -> str:
    icon, de_label, en_label = _ARTIFACT_CATEGORY_LABELS.get(
        (category or "").lower(), ("📝", category, category))
    return f"{icon} {de_label if de else en_label}"


def _series_labels(dps) -> dict:
    """dp.id → display label for its result series, or {} for a single-series report.

    A report with one result column (the overwhelmingly common case) yields an
    empty dict, so the Detail table keeps its old shape. When a PDF carried
    several result columns, each measurement is tagged with its series' date
    (or column header) so the repeated marker rows can be told apart.
    """
    series = {(dp.result_date, dp.column_label) for dp in dps}
    if len(series) <= 1:
        return {}

    def base(rdate, label):
        if rdate is not None:
            return rdate.strftime("%d.%m.%Y")
        return label or "—"

    seen: dict[str, int] = {}
    label_of: dict[tuple, str] = {}
    for rdate, clabel in sorted(series, key=lambda s: (s[0] is None, s[0], s[1] or "")):
        b = base(rdate, clabel)
        n = seen.get(b, 0) + 1
        seen[b] = n
        label_of[(rdate, clabel)] = b if n == 1 else f"{b} ({n})"
    return {dp.id: label_of[(dp.result_date, dp.column_label)] for dp in dps}


def render_detail_tab(session, patient, patient_reports):
    # Confirmation for the last enable/disable toggle (queued via _flash on
    # the run where the checkbox was flipped; that run ends in st.rerun()).
    _show_flash("dp_toggle")
    _show_flash("artifact_toggle")

    if patient_reports:
        # Report IDs are the identity. Date + filename labels are not unique:
        # two reports can share both, and a label-keyed dict would silently
        # discard one of them. Keep the patient-scoped widget key and prune a
        # stale value before instantiating the widget after a report deletion
        # or patient switch.
        report_options = {r.id: r for r in reversed(patient_reports)}
        report_key = f"detail_report_{patient.id}"
        if st.session_state.get(report_key) not in report_options:
            st.session_state[report_key] = next(iter(report_options))

        def _report_label(report_id):
            report = report_options[report_id]
            date = (report.report_date.strftime("%d.%m.%Y")
                    if report.report_date else "?")
            return f"{date} — {report.filename} (#{report.id})"

        selected_report_id = st.selectbox(
            t("select_report"), options=list(report_options), key=report_key,
            format_func=_report_label,
        )
        selected_report = report_options[selected_report_id]

        all_dps_detail = queries.report_values(selected_report.id, patient_id=patient.id)

        if all_dps_detail:
            st.caption(t("caption_disabled_values"))
            # One compact table instead of ~40 stacked rows. The "active"
            # checkbox column is the only editable one; every other column
            # is read-only and row add/remove is disabled.
            # Column labels are resolved once, not per row (see mapping.py).
            c_status, c_marker, c_value = t("col_status"), t("col_marker"), t("col_value")
            c_reference, c_original, c_active = (
                t("col_reference"), t("col_original"), t("col_active"))
            # A PDF with several result columns repeats every marker once per
            # series; only then is a series column needed to tell the rows apart.
            series_labels = _series_labels(all_dps_detail)
            c_series = t("col_series") if series_labels else None

            def _detail_row(dp):
                if dp.ref_low is not None and dp.ref_high is not None:
                    ref_str = f"{dp.ref_low}–{dp.ref_high}"
                elif dp.ref_high is not None:
                    ref_str = f"< {dp.ref_high}"
                elif dp.ref_low is not None:
                    ref_str = f"> {dp.ref_low}"
                elif dp.reference_raw:
                    # A qualitative/unparseable printed reference is still
                    # useful evidence even when no numeric bounds are safe.
                    ref_str = dp.reference_raw
                else:
                    ref_str = "—"
                if dp.needs_review:
                    status = "⏳"
                    marker_name = f"⏳ {dp.canonical_name}"
                elif dp.qualitative_value and dp.reference_status != "qualitative":
                    # Without a qualitative reference there is no safe
                    # normal/abnormal comparison; do not show a green badge.
                    status = "ℹ️"
                    marker_name = (
                        f"⛔ {dp.canonical_name}" if dp.is_disabled else dp.canonical_name
                    )
                else:
                    status = "🟢" if not dp.is_abnormal else "🔴"
                    marker_name = (
                        f"⛔ {dp.canonical_name}" if dp.is_disabled else dp.canonical_name
                    )
                if dp.value is not None:
                    value_str = f"{dp.value} {dp.unit or ''}".strip()
                elif dp.value_raw:
                    # Comparison/malformed readings are quarantined with a
                    # NULL numeric value; show the reading that needs review.
                    # Qualitative readings use the same verbatim text.
                    value_str = dp.value_raw
                elif dp.qualitative_value:
                    value_str = dp.qualitative_value
                else:
                    value_str = "—"
                original = (
                    dp.original_name
                    if dp.original_name and dp.original_name != dp.canonical_name
                    else ""
                )
                row = {
                    c_status: status,
                    c_marker: marker_name,
                    c_value: value_str,
                    c_reference: ref_str,
                }
                if c_series:
                    row[c_series] = series_labels.get(dp.id, "")
                row[c_original] = original
                # Quarantined rows are read-only below and can never look
                # active merely because is_disabled is still False.
                row[c_active] = not dp.is_disabled and not dp.needs_review
                return row

            # Keep quarantined measurements visible beside the source report,
            # but do not put them in the editable active-state editor. Their
            # review verdict belongs in Mapping/staged review, not a checkbox
            # that could silently bypass the fail-closed policy.
            quarantined_detail = [dp for dp in all_dps_detail if dp.needs_review]
            dps_detail = [dp for dp in all_dps_detail if not dp.needs_review]
            if quarantined_detail:
                st.markdown(f"**{t('subheader_quarantined_values')}**")
                st.caption(t("caption_quarantined_values"))
                st.dataframe(
                    pd.DataFrame([_detail_row(dp) for dp in quarantined_detail]),
                    hide_index=True, width='stretch',
                )

            if dps_detail:
                rows = [_detail_row(dp) for dp in dps_detail]
                df = pd.DataFrame(rows)

                # Snapshot of the enabled state from the previous run.  Key both
                # widgets by a revision of THIS report's rows, not by the global
                # database cache token: an unrelated commit must not recreate the
                # editor and discard the checkbox event before the diff below.
                # A real change to any displayed row (including is_disabled)
                # changes the revision and rebuilds both widgets from DB truth.
                _revision = _editor_revision(dps_detail)
                snap_key = f"dp_snapshot_{selected_report.id}_{_revision}"
                prev_enabled = st.session_state.get(snap_key)

                editor_df = st.data_editor(
                    df,
                    key=f"dp_editor_{selected_report.id}_{_revision}",
                    hide_index=True,
                    num_rows="fixed",
                    column_config={
                        c_status: st.column_config.TextColumn(disabled=True),
                        c_marker: st.column_config.TextColumn(disabled=True),
                        c_value: st.column_config.TextColumn(disabled=True),
                        c_reference: st.column_config.TextColumn(disabled=True),
                        **({c_series: st.column_config.TextColumn(disabled=True)}
                           if c_series else {}),
                        c_original: st.column_config.TextColumn(disabled=True),
                    },
                )

                if prev_enabled is not None and len(editor_df) == len(dps_detail):
                    # Diff old vs new checkbox state. Rows are matched by position:
                    # the editor keeps row order (num_rows="fixed", no reordering),
                    # so editor row i corresponds to dps_detail[i].
                    changed = False
                    for idx, (_, row) in enumerate(editor_df.iterrows()):
                        dp = dps_detail[idx]
                        was_enabled = prev_enabled.get(dp.id)
                        if was_enabled is None:
                            continue
                        now_enabled = bool(row[c_active])
                        if was_enabled == now_enabled:
                            continue
                        updated = set_data_point_disabled(
                            session, dp.id, not now_enabled, patient_id=patient.id)
                        if updated is not None:
                            # The targeted delete inside set_data_point_disabled
                            # matches data_point_id only — flags reassigned to a
                            # different data point by _dedup_by_biomarker would
                            # survive. Rebuild this patient's flags instead.
                            refresh_patient_risk_flags(session, patient.id)
                        msg = (
                            t("msg_value_enabled")
                            if now_enabled
                            else t("msg_value_disabled")
                        )
                        _flash("dp_toggle", "success", f"{msg} ({dp.canonical_name})")
                        changed = True

                    # Update the snapshot to the new state BEFORE the rerun so
                    # the next run diffs against what was just applied.
                    st.session_state[snap_key] = {
                        dps_detail[idx].id: bool(row[c_active])
                        for idx, (_, row) in enumerate(editor_df.iterrows())
                    }
                    if changed:
                        st.session_state._rerun_requested = True
                else:
                    # First render of this report (or unexpected shape change):
                    # seed the snapshot from the DB state.
                    st.session_state[snap_key] = {
                        dp.id: not dp.is_disabled for dp in dps_detail
                    }
            elif not quarantined_detail:
                st.info(t("info_no_data_points"))
        else:
            st.info(t("info_no_data_points"))

        # ── Report artifacts: qualitative / narrative findings from the text ──
        # A bullet list, one checkbox per artifact. Disabling an artifact
        # excludes it from every LLM analysis (summary, risk, chat) — the same
        # rule as disabling a measurement. A staged artifact is also excluded
        # until this checkbox explicitly activates it. The checkbox's own widget
        # state is the source of truth for the toggle; a mismatch against the
        # effective DB state means the user flipped it this run.
        st.divider()
        st.markdown(f"**{t('subheader_report_artifacts')}**")
        st.caption(t("caption_report_artifacts"))
        artifacts_detail = (
            session.query(ReportArtifact)
            .filter(ReportArtifact.report_id == selected_report.id)
            .order_by(ReportArtifact.id)
            .all()
        )
        if artifacts_detail:
            de = _get_lang() == "de"
            changed_artifacts = False
            for art in artifacts_detail:
                col_cb, col_txt = st.columns([1, 12])
                is_active = not art.is_disabled and not art.needs_review
                now_enabled = col_cb.checkbox(
                    t("col_active"), value=is_active,
                    key=f"art_active_{art.id}", label_visibility="collapsed",
                )
                label = _artifact_category_label(art.category, de)
                body = f"**{label}:** {art.text}"
                prov = []
                if art.source_excerpt:
                    prov.append(
                        f'{("Quelle" if de else "Source")}: "{art.source_excerpt}"')
                if art.source_page:
                    prov.append(f'{("Seite" if de else "page")} {art.source_page}')
                if prov:
                    body += f"\n\n:grey[{' · '.join(prov)}]"
                if art.is_disabled:
                    body = f"⛔ {body}"
                elif art.needs_review:
                    body = f"⏳ {body} — {t('artifact_review_pending')}"
                col_txt.markdown(body)
                if now_enabled != is_active:
                    # Checkbox disagrees with the effective stored state → user
                    # toggled it. Enabling also clears a staged review quarantine.
                    updated = set_report_artifact_disabled(
                        session, art.id, not now_enabled, patient_id=patient.id)
                    if updated is not None:
                        refresh_patient_risk_flags(session, patient.id)
                    msg = t("msg_artifact_enabled") if now_enabled else t("msg_artifact_disabled")
                    _flash("artifact_toggle", "success", f"{msg} ({label})")
                    changed_artifacts = True
            if changed_artifacts:
                st.session_state._rerun_requested = True
        else:
            st.info(t("info_no_artifacts"))
    else:
        st.info(t("info_no_reports"))
