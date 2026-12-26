# Changelog

All notable changes to Blutbild-Buddy are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## [v1.0.0] — unreleased

*Correctness release: every backend finding of the v1.0.0 code review is fixed.*

### Changed — please read before updating

- **Docker: the app is now reachable only from the machine that runs it.** It has no login, but the old setting opened it to the whole network. To use it from other devices, set `BLUTBILD_BIND` in `.env` (see README, "Access and security").
- Rules that combine several markers now describe what was measured instead of naming a diagnosis or treatment.
- On the first start, existing qualitative results and titers are corrected once. Make a backup of the database before updating, and run "Risikoanalyse aktualisieren" for each patient afterwards. Titers that were waiting for review stay there until you confirm them.

### Added

- Qualitative results ("negativ", "Spuren") and titers ("1:320") are results in their own right: judged against their printed reference, correctable, and included in summaries, quality checks, interpretations, chat, All Values, and the Excel export.
- Values from urine, stool, and CSF sections are kept apart from the blood marker of the same name.

### Fixed

- Re-extracting a report replaces it in one step. An error, an abort, or a crash leaves the previous report untouched, and manual corrections, reviews, and accepted fixes are carried over only when the row is clearly the same.
- A report cannot be deleted while a job works on its patient; an aborted job no longer writes; interrupted jobs rebuild the risk list at the next start.
- Trends follow the measurement date and never mix units or result columns. Rules respect the direction of a deviation.
- Reversed ranges, ranges in the value field, and unusable patient names are refused everywhere.
- Accepting a proposed fix updates the value, its review entry, the abnormal flag, and the risks together; findings from the second-pass check can be accepted and dismissed.
- Renaming a marker keeps review entries, findings, and history together.
- One-sided ranges are shown as "< 5"; a value without any range is no longer shown as normal in Report Details.
- LLM requests are no longer silently repeated by the client library, which could triple the timeout. Bulk jobs report an unreachable model as an error.
- A birth date can be cleared again; deleting a patient with PDFs also deletes files that were uploaded but never processed; `.PDF` files are accepted.

### Known limitations

- No login, one instance per database.
- Results printed as a comparison ("< 5") always go to review and can only be corrected to a number.
- User-interface findings of the review (package `UI`) are open; they are addressed by the planned version 2.0 interface.

### Tests

- Full verification: **813 tests, 0 failures, 3 skipped** in both required test orders.

## [v0.9.0] — 2026-12-23

*Shared biomarker explanations and richer patient context.*

### Added

- General biomarker explanations now use the shared `biomarker_explanations` table as their functional replacement for patient-owned descriptions, keyed by canonical name and unit and reused across patients. Interpretations remain patient-owned; legacy description compatibility copies are retained.
- Patient profiles now include weight and height in the patient context supplied to LLM analysis.

### Fixed

- Shared explanations survive patient deletion and remain available under old and new names after registry renames.
- Unitless readings, including ratios and indices, are now accepted during extraction; unitless printed reference ranges are retained, while a unit-qualified reference paired with a unitless measurement still requires review.
- Staged-review buttons now explicitly distinguish confirming the original extracted values from validating and applying edits in the fields.

### Tests

- Full verification: **704 tests, 0 failures, 0 errors, 3 skipped** in both required test orders; `git diff --check` is clean.

## [v0.8.7] — 2026-12-23

*Safer extraction semantics, review quarantine, and reprocess lifecycle.*

### Added

- Extraction now preserves comparison operators and raw readings, plus structured printed-reference metadata (raw text, unit, status, and one-sided bounds) for audit and review.
- Quarantined Detail rows remain visible with their raw evidence in a read-only review table; Mapping exposes printed references, and Risks uses consistent card/table visibility with severity retained.

### Fixed

- Comparison readings and ambiguous column/layout findings fail closed to review instead of entering analyses as normal values; unitless measurements no longer receive unit-qualified registry defaults, and qualitative or unparseable printed references are not replaced by defaults.
- Reprocess now removes or explicitly remaps stale report-NULL/on-demand findings so they cannot edit replacement measurements; printed-reference audit metadata is preserved through manual and machine corrections.

### Tests

- Full verification: **688 tests, 0 failures, 3 skipped** in both required test orders; `git diff --check` is clean.

## [v0.8.6] — 2026-12-23

*Safer patient-scoped edits, extraction ownership, and lossless measurement views.*

### Added

- The app header now displays the user-facing release version (`v0.8.6`).
- Report reads and measurement/artifact toggles now require patient ownership; Detail and Mapping report pickers use stable report IDs.
- Reprocessing binds selected files to the snapshot's SHA-256 hashes, and blank extraction names fail visibly without consuming the upload.
- Collision-aware marker labels keep unit-qualified measurement groups distinct; All-Values retains duplicate readings and each cell's own reference range in the matrix and XLSX export.

### Fixed

- Data-quality finding application is transactional: failed or partial multi-row fixes roll back instead of being marked applied.
- One-sided reference-range fixes clear the obsolete opposite bound; manual unit-qualified ranges are converted or rejected instead of being stored under the wrong unit.
- Simultaneous manual and staged-review edits convert only stored fields that were not explicitly replaced. Fully target-unit edits now succeed even when the old unit is unconvertible, while unsafe partial conversions remain atomic.
- Every colliding marker label now has an explicit unit/missing-unit suffix. Ambiguous legacy favorites are left unselected for explicit reselection instead of silently choosing the preferred group.
- Legacy reference-range cleanup is limited to known name/unit/range signatures, preserving genuine severe-low results.
- Qualitative rows can receive unit relabels; missing-unit backfills no longer invent a default unit, and partial ranges are preserved.
- Artifact risk flags are linked to their artifact, and same-patient merges are refused without deleting the patient.

### Tests

- Release verification: **645 tests, 0 failures, 3 skipped** in both required test orders.

## [v0.8.5] — 2026-12-22

*Safer patient isolation, reliable retries, and consistent measurement dates.*

### Added

#### Chat regeneration and resend
- Added a conversation-scoped **Regenerate / resend** action. It regenerates the final answer or resubmits an unanswered question without duplicating the user message, rebuilds context from the selected date window, and keeps failed, empty, or aborted attempts retryable.
- Added superseded-message tracking so replacing an answer leaves one visible answer and stale jobs cannot append duplicates.

### Fixed

#### Patient isolation and stale-row safety
- Report deletion now uses patient-scoped, report-ID-based selection and revalidates ownership on confirmation. Stale selections and confirmations cannot delete a replacement report or another patient's document.
- Data-quality findings, their measurements, and review entries are now checked against the selected patient's ownership chain. Cross-patient or stale IDs fail closed when applying, dismissing, or editing findings.
- Deleting a chat conversation is patient-scoped and protected against reused IDs. Source-page image caching now includes report ownership and on-disk file identity, preventing stale or cross-patient evidence from being shown.

#### Dates and UI state
- Measurement-level charts, filters, Chat context, slider bounds, the All-Values matrix, and background analyses now use `DataPoint.result_date` with `Report.report_date` as the fallback. Report documents and report artifacts retain report-level dates.
- Dated result series on otherwise undated reports are included in measurement views; measurements with no timestamp at all remain excluded from dated views.
- Date-range sliders now normalize stale, malformed, reversed, empty, and single-date state, keep Overview and Trends synchronized per patient, and leave Chat's range independent.
- Chat keeps its conversation picker, persisted transcript, and New Conversation control visible when the selected window has no data. Only the composer and regeneration action are disabled, and both submission paths are guarded against an empty context.

#### Settings and failed jobs
- LLM connection, PDF, and staged-review settings are now drafts until **Save / Apply** is clicked. **Test Connection** tests the draft values without saving them; background jobs continue to use the last saved configuration snapshot.
- Failed or partial jobs no longer erase review evidence they did not successfully check. Data-quality checks preserve findings for failed biomarker and duplicate scopes and report partial completion honestly.
- Reprocess restoration now matches measurements by extraction location (or a unique legacy identity), preserving manual disabling, corrections, artifacts, and risk-flag links for duplicate and multi-series rows without guessing between ambiguous rows. Failed reports are restored without reapplying state over concurrent edits.

### Tests

- Added regressions for patient-scoped report and chat deletion, finding ownership, stale-row and failed-job recovery, settings drafts, slider synchronization, chat regeneration/resend, result-date ordering/filtering, analyzer latest-value selection, historical summaries, undated reports, and empty-window Chat recovery.
- Full verification: **639 tests, 0 failures, 3 skipped** in both required test orders.

## [v0.8] — 2026-12-21

*Safer extraction with human review and stronger patient isolation.*

### Added

#### Patient isolation and destructive workflow safety
- Strengthened patient-scoped extraction, upload, job, merge/delete, and cleanup handling. Missing or deleted patients and unresolved legacy jobs now fail closed instead of risking cross-patient data access; pending uploads and destructive cleanup retain ownership and restore safely.

#### Fail-safe extraction validation
- Added stable extraction-entry identity and checks for duplicate or missing result columns, malformed values, validator failures, and low-confidence readings. Quarantined values are excluded from charts, risks, summaries, chat, and exports.
- Persisted raw readings and confidence (missing confidence remains unknown), improved batch page-index retry, surfaced normalization and unresolved-marker failures, and added honest `partial` job status.
- The second-pass audit now preserves findings from failed pages, accepts independent evidence for acknowledged rows, and reports incomplete audit coverage honestly.

#### Staged extraction and human review
- Added opt-in `staged_review` extraction (default off), `ExtractionEntry` review records, and patient-scoped Confirm/Correct/Reject/bulk-confirm activation.
- Added a deduplicated Mapping review queue with flagged/low-confidence/ambiguous/audit filters, source-page evidence, raw and parsed readings, series, confidence, and reasons.
- Review decisions are preserved across reprocess. Pending entries stay out of charts, risks, summaries, chat, and exports; pending report artifacts stay out of risk, summary, and chat analysis until activated. Active counts exclude quarantined measurements.

### Fixed

#### Review queue and reprocess handling
- Unified linked review entries, findings, and activated measurements without duplicate cards; rows in the review queue no longer appear in the general editor, while rename/backfill still cover all measurements.
- Fixed review source rendering, confidence filters, pending-only reprocess handling, review-evidence restoration after failed reprocess, and upload retry/pending-file restoration.

#### Detail tab measurement enable/disable regression
- Fixed the Detail tab checkbox no longer reaching `set_data_point_disabled()`: idle application reruns used to commit a zero-row stale-job update, bump the cache token, and recreate the editor before its checkbox event was diffed. Zero-row cleanup commits are avoided now, and the Detail/Mapping editors use a revision of their displayed rows instead of the global token, so unrelated database writes cannot discard an in-flight edit. Disabled measurements remain excluded from risk assessments, chat context, and health summaries.

#### Reports tab reprocess action
- `_op_reprocess_pdfs()` now checks for processed reports and pending uploads before offering re-extraction, avoiding a misleading “no reports to reprocess” state when the queue contains only unprocessed uploads.

### Tests

- Added regression coverage for patient isolation, extraction validation, staged review/reprocess preservation, artifact quarantine, review-queue deduplication, upload retry, and Detail toggle writes.
- Full verification: **594 tests, 0 failures, 3 skipped** in both test orders.

---

## [v0.7] — 2026-12-18

### Added

#### Patient creation
*Since uploads became patient-scoped (an upload needs a selected patient, extraction files reports under the uploader and ignores the name on the PDF), nothing created patients implicitly anymore — the app had **no entry point for new patients at all**, so a fresh database was a dead end: the Reports tab refuses uploads without a patient, and the Patients tab only offered rename/merge/delete.*

- New `database.create_patient()` — the explicit counterpart to `get_or_create_patient`: refuses a name whose normalized form already belongs to another patient (same rule `rename_patient` enforces — a twin would be unreachable for extraction and indistinguishable in the pickers), and rejects blank names.
- New "Neuen Patienten anlegen" section at the top of the Patients tab (name input + button), rendered **before** the "no patients" early exit so it works on an empty database. Success routes through the `_flash` queue + `_rerun_requested` so the top picker and `has_patient` reload from fresh data.
- New DE/EN strings: `subheader_create_patient`, `caption_create_patient`, `label_new_patient_name`, `placeholder_new_patient_name`, `btn_create_patient`, `error_create_patient_empty`, `msg_patient_created`.

### Fixed

#### Merged PRs #1–#6 (risk-refresh crash fix, ref-range/alias corrections, German number parsing, patient isolation, reprocess/upload isolation, trend-alarm fixes)

- **Risk refresh no longer crashes on undated reports.** `_detect_missing_markers` computed `(latest_report_date - rpt_date).days` unconditionally; a required marker whose latest value sat in a report without a date raised `TypeError: datetime - NoneType` and aborted the whole refresh for that patient. An undated measurement's age is unknown, so the marker is skipped rather than flagged as overdue.
- **Stable in-range values are no longer flagged as concerning trends.** The old rule fired whenever the latest value was ≥15% of the range width from the range centre, regardless of direction — nearly every twice-measured marker got a card (CRP 0.5 → 0.52, Kalium 5.0 → 4.9 moving toward normal). A finding now requires a consistent direction (slope and net change agree in sign) AND either an abnormal value moving further away from its range, or a large swing (≥ `concerning_trend_pct` of the range width) with some abnormal value in the series. Label and percentage are both derived from the net change; a first value of 0 omits the percentage instead of inventing one.
- **Risk dedup keeps each value's own unit and range.** `_dedup_by_biomarker` merged by base name but formatted the worst historical value with the LATEST point's unit and range (Glukose 250 mg/dl followed by 5.0 mmol/l produced "250.0 mmol/l … 4364% über der Obergrenze"). After a unit switch, `critical_value`/`value_changed` also ran on the old unit's series and reported a 2024 critical value as current although the newest measurement is normal — both now only run on the series holding the marker's newest measurement.
- **Risk series are ordered by measurement date.** A report with several result columns (draw dates) shares one `Report.report_date` while each value carries its own `result_date`; the engine ordered by report date only, so Kalium 6.8 (01.05.) and 4.5 (02.05.) in one report produced a critical flag with 6.8 as the headline. All series/latest lookups order by `coalesce(result_date, report_date)` now.
- **Flags without a data point are deduped by full description.** Report-artifact, missing-marker and cross-biomarker findings keyed on the first 30 description characters, so distinct findings sharing an opening phrase ("Patient berichtet über Müdigkeit" / "… über Gelenkschmerzen") collapsed into one card and one was silently dropped.
- **German thousands separators and more reference-range formats parse correctly.** Every number parser treated "." as a decimal point: "150.000 - 400.000" became (150, 400) and flagged a normal platelet count of 250000 as abnormal, "7.500 /µl" became 7.5, "1.234,5" was lost entirely; "<= 5", "≤ 5", "bis 5", "-3 - 3" parsed to (None, None). One shared German-aware parser (`schemas.parse_number`/`parse_range_parts`) now routes the extractor, `_parse_ref_range`/`_parse_single_value`, the verify job and the LLM range coercion. Also fixes `bare_number("5,2")` raising ValueError, which crashed the extractor's column checks.
- **Registry corrections (new databases).** Progesteron's default range was an ng/ml range stored as ng/dl (German labs report ng/ml) — default unit is now ng/ml with an ng/ml→nmol/l conversion; D-Dimere's cut-off was 500× too high (0.5 µg/ml FEU, not 500 µg/ml) with new µg/ml conversions; VLDL-Cholesterin's upper limit widened to ~30 mg/dl. Misleading aliases removed: BUN from Harnstoff (urea nitrogen ≠ urea), Base Deficit from Base Excess (opposite sign), Urobilinogen Urin moved to Urin-Urobilinogen, TFR from Transferrin, Albumin Urin from Urin-Protein, Hämo from Hämatokrit, AK from ANA, P from Progesteron (Phosphat keeps it). Note: the registry is seeded only for missing canonical names, so existing databases keep their old ranges/aliases.
- **Rename refuses duplicate patient names; pickers key by id.** `rename_patient` looked the patient up by display name and set any new name without a uniqueness check, producing two patients with the same normalized name — `get_or_create_patient` then always resolved to the older one and the Patients tab's name-keyed pickers collapsed both into one entry. Rename is keyed by id and returns `renamed`/`duplicate`/`not_found`; all Patients-tab selectboxes select the id and render the name via `format_func` (shared names shown with their id).
- **Merging patients re-homes pending uploads, findings and jobs.** `merge_patients` left `PendingUpload`, `DataQualityFinding` and `LlmJob` rows on the deleted source id; SQLite reuses the highest rowid, so the next patient created inherited the source's queued PDFs ("process all" would extract them into the wrong person), findings and job history. All three tables move to the target now, and the reprocess job's stray-patient cleanup calls `delete_patient` instead of dropping only summaries/infos.
- **Uploads never overwrite a different file.** Uploads were written to the shared input folder under the original name, so a generic "Befund.pdf" from one patient silently replaced another patient's PDF (whose next reprocess then re-extracted the wrong document). An upload keeps its name only if the name is free or the file there has identical content (SHA-256); otherwise it is stored as "name (2).pdf", "name (3).pdf", …
- **Reprocess is scoped to the report's own PDF, not its filename.** The job keyed its snapshot by `Report.filename` and deleted `Report.filename.in_(targets)` with no patient filter — filenames are not unique, so reprocessing one patient deleted another patient's report for good and re-extracted that patient's PDF into the reprocessing patient. Snapshot/restore and all lookups are keyed by `Report.file_hash` now; a report whose file on disk no longer matches its hash is kept unchanged and reported (new `reprocess_file_changed` message, DE+EN).
- **Reprocess keeps and regenerates the health summary.** The reprocess deletes the PatientSummary rows tied to the re-extracted reports; only the failure path put them back, so a successful reprocess silently lost the summary. Snapshotted summaries are re-linked to the new report rows (also on abort), and a patient-scoped reprocess generates a fresh summary afterwards (shared `_auto_summary` helper); a failing regeneration leaves the old summary visible and is reported as a warning.
- **Risk refresh after a reprocess is patient-scoped.** It called `refresh_risk_flags` without `patient_id`, so reprocessing one patient deleted and rebuilt every patient's risk flags and dropped the other patients' LLM explanations.
- **Deleting a report drops its findings and checks finding ownership.** Pending data-quality findings named data points by bare id; SQLite reuses those ids, so accepting such a finding later rewrote whatever row inherited the id — possibly another patient's. `database.delete_report(session, report_id, patient_id)` now deletes the report, its data points, risk flags, artifacts, the findings raised on it and the same patient's pending data-point findings naming its measurements; `_apply_data_point_fix` and the Mapping tab's finding view only honour data-point ids owned by the finding's patient (shared `_finding_data_points_owned`), which also defuses stale findings in existing databases.
- **A rejected manual edit no longer persists half of itself.** `update_data_point` applied the unit change (converting value and range on the ORM row) before parsing the reference range and the value; when a later field was rejected it returned "skipped" without undoing the conversion, and the next commit persisted the half edit the user had been told was rejected. All three fields are parsed and validated first; only then is the row mutated.

#### UI workflow audit (validate-then-fix pass, 2026-12)

- **Rename field follows the selected patient.** The Patients tab's rename text input had a fixed key, so after the first render Streamlit kept the session-state value and ignored `value=` — switching the rename picker from patient A to B left A's name in the box, and clicking rename then renamed B to A's name. The field is keyed per patient now (`rename_patient_input_{id}`), like the profile fields.
- **Chat delete-conversation dialog owns its DB session.** Every destructive dialog re-runs independently of `main()` (whose session is closed by then) and opens its own session; the chat dialog used the main run's session — a use-after-close. It now opens `get_session()` itself and captures the conversation id/title before the dialog re-run.
- **First `_rerun_requested` check closes the session.** `st.rerun()` raises, so the end-of-`main()` close never ran on that path and the DB connection leaked until GC. Both checks close now.
- **Stale favorites no longer persist.** `default=` only applies on a widget's first render; a favorite that went stale afterwards survived in the widget state and the diff re-saved it to the DB on every run. The widget key is dropped before render when it holds a stale entry, so the selection re-initialises from the valid list.
- **All-Values reference columns use one translated label source.** The on-screen matrix hardcoded English `Min`/`Max` row keys while the XLSX export used `t("col_reference_min"/"max")`; both now share the translated labels.
- **Detail tab editor snapshot is keyed on the cache token.** The enable/disable diff keyed its snapshot on the report id alone, so an external DB change (a job disabling a value, a reprocess) desynced the widget copy from the freshly-queried rows. Editor + snapshot carry the cache token now, like the Mapping tab.
- **Delete-patient clears every patient picker.** All patient-scoped picker keys (`_rename_patient_select`, `_profile_patient_select`, `_merge_source`, `_merge_target`, …) are popped after a delete, not just the delete picker's. (Streamlit 1.58 self-heals a selectbox whose state value left the options — verified by probe — so this is defensive hygiene.)
- **Reports tab counts are patient-scoped.** The per-report data-point/artifact counts grouped over the whole tables on every rerun; they filter on the patient's report ids now.
- **Reprocess dialog queues its flash via `_flash`.** A direct `st.session_state._flash_reprocess_pdfs = [...]` assignment overwrote any message already queued for that key.
- **`cache_token()` no longer opens an ORM session per cached read.** New `database.data_version()` reads `PRAGMA data_version` on a raw pooled connection; every cached UI query read used to pay for a full Session just for that round-trip.
- **Dead code removed.** `app._generate_summary_for_patient` (nothing in the app called it — summary regeneration runs through the `regen_summary` job) and the Reports tab's unused `patients`/`gen_summary` parameters. The summary-recent-data test was re-pointed at `llm_jobs._gather_summary_data` (the function the job actually uses) with rows dated inside the rolling 2-year window — the old fixture's 2024 dates had aged out, making its assertion vacuously true.
- Misleading `keep_files` variable in the delete dialog renamed to `delete_files` (the checkbox means "delete files").

### Tests

- New UI-audit regression coverage: rename field follows the picker, stale favorite dropped from the widget, both `_rerun_requested` checks close the session, chat delete dialog owns its session, patient-scoped report counts, translated All-Values ref labels, cache-token-keyed Detail editor, token-based `cache_token()` (no ORM session, still invalidates on writes), and the dead-code removals.
- The merged PRs #1–#6 brought ~626 lines of new test coverage (German number parsing, trend-alarm rule, risk dedup ordering, reprocess hash keying, merge re-homing, upload collision handling, finding ownership).

---

## [v0.6] — 2026-11-16

### Added

#### Unit-qualified marker variants (`HbA1c (%)` vs `HbA1c (mmol/mol)`)
*Some marker names embed their unit in a trailing parenthesis. Previously the LLM name-mapping pass could resolve a bare `HbA1c` to the wrong variant, storing a `%` value under the name `HbA1c (mmol/mol)` — the name contradicted the data and the marker pickers showed a phantom duplicate.*

- New registry-driven helpers in `config.py`: `marker_base()` (strips the trailing parenthetical), `embedded_unit()` (returns the unit only when the parenthetical really is a unit — not for abbreviations like `ALT (GPT)` or `Vitamin D (25-OH)`), `name_has_unit()` (equivalence-aware), and `resolve_unit_qualified_variant()` (snaps a row to the sibling variant whose embedded unit matches the row's stored unit — rename only, never converts value/unit/range).
- The variant guard runs in **both** extraction phases: phase 1 (per-PDF alias resolution) and phase 2 (the LLM name-normalisation pass, which is the load-bearing half).
- **Two-level Trends picker**: the marker selectbox lists each base name once; a second `Einheit / Variante` selectbox appears only when a marker actually has multiple stored variants. Variants are labelled honestly (`— ohne Einheit`, `— gespeicherte Einheit: <unit>` for legacy drifted rows).
- New DE/EN translations: `select_unit_variant`, `label_unit_missing`, `label_unit_stored`.

#### Unified display labels
- New `ui/helpers.marker_label(cname, unit)` is the single source of truth for biomarker display labels: it appends `(<unit>)` only when the name does not already embed it, fixing the doubled `HbA1c (%) (%)` label. Overview favorites, the deviation chart, the All-Values matrix and the XLSX export all route through it.

#### Data-quality findings: manual correction in the Mapping tab
- **Every data-point finding now gets an inline correction form** (`mapping._render_finding_correction`): one prefilled value/unit/reference row per affected measurement, shown under the source-page image, saved through the same patient-scoped `update_data_point` primitive as the manual editor. A hand-fix supersedes (dismisses) the machine suggestion instead of deleting it.
- The machine "accept fix" button is suppressed for `acknowledge` findings (low-confidence reads, the systematic value==reference-bound misread, a dropped result column) — for those no automated fix exists, so the form is the action path. Machine-applicable findings show **both** the fix button and the correction form, so a proposal that fails to apply no longer dead-ends.
- New cached read helper `ui/queries.finding_data_points(finding_id)` shows the suspect stored number beside the scan it must be checked against.
- New DE/EN strings: `caption_finding_correct`, `caption_finding_original`, `btn_save_finding_correction`, `msg_finding_corrections_applied`, `msg_finding_correction_nothing`.

#### Stale unit proposals after a rename
- A pending `set_unit` proposal can go stale when the marker is renamed in between (e.g. `Testosteron gesamt` → `Testosteron frei`, where the stored unit becomes correct and the proposed one foreign). `_apply_data_point_fix` now detects this via a strict `_unit_matches_marker_units()` check and reports an honest explanation ("the marker was likely renamed after this finding was created — use the manual correction instead") instead of the misleading "unsupported unit conversion". Stored value/unit are left untouched.

#### Low-confidence findings show the actual reading
- The description of a low-confidence finding now quotes the exact reading from the scan (preferring the verbatim `value_raw`, e.g. `13,18`) plus its reference range — previously it named only the marker and a confidence percentage, making the source-page image useless for comparison.

### Fixed

- **Tab selection no longer resets when a background job starts or finishes.** The running-jobs strip used to render a variable number of blocks above the tab bar; appearing/vanishing shifted the tab bar's delta path, React remounted it, and the app jumped back to the first tab (Übersicht). The strip now renders into an always-created container slot, and both tab bars carry stable keys (`_main_tab_bar`, `_mgmt_tab_bar`) so the frontend persists the active tab. Pinned by a new AppTest regression test.

### Tests

- New regression coverage: tab-bar position stability on job start, acknowledge-finding correction form (renders form, not fix button; applies and dismisses; rejects a range typed into a value cell), machine findings showing both action paths, stale post-rename `set_unit` reporting, unit-qualified variant extraction in both phases, and the two-level Trends picker (multi-variant grouping, no sub-picker for single-variant markers).

## [v0.5] — 2026-11-06

See `git tag -n99 v0.5`: global running-jobs strip, consolidated Einstellungen tab, per-tab job buttons, gated polling fragments.

## [v0.4.3] — 2026-10-26

Deterministic typo detection for biomarker variants, surfaced as data-quality merge findings.
