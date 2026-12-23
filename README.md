# 🩸 Blutbild-Buddy

> **Prototype warning:** This project was vibe-coded. Treat it as a prototype, not production software or medical advice.

A Streamlit app for turning blood-test and lab-report PDFs into structured, patient-specific histories. It uses an OpenAI-compatible LLM endpoint to extract measurements and qualitative findings, stores the data in SQLite, and provides trends, risk flags, summaries, and chat. The UI is available in German and English; the built-in biomarker registry is German-centric.

## What you can do

- **Manage patients safely.** Create, select, rename, merge, and delete patients under **Verwaltung → Patienten** / **Management → Patients**. Reports, uploads, jobs, and analysis are scoped to the selected patient.
- **Upload and extract PDFs.** Select a patient, open **Berichte / Reports**, upload PDFs, and click **Process All PDFs**. Pages are rendered as images and sent to the LLM; numeric biomarkers and qualitative findings are stored. Duplicate PDF hashes are skipped.
- **Review extraction.** Use **Verwaltung → Datenqualität / Data Quality** to inspect source pages, confirm/correct/reject staged entries, review data-quality findings, and edit values, units, or reference ranges. Optional staged review can be enabled in Settings.
- **Follow changes over time.** Overview, Report Details, and Biomarker Details provide summaries, abnormal values, favorite-marker charts, and per-marker trends with reference ranges. Reports containing several result columns or draw dates keep each measurement series separate.
- **Review risks.** **Risiken / Risks** shows out-of-range values, concerning trends, volatility, missing markers, cross-biomarker patterns, and qualitative findings, with severity and optional LLM ranking and explanations.
- **See and export everything.** **Alle Werte / All Values** provides a biomarker-by-measurement-date matrix and XLSX export. Disabled values remain visible with highlighting; values awaiting review stay out of analyses and export until reviewed.
- **Chat with your data.** Ask questions using measurements and qualitative findings from the selected date window. Conversations and answers are stored in the database, and an empty date window does not hide an existing transcript.
- **Re-extract safely.** Reprocess existing reports after changing the LLM or registry. Previous data is snapshotted, and disabled values/artifacts and manual corrections are restored where possible.
- **Run long tasks in the background.** **LLM Jobs** shows progress and supports abort; chat answers and other long-running operations survive tab switches and page refreshes.

## Quick start

### Local

Python 3.14 is used by this project.

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
python -m pip install -r requirements.txt

# 3. Start the app
streamlit run app.py
```

Open http://localhost:8501, then:

1. Create or select a patient under **Verwaltung → Patienten** / **Management → Patients**.
2. Configure the LLM endpoint under **Verwaltung → Einstellungen** / **Management → Settings**, or with environment variables.
3. Open **Berichte / Reports**, upload PDFs for that patient, and process them.

Keep `streamlit==1.58.0` and `starlette==1.3.1` paired; see `requirements.txt`.

### Docker

Create an optional `.env` file (it is gitignored) with your LLM overrides:

```dotenv
# LLM_BASE_URL=http://172.17.0.1:8888/v1
LLM_MODEL=unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M
LLM_API_KEY=your-api-key-here
LLM_TIMEOUT=300
```

Then build and start the app:

```bash
docker compose up -d --build
```

Open http://localhost:8501. Compose uses `http://172.17.0.1:8888/v1` for `LLM_BASE_URL` when the variable is unset. That is its bridge-network default; set `LLM_BASE_URL` to an address reachable from the container if your LLM is elsewhere. **Do not use `localhost` for a host LLM while the app runs in Docker.** The database and uploaded PDFs persist in the `blutbild-data` and `blutbild-reports` Docker volumes.

## Configuration and storage

The local defaults are `LLM_BASE_URL=http://localhost:8888/v1`, `LLM_MODEL=unsloth/Qwen3.6-35B-A3B-MTP-GGUF`, an empty API key, and a 300-second timeout. The supported variables are:

| Variable | Purpose |
|----------|---------|
| `LLM_BASE_URL` | OpenAI-compatible endpoint URL |
| `LLM_MODEL` | Model identifier expected by the endpoint |
| `LLM_API_KEY` | Optional API key |
| `LLM_TIMEOUT` | Maximum wait time per LLM request, in seconds |

Settings are edited as drafts in the Settings tab. **Save** applies them to the current app session; **Test Connection** tests the drafts without saving them. Environment variables provide the startup defaults.

The SQLite database is stored at `data/blutbild_buddy.db`. Uploaded PDFs are kept under `reports_input/` (or `/app/reports_input` in Docker), and each pending upload is associated with its patient in the database.

The biomarker registry covers common German lab markers, aliases, units, and default reference ranges. Names, units, and ranges can be maintained in Settings and Data Quality. Qualitative report text is captured as artifacts, can be enabled or disabled in Report Details, and is available to summaries, risk analysis, and Chat.

## Privacy and data safety

Keep real patient names, report PDFs, exports, screenshots, and local paths out of version control. The database and `reports_input/` are gitignored; use synthetic records for reviews and tests. Patient-scoped reads and writes, hash-bound reprocessing, and transactional finding updates are intended to prevent cross-patient access and partial data changes.

## Tests

Run both commands from the project root; they use different test ordering:

```bash
.venv/bin/python test_blutbild_buddy.py
.venv/bin/python -m unittest test_blutbild_buddy
```

Tests use `unittest` and mock LLM calls for the extractor and analyzer tests. The v0.8.6 review draft passes **670 tests, 0 failures, 3 skipped** in both orders; the committed `HEAD` passes **645 tests** in both orders. See `CHANGELOG.md` for the remaining release-candidate follow-ups.

## Development documentation

See `AGENTS.md` for architecture, data-model, and workflow notes, `CHANGELOG.md` for changes, and `docs/implementation-plan.md` for implementation phases.

## License

MIT — see [LICENSE](LICENSE). Free to use, modify, and share; attribution in the copyright notice is appreciated.

## Disclaimer

**Blutbild-Buddy is a personal prototype, not a medical device or a source of medical advice.** AI-generated summaries and risk interpretations are informational only. Always consult a qualified healthcare professional for medical decisions.
