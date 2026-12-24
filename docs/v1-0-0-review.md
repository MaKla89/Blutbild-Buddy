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
- U08 medium: main patient picker does not disambiguate duplicate legacy names (`app.py:134-149`), unlike Patients tab.
- U09 low: `verify_extraction` missing from job finish flash keys; error results generally not routed to originating tabs (`ui/tabs/llm_jobs.py:46-60`, `ui/tabs/mapping.py:802-808`).
- U10 low: deleting final patient delays queued success flash because early return precedes consumer (`ui/tabs/patients.py:79/368/445`).
- U11 low: `load_data()` loads all reports and result is discarded on every rerun (`app.py:209`, `ui/helpers.py:512-535`).
- U12 low: hardcoded English settings labels, `BERICTNOTIZEN` typo, stale reprocess wording, and translation placeholder mismatch (`ui/tabs/llm_settings.py:76-103`, `ui/tabs/chat.py:186`, `translations.py:137/783/416/1061`).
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
- 2026-12-24: A07 was narrowed after a synthetic probe. A simple undated row sorts before dated rows, but an undated row in a separate unit series is still considered current (`analyzer.py:1024-1045`) and can emit a stale critical flag beside a newer dated normal value. A12 is normally masked by app-startup stale-job marking (`app.py:51-60`, `database.py:4329-4360`), so it is a robustness issue for direct worker/multi-process use rather than a normal startup data-loss claim.
- 2026-12-24: Negative check N04 rejected: `_update_progress()` stores a rounded percentage in both fields (`llm_jobs.py:330-345`), and every UI display divides `progress_current` by 100 (`app.py:172`, `ui/helpers.py:219`, `ui/tabs/chat.py:562`, `ui/tabs/llm_jobs.py:185`). The fields are redundant but the progress bar is correct; do not report a 100%-while-running defect.
- 2026-12-24: Final triage groups the qualitative state loss (P06–P08), qualitative analysis/export omissions (U01/U04/A03), series identity loss (P09/A04/A08), and reprocess matching (N01) into coherent findings for the user-facing report. No application code was modified.
- 2026-12-24: Release/security check: Compose publishes `8501:8501` on all host interfaces while the app has no authentication and the patient picker exposes every patient; this is a release blocker if the supplied container deployment is exposed. `APP_VERSION` is still `0.9.0`, README says 702 tests, CHANGELOG says 704, and the current baseline is 712. No CI/release workflow, pre-commit config, or release script was found.
- 2026-12-24: Final report will separate the critical conditional deployment exposure, high data-integrity/medical-risk findings, medium UI/LLM consistency findings, and low-severity polish/release items. The two pre-existing deleted documentation files remain untouched.
