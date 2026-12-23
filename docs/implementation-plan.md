# Implementation plan — extraction safety and human review

Status: **Phases 1–6 complete; Phase 7 proposed for `main`**
Baseline: `54dce3c`
Last updated: 2026-12-23

Main cleanup on 2026-12-23: the `overhaul/consumer-ux-review` branch was removed. Only five advanced-app safety commits were retained (`ee0ca05`, `ce1604c`, `c9d423c`, `f1ef51e`, `9381eb5`). The consumer frontend, consumer navigation, and overhaul-only page-review/evidence implementation were not carried over. Phases 7 and 8 below are proposed work for the existing single `app.py` interface.

Cleaned-main validation: **645 tests, 0 failures/errors, 3 skipped** in both required orders.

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

## Phase 7 — Single-frontend extraction evidence (proposed)

Status: **not started**

Scope: implement only in the existing advanced `app.py` interface and its Mapping/Data Quality review workspace. Do **not** add `consumer_app.py`, `ui/consumer.py`, consumer mode, a second Compose frontend, or any parallel navigation.

- [ ] Add conservative digital-PDF text-layer cross-checks where text is available. Mismatches become pending review evidence, never automatic replacements; empty, scanned, or unreadable text means “unknown”, not “verified”.
- [ ] Add cautious missing/duplicate row/column and related-marker consistency hints. Use the same report/series identity and avoid ambiguous comparisons.
- [ ] Add historical adjacent-digit transposition and magnitude-outlier hints. Compare only compatible normalized units, require a stable earlier baseline for outliers, and never convert values automatically.
- [ ] Add an explicit not-auditable state and, only where it fits the existing advanced review APIs, a guided single-report reprocess path. Enforce patient and report ownership, bound snapshots/backfills to the target, and preserve manual corrections and pending decisions.
- [ ] Validate representative synthetic digital, image-only/scanned, multi-column, German, and English reports. Missing audit coverage must not be presented as verification.

## Phase 8 — Main validation and rollout (proposed)

Status: **not started**

- [ ] Add focused regressions and register every new TestCase in the explicit suite as well as unittest discovery.
- [ ] After each increment, run `.venv/bin/python test_blutbild_buddy.py` and `.venv/bin/python -m unittest test_blutbild_buddy`; record the exact counts and skips.
- [ ] Inspect the existing app with AppTest/browser checks and keep `git diff --check` clean.
- [ ] Update README quick start, privacy/setup guidance, CHANGELOG, and this plan for the single existing frontend; do not document a consumer entry point.
- [ ] Keep staged review opt-in and off by default until page-level review is efficient.
- [ ] Pilot with non-technical users before enabling broader staged review or presenting the tool as a general medical service.

## Resume notes

- Current phase: **Phase 7 proposed; no Phase 7 implementation has been started on `main`.** Phases 1–6 remain the historical completed plan. The five retained safety commits are validated on cleaned `main` with 645 tests, 0 failures/errors, and 3 skips in both orders.
- Next action: **Implement Phase 7 only in the existing advanced app if desired.** Do not resurrect the consumer frontend or the abandoned overhaul branch.
- The v0.8.6 working-tree draft now preserves duplicate All-Values readings and per-cell reference ranges in the matrix and XLSX export. Both former edge cases are implemented: simultaneous manual/staged-review edits selectively convert only unreplaced stored fields, and every colliding favorite label is disambiguated while ambiguous legacy labels require explicit reselection. The draft passes 670 tests in both orders. Missing-confidence semantics from Phases 1–4 remain unchanged: missing confidence is unknown, and bulk confirmation still requires explicit confidence >= 0.5.
- Step 2.5 delivered: (a) `llm_client.LLMBatchOrderError(LLMResponseError)` — `extract_pages_batch` now raises when a multi-page batch returns no page indices, mixed indices, or a count/index mismatch (empty `pages` → plain `LLMResponseError`); `extractor._extract_report_pages` catches it on both the whole-report batch and per-chunk batches and retries page-by-page via `extract_page`. Tests: `test_no_index_matching_count_ok` replaced by `test_no_index_multi_page_raises` + `test_no_index_single_page_ok`; `test_batch_order_error_retries_page_by_page`. (b) `_apply_global_normalization` returns `(changed, norm_errors, unresolved)` — a failed normalize chunk is recorded (`chunk k/n: <err>`) and appended to the job's `errors` (→ partial), never swallowed; new `_unresolved_canonical_names` (mirrors the Mapping tab's `_unregistered_markers` tiers) feeds `msg_norm_unresolved` notes through the new `process_new_pdfs(notes_out=)` param → job text `ℹ️` lines (same for reprocess). (c) rename re-validation: after a canonical rename inside `_apply_global_normalization`, `unit_known_for_marker(new_canon, dp.unit, registry)` re-runs and a category error creates a pending `set_unit` finding (`source="extraction"`, deduped against existing pending findings via `already_flagged`) — test `test_rename_exposing_unit_error_creates_set_unit_finding`. (d) Job status "partial": `_run_job` maps work-fn level "warning"→`partial` (was: anything not error → done); `_job_process_pdfs`/`_job_reprocess_pdfs`/`_job_data_quality_check` return "warning" on partial failure (process_pdfs partial text now lists each error, not just the count); `_bulk_result` deliberately keeps "success" (optional enrichment, pinned by `test_bulk_job_per_item_isolation`). UI/plumbing: `job_status_partial` translations, `ui/tabs/llm_jobs.py` transition/flash/render tuples include "partial", `clear_finished_llm_jobs` + `_risk_flags_updated_at` treat it as finished. New tests: `test_process_pdfs_partial_is_not_reported_as_done`, `test_partial_status_is_clearable_as_finished` (TestLlmJobs), partial-status expectations in the two data-quality tests.
- Step 2.4 delivered: `_job_verify_extraction` — (1) `skip_dp_ids` skips only pending extraction findings WITH a machine fix (`action != "acknowledge"`); acknowledge-flagged rows (low confidence, malformed) now get the auditor's independent evidence; (2) per-scope replacement: `failed_report_ids` + `ok_pages_by_report` track what was actually re-audited; the write phase deletes verify findings only per re-audited page (NULL-source_page findings only when the whole report was re-audited; a render-failed report is skipped entirely) — a failed page never erases last run's findings; (3) any failed page → job level "error" (was "warning" → green done). 2 new tests in `TestVerifyExtraction` (7 total).
- Step 2.3 delivered: `DataPoint.confidence`/`value_raw` (+ migration in `_migrate_data_point_review`); check (C) low confidence now quarantines (reason "low_confidence", threshold kept at 0.5); both extraction prompts: JSON example is a clean read WITHOUT `"confidence"` (the old `0.4` example anchored the model) + honest-scale prose (0.9/0.7/0.4, below 0.5 shown for review); unreported confidence stays NULL = unknown, never treated as clean; Mapping tab shows a Confidence % column; reprocess snapshot/restore carries both fields; `TestConfidencePersistence` (5 tests, registered). NOTE: memory note `confidence-threshold.md` described a 0.8 threshold + prompt fix that was never committed (lost work) — memory corrected; threshold deliberately kept at 0.5.
- Step 2.2 delivered: extractor check (M) malformed value (digits in `value_raw`, unparseable, not range-shaped, not a semi-quantitative `\d+\+` grade) → category "value" / acknowledge / quarantine "malformed_value"; validator crash in `_column_findings` no longer swallowed — quarantines the page (reason "validator_error"), records a `validation_error` finding, and appends to `errors` so the job reports partial; `cat_validation_error` label; `TestMalformedAndValidatorErrors` (5 tests, registered).
- Step 2.1 delivered: `DataPoint.entry_uid`/`needs_review`/`review_reason` (+ migration `_migrate_data_point_review`), extractor checks (8) duplicate (name,column_index), (9) missing column_index with ≥2 result cols, (10) undeclared layout with duplicate marker — each with a `quarantine` reason; quarantine plumbing in `database.py` (`_clear_review_for_data_points` on dismiss/apply/hand-edit), exclusion filters in `ui/queries.py`, `analyzer.py`, `ui/helpers.py`, `ui/tabs/chat.py`, `llm_jobs.py`; 🔍 badge in Mapping tab; `TestMultiColumnValidation` (9 tests, registered in the explicit suite).
- Phase 1 commit: local phase-boundary commit; see `git log` for its hash.
- Commit baseline: `54dce3c`.
