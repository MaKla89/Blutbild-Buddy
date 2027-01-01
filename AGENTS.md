# Rules for changes

`docs/specification.md` says what the app does and which rules it follows. Change it together with the code.

## Where things are

| Path | Content |
| --- | --- |
| `src/blutbild_buddy/access.py` | Who may do what |
| `src/blutbild_buddy/api/` | Addresses of the server |
| `src/blutbild_buddy/app.py` | Protection that applies to every request |
| `src/blutbild_buddy/knowledge/` | Medical knowledge as data, with its checks |
| `src/blutbild_buddy/reading.py`, `assess.py`, `datacheck.py` | Rules: reading a value, status and risks, data check |
| `src/blutbild_buddy/extract.py`, `meaning.py`, `review.py`, `aireview.py`, `cutout.py`, `places.py`, `pdfrows.py`, `pages.py` | Reading reports, questions, AI review, import |
| `src/blutbild_buddy/recheck.py` | Compares saved values with their reports again, page by page. Finds differences and never changes anything itself |
| `src/blutbild_buddy/sheets.py`, `pressure_file.py`, `pressure.py` | Blood pressure: opening a table, its columns, averages and their rules |
| `src/blutbild_buddy/glucose_file.py`, `glucose.py` | Blood glucose at home: columns of a table, averages and rules for single readings |
| `src/blutbild_buddy/weight_file.py`, `weight.py` | Weight at home: columns of a table, course, BMI and its rules |
| `src/blutbild_buddy/medication.py` | Medication: doses over time, and what the language model is told about them |
| `src/blutbild_buddy/value_tables.py` | What the tables with blood glucose and weight have in common: dates, units, readings that are saved already |
| `src/blutbild_buddy/llm_columns.py` | The language model names unknown columns, for all three home tables |
| `src/blutbild_buddy/llm_readings.py`, `home_files.py` | The language model copies readings from home out of photos and unusual files, the checks for that, and the files meanwhile |
| `src/blutbild_buddy/home_pages.py` | Notices if a file under “Reports” holds readings from home, so that a person can open the right import |
| `src/blutbild_buddy/glucose_lab.py` | Laboratory glucose and HbA1c beside the readings from home, compared but never mixed |
| `src/blutbild_buddy/units.py` | The unit that an account prefers. Only for showing, never for rules |
| `src/blutbild_buddy/efforts.py` | Which levels of thinking a model has, as each program says it |
| `src/blutbild_buddy/llm.py`, `texts.py`, `assistant.py`, `topic.py`, `suggest.py`, `holistic.py`, `calculate.py`, `tasks.py`, `worker.py` | Language model, texts, background tasks |
| `src/blutbild_buddy/backup.py`, `maintenance.py` | Backups, and restoring one while the app is running |
| `src/blutbild_buddy/models.py`, `migrations/` | Tables and their upgrades |
| `web/src/` | Interface, built into `src/blutbild_buddy/web/` |
| `tests/`, `web/e2e/` | Tests of the server, and in a real browser |

## Rules

- Every address uses exactly one rule from `access.py`. `tests/test_access.py` finds every new address by itself.
- No access gives the same answer as not existing: `not_found`.
- Refusals are codes from `problems.py`. The interface has a German and an English sentence for each one.
- Logs, the activity log and errors never contain names of people, values or anything that was typed in.
- Texts for people are in `texts.en.ts` and `texts.de.ts`, always in both. German uses “du”.
- A status is never shown by colour alone.
- Only invented people in tests and pictures, such as “Alex Sample”.
- The app must run on a NAS with 2 GB of memory and a processor without AVX. No pandas, no polling on the server, no writes to the disk while nobody uses it.
- Status, urgency and corrections come from fixed rules, never from the language model.
- The language model may say what an unknown name or word means (`meaning.py`), but a person has to confirm it, or an AI review that a person started.
- Nothing from a report counts before a person has confirmed it, an AI review that a person started has checked it, or a person has chosen “accept all suggestions” and finished the review. What only the AI has checked, or what was accepted with “accept all suggestions”, is marked everywhere, also for the doctor, until a person confirms it.
- The language model may say that a file under “Reports” holds readings from home, but a person decides whether it goes to the import or is read as a report.
- The language model copies readings from home only if a person asks for it. Fixed rules look up every value and date in the text, and a photo is read twice. What they cannot confirm is only saved if a person ticks it. A person sees every reading before it is saved, so these readings carry no “AI” mark.
- In an AI review the model never learns what was read before, and fixed rules decide whether its answer counts. Whose report it is, dates, arterial or venous blood, the same sample in two reports, and every value that would be “Act soon” stay with a person.
- In the check of saved values the model never learns what is saved. Every difference waits for a person, and a match does not remove the “AI” mark.
- Medical ranges, limits, factors and patterns need a source and a date to be `checked`. Without them they stay unchecked and are not used for “Notable” or “Act soon”. A comparison by an AI is marked as `source-check`, never as a check by a doctor.
- What the language model writes is only shown if every number in it was given to it. The app does all calculations (`calculate.py`). The model may only name a formula, with references instead of measured values. Only the assistant and the holistic analysis may add numbers from general knowledge, in braces, and the interface marks them.
- The language model never changes anything. It may suggest a change only with the words of the person, and it happens when that person presses the button (`suggest.py`).
- The language model may connect facts and name possible causes, as an idea and never as a diagnosis. That never changes a status, an urgency or a warning.
- Consequences and symptoms in texts come from `effects` in the knowledge package, with a source, never from the memory of the language model.
- New parts need a licence from `src/blutbild_buddy/allowed_licences.json`. GPL, LGPL and AGPL are not allowed.
- After a change to `models.py`, add a migration. Never edit one that is already on GitHub.

## Checks

```bash
uv run pytest -q
```

```bash
uv run ruff check .
```

```bash
cd web && npm run build && npm test
```

GitHub runs all of them for every pull request, see `.github/workflows/tests.yml`.

To look around with invented people and a pretend language model, for example for pictures:

```bash
uv run python tests/demo.py --port 8501
```
