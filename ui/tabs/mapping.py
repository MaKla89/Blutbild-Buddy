"""Data Quality tab (moved verbatim from app.py main(), WP3f).

Renders the per-patient data review tab ("🩺 Datenqualität"): editable
measurement table, rename section, reference-range backfill, and the
data-quality check + second-pass column audit. The manual registry edit lived
here until the UX rework — reference-data maintenance moved to the Settings
tab (ui/tabs/llm_settings.py), which is where new names/units/ranges belong.

Since WP6 the long-running operations (backfill, data-quality check) are
submitted as background jobs (llm_jobs.submit_job) — the buttons no longer
block the UI; progress is tracked in the "LLM-Jobs" tab."""

import json

import pandas as pd
import streamlit as st

from analyzer import refresh_patient_risk_flags
from config import resolve_canonical
from database import (
    get_registry, get_registry_names, get_custom_biomarkers, _canonical_base,
    rename_canonical_name, add_custom_biomarker, update_biomarker_registry,
    get_data_quality_findings, apply_data_quality_finding,
    dismiss_data_quality_finding, clear_resolved_data_quality_findings,
    update_data_point, review_extraction_entry, bulk_review_extraction_entries,
    extraction_entry_series_options,
)
from translations import t
from ui import queries
from ui.helpers import _editor_revision, _flash, _job_button, _show_flash


def _unregistered_markers(names, registry: dict) -> list[str]:
    """Canonical names the extractor kept verbatim (no registry entry).

    Mirrors the extractor's own resolution tiers so a marker is flagged
    'unregistered' exactly when the pipeline could not map it: a name counts
    as registered if resolve_canonical matches it (exact canonical or alias)
    OR its base name (unit suffix in parens stripped) matches a canonical's
    base. Unknown markers have no default reference range and are invisible
    to critical-value / cross-biomarker / missing-marker risk detection, so
    surfacing them here is the recovery path (rename or add a registry row).
    """
    bases = {_canonical_base(c).lower() for c in registry}
    unregistered = []
    for name in names:
        if resolve_canonical(name, registry=registry):
            continue
        if _canonical_base(name).lower() in bases:
            continue
        unregistered.append(name)
    return unregistered


def _fmt_num(v):
    """Format a numeric bound without a trailing .0 (5.0 -> '5', 4.5 -> '4.5')."""
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f == int(f) else str(f)


def _ref_bounds(low, high) -> str:
    """Reference-range text from raw bounds ('5-10', '< 12', '> 0.5', '' if none).

    Shared by the editable mapping table and the per-finding correction form so
    a stored range renders identically in both places (and the form's prefilled
    text round-trips through ``update_data_point``'s range parser unchanged).
    """
    if low is None and high is None:
        return ""
    if low is not None and high is not None:
        return f"{_fmt_num(low)}–{_fmt_num(high)}"
    if high is not None:
        return f"< {_fmt_num(high)}"
    return f"> {_fmt_num(low)}"


def _value_text(row) -> str:
    """Editable result text, including canonical qualitative readings."""
    if getattr(row, "value", None) is not None:
        return _fmt_num(row.value)
    qualitative = getattr(row, "qualitative_value", None)
    if qualitative:
        return getattr(row, "value_raw", None) or qualitative
    return ""


def _series_caption(dp) -> str:
    """Human label for which measurement series a data point belongs to.

    A report that printed several result columns tags each value with a
    ``result_date`` and/or a printed ``column_label``. When present this tells
    the user WHICH column a flagged value came from — essential when a finding
    points at several rows of the same marker at once (e.g. the systematic
    value==reference-bound misread). Empty for the common single-column report.
    """
    label = (getattr(dp, "column_label", None) or "").strip()
    if not label and getattr(dp, "result_date", None) is not None:
        try:
            label = dp.result_date.strftime("%d.%m.%Y")
        except (AttributeError, ValueError):
            label = str(dp.result_date)
    return label


def _finding_proposal(f) -> str:
    """Human-readable summary of the machine-applicable fix a finding carries.

    Lets the user see WHAT 'Korrigieren' will actually change before clicking it."""
    try:
        params = json.loads(f.params_json) if f.params_json else {}
    except (json.JSONDecodeError, TypeError):
        params = {}
    if not isinstance(params, dict):
        params = {}

    action = f.action or ""
    if action == "set_ref_range":
        low, high = params.get("low"), params.get("high")
        unit = str(params.get("unit", "") or "").strip()
        if low is not None and high is not None:
            rng = f"{_fmt_num(low)}–{_fmt_num(high)}"
        elif high is not None:
            rng = f"< {_fmt_num(high)}"
        else:
            rng = f"> {_fmt_num(low)}"
        if unit:
            rng += f" {unit}"
        return t("proposal_set_ref_range", range=rng)
    if action == "set_unit":
        return t("proposal_set_unit", new_unit=str(params.get("unit", "") or "?"))
    if action == "disable_value":
        return t("proposal_disable_value")
    if action == "set_value":
        value = params.get("value")
        unit = str(params.get("unit", "") or "").strip()
        val = f"{_fmt_num(value)}" + (f" {unit}" if unit else "")
        return t("proposal_set_value", value=val)
    if action == "clear_ref_range":
        return t("proposal_clear_ref_range")
    if action == "swap_value_ref_range":
        low, high = params.get("low"), params.get("high")
        value = params.get("value")
        unit = str(params.get("unit", "") or "").strip()
        if low is None and high is None:
            # The auditor re-read only the measurement off the correct column and
            # did not re-state a range — a value-only fix.
            val = f"{_fmt_num(value)}" + (f" {unit}" if unit else "")
            return t("proposal_swap_value_only", value=val)
        if low is not None and high is not None:
            rng = f"{_fmt_num(low)}–{_fmt_num(high)}"
        elif high is not None:
            rng = f"< {_fmt_num(high)}"
        else:
            rng = f"> {_fmt_num(low)}"
        if unit:
            rng += f" {unit}"
        if value is None:
            # Only the range can be repaired — the displaced measurement is unknown.
            return t("proposal_swap_ref_only", range=rng)
        val = f"{_fmt_num(value)}" + (f" {unit}" if unit else "")
        return t("proposal_swap_value_ref", value=val, range=rng)
    if action == "acknowledge":
        return t("proposal_acknowledge")
    if action == "merge":
        return t("proposal_merge", target=str(params.get("target", "") or "?"))
    if action == "registry_name":
        return t("proposal_rename", proposed=str(params.get("proposed", "") or "?"))
    if action == "registry_unit":
        return t("proposal_registry_unit", proposed=str(params.get("proposed", "") or "?"))
    if action == "registry_ref_range":
        return t("proposal_registry_ref_range", range=str(params.get("proposed", "") or "?"))
    if action == "register_biomarker":
        hint = str(params.get("ref_range", "") or "").strip()
        if hint:
            return t("proposal_register_biomarker_ref",
                     name=str(f.biomarker or "?"), ref_range=hint)
        return t("proposal_register_biomarker", name=str(f.biomarker or "?"))
    return t("proposal_unknown")


_REVIEW_FILTERS = (
    "flagged", "low_confidence", "ambiguous", "audit",
    "confidence_gt_90", "confidence_gt_80",
)
_REVIEW_AMBIGUOUS_CATEGORIES = {
    "column_swap", "column_layout", "duplicate_column", "missing_column",
    "undeclared_layout", "missing_result_column", "wrong_result_column",
    "validation_error",
}


def _review_reason_label(reason) -> str:
    """Translate the stored machine key without hiding unknown future reasons."""
    if not reason:
        return ""
    key = f"review_reason_{reason}"
    label = t(key)
    return reason if label == key else label


@st.fragment
def _render_review_source(entry_id: int, report_id: int, filename: str, page_idx: int,
                          patient_id: int | None = None):
    """Render one entry's optional source page in an isolated rerun.

    The review queue can contain hundreds of entries, and every tab is rendered
    by Streamlit on a full rerun. Without this fragment, checking one source
    page rebuilds every review row and delays the relatively large image delta.
    A fragment reruns only this checkbox/image section while the expander and
    the rest of the queue stay mounted. The patient is passed through so a stale
    fragment cannot render a replacement report owned by somebody else.
    """
    if st.checkbox(t("label_show_source"), key=f"review_show_source_{entry_id}"):
        image = queries.report_page_image(
            report_id, filename, page_idx + 1, patient_id=patient_id)
        if image:
            st.image(f"data:image/jpeg;base64,{image}", use_container_width=True)
        else:
            st.caption(t("caption_finding_source_missing", page=page_idx + 1))


def _build_review_components(entries, findings, dp_results, patient_id):
    """Group review rows that refer to the same measurement or finding.

    A pending extraction entry and an older DataPoint finding can both point at
    one activated DataPoint.  Treat entries, findings and DataPoints as a small
    graph and render one connected component once.  This is important for
    multi-value findings: showing the entry queue and the old finding table
    separately would present the same measurement twice.
    """
    entry_by_id = {entry.id: entry for entry in entries}
    finding_by_id = {finding.id: finding for finding in findings}
    dp_by_id = {dp.id: dp for dp in dp_results}
    parent = {}

    def add(node):
        parent.setdefault(node, node)

    def find(node):
        add(node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left, right):
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for entry in entries:
        entry_node = ("entry", entry.id)
        add(entry_node)
        if entry.activated_data_point_id is not None:
            dp_node = ("dp", entry.activated_data_point_id)
            add(dp_node)
            union(entry_node, dp_node)

    for finding in findings:
        finding_node = ("finding", finding.id)
        add(finding_node)
        if finding.extraction_entry_id in entry_by_id:
            union(finding_node, ("entry", finding.extraction_entry_id))
        if finding.target_type != "data_point":
            continue
        # Use the ownership-checked query here as well as for rendering: stale
        # JSON ids must never connect two patients' review items.
        for dp in queries.finding_data_points(finding.id, patient_id):
            if dp.id not in dp_by_id:
                continue
            dp_node = ("dp", dp.id)
            add(dp_node)
            union(finding_node, dp_node)

    grouped = {}
    for node in list(parent):
        root = find(node)
        component = grouped.setdefault(
            root, {"entries": [], "findings": [], "dp_ids": set()})
        kind, identifier = node
        if kind == "entry":
            component["entries"].append(entry_by_id[identifier])
        elif kind == "finding":
            component["findings"].append(finding_by_id[identifier])
        else:
            component["dp_ids"].add(identifier)

    components = []
    for component in grouped.values():
        component["entries"].sort(key=lambda entry: entry.id)
        component["findings"].sort(key=lambda finding: finding.id)
        component["data_points"] = [
            dp_by_id[dp_id] for dp_id in sorted(component["dp_ids"])
            if dp_id in dp_by_id
        ]
        if component["entries"] or component["findings"]:
            components.append(component)
    return components


def _review_value_reason(value, findings) -> str:
    """Readable reason for either a staged entry or an active DataPoint."""
    reason = getattr(value, "review_reason", None)
    if reason:
        return _review_reason_label(reason)
    if findings:
        return t(f"cat_{findings[0].category}")
    return ""


def _render_review_entry_fields(entry, findings, apply_decision,
                                series_options=None):
    """Render one staged value using the review queue's detailed design."""
    if entry.original_name and entry.original_name != entry.canonical_name:
        st.caption(t("caption_finding_original", original=entry.original_name))
    page = entry.page_idx + 1 if entry.page_idx is not None else "?"
    meta = st.columns(3)
    meta[0].caption(t("caption_review_source",
                      page=page, filename=entry.filename))
    meta[1].caption(t("caption_review_series",
                      series=_series_caption(entry) or "—"))
    confidence = ("—" if entry.confidence is None
                  else f"{int(round(entry.confidence * 100))}%")
    meta[2].caption(t("caption_review_confidence", confidence=confidence))
    reason = _review_value_reason(entry, findings)
    if reason:
        st.caption(t("caption_review_reason", reason=reason))

    selected_series = entry.column_index
    series_selector = False
    structural_series_reason = entry.review_reason in {
        "duplicate_series", "duplicate_result_column", "missing_column_index",
        "invalid_column_index", "undeclared_layout", "missing_result_column",
    }
    if series_options:
        option_by_index = {option["index"]: option for option in series_options}
        # A single ordinary result column needs no repair control.  Multi-column
        # pages, invalid/missing assignments, and structural review rows do.
        series_selector = (
            len(series_options) > 1
            or entry.column_index not in option_by_index
            or structural_series_reason
        )
    if series_selector:
        option_by_index = {option["index"]: option for option in series_options}
        selectable = [None] + sorted(option_by_index)
        default_index = selectable.index(
            entry.column_index if entry.column_index in option_by_index else None
        )

        def series_label(index):
            if index is None:
                return t("label_review_series_none")
            option = option_by_index[index]
            label = option.get("column_label")
            if not label and option.get("result_date") is not None:
                label = option["result_date"].strftime("%d.%m.%Y")
            label = label or f"#{index}"
            suffix = f" (#{index})"
            if option.get("repaired"):
                suffix += f" · {t('label_review_series_recovered')}"
            return f"{label}{suffix}"

        selected_series = st.selectbox(
            t("label_review_series_column"), options=selectable,
            index=default_index, key=f"review_series_{entry.id}",
            format_func=series_label,
        )

    def series_kwargs():
        """Return a complete, validated series assignment when repair is needed."""
        if not series_selector:
            return {}
        if selected_series == entry.column_index and not structural_series_reason:
            return {}
        if selected_series is None:
            return {"column_index": None, "result_date": None, "column_label": None}
        option = {option["index"]: option for option in series_options}[selected_series]
        return {
            "column_index": option["index"],
            "result_date": option.get("result_date"),
            "column_label": option.get("column_label"),
        }

    # Keep the model's verbatim reading visible next to the parsed value. The
    # editable fields start from the parsed reading; Confirm activates the
    # extraction and Correct saves the edit through the review API.
    current_value = _value_text(entry)
    current_unit = entry.unit or ""
    current_low = _fmt_num(entry.ref_low)
    current_high = _fmt_num(entry.ref_high)
    widths = [1.5, 1.0, 1.0, 1.0, 1.0]
    headers = st.columns(widths)
    for column, label_text in zip(headers, (
        t("label_review_raw_and_parsed"), t("col_value"),
        t("col_unit"), t("col_reference_min"), t("col_reference_max"),
    )):
        column.markdown(f"**{label_text}**")
    raw_col, value_col, unit_col, low_col, high_col = st.columns(widths)
    raw_col.markdown(entry.value_raw or "—")
    raw_col.caption(t("label_review_parsed",
                      value=current_value or "—", unit=current_unit or "—"))
    new_value = value_col.text_input(
        t("col_value"), value=current_value,
        key=f"review_value_{entry.id}", label_visibility="collapsed",
        help=t("help_edit_value"))
    new_unit = unit_col.text_input(
        t("col_unit"), value=current_unit,
        key=f"review_unit_{entry.id}", label_visibility="collapsed",
        help=t("help_edit_unit"))
    new_low = low_col.text_input(
        t("col_reference_min"), value=current_low,
        key=f"review_ref_low_{entry.id}", label_visibility="collapsed",
        help=t("help_edit_reference"))
    new_high = high_col.text_input(
        t("col_reference_max"), value=current_high,
        key=f"review_ref_high_{entry.id}", label_visibility="collapsed",
        help=t("help_edit_reference"))
    printed_ref = entry.reference_raw
    if printed_ref and (entry.ref_low is None and entry.ref_high is None
                        or printed_ref != _ref_bounds(entry.ref_low, entry.ref_high)):
        low_col.caption(f"{t('label_printed_reference')}: {printed_ref}")

    confirm_col, correct_col, reject_col = st.columns(3)
    if confirm_col.button(
        t("btn_review_confirm"), key=f"review_confirm_{entry.id}",
        type="primary"):
        apply_decision(entry, "confirm", **series_kwargs())
    if correct_col.button(
        t("btn_review_correct"), key=f"review_correct_{entry.id}"):
        kwargs = {"value": new_value, "unit": new_unit, **series_kwargs()}
        if new_low.strip() != current_low:
            kwargs["ref_low"] = new_low
        if new_high.strip() != current_high:
            kwargs["ref_high"] = new_high
        apply_decision(entry, "correct", **kwargs)
    if reject_col.button(
        t("btn_review_reject"), key=f"review_reject_{entry.id}"):
        apply_decision(entry, "reject")


def _render_review_dp_fields(session, patient, dp, findings, single_dp) -> bool:
    """Render an active measurement once, with its manual correction form."""
    name = dp.canonical_name or dp.original_name or "—"
    if dp.original_name and dp.original_name != dp.canonical_name:
        st.caption(t("caption_finding_original", original=dp.original_name))
    first_finding = findings[0] if findings else None
    page = (first_finding.source_page
            if first_finding and first_finding.source_page else "?")
    meta = st.columns(3)
    meta[0].caption(t("caption_review_source", page=page, filename=dp.filename))
    meta[1].caption(t("caption_review_series",
                      series=_series_caption(dp) or "—"))
    confidence = ("—" if dp.confidence is None
                  else f"{int(round(dp.confidence * 100))}%")
    meta[2].caption(t("caption_review_confidence", confidence=confidence))
    reason = _review_value_reason(dp, findings)
    if reason:
        st.caption(t("caption_review_reason", reason=reason))

    current_value = _value_text(dp)
    current_unit = dp.unit or ""
    current_low = _fmt_num(dp.ref_low)
    current_high = _fmt_num(dp.ref_high)
    widths = [1.5, 1.0, 1.0, 1.0, 1.0]
    headers = st.columns(widths)
    for column, label_text in zip(headers, (
        t("label_review_raw_and_parsed"), t("col_value"),
        t("col_unit"), t("col_reference_min"), t("col_reference_max"),
    )):
        column.markdown(f"**{label_text}**")
    raw_col, value_col, unit_col, low_col, high_col = st.columns(widths)
    raw_col.markdown(dp.value_raw or "—")
    raw_col.caption(t("label_review_parsed",
                      value=current_value or "—", unit=current_unit or "—"))

    # Keep the established keys for the common one-finding/one-value case;
    # grouped items get a DataPoint suffix so no widget key is shared.
    if first_finding is not None:
        value_key = f"fix_val_{first_finding.id}_{dp.id}"
        unit_key = f"fix_unit_{first_finding.id}_{dp.id}"
        low_key = f"fix_ref_low_{first_finding.id}_{dp.id}"
        high_key = f"fix_ref_high_{first_finding.id}_{dp.id}"
        save_key = (f"fix_save_{first_finding.id}" if single_dp
                    else f"fix_save_{first_finding.id}_{dp.id}")
    else:
        value_key = f"review_dp_value_{dp.id}"
        unit_key = f"review_dp_unit_{dp.id}"
        low_key = f"review_dp_ref_low_{dp.id}"
        high_key = f"review_dp_ref_high_{dp.id}"
        save_key = f"review_dp_save_{dp.id}"
    new_value = value_col.text_input(
        t("col_value"), value=current_value, key=value_key,
        label_visibility="collapsed", help=t("help_edit_value"))
    new_unit = unit_col.text_input(
        t("col_unit"), value=current_unit, key=unit_key,
        label_visibility="collapsed", help=t("help_edit_unit"))
    new_low = low_col.text_input(
        t("col_reference_min"), value=current_low, key=low_key,
        label_visibility="collapsed", help=t("help_edit_reference"))
    new_high = high_col.text_input(
        t("col_reference_max"), value=current_high, key=high_key,
        label_visibility="collapsed", help=t("help_edit_reference"))
    if dp.reference_raw and (dp.ref_low is None and dp.ref_high is None
                             or dp.reference_raw != _ref_bounds(dp.ref_low, dp.ref_high)):
        low_col.caption(f"{t('label_printed_reference')}: {dp.reference_raw}")

    if not st.button(t("btn_save_finding_correction"), key=save_key):
        return False
    kwargs = {}
    if new_value.strip() != current_value:
        kwargs["value"] = new_value
    if new_unit.strip() != current_unit:
        kwargs["unit"] = new_unit
    if new_low.strip() != current_low:
        kwargs["ref_low"] = new_low
    if new_high.strip() != current_high:
        kwargs["ref_high"] = new_high
    if not kwargs:
        st.info(t("msg_finding_correction_nothing"))
        return False
    outcome = update_data_point(session, dp.id, patient.id, **kwargs)
    if outcome["status"] == "applied":
        refresh_patient_risk_flags(session, patient.id)
        _flash("finding_result", "success",
               t("msg_finding_corrections_applied", count=1, plural=""))
        return True
    if outcome["status"] == "unchanged":
        st.info(t("msg_finding_correction_nothing"))
    else:
        st.warning(t("msg_edit_rejected", name=name,
                     detail=outcome.get("detail", "")))
    return False


def _refresh_risks_after_fix(session, patient_id: int) -> None:
    """Rebuild the risk cards after accepted fixes changed measurements.

    The fix itself is already saved, so a failure here is only a warning.
    """
    try:
        refresh_patient_risk_flags(session, patient_id)
    except Exception as exc:
        session.rollback()
        _flash("review_decision", "warning",
               t("msg_review_risk_refresh_failed", detail=str(exc)))


def _finding_ids(finding) -> set[int]:
    try:
        ids = json.loads(finding.data_point_ids) if finding.data_point_ids else []
    except (json.JSONDecodeError, TypeError):
        return set()
    return {i for i in ids if isinstance(i, int)}


def _render_review_component(session, patient, component, filename_by_report,
                             apply_decision) -> bool:
    """Render one connected review item, including all of its evidence."""
    entries = component["entries"]
    findings = component["findings"]
    entry_dp_ids = {
        entry.activated_data_point_id for entry in entries
        if entry.activated_data_point_id is not None
    }
    active_dps = [dp for dp in component["data_points"]
                  if dp.id not in entry_dp_ids]
    primary_entry = entries[0] if entries else None
    primary_dp = active_dps[0] if active_dps else None
    if primary_entry is not None:
        name = primary_entry.canonical_name or primary_entry.original_name or "—"
        filename = primary_entry.filename
        page = (primary_entry.page_idx + 1
                if primary_entry.page_idx is not None else "?")
        label = t("label_review_entry", name=name, filename=filename, page=page)
        expanded = bool(findings or any(e.review_reason for e in entries))
    elif primary_dp is not None:
        name = primary_dp.canonical_name or primary_dp.original_name or "—"
        filename = primary_dp.filename
        page = (findings[0].source_page
                if findings and findings[0].source_page else "?")
        label = t("label_review_entry", name=name, filename=filename, page=page)
        expanded = True
    else:
        finding = findings[0]
        name = finding.biomarker or "—"
        filename = filename_by_report.get(finding.report_id, "—")
        page = finding.source_page or "?"
        label = t("label_review_entry", name=name, filename=filename, page=page)
        expanded = True

    changed = False
    with st.expander(label, expanded=expanded):
        for entry in entries:
            series_options = extraction_entry_series_options(
                session, entry.id, patient.id)
            _render_review_entry_fields(
                entry, findings, apply_decision, series_options=series_options)
            if len(entries) > 1:
                st.divider()
        for dp in active_dps:
            if _render_review_dp_fields(
                    session, patient, dp, findings, len(active_dps) == 1):
                changed = True
            if len(active_dps) > 1:
                st.divider()

        entry_ids = {entry.id for entry in entries}
        for finding in findings:
            st.markdown(
                f"**{t(f'cat_{finding.category}')}**: {finding.description}")
            if finding.action and finding.action != "acknowledge":
                st.caption(_finding_proposal(finding))

            # A finding wholly owned by pending entries is resolved by their
            # Confirm/Correct/Reject controls.  Findings on active rows (or on
            # an additional target) retain the old accept/dismiss workflow.
            if finding.target_type == "data_point":
                ids = _finding_ids(finding)
                independent = bool(ids - entry_dp_ids) or not ids
                if finding.extraction_entry_id in entry_ids and not ids:
                    independent = False
            else:
                independent = finding.extraction_entry_id not in entry_ids
            if not independent:
                continue
            accept_col, dismiss_col = st.columns(2)
            if (finding.action != "acknowledge"
                    and accept_col.button(t("btn_accept_finding"),
                                          key=f"accept_finding_{finding.id}")):
                outcome = apply_data_quality_finding(
                    session, finding.id, patient_id=patient.id)
                if outcome["status"] == "applied":
                    _refresh_risks_after_fix(session, patient.id)
                    _flash("finding_result", "success",
                           t("msg_finding_applied",
                             detail=outcome.get("detail", "")))
                else:
                    _flash("finding_result", "warning",
                           t("msg_finding_skipped",
                             detail=outcome.get("detail", "")))
                changed = True
            if dismiss_col.button(t("btn_dismiss_finding"),
                                  key=f"dismiss_finding_{finding.id}"):
                dismiss_data_quality_finding(
                    session, finding.id, patient_id=patient.id)
                changed = True

        # Each source page is offered once per component, even when several
        # values or findings refer to it.  The fragment keeps image loading
        # isolated from the rest of the review list.
        source_pages = {}
        for entry in entries:
            if entry.page_idx is not None and entry.filename:
                source_pages.setdefault(
                    (entry.report_id, entry.page_idx + 1, entry.filename),
                    ("entry", entry.id))
        for finding in findings:
            if finding.report_id and finding.source_page:
                filename = filename_by_report.get(finding.report_id)
                if filename:
                    source_pages.setdefault(
                        (finding.report_id, finding.source_page, filename),
                        ("finding", finding.id))
        for (report_id, page, filename), (kind, identifier) in source_pages.items():
            if len(source_pages) == 1 and len(entries) == 1 and kind == "entry":
                source_key = entries[0].id
            else:
                source_key = f"{kind}_{identifier}_{report_id}_{page}"
            if len(source_pages) > 1:
                st.caption(t("caption_finding_source_page",
                             page=page, filename=filename))
            _render_review_source(
                source_key, report_id, filename, page - 1, patient_id=patient.id)
    return changed


def _render_review_queue(session, patient, selected_report_id, patient_reports,
                         dp_results, findings):
    """Render ONE deduplicated list of manual review items."""
    _show_flash("review_decision")
    _show_flash("finding_result")
    entries = queries.review_entries(patient.id, selected_report_id)
    components = _build_review_components(
        entries, findings, dp_results, patient.id)
    review_dp_ids = {
        dp.id for component in components for dp in component["data_points"]
    }
    review_dp_ids.update(
        entry.activated_data_point_id for entry in entries
        if entry.activated_data_point_id is not None
    )
    if not components:
        st.caption(t("caption_no_review_entries"))
        return review_dp_ids

    filter_key = f"mapping_review_filters_{patient.id}_{selected_report_id}"
    if filter_key not in st.session_state:
        st.session_state[filter_key] = []
    selected_filters = st.multiselect(
        t("label_review_filters"), options=list(_REVIEW_FILTERS),
        format_func=lambda value: t(f"review_filter_{value}"), key=filter_key,
    )

    # Build duplicate-series detection across both representations of a value.
    # An entry and its activated DataPoint are one identity, not two values.
    represented_dp_ids = {
        entry.activated_data_point_id for entry in entries
        if entry.activated_data_point_id is not None
    }
    active_values = [
        dp for component in components for dp in component["data_points"]
        if dp.id not in represented_dp_ids
    ]
    all_values = list(entries) + active_values

    def series_key(value):
        return (getattr(value, "filename", None)
                or getattr(value, "report_id", None),
                value.canonical_name, value.result_date, value.column_label)

    series_counts = {}
    for value in all_values:
        key = series_key(value)
        series_counts[key] = series_counts.get(key, 0) + 1
    ambiguous_entry_ids = {
        entry.id for entry in entries if series_counts[series_key(entry)] > 1
    }
    ambiguous_dp_ids = {
        dp.id for dp in active_values if series_counts[series_key(dp)] > 1
    }

    def component_values(component):
        entry_dp_ids = {
            entry.activated_data_point_id for entry in component["entries"]
            if entry.activated_data_point_id is not None
        }
        return component["entries"] + [
            dp for dp in component["data_points"] if dp.id not in entry_dp_ids
        ]

    def matches(component) -> bool:
        if not selected_filters:
            return True
        values = component_values(component)
        confidences = [value.confidence for value in values]
        flagged = bool(component["findings"]) or any(
            getattr(value, "review_reason", None) for value in values)
        ambiguous = (
            any(finding.category in _REVIEW_AMBIGUOUS_CATEGORIES
                for finding in component["findings"])
            or any(entry.id in ambiguous_entry_ids
                   for entry in component["entries"])
            or any(dp.id in ambiguous_dp_ids
                   for dp in component["data_points"])
        )
        return any((
            "flagged" in selected_filters and flagged,
            "low_confidence" in selected_filters
            and any(confidence is not None and confidence < 0.5
                    for confidence in confidences),
            "confidence_gt_90" in selected_filters
            and any(confidence is not None and confidence > 0.9
                    for confidence in confidences),
            "confidence_gt_80" in selected_filters
            and any(confidence is not None and confidence > 0.8
                    for confidence in confidences),
            "ambiguous" in selected_filters and ambiguous,
            "audit" in selected_filters
            and any(finding.source == "verify"
                    for finding in component["findings"]),
        ))

    visible = [component for component in components if matches(component)]
    if not visible:
        st.info(t("info_no_review_matches"))
        return review_dp_ids

    clean_entries = [
        entry for component in visible for entry in component["entries"]
        if not component["findings"] and not entry.review_reason
        and entry.id not in ambiguous_entry_ids
        and entry.confidence is not None and entry.confidence >= 0.5
    ]
    if any(component["entries"] for component in visible):
        if st.button(
            t("btn_review_confirm_clean", count=len(clean_entries)),
            key=f"review_confirm_clean_{patient.id}_{selected_report_id}",
            type="secondary", disabled=not clean_entries,
        ):
            result = bulk_review_extraction_entries(
                session, [entry.id for entry in clean_entries], patient.id,
                action="confirm",
            )
            if result["applied"]:
                refresh_patient_risk_flags(session, patient.id)
                _flash("review_decision", "success",
                       t("msg_review_bulk_applied", count=result["applied"]))
            else:
                _flash("review_decision", "warning",
                       t("msg_review_bulk_skipped"))
            st.session_state._rerun_requested = True

    def apply_decision(entry, action, **kwargs):
        outcome = review_extraction_entry(
            session, entry.id, patient.id, action, **kwargs)
        if outcome["status"] == "applied":
            try:
                refresh_patient_risk_flags(session, patient.id)
            except Exception as exc:
                _flash("review_decision", "warning",
                       t("msg_review_risk_refresh_failed", detail=str(exc)))
            message_key = ("msg_review_decision_rejected" if action == "reject"
                           else "msg_review_decision_applied")
            _flash("review_decision", "success",
                   t(message_key,
                     action=t(f"review_action_{action}"),
                     name=entry.canonical_name or entry.original_name or "—"))
            st.session_state._rerun_requested = True
        else:
            st.warning(t("msg_review_decision_skipped",
                         name=entry.canonical_name or entry.original_name or "—",
                         detail=outcome.get("detail", "")))

    # Accept-all never bypasses a pending staged-entry decision.
    actionable = [
        finding for component in visible if not component["entries"]
        for finding in component["findings"]
    ]
    if actionable and st.button(t("btn_accept_all_findings"), type="secondary"):
        applied = skipped = 0
        for finding in actionable:
            if finding.action == "acknowledge":
                continue
            outcome = apply_data_quality_finding(
                session, finding.id, patient_id=patient.id)
            if outcome["status"] == "applied":
                applied += 1
            else:
                skipped += 1
        if applied:
            _refresh_risks_after_fix(session, patient.id)
        _flash("findings_accept_all",
               "success" if skipped == 0 else "info",
               t("msg_accept_all_findings", applied=applied, skipped=skipped))
        st.session_state._rerun_requested = True

    filename_by_report = {report.id: report.filename for report in patient_reports}
    any_changed = False
    for component in visible:
        if _render_review_component(
                session, patient, component, filename_by_report, apply_decision):
            any_changed = True
    if any_changed:
        st.session_state._rerun_requested = True
    return review_dp_ids


def _render_data_quality_review(session, patient):
    """Render review-run controls, never a second list of review items."""
    _show_flash("data_quality_check")
    _job_button(
        session,
        label_key="btn_data_quality_check", kind="data_quality_check",
        job_label_key="job_kind_data_quality_check", key="btn_data_quality_check",
        params={"patient_id": patient.id},
        flash_key="data_quality_check",
    )
    st.caption(t("caption_data_quality"))

    # Second-pass column audit: re-send each page image and ask only whether
    # values came from the right column. Disagreements become findings in the
    # single review list below and are never applied automatically.
    _show_flash("verify_extraction")
    _job_button(
        session,
        label_key="btn_verify_extraction", kind="verify_extraction",
        job_label_key="job_kind_verify_extraction", key="btn_verify_extraction",
        params={"patient_id": patient.id},
        flash_key="verify_extraction", button_type="secondary",
    )
    st.caption(t("caption_verify"))

    _show_flash("findings_accept_all")
    _show_flash("finding_result")
    if st.button(t("btn_clear_resolved_findings"), key="btn_clear_resolved_findings"):
        n = clear_resolved_data_quality_findings(session, patient.id)
        _flash("findings_accept_all", "info", t("msg_findings_cleared", n=n))
        st.session_state._rerun_requested = True


def render_mapping_tab(session, patient, patient_reports):
    st.subheader(t("subheader_mapping"))
    st.caption(t("caption_mapping"))

    report_by_id = {r.id: r for r in patient_reports}
    # None means all reports; every other option is a stable report ID. Do not
    # key this dictionary by date + filename: distinct reports may have the
    # same label and must not collapse into one selectbox option.
    report_options = [None] + list(report_by_id)
    report_key = "mapping_report_filter"
    if st.session_state.get(report_key) not in report_options:
        st.session_state[report_key] = None

    def _report_filter_label(report_id):
        if report_id is None:
            return t("select_all_reports")
        report = report_by_id[report_id]
        date = report.report_date.strftime("%d.%m.%Y") if report.report_date else "?"
        return f"{date} — {report.filename} (#{report.id})"

    selected_report_id = st.selectbox(
        t("select_filter_report"), options=report_options, key=report_key,
        format_func=_report_filter_label,
    )

    # One review workspace and ONE list. Pending staged entries and older
    # DataPoint findings are grouped by their shared measurement identity in
    # _render_review_queue; the controls above do not render another list.
    dp_results = queries.mapping_rows(patient.id, selected_report_id)
    all_findings = get_data_quality_findings(session, patient.id, status="pending")
    review_findings = [
        finding for finding in all_findings
        if selected_report_id is None
        or finding.report_id is None
        or finding.report_id == selected_report_id
    ]
    st.subheader(t("subheader_review_queue"))
    st.caption(t("caption_review_queue"))
    st.caption(t("caption_review_decision"))
    _render_data_quality_review(session, patient)
    review_dp_ids = _render_review_queue(
        session, patient, selected_report_id, patient_reports,
        dp_results, review_findings,
    )

    # The general editor is only for values that do not already have a review
    # item above. This prevents the same measurement appearing in two places;
    # rename/backfill still use all of the patient's DataPoints.
    all_dp_results = dp_results
    dp_results = [dp for dp in dp_results if dp.id not in review_dp_ids]
    review_entry_names = {
        row.canonical_name or row.original_name
        for row in queries.review_entries(
            patient.id, selected_report_id, status=None)
        if row.canonical_name or row.original_name
    }
    # Rename must remain reachable when a staged entry has not produced an
    # active DataPoint yet.  Include those names in the old-name options.
    unique_canonicals = sorted(
        {row.canonical_name for row in all_dp_results if row.canonical_name}
        | review_entry_names
    )

    if all_dp_results or review_entry_names:

        # Names the extraction pipeline could not map to the registry (it keeps
        # unknown names verbatim). Such markers get no default reference range
        # and are skipped by critical-value, trend, cross-biomarker and
        # missing-marker detection — so a patient can look entirely healthy
        # while an abnormal odd-named marker sits in the data. Surface them
        # with the recovery path (rename below, or add a registry row).
        registry = get_registry(session)
        custom_names = get_custom_biomarkers(session)
        unregistered = _unregistered_markers(unique_canonicals, registry)
        # Names the user added deliberately as custom biomarkers are not
        # pipeline misses — the rename section below (and the registry editor
        # in the Settings tab) already cover them, so listing them here would
        # be permanent noise.
        unregistered = [n for n in unregistered if n.lower() not in {c.lower() for c in custom_names}]
        if unregistered:
            st.warning(
                t("warning_unregistered_markers", names=", ".join(unregistered))
                + "\n\n" + t("warning_unregistered_markers_hint")
            )
            # The registry editor moved to the Settings tab in the UX rework —
            # point there instead of leaving the user guessing where it went.
            st.caption(t("warning_unregistered_registry_crossref"))

        # Column labels are resolved once, not per row: a mapping table can run
        # into the thousands of rows and each t() hits session state for the
        # language, which measurably dominates the rerun.
        c_date, c_report = t("col_date"), t("col_report")
        c_original, c_canonical = t("col_original"), t("col_canonical")
        c_value, c_unit = t("col_value"), t("col_unit")
        c_ref_min, c_ref_max = t("col_reference_min"), t("col_reference_max")
        c_registered = t("col_registered")
        c_corrected = t("col_corrected")
        c_review = t("col_review")
        c_confidence = t("col_confidence")
        badge_unregistered = t("badge_unregistered")
        badge_corrected = t("badge_corrected")
        badge_review = t("badge_review")
        unregistered_lower = {n.lower() for n in unregistered}

        mapping_rows = []
        for dp in dp_results:
            effective_date = dp.result_date or dp.report_date
            mapping_rows.append({
                c_date: (effective_date.strftime("%d.%m.%Y")
                         if effective_date else "?"),
                c_report: dp.filename,
                c_original: dp.original_name or "—",
                c_canonical: dp.canonical_name,
                # Editable cells stay plain strings: the user may type a German
                # decimal ('13,18') or a qualitative result such as 'negativ'.
                c_value: _value_text(dp),
                c_unit: dp.unit or "",
                c_ref_min: _fmt_num(dp.ref_low),
                c_ref_max: _fmt_num(dp.ref_high),
                c_registered: badge_unregistered if dp.canonical_name.lower() in unregistered_lower else "",
                c_corrected: badge_corrected if dp.is_corrected else "",
                # A quarantined row (a deterministic check could not clear it) is
                # held out of every chart/analysis until reviewed — badge it here
                # so the excluded value is not invisible (same idea as the
                # disabled ⛔ in the Detail tab).
                c_review: badge_review if dp.needs_review else "",
                # The model's own doubt, verbatim: only cells it guessed at carry
                # a confidence, so an empty cell means "not reported" (unknown),
                # NOT "read cleanly". Shown as a percent so it reads at a glance
                # beside the 🔍 badge a low value produced.
                c_confidence: ("" if dp.confidence is None
                               else f"{int(round(dp.confidence * 100))}%"),
            })
        df_mapping = pd.DataFrame(mapping_rows, columns=[
            c_date, c_report, c_original, c_canonical, c_value, c_unit,
            c_ref_min, c_ref_max, c_registered, c_corrected, c_review,
            c_confidence,
        ])

        # Editable measurement table. This is the manual counterpart to the
        # findings below: the deterministic guards and the LLM auditor can only
        # propose a fix they recognised, and a misread they missed (or got
        # wrong) had no recovery path at all — the page image showed the user
        # the evidence with nowhere to act on it.
        #
        # What is deliberately NOT editable:
        #  * original_name — the verbatim PDF spelling, and the key
        #    llm_jobs._reapply_corrections uses to find this row again after a
        #    reprocess deletes it. Editing it would silently orphan the
        #    correction.
        #  * canonical_name — a name change belongs to the rename section below,
        #    which records the old name as a registry ALIAS so the next
        #    extraction resolves to the corrected name on its own. A per-row
        #    rename has no such anchor and the next reprocess would undo it.
        # Key the editor and its snapshot by the actual rows, not by the global
        # cache token.  An unrelated database commit must not recreate the
        # widget and discard an edit in flight.  A committed edit changes the
        # row revision, so the widget is rebuilt from DB truth (normalized unit
        # spelling, the '✏️' badge, recomputed range).  A rejected edit has no
        # row change; the reset counter below explicitly rebuilds it so the
        # invalid input does not produce the same warning on every rerun.
        _revision = _editor_revision(dp_results)
        _reset_key = f"mapping_editor_reset_{patient.id}_{selected_report_id}"
        _reset = st.session_state.get(_reset_key, 0)
        editor_key = (
            f"mapping_editor_{patient.id}_{selected_report_id}_{_revision}_{_reset}"
        )
        snap_key = (
            f"mapping_snapshot_{patient.id}_{selected_report_id}_{_revision}_{_reset}"
        )
        _show_flash("mapping_edit")
        st.caption(t("caption_edit_values"))

        edited_df = st.data_editor(
            df_mapping,
            key=editor_key,
            hide_index=True,
            num_rows="fixed",
            width="stretch",
            column_config={
                c_date: st.column_config.TextColumn(disabled=True),
                c_report: st.column_config.TextColumn(disabled=True),
                c_original: st.column_config.TextColumn(disabled=True),
                c_canonical: st.column_config.TextColumn(disabled=True),
                c_value: st.column_config.TextColumn(
                    c_value, help=t("help_edit_value")),
                c_unit: st.column_config.TextColumn(
                    c_unit, help=t("help_edit_unit")),
                c_ref_min: st.column_config.TextColumn(
                    c_ref_min, help=t("help_edit_reference")),
                c_ref_max: st.column_config.TextColumn(
                    c_ref_max, help=t("help_edit_reference")),
                c_registered: st.column_config.TextColumn(disabled=True),
                c_corrected: st.column_config.TextColumn(disabled=True),
                c_review: st.column_config.TextColumn(disabled=True),
                c_confidence: st.column_config.TextColumn(disabled=True),
            },
        )

        # Snapshot of the stored cell text, keyed by position. The editor keeps
        # row order (num_rows="fixed", and mapping_rows orders by
        # canonical_name, report_date, id), so row i is dp_results[i]; diffing
        # the editor output against this snapshot yields exactly the cells the
        # user changed. Same pattern as the Detail tab's enable/disable column.
        prev = st.session_state.get(snap_key)
        if prev is None or len(prev) != len(dp_results) or any(
            p[0] != dp.id for p, dp in zip(prev, dp_results)
        ):
            st.session_state[snap_key] = [
                (dp.id, _value_text(dp), dp.unit or "",
                 _fmt_num(dp.ref_low), _fmt_num(dp.ref_high))
                for dp in dp_results
            ]
        else:
            applied = rejected = 0
            for idx, dp in enumerate(dp_results):
                row = edited_df.iloc[idx]
                _old_id, old_val, old_unit, old_low, old_high = prev[idx]
                new_val = str(row[c_value] or "").strip()
                new_unit = str(row[c_unit] or "").strip()
                new_low = str(row[c_ref_min] or "").strip()
                new_high = str(row[c_ref_max] or "").strip()
                if (new_val == old_val and new_unit == old_unit
                        and new_low == old_low and new_high == old_high):
                    continue
                kwargs = {}
                if new_val != old_val:
                    kwargs["value"] = new_val
                if new_unit != old_unit:
                    kwargs["unit"] = new_unit
                if new_low != old_low:
                    kwargs["ref_low"] = new_low
                if new_high != old_high:
                    kwargs["ref_high"] = new_high
                outcome = update_data_point(session, dp.id, patient.id, **kwargs)
                if outcome["status"] == "applied":
                    applied += 1
                elif outcome["status"] == "skipped":
                    rejected += 1
                    # No DB row changed, so the content revision cannot reset
                    # the rejected input by itself.  Bump the local reset key
                    # and queue the warning for the following run; otherwise
                    # the same invalid widget state would be rejected again on
                    # every unrelated rerun.
                    st.session_state[_reset_key] = _reset + 1
                    _flash(
                        "mapping_edit", "warning",
                        t("msg_edit_rejected", name=dp.canonical_name,
                          detail=outcome["detail"]),
                    )
                    st.session_state._rerun_requested = True
            if applied:
                # One rebuild for the whole batch: refreshing per row would
                # re-run detection N times, and the flags are derived data
                # anyway.
                refresh_patient_risk_flags(session, patient.id)
                plural = "e" if applied > 1 else ""
                _flash("mapping_edit", "success",
                       t("msg_edits_applied", count=applied, plural=plural))
                # The committed edit changes the row revision, so the rerun
                # rebuilds the editor from DB truth and the user's raw input is
                # replaced by the stored (normalized) form.
                st.session_state._rerun_requested = True

        # --- Rename section ---
        st.divider()
        st.subheader(t("subheader_rename"))
        st.caption(t("caption_rename"))

        # A successful rename sets _rerun_requested, which aborts the run and
        # discards everything rendered in it — so every outcome of the rename is
        # queued via _flash and shown on the following run.
        _show_flash("mapping_rename")

        registry_names = get_registry_names(session)
        custom_names = get_custom_biomarkers(session)
        all_canonical_options = sorted(set(registry_names + custom_names))

        col_r1, col_r2, col_r3 = st.columns([2, 2, 1])
        with col_r1:
            old_name = st.selectbox(t("select_old_name"), unique_canonicals, key="mapping_old_name")
        with col_r2:
            new_name = st.selectbox(t("select_new_name"), all_canonical_options, key="mapping_new_name_select")
        with col_r3:
            free_text = st.text_input(t("input_new_name"), key="mapping_new_name_free", placeholder=t("input_new_name_placeholder"))

        if st.button(t("btn_rename_biomarker"), type="secondary", width='stretch',
                     key="btn_rename_biomarker_action"):
            final_new_name = free_text.strip() if free_text.strip() else new_name
            data_changed = False
            if not final_new_name:
                _flash("mapping_rename", "error", t("error_no_name"))
            elif final_new_name == old_name:
                _flash("mapping_rename", "warning", t("warning_same_name"))
            elif old_name.lower() in {n.lower() for n in registry_names}:
                # Registry rename: renames the registry row (shared reference
                # data) and keeps the old name as an alias for incoming PDF
                # names. The DATA migration (this patient's data points +
                # biomarker infos) is scoped to the selected patient — other
                # patients keep their rows under the old name, which still
                # resolves via the alias, and their own Mapping tab surfaces
                # the now-unregistered name so they can decide to apply the
                # same fix themselves.
                outcome = update_biomarker_registry(session, old_name, "name",
                                                    final_new_name,
                                                    patient_id=patient.id)
                if outcome["status"] == "applied":
                    _flash("mapping_rename", "success",
                           t("msg_biomarker_renamed_scoped", old=old_name,
                             new=final_new_name))
                    data_changed = True
                else:
                    # The only remaining skip reason here is a name collision.
                    _flash("mapping_rename", "warning",
                           t("warning_rename_collision", new=final_new_name))
            else:
                # Custom biomarker without a registry row: keep the old
                # per-patient rename behavior.
                if free_text.strip() and free_text.strip().lower() not in {n.lower() for n in registry_names}:
                    if add_custom_biomarker(session, free_text.strip()):
                        _flash("mapping_rename", "success", t("msg_added_to_master", name=free_text.strip()))
                    else:
                        _flash("mapping_rename", "info", t("msg_already_in_master", name=free_text.strip()))

                count = rename_canonical_name(
                    session, patient.id, old_name, final_new_name,
                    include_entries=True)
                if count > 0:
                    plural = "e" if count > 1 else ""
                    _flash("mapping_rename", "success",
                           t("msg_biomarker_renamed", count=count, plural=plural, old=old_name, new=final_new_name))
                    data_changed = True
                else:
                    _flash("mapping_rename", "warning", t("warning_no_data_points", old=old_name))
            # Only reload the data when something actually changed: rerunning on
            # a validation error would discard the message the user needs to see.
            if data_changed:
                st.session_state._rerun_requested = True

        # --- Backfill registry defaults onto missing data points -----------
        # Applies the registry default ranges to THIS patient's historical
        # DataPoints that are still missing them. The registry read stays global
        # (reference data), the writes are scoped — writing ranges into another
        # patient's measurements would be editing their data.

        # Contextual backfill: applies registry defaults to missing data points
        # of the selected patient.
        st.divider()
        st.caption(t("caption_backfill_from_registry"))
        # Result of the previous click: queued via _flash() because the helper's
        # st.rerun() discards anything rendered in the click run.
        _show_flash("backfill_mapping")
        _job_button(
            session,
            label_key="btn_backfill_ref_ranges", kind="backfill",
            job_label_key="job_kind_backfill", key="btn_backfill_ref_ranges",
            params={"patient_id": patient.id},
            flash_key="backfill_mapping",
            button_type="secondary",
        )
