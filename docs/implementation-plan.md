# Implementation plan — extraction safety and human review

Status: **Phases 1–6 and Phase 9 complete; v0.9.0 release prepared**
Baseline: `54dce3c` (historical phase baseline)
Current release HEAD: `51e9fc5` (two local commits unpushed)
Last updated: 2026-12-23

Main cleanup on 2026-12-23: the `overhaul/consumer-ux-review` branch was removed. Only five advanced-app safety commits were retained (`ee0ca05`, `ce1604c`, `c9d423c`, `f1ef51e`, `9381eb5`). The consumer frontend, consumer navigation, and overhaul-only page-review/evidence implementation were not carried over. The Phase 9 work below is implemented in the existing single `app.py` interface.

Historical cleaned-main validation: **645 tests, 0 failures/errors, 3 skipped** in both required orders.
Current review validation on clean `1b90abd`: **670 tests, 0 failures/errors, 3 skipped** in both required orders.
Phase 9 tagged v0.8.7 validation: **688 tests, 0 failures/errors, 3 skipped** in both required orders.
v0.9.0 working-tree validation: **702 tests, 0 failures/errors, 3 skipped** in both required orders.

Phase 1 verification: **516 tests, 0 failures, 3 skipped** in both required orders.
Phase 2 verification: **543 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.1 verification: **551 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.2 verification: **558 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.3 verification: **566 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.4 verification: **572 tests, 0 failures, 3 skipped** in both required orders.
Phase 4 verification: **588 tests, 0 failures, 3 skipped** in both required orders.
Phase 5 verification: **618 tests, 0 failures, 3 skipped** in both required orders.
Phase 6 verification: **637 tests, 0 failures, 3 skipped** in both required orders.

This plan is the resumable source of truth. Update the phase/step status after each completed unit of work. Local commits are made at phase boundaries; do not commit unrelated user changes.

## Phase 1 — Patient isolation and destructive workflow safety

Status: **complete**

- [x] **1.1 Fail closed for patient-scoped extraction**
  - Resolve the patient before selecting files.
  - Never fall back to a folder scan or PDF-name patient attribution for a patient-scoped request.
  - Add regression coverage for deleted/missing patient IDs.
- [x] **1.2 Coordinate patient merge/delete with active jobs**
  - Prevent merge/delete while relevant jobs are active, or explicitly rebind/cancel them safely.
  - Surface the reason in the Patients UI.
- [x] **1.3 Scope no-patient job views**
  - Separate app-level jobs (`patient_id IS NULL`) from all-patient queries.
  - Fix the global strip, jobs list, abort controls, and clear-finished behavior.
- [x] **1.4 Fix upload ownership and queue lifecycle**
  - Scope uploader state by patient and clear it on patient switch.
  - Process only newly added files; do not silently reassign pending uploads.
  - Keep pending uploads until activation or explicit discard.
  - Include pending uploads in PDF deletion safety checks.
  - Resolve duplicate uploads instead of leaving them queued forever.
- [x] **1.5 Fix destructive cleanup**
  - Prevent deleted chat conversations from receiving orphaned answers, including after SQLite reuses a conversation id.
  - Delete or explicitly detach report-scoped health summaries.
- [x] **1.6 UI/data-model robustness**
  - Handle patients with reports but no measurements in Trends.
  - Make generated descriptions/interpretations unit-aware or explicitly marker-level.
- [x] **1.7 Phase 1 verification and commit**
  - Run focused and full tests in both orders.
  - Commit Phase 1 changes locally.

## Phase 2 — Fail-safe extraction validation

Status: **complete**

- [x] **2.1 Multi-column validation**
  - Add stable extraction-entry identity.
  - Reject/flag duplicate marker/result-column assignments.
  - Require valid `column_index` for multiple result columns.
  - Handle missing layouts without silently losing series information.
  - Prevent matrix overwrites through unique series identity.
- [x] **2.2 Malformed values and validator failures**
  - Distinguish qualitative values from parse failures.
  - Create findings for malformed values instead of silently storing `None`.
  - Record validator exceptions and quarantine affected rows.
- [x] **2.3 Confidence handling**
  - Persist confidence, raw reading, and validation/review status.
  - Treat missing/unparseable confidence as unknown, not clean.
  - Remove contradictory confidence examples from prompts.
  - Exclude unreviewed uncertain values from charts, risks, summaries, chat, and exports.
- [x] **2.4 Second-pass audit**
  - Allow independent audit evidence for rows flagged during extraction.
  - Preserve previous verify findings for failed pages.
  - Report failed audit coverage as error/partial, not done.
  - Verified: 537 tests, 0 failures, 3 skipped in both required orders.
- [x] **2.5 Batching, normalization, and job status**
  - Require page indices for multi-page batches or retry page-by-page.
  - Surface normalization failures and unresolved markers.
  - Rerun relevant validation after canonical-name changes.
  - Use error/partial status for failed required validation.
  - Verified: 543 tests, 0 failures, 3 skipped in both required orders.
- [x] **2.6 Phase 2 verification and commit**
  - Run focused and full tests in both orders.
  - Commit Phase 2 changes locally.
  - Verified: 543 tests, 0 failures, 3 skipped in both required orders. AGENTS.md documents the new "partial" job status (level→status mapping under Background LLM jobs); stale comments about the level mapping fixed.

## Phase 3 — Staged human review gate and UI

Status: **complete (3.1 + 3.2 + 3.3 + 3.4 done)**

- [x] **3.1 Staging data model**
  - Keep report metadata/raw extraction JSON.
  - Add extraction-entry review records with stable identity, raw/parsed values, source location, confidence, validation results, and review status.
  - Link findings to review entries and activated data points.
  - Migrate existing measurements as confirmed/legacy.
  - Delivered: new `ExtractionEntry` table (`entry_uid` stable identity + synthetic legacy ids, `page_idx`/`position`/`column_index`/series fields, `value_raw` + parsed value/unit/ref, `confidence`, `review_status` pending|confirmed|corrected|rejected|legacy, `activated_data_point_id`); `DataQualityFinding.extraction_entry_id` link; idempotent `backfill_extraction_entries()` (clean → legacy, quarantined → pending) and `backfill_finding_entry_links()` (single-data-point findings only), run at migration and after extraction/reprocess; merge moves entries, delete removes them, reprocess deletes them with the reports (finding links nulled first) and re-projects after restore. New `TestExtractionEntryStaging` (7 tests) + reprocess restore test. Verified: 551 tests, 0 failures, 3 skipped in both required orders.
- [x] **3.2 Extraction workflow**
  - Extract into staging without creating active measurements.
  - Run deterministic validation and optional audit before activation.
  - Build a review queue for uncertain/ambiguous/high-impact entries.
  - Activate confirmed values in one transaction; recompute abnormality before risks/summaries.
  - Exclude pending values from all analysis and exports.
  - Delivered: opt-in `staged=True` extraction writes pending `ExtractionEntry` rows and entry-linked findings; deterministic and second-pass audit findings map by `(page_idx, position)`; patient-scoped `review_extraction_entry()` and `bulk_review_extraction_entries()` implement Confirm/Correct/Reject, abnormality recomputation, corrected flags, finding dismissal, and backfilled-row reuse. Staged jobs skip risk refresh and summary generation until activation; report deletion removes entry-linked findings and entries. `acknowledge` findings no longer suppress independent audit evidence. The Mapping review queue is delivered in 3.3. Verified: 558 tests, 0 failures, 3 skipped in both required orders.
- [x] **3.3 Review UI**
  - Add a review queue to Mapping with flagged/low-confidence/ambiguous/audit filters.
  - Show source page/crop beside raw and parsed values, unit, range, column/date, confidence, and reasons.
  - Provide Confirm, Correct, Reject, and Bulk confirm clean actions.
  - Use highlights only for flagged values; treat model boxes as hints.
  - Delivered: cached ORM-free `review_entries()` queries enforce patient ownership on both entry and report; the Mapping queue shows source/series/raw/parsed/readings, confidence, reasons and lazily rendered source pages. Confirm/Correct/Reject use the patient-scoped review API, while bulk confirmation only activates visible, evidence-free entries with explicit confidence >= 0.5 (missing confidence remains unknown). Entry-linked findings no longer appear through the incompatible legacy DataPoint fix path. Settings now includes the opt-in `staged_review` switch (default off), captured in background-job snapshots. Added eight focused regression tests; verified 566 tests, 0 failures, 3 skipped in both required orders.
- [x] **3.4 Phase 3 verification and commit**
  - Test confirm/correct/reject activation and reprocess decision preservation.
  - Run focused and full tests in both orders.
  - Commit Phase 3 changes locally.
  - Delivered: reprocess snapshots complete review entries and finding links; failed extraction restores them with fresh ids, while successful extraction reapplies confirmed/corrected/rejected/pending decisions by stable source identity. Unmatched decisions are reported, and pending entries gate risk/summary regeneration. Rejection keeps the disabled DP synchronized with the rejected reading. Added six regression tests (21 reprocess tests total); verified **572 tests, 0 failures, 3 skipped** in both required orders.

## Phase 4 — Regression coverage and rollout safeguards

Status: **complete**

- [x] **4.1 Regression coverage**
  - Cover duplicate/missing columns, malformed values, missing layouts, low confidence, validator/normalization failures, partial audit failure, batch ordering, patient switching, upload ownership, deletion, and no-patient job scoping.
  - Delivered: staged artifact-only extraction and explicit activation coverage; enabled-but-quarantined measurement-count coverage; and reprocess coverage distinguishing staged artifact quarantine from manual disabling. Existing reprocess, upload, patient-isolation, staged-review, extraction, and chat regressions remain green.
- [x] **4.2 Rollout safeguards**
  - Enable the review gate for new extractions behind a feature flag.
  - Keep existing data confirmed/legacy unless reprocessing is explicitly requested.
  - Document migration and operational behavior.
  - Delivered: `ReportArtifact.needs_review` quarantines staged narrative findings without overloading the manual `is_disabled` toggle. Risk, summary, and chat artifact queries exclude review-pending rows; the Detail toggle is the explicit activation path and clears the quarantine. Failed reprocess restores preserve both flags, while direct-mode re-extraction does not inherit an old staged quarantine. `data_point_count()` now excludes enabled-but-quarantined measurements; per-report administrative all-row counts remain unchanged. The migration adds the column with `False` for legacy artifacts.
- [x] **4.3 Final verification and commit**
  - Run both test orders and inspect the final diff.
  - Commit Phase 4 changes locally.
  - Verified: **588 tests, 0 failures, 3 skipped** in both required orders; the legacy `report_artifacts` migration check passed; touched-file editor diagnostics and `git diff --check` were clean.

## Phase 5 — UI state, explicit settings, and chat retry/regeneration

Status: **complete**

### 5.1 Triage the three earlier high findings

- [x] **Trends conditional unit picker — not reproduced.** AppTest probes switching between a multi-variant marker and a single-variant marker kept the top-level tab bar at container slot `[4]`; the unit picker appeared only when there was more than one variant. The picker is inside the Trends tab body, below the top-level tab bar. Keep the conditional picker and the existing `test_single_group_marker_shows_no_unit_subpick` behavior. Do **not** add an always-rendered disabled selectbox without a new reproduction, because that would change the intended UI and contradict the existing regression test.
- [x] **Reports delete picker — crash not reproduced; state isolation still needs hardening.** Switching Alice/`alice.pdf` to Bob/`bob.pdf` reset the picker to Bob's report without an exception in AppTest. The global `_delete_report_select` key is nevertheless unnecessary shared state and filename-based options are fragile. Treat this as a patient-scope/stability fix, not as a proven crash or cross-patient authorization bug; `delete_report(..., patient.id)` must remain the ownership check.
- [x] **Slider stale state — reproduced as a state correctness issue, not a guaranteed exception.** An isolated helper probe retained out-of-range values in the keyed slider state even though the separate `value_key` was clamped. The real-app report-deletion probe did not raise an exception. The probes also confirmed that Overview and Trends can overwrite each other's shared value because all tab bodies render on every rerun. The fix must normalize the actual widget key, not merely claim a crash fix.

### 5.2 High finding 2 — stable, patient-scoped report deletion

- [x] Replace the filename-keyed global delete selectbox with report IDs as option values, displayed with filename/date labels, and use a patient-scoped widget key such as `delete_report_{patient.id}`. Report IDs avoid collisions when two patients have the same filename.
- [x] Before rendering the selectbox, remove or reset a saved selection that is not in the current patient's report IDs. Explicitly choose the first report as the fallback and render an empty/disabled state when there are no processed reports; never call the delete dialog with a missing selection.
- [x] Capture the selected report's id, filename, and count when opening the dialog. On confirmation, re-query by both report id and `patient.id`, then call the existing patient-scoped `delete_report`; show a warning instead of raising if the report disappeared or belongs to another patient. Clear/reset stale selection state after deletion.
- [x] Add AppTest coverage for disjoint filenames, identical filenames across patients, patient switching, deletion of the selected report, an empty report list, and confirmation with a stale/missing selection. Assert that no other patient's report is deleted.
- Verification: the three new AppTest regressions pass; existing report UI and patient-ownership deletion tests pass (4/4 in the focused follow-up).

### 5.3 High finding 3 and related finding 4 — correct date-range state

- [x] Normalize both the canonical `value_key` and the actual `slider_key` before calling `st.slider`. A keyed widget can retain its old state and ignore `value=` on later runs; clamping only a local/canonical value is insufficient.
- [x] Define one normalization path for invalid types, missing values, dates outside the current bounds, reversed start/end, empty ranges, and single-date ranges. Clamp valid dates into `[min_date, max_date]`, order the endpoints, and fall back to the current full range for malformed state. Preserve `(None, None)` when no dates exist and the existing single-date behavior when the bounds coincide.
- [x] Resolve the Overview/Trends synchronization explicitly. Preserve their intended shared per-patient range with one canonical value and slider `on_change` callbacks, while retaining separate widget keys. Synchronize each widget from the canonical value before rendering; do not let the later-rendered tab's returned value overwrite a user's change. Keep Chat's range independent through its existing chat-scoped canonical key.
- [x] Add regression tests for stale keyed state after report deletion, moving Overview and then Trends (and vice versa), Chat remaining independent, patient switching, malformed/reversed state, and empty/single-date ranges. Assert both the returned range and the keyed widget state stay valid and synchronized.
- Verification: six focused slider regressions pass; the full `TestUiBehaviourAppTest` class passed 59/59 before the final patient-switch test was added, and chat tests passed 23/23.

### 5.4 Medium finding 5 — explicit LLM/PDF settings save

- [x] Separate draft widget values from active saved values. Keep the existing keys as active/saved values for worker and direct-caller compatibility, add `draft_*` widget keys initialized from them, and add one explicit Save/Apply action with DE/EN success and validation feedback.
- [x] Save LLM connection settings (base URL, model, API key, timeout), PDF settings (DPI, batch size), and `staged_review` as one explicit apply operation. Validate values before committing them to the active keys; preserve the `staged_review` default of `False`. The biomarker registry editor keeps its separate Apply flow.
- [x] Keep `_capture_config_snapshot()` reading the active/saved keys, so an unsubmitted `draft_*` edit cannot silently affect a new background job. Existing jobs keep their already-captured `config_json` snapshots.
- [x] Keep Test Connection asynchronous and make it test the **current draft values** through an explicit per-job config snapshot override, without implicitly saving them. The button/label states that testing does not apply settings; Save/Apply is the only action that changes active values. The connection test never blocks the script or reads `st.session_state` in the worker.
- [x] Replace the misleading “applied live” caption with save/apply guidance and add translations for the new feedback. Tests prove unsaved drafts do not affect job snapshots, Save activates all values, Test Connection uses the documented draft behavior, invalid values are rejected visibly, and existing snapshots remain unchanged.
- Verification: three new focused regressions pass; the complete job, behavioral UI, and translation groups passed 82/82.

### 5.5 Chat with your data — resend/regenerate the last turn

- [x] Add one patient/conversation-scoped **Regenerate / resend** action beside the chat input. If the final visible message is an assistant answer, regenerate the answer to its immediately preceding user question. If the final visible message is an unanswered user question, resubmit that same question without adding a duplicate user row. Disable the action when there is no valid target or an answer/job is pending.
- [x] Build the LLM payload from the transcript through the target user turn, excluding the answer being regenerated and any superseded turns. Rebuild measurement and artifact `data_context` from the current chat date window at submission time. Preserve the existing patient ownership, `(kind, patient_id)` kind lock, conversation-creation token, and idempotent adoption checks.
- [x] Before submitting, adopt any finished answer belonging to the target, or disable the action until the existing poll has adopted it. Never discard an unadopted answer while preparing a regeneration.
- [x] Pass explicit replacement identity in the new `chat_answer` job params (the target assistant message and, when available, its job id). While the replacement is pending, keep the previous visible answer/question and disable further chat input/regeneration; poll using the existing fragment pattern.
- [x] Add nullable `ChatMessage.superseded_at` and `superseded_by_job_id` columns with a default-safe migration. On successful adoption, atomically set both on the targeted old assistant message and insert the new assistant message. Transcript rendering and LLM history queries filter `superseded_at IS NULL`, leaving exactly one visible answer per turn. Retain the old row for audit/idempotence so an old job cannot append a second visible answer later. If the target is missing or stale, fail safely rather than appending a duplicate. A persistent `replaces_job_id` link also suppresses stale old-job adoption.
- [x] On error, empty answer, abort, or interruption, leave the previous visible answer or unanswered question intact and show the existing error/warning; allow a later retry. Update every adoption path, including `clear_finished_llm_jobs()`, to respect superseded/replaced answers as well as the tab poll.
- [x] Add DE/EN labels and feedback for regeneration/resend. Add tests for final-answer regeneration, unanswered-question resend without a duplicate user row, pending locks, failed/empty/aborted attempts, stale old-job adoption and finished-job cleanup, conversation identity/patient scoping, and exactly one visible answer after repeated regeneration.
- Verification: **35 focused chat/persistence tests** and **94 behavioral UI + patient-isolation tests** pass. The regressions cover replacement chains, missing/stale targets, legacy job-only targets, empty/interrupted/failed attempts, resend without a duplicate user row, pending locks, and patient scoping.

### 5.6 Phase 5 verification and rollout

- [x] Register every new test class in the explicit suite in `test_blutbild_buddy.py`'s `main()`; do not rely only on unittest discovery. The Phase 5 tests were added to existing registered classes, so no additional suite registration was needed.
- [x] Run focused UI/chat/settings tests, then both required full-suite orders: `.venv/bin/python test_blutbild_buddy.py` and `.venv/bin/python -m unittest test_blutbild_buddy`. Record the final counts and any skips in this plan.
- [x] Inspect the final diff and `git diff --check`; keep the change limited to the planned UI/state/settings/chat work and its tests/translations. Update Phase 5 status and resume notes after implementation and commit at the phase boundary.
- Verification: both required orders pass with **618 tests, 0 failures, 3 skipped** (explicit suite and unittest discovery). Focused Phase 5 chat, UI, settings, slider, and patient-isolation checks also pass.

## Phase 6 — Measurement dates and empty-window Chat

Status: **complete**

- [x] Add one shared `database.measurement_date()` SQL expression: `coalesce(DataPoint.result_date, Report.report_date)`. Use it for measurement series, date filters/order, slider bounds, matrix labels, mapping/risk displays, Chat context, historical summaries, and background interpretation/data-quality queries.
- [x] Keep report dates for report/document management and report artifacts. Include dated result series on otherwise undated reports, while excluding values with no timestamp at all from dated views.
- [x] Remove the Chat early return that hid the conversation picker, transcript, New Conversation button, and composer in an empty window. Keep those controls visible, disable and guard composer/regeneration submission when no context exists, and restore the composer when the window is widened.
- [x] Add and register regressions for series/Chat/matrix dates, analyzer latest values, historical summaries, undated reports, report-date fallback, and empty-window Chat recovery.
- Verification: both required orders pass with **637 tests, 0 failures, 3 skipped** (explicit suite and unittest discovery). Focused analyzer, historical-data, job, Chat, and AppTest suites also pass; `git diff --check` is clean.

## Phase 9 — Extraction semantics and review lifecycle

Status: **complete; included in tagged v0.8.7**

Review baseline: clean commit `1b90abd`; both required test orders passed with **670 tests, 0 failures/errors, 3 skipped** on 2026-12-23. Severities below are absolute, not relative to other findings. All seven review findings are addressed in the tagged v0.8.7 release.

### 9.1 Reference-range input and storage model

The database already has nullable `DataPoint.ref_low` and `DataPoint.ref_high`; the proposed change is primarily to the LLM/input schema and parsing policy, not a mandatory storage rewrite.

- [x] Accept optional `reference_low` and `reference_high` fields in addition to the existing raw range text. Map them to the existing nullable bounds; support two-sided and one-sided ranges.
- [x] Add optional `reference_unit` and `reference_raw`; preserve the printed reference for audit/display and retain a trailing unit instead of discarding it.
- [x] Add optional `reference_status`: `missing` only when the report genuinely omits a reference, plus `qualitative` and `unparseable` (and a normal/numeric state if needed). Do not collapse these states into "no reference".
- [x] Preserve one-sided semantics: `< 5` → `reference_low=None`, `reference_high=5`; `> 120` → `reference_low=120`, `reference_high=None`. Keep the raw text and expose the bounds in review UI.
- [x] Do not use a registry default for a qualitative or unparseable printed reference. Use a default only when the reference is genuinely absent and the marker/unit context is compatible; otherwise leave bounds unknown and require review. Apply the same policy to extraction, manual edits, backfills, and reprocessing.
- [x] Preserve measurement comparison semantics separately from range parsing. An operator such as `>100` must not be silently coerced to `100.0` and then classified as normal; store an explicit operator/qualifier or quarantine the value with a finding.

Delivered: the extraction schema and prompts carry raw/comparison readings and structured reference metadata; `DataPoint`/`ExtractionEntry` persist the reference audit fields, with migrations, backfill projection, manual-edit handling, and reprocess snapshot/restore.

### 9.2 Confirmed findings and required fixes

1. **Critical — measurement comparison operators are discarded.** `schemas.py:_parse_value` strips `<`, `>`, `<=`, `>=`, `≤`, and `≥`. Reproduction: `>100` with `mg/dl` and reference `70-100` was stored as `100.0`, `is_abnormal=False`, with no finding. **Required fix:** preserve the operator/qualifier or fail closed to review; add the regression above. **Range split:** does not fix this; it concerns the measurement value, not the reference range.
2. **Critical — unitless measurements can receive unit-qualified defaults.** The extraction fallback can call `config.get_default_ref_range` with `unit=None` and still use registry numeric bounds/default unit. Reproduction: glucose `5.5`, no unit/reference, stored bounds `70–100`, `is_abnormal=True`, no finding. **Required fix:** make fallback unit-aware and consistent with `backfill_reference_ranges`; do not compare a unitless value with a unit-qualified default. **Range split:** helps only together with explicit unit/status handling; splitting alone does not fix it.
3. **High — printed reference information is lost or misclassified.** Qualitative/unparseable text such as `n.a.` is treated as missing and replaced by defaults; a trailing unit in `70-100 mg/dl` is discarded. **Required fix:** implement `reference_raw`, `reference_status`, and `reference_unit`; never silently substitute a default for a printed but unusable reference. **Range split:** directly supports the raw/status/unit representation and one-sided bounds, but still needs the fallback policy change.
4. **High — pending column/layout findings fail open.** A pending `column_swap`/`set_ref_range` finding can leave `needs_review=False`; `queries.patient_values()` then includes the affected abnormal rows. **Required fix:** enforce a fail-closed quarantine policy for pending findings that affect measurement/layout interpretation and exclude quarantined rows from every analysis path. **Range split:** unrelated.
5. **High — reprocessing leaves stale on-demand findings that can edit replacement rows.** `_job_reprocess_pdfs` deletes old `DataPoint` rows but only removes findings matching report IDs and `source in ("extraction", "verify")`. A pending `source="check"`, `report_id=NULL` finding retains old `data_point_ids`. Reproduction: after replacement row reused ID `1`, accepting `set_value=999` changed the new row to `999.0`. **Required fix:** remove or explicitly remap every finding targeting deleted report measurements, including report-NULL/check findings, in the same lifecycle transaction; prove accepting a stale finding cannot affect a replacement. **Range split:** unrelated.
6. **Medium — quarantined measurements can appear active in Detail.** `ui/tabs/detail.py` uses `not dp.is_disabled` for the active checkbox/snapshot, while analysis queries exclude `needs_review=True`. **Required fix:** make the control reflect quarantine/review state or disable/label it consistently; add AppTest coverage. **Range split:** unrelated.
7. **Medium — risk-flag visibility and severity are inconsistent.** In `ui/tabs/risks.py`, once any flag has an LLM explanation, unselected flags disappear from cards but remain in a table that drops the severity column. **Required fix:** use one visibility rule and retain severity in the table; add UI regression coverage. **Range split:** unrelated.

### 9.3 Regression and delivery checklist

- [x] Add focused tests for the exact reproductions above, including one-sided ranges, trailing reference units, qualitative references, missing units, comparison prefixes, and the malformed-value control `13.18.5` (which must remain quarantined).
- [x] Add a reprocess regression with a report-NULL `source="check"` finding targeting the old data-point ID; verify it is removed/remapped and cannot modify the replacement row.
- [x] Verify pending column/layout findings are excluded from Detail/Overview/Trends/All Values/Chat/analyzer paths as intended, and add Detail/risk UI tests. The new AppTest also proves mixed quarantined/normal reports keep quarantined rows read-only and out of the active editor.
- [x] Register every new `TestCase` in the explicit suite in `test_blutbild_buddy.py` as well as unittest discovery.
- [x] Run `.venv/bin/python test_blutbild_buddy.py` and `.venv/bin/python -m unittest test_blutbild_buddy`; record the exact counts and skips, inspect the diff, and keep `git diff --check` clean. Both orders: **688 tests, 0 failures/errors, 3 skipped**.
- [x] Update README/CHANGELOG/translations only when the corresponding behavior is implemented; keep staged review opt-in/off by default unless the product decision changes.

**Delivery note:** the critical value/unit semantics and reprocess finding lifecycle were implemented together with the range-schema representation. The original review findings above remain as the audit record; their required fixes are reflected in tagged v0.8.7.

## Resume notes

- Current phase: **v0.9.0 release prepared.** Phases 1–6 and Phase 9 are complete; Phase 9 is included in tagged v0.8.7. Local unpushed commits are `f90229c` (patient weight/height context) and `51e9fc5` (shared biomarker explanations); only the release-metadata edits remain uncommitted. Both required orders pass **702 tests, 0 failures/errors, and 3 skips**.
- Next action: **Review and commit the remaining v0.9.0 release-metadata changes when requested.**
- The v0.9.0 release adds shared general biomarker explanations and patient weight/height context. The v0.8.7 Phase 9 safeguards remain intact: comparison/raw readings and printed-reference metadata, fail-closed ambiguous column/layout readings, stale reprocess finding cleanup, and quarantined Detail rows read-only. Earlier draft safeguards remain intact: duplicate All-Values readings/per-cell ranges, selective manual/staged-review conversion, and disambiguated favorite labels. Missing-confidence semantics from Phases 1–4 remain unchanged: missing confidence is unknown, and bulk confirmation still requires explicit confidence >= 0.5.
- Step 2.5 delivered: (a) `llm_client.LLMBatchOrderError(LLMResponseError)` — `extract_pages_batch` now raises when a multi-page batch returns no page indices, mixed indices, or a count/index mismatch (empty `pages` → plain `LLMResponseError`); `extractor._extract_report_pages` catches it on both the whole-report batch and per-chunk batches and retries page-by-page via `extract_page`. Tests: `test_no_index_matching_count_ok` replaced by `test_no_index_multi_page_raises` + `test_no_index_single_page_ok`; `test_batch_order_error_retries_page_by_page`. (b) `_apply_global_normalization` returns `(changed, norm_errors, unresolved)` — a failed normalize chunk is recorded (`chunk k/n: <err>`) and appended to the job's `errors` (→ partial), never swallowed; new `_unresolved_canonical_names` (mirrors the Mapping tab's `_unregistered_markers` tiers) feeds `msg_norm_unresolved` notes through the new `process_new_pdfs(notes_out=)` param → job text `ℹ️` lines (same for reprocess). (c) rename re-validation: after a canonical rename inside `_apply_global_normalization`, `unit_known_for_marker(new_canon, dp.unit, registry)` re-runs and a category error creates a pending `set_unit` finding (`source="extraction"`, deduped against existing pending findings via `already_flagged`) — test `test_rename_exposing_unit_error_creates_set_unit_finding`. (d) Job status "partial": `_run_job` maps work-fn level "warning"→`partial` (was: anything not error → done); `_job_process_pdfs`/`_job_reprocess_pdfs`/`_job_data_quality_check` return "warning" on partial failure (process_pdfs partial text now lists each error, not just the count); `_bulk_result` deliberately keeps "success" (optional enrichment, pinned by `test_bulk_job_per_item_isolation`). UI/plumbing: `job_status_partial` translations, `ui/tabs/llm_jobs.py` transition/flash/render tuples include "partial", `clear_finished_llm_jobs` + `_risk_flags_updated_at` treat it as finished. New tests: `test_process_pdfs_partial_is_not_reported_as_done`, `test_partial_status_is_clearable_as_finished` (TestLlmJobs), partial-status expectations in the two data-quality tests.
- Step 2.4 delivered: `_job_verify_extraction` — (1) `skip_dp_ids` skips only pending extraction findings WITH a machine fix (`action != "acknowledge"`); acknowledge-flagged rows (low confidence, malformed) now get the auditor's independent evidence; (2) per-scope replacement: `failed_report_ids` + `ok_pages_by_report` track what was actually re-audited; the write phase deletes verify findings only per re-audited page (NULL-source_page findings only when the whole report was re-audited; a render-failed report is skipped entirely) — a failed page never erases last run's findings; (3) any failed page → job level "error" (was "warning" → green done). 2 new tests in `TestVerifyExtraction` (7 total).
- Step 2.3 delivered: `DataPoint.confidence`/`value_raw` (+ migration in `_migrate_data_point_review`); check (C) low confidence now quarantines (reason "low_confidence", threshold kept at 0.5); both extraction prompts: JSON example is a clean read WITHOUT `"confidence"` (the old `0.4` example anchored the model) + honest-scale prose (0.9/0.7/0.4, below 0.5 shown for review); unreported confidence stays NULL = unknown, never treated as clean; Mapping tab shows a Confidence % column; reprocess snapshot/restore carries both fields; `TestConfidencePersistence` (5 tests, registered). NOTE: memory note `confidence-threshold.md` described a 0.8 threshold + prompt fix that was never committed (lost work) — memory corrected; threshold deliberately kept at 0.5.
- Step 2.2 delivered: extractor check (M) malformed value (digits in `value_raw`, unparseable, not range-shaped, not a semi-quantitative `\d+\+` grade) → category "value" / acknowledge / quarantine "malformed_value"; validator crash in `_column_findings` no longer swallowed — quarantines the page (reason "validator_error"), records a `validation_error` finding, and appends to `errors` so the job reports partial; `cat_validation_error` label; `TestMalformedAndValidatorErrors` (5 tests, registered).
- Step 2.1 delivered: `DataPoint.entry_uid`/`needs_review`/`review_reason` (+ migration `_migrate_data_point_review`), extractor checks (8) duplicate (name,column_index), (9) missing column_index with ≥2 result cols, (10) undeclared layout with duplicate marker — each with a `quarantine` reason; quarantine plumbing in `database.py` (`_clear_review_for_data_points` on dismiss/apply/hand-edit), exclusion filters in `ui/queries.py`, `analyzer.py`, `ui/helpers.py`, `ui/tabs/chat.py`, `llm_jobs.py`; 🔍 badge in Mapping tab; `TestMultiColumnValidation` (9 tests, registered in the explicit suite).
- Phase 1 commit: local phase-boundary commit; see `git log` for its hash.
- Commit baseline: `54dce3c`.
