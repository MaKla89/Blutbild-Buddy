# Implementation plan — extraction safety and human review

Status: **Phase 1 + Phase 2 + Phase 3 + Phase 4 complete**
Baseline: `54dce3c`
Last updated: 2026-12-21
Phase 1 verification: **516 tests, 0 failures, 3 skipped** in both required orders.
Phase 2 verification: **543 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.1 verification: **551 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.2 verification: **558 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.3 verification: **566 tests, 0 failures, 3 skipped** in both required orders.
Phase 3.4 verification: **572 tests, 0 failures, 3 skipped** in both required orders.
Phase 4 verification: **588 tests, 0 failures, 3 skipped** in both required orders.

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

## Resume notes

- Current phase: **Phase 4 complete**. The staged-artifact/count follow-up is implemented, validated, and committed locally (`a0943ea` plus the final plan documentation commit); no push was performed.
- Next action: **No required code follow-up in this plan.** Missing-confidence semantics were intentionally left unchanged: missing confidence remains unknown, and bulk confirmation still requires explicit confidence >= 0.5.
- Step 2.5 delivered: (a) `llm_client.LLMBatchOrderError(LLMResponseError)` — `extract_pages_batch` now raises when a multi-page batch returns no page indices, mixed indices, or a count/index mismatch (empty `pages` → plain `LLMResponseError`); `extractor._extract_report_pages` catches it on both the whole-report batch and per-chunk batches and retries page-by-page via `extract_page`. Tests: `test_no_index_matching_count_ok` replaced by `test_no_index_multi_page_raises` + `test_no_index_single_page_ok`; `test_batch_order_error_retries_page_by_page`. (b) `_apply_global_normalization` returns `(changed, norm_errors, unresolved)` — a failed normalize chunk is recorded (`chunk k/n: <err>`) and appended to the job's `errors` (→ partial), never swallowed; new `_unresolved_canonical_names` (mirrors the Mapping tab's `_unregistered_markers` tiers) feeds `msg_norm_unresolved` notes through the new `process_new_pdfs(notes_out=)` param → job text `ℹ️` lines (same for reprocess). (c) rename re-validation: after a canonical rename inside `_apply_global_normalization`, `unit_known_for_marker(new_canon, dp.unit, registry)` re-runs and a category error creates a pending `set_unit` finding (`source="extraction"`, deduped against existing pending findings via `already_flagged`) — test `test_rename_exposing_unit_error_creates_set_unit_finding`. (d) Job status "partial": `_run_job` maps work-fn level "warning"→`partial` (was: anything not error → done); `_job_process_pdfs`/`_job_reprocess_pdfs`/`_job_data_quality_check` return "warning" on partial failure (process_pdfs partial text now lists each error, not just the count); `_bulk_result` deliberately keeps "success" (optional enrichment, pinned by `test_bulk_job_per_item_isolation`). UI/plumbing: `job_status_partial` translations, `ui/tabs/llm_jobs.py` transition/flash/render tuples include "partial", `clear_finished_llm_jobs` + `_risk_flags_updated_at` treat it as finished. New tests: `test_process_pdfs_partial_is_not_reported_as_done`, `test_partial_status_is_clearable_as_finished` (TestLlmJobs), partial-status expectations in the two data-quality tests.
- Step 2.4 delivered: `_job_verify_extraction` — (1) `skip_dp_ids` skips only pending extraction findings WITH a machine fix (`action != "acknowledge"`); acknowledge-flagged rows (low confidence, malformed) now get the auditor's independent evidence; (2) per-scope replacement: `failed_report_ids` + `ok_pages_by_report` track what was actually re-audited; the write phase deletes verify findings only per re-audited page (NULL-source_page findings only when the whole report was re-audited; a render-failed report is skipped entirely) — a failed page never erases last run's findings; (3) any failed page → job level "error" (was "warning" → green done). 2 new tests in `TestVerifyExtraction` (7 total).
- Step 2.3 delivered: `DataPoint.confidence`/`value_raw` (+ migration in `_migrate_data_point_review`); check (C) low confidence now quarantines (reason "low_confidence", threshold kept at 0.5); both extraction prompts: JSON example is a clean read WITHOUT `"confidence"` (the old `0.4` example anchored the model) + honest-scale prose (0.9/0.7/0.4, below 0.5 shown for review); unreported confidence stays NULL = unknown, never treated as clean; Mapping tab shows a Confidence % column; reprocess snapshot/restore carries both fields; `TestConfidencePersistence` (5 tests, registered). NOTE: memory note `confidence-threshold.md` described a 0.8 threshold + prompt fix that was never committed (lost work) — memory corrected; threshold deliberately kept at 0.5.
- Step 2.2 delivered: extractor check (M) malformed value (digits in `value_raw`, unparseable, not range-shaped, not a semi-quantitative `\d+\+` grade) → category "value" / acknowledge / quarantine "malformed_value"; validator crash in `_column_findings` no longer swallowed — quarantines the page (reason "validator_error"), records a `validation_error` finding, and appends to `errors` so the job reports partial; `cat_validation_error` label; `TestMalformedAndValidatorErrors` (5 tests, registered).
- Step 2.1 delivered: `DataPoint.entry_uid`/`needs_review`/`review_reason` (+ migration `_migrate_data_point_review`), extractor checks (8) duplicate (name,column_index), (9) missing column_index with ≥2 result cols, (10) undeclared layout with duplicate marker — each with a `quarantine` reason; quarantine plumbing in `database.py` (`_clear_review_for_data_points` on dismiss/apply/hand-edit), exclusion filters in `ui/queries.py`, `analyzer.py`, `ui/helpers.py`, `ui/tabs/chat.py`, `llm_jobs.py`; 🔍 badge in Mapping tab; `TestMultiColumnValidation` (9 tests, registered in the explicit suite).
- Phase 1 commit: local phase-boundary commit; see `git log` for its hash.
- Commit baseline: `54dce3c`.
