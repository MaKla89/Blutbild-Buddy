# Blutbild-Buddy v1.0.0 — read-only code review notes

Date: 2026-12-24  
Scope: logical problems, dataflow issues, and UI/UX inconsistencies. Application code must not be changed. This file is review documentation only.

## Baseline and constraints

- Repository: `/home/[user]/Coding-Projekte/Blutbild/Blutbild-Buddy`.
- HEAD: `912ad8a` (`Support qualitative results and separate reference bounds`), after tag `v0.9.0` (`aeff808`).
- Existing working-tree deletions: `docs/code-review-2026-12-23.md` and `docs/implementation-plan.md`. These are pre-existing user changes; do not restore or edit them.
- `config.APP_VERSION` is `0.9.0`; release metadata and the post-tag qualitative-results change need release review.
- No real patient names, values, PDFs, logs, or other private data should be copied into review notes.
- Use synthetic temporary databases/files for probes. Do not modify application source.
- Sub-agent limit for this session: at most two concurrent sub-agents.

## Review workstreams

- [x] Core schema, patient ownership, persistence, migrations, corrections, and transaction boundaries (`database.py`).
- [x] Extraction schemas, parsing, normalization, PDF handling, and staged review (`schemas.py`, `extractor.py`, `pdf_processor.py`).
- [x] Risk analysis and LLM data flow (`analyzer.py`, `llm_client.py`).
- [x] Background jobs, abort/retry/reprocess/recovery, and stale-row behavior (`llm_jobs.py`).
- [x] App shell, cached queries, helpers/cards, translations, and every UI tab.
- [x] Tests, test discovery, release metadata, documentation, and deployment configuration.
- [x] Re-read each candidate finding, reproduce with synthetic data where useful, and remove false positives.

## Invariants to check

1. Patient ownership on every read/write, including stale IDs, merges/deletes, and background jobs.
2. Pending/quarantined data stays out of analyses/exports; active data is included consistently.
3. Measurement dates use `result_date`, then `report_date`; undated and multi-series data do not crash or silently disappear.
4. Reprocess is hash-bound, non-destructive on failure, and preserves corrections/review state.
5. LLM extraction/audit fails closed; raw evidence and source-page ownership remain available.
6. UI widget keys, stale state, dialogs, tab stability, and job polling do not cause data loss or cross-patient behavior.
7. Medical output is clearly informational and does not make unsupported deterministic claims.
8. Finding application and related data changes are atomic; retries cannot reapply partial mutations.

## Candidate findings log

Format: ID | severity | category | status | evidence / impact | validation needed

- C01 | high | data integrity / corrections | reproduced in prior session; verify current HEAD | Custom-marker rename reportedly fails through SQLAlchemy joined `Query.update()` with `InvalidRequestError`. | Read current rename implementation and run a synthetic temporary-DB probe.
- C02 | high | medical data correctness | reproduced in prior session; verify current HEAD | Separate reference bounds supplied as `10–5` are reportedly accepted and can mark a value abnormal despite reversed bounds. | Inspect range parsing/normalization and abnormality logic; test reversed and one-sided ranges.
- C03 | medium | input validation / crash | reproduced in prior session; verify current HEAD | `normalize_patient_name('_')` reportedly raises `IndexError` instead of returning a safe normalized/empty name. | Inspect normalization and all callers; test punctuation-only names.
- C04 | high | review/dataflow consistency | candidate from prior session; not yet verified | Registry rename may leave `ExtractionEntry` names stale, causing review/reprocess/reapply to target the wrong marker. | Trace registry rename and extraction-entry migration paths.
- C05 | high | concurrency/data loss | candidate from prior session; not yet verified | Delete-report and reprocess may race, allowing stale restore or deletion of replacement data. | Trace job/report deletion transactions and row identity checks.
- C06 | medium/high | staged review/dataflow | candidate from prior session; not yet verified | Duplicate result-column series may not be repairable in staged review because of identity/position mapping. | Trace duplicate-column detection, entry keys, and Confirm/Correct/Reject behavior.

## Checkpoint notes

- 2026-12-24: Review notes file created. Prior session memory records two successful read-only Explore runs and synthetic probes for C01–C03; their detailed evidence was not present in the workspace when this review resumed. Revalidate rather than treating the candidates as final findings.
- Historical repository memory contains many fixed issues. Do not report historical claims without checking current source.
- 2026-12-24: Two read-only sub-agent reviews completed (persistence/extraction and UI). They used synthetic temporary databases/files and reported the following candidates; main review must independently verify line references and reachability before final reporting.

## Sub-agent candidate intake

### Persistence/extraction agent
- P01 high: `delete_report()` has no active-job guard; reprocess snapshot can restore a deleted report (`database.py:3624`, `llm_jobs.py:1535/1683`, `ui/tabs/reports.py:402`). Reproduced with two sessions.
- P02 high: reversed separate/raw reference bounds (`10–5`) are accepted and stored (`schemas.py:153-190`, `database.py:1988/2037/2363/2405`). Reproduced.
- P03 high: negative range-shaped value (`-3 - 3`) bypasses range guard and becomes numeric `-3` (`schemas.py:332-351`). Reproduced.
- P04 high: custom-biomarker rename uses joined `Query.update()` and raises `InvalidRequestError` (`database.py:3287-3301`, `ui/tabs/mapping.py:1120-1130`). Reproduced.
- P05 high: registry rename does not migrate `ExtractionEntry`; later review confirmation can restore old name (`database.py:4569-4615`, `2511/2568`). Reproduced.
- P06 high: direct normalization clears `is_abnormal` for qualitative rows because numeric value is `None` (`extractor.py:890`). Reproduced.
- P07 high: reprocess correction restoration clears qualitative abnormality (`llm_jobs.py:1247-1265`). Reproduced.
- P08 high: numeric finding fixes can leave qualitative fields/value_kind/value_raw inconsistent (`database.py:5377-5448`, `llm_jobs.py:2580-2589`). Reproduced.
- P09 high/medium: duplicate declared result-column repair does not update entry column indices; staged review cannot repair series identity (`extractor.py:260-340`, `ui/tabs/mapping.py:315-385`). Reproduced.
- P10 medium: `_`/whitespace-only patient names crash normalization (`database.py:91-132`). Reproduced.
- P11 medium: free-form qualitative values cannot be manually corrected/reviewed because registry qualitative values are unavailable (`schemas.py:582-596`, `database.py:1770-1777`, `ui/tabs/mapping.py`). Reproduced.
- Negative checks: current finding application is transactional; scoped `only_files` ownership is enforced; one-sided range fixes clear opposite bound; no new PDF rendering defect found.

### UI agent
- U01 high: abnormal qualitative `DataPoint` rows are omitted from analyzer biomarker series (`analyzer.py:990-1018`); only artifacts get qualitative risk flags (`919-963`). Reproduced.
- U02 high: date-only UI range end is compared as midnight, excluding later measurements on selected day (`ui/tabs/chat.py:73-76`, `overview.py:193-197`, `trends.py:133-141`, related artifact/interpretation paths). AppTest reproduced.
- U03 high: confirmed entry's verify finding can show Accept, but backend only supports data_point/registry and returns unknown target_type (`ui/tabs/mapping.py:549-561`, `database.py:5637-5644`, `llm_jobs.py:2692-2743`). AppTest reproduced.
- U04 medium: qualitative rows omitted from All Values/XLSX/Trends and some summary/history collection (`ui/queries.py:190-192/299-306/345-350`, `llm_jobs.py:379`, `ui/helpers.py:581/598`). Reproduced.
- U05 medium: chat lock is per patient while composer pending state is per selected conversation; second conversation can be enabled then fail to submit. `latest_chat_answer_job` only scans 50 jobs; worker updates conversation `updated_at` by id without identity check (`ui/tabs/chat.py:195-215/409/515-530`, `llm_jobs.py:142-146/1879-1908`). AppTest reproduced lock issue.
- U06 medium: Overview risk counts filter to explained flags while Risks shows all; Risks shows green no-risk state with no data (`ui/tabs/overview.py:55-61`, `ui/tabs/risks.py:37-131`). Static confirmed; assess UX severity.
- U07 low: empty registry Settings Apply can raise `AttributeError` on `canonical_name.lower()` (`ui/tabs/llm_settings.py:194`, `database.py:4749`). AppTest reproduced unusual empty-registry state.
- U08 medium: main patient picker formats options as name + report count/latest date (`app.py:134-149`, `app.py:217-224`) and does not disambiguate duplicate legacy labels, unlike the Patients tab's ID-qualified options (`ui/tabs/patients.py:91-104`). A synthetic AppTest probe with two same-named patients and identical stats produced identical formatted options; on rerun, direct state for the first patient resolved to the second/last duplicate. Reproduced in AppTest; real-browser duplicate selection was not conclusively distinguished because the labels are identical.
- U09 low: `verify_extraction` missing from job finish flash keys; error results generally not routed to originating tabs (`ui/tabs/llm_jobs.py:46-60`, `ui/tabs/mapping.py:802-808`).
- U10 low: deleting final patient delays queued success flash because early return precedes consumer (`ui/tabs/patients.py:79/368/445`).
- U11 low: `load_data()` loads all reports and result is discarded on every rerun (`app.py:209`, `ui/helpers.py:512-535`).
- U12 low: hardcoded English settings labels, `BERICTNOTIZEN` typo, stale reprocess wording, and translation placeholder mismatch (`ui/tabs/llm_settings.py:76-103`, `ui/tabs/chat.py:186`, `translations.py:137/783/416/1061`).
- U13 medium: selected-patient state can reset after rename/merge. `_selected_patient` holds a `Patient` object (`app.py:211-224`), while rename and merge rerun paths do not re-key or clear it (`ui/tabs/patients.py:165-174`, `ui/tabs/patients.py:346-361`); Streamlit resets an invalid selectbox value to default index 0. Renaming the selected patient reproduced a reset to the first option in AppTest. Merge deleting or changing the selected patient is a related stale-selection risk, but was not directly reproduced. Unique-name manual-correction and accept-proposal probes preserved selection, so those actions alone do not explain the reset.
- Negative checks: stale Trends/Mapping selectbox crash hypotheses did not reproduce; real-browser cancel and full concurrent restore fault injection remain unverified.

## Analyzer/LLM and jobs/release agent intake

### Analyzer/LLM agent
- A01 high: CK/Troponin, CK-MB/Troponin and CRP/BSG rules use `condition="abnormal"` while descriptions require elevation; `abnormal` means either high or low (`config.py:929-1040`, `analyzer.py:704-735`). Low values can produce urgent false cards.
- A02 high: deterministic cross-marker text asserts diagnoses/treatment (glucose/HbA1c and creatinine/eGFR) (`analyzer.py:817-850`), inconsistent with the app's informational disclaimer.
- A03 high: qualitative rows are excluded from analyzer, summary/history and quality-check payloads; quality check sends only numeric `value` (`analyzer.py:668/996-1020`, `llm_jobs.py:369-390/2290-2310`).
- A04 high: analyzer groups only by name/unit and collapses parallel result series (`analyzer.py:996-1020`, `200-300`, `1176-1238`); same-date series can become fabricated trends. Cross-marker patterns also index only report/name (`660-680`) and claim simultaneous measurement.
- A05 high: accepted finding fixes do not refresh derived risk flags (`database.py:5593-5685`, `ui/tabs/mapping.py:562-568/760-773`), unlike manual edits.
- A06 high: risk refresh checks abort only before each LLM call, not immediately before delete/insert (`analyzer.py:1277-1325`); a late abort can still commit flags.
- A07 high/medium: undated rows can be treated as current and override newer dated results (`analyzer.py:1024-1045`, `120-180`).
- A08 medium: risk LLM context groups by patient/marker but not unit and computes mixed-unit trends (`analyzer.py:1176-1238`, `llm_client.py:1396-1425`).
- A09 medium: one-sided ranges are formatted as `None–10` or `— [ABNORMAL]` in several prompt paths (`llm_client.py:956-965/2074-2080`).
- A10 medium: historical summary dates are sorted as `dd.mm.yyyy` strings (`llm_client.py:1751-1760`).
- A11 medium: chat prompts claim a fixed five-year window although UI supplies selected range (`llm_client.py:2127-2168`, `ui/tabs/chat.py:44-76/301-332`).
- A12 high/medium: persisted `job.aborted` is not restored into the in-memory abort set in `_run_job`; only false clears it (`llm_jobs.py:207-263`, `llm_client.py:67-74`). A pending aborted job can run after restart.
- A13 medium: quality-check payloads include disabled/quarantined rows and omit qualitative/raw metadata (`llm_jobs.py:2290-2310`); policy needs explicit review.
- A14 low: single-image batch extraction does not validate returned page count when indices are absent (`llm_client.py:418-430`), limited direct-helper edge case.

### Jobs/release agent
- J01 high: reprocess deletes and commits before extraction, restores only from in-memory snapshot, and `delete_report` is unguarded; crash can lose data and user deletion can be undone (`llm_jobs.py:1535-1643/898-1110`, `database.py:3624-3696`).
- J02 high: restored artifact risk flags lose `artifact_id` because snapshot/restore omit it (`llm_jobs.py:779-795/1081-1094`), leaving stale/orphaned artifact flags.
- J03 high: reversed bounds and signed range-shaped values are accepted (also P02/P03).
- J04 high: custom rename and stale ExtractionEntry identities (also P04/P05).
- J05 high: entry-linked verify findings can be unapplyable (also U03).
- J06 medium: chat newest-50 lookup and per-conversation UI vs per-patient lock (also U05).
- J07 medium: deployment publishes `8501:8501` on all interfaces despite no authentication and medical data (`docker-compose.yml:9-12`).
- J08 release: version remains 0.9.0; README/CHANGELOG test counts disagree with current 712-test baseline.
- Negative checks: scoped `only_files`, finding transactionality, one-sided range replacement, chat adoption ownership, and stale selectbox crash hypotheses did not reproduce. Single-process job locks are not multi-worker safe.

## Independent baseline
- `.venv/bin/python test_blutbild_buddy.py`: 712 tests, OK, 3 skipped (run by main review).
- `.venv/bin/python -m unittest test_blutbild_buddy`: 712 tests, OK, 3 skipped (second documented ordering, run by main review).
- Application source remains unchanged; only `docs/v1-0-0-review.md` is new, alongside the two pre-existing deleted docs.

## Final verification checkpoints
- [x] Independently inspect/reproduce the highest-impact candidates and record exact final evidence.
- [x] Review analyzer/LLM client and background jobs/tests/release configuration.
- [x] Consolidate duplicates (especially qualitative abnormality/risk and series identity) and assign final severity.
- 2026-12-24: Additional source/probe findings N01–N03: reprocess matching includes `original_name`, `result_date`, and `column_label` even when page/position is stable, so changed metadata loses corrections/review verdicts (`llm_jobs.py:532-590`, `1270-1345`); `CRITICAL_DIRECTIONS` configures only `cohb`, so eGFR resolves to `both` despite the low-only comment (`config.py:791-818`); LLM Jobs renders only the newest 20 jobs (`ui/tabs/llm_jobs.py:106-145`).
- 2026-12-26: N01 design review: the current matcher already requires exact agreement on page/position plus `original_name`, `result_date`, and `column_label`; it does not prefer position over marker/series metadata. The proposed preference for page/position/`entry_uid` was rejected because those coordinates are derived from LLM output and can shift when rows are inserted, deleted, or reordered. The remediation policy is fail closed: apply a correction or review verdict only with a proven stable identity or unique agreement of marker/series/location; otherwise leave the new reading unchanged and report the verdict as lost loudly.
- 2026-12-26: IDENT completed in `a6217309ca9087f4e5443938044652b4a5a05966`: patient-scoped rename/extraction-entry identity, atomic series repair, fail-closed reprocess matching, and series/unit/date-safe analyzer and LLM context. Added synthetic analyzer regressions and AppTest coverage for series repair and entry-only rename. Both required full-suite orders passed: 752 tests, 0 failures, 3 skipped.
- 2026-12-24: A07 was narrowed after a synthetic probe. A simple undated row sorts before dated rows, but an undated row in a separate unit series is still considered current (`analyzer.py:1024-1045`) and can emit a stale critical flag beside a newer dated normal value. A12 is normally masked by app-startup stale-job marking (`app.py:51-60`, `database.py:4329-4360`), so it is a robustness issue for direct worker/multi-process use rather than a normal startup data-loss claim.
- 2026-12-24: Negative check N04 rejected: `_update_progress()` stores a rounded percentage in both fields (`llm_jobs.py:330-345`), and every UI display divides `progress_current` by 100 (`app.py:172`, `ui/helpers.py:219`, `ui/tabs/chat.py:562`, `ui/tabs/llm_jobs.py:185`). The fields are redundant but the progress bar is correct; do not report a 100%-while-running defect.
- 2026-12-24: Final triage groups the qualitative state loss (P06–P08), qualitative analysis/export omissions (U01/U04/A03), series identity loss (P09/A04/A08), and reprocess matching (N01) into coherent findings for the user-facing report. No application code was modified.
- 2026-12-24: Release/security check: Compose publishes `8501:8501` on all host interfaces while the app has no authentication and the patient picker exposes every patient; this is a release blocker if the supplied container deployment is exposed. `APP_VERSION` is still `0.9.0`, README says 702 tests, CHANGELOG says 704, and the current baseline is 712. No CI/release workflow, pre-commit config, or release script was found.
- 2026-12-24: Final report will separate the critical conditional deployment exposure, high data-integrity/medical-risk findings, medium UI/LLM consistency findings, and low-severity polish/release items. The two pre-existing deleted documentation files remain untouched.
- 2026-12-25: Patient-picker diagnostic added as U08/U13. U08 duplicate-label collision reproduced with synthetic AppTest data; U13 rename reset reproduced, while the merge path remains un-reproduced. Plain reruns and unique-name manual-correction/accept-proposal probes preserved selection. No application code was modified.

- 2026-12-26: Review of BASE, VAL, and IDENT: sound apart from one regression in IDENT (reports whose result columns carry a date produced no trend) and incomplete rules for multi-marker patterns; both fixed in `2d5c2f4`.
- 2026-12-26: QUAL, LIFE, REVIEW, ANALYZE, and REL completed. An additional independent review found issues that this document had missed, among them titers read as numbers, urine values filed under blood markers, dates invented from file names, tripled timeouts through client retries, and an accepted fix that a later re-extraction undid. They are fixed; the ones left open are listed below.
- 2026-12-26: End-to-end check with synthetic data on Python 3.14: a database written by v0.9.0 was opened with 1.0.0, every tab was visited in a browser, reports were re-extracted, and the process was killed during a re-extraction. No data was lost, no page raised an error, and the interrupted job was marked after the restart. Full suite: 813 tests, 0 failures, 3 skipped in both orders.

## Open after v1.0.0

- Package `UI`. The most relevant items: renaming or merging a patient can move the selection to the first patient in the list (U13), two patients with the same label cannot be told apart in the picker (U08), and Risks shows the green "no risk" state when no analysis has run yet (U06).
- Renaming a built-in marker switches off its rules and unit conversion, because these are keyed by the built-in name.
- An upload that was assigned to the wrong patient cannot be removed before processing.
- Merging two patients drops the favourites of the merged one.
- Comparison results ("< 5") can only be corrected to a number.
- The container runs as root, and an API key entered in Settings is stored in plain text with each job.
- Extraction quality depends on the model. It was tested with a stand-in, not with a real one.

## Release checklist

- [x] `python test_blutbild_buddy.py` and `python -m unittest test_blutbild_buddy` pass.
- [x] Upgrade from a v0.9.0 database, all tabs, re-extraction, and recovery after a kill checked with synthetic data.
- [x] Compose listens on `127.0.0.1` by default; README documents the missing login and the single-instance rule.
- [x] `config.APP_VERSION`, README, and CHANGELOG agree on version and test count.
- [ ] Back up the real database, then process one or two real reports with the real model and compare them with the paper.
- [ ] Build the Docker image and open the app from the device that will use it (`BLUTBILD_BIND`).
- [ ] Set the date in `CHANGELOG.md`, merge, tag `v1.0.0`, and publish.

## Implementation plan — 2026-12-26

**Status:** completed for v1.0.0, except package `UI`. Implementation plan and progress record. Work packages are implemented incrementally as authorized; deployment and release-metadata changes remain subject to their own package. The pre-existing deleted documentation files remain untouched, and no real patient data may be used in tests or examples.

**Ordering:** complete Phase 0 and the safety/validation parts of Phase 1 first. Identity and qualitative-data changes in Phase 2 must precede the durable reprocess and downstream-analysis work that depend on them. Each package should land with its regression tests; do not wait until the end of the whole plan to fix reproduced data-loss or medical-correctness issues.

### Work package status

| Package | Status | Commit / notes |
|---|---|---|
| `BASE` | Complete | `4d67b25` — synthetic remediation fixtures and negative-check regressions. |
| `VAL` | Complete | `988c5ac` — patient-name, signed range, and reference-bound validation; 732 tests OK (3 skipped) in both orders. |
| `IDENT` | Complete | `a621730` — rename, extraction-entry, series identity, analyzer safeguards, and UI regressions; 752 tests OK (3 skipped) in both orders. |
| `QUAL` | Complete | `1edc8e6` — one meaning for qualitative results and titers, consistent value/kind/raw fields, corrections and accepted fixes; existing rows are healed once at startup. |
| `LIFE` | Complete | `99a67e7` — a report is replaced in one transaction instead of snapshot and restore; deletion is refused while a job is active; abort is checked before every write; interrupted jobs rebuild the risk list. |
| `REVIEW` | Complete | `1edc8e6`, `99a67e7` — entry-linked findings work end to end; an accepted fix updates value, review entry, abnormal flag, and risks together. |
| `ANALYZE` | Complete | `2d5c2f4`, `7d25eac` — shared selection policy (`measurements.py`), text results everywhere, one-sided ranges, date order, selected range in chat, single-image validation, urine/stool/CSF kept apart from blood. |
| `UI` | Not done | Skipped on purpose (2026-12-26): version 2.0 replaces the interface. U02, U05–U13, J06, and N03 stay open, apart from the parts covered by `ANALYZE`. |
| `REL` | Complete | Compose binds to `127.0.0.1` unless `BLUTBILD_BIND` is set; security model, single-instance rule, version, changelog, and release checklist are written. Tagging and publishing are manual. |

### Work packages

| Package | Phase | Findings covered | Purpose |
|---|---:|---|---|
| `BASE` | 0 | All active findings; negative checks retained | Establish a repeatable synthetic test baseline and shared test helpers. |
| `VAL` | 1 | C02, C03, P02, P03, P10, J03 | Make patient-name, value, and reference-bound parsing fail safely and consistently. |
| `IDENT` | 2 | C01, C04, C06, P04, P05, P09, A04, A08, J04, N01 | Make renames, extraction entries, and result-series identities stable and repairable. |
| `QUAL` | 2 | P06, P07, P08, P11, U01, U04, A03 | Define and preserve qualitative measurements, raw readings, review state, and abnormality. |
| `LIFE` | 1/3 | C05, P01, P07, A06, A12, J01, J02, N01 | Make report deletion, reprocess, restore, and abort behavior atomic and recoverable. |
| `REVIEW` | 4 | C06, P08, P09, U03, A05, J05 | Make entry-linked findings and accepted fixes apply completely or not at all. |
| `ANALYZE` | 5 | U01, U04, A01–A04, A07–A11, A13, A14, N02 | Use consistent active data, series, units, dates, medical language, and LLM payloads. |
| `UI` | 6 | U02, U04–U13, A11, J06, N03 | Align tabs, chat, patient selection, job feedback, and translations with backend state. |
| `REL` | 7 | J07, J08 | Make deployment safe and release metadata accurate before v1.0.0. |

### Phase 0 — Baseline and test harness (`BASE`)

- Preserve the current HEAD and the two pre-existing documentation deletions. Use only temporary databases, synthetic PDFs, fictional markers, and synthetic patients.
- Keep both required test commands in the verification loop: `python test_blutbild_buddy.py` and `python -m unittest test_blutbild_buddy`. Record the resulting counts rather than assuming the historical 712/702/704 numbers remain current.
- Add reusable helpers for patient-scoped rows, active versus disabled/quarantined measurements, qualitative values, date/series identity, finding targets, and reprocess snapshots.
- Convert each reproduced candidate into a focused regression test alongside its fix. Include AppTest cases for widget behavior and temporary-DB integration cases for transactions.
- Retain the negative-check tests for transactional finding application, scoped `only_files`, one-sided range replacement, chat-adoption ownership, and stale selectbox handling. Do not “fix” the rejected progress-bar hypothesis in N04.

### Phase 1 — Safety and input validity (`VAL`, with immediate `LIFE` guards)

1. **Patient names (`C03`, `P10`)**
   - Make `normalize_patient_name()` total for underscores, punctuation-only input, whitespace, and other degenerate strings; return a safe normalized/empty result rather than raising.
   - Apply the same blank/duplicate validation at patient creation and rename call sites, with a translated user-facing error.
   - Test direct normalization, UI creation, rename, and duplicate-name collisions.

2. **Values and reference bounds (`C02`, `P02`, `P03`, `J03`)**
   - Route extraction, manual edits, finding fixes, and reprocess restoration through one range/value parser.
   - Reject reversed separate or raw bounds such as `10–5`; preserve valid one-sided `<`/`>` ranges and their existing opposite-bound-clearing behavior.
   - Distinguish a signed numeric value from a range-shaped string, so `-3 - 3` cannot become numeric `-3`.
   - Make abnormality calculation refuse invalid/reversed bounds and add extraction, manual-edit, finding-fix, and reprocess regression cases.

3. **Immediate lifecycle containment (`C05`, `P01`, `A06`, `A12`, `J01`)**
   - Guard report deletion with patient ownership and active-job checks so a user deletion cannot be undone by a reprocess snapshot.
   - Check abort immediately before the risk/delete/insert write phase, not only before LLM calls, and roll back or abort the write if cancellation won the race.
   - Restore persisted abort state when a worker starts, while retaining the existing startup stale-job marking. Test direct worker use separately from normal app startup.
   - These guards are independent of the later durable-snapshot redesign and should not be delayed by it.

### Phase 2 — Stable identity and qualitative data (`IDENT`, `QUAL`)

1. **Renames and extraction-entry identity (`C01`, `C04`, `P04`, `P05`, `J04`)**
   - Replace the custom-biomarker joined `Query.update()` path with a patient-scoped transactional row update that works with the current SQLAlchemy mapping.
   - Make registry rename update extraction-entry identities as well as registry aliases and affected patient rows. A later review confirmation or reprocess must not resurrect the old canonical name.
   - Use stable entry/report/source-location identity for in-report repair. For reprocess matching, do not treat page/position or `entry_uid` as stable across extraction runs; require a genuinely stable identity or unique marker/series/location agreement, otherwise fail closed and report the item as lost. Add rename-then-confirm, rename-then-reprocess, and custom-marker rename tests.

2. **Result-series identity (`C06`, `P09`, and the series portions of `A04`/`A08`/`N01`)**
   - Validate duplicate or missing result-column assignments deterministically instead of allowing two entries to collapse into one series.
   - Define a stable series key that retains report, result column/date/label, and extraction-entry identity where available. Repair must update entry column indices, DataPoint series fields, and related findings atomically.
   - Test duplicate declared columns, missing column indices, staged Confirm/Correct/Reject, and subsequent reprocess matching. Do not use list position or the extraction-local `entry_uid` alone for cross-reprocess matching; require unique marker/series/location agreement or a genuinely stable identity.

3. **Qualitative measurement model (`P06`, `P07`, `P08`, `P11`)**
   - Make the value kind explicit (for example numeric, qualitative, empty, or parse failure), preserve `value_raw`, and keep value/unit/range/kind fields mutually consistent.
   - Centralize abnormality recomputation so numeric `None`, qualitative text, cleared values, manual correction, and reprocess restoration cannot leave a stale or incorrectly cleared `is_abnormal` flag.
   - Provide a review/manual-correction path for free-form qualitative readings, including registry-free values, with an explicit patient-scoped validation policy.
   - Numeric finding fixes must reject a qualitative target or perform an explicitly defined conversion of all related fields; they must never leave `value_kind`, `value`, and `value_raw` describing different measurements.
   - Add tests for normalization, reprocess correction restoration, numeric-fix attempts on qualitative rows, and qualitative correction/activation.

### Phase 3 — Durable reprocess and recovery (`LIFE`)

- Replace the memory-only reprocess restore payload with a durable snapshot/journal or an equivalent transactional recovery mechanism. A crash, abort, per-PDF failure, or concurrent deletion must not lose the only recoverable copy.
- Restore every report-scoped child and identity field, including corrections, review entries/decisions, findings, artifacts, and `artifact_id` on restored artifact risk flags (`J02`). Add crash/failure injection around delete, extract, restore, and commit boundaries.
- For `N01`, do not prefer page/position/`entry_uid` over marker/series metadata: those coordinates are derived from LLM output and can shift when rows are inserted, deleted, or reordered. Apply a correction or review verdict only when a genuinely stable identity is available or unique agreement across marker/series/location proves the same row. If identity is ambiguous, leave the replacement reading unchanged and report the correction/verdict as lost with a loud warning. Any content-aware alignment that preserves corrections across such shifts must be designed separately and regression-tested rather than inferred from position.
- Define the concurrency policy explicitly: either implement database-backed job/report leases for multiple workers, or document and enforce a single-worker deployment. The current in-process kind locks are not a multi-worker safety mechanism.
- Reproduce the previously untested merge/delete and real-browser cancel paths; add integration tests for delete-during-reprocess, restart during restore, and abort during write.

### Phase 4 — Review targets and atomic fixes (`REVIEW`)

- Support `target_type="extraction_entry"` end to end for verify findings: rendering, Accept/Correct/Reject, patient ownership, activation, and finding dismissal must use the same entry identity. Remove the unknown-target/unapplyable path (`U03`, `J05`).
- Reuse the Phase 2 qualitative validation for finding fixes (`P08`) and ensure duplicate-series repair updates all affected entry and DataPoint identities (`C06`, `P09`).
- After an accepted fix, recompute derived abnormality and refresh affected risk flags with the same transactional outcome as the fix, or provide a recoverable, idempotent follow-up that cannot be partially skipped (`A05`). Match the manual-edit behavior without introducing duplicate findings.
- Test accepted, rejected, repeated, and stale findings, including entry-linked verify findings and qualitative rows. Preserve the existing transactional property identified as a negative check.

### Phase 5 — Analysis, LLM context, and extraction robustness (`ANALYZE`)

- Introduce one shared measurement-selection policy for active, disabled, pending/quarantined, qualitative, and raw-value rows. The recommended fail-closed default is to exclude unreviewed/disabled rows from analyses and include confirmed active qualitative rows with their raw reading; document any quality-check exception explicitly (`A03`, `A13`, `U01`, `U04`).
- Make analyzer grouping respect canonical marker, unit, result date, and series identity. Never collapse parallel result columns into a fabricated trend, and only claim cross-marker simultaneity when report/date/series evidence supports it (`A04`, `A08`).
- Define marker/cross-marker directions explicitly. Rules requiring elevation must not fire for low values, and eGFR must follow its low-only configuration (`A01`, `N02`). Replace deterministic diagnostic/treatment assertions with informational, non-diagnostic wording (`A02`).
- Select current measurements using dated evidence before undated rows, scoped to the same marker/unit/series. An undated row in another unit series must not override a newer dated normal result (`A07`).
- Format one-sided ranges without `None–10` or `— [ABNORMAL]` artifacts, sort historical dates as actual dates rather than `dd.mm.yyyy` strings, and make chat prompts describe the selected UI range rather than a fixed five-year window (`A09`, `A10`, `A11`).
- Build quality-check and summary/history payloads with the same active/qualitative/raw-value policy as analysis; do not send disabled/quarantined rows as though they were active measurements (`A03`, `A13`).
- Validate single-image batch extraction responses even when page indices are absent: require exactly one matching page or retry/fail closed rather than accepting an unverifiable result (`A14`).

### Phase 6 — UI, chat, patient selection, and job feedback (`UI`)

- Make date-only range ends inclusive through the selected day across chat, Overview, Trends, artifacts, and interpretation/history paths; use one date/datetime boundary helper (`U02`).
- Include active qualitative rows consistently in All Values, XLSX, Trends, and summary/history collection through the shared query policy (`U04`).
- Align chat composer/lock state with the selected conversation, make the active-job lookup complete rather than limited to the newest 50, and ensure worker updates check conversation identity before changing `updated_at` (`U05`, `J06`). Pass the actual selected date range to the chat prompt (`A11`).
- Use stable patient IDs as selectbox values/option keys and disambiguate duplicate display labels. Store the selected patient ID rather than a `Patient` ORM object, and re-key or clear selection after rename, merge, or delete. Reproduce and test the merge path and duplicate-label browser behavior (`U08`, `U13`).
- Make Overview risk counts and Risks use the same explained/unexplained policy, and show an explicit no-data state instead of a misleading green no-risk state (`U06`). Validate empty-registry Settings Apply and show a safe message instead of raising (`U07`).
- Include `verify_extraction` in job-finish flash routing, route error results to their originating tabs where applicable, and provide pagination/filtering or another complete view instead of silently showing only the newest 20 jobs (`U09`, `N03`).
- Consume queued success flashes before the final-patient early return (`U10`). Remove or wire the discarded `load_data()` result so every rerun is not doing unused report loading (`U11`).
- Complete the DE/EN labels, `BERICTNOTIZEN` typo, stale reprocess wording, and translation placeholder fixes (`U12`). Keep widget keys and tab-position regression tests in place.

### Phase 7 — Deployment and v1.0.0 release (`REL`)

- Treat the Compose exposure as a release blocker when the container is exposed beyond loopback: default to `127.0.0.1:8501:8501` for local use, or require authentication/authorization before publishing on other interfaces. Document the chosen security model and patient-data exposure (`J07`).
- After the fixes are verified, update `config.APP_VERSION`, README, CHANGELOG, and test-count claims from the actual final baseline (`J08`). Record the qualitative-results and post-tag changes in the release notes.
- Add a release checklist covering both test orders, AppTest/browser regressions, synthetic concurrency/recovery tests, deployment binding/authentication, and documentation counts. Do not claim multi-worker support unless the Phase 3 locking policy implements it.

### Finding-to-package traceability

| Finding IDs | Package(s) | Disposition |
|---|---|---|
| C01, C04, P04, P05, J04 | `IDENT` | Consolidated custom/registry rename and stale extraction-entry identity work. |
| C02, P02, P03, J03 | `VAL` | Consolidated reversed-bound and range-shaped value validation. |
| C03, P10 | `VAL` | Consolidated degenerate patient-name normalization. |
| C05, P01, J01 | `LIFE` | Consolidated deletion/reprocess race and non-destructive recovery. |
| C06, P09 | `IDENT` + `REVIEW` | Duplicate result-column identity and staged-repair work. |
| P06, P07, P08, P11 | `QUAL` + `REVIEW` (+ `LIFE` for P07) | Qualitative state, correction, and finding-fix consistency. |
| U01, A03 | `QUAL` + `ANALYZE` | Qualitative rows in analysis and downstream payloads. |
| U02 | `UI` | Inclusive date-range end boundaries. |
| U03, J05 | `REVIEW` | Entry-linked verify finding application. |
| U04 | `QUAL` + `ANALYZE` + `UI` | Qualitative rows in queries, exports, Trends, and history. |
| U05, J06 | `UI` | Chat lock scope, complete lookup, and conversation identity. |
| U06 | `UI` | Risk-count policy and no-data empty state. |
| U07 | `UI` | Empty-registry Settings validation. |
| U08, U13 | `UI` | Unique patient-picker identity and selection restoration. |
| U09, N03 | `UI` | Job flash/error routing and complete job listing. |
| U10, U11, U12 | `UI` | Flash ordering, unused loading, and translations. |
| A01, N02 | `ANALYZE` | Explicit high/low/both rule directions. |
| A02 | `ANALYZE` | Informational rather than diagnostic medical text. |
| A04, A08 | `IDENT` + `ANALYZE` | Series/unit-aware grouping and context. |
| A05 | `REVIEW` | Risk refresh after accepted findings. |
| A06, A12 | `LIFE` | Abort write barrier and persisted abort restoration. |
| A07 | `ANALYZE` | Dated-versus-undated current-measurement selection. |
| A09, A10 | `ANALYZE` | One-sided range formatting and chronological date sorting. |
| A11 | `UI` + `ANALYZE` | Selected-range chat prompt. |
| A13 | `ANALYZE` | Explicit quality-check payload policy. |
| A14 | `ANALYZE` | Single-image extraction response validation. |
| J02 | `LIFE` | Artifact identity in reprocess snapshot/restore. |
| J07, J08 | `REL` | Safe deployment and accurate release metadata. |
| N01 | `IDENT` + `LIFE` | Fail-closed reprocess matching; preserve verdicts only when row identity is proven. |
| N04 | None | Rejected hypothesis; no implementation work. |

### Final verification and no-action notes

- Run focused package tests, the complete suite in both documented orders, AppTest UI regressions, and synthetic temporary-DB concurrency/recovery probes. Add a visible-browser check for duplicate patient labels and cancel/reprocess behavior where AppTest cannot prove the interaction.
- Verify patient ownership on every changed read/write, pending/quarantined exclusion, date/series behavior, reprocess preservation, fail-closed LLM extraction/audit, and atomic finding application.
- For `N01`, test inserted, deleted, and reordered extraction rows, including a synthetic correction such as `99.0` for marker A. Assert that an ambiguous shifted row is never chosen and that the correction/verdict is reported as lost instead of being applied to a plausible but wrong measurement.
- Keep the negative checks as regression coverage; they are not new defects. N04 remains explicitly rejected, and the stale-selectbox crash hypotheses that did not reproduce should not be reopened without new evidence.
- Do not copy real patient names, values, PDFs, logs, or other private data into tests, documentation, or release artifacts.
