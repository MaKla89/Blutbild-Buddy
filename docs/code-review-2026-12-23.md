# Code review — 2026-12-23

## Scope and baseline

Read-only review of the `Blutbild-Buddy` project at commit `7165386`.

- No application source files were changed during the review.
- All reproductions used temporary databases, temporary files, and synthetic records; no real patient data or live Docker database was accessed.
- Both test-suite orders passed: **645 tests, 0 failures/errors, 3 skipped**.
  - Explicit suite: `python test_blutbild_buddy.py`
  - Discovery order: `python -m unittest test_blutbild_buddy`
- This document records the findings; it does not implement the recommended fixes.

## Confirmed defects and reproduced behaviors

### 1. Reference-range migration can erase valid severe-low data

**Location:** `database.py:_migrate_fix_implausible_ref_ranges()` (`:1101`)

The migration clears both reference bounds and `is_abnormal` whenever `value < ref_low / 5`. A magnitude threshold alone cannot distinguish corrupted reference data from a genuine critical result.

**Reproduction:** a synthetic leukocyte row with value `0.5`, unit `10³/µl`, and range `4.0–10.0` was initially abnormal. After migration it became `(0.5, None, None, False)`.

**Recommended direction:** remove the broad magnitude heuristic or restrict it to a known corrupted unit/name signature, with review or audit. Add a severe-low regression test.

### 2. Manual reference-range edits ignore an explicitly supplied unit

**Location:** `database.py:update_data_point()` (`:1606`); parser at `database.py:_parse_ref_range()` (`:3827`)

`update_data_point()` discards the unit returned by `_parse_ref_range()`. An explicitly unit-qualified range is therefore stored under the row's existing unit without conversion or rejection.

**Reproduction:** a glucose row stored in `mg/dl` was edited with `ref_range="4-6 mmol/l"`. The result was `applied`, but the unit remained `mg/dl` and the stored bounds were `4.0` and `6.0`.

**Recommended direction:** convert an explicitly unit-qualified range into the row's unit or reject the mismatch. Define and test simultaneous value/unit/range edit semantics.

### 3. Multi-row finding fixes can be partially applied and marked fully applied

**Location:** `database.py:_apply_data_point_fix()` (`:4451`) and `database.py:apply_data_quality_finding()` (`:4817`)

`_apply_data_point_fix()` returns success when any target updates. `apply_data_quality_finding()` then marks the finding `applied` and clears review quarantine for all target rows, including rows that were not changed.

**Reproduction:** two quarantined rows for canonical `Glukose (nüchtern)` were targeted by one pending `set_unit → mmol/l` finding:

- Row 1: unit `mg/dl`, value `100.0`, range `70–100`.
- Row 2: unit `None`, value `5.0`, range `3.9–5.6`.

The result was `status="applied"`, `detail="1 data point(s) updated"`. Row 1 converted to approximately `5.5556 mmol/l`; row 2 remained `5.0` with unit `None`, but its review quarantine was cleared. A second probe with row 2's unit set to `foo` produced the same overall result while row 2 remained unchanged.

**Recommended direction:** require all targets to succeed before marking the finding applied, or return explicit per-row applied/skipped results. Keep the finding pending for skipped rows and clear quarantine only for successfully updated rows.

### 4. Blank extraction entries silently disappear

**Location:** `extractor.py:process_new_pdfs()` (`:1113`)

The `if not entry.name` guard skips an entry without creating a `DataPoint`, `ExtractionEntry`, or finding.

**Reproduction:** a mocked full extraction with one `BiomarkerEntry(name="", value=123.0, ...)` produced:

- Processed files: `['blank.pdf']`
- Report count: `1`
- Data-point count: `0`
- Finding count: `0`
- Pending-upload count: `0`

The report was marked processed and the uploaded PDF queue row was consumed, while the measurement left no review trail. Whitespace-only names were not separately reproduced, but the same truthiness guard does not reject them.

**Recommended direction:** strip names before validation and quarantine such entries with an explicit finding/review record, or fail extraction with a visible error instead of silently succeeding. Add empty and whitespace-only regression tests.

### 5. Qualitative rows cannot receive a `set_unit` finding fix

**Location:** `database.py:_apply_data_point_fix()` (`:4451`)

The `set_unit` branch skips rows with `dp.value is None` before notation-equivalence handling or relabeling. This is inconsistent with `_set_dp_unit()`, which supports qualitative relabeling.

**Reproduction:** a qualitative `ALT (GPT)` row with `value=None`, unit `mg/dl`, and a pending `set_unit → U/l` finding was skipped. The result was `status="skipped"` with detail `no data point could be updated (unsupported unit conversion?)`; the unit remained `mg/dl`.

**Recommended direction:** route qualitative rows through the shared relabel logic instead of skipping them.

### 6. All-Values overwrites duplicate measurements within one report series

**Location:** `ui/queries.py:_matrix_rows()` (`:311`), assignment at `:363`

The value lookup is keyed by `(marker, unit, report series)` without data-point or extraction-entry identity. A later row overwrites an earlier row in the same series.

**Reproduction:** report 1 dated `2024-01-01` contained two `Glukose` / `mg/dl` rows with values `10.0` and `20.0`, the same series metadata, and references `70–100`. Report 2 dated `2024-02-01` contained value `30.0` and references `80–90`.

The resulting lookup contained only:

- `(Glukose, mg/dl, (1, 0)) -> 20.0`
- `(Glukose, mg/dl, (2, 0)) -> 30.0`

The `10.0` measurement was lost from the matrix.

**Recommended direction:** include a stable row/entry identity in the matrix key or explicitly detect and surface duplicates rather than silently overwriting them.

### 7. All-Values applies one latest reference range to every historical date

**Location:** `ui/queries.py:_matrix_rows()` (`:366`) and `ui/tabs/all_values.py`

`ref_lookup[(cname, unit)]` overwrites earlier ranges as rows are iterated. The final range is the latest row's range for that marker/unit. `all_values.py` uses this single range for displayed reference columns, highlighting, and XLSX export.

**Reproduction:** the same matrix fixture produced `ref_lookup == {('Glukose', 'mg/dl'): (80.0, 90.0)}` even though report 1 stored `70–100`.

**Recommended direction:** retain per-measurement reference bounds and preferably per-cell abnormal state, or explicitly define and label a latest-range display policy without applying it retrospectively to historical cells.

### 8. Disabling one artifact deletes all artifact risk flags for its report

**Location:** `database.py:set_report_artifact_disabled()` (`:2115`)

The delete query filters only by `report_id` and `category="report_artifact"`; `RiskFlag` has no artifact identity. Disabling one artifact therefore removes sibling artifact flags.

**Reproduction:** a synthetic report had two artifacts and two artifact flags. After disabling the first artifact, the artifact-flag count was `0`.

The normal Detail-tab flow calls `refresh_patient_risk_flags()` afterward, which may regenerate active sibling flags. That is a mitigation, not a fix for the database API, other callers, or refresh failures.

**Recommended direction:** add a stable artifact identity to flags or otherwise target only the disabled artifact, then regenerate the affected flags.

### 9. Same-patient merge deletes the patient — API-level defect

**Location:** `database.py:merge_patients()` (`:2792`)

There is no early `source_patient_id == target_patient_id` guard. With identical IDs, `source` and `target` are the same row and `session.delete(source)` deletes the patient.

**Reproduction:** a same-ID merge returned `source_deleted=True`; the patient no longer existed afterward.

`ui/tabs/patients.py` currently blocks this combination in the normal UI, so this is an API robustness/data-loss defect rather than a demonstrated normal-button path. The write API should fail closed immediately for identical source and target IDs.

### 10. Unit-qualified display labels collide across distinct measurement groups

**Location:** `ui/helpers.py:marker_label()` (`:300`), consumed by `ui/tabs/overview.py` and `ui/tabs/all_values.py`

For `("HbA1c (%)", None)` and `("HbA1c (%)", "%")`, `marker_label()` returns exactly `HbA1c (%)` for both. Overview builds favorites/options by label and uses `next(...)` to select a series, so one group can shadow another. All-Values uses labels as pivot/disabled-state keys, allowing rows or disabled states to collide. Trends already has collision-aware `_unique_variant_label()` handling, but the other tabs do not.

**Reproduction:** the two pairs produced one distinct label for two measurement groups.

**Recommended direction:** use stable `(canonical_name, unit)` keys internally and collision-aware display labels. Because favorites persist exact label strings, any label-format change needs a favorites migration or compatibility plan.

### 11. Missing-unit backfill applies an uncontextualized default range

**Location:** `database.py:backfill_reference_ranges()` (`:4059`)

Conversion is attempted only when both the data-point unit and registry unit are present. With `dp.unit=None`, default numeric bounds are applied directly. This is confirmed risky behavior, although the fallback may be intentional product design because extraction permits missing units.

**Reproduction:** a synthetic glucose row with `value=5.0`, `unit=None`, and missing bounds produced `(None, 70.0, 100.0, True)` for `(unit, ref_low, ref_high, is_abnormal)`.

**Recommended direction:** skip missing-unit rows or require explicit confirmation of the assumed unit. Add a regression test documenting the chosen policy, plus coverage for partial ranges and accurate update counts.

## Remaining candidates — not confirmed normal-UI bugs

These should remain triage/hardening items rather than being presented as reproduced defects:

- `llm_jobs._job_verify_extraction()` returns `error` when any page fails. Whether that should be `partial` is a status-policy decision; its comments are stale relative to `_run_job()`'s current `warning → partial` mapping.
- A custom synchronous job runner that bypasses `_run_job()` can leave `_active_kinds` reserved. No production custom-runner call site was found; this is test-hook/API hardening.
- `extractor.py` imports `REPORTS_DIR` by value while other code uses `config.REPORTS_DIR`; production values currently agree, but this is a path/test-isolation cleanup.
- Simultaneous value/unit/range edits need defined semantics and regression tests: `update_data_point()` parses fields using the old unit, while `_review_corrected_values()` uses the updated probe unit.
- Trends/Overview can show multiple series at the same effective date without distinguishing them. This is a UX ambiguity, not a reproduced data-loss defect.
- Chat/job ownership, pending-upload filename handling, and multi-target `set_value`/`swap_value_ref_range` remain API-hardening candidates; normal UI paths generally enforce matching identities or safe filenames.

## Cleanup priorities

1. Add regression tests for the reproduced cases, register any new `TestCase` in the explicit suite, and run both test orders.
2. Fix the data-integrity defects first: migration, manual range editing, partial finding application, and silent blank-entry loss.
3. Address the All-Values matrix overwrite/reference collapse, artifact-flag deletion, and same-patient merge API protection.
4. Resolve display-label collisions and explicitly choose the missing-unit backfill policy.
5. Incrementally modularize the large modules, unify duplicated range/value parsers, remove dead auto-merge code, refresh stale documentation such as `docs/consumer-ux-overhaul.md`, and address the discovery-order unclosed-SQLite-connection warnings.

## Suggested remediation order

1. Stop data loss and incorrect storage: findings 1–5.
2. Prevent silent UI/data loss: findings 6–8.
3. Harden destructive/API boundaries and disambiguate measurement groups: findings 9–11.
4. Add regression coverage and cleanup only after the high-priority fixes are verified.
