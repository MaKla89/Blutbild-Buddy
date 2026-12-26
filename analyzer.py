from datetime import datetime, timedelta

from sqlalchemy.orm import Session as SASession

from sqlalchemy import func

from config import RISK_CONFIG, _norm_unit, get_critical_direction
from database import (
    Patient, Report, DataPoint, RiskFlag, ReportArtifact, measurement_date,
    normalize_canonical_name, patient_profile_dict,
)
from translations import t


def _measured_at():
    """Compatibility wrapper around the shared measurement-date expression."""
    return measurement_date()


def _series_key(dp: DataPoint):
    """Return the identity of one result column/series within a report.

    ``result_date`` and ``column_label`` are used by older reports, while
    ``column_index`` is the stable identity written by the structured
    extractor.  All three are part of the key: two parallel columns in one
    report are not successive measurements of one chronological series.
    """
    label = (dp.column_label or "").strip().lower() or None
    return (dp.result_date, label, dp.column_index)


def _row_dp(row):
    """Accept both SQLAlchemy query rows and plain DataPoint objects."""
    return row.DataPoint if hasattr(row, "DataPoint") else row


def _row_date(row):
    if hasattr(row, "report_date"):
        return row.report_date
    dp = _row_dp(row)
    report = getattr(dp, "report", None)
    return dp.result_date or (report.report_date if report is not None else None)


def _chronological_series(rows: list) -> list[list]:
    """Split analyzer rows into series safe for chronological arithmetic.

    A series must have one row per report, a known measurement date for every
    row, and strictly increasing dates.  In particular, parallel result columns
    in one report and duplicate rows with the same series key are omitted
    rather than being silently turned into a fabricated trend.
    """
    groups: dict[object, list] = {}
    for row in rows:
        dp = _row_dp(row)
        groups.setdefault(_series_key(dp), []).append(row)

    safe: list[list] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        dps = [_row_dp(row) for row in group]
        if len({dp.report_id for dp in dps}) != len(dps):
            # Multiple rows in one report with the same key are ambiguous.
            continue
        units = {_norm_unit(dp.unit or "") for dp in dps}
        if len(units) != 1:
            continue
        dated_rows = []
        for row in group:
            date = _row_date(row)
            if date is None:
                dated_rows = []
                break
            dated_rows.append((date, row))
        if not dated_rows:
            continue
        dated_rows.sort(key=lambda item: item[0])
        dates = [date for date, _row in dated_rows]
        if any(later == earlier for earlier, later in zip(dates, dates[1:])):
            continue
        safe.append([row for _date, row in dated_rows])
    return safe


def _compute_trend(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    xs = list(range(len(values)))
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(values) / n
    num = sum((xs[i] - mean_x) * (values[i] - mean_y) for i in range(n))
    den = sum((xs[i] - mean_x) ** 2 for i in range(n))
    if den == 0:
        return 0.0
    return num / den


def _get_range_size(ref_low: float, ref_high: float) -> float:
    return ref_high - ref_low


# Cap for "% beyond reference range" shown in descriptions. Narrow ranges
# (e.g. PO2 80–90 mmHg) would otherwise produce absurd figures like 451%.
PCT_BEYOND_CAP = 200.0


def _compute_pct_beyond(value: float, ref_low: float | None, ref_high: float | None) -> float:
    """Return positive % beyond range (negative if within range). Capped at PCT_BEYOND_CAP to avoid absurd values for narrow ranges.

    One-sided bounds are supported (R3-08): with only a high bound the value is
    compared against it, with only a low bound likewise. With no usable bound
    (or zero-width range) returns 0.0.
    """
    if ref_high is not None and value > ref_high:
        if ref_low is not None:
            range_size = _get_range_size(ref_low, ref_high)
            if range_size == 0:
                return 0.0
            return min(((value - ref_high) / range_size) * 100, PCT_BEYOND_CAP)
        # No low bound — fall back to the limit itself as the scale.
        if ref_high > 0:
            return min(((value - ref_high) / ref_high) * 100, PCT_BEYOND_CAP)
        return 0.0
    if ref_low is not None and value < ref_low:
        if ref_high is not None:
            range_size = _get_range_size(ref_low, ref_high)
            if range_size == 0:
                return 0.0
            return min(((ref_low - value) / range_size) * 100, PCT_BEYOND_CAP)
        # No high bound — fall back to the limit itself as the scale.
        if ref_low > 0:
            return min(((ref_low - value) / ref_low) * 100, PCT_BEYOND_CAP)
        return 0.0
    return 0.0


def _pct_deviation_from_limit(value: float, ref_low: float | None, ref_high: float | None) -> float | None:
    """Percentage deviation relative to the violated limit itself (for display).

    "56% unter der Untergrenze" means the value is 56% below the lower bound —
    a number a reader can actually interpret. Naturally bounded at 100% for
    below-range values (a value of 0 is exactly 100% under). Falls back to the
    range-width-based percentage when the limit is zero or negative (e.g. pH),
    where a ratio against the limit is meaningless.

    One-sided bounds are supported (R3-08): with only one bound set, the value
    is compared against that bound and the deviation is relative to it.
    """
    if ref_high is not None and value > ref_high:
        if ref_high > 0:
            return ((value - ref_high) / ref_high) * 100
        if ref_low is not None:
            range_size = _get_range_size(ref_low, ref_high)
            return min(((value - ref_high) / range_size) * 100, PCT_BEYOND_CAP) if range_size > 0 else None
        return None
    if ref_low is not None and value < ref_low:
        if ref_low > 0:
            return ((ref_low - value) / ref_low) * 100
        if ref_high is not None:
            range_size = _get_range_size(ref_low, ref_high)
            return min(((ref_low - value) / range_size) * 100, PCT_BEYOND_CAP) if range_size > 0 else None
        return None
    return None


def _violation_extremity(dp) -> float:
    """Score how extreme a data point's violation is (higher = more extreme).

    Prefers the uncapped limit-relative deviation so that values which both
    saturate the capped range-width percentage still rank by their true
    distance from the violated limit. Falls back to the capped range-width
    percentage when no limit-relative value exists (in-range or zero/negative
    limits without a fallback). Non-abnormal / missing values score -1 so they
    never win a max().
    """
    if dp.value is None or not dp.is_abnormal:
        return -1.0
    dev = _pct_deviation_from_limit(dp.value, dp.ref_low, dp.ref_high)
    if dev is not None:
        return abs(dev)
    return abs(_compute_pct_beyond(dp.value, dp.ref_low, dp.ref_high))


def _detect_critical_values(dps: list) -> list[RiskFlag]:
    """Flag the LATEST report's value as critical — not historical ones.

    A marker that was critical in an older report but has improved (back to
    normal, or below the critical margin) in the most recent report is no
    longer a critical finding. It still surfaces via concerning_trend /
    value_changed at warning level, and _dedup_by_biomarker annotates the
    description with the historical extreme for context.
    """
    flags = []
    if not dps:
        return flags
    margin_pct = RISK_CONFIG["critical_margin_pct"]

    # A report can contain several values of the same biomarker; take the most
    # extreme violation among the latest report's data points.
    last_date = dps[-1].report_date
    best_dp = None
    best_pct = margin_pct
    for dp_data in dps:
        if dp_data.report_date != last_date:
            continue
        dp = dp_data.DataPoint
        # One-sided bounds count too (R3-08): a value beyond the single bound
        # is critical as well. _compute_pct_beyond handles both cases.
        if dp.value is None or not dp.is_abnormal:
            continue
        # Direction-awareness: some markers are only dangerous in one direction
        # (e.g. COHb — elevated = CO poisoning, a low value is not). A violation
        # on the non-meaningful side must not be flagged as critical.
        crit_dir = get_critical_direction(dp.canonical_name)
        above = dp.ref_high is not None and dp.value > dp.ref_high
        below = dp.ref_low is not None and dp.value < dp.ref_low
        if crit_dir == "high" and not above:
            continue
        if crit_dir == "low" and not below:
            continue
        pct_beyond = abs(_compute_pct_beyond(dp.value, dp.ref_low, dp.ref_high))
        if pct_beyond > best_pct:
            best_pct = pct_beyond
            best_dp = dp
        elif pct_beyond == best_pct and best_dp is not None:
            # Tie on the capped percentage — prefer the truly more extreme
            # value (uncapped limit-relative deviation).
            if _violation_extremity(dp) > _violation_extremity(best_dp):
                best_dp = dp

    if best_dp is None:
        return flags

    dp = best_dp
    # Display the deviation relative to the violated limit itself
    # ("56% unter der Untergrenze"), not relative to the range width.
    dev = _pct_deviation_from_limit(dp.value, dp.ref_low, dp.ref_high)
    if dev is None:
        return flags
    above = dp.ref_high is not None and dp.value > dp.ref_high
    direction = t("risk_above_upper_limit") if above else t("risk_below_lower_limit")
    # Format the reference range; one-sided bounds (R3-08) render as
    # "< high" / "> low" instead of a dash range.
    if dp.ref_low is not None and dp.ref_high is not None:
        ref_str = f"{dp.ref_low}\u2013{dp.ref_high}"
    elif dp.ref_high is not None:
        ref_str = f"< {dp.ref_high}"
    else:
        ref_str = f"> {dp.ref_low}"
    flags.append(RiskFlag(
        report_id=getattr(dp, "report_id", None),
        data_point_id=dp.id,
        category="critical_value",
        severity=3,
        description=(
            f"{dp.canonical_name} = {dp.value} {dp.unit or ''} "
            f"liegt {dev:.0f}% {direction} "
            f"(Referenzbereich {ref_str} {dp.unit or ''})."
        ),
    ))
    return flags


def _detect_concerning_trends(dps: list) -> list[RiskFlag]:
    flags = []
    min_points = RISK_CONFIG["concerning_trend_min_points"]
    min_pct = RISK_CONFIG["concerning_trend_pct"]

    if len(dps) < min_points:
        return flags

    values = [dp.DataPoint.value for dp in dps]
    latest_dp = dps[-1].DataPoint
    first_val = values[0]
    last_val = values[-1]
    net_change = last_val - first_val

    # WHEN IS A TREND "CONCERNING"?
    #
    # Always required: a consistent direction — the regression slope and the
    # net change first -> last agree in sign. The label ("steigend"/"fallend")
    # and the percentage are both derived from that one net change, so they
    # can no longer contradict each other (the slope used to set the label
    # while the percentage came from first/last).
    #
    # Then either
    #   A) the latest value is OUTSIDE its reference range and the series
    #      moves further away from it (rising above the upper / falling below
    #      the lower limit): an abnormal value that keeps getting worse; or
    #   B) a meaningful move that involves abnormal territory: |net change| is
    #      at least concerning_trend_pct % of the reference range width (for a
    #      one-sided range "< 5" / "> 60": of the bound) AND some value of the
    #      series is outside its range. The width is the scale, NOT the first
    #      value: relative to a near-zero first value any wobble is huge
    #      (Base Excess -1 -> -1.9 = "-90%"). B also covers a large swing back
    #      from abnormal, which _detect_critical_values deliberately leaves to
    #      this detector as warning-level context.
    # A marker that only moved within its normal range is not a finding.
    #
    # The old test flagged any marker whose LATEST value was >= 15% of the
    # range width away from the range centre, regardless of the change; with
    # concerning_trend_min_points = 2 nearly every twice-measured marker got a
    # card (CRP 0.5 -> 0.52, Natrium 143 -> 143.2, Kalium 5.0 -> 4.9).
    slope = _compute_trend(values)
    if abs(slope) < 1e-10 or net_change == 0 or (slope > 0) != (net_change > 0):
        return flags

    ref_low = latest_dp.ref_low
    ref_high = latest_dp.ref_high
    if ref_low is not None and ref_high is not None:
        ref_range_size = _get_range_size(ref_low, ref_high)
    elif ref_high is not None:
        ref_range_size = abs(ref_high)
    elif ref_low is not None:
        ref_range_size = abs(ref_low)
    else:
        ref_range_size = 0

    if ref_range_size > 0:
        worsening_abnormal = (
            (net_change > 0 and ref_high is not None and last_val > ref_high)
            or (net_change < 0 and ref_low is not None and last_val < ref_low)
        )
        meaningful_move = (
            abs(net_change) / ref_range_size * 100 >= min_pct
            and any(dp.DataPoint.is_abnormal for dp in dps)
        )
        if not (worsening_abnormal or meaningful_move):
            return flags
    else:
        # No usable reference range: nothing to measure against but the
        # values themselves — keep the relative-change test.
        if first_val == 0 or abs(net_change / first_val) * 100 < min_pct:
            return flags

    direction = t("risk_trend_rising") if net_change > 0 else t("risk_trend_falling")
    # Relative change for display only; undefined for a first value of 0
    # (the former abs(last) * 100 stand-in was a made-up number), so omit it.
    pct_str = f" ({net_change / abs(first_val) * 100:+.0f}%)" if first_val != 0 else ""
    flags.append(RiskFlag(
        report_id=latest_dp.report_id,
        data_point_id=latest_dp.id,
        category="concerning_trend",
        severity=2,
        description=(
            f"{latest_dp.canonical_name} zeigt {direction}: "
            f"von {first_val:.1f} auf {last_val:.1f} {latest_dp.unit or ''}"
            f"{pct_str}."
        ),
    ))
    return flags


def _detect_value_changes(dps: list, reports: list) -> list[RiskFlag]:
    flags = []
    if len(reports) < 2:
        return flags

    latest_report = reports[-1]
    latest_dp = dps[-1].DataPoint if dps else None
    if not latest_dp or latest_dp.value is None:
        return flags

    if not latest_dp.is_abnormal:
        return flags

    all_dps = dps
    earlier_dps = []
    for rep in reports[:-1]:
        rep_dps = [dp for dp in all_dps if dp.DataPoint.report_id == rep.id]
        earlier_dps.extend(rep_dps)

    if not earlier_dps:
        return flags

    earlier_normal = [dp for dp in earlier_dps if not dp.DataPoint.is_abnormal]
    if not earlier_normal:
        return flags

    latest_report_date = reports[-1].report_date if reports else None
    if latest_report_date is None:
        return flags
    improvement_cutoff = latest_report_date - timedelta(days=RISK_CONFIG["improvement_lookback_years"] * 365)
    recent_abnormal = False
    for dp_data in dps:
        dp = dp_data.DataPoint
        if dp.value is not None and dp.is_abnormal and dp_data.report_date and dp_data.report_date > improvement_cutoff:
            recent_abnormal = True
            break

    if not recent_abnormal:
        return flags

    flags.append(RiskFlag(
        report_id=latest_dp.report_id,
        data_point_id=latest_dp.id,
        category="value_changed",
        severity=2,
        description=(
            f"{latest_dp.canonical_name} ist im aktuellen Bericht abnormal "
            f"({latest_dp.value} {latest_dp.unit or ''}, Referenz: "
            f"{latest_dp.ref_low}\u2013{latest_dp.ref_high} {latest_dp.unit or ''}), "
            f"war in fr\u00fcheren Berichten jedoch im Normbereich."
        ),
    ))
    return flags


def _extract_display_name(description: str) -> str:
    """Extract a short display name from a risk-flag description.

    Fallback for flags whose data point cannot be resolved (e.g. missing_marker
    flags have data_point_id=None). Handles the known formats:
      "PO2 = 34.9 mmHg liegt ..."        -> "PO2"
      "Kreatinin zeigt steigend: ..."    -> "Kreatinin"
      "📋 Ferritin wurde vor 400 Tagen..."-> "Ferritin"
    """
    text = description.lstrip("📋 ").strip()
    if "=" in text:
        return text.split("=")[0].strip()
    for marker in (" zeigt ", " ist im aktuellen Bericht", " wurde vor "):
        if marker in text:
            return text.split(marker)[0].strip()
    return text.split(":")[0].strip() if ":" in text else text


def _dedup_by_biomarker(flags: list[RiskFlag], session: SASession, max_flags: int = 10) -> list[RiskFlag]:
    """Keep at most one flag per biomarker, selecting the most severe one.

    Groups flags by lowered canonical_name and picks the highest-severity flag
    per biomarker (first detected wins ties). Then returns the top N across all
    biomarkers, most severe first — a deterministic pre-selection only; the final
    ranking is done by the LLM in refresh_risk_flags().
    Updates the winning flag's data_point_id to the latest report's data point
    and rebuilds the description to show both worst historical and latest values.
    """
    # Batch-load all referenced data points to avoid N+1 queries
    flag_ids = [f.data_point_id for f in flags if f.data_point_id]
    dp_map: dict[int, DataPoint] = {}
    if flag_ids:
        for dp in session.query(DataPoint).filter(DataPoint.id.in_(flag_ids)).all():
            dp_map[dp.id] = dp

    # Group flags by normalized canonical name (base name, case-insensitive)
    biomarker_flags: dict[str, list[RiskFlag]] = {}

    for flag in flags:
        cname = None
        if flag.data_point_id and flag.data_point_id in dp_map:
            cname = normalize_canonical_name(dp_map[flag.data_point_id].canonical_name)
        if cname is None:
            # No data point (missing_marker, cross-biomarker, report_artifact):
            # key by category + FULL description. A 30-char prefix collapsed
            # distinct findings sharing an opening phrase ("Patient berichtet
            # über Müdigkeit" / "… über Gelenkschmerzen") into one card.
            cname = f"{flag.category}\x00{flag.description}".lower()

        if cname not in biomarker_flags:
            biomarker_flags[cname] = []
        biomarker_flags[cname].append(flag)

    # Load all valued data points for the involved patients once and group them
    # in Python by the same normalized name used above. A per-biomarker SQL
    # filter on the full lowered name would never match parenthesized names
    # like "Glukose (nüchtern)" whose normalized key is just "glukose".
    patient_ids: set[int] = set()
    for flag_list in biomarker_flags.values():
        for flag in flag_list:
            if flag.data_point_id and flag.data_point_id in dp_map:
                patient_ids.add(dp_map[flag.data_point_id].report.patient_id)

    dps_by_patient_name: dict[tuple[int, str], list] = {}
    for pid in patient_ids:
        rows = (
            # ``report_date`` on these rows is the MEASUREMENT date (see
            # _measured_at), so multi-column reports order by draw date.
            session.query(DataPoint, _measured_at().label("report_date"))
            .join(Report)
            .filter(
                DataPoint.value.isnot(None),
                DataPoint.is_disabled == False,  # noqa: E712
                DataPoint.needs_review == False,  # noqa: E712
                Report.patient_id == pid,
            )
            .order_by(_measured_at(), DataPoint.id)
            .all()
        )
        for row in rows:
            cname = row.DataPoint.canonical_name
            if not cname:
                continue
            key = (pid, normalize_canonical_name(cname))
            dps_by_patient_name.setdefault(key, []).append(row)

    winners: list[RiskFlag] = []
    for norm_cname, biomarker_flag_list in biomarker_flags.items():
        # Use the canonical name of the first resolvable data point for display.
        # Parsing the description prefix is unreliable: critical_value
        # descriptions contain no colon, so a naive split(':') returned the
        # whole sentence ("PO2 = 34.9 mmHg liegt 451% unter ...").
        display_name = None
        for flag in biomarker_flag_list:
            if flag.data_point_id and flag.data_point_id in dp_map:
                display_name = dp_map[flag.data_point_id].canonical_name
                break
        if display_name is None:
            display_name = _extract_display_name(biomarker_flag_list[0].description)
        latest_report_date = None
        patient_id = None
        for flag in biomarker_flag_list:
            if flag.data_point_id and flag.data_point_id in dp_map:
                dp = dp_map[flag.data_point_id]
                if patient_id is None:
                    patient_id = dp.report.patient_id
                dp_date = dp.result_date or dp.report.report_date
                if latest_report_date is None or (dp_date is not None and dp_date > latest_report_date):
                    latest_report_date = dp_date

        all_dps_for_biomarker = dps_by_patient_name.get((patient_id, norm_cname), []) if patient_id is not None else []

        # Pick the most severe flag for this biomarker (stable: first detected
        # wins ties). No composite scoring — final ranking is done by the LLM.
        best_flag = max(biomarker_flag_list, key=lambda f: f.severity or 0)
        if len(all_dps_for_biomarker) == 0 or latest_report_date is None or patient_id is None:
            winners.append(best_flag)
            continue

        # Find the latest data point and the worst historical violation.
        # If several values share the latest date (multiple measurements in one
        # report), prefer the most extreme violation so the headline matches
        # what _detect_critical_values flagged.
        latest_dp_data = all_dps_for_biomarker[-1]
        last_date = latest_dp_data.report_date
        same_date = [d for d in all_dps_for_biomarker if d.report_date == last_date]
        if len(same_date) > 1:
            latest_dp_data = max(
                same_date, key=lambda dp_data: _violation_extremity(dp_data.DataPoint)
            )
        latest_dp = latest_dp_data.DataPoint

        worst_dp = None
        worst_dp_data = None
        worst_pct = 0.0
        for dp_data in all_dps_for_biomarker:
            dp = dp_data.DataPoint
            # One-sided bounds count too (R3-08) — _compute_pct_beyond handles them.
            if dp.value is not None and dp.is_abnormal:
                if latest_report_date is not None and dp_data.report_date is not None:
                    if dp_data.report_date > latest_report_date:
                        continue
                pct = abs(_compute_pct_beyond(dp.value, dp.ref_low, dp.ref_high))
                if pct > worst_pct:
                    worst_pct = pct
                    worst_dp = dp
                    worst_dp_data = dp_data

        # Update flag to point to the latest data point
        best_flag.data_point_id = latest_dp.id
        best_flag.report_id = latest_dp.report_id

        # Build the enhanced description. The CURRENT value is the headline;
        # the historical extreme is context only — a marker that has improved
        # in the most recent report must not be presented as if it were still
        # at its worst. The reference range is stated exactly once.
        unit = latest_dp.unit or ""
        ref_low = latest_dp.ref_low
        ref_high = latest_dp.ref_high

        def _ref_range_str(lo, hi):
            """Format a reference range; one-sided bounds (R3-08) render as '< high' / '> low'."""
            if lo is not None and hi is not None:
                return f"{lo}\u2013{hi}"
            if hi is not None:
                return f"< {hi}"
            if lo is not None:
                return f"> {lo}"
            return "?"

        def _deviation_str(value, lo, hi):
            """'36% über der Obergrenze' / '56% unter der Untergrenze' / '' (in range)."""
            above = hi is not None and value > hi
            below = lo is not None and value < lo
            if not (above or below):
                return ""
            dev = _pct_deviation_from_limit(value, lo, hi)
            direction = t("risk_above_upper_limit") if above else t("risk_below_lower_limit")
            if dev is not None:
                return f"{dev:.0f}% {direction}"
            # Limit is zero/negative (e.g. pH) — a ratio against it is meaningless.
            return "au\u00dferhalb des Referenzbereichs"

        latest_date = latest_dp_data.report_date.strftime("%d.%m.%Y") if latest_dp_data.report_date else "?"
        range_str = _ref_range_str(ref_low, ref_high)
        latest_dev_str = _deviation_str(latest_dp.value, ref_low, ref_high)
        if latest_dev_str:
            status_str = f"{latest_dp.value} {unit} ({latest_date}, {latest_dev_str})"
        else:
            status_str = f"{latest_dp.value} {unit} ({latest_date}, im Bereich)"

        # Historical extreme as context — only when it is a different data
        # point than the latest one (otherwise it would just repeat the
        # headline).
        context_str = ""
        if worst_dp is not None and worst_dp_data is not None and worst_dp.id != latest_dp.id:
            worst_date = worst_dp_data.report_date.strftime("%d.%m.%Y") if worst_dp_data.report_date else "?"
            # Format the historical value with ITS OWN unit and reference range:
            # the series is merged by base name, so an older value may come
            # from another lab (different range) or another unit (mg/dl vs
            # mmol/l). Using the latest point's unit/range mislabeled e.g.
            # "250 mg/dl" as "250 mmol/l, 4364% über der Obergrenze".
            worst_unit = worst_dp.unit or ""
            worst_dev_str = _deviation_str(worst_dp.value, worst_dp.ref_low, worst_dp.ref_high)
            if worst_dev_str:
                context_str = f"Bisheriger Extremwert: {worst_dp.value} {worst_unit} ({worst_date}, {worst_dev_str})"
            else:
                context_str = f"Bisheriger Extremwert: {worst_dp.value} {worst_unit} ({worst_date})"

        parts = [f"{display_name}: {status_str} (Referenzbereich {range_str} {unit})"]
        if context_str:
            parts.append(context_str)
        best_flag.description = " | ".join(parts)
        winners.append(best_flag)

    # Deterministic pre-selection: most severe first (stable), capped at N.
    # The final ranking is done by the LLM in refresh_risk_flags(); this order
    # only decides which candidates survive when there are more than max_flags.
    top = sorted(winners, key=lambda f: (f.severity or 0), reverse=True)[:max_flags]
    return top


def _get_biomarker_latest(session: SASession, patient_id: int, canonical_name: str) -> tuple[DataPoint | None, datetime | None]:
    """Get the latest data point for a biomarker for a patient.

    Matches the *full* canonical name case-insensitively, NOT the base name
    with the parenthesised unit suffix stripped. The cross-biomarker rules and
    the required-marker list reference exact registry canonical names
    ("HbA1c (%)", "eGFR (CKD-EPI)", "Glukose (nüchtern)") that the extractor
    stores verbatim; comparing against normalize_canonical_name()'s base form
    ("hba1c") never matched, so those markers were silently treated as
    never-measured. Matching the full lowered name also keeps unit-qualified
    variants (HbA1c (%) vs HbA1c (mmol/mol)) distinct.

    Returns (DataPoint, report_date) or (None, None).
    """
    name_lower = canonical_name.strip().lower()
    result = (
        session.query(DataPoint, measurement_date().label("report_date"))
        .join(Report)
        .filter(
            func.lower(DataPoint.canonical_name) == name_lower,
            DataPoint.value.isnot(None),
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
            Report.patient_id == patient_id,
        )
        .order_by(measurement_date().desc(), DataPoint.id.desc())
        .first()
    )
    if result:
        return result.DataPoint, result.report_date
    return None, None


def _get_biomarker_latest_value(session: SASession, patient_id: int, canonical_name: str) -> tuple[float | None, bool | None, datetime | None, float | None, float | None]:
    """Get the latest value, abnormality status, and reference bounds for a biomarker.

    Returns (value, is_abnormal, report_date, ref_low, ref_high) or
    (None, None, None, None, None).
    """
    dp, rpt_date = _get_biomarker_latest(session, patient_id, canonical_name)
    if dp is None:
        return None, None, None, None, None
    return float(dp.value), dp.is_abnormal, rpt_date, dp.ref_low, dp.ref_high


def _detect_cross_biomarker_patterns(
    session: SASession,
    patient_id: int,
    latest_report_date: datetime | None = None,
) -> list[RiskFlag]:
    """Detect clinically meaningful patterns across multiple biomarkers.

    Uses the cross_biomarker_rules from RISK_CONFIG to identify combinations
    of biomarker values that are more significant than any single marker alone.

    Examples:
      - High CK + normal Troponin → likely muscular, not cardiac (downgrade)
      - High CK + high Troponin → myocardial injury pattern (upgrade)
      - Low TSH + high fT3/fT4 → hyperthyroidism (composite flag)
      - High LDL + low HDL → elevated cardiovascular risk
      - High CRP + high BSG → systemic inflammation

    TEMPORAL ALIGNMENT: a correlation is only meaningful if the markers were
    measured *together*. The former implementation compared each marker's
    latest value regardless of when it was measured, so a CK from 2023 could
    "correlate" with a Troponin from 2025 and produce a pattern the patient
    never had. Rules are now evaluated per report: every marker condition must
    match within the SAME report. Only the most recent matching report is
    reported, and its date is part of the description so the LLM can tell a
    current pattern from a historical one.

    ``latest_report_date`` is accepted for call-site compatibility but no
    longer used — the report a pattern matched on is the anchor now.
    """
    flags = []
    rules = RISK_CONFIG.get("cross_biomarker_rules", [])
    if not rules:
        return flags

    # Newest first — the first matching report wins. Reports without a date
    # sort last (SQLite: NULL < any value, so DESC puts NULLs at the end), so
    # a dated match is always preferred, but dateless reports can still
    # produce a pattern.
    reports = (
        session.query(Report)
        .filter(Report.patient_id == patient_id)
        .order_by(Report.report_date.desc())
        .all()
    )
    if not reports:
        return flags

    # Batch-load every valued data point once.  Keep every row, indexed by
    # report, marker AND result-series identity: choosing whichever parallel
    # column is abnormal can create a correlation that was never measured.
    by_report_series: dict[int, dict] = {}
    present_names: dict[int, set[str]] = {}
    for dp in (
        session.query(DataPoint)
        .join(Report)
        .filter(
            Report.patient_id == patient_id,
            DataPoint.value.isnot(None),
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
        )
        .all()
    ):
        name = (dp.canonical_name or "").strip().lower()
        if not name:
            continue
        slot = by_report_series.setdefault(dp.report_id, {})
        slot.setdefault((name, _series_key(dp)), []).append(dp)
        present_names.setdefault(dp.report_id, set()).add(name)

    for rule in rules:
        marker_defs = rule["markers"]
        required_names = {mdef["canonical"].strip().lower() for mdef in marker_defs}

        for report in reports:
            values = by_report_series.get(report.id, {})
            names = present_names.get(report.id, set())
            series_keys = {
                series_key for (name, series_key) in values
                if name in required_names
            }
            matches = []

            # A rule may match at most one unambiguous series assignment.
            # More than one possible assignment is not evidence of simultaneity.
            for series_key in sorted(series_keys, key=repr):
                marker_results = []
                incomplete = False

                for mdef in marker_defs:
                    canonical = mdef["canonical"]
                    name = canonical.strip().lower()
                    condition = mdef["condition"]
                    candidates = values.get((name, series_key), [])

                    if len(candidates) != 1:
                        if (
                            not candidates
                            and condition == "normal_or_missing"
                            and name not in names
                        ):
                            # "Missing" means absent from the whole report, not
                            # absent from one of several parallel series.
                            marker_results.append({
                                "canonical": canonical, "condition": condition,
                                "matched": True, "value": None, "unit": None,
                            })
                            continue
                        incomplete = True
                        break

                    dp = candidates[0]
                    # "high"/"low" use the data point's own reference bounds.
                    if condition == "abnormal":
                        matched = bool(dp.is_abnormal)
                    elif condition == "normal_or_missing":
                        matched = not bool(dp.is_abnormal)
                    elif condition == "high":
                        matched = dp.ref_high is not None and dp.value > dp.ref_high
                    elif condition == "low":
                        matched = dp.ref_low is not None and dp.value < dp.ref_low
                    else:
                        matched = False

                    marker_results.append({
                        "canonical": canonical, "condition": condition,
                        "matched": matched, "value": float(dp.value),
                        "unit": dp.unit or "",
                    })

                if not incomplete and all(mr["matched"] for mr in marker_results):
                    matches.append((series_key, marker_results))

            if len(matches) != 1:
                continue
            series_key, marker_results = matches[0]
            # Prefer an actual result-column date; ordinary single-column
            # reports retain their report date as the shared measurement date.
            pattern_date = series_key[0] or report.report_date
            desc = _build_cross_biomarker_description(
                rule, marker_results, report_date=pattern_date
            )
            if not desc:
                continue

            severity = 2  # default warning
            mod = rule.get("severity_modifier", 0)
            if mod == 1:
                severity = 3  # upgrade to critical
            elif mod == -1:
                severity = 1  # downgrade to info

            flags.append(RiskFlag(
                report_id=report.id,
                data_point_id=None,
                category=rule.get("category", "cross_biomarker_correlation"),
                severity=severity,
                description=desc,
            ))
            # One flag per rule, from the most recent matching report. Older
            # matches would only duplicate the finding with a stale date.
            break

    return flags


def _build_cross_biomarker_description(rule: dict, marker_results: list, report_date=None) -> str:
    """Build a human-readable description for a cross-biomarker pattern.

    ``report_date`` dates the pattern: the values below were measured
    *together*, which is what makes the correlation meaningful. Without the
    date, a downstream LLM cannot tell a simultaneous acute pattern from two
    unrelated historical outliers.
    """
    template = rule.get("description_template", "")
    rule_name = rule.get("name", "Korrelationsmuster")

    # Gather which markers matched and their values
    matched_info = []
    for mr in marker_results:
        canonical = mr["canonical"]
        value = mr["value"]
        unit = mr.get("unit") or ""
        condition = mr["condition"]

        if value is not None:
            matched_info.append(f"{canonical} = {value} {unit}".strip())
        else:
            matched_info.append(f"{canonical} = nicht gemessen")

    info_str = ", ".join(matched_info)
    if report_date is not None:
        info_str = f"Gemeinsam gemessen am {report_date:%d.%m.%Y}: {info_str}"

    # German descriptions for known patterns
    descriptions = {
        "risk_ck_troponin": (
            f"⚠️ {rule_name}: "
            f"{info_str}. "
            f"Gleichzeitige Erhöhung von CK und Troponin T deutet auf eine "
            f"Muskelschädigung mit möglicher Beteiligung des Herzmuskels hin. "
            f"Klinische Korrelation empfohlen."
        ),
        "risk_ck_isolated": (
            f"ℹ️ {rule_name}: "
            f"{info_str}. "
            f"Isolierte CK-Erhöhung bei normalem Troponin T spricht eher für "
            f"skelettmuskuläre als für kardiale Ursache."
        ),
        "risk_ckmb_troponin": (
            f"⚠️ {rule_name}: "
            f"{info_str}. "
            f"Gleichzeitige Erhöhung von CK-MB und Troponin T ist ein starkes "
            f"Indiz für eine akute Herzmuskelverletzung. Sofortige klinische "
            f"Bewertung empfohlen."
        ),
        "risk_ldl_hdl": (
            f"⚠️ {rule_name}: "
            f"{info_str}. "
            f"Hohes LDL bei niedrigem HDL erhöht das kardiovaskuläre Risiko "
            f"signifikant. Lebensstilmaßnahmen und ggf. medikamentöse Therapie "
            f"überprüfen."
        ),
        "risk_tsh_ft": (
            f"⚠️ {rule_name}: "
            f"{info_str}. "
            f"Gleichzeitige Abweichung von TSH und freien Schilddrüsenhormonen "
            f"spricht für eine klinisch relevante Schilddrüsenfunktionsstörung. "
            f"Klinische Bewertung empfohlen."
        ),
        "risk_crp_bsg": (
            f"⚠️ {rule_name}: "
            f"{info_str}. "
            f"Gleichzeitig erhöhte Entzündungsmarker (CRP und BSG) deuten auf "
            f"eine systemische Entzündungsreaktion hin. Ursache abklären."
        ),
        "risk_crea_egfr": (
            f"⚠️ {rule_name}: "
            f"{info_str}. "
            f"Gleichzeitig erhöhtes Kreatinin und vermindertes eGFR bestätigen "
            f"eine eingeschränkte Nierenfunktion. Staging und Verlaufskontrolle "
            f"empfohlen."
        ),
        "risk_glucose_hba1c": (
            f"⚠️ {rule_name}: "
            f"{info_str}. "
            f"Gleichzeitig erhöhte Glukose und HbA1c bestätigen eine "
            f"gestörte Glukoseregulation bzw. Diabetes. Therapieanpassung "
            f"überprüfen."
        ),
        "risk_iron_tsat": (
            f"ℹ️ {rule_name}: "
            f"{info_str}. "
            f"Gleichzeitig abnormale Eisenwerte und Transferrinsättigung "
            f"können auf einen Eisenmangel oder eine Eisenüberladung hinweisen. "
            f"Klinische Einordnung empfohlen."
        ),
    }

    return descriptions.get(template, f"⚠️ {rule_name}: {info_str}")


def _detect_missing_markers(
    session: SASession,
    patient_id: int,
    latest_report_date: datetime | None,
) -> list[RiskFlag]:
    """Detect biomarkers that should be monitored but haven't been tested recently.

    Checks if required markers (from RISK_CONFIG) have been measured within the
    lookback period. Missing key markers in a patient with known conditions is
    itself a risk indicator.
    """
    flags = []
    required_markers = RISK_CONFIG.get("missing_marker_required_markers", [])
    lookback_days = RISK_CONFIG.get("missing_marker_lookback_days", 180)

    if not required_markers or latest_report_date is None:
        return flags

    for marker_name in required_markers:
        value, is_abnormal, rpt_date, _ref_low, _ref_high = _get_biomarker_latest_value(session, patient_id, marker_name)

        # Marker has never been measured — skip (not all patients get all tests)
        if value is None:
            continue

        # Latest measurement comes from an undated report (no date found by
        # the LLM or in the filename) — its age is unknown, so we cannot claim
        # it is overdue. Skip instead of crashing on ``datetime - None``.
        if rpt_date is None:
            continue

        # Marker was measured within the lookback period — OK
        if (latest_report_date - rpt_date).days <= lookback_days:
            continue

        # Marker hasn't been tested in too long
        days_since = (latest_report_date - rpt_date).days
        flags.append(RiskFlag(
            data_point_id=None,
            category="missing_marker",
            severity=2,
            description=(
                f"📋 {marker_name} wurde vor {days_since} Tagen gemessen "
                f"(letzter Wert: {value}). Überprüfung empfohlen."
            ),
        ))

    # Set report_id to the latest report for this patient
    if flags and latest_report_date:
        latest_report = (
            session.query(Report.id)
            .filter(Report.patient_id == patient_id, Report.report_date == latest_report_date)
            .order_by(Report.id.desc())
            .first()
        )
        if latest_report:
            for flag in flags:
                flag.report_id = latest_report.id

    return flags


def _detect_report_artifacts(session: SASession, patient_id: int) -> list[RiskFlag]:
    """Turn each ACTIVE report artifact into a candidate risk flag.

    Artifacts are the qualitative / narrative findings pulled from a report's
    written text (see ReportArtifact). They carry no numeric value, so the
    biomarker detectors never see them — this gives them a voice in the risk
    ranking so the LLM can weigh e.g. "patient reports persistent fatigue"
    alongside the numbers.

    Disabled and review-pending artifacts are excluded (same rule as disabled
    or quarantined values), so toggling one on in the Detail tab is the explicit
    activation step. The flag keeps its source report_id (so per-patient refresh
    can clear it) and points at no data point. The description embeds the
    verbatim source excerpt and page so the user can trace the flag back to the
    report wording.
    """
    flags = []
    rows = (
        session.query(ReportArtifact)
        .join(Report, ReportArtifact.report_id == Report.id)
        .filter(
            Report.patient_id == patient_id,
            ReportArtifact.is_disabled == False,  # noqa: E712
            ReportArtifact.needs_review == False,  # noqa: E712
        )
        .order_by(Report.report_date.asc(), ReportArtifact.id.asc())
        .all()
    )
    for art in rows:
        detail = art.text
        provenance = []
        if art.source_excerpt:
            provenance.append(f'{t("risk_artifact_source")}: "{art.source_excerpt}"')
        if art.source_page:
            provenance.append(f'{t("risk_artifact_page")} {art.source_page}')
        if provenance:
            detail = f"{detail} ({', '.join(provenance)})"
        flags.append(RiskFlag(
            report_id=art.report_id,
            data_point_id=None,
            artifact_id=art.id,
            category="report_artifact",
            severity=2,
            description=f"📝 {art.category}: {detail}",
        ))
    return flags


def _analyze_patient(session: SASession, patient: Patient) -> list[RiskFlag]:
    """Run all per-patient detection (pre-dedup) for a single patient.

    Shared by analyze_trends() (all patients) and refresh_patient_risk_flags()
    (one patient), so a single-value toggle no longer re-runs detection for
    every patient in the database.
    """
    flags = []
    reports = (
        session.query(Report)
        .filter(Report.patient_id == patient.id)
        .order_by(Report.report_date)
        .all()
    )
    if not reports:
        return flags

    latest_report = reports[-1]
    latest_report_date = latest_report.report_date

    # 1. Per-biomarker detection (critical values, trends, value changes)
    biomarker_groups = (
        session.query(
            func.lower(DataPoint.canonical_name).label("lname"),
            func.lower(DataPoint.unit).label("lunit"),
        )
        .join(Report)
        .filter(
            Report.patient_id == patient.id,
            DataPoint.value.isnot(None),
            DataPoint.is_disabled == False,  # noqa: E712
            DataPoint.needs_review == False,  # noqa: E712
        )
        .distinct()
        .all()
    )

    series = []
    for lname, lunit in biomarker_groups:
        dps = (
            # ``report_date`` here is the measurement date (_measured_at): the
            # detectors' "latest" must be the newest result column of a
            # multi-column report, not an arbitrary one.
            session.query(DataPoint, _measured_at().label("report_date"))
            .join(Report)
            .filter(
                func.lower(DataPoint.canonical_name) == lname,
                func.lower(DataPoint.unit) == lunit,
                DataPoint.value.isnot(None),
                DataPoint.is_disabled == False,  # noqa: E712
                DataPoint.needs_review == False,  # noqa: E712
                Report.patient_id == patient.id,
            )
            .order_by(_measured_at().asc(), DataPoint.id.asc())
            .all()
        )

        if dps:
            series.append((normalize_canonical_name(lname), dps))

    # Detection groups by (name, unit) — values in different units cannot form
    # one trend — but _dedup_by_biomarker merges by base name. When a marker
    # switched units (Glukose mg/dl in 2024, mmol/l in 2025) the OLD unit's
    # series still ends in its own "latest" value, and a critical/abnormal
    # value there was reported as current although the marker's newest
    # measurement (in the other unit) is normal. critical_value and
    # value_changed both claim the value is current, so they only run on the
    # series that holds the marker's newest measurement.
    newest_by_marker: dict[str, datetime] = {}
    for key, dps in series:
        last = dps[-1].report_date
        if last is not None and (key not in newest_by_marker or last > newest_by_marker[key]):
            newest_by_marker[key] = last

    for key, dps in series:
        last = dps[-1].report_date
        newest = newest_by_marker.get(key)
        is_current = last is None or newest is None or last >= newest
        if is_current:
            flags.extend(_detect_critical_values(dps))

        # Only an unambiguous series may be ordered and compared in time.
        # Parallel columns in one report remain independent measurements;
        # treating them as successive points would invent a trend.
        current_dp_id = dps[-1].DataPoint.id
        for group in _chronological_series(dps):
            flags.extend(_detect_concerning_trends(group))
            if is_current and group[-1].DataPoint.id == current_dp_id:
                group_report_ids = {row.DataPoint.report_id for row in group}
                group_reports = [r for r in reports if r.id in group_report_ids]
                flags.extend(_detect_value_changes(group, group_reports))

    # 2. Cross-biomarker pattern detection
    flags.extend(
        _detect_cross_biomarker_patterns(session, patient.id, latest_report_date)
    )

    # 3. Missing marker detection
    flags.extend(
        _detect_missing_markers(session, patient.id, latest_report_date)
    )

    # 4. Report artifacts (qualitative / narrative findings from the written
    # text) become candidate flags so the LLM ranking can weigh them too.
    flags.extend(_detect_report_artifacts(session, patient.id))

    return flags


def analyze_trends_by_patient(session: SASession,
                              patient_id: int | None = None) -> list[tuple[int, list[RiskFlag]]]:
    """Detect risk flags for patients, grouped per patient (LLM-free).

    ``patient_id`` restricts detection to ONE patient. That is the normal path:
    every UI trigger of a risk refresh is bound to the selected patient, and
    detecting for the whole DB just to rebuild one patient's flags both wastes
    work and lets one patient's flags appear in another patient's LLM ranking
    call. ``None`` keeps the all-patient pass (used by tests and the
    ``analyze_trends`` helper).

    Dedup is scoped PER PATIENT, not globally. _dedup_by_biomarker groups by
    (patient_id, base canonical name), so a global pass across all patients
    would let one patient's flag suppress another patient's same-named
    biomarker and let a single patient consume the whole max_flags budget.
    Scoping per patient matches refresh_patient_risk_flags(). Keeping the
    groups apart (instead of flattening) also lets refresh_risk_flags() rank
    each patient with its own LLM call, so the LLM's 10-risk budget can never
    be spent entirely on one patient while others get zero risk cards.
    """
    groups: list[tuple[int, list[RiskFlag]]] = []
    q = session.query(Patient)
    if patient_id is not None:
        q = q.filter(Patient.id == patient_id)
    for patient in q.all():
        flags = _dedup_by_biomarker(
            _analyze_patient(session, patient), session, RISK_CONFIG["max_flags"]
        )
        if flags:
            groups.append((patient.id, flags))
    return groups


def analyze_trends(session: SASession) -> list[RiskFlag]:
    """Flat list of detected flags for all patients (see analyze_trends_by_patient)."""
    all_flags: list[RiskFlag] = []
    for _patient_id, flags in analyze_trends_by_patient(session):
        all_flags.extend(flags)
    return all_flags


def refresh_patient_risk_flags(session: SASession, patient_id: int) -> int:
    """Rebuild risk flags for ONE patient only (deterministic, no LLM).

    Used after single-value enable/disable toggles so stale flags caused by
    _dedup_by_biomarker's data_point_id reassignment are removed. Flags keep
    detection severities and get sequential ranks; the next full
    refresh_risk_flags() run may re-rank them with the LLM.
    """
    report_ids = [
        rid
        for (rid,) in session.query(Report.id).filter(Report.patient_id == patient_id).all()
    ]
    if not report_ids:
        return 0

    # Delete this patient's existing flags via their reports. Matching by
    # report (not data_point_id) matters: _dedup_by_biomarker reassigns the
    # surviving flag's data_point_id to the latest data point, so a targeted
    # delete by data_point_id can miss it.
    session.query(RiskFlag).filter(RiskFlag.report_id.in_(report_ids)).delete(
        synchronize_session=False
    )

    # Rebuild ONLY this patient's flags (pre-dedup), then dedup scoped to this
    # patient. The full analyze_trends() would re-run detection for every
    # patient just to rebuild one — and its global cross-patient dedup could
    # suppress this patient's flag behind another patient's same-name flag.
    patient = session.query(Patient).filter(Patient.id == patient_id).first()
    if patient is None:
        return 0
    flags = _dedup_by_biomarker(
        _analyze_patient(session, patient), session, RISK_CONFIG["max_flags"]
    )

    # Deterministic order: severity desc, stable — mirrors the deterministic
    # pre-selection in _dedup_by_biomarker (no LLM, no random shuffle).
    flags = sorted(flags, key=lambda f: (f.severity or 0), reverse=True)
    for rank, flag in enumerate(flags, start=1):
        flag.rank = rank
        session.add(flag)
    session.commit()
    return len(flags)


def _build_findings_with_context(session: SASession, flags: list[RiskFlag]) -> list[dict]:
    """Build finding context without mixing units or parallel result series.

    The flagged data point supplies the headline value/unit/reference bounds.
    Trend arithmetic is added only for a single, dated, chronologically ordered
    series; ambiguous parallel columns retain their value context but omit the
    measurement count and first→last trend.
    """
    findings = [{"category": f.category, "description": f.description} for f in flags]

    # refresh_risk_flags() passes TRANSIENT flags built by analyze_trends:
    # they carry the FK, not the relationship. Batch-load the flagged rows and
    # their measurement dates so the headline always belongs to the flag.
    dp_ids = [f.data_point_id for f in flags if f.data_point_id]
    dp_info: dict[int, tuple[DataPoint, int, datetime | None]] = {}
    if dp_ids:
        for dp, patient_id, rdate in (
            session.query(DataPoint, Report.patient_id, _measured_at().label("report_date"))
            .join(Report, DataPoint.report_id == Report.id)
            .filter(DataPoint.id.in_(dp_ids))
            .all()
        ):
            if dp.canonical_name and patient_id is not None:
                dp_info[dp.id] = (dp, patient_id, rdate)

    marker_keys: set[tuple] = set()
    flag_marker: dict[int, tuple] = {}
    flag_dp: dict[int, DataPoint] = {}
    flag_date: dict[int, datetime | None] = {}
    for i, flag in enumerate(flags, start=1):
        info = dp_info.get(flag.data_point_id) if flag.data_point_id else None
        if info is None:
            continue
        dp, patient_id, rdate = info
        key = (
            patient_id,
            dp.canonical_name,
            _norm_unit(dp.unit or ""),
            _series_key(dp),
        )
        marker_keys.add(key)
        flag_marker[i] = key
        flag_dp[i] = dp
        flag_date[i] = rdate
    if not marker_keys:
        return findings

    patient_ids = {key[0] for key in marker_keys}
    names = {key[1] for key in marker_keys}
    rows = (
        session.query(DataPoint, Report.patient_id, _measured_at().label("report_date"))
        .join(Report, DataPoint.report_id == Report.id)
        .filter(
            Report.patient_id.in_(patient_ids),
            DataPoint.canonical_name.in_(names),
            DataPoint.is_disabled.is_(False),
            DataPoint.needs_review.is_(False),
            DataPoint.value.isnot(None),
        )
        .all()
    )
    series: dict[tuple, list] = {}
    peer_series: dict[tuple, set] = {}
    for dp, patient_id, rdate in rows:
        marker_key = (
            patient_id,
            dp.canonical_name,
            _norm_unit(dp.unit or ""),
        )
        series_key = _series_key(dp)
        key = (*marker_key, series_key)
        series.setdefault(key, []).append((rdate, dp))
        peer_series.setdefault(marker_key, set()).add(series_key)

    for entries in series.values():
        entries.sort(key=lambda item: (item[0] or datetime.min, item[1].id))

    for i, finding in enumerate(findings, start=1):
        key = flag_marker.get(i)
        entries = series.get(key) if key else None
        if not entries:
            continue
        dp = flag_dp[i]
        finding["value"] = dp.value
        finding["unit"] = dp.unit
        finding["ref_low"] = dp.ref_low
        finding["ref_high"] = dp.ref_high

        ordered_dates = [rdate for rdate, _dp in entries]
        safe_chronology = (
            len(entries) >= 2
            and len({entry_dp.report_id for _rdate, entry_dp in entries}) == len(entries)
            and all(date is not None for date in ordered_dates)
            and all(
                later > earlier
                for earlier, later in zip(ordered_dates, ordered_dates[1:])
            )
        )
        has_sibling_series = len(peer_series.get(key[:3], set())) > 1
        if safe_chronology:
            finding["n_measurements"] = len(entries)
            finding["trend_first"] = entries[0][1].value
            finding["trend_last"] = entries[-1][1].value
        elif len(entries) == 1 and not has_sibling_series:
            # Preserve the existing single-measurement context shape only when
            # there is no sibling result column that could be confused with it.
            finding["n_measurements"] = 1
            finding["trend_first"] = dp.value
            finding["trend_last"] = dp.value
        # For multiple ambiguous entries, or a lone point beside sibling
        # series, deliberately omit n_measurements and trend_first/trend_last:
        # no chronological claim is justified.

        latest_date = flag_date[i]
        if latest_date is not None:
            finding["latest_date"] = latest_date.strftime("%d.%m.%Y")
    return findings


def refresh_risk_flags(session: SASession, llm=None, lang: str | None = None,
                       patient_id: int | None = None) -> int:
    """Rebuild risk flags and let the LLM rank + explain them PER PATIENT.

    ``patient_id`` limits the whole operation to one patient — detection,
    ranking AND the delete/insert. Without it the DELETE below wipes every
    patient's flags and rebuilds all of them, which means a refresh started
    from one patient's screen silently destroys another patient's risk cards
    (and, if it fails or is aborted half-way, leaves them gone). Every UI
    trigger passes the selected patient; ``None`` is only for the
    all-patient pass (tests, startup-style rebuilds).

    Detection (analyze_trends_by_patient) is deterministic and LLM-free. The
    LLM then ranks each patient's own findings separately: one assess_risks
    call per patient, selecting up to 10 findings and classifying each as
    "critical" (immediate action recommended) or "long_term" (observation
    recommended). Ranking globally (one call over every patient's flags) let a
    single patient consume the whole 10-risk budget — every other patient was
    left with zero explained flags, and the Risks tab hides explanation-less
    flags once any flag is LLM-ranked, so those patients showed no risk cards
    at all. Per patient, the budget applies per patient instead.

    If the LLM is unavailable or fails for a patient, that patient's flags
    keep their detection severities in a deterministic order (severity desc).

    IMPORTANT: the DELETE + INSERT (write lock) happens AFTER all LLM calls,
    not before. Holding SQLite's single write lock across a multi-second/
    minute HTTP request would block every other writer (UI reruns, progress
    updates) until busy_timeout expires → "database is locked" crash.
    """
    # Detection + LLM ranking are read-only — no write lock held during the
    # (slow) LLM HTTP calls. The helpers create in-memory RiskFlag objects and
    # do not persist them, so nothing reads the old rows in between.
    groups = analyze_trends_by_patient(session, patient_id=patient_id)

    from llm_client import assess_risks, is_job_aborted

    ranked_all: list[RiskFlag] = []
    aborted = False
    for _patient_id, flags in groups:
        if is_job_aborted():
            # User aborted: stop issuing LLM calls and skip the write phase
            # entirely so old flags stay untouched.
            aborted = True
            break
        ranked: list[RiskFlag] | None = None
        if llm:
            findings_data = _build_findings_with_context(session, flags)
            patient = session.get(Patient, _patient_id)
            profile = patient_profile_dict(patient) if patient is not None else None
            try:
                risks = assess_risks(llm, findings_data, lang=lang, profile=profile)
            except Exception:
                risks = []
            if risks:
                ranked = _apply_llm_ranking(flags, risks)
        if ranked is None:
            # No LLM assessment for this patient: keep detection severities,
            # deterministic order — mirrors the no-LLM path of
            # refresh_patient_risk_flags() (no random shuffle: a shuffled
            # order re-shuffles on every run and re-writes every rank).
            ranked = sorted(flags, key=lambda f: (f.severity or 0), reverse=True)
        for rank, flag in enumerate(ranked, start=1):
            flag.rank = rank
            ranked_all.append(flag)

    if aborted:
        return 0

    # Only now take the write lock — for as short a time as possible.
    # Scoped to the refreshed patient's own reports: deleting the whole
    # risk_flags table here would wipe patients this run never analysed.
    if patient_id is not None:
        scoped_report_ids = [
            rid for (rid,) in session.query(Report.id)
            .filter(Report.patient_id == patient_id).all()
        ]
        if scoped_report_ids:
            session.query(RiskFlag).filter(
                RiskFlag.report_id.in_(scoped_report_ids)
            ).delete(synchronize_session=False)
    else:
        session.query(RiskFlag).delete(synchronize_session=False)
    for flag in ranked_all:
        session.add(flag)
    session.commit()
    return len(ranked_all)


def _apply_llm_ranking(flags: list[RiskFlag], risks: list[dict]) -> list[RiskFlag]:
    """Order flags by LLM rank, apply urgency-based severity and explanations.

    `risks` is the LLM's ranked list (rank 1 first) with 1-based indices into
    `flags`. Flags not referenced by the LLM are appended after the ranked
    ones in their original order.
    """
    by_index = {i: f for i, f in enumerate(flags, start=1)}
    ranked: list[RiskFlag] = []
    used: set[int] = set()
    for risk in risks:
        idx = risk.get("index")
        if not isinstance(idx, int) or idx in used or idx not in by_index:
            continue
        flag = by_index[idx]
        urgency = risk.get("urgency")
        if urgency == "critical":
            flag.severity = 3
        elif urgency == "long_term":
            # Long-term observation is explicitly *not* critical.
            if (flag.severity or 0) >= 3:
                flag.severity = 2
        flag.explanation = risk.get("explanation")
        ranked.append(flag)
        used.add(idx)

    for i, flag in enumerate(flags, start=1):
        if i not in used:
            ranked.append(flag)
    return ranked
