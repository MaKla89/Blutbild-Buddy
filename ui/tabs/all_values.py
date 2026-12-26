"""Alle Werte tab (moved verbatim from app.py main(), WP3e).

Renders the patient "Alle Werte" tab: the biomarker x report-date pivot matrix
with out-of-range / disabled highlighting, plus the xlsx export button.
"""

import io
from datetime import datetime

import pandas as pd
import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import PatternFill, Alignment
from openpyxl.utils import get_column_letter

from translations import t
from ui import queries


@st.cache_data(show_spinner=False)
def _build_xlsx_bytes(df_pivot: pd.DataFrame, date_list: list, marker_col_label: str,
                      sheet_title: str, cell_meta: dict,
                      ref_min_label: str, ref_max_label: str) -> bytes:
    """Build the styled XLSX workbook for the all-values matrix.

    ``cell_meta`` maps ``(row_offset, date_label)`` to
    ``(ref_low, ref_high, is_disabled, is_abnormal_text)`` for the exact
    measurement in that cell; the last one marks an abnormal result without a
    number. Reference bounds therefore never get borrowed from another date or
    from a duplicate measurement in the same cell.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]  # Excel sheet-name limit

    headers = [marker_col_label, ref_min_label, ref_max_label] + date_list
    for col_idx, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.alignment = Alignment(horizontal="center")

    dark_red_fill = PatternFill(start_color="C0392B", end_color="C0392B", fill_type="solid")
    dark_blue_fill = PatternFill(start_color="2471A3", end_color="2471A3", fill_type="solid")
    yellow_fill = PatternFill(start_color="F1C40F", end_color="F1C40F", fill_type="solid")
    white_font_alignment = Alignment(horizontal="center", vertical="center")

    for row_offset, row_data in enumerate(df_pivot.to_dict("records")):
        row_idx = row_offset + 2
        marker_value = row_data[marker_col_label]
        ref_low = row_data.get(ref_min_label)
        ref_high = row_data.get(ref_max_label)

        marker_cell = ws.cell(row=row_idx, column=1, value=marker_value)
        # Text read from a report must never become a formula.
        marker_cell.data_type = "s"
        marker_cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.cell(row=row_idx, column=2,
                value=ref_low if ref_low is not None else "").alignment = white_font_alignment
        ws.cell(row=row_idx, column=3,
                value=ref_high if ref_high is not None else "").alignment = white_font_alignment

        for col_idx, date_str in enumerate(date_list, 4):
            val = row_data.get(date_str, "—")
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            if isinstance(val, str):
                cell.data_type = "s"
            cell.alignment = white_font_alignment
            meta = cell_meta.get((row_offset, date_str))
            if val == "—" or meta is None:
                continue
            cell_ref_low, cell_ref_high, is_disabled, is_abnormal_text = meta
            if is_disabled:
                cell.fill = yellow_fill
                continue
            if is_abnormal_text:
                cell.fill = dark_red_fill
                continue
            try:
                num_val = float(val)
                if cell_ref_high is not None and num_val > float(cell_ref_high):
                    cell.fill = dark_red_fill
                elif cell_ref_low is not None and num_val < float(cell_ref_low):
                    cell.fill = dark_blue_fill
            except (ValueError, TypeError):
                pass

    ws.column_dimensions["A"].width = 30
    for col_letter in ["B", "C"]:
        ws.column_dimensions[col_letter].width = 14
    for col_idx in range(4, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col_idx)].width = 14

    xlsx_buffer = io.BytesIO()
    wb.save(xlsx_buffer)
    return xlsx_buffer.getvalue()


def render_all_values_tab(session, patient, patient_reports):
    st.subheader(t("subheader_all_values"))
    st.caption(t("caption_all_values"))

    if patient_reports:
        # Disabled measurements remain visible with a yellow highlight. The
        # query keys every value by its DataPoint id, so duplicate readings in
        # one report series remain separate rather than overwriting each other.
        all_entries = queries.biomarkers(
            patient.id, include_disabled=True, numeric_only=False)
        lookup, disabled_lookup, ref_lookup, columns, col_labels = (
            queries.measurement_matrix(patient.id)
        )
        date_list = [col_labels[c] for c in columns]

        if all_entries and columns:
            from ui.helpers import marker_label_map

            label_by_pair = marker_label_map(all_entries)
            c_marker = t("col_marker")
            c_ref_min, c_ref_max = t("col_reference_min"), t("col_reference_max")

            # Group full measurement keys by marker and matrix column. Each
            # list is ordered by DataPoint id; occurrence N becomes pivot row N
            # when a cell contains duplicates.
            cells_by_group: dict[tuple, dict[tuple, list[tuple]]] = {}
            for key in lookup:
                cname, unit, col_key, _dp_id = key
                cells_by_group.setdefault((cname, unit), {}).setdefault(
                    col_key, []).append(key)
            for cells in cells_by_group.values():
                for keys in cells.values():
                    keys.sort(key=lambda key: key[3])

            pivot_rows = []
            # (row offset, date label) -> (own ref low, own ref high, disabled,
            # abnormal text result)
            cell_meta: dict[tuple[int, str], tuple] = {}
            used_labels: set[str] = set()
            for cname, unit in all_entries:
                cells = cells_by_group.get((cname, unit), {})
                if not cells:
                    continue
                occurrences = max(len(keys) for keys in cells.values())
                base_label = label_by_pair[(cname, unit)]
                for occurrence in range(occurrences):
                    label = base_label
                    if occurrences > 1:
                        label = f"{base_label} · #{occurrence + 1}"
                    if label in used_labels:
                        n = 2
                        while f"{label} · #{n}" in used_labels:
                            n += 1
                        label = f"{label} · #{n}"
                    used_labels.add(label)

                    row_offset = len(pivot_rows)
                    row = {c_marker: label, c_ref_min: None, c_ref_max: None}
                    row_refs = set()
                    for col_key in columns:
                        col_label = col_labels[col_key]
                        keys = cells.get(col_key, [])
                        if occurrence >= len(keys):
                            row[col_label] = "—"
                            continue
                        key = keys[occurrence]
                        row[col_label] = lookup[key]
                        low, high = ref_lookup[key]
                        row_refs.add((low, high))
                        cell_meta[(row_offset, col_label)] = (
                            low, high, bool(disabled_lookup[key]),
                            getattr(lookup[key], "is_abnormal", False),
                        )

                    # A single range can be shown in the two summary columns.
                    # If historical ranges differ, leave them blank; the exact
                    # per-cell ranges still drive highlighting and XLSX export.
                    if len(row_refs) == 1:
                        row[c_ref_min], row[c_ref_max] = next(iter(row_refs))
                    pivot_rows.append(row)

            if not pivot_rows:
                st.info(t("info_no_biomarker_data"))
                return
            df_pivot = pd.DataFrame(pivot_rows)
            display_df = df_pivot.set_index(c_marker).reset_index()
            for col in display_df.columns:
                display_df[col] = display_df[col].apply(
                    lambda x: str(x) if pd.notna(x) else "")

            def highlight_out_of_range(row, **kwargs):
                """Color each cell using that measurement's own bounds."""
                from pandas import Series
                styles = Series(["text-align: center"] * len(row), index=row.index)
                row_offset = row.name
                for col in date_list:
                    val = row[col]
                    if val in ("", "—") or pd.isna(val):
                        continue
                    meta = cell_meta.get((row_offset, col))
                    if meta is None:
                        continue
                    ref_low, ref_high, is_disabled, is_abnormal_text = meta
                    if is_disabled:
                        styles[col] = (
                            "text-align: center; background-color: #f1c40f; "
                            "color: #1a1a1a"
                        )
                        continue
                    if is_abnormal_text:
                        styles[col] = (
                            "text-align: center; background-color: #c0392b; "
                            "color: #ffffff"
                        )
                        continue
                    try:
                        num_val = float(val)
                        if ref_high is not None and num_val > float(ref_high):
                            styles[col] = (
                                "text-align: center; background-color: #c0392b; "
                                "color: #ffffff"
                            )
                        elif ref_low is not None and num_val < float(ref_low):
                            styles[col] = (
                                "text-align: center; background-color: #2471a3; "
                                "color: #ffffff"
                            )
                    except (ValueError, TypeError):
                        pass
                return styles

            styled_df = display_df.style.apply(highlight_out_of_range, axis=1)
            table_height = max(300, len(df_pivot) * 45 + 60)
            st.dataframe(styled_df, width="stretch", hide_index=True, height=table_height)

            col_export, _ = st.columns([1, 3])
            with col_export:
                xlsx_bytes = _build_xlsx_bytes(
                    df_pivot, date_list, t("col_marker"), t("sheet_all_values"),
                    cell_meta, t("col_reference_min"), t("col_reference_max"),
                )
                filename = (
                    f"{patient.name.replace(', ', '_')}_alle_werte_"
                    f"{datetime.now().strftime('%Y%m%d')}.xlsx"
                )
                st.download_button(
                    label=t("btn_export_csv"),
                    data=xlsx_bytes,
                    file_name=filename,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    type="secondary",
                    width="stretch",
                    key=f"download_xlsx_{patient.id}",
                    help=t("help_export_xlsx"),
                )
        else:
            st.info(t("info_no_biomarker_data"))
    else:
        st.info(t("info_no_reports"))
