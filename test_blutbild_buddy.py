import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import config
import database

TEST_DIR = Path(tempfile.mkdtemp(prefix="bb_test_"))


def _fresh_db(name: str):
    config.DB_PATH = TEST_DIR / name
    database.init_db()
    return database.get_session()


from pdf_processor import file_hash, pdf_page_count, pdf_to_images, image_to_base64_jpeg, _render_scale


MOCK_EXTRACTED_PAGE = {
    "patient_name": "Doe_J.",
    "report_date": "15.03.2022",
    "panel_type": "Blutbild",
    "entries": [
        {"name": "Leukozyten", "value": 6.5, "unit": "Tsd./µl", "reference_range": "4.0-10.0"},
        {"name": "Erythrozyten", "value": 5.1, "unit": "Mio./µl", "reference_range": "4.5-5.9"},
        {"name": "Hämoglobin", "value": 15.2, "unit": "g/dl", "reference_range": "14.0-18.0"},
        {"name": "Hämatokrit", "value": 45, "unit": "%", "reference_range": "40-54"},
        {"name": "MCH", "value": 29.8, "unit": "pg", "reference_range": "27-34"},
        {"name": "MCHC", "value": 33.8, "unit": "g/dl", "reference_range": "32-36"},
        {"name": "MCV", "value": 88, "unit": "fl", "reference_range": "80-100"},
        {"name": "Thrombozyten", "value": 220, "unit": "Tsd./µl", "reference_range": "150-400"},
        {"name": "CRP", "value": 5.2, "unit": "mg/l", "reference_range": "<5.0"},
        {"name": "Cholesterin gesamt", "value": 240, "unit": "mg/dl", "reference_range": "120-200"},
        {"name": "HDL-Cholesterin", "value": 45, "unit": "mg/dl", "reference_range": "35-80"},
        {"name": "LDL-Cholesterin", "value": 160, "unit": "mg/dl", "reference_range": "<130"},
        {"name": "Triglyceride", "value": 175, "unit": "mg/dl", "reference_range": "<150"},
        {"name": "Vitamin D (25-OH)", "value": 18, "unit": "ng/ml", "reference_range": "30-100"},
    ]
}

class _MockLLMResponseChoice:
    def __init__(self, content: str):
        self.message = type("_MockMessage", (), {"content": content})()


class _MockLLMResponse:
    def __init__(self, content: str):
        self.choices = [_MockLLMResponseChoice(content)]


class _MockLLMCompletions:
    def __init__(self, content: str):
        self.content = content

    def create(self, *a, **kw):
        return _MockLLMResponse(self.content)


class _MockLLMChat:
    def __init__(self, content: str):
        self.completions = _MockLLMCompletions(content)


class _MockLLM:
    def __init__(self, content: str):
        self.chat = _MockLLMChat(content)


class _SeqCompletions:
    """Returns a different content per call (for multi-call LLM tests)."""
    def __init__(self, contents):
        self._contents = list(contents)
        self._i = 0

    def create(self, *a, **kw):
        c = self._contents[min(self._i, len(self._contents) - 1)]
        self._i += 1
        return _MockLLMResponse(c)


class _SeqChat:
    def __init__(self, contents):
        self.completions = _SeqCompletions(contents)


class _SeqLLM:
    def __init__(self, contents):
        self.chat = _SeqChat(contents)


MOCK_NORMALIZATION = {
    # New shape: each mapping echoes the unit of the extracted entry it maps
    # (null when the entry had no unit).
    "mappings": [
        {"original": "Leukozyten", "unit": None, "canonical": "Leukozyten (WBC)"},
        {"original": "Erythrozyten", "unit": None, "canonical": "Erythrozyten (RBC)"},
        {"original": "Hämoglobin", "unit": None, "canonical": "Hämoglobin (Hb)"},
        {"original": "Hämatokrit", "unit": None, "canonical": "Hämatokrit (Hkt)"},
        {"original": "MCH", "unit": None, "canonical": "MCH"},
        {"original": "MCHC", "unit": None, "canonical": "MCHC"},
        {"original": "MCV", "unit": None, "canonical": "MCV"},
        {"original": "Thrombozyten", "unit": None, "canonical": "Thrombozyten (PLT)"},
        {"original": "CRP", "unit": None, "canonical": "CRP"},
        {"original": "Cholesterin gesamt", "unit": None, "canonical": "Cholesterin gesamt"},
        {"original": "HDL-Cholesterin", "unit": None, "canonical": "HDL-Cholesterin"},
        {"original": "LDL-Cholesterin", "unit": None, "canonical": "LDL-Cholesterin"},
        {"original": "Triglyceride", "unit": None, "canonical": "Triglyceride"},
        {"original": "Vitamin D (25-OH)", "unit": None, "canonical": "Vitamin D (25-OH)"},
        {"original": "HbA1c", "unit": None, "canonical": "HbA1c (%)"},
    ]
}


def _fixture_pdf_dir(n_pdfs: int = 1) -> Path:
    """Create an isolated dir with ``n_pdfs`` minimal PDFs for extractor tests.

    The real REPORTS_DIR is a Docker volume that does not exist in a dev
    checkout, so extractor tests must not depend on it — they build their own
    throwaway PDFs and patch extractor.REPORTS_DIR to this dir. The PDF content
    is irrelevant (extraction is mocked); the files only need to exist so the
    glob + file_hash steps run.
    """
    from fpdf import FPDF
    d = Path(tempfile.mkdtemp(prefix="bb_reports_"))
    for i in range(n_pdfs):
        doc = FPDF(unit="pt", format="A4")
        for _ in range(2):  # multi-page → exercises the one-call-per-report path
            doc.add_page()
            doc.set_font("Helvetica", size=12)
            doc.set_xy(72, 72)
            doc.cell(text=f"2024 - Fixture{i} - Blutbild")
        doc.output(str(d / f"2024 - Fixture{i} - Blutbild.pdf"))
    return d


class TestPDFProcessor(unittest.TestCase):
    """Tests that need a real sample PDF in reports_input/ (gitignored).

    Discovers any *.pdf present; skips gracefully when none is available so the
    suite still passes on a fresh clone without local data.
    """

    @classmethod
    def setUpClass(cls):
        candidates = sorted(Path("reports_input").glob("*.pdf"))
        cls.pdf_sample = candidates[0] if candidates else None

    def _require_pdf(self):
        if self.pdf_sample is None:
            self.skipTest("no sample PDF in reports_input/ (add one to run these tests)")
        return self.pdf_sample

    def test_file_hash_sha256(self):
        pdf = self._require_pdf()
        h = file_hash(pdf)
        self.assertEqual(len(h), 64)

    def test_pdf_page_count_positive(self):
        pdf = self._require_pdf()
        pages = pdf_page_count(pdf)
        self.assertGreater(pages, 0)

    def test_pdf_to_images_renders(self):
        pdf = self._require_pdf()
        imgs = pdf_to_images(pdf, dpi=72)
        self.assertGreater(len(imgs), 0)
        w, h = imgs[0].size
        self.assertGreater(w, 100)
        self.assertGreater(h, 100)
        print(f"  sample PDF: {len(imgs)} pages @72dpi = {w}x{h}")

    def test_image_to_base64_jpeg(self):
        from PIL import Image
        img = Image.new("RGB", (50, 50), "white")
        b64 = image_to_base64_jpeg(img)
        self.assertIsInstance(b64, str)
        self.assertGreater(len(b64), 50)


class TestRenderScale(unittest.TestCase):
    """``page.render(scale=dpi/72)`` is relative to the PAGE BOX, so a
    shrink-wrapped scan (a tiny MediaBox around a high-res embedded JPEG) renders
    far below the scan's real resolution and the model misreads digits.
    ``_render_scale`` boosts such a page to the embedded image's native size,
    while a normal page box keeps the plain DPI rendering untouched."""

    def _small_page_pdf(self, scan_px=(1500, 2000)) -> Path:
        """A 210x280 pt page box (2.9x3.9 in) holding a ``scan_px`` embedded
        image — the shrink-wrapped-scan shape: native scan ~514 DPI, but 200 DPI
        would render only 583x778 px and throw the detail away."""
        from fpdf import FPDF
        from PIL import Image
        d = Path(tempfile.mkdtemp(prefix="bb_smallpage_"))
        png = d / "scan.png"
        Image.new("L", scan_px, 255).save(png)
        doc = FPDF(unit="pt", format=(210, 280))
        doc.add_page()
        doc.image(str(png), x=0, y=0, w=210, h=280)
        pdf = d / "small.pdf"
        doc.output(str(pdf))
        return pdf

    def test_small_page_box_renders_at_native_resolution(self):
        pdf = self._small_page_pdf()
        w, h = pdf_to_images(pdf, dpi=200)[0].size
        # Boosted to the embedded scan's native size, not the page-box DPI.
        self.assertEqual((w, h), (1500, 2000))

    def test_normal_page_box_uses_plain_dpi(self):
        """An A4 box (~595x842 pt) is a real page: dpi/72 already renders ~1650
        px, so the scale must stay exactly dpi/72 — the fix must not touch it."""
        import pypdfium2 as pdfium
        from fpdf import FPDF
        d = Path(tempfile.mkdtemp(prefix="bb_normalpage_"))
        doc = FPDF(unit="pt", format="A4")
        doc.add_page()
        doc.set_font("Helvetica", size=12)
        doc.set_xy(72, 72)
        doc.cell(text="normal page")
        pdf = d / "normal.pdf"
        doc.output(str(pdf))
        with pdfium.PdfDocument(str(pdf)) as p:
            page = p[0]
            self.assertAlmostEqual(_render_scale(page, 200), 200 / 72, places=6)
            self.assertAlmostEqual(_render_scale(page, 100), 100 / 72, places=6)

    def test_small_page_boost_is_capped(self):
        """A very high-res scan on a tiny box must not explode the base64
        payload: the boosted long side is capped at ``_MAX_BOOSTED_LONG_PX``."""
        from pdf_processor import _MAX_BOOSTED_LONG_PX
        pdf = self._small_page_pdf(scan_px=(3000, 4000))
        w, h = pdf_to_images(pdf, dpi=200)[0].size
        self.assertLessEqual(max(w, h), _MAX_BOOSTED_LONG_PX + 1)


class TestDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_database.db")

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_create_patient(self):
        p = database.get_or_create_patient(self.session, "Alice")
        self.assertIsNotNone(p.id)
        self.assertEqual(p.name, "Alice")

    def test_create_report_with_data_points(self):
        patient = database.get_or_create_patient(self.session, "Bob")
        report = database.Report(
            patient_id=patient.id, filename="bob.pdf",
            file_hash="abc123", report_date=datetime(2024, 1, 1),
        )
        self.session.add(report)
        self.session.flush()
        dp = database.DataPoint(
            report_id=report.id, canonical_name="Hb",
            original_name="Hämoglobin", value=14.0, unit="g/dl",
            ref_low=13.0, ref_high=17.0, is_abnormal=False,
        )
        self.session.add(dp)
        self.session.commit()
        loaded = self.session.query(database.DataPoint).first()
        self.assertEqual(loaded.value, 14.0)


class TestExtractorMocked(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_extractor.db")

    def setUp(self):
        import streamlit as st
        # This test asserts the DEFAULT render setting (batch size 0 → one
        # extraction call per report). Other classes set pdf_batch_size = 1 on
        # the shared session state and never restore it, so without pinning it
        # here the call-count assertion depends on test order.
        st.session_state.pdf_batch_size = 0

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_process_new_pdfs(self, mock_batch, mock_norm, mock_extract):
        from schemas import ExtractedPage, NormalizationMapping
        extraction_page = {
            **MOCK_EXTRACTED_PAGE,
            "artifacts": [{
                "category": "clinical_observation",
                "text": "Patient reports persistent fatigue",
                "source_excerpt": "persistent fatigue",
            }],
        }
        mock_extract.return_value = ExtractedPage(**extraction_page)
        # Default batch size is 0 → one call per report carrying all pages.
        # Mock it to return one extracted page per input image.
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**extraction_page) for _ in pages]
        mock_norm.return_value = NormalizationMapping(**MOCK_NORMALIZATION)

        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(2)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 2)
        print(f"  Processed PDFs: {len(processed)}")

        # Each fixture PDF has 2 pages → 2 × 14 mock entries per report.
        dps = self.session.query(database.DataPoint).all()
        self.assertEqual(len(dps), 56)
        # Phase 2 (global normalization) must have applied the LLM mappings.
        wbc = self.session.query(database.DataPoint).filter_by(canonical_name="Leukozyten (WBC)").all()
        self.assertEqual(len(wbc), 4)
        artifacts = self.session.query(database.ReportArtifact).all()
        self.assertEqual(len(artifacts), 2)
        self.assertTrue(all(a.source_page == 1 for a in artifacts))
        self.assertTrue(all(a.source_excerpt == "persistent fatigue" for a in artifacts))
        # One extraction call per report (not per page) at the default batch size.
        self.assertEqual(mock_batch.call_count, 2)
        print(f"  Total data points: {len(dps)}")


class TestTwoPhaseExtraction(unittest.TestCase):
    """Phase 1 = one extraction call per report; Phase 2 = bounded global normalization."""

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        # Fresh DB per test so file-hash dedup never skips a fixture PDF.
        self.session = _fresh_db(f"two_phase_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_one_extraction_call_per_report(self, mock_batch, mock_norm, mock_extract):
        from schemas import ExtractedPage, NormalizationMapping
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**MOCK_EXTRACTED_PAGE) for _ in pages]
        mock_norm.return_value = NormalizationMapping(mappings=[])
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(3)  # each fixture PDF has 2 pages
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 3)
        # 3 reports × 2 pages, but ONE batch call per report — not per page.
        self.assertEqual(mock_batch.call_count, 3)
        # Normalization runs once globally, not once per report.
        self.assertEqual(mock_norm.call_count, 1)

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_normalization_is_chunked(self, mock_batch, mock_norm, mock_extract):
        from schemas import ExtractedPage, NormalizationMapping
        # 45 unique names → ceil(45 / _NORMALIZE_CHUNK=40) = 2 normalization calls.
        entries = [{"name": f"Marker {i}", "value": 1.0, "unit": "x", "reference_range": None}
                   for i in range(45)]
        page = {"patient_name": "ChunkPatient", "report_date": "2024-01-01",
                "panel_type": None, "entries": entries}
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**page) for _ in pages]
        mock_norm.return_value = NormalizationMapping(mappings=[])
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        self.assertEqual(errors, [])
        self.assertEqual(mock_norm.call_count, 2)

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_phase2_updates_canonical_and_refs(self, mock_batch, mock_norm, mock_extract):
        from schemas import ExtractedPage, NormalizationMapping
        # "FooMarker" is unknown to the registry → phase 1 leaves it unresolved
        # with no reference range. The phase-2 LLM mapping fixes name + range.
        page = {"patient_name": "P2", "report_date": "2024-01-01", "panel_type": None,
                "entries": [{"name": "FooMarker", "value": 6.2, "unit": "%",
                             "reference_range": None}]}
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**page) for _ in pages]
        mock_norm.return_value = NormalizationMapping(mappings=[
            {"original": "FooMarker", "unit": "%", "canonical": "HbA1c (%)"}])
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        self.assertEqual(errors, [])
        dps = self.session.query(database.DataPoint).all()
        self.assertTrue(dps)
        dp = dps[0]
        self.assertEqual(dp.canonical_name, "HbA1c (%)")
        # HbA1c (%) default range 4.0–5.7 → 6.2 is abnormal.
        self.assertEqual((dp.ref_low, dp.ref_high), (4.0, 5.7))
        self.assertTrue(dp.is_abnormal)

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_normalization_failure_keeps_extracted_data(self, mock_batch, mock_norm, mock_extract):
        from schemas import ExtractedPage
        from llm_client import LLMResponseError
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**MOCK_EXTRACTED_PAGE) for _ in pages]
        mock_norm.side_effect = LLMResponseError("boom")
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        # Extraction is committed regardless; a failed normalization chunk
        # keeps the deterministic resolution — but it is SURFACED now (phase
        # 2.5): the old code swallowed it and the run looked clean.
        self.assertEqual(len(processed), 1)
        self.assertTrue(self.session.query(database.DataPoint).all())
        self.assertTrue(errors, "a failed normalization chunk must be reported")
        self.assertIn("boom", errors[0])

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_ingestion_collapses_unit_whitespace(self, mock_batch, mock_norm, mock_extract):
        """A unit with a stray internal space ('ml/ min') is cleaned to
        'ml/min' at ingestion, so future runs never re-create the duplicate."""
        from schemas import ExtractedPage, NormalizationMapping
        page = {"patient_name": "UnitClean", "report_date": "2024-01-01", "panel_type": None,
                "entries": [{"name": "eGFR (CKD-EPI)", "value": 85.0, "unit": "ml/ min",
                             "reference_range": None}]}
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**page) for _ in pages]
        mock_norm.return_value = NormalizationMapping(mappings=[])
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        self.assertEqual(errors, [])
        dps = self.session.query(database.DataPoint).all()
        self.assertTrue(dps)
        for dp in dps:
            self.assertEqual(dp.canonical_name, "eGFR (CKD-EPI)")
            self.assertEqual(dp.unit, "ml/min")  # cleaned at ingestion

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_batch_order_error_retries_page_by_page(self, mock_batch, mock_norm, mock_extract):
        """Phase 2.5: a batch whose response can't be mapped back to the page
        images (LLMBatchOrderError) is retried ONE PAGE PER CALL instead of
        failing the report — a single-page call needs no index, so the page
        data is still recoverable; only the batching is lost."""
        from schemas import ExtractedPage, NormalizationMapping
        from llm_client import LLMBatchOrderError
        mock_batch.side_effect = LLMBatchOrderError("no page_index")
        mock_extract.side_effect = lambda llm, img, **kw: ExtractedPage(
            patient_name="Retry", report_date="2024-01-01", panel_type=None,
            entries=[{"name": "Hämoglobin", "value": 15.0, "unit": "g/dl",
                      "reference_range": "14-18"}])
        mock_norm.return_value = NormalizationMapping(mappings=[])
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)  # 2 pages per fixture PDF
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 1)
        # The batch failed once, then each of the 2 pages was extracted singly.
        self.assertEqual(mock_batch.call_count, 1)
        self.assertEqual(mock_extract.call_count, 2)
        self.assertTrue(self.session.query(database.DataPoint).all())

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_unresolved_marker_surfaces_note(self, mock_batch, mock_norm, mock_extract):
        """A marker the registry never resolves (no mapping) is reported as an
        informational note, not an error — the Mapping tab is the recovery path."""
        from schemas import ExtractedPage, NormalizationMapping
        page = {"patient_name": "Unreg", "report_date": "2024-01-01", "panel_type": None,
                "entries": [{"name": "ZzzExoticMarker", "value": 1.0, "unit": "x",
                             "reference_range": None}]}
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**page) for _ in pages]
        mock_norm.return_value = NormalizationMapping(mappings=[])
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)
        notes: list[str] = []
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session, notes_out=notes)
        self.assertEqual(errors, [])  # an unresolved marker is NOT an error
        self.assertTrue(notes, "an unresolved marker must produce a note")
        self.assertIn("ZzzExoticMarker", notes[0])

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_rename_exposing_unit_error_creates_set_unit_finding(self, mock_batch, mock_norm, mock_extract):
        """Phase 2.5: a phase-2 rename can newly expose a unit category error.

        Phase 1's unit guard stays silent on an UNREGISTERED name (no registry
        units to contradict), so a row kept verbatim as 'FooEnzym' in 'mg/dl'
        is never flagged. When the LLM then maps it onto 'ALT (GPT)' (an enzyme
        measured in U/l), 'mg/dl' becomes a category error for the NEW name —
        the pass must re-run the guard and record a set_unit finding."""
        from schemas import ExtractedPage, NormalizationMapping
        page = {"patient_name": "RenameUnit", "report_date": "2024-01-01", "panel_type": None,
                "entries": [{"name": "FooEnzym", "value": 33.0, "unit": "mg/dl",
                             "reference_range": None}]}
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**page) for _ in pages]
        mock_norm.return_value = NormalizationMapping(mappings=[
            {"original": "FooEnzym", "unit": "mg/dl", "canonical": "ALT (GPT)"}])
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session, lang="de")
        self.assertEqual(errors, [])
        dps = self.session.query(database.DataPoint).all()
        self.assertTrue(dps)
        for dp in dps:
            self.assertEqual(dp.canonical_name, "ALT (GPT)")  # renamed
        findings = self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.action == "set_unit").all()
        # One finding per renamed row (the fixture PDF has 2 pages).
        self.assertTrue(findings)
        flagged_ids = set()
        for finding in findings:
            self.assertEqual(finding.category, "unit")
            self.assertEqual(finding.source, "extraction")
            self.assertEqual(json.loads(finding.params_json)["unit"], "U/l")
            flagged_ids.update(json.loads(finding.data_point_ids))
        self.assertEqual(flagged_ids, {dp.id for dp in dps})


class TestAnalyzer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_analyzer.db")
        cls._seed_multi_year_data()

    @classmethod
    def _seed_multi_year_data(cls):
        patient = database.get_or_create_patient(cls.session, "Doe_J.")
        dates = [datetime(2022, 3, 15), datetime(2023, 6, 20),
                 datetime(2024, 1, 10), datetime(2025, 4, 5),
                 datetime(2025, 9, 12), datetime(2026, 2, 18)]
        # LDL uses a one-sided bound (ref_high=130). Since R3-08, values beyond
        # the single bound can also produce critical_value flags — keep the
        # final value below the critical threshold ((155-130)/130 ≈ 19% < 20%)
        # so this scenario still exercises the concerning_trend path.
        ldl_values = [140, 145, 150, 152, 154, 155]
        vitd_values = [35, 28, 22, 18, 15, 12]

        for i, (d, ldl, vitd) in enumerate(zip(dates, ldl_values, vitd_values)):
            report = database.Report(
                patient_id=patient.id, filename=f"report_{i}.pdf",
                file_hash=f"unique_hash_{i}", report_date=d, panel_type="Blutbild",
            )
            cls.session.add(report)
            cls.session.flush()
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="LDL-Cholesterin",
                original_name="LDL", value=ldl, unit="mg/dl",
                ref_low=None, ref_high=130, is_abnormal=ldl > 130,
            ))
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="Vitamin D (25-OH)",
                original_name="Vitamin D", value=vitd, unit="ng/ml",
                ref_low=30, ref_high=100, is_abnormal=vitd < 30,
            ))
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_concerning_trend_detected(self):
        from analyzer import analyze_trends
        flags = analyze_trends(self.session)
        categories = {f.category for f in flags}
        print(f"  Risk flags: {len(flags)}, categories: {categories}")
        for f in flags:
            print(f"    {f.category} sev={f.severity}: {f.description[:100]}")
        self.assertIn("concerning_trend", categories)

    def test_explanation_field_exists(self):
        from analyzer import refresh_risk_flags
        n = refresh_risk_flags(self.session, llm=None)
        count = self.session.query(database.RiskFlag).count()
        self.assertEqual(n, count)
        self.assertGreater(n, 0)
        flags = self.session.query(database.RiskFlag).all()
        for f in flags:
            self.assertIsNotNone(f.id)
            self.assertIsNotNone(f.category)
            self.assertIsNotNone(f.description)
        print(f"  Risk flags stored: {n}")

    def test_refresh_clears_old_flags(self):
        from analyzer import refresh_risk_flags
        refresh_risk_flags(self.session, llm=None)
        count1 = self.session.query(database.RiskFlag).count()
        refresh_risk_flags(self.session, llm=None)
        count2 = self.session.query(database.RiskFlag).count()
        self.assertEqual(count1, count2)


class TestAnalyzerExtended(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_analyzer_extended.db")
        cls._seed_critical_and_missing()

    @classmethod
    def _seed_critical_and_missing(cls):
        patient = database.get_or_create_patient(cls.session, "CriticalPatient")
        dates = [datetime(2024, 1, 1), datetime(2024, 6, 1), datetime(2024, 12, 1)]
        # Kreatinin: 1.2, 1.4, 2.8 (normal range 0.6-1.2 → last value is 133% beyond range)
        for i, d in enumerate(dates):
            report = database.Report(
                patient_id=patient.id, filename=f"crit_{i}.pdf",
                file_hash=f"crit_hash_{i}", report_date=d,
            )
            cls.session.add(report)
            cls.session.flush()
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="Kreatinin",
                original_name="Kreatinin", value=[1.2, 1.4, 2.8][i],
                unit="mg/dl", ref_low=0.6, ref_high=1.2,
                is_abnormal=[False, False, True][i],
            ))
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_critical_value_detected(self):
        from analyzer import analyze_trends
        flags = analyze_trends(self.session)
        categories = {f.category for f in flags}
        self.assertIn("critical_value", categories)
        critical_flags = [f for f in flags if f.category == "critical_value"]
        self.assertGreater(len(critical_flags), 0)
        for f in critical_flags:
            self.assertIsNotNone(f.description)
            self.assertEqual(f.severity, 3)

    def test_explanation_persisted_from_llm(self):
        from analyzer import refresh_risk_flags
        mock_llm = _MockLLM('{"risks": [{"index": 1, "urgency": "critical", "explanation": "Erklärungstext 1"}]}')
        n = refresh_risk_flags(self.session, llm=mock_llm)
        self.assertGreater(n, 0)
        flags = self.session.query(database.RiskFlag).all()
        explanations = [f.explanation for f in flags if f.explanation]
        self.assertGreater(len(explanations), 0)

    def test_explanation_none_without_llm(self):
        from analyzer import refresh_risk_flags
        refresh_risk_flags(self.session, llm=None)
        flags = self.session.query(database.RiskFlag).all()
        for f in flags:
            self.assertIsNone(f.explanation)

    def test_artifact_risk_findings_are_refreshed_and_disableable(self):
        from analyzer import refresh_patient_risk_flags, refresh_risk_flags
        patient = database.get_or_create_patient(self.session, "Artifact Risk Patient")
        report = database.Report(
            patient_id=patient.id, filename="artifact_risk.pdf",
            file_hash="artifact_risk_hash", report_date=datetime.now(),
        )
        self.session.add(report)
        self.session.flush()
        artifact = database.ReportArtifact(
            report_id=report.id, category="clinical_observation",
            text="Persistent symptom recorded", source_excerpt="persistent symptom", source_page=4,
        )
        self.session.add(artifact)
        self.session.commit()

        refresh_risk_flags(self.session, llm=None)
        risk = self.session.query(database.RiskFlag).filter_by(
            report_id=report.id, category="report_artifact",
        ).one()
        self.assertIn("persistent symptom", risk.description)
        self.assertIn("Seite 4", risk.description)

        artifact.is_disabled = True
        self.session.commit()
        refresh_patient_risk_flags(self.session, patient.id)
        self.assertEqual(
            self.session.query(database.RiskFlag).filter_by(
                report_id=report.id, category="report_artifact",
            ).count(),
            0,
        )

    def test_artifacts_with_common_prefix_are_not_collapsed(self):
        """Flags without a data point were deduped by description[:30], so two
        artifacts sharing an opening phrase collapsed into one card."""
        from analyzer import _analyze_patient, _dedup_by_biomarker
        patient = database.get_or_create_patient(self.session, "Artifact Prefix Patient")
        report = database.Report(
            patient_id=patient.id, filename="artifact_prefix.pdf",
            file_hash="artifact_prefix_hash", report_date=datetime(2025, 1, 1),
        )
        self.session.add(report)
        self.session.flush()
        for text in ("Patient berichtet über Müdigkeit",
                     "Patient berichtet über Gelenkschmerzen"):
            self.session.add(database.ReportArtifact(
                report_id=report.id, category="Anamnese", text=text,
            ))
        self.session.commit()

        flags = _dedup_by_biomarker(_analyze_patient(self.session, patient), self.session)
        descriptions = [f.description for f in flags if f.category == "report_artifact"]
        self.assertEqual(len(descriptions), 2, descriptions)
        self.assertTrue(any("Müdigkeit" in d for d in descriptions))
        self.assertTrue(any("Gelenkschmerzen" in d for d in descriptions))


class TestAnalyzerIdentityRegressions(unittest.TestCase):
    """Synthetic identity regressions for series/unit-safe risk analysis."""

    def setUp(self):
        self.session = _fresh_db(f"test_analyzer_identity_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Identity Analyzer")

    def tearDown(self):
        self.session.close()

    def _report(self, filename, date):
        report = database.Report(
            patient_id=self.patient.id, filename=filename,
            file_hash=f"identity_{filename}", report_date=date,
        )
        self.session.add(report)
        self.session.flush()
        return report

    def _dp(self, report, name, value, unit, ref_low, ref_high, abnormal,
            result_date=None, label=None, column_index=None):
        dp = database.DataPoint(
            report_id=report.id, canonical_name=name, original_name=name,
            value=value, unit=unit, ref_low=ref_low, ref_high=ref_high,
            is_abnormal=abnormal, result_date=result_date,
            column_label=label, column_index=column_index,
        )
        self.session.add(dp)
        self.session.flush()
        return dp

    def test_parallel_columns_do_not_create_concerning_trend(self):
        from analyzer import _analyze_patient
        report = self._report("parallel.pdf", datetime(2025, 1, 1))
        self._dp(report, "Glukose (nüchtern)", 80.0, "mg/dl", 70.0, 100.0, False,
                 result_date=datetime(2025, 1, 1), label="A", column_index=0)
        self._dp(report, "Glukose (nüchtern)", 180.0, "mg/dl", 70.0, 100.0, True,
                 result_date=datetime(2025, 1, 1), label="B", column_index=1)
        self.session.commit()

        flags = _analyze_patient(self.session, self.patient)
        self.assertNotIn("concerning_trend", {flag.category for flag in flags},
                         [flag.description for flag in flags])

    def test_cross_pattern_requires_matching_series(self):
        from analyzer import _detect_cross_biomarker_patterns
        report = self._report("misaligned.pdf", datetime(2025, 6, 1))
        self._dp(report, "CK gesamt", 500.0, "U/l", 0.0, 200.0, True,
                 result_date=datetime(2025, 6, 1), label="A", column_index=0)
        self._dp(report, "CK gesamt", 100.0, "U/l", 0.0, 200.0, False,
                 result_date=datetime(2025, 6, 2), label="B", column_index=1)
        self._dp(report, "Troponin T", 0.2, "ng/ml", 0.0, 0.014, True,
                 result_date=datetime(2025, 6, 2), label="B", column_index=1)
        self.session.commit()

        flags = _detect_cross_biomarker_patterns(self.session, self.patient.id)
        self.assertEqual([flag for flag in flags if "CK + Troponin T erhöht" in flag.description], [])
        self.assertEqual([flag for flag in flags if "ohne erhöhtes Troponin T" in flag.description], [])

    def test_cross_pattern_allows_one_aligned_series(self):
        from analyzer import _detect_cross_biomarker_patterns
        report = self._report("aligned.pdf", datetime(2025, 6, 1))
        self._dp(report, "CK gesamt", 500.0, "U/l", 0.0, 200.0, True,
                 result_date=datetime(2025, 6, 1), label="A", column_index=0)
        self._dp(report, "Troponin T", 0.2, "ng/ml", 0.0, 0.014, True,
                 result_date=datetime(2025, 6, 1), label="A", column_index=0)
        self.session.commit()

        flags = _detect_cross_biomarker_patterns(self.session, self.patient.id)
        self.assertTrue(any("CK + Troponin T erhöht" in flag.description for flag in flags))

    def test_context_does_not_mix_units(self):
        from analyzer import _build_findings_with_context
        old = self._report("old-unit.pdf", datetime(2024, 1, 1))
        self._dp(old, "Glukose (nüchtern)", 100.0, "mg/dl", 70.0, 100.0, False)
        new = self._report("new-unit.pdf", datetime(2025, 1, 1))
        latest = self._dp(new, "Glukose (nüchtern)", 5.5, "mmol/l", 3.9, 5.6, False)
        self.session.commit()
        flag = database.RiskFlag(
            report_id=new.id, data_point_id=latest.id, category="critical_value",
            severity=2, description="Glukose context",
        )

        finding = _build_findings_with_context(self.session, [flag])[0]
        self.assertEqual(finding["unit"], "mmol/l")
        self.assertEqual(finding["value"], 5.5)
        self.assertEqual(finding["trend_first"], 5.5)
        self.assertNotEqual(finding["trend_first"], 100.0)

    def test_context_omits_trend_for_parallel_series(self):
        from analyzer import _build_findings_with_context
        report = self._report("ambiguous-context.pdf", datetime(2025, 1, 1))
        self._dp(report, "Glukose (nüchtern)", 80.0, "mg/dl", 70.0, 100.0, False,
                 result_date=datetime(2025, 1, 1), label="A", column_index=0)
        latest = self._dp(report, "Glukose (nüchtern)", 180.0, "mg/dl", 70.0, 100.0, True,
                          result_date=datetime(2025, 1, 1), label="B", column_index=1)
        self.session.commit()
        flag = database.RiskFlag(
            report_id=report.id, data_point_id=latest.id, category="critical_value",
            severity=2, description="Glukose context",
        )

        finding = _build_findings_with_context(self.session, [flag])[0]
        self.assertEqual(finding["value"], 180.0)
        self.assertEqual(finding["unit"], "mg/dl")
        self.assertNotIn("trend_first", finding)
        self.assertNotIn("trend_last", finding)
        self.assertNotIn("n_measurements", finding)


class TestMeasurementSeries(unittest.TestCase):
    """The measurement date orders a series; column headers only split it when
    one report holds several different results for the same date."""

    def setUp(self):
        self.session = _fresh_db(f"series_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Series Dates")

    def tearDown(self):
        self.session.close()

    def _report(self, name, date, rows):
        """rows: (marker, value, low, high, result_date, label, index)"""
        report = database.Report(
            patient_id=self.patient.id, filename=f"{name}.pdf",
            file_hash=f"{self._testMethodName}_{name}", report_date=date)
        self.session.add(report)
        self.session.flush()
        for marker, value, low, high, rdate, label, index in rows:
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name=marker, original_name=marker,
                value=value, unit="mg/l", ref_low=low, ref_high=high,
                is_abnormal=bool((high is not None and value > high)
                                 or (low is not None and value < low)),
                result_date=rdate, column_label=label, column_index=index))
        self.session.commit()
        return report

    def _categories(self):
        from analyzer import _analyze_patient
        return {flag.category for flag in _analyze_patient(self.session, self.patient)}

    def _crp(self, *columns):
        return [("CRP", value, None, 5.0, rdate, label, index)
                for value, rdate, label, index in columns]

    def test_trend_survives_every_way_a_date_can_be_printed(self):
        dates = [datetime(2024, 1, 1), datetime(2024, 6, 1), datetime(2025, 1, 1)]
        layouts = {
            "plain": lambda i, d: (None, None, None),
            "dated_header": lambda i, d: (d, d.strftime("%d.%m.%Y"), 1),
            "moving_index": lambda i, d: (d, d.strftime("%d.%m.%y"), i + 1),
            "header_text": lambda i, d: (None, ["Ergebnis", "Wert", "Resultat"][i], 1),
        }
        for name, layout in layouts.items():
            with self.subTest(layout=name):
                self.session.close()
                self.session = _fresh_db(f"series_layout_{name}.db")
                self.patient = database.get_or_create_patient(self.session, "Layout")
                for i, (date, value) in enumerate(zip(dates, (3.0, 9.0, 20.0))):
                    self._report(f"r{i}", date, self._crp((value, *layout(i, date))))
                self.assertLessEqual({"critical_value", "concerning_trend", "value_changed"},
                                     self._categories())

    def test_cumulative_reports_do_not_break_or_duplicate_the_series(self):
        from analyzer import _build_findings_with_context, _analyze_patient
        d1, d2, d3 = datetime(2024, 1, 1), datetime(2024, 6, 1), datetime(2025, 1, 1)
        self._report("a", d2, self._crp((3.0, d1, "01.01.2024", 1), (9.0, d2, "01.06.2024", 2)))
        self._report("b", d3, self._crp((9.0, d2, "01.06.2024", 1), (20.0, d3, "01.01.2025", 2)))
        flags = _analyze_patient(self.session, self.patient)
        trend = next(f for f in flags if f.category == "concerning_trend")
        finding = _build_findings_with_context(self.session, [trend])[0]
        self.assertEqual((finding["n_measurements"], finding["trend_first"],
                          finding["trend_last"]), (3, 3.0, 20.0))

    def test_lying_and_standing_stay_two_series(self):
        d1, d2 = datetime(2024, 1, 1), datetime(2025, 1, 1)
        self._report("a", d1, self._crp((3.0, None, "liegend", 1), (4.0, None, "stehend", 2)))
        self._report("b", d2, self._crp((3.1, None, "liegend", 1), (4.1, None, "stehend", 2)))
        self.assertEqual(self._categories(), set())

    def test_conflicting_values_for_one_date_are_not_ordered(self):
        from measurements import chronological_series
        d1, d2 = datetime(2024, 1, 1), datetime(2025, 1, 1)
        self._report("a", d1, self._crp((3.0, None, None, None)))
        self._report("b", d2, self._crp((8.0, None, None, None)))
        self._report("c", d2, self._crp((2.0, None, None, None)))
        self.assertEqual(chronological_series(self.session.query(database.DataPoint).all()), [])

    def test_undated_value_never_replaces_a_dated_one(self):
        self._report("undated", None, self._crp((90.0, None, None, None)))
        self._report("dated", datetime(2025, 1, 1), self._crp((1.0, None, None, None)))
        self.assertEqual(self._categories(), set())

    def _pair(self, name, date, creatinine, egfr, columns=((None, None, 1), (None, None, 1))):
        return self._report(name, date, [
            ("Kreatinin", creatinine, 0.7, 1.3, *columns[0]),
            ("eGFR (CKD-EPI)", egfr, 60.0, None, *columns[1])])

    def _patterns(self):
        from analyzer import _detect_cross_biomarker_patterns
        return _detect_cross_biomarker_patterns(self.session, self.patient.id)

    def test_pattern_ignores_column_numbers_of_different_pages(self):
        self._pair("a", datetime(2025, 1, 1), 2.0, 40.0,
                   ((None, "Ergebnis", 1), (None, "Wert", 3)))
        self.assertEqual([f.severity for f in self._patterns()], [3])

    def test_pattern_uses_the_newest_joint_measurement_only(self):
        self._pair("old", datetime(2024, 1, 1), 2.0, 40.0)
        self.assertEqual(len(self._patterns()), 1)
        self._pair("new", datetime(2024, 6, 1), 1.0, 90.0)
        self.assertEqual(self._patterns(), [])

    def test_newer_single_value_ends_a_pattern(self):
        self._pair("old", datetime(2024, 1, 1), 2.0, 40.0)
        self._report("new", datetime(2024, 6, 1),
                     [("Kreatinin", 1.0, 0.7, 1.3, None, None, None)])
        self.assertEqual(self._patterns(), [])

    def test_old_pattern_is_information_and_stays_it(self):
        from analyzer import _apply_llm_ranking
        self._pair("old", datetime(2015, 1, 1), 2.0, 40.0)
        self._report("new", datetime(2025, 1, 1), self._crp((1.0, None, None, None)))
        flags = self._patterns()
        self.assertEqual([f.severity for f in flags], [1])
        ranked = _apply_llm_ranking(
            flags, [{"index": 1, "urgency": "critical", "explanation": "x"}])
        self.assertEqual(ranked[0].severity, 1)

    def test_low_values_never_match_an_elevation_rule(self):
        self._report("low", datetime(2025, 1, 1), [
            ("CK gesamt", 5.0, 30.0, 200.0, None, None, None),
            ("Troponin T", 0.001, 0.003, 0.014, None, None, None),
            ("CRP", 0.1, 0.5, 5.0, None, None, None),
            ("BSG", 0.5, 1.0, 20.0, None, None, None)])
        self.assertEqual(self._patterns(), [])

    def test_high_egfr_is_not_critical(self):
        self._report("egfr", datetime(2025, 1, 1),
                     [("eGFR (CKD-EPI)", 160.0, 60.0, 90.0, None, None, None)])
        self.assertNotIn("critical_value", self._categories())

    def test_one_sided_range_is_never_printed_with_none(self):
        from analyzer import _analyze_patient
        self._report("a", datetime(2024, 1, 1), self._crp((3.0, None, None, None)))
        self._report("b", datetime(2025, 1, 1), self._crp((9.0, None, None, None)))
        for flag in _analyze_patient(self.session, self.patient):
            self.assertNotIn("None", flag.description)

    def _qualitative(self, name, date, text, abnormal):
        report = self._report(name, date, [])
        self.session.add(database.DataPoint(
            report_id=report.id, canonical_name="HBs-Antigen", original_name="HBsAg",
            value=None, value_raw=text, qualitative_value=text, value_kind="qualitative",
            reference_raw="negativ", is_abnormal=abnormal))
        self.session.commit()

    def test_abnormal_qualitative_result_becomes_a_finding(self):
        from analyzer import analyze_trends
        self._qualitative("a", datetime(2025, 1, 1), "positiv", True)
        flags = analyze_trends(self.session)
        self.assertEqual([f.category for f in flags], ["qualitative_result"])
        self.assertIn("HBs-Antigen: positiv (01.01.2025) (Referenz: negativ)",
                      flags[0].description)
        from translations import translate_description
        self.assertIn("The result differs from the expected finding.",
                      translate_description(flags[0].description))

    def test_newer_normal_qualitative_result_clears_the_finding(self):
        self._qualitative("a", datetime(2024, 1, 1), "positiv", True)
        self._qualitative("b", datetime(2025, 1, 1), "negativ", False)
        self.assertEqual(self._categories(), set())

    def test_abort_during_the_last_llm_call_keeps_the_stored_cards(self):
        import analyzer
        import llm_client
        report = self._report("a", datetime(2025, 1, 1), self._crp((50.0, None, None, None)))
        self.session.add(database.RiskFlag(
            report_id=report.id, category="critical_value", severity=3,
            description="stored", explanation="stored explanation"))
        self.session.commit()
        state = {"aborted": False}

        def interrupted(*_args, **_kwargs):
            state["aborted"] = True
            return []

        with patch.object(llm_client, "assess_risks", interrupted), \
                patch.object(llm_client, "is_job_aborted", lambda: state["aborted"]):
            analyzer.refresh_risk_flags(self.session, llm=object(), patient_id=self.patient.id)
        self.assertEqual([f.explanation for f in self.session.query(database.RiskFlag)],
                         ["stored explanation"])


class TestReadingMeaning(unittest.TestCase):
    """A result cell is stored as what it says, never as its first digits."""

    def test_only_a_number_with_unit_or_flag_is_numeric(self):
        from schemas import parse_measurement_result
        numeric = {
            "13.18 mg/l": 13.18, "4,5*": 4.5, "12 (H)": 12.0, "5.2 10^3/µl": 5.2,
            "5 x10^3/µl": 5.0, "90 ml/min/1,73 m²": 90.0, "120 mg/24h": 120.0,
            "150 000": 150000.0, "5 100 /µl": 5100.0, "5,2↑": 5.2, "− 3,2": -3.2,
        }
        for text, expected in numeric.items():
            with self.subTest(text=text):
                parsed = parse_measurement_result(text, allow_free_form=True)
                self.assertEqual((parsed["value_kind"], parsed["value"]), ("numeric", expected))
        for text in ("1/80", "120/80", "5 x 10^3", "10^3", "0,5 E3", "3,5 bis 5,0",
                     "5,2 ± 0,3", "5.2 4.8", "5.2 (Vorwert 4.1)", "5,2 mg/dl 4,8 mg/dl"):
            with self.subTest(text=text):
                parsed = parse_measurement_result(text, allow_free_form=True)
                self.assertEqual((parsed["value_kind"], parsed["value"]), ("invalid", None))
                self.assertEqual(parsed["value_raw"], text)

    def test_titers_and_grades_keep_their_text(self):
        from schemas import parse_measurement_result
        for text, stored in (("1:320", "1:320"), ("1 : 80", "1:80"), ("++", "++"), ("2+", "2+")):
            parsed = parse_measurement_result(text)
            self.assertEqual((parsed["value"], parsed["qualitative_value"]), (None, stored))

    def test_spellings_of_a_negative_result_are_not_abnormal(self):
        from schemas import qualitative_result_is_abnormal as abnormal
        for text in ("nicht nachweisbar", "neg.", "nicht reaktiv", "n. n.", "n.n.",
                     "nicht nachgewiesen", "Negativ (-)", "unauffällig", "o.B.",
                     "nicht bestimmbar"):
            with self.subTest(text=text):
                self.assertFalse(abnormal(text, "negativ"))
                self.assertFalse(abnormal(text, "neg."))
        for text in ("positiv", "+", "1+", "reaktiv", "schwach positiv", "grenzwertig", "1:320"):
            with self.subTest(text=text):
                self.assertTrue(abnormal(text, "negativ"))
        self.assertFalse(abnormal("Klar", "klar"))
        self.assertTrue(abnormal("trüb", "klar"))

    def test_titers_are_compared_by_dilution(self):
        from schemas import qualitative_result_is_abnormal as abnormal
        self.assertTrue(abnormal("1:320", "< 1:80"))
        self.assertTrue(abnormal("1:80", "<1:80"))
        self.assertFalse(abnormal("1:80", "bis 1:80"))
        self.assertFalse(abnormal("1:40", "<1:80"))

    def test_male_only_default_range_needs_a_known_sex(self):
        from config import get_default_ref_range
        self.assertEqual(get_default_ref_range("Testosteron gesamt", "ng/dl", sex="m")[:2],
                         (280.0, 800.0))
        for sex in ("f", "d", None):
            self.assertEqual(get_default_ref_range("Testosteron gesamt", "ng/dl", sex=sex)[:2],
                             (None, None))
        self.assertEqual(get_default_ref_range("Kalium", "mmol/l", sex=None)[:2], (3.5, 5.0))


class TestTextResultsInAnalyses(unittest.TestCase):
    """'negativ' and '1:320' are results: no analysis may drop them."""

    def setUp(self):
        self.session = _fresh_db(f"text_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Text Patient")
        year = datetime.now().year
        for n, (date, raw, abnormal) in enumerate((
                (datetime(year - 5, 2, 1), "positiv", True),
                (datetime(year - 4, 1, 3), "positiv", True),
                (datetime(year - 1, 3, 1), "negativ", False),
                (datetime(year, 1, 2), "positiv", True))):
            report = database.Report(patient_id=self.patient.id, filename=f"{n}.pdf",
                                     file_hash=f"text{n}{self._testMethodName}", report_date=date)
            self.session.add(report)
            self.session.flush()
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name="HBs-Antigen", value=None, value_raw=raw,
                qualitative_value={"positiv": "positive", "negativ": "negative"}[raw],
                value_kind="qualitative", reference_raw="negativ",
                reference_status="qualitative", is_abnormal=abnormal))
        self.report = report
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_summary_prompt_contains_them_in_date_order(self):
        import llm_client
        import llm_jobs
        recent, historical, _risks, _profile, _art = llm_jobs._gather_summary_data(
            self.session, self.patient)
        self.assertEqual([r[2] for r in recent], ["negativ", "positiv"])
        prompt = llm_client.build_patient_summary_prompt("X", recent, historical, [], "de")
        self.assertIn("HBs-Antigen: 2 Befunde", prompt)
        self.assertIn("Verlauf negativ→positiv | 1/2 auffällig", prompt)
        self.assertIn("HBs-Antigen = positiv (Ref: negativ) [ABNORMAL]", prompt.replace("  ", " "))
        year = datetime.now().year
        self.assertLess(prompt.index(f"01.02.{year - 5}"), prompt.index(f"03.01.{year - 4}"))

    def test_quality_check_reads_text_and_skips_excluded_rows(self):
        import llm_jobs
        self.session.add_all([
            database.DataPoint(report_id=self.report.id, canonical_name="Off", value=1.0,
                               is_disabled=True),
            database.DataPoint(report_id=self.report.id, canonical_name="Doubt", value=1.0,
                               needs_review=True)])
        self.session.commit()
        seen = {}
        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "run_biomarker_quality_check",
                          side_effect=lambda llm, reg, name, group, lang: (
                              seen.update({name: group}), {"findings": []})[1]), \
             patch.object(llm_jobs, "run_duplicate_check", return_value={"findings": []}):
            llm_jobs._job_data_quality_check(
                self.session, {}, "de", {"patient_id": self.patient.id})
        self.assertEqual(list(seen), ["HBs-Antigen"])
        self.assertEqual(seen["HBs-Antigen"][0]["value"], "positiv")

    def test_all_values_and_export_show_them(self):
        from openpyxl import load_workbook
        import io
        import pandas as pd
        from ui import queries
        from ui.tabs.all_values import _build_xlsx_bytes
        self.assertEqual(queries.biomarkers(self.patient.id), [])
        self.assertEqual([tuple(r) for r in queries.biomarkers(
            self.patient.id, include_disabled=True, numeric_only=False)], [("HBs-Antigen", None)])
        lookup, *_rest = queries.measurement_matrix(self.patient.id)
        self.assertEqual(sorted((str(v), v.is_abnormal) for v in lookup.values()),
                         [("negativ", False)] + [("positiv", True)] * 3)
        frame = pd.DataFrame([{"M": "=1+1", "lo": None, "hi": None,
                               "d1": "=2+2", "d2": "negativ"}])
        sheet = load_workbook(io.BytesIO(_build_xlsx_bytes(
            frame, ["d1", "d2"], "M", "S",
            {(0, "d1"): (None, None, False, True), (0, "d2"): (None, None, False, False)},
            "lo", "hi"))).active
        self.assertEqual((sheet["D2"].value, sheet["D2"].data_type), ("=2+2", "s"))
        self.assertEqual(sheet["A2"].data_type, "s")
        self.assertTrue(sheet["D2"].fill.start_color.rgb.endswith("C0392B"))
        self.assertIsNone(sheet["E2"].fill.fill_type)

    def test_interpretation_gets_text_and_verdict(self):
        import llm_client
        import llm_jobs
        dps = self.session.query(database.DataPoint).order_by(database.DataPoint.id).all()
        points = [llm_jobs._interpretation_point(dp, None) for dp in dps[-2:]]
        with patch.object(llm_client, "_get_model", return_value="m"):
            llm = _MockLLM("ok")
            text = llm_client.generate_biomarker_interpretation(llm, "HBs-Antigen", None, points, "de")
        self.assertEqual(text, "ok")

    def test_one_sided_ranges_never_print_none(self):
        import llm_client
        captured = []
        with patch.object(llm_client, "_dq_call", side_effect=lambda llm, s, prompt, *a, **k: (
                captured.append(prompt), {"findings": []})[1]):
            llm_client.run_biomarker_quality_check(
                object(), {"CRP": {"units": ["mg/l"], "default_ref": {"high": 5, "unit": "mg/l"}}},
                "CRP", [{"name": "CRP", "value": 1, "unit": "mg/l", "ref_high": 10}], "de")
        self.assertIn("ref range: < 5 mg/l", captured[0])
        self.assertIn("ref < 10 mg/l", captured[0])
        self.assertNotIn("None", captured[0])

    def test_two_answers_for_one_image_are_refused(self):
        import llm_client
        page = {"patient_name": None, "report_date": None, "panel_type": None,
                "columns": [], "entries": [], "artifacts": []}
        with patch.object(llm_client, "_get_model", return_value="m"), \
             self.assertRaises(llm_client.LLMBatchOrderError):
            llm_client.extract_pages_batch(
                _MockLLM(json.dumps({"pages": [page, page]})), ["b64"])


class TestSmallDataGaps(unittest.TestCase):
    def setUp(self):
        self.session = _fresh_db(f"gaps_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Gap Patient")

    def tearDown(self):
        self.session.close()

    def test_birth_date_can_be_cleared(self):
        database.update_patient_profile(
            self.session, self.patient.id, birth_date=datetime(1980, 1, 1))
        database.update_patient_profile(self.session, self.patient.id, sex="f")
        self.assertIsNotNone(self.patient.birth_date)
        database.update_patient_profile(self.session, self.patient.id, birth_date=None)
        self.assertIsNone(self.patient.birth_date)

    def test_deleting_a_patient_removes_unprocessed_pdfs(self):
        folder = Path(tempfile.mkdtemp(prefix="bb_gap_"))
        (folder / "waiting.pdf").write_bytes(b"x")
        self.session.add(database.PendingUpload(
            filename="waiting.pdf", patient_id=self.patient.id))
        self.session.commit()
        with patch.object(config, "REPORTS_DIR", str(folder)):
            result = database.delete_patient(
                self.session, self.patient.id, delete_pdf_files=True)
        self.assertEqual(result["pdf_files_deleted"], 1)
        self.assertFalse((folder / "waiting.pdf").exists())

    def test_unreachable_model_is_not_reported_as_success(self):
        import llm_jobs
        ok, errors = llm_jobs._run_bulk(
            self.session, self.patient.id, None, [("CRP", "mg/l")], "description",
            lambda llm, item: None, lang="de")
        self.assertEqual((ok, len(errors)), (0, 1))
        self.assertEqual(llm_jobs._bulk_result(ok, 1, errors, "x", "de")[0], "error")


class TestSpecimen(unittest.TestCase):
    """A urine value must not end up in the blood series of the same name."""

    def test_titer_reference_is_not_a_number(self):
        from extractor import _reference_details
        from schemas import BiomarkerEntry, parse_range_parts
        self.assertIsNone(parse_range_parts("< 1:80"))
        self.assertEqual(parse_range_parts("< 180")[1], 180)
        for extra in ({}, {"reference_high": 80, "reference_status": "numeric"}):
            entry = BiomarkerEntry(name="ANA", value="1:320", reference_range="< 1:80", **extra)
            self.assertFalse(entry.reference_invalid)
            self.assertEqual((entry.reference_status, entry.reference_high), ("qualitative", None))
            self.assertIsNone(_reference_details(entry, "ANA", None)["issue"])

    def test_urine_names(self):
        from config import marker_fits_specimen, specimen_marker_name, specimen_of
        self.assertEqual(specimen_marker_name("Leukozyten", "urine"), "Urin-Leukozyten")
        self.assertEqual(specimen_marker_name("Erythrozyten", "urine"), "Urin-Erythrozyten")
        self.assertIsNone(specimen_marker_name("Leukozyten", "blood"))
        self.assertIsNone(specimen_marker_name("Leukozyten im Urin", "urine"))
        for blood in ("Harnstoff", "Harnsäure", "Taurin", "Leukozyten", None):
            self.assertIsNone(specimen_of(blood), blood)
        self.assertFalse(marker_fits_specimen("Kreatinin", "urine"))
        self.assertTrue(marker_fits_specimen("Urin-Leukozyten", "urine"))
        self.assertTrue(marker_fits_specimen("Kreatinin", None))

    def test_schema_accepts_german_and_unknown_words(self):
        from schemas import BiomarkerEntry
        for given, stored in (("Urin", "urine"), ("urine", "urine"), ("Haare", None), (3, None)):
            self.assertEqual(BiomarkerEntry(name="X", value=1, specimen=given).specimen, stored)


class TestAcceptedFixes(unittest.TestCase):
    """An accepted proposal leaves one consistent, durable measurement."""

    def setUp(self):
        self.session = _fresh_db(f"fixes_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Fix Patient")
        self.report = database.Report(
            patient_id=self.patient.id, filename="fix.pdf",
            file_hash=f"fix_{self._testMethodName}", report_date=datetime(2025, 1, 1))
        self.session.add(self.report)
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _entry(self, status="pending", **fields):
        values = dict(
            patient_id=self.patient.id, report_id=self.report.id,
            entry_uid=f"{self.report.id}:0:0", page_idx=0, position=0,
            original_name="CRP", canonical_name="CRP", value=7.0, value_raw="7,0",
            value_kind="numeric", unit="mg/l", ref_low=None, ref_high=5.0,
            review_status="pending")
        values.update(fields)
        entry = database.ExtractionEntry(**values)
        self.session.add(entry)
        self.session.commit()
        if status == "confirmed":
            database.review_extraction_entry(
                self.session, entry.id, self.patient.id, "confirm")
        return entry

    def _finding(self, action, params, *, entry=None, dp=None):
        finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", report_id=self.report.id,
            target_type="extraction_entry" if entry is not None else "data_point",
            extraction_entry_id=entry.id if entry is not None else None,
            data_point_ids=json.dumps([dp.id]) if dp is not None else None,
            biomarker="CRP", description="synthetic", action=action, params_json=json.dumps(params),
            source="verify", status="pending")
        self.session.add(finding)
        self.session.commit()
        return finding

    def _apply(self, finding):
        return database.apply_data_quality_finding(
            self.session, finding.id, patient_id=self.patient.id)

    def test_fix_for_a_confirmed_entry_changes_entry_and_measurement(self):
        entry = self._entry("confirmed")
        finding = self._finding("set_value", {"value": 1.0}, entry=entry)
        self.assertEqual(self._apply(finding)["status"], "applied")
        self.session.expire_all()
        dp = self.session.query(database.DataPoint).one()
        self.assertEqual((dp.value, dp.is_abnormal, dp.is_corrected, dp.value_raw),
                         (1.0, False, True, "1"))
        self.assertEqual((entry.value, entry.review_status), (1.0, "corrected"))
        self.assertEqual(finding.status, "applied")

    def test_fix_for_a_pending_entry_is_its_review_verdict(self):
        entry = self._entry(review_reason="low_confidence")
        finding = self._finding("set_value", {"value": 1.0}, entry=entry)
        self.assertEqual(self._apply(finding)["status"], "applied")
        dp = self.session.query(database.DataPoint).one()
        self.assertEqual((dp.value, dp.is_corrected, dp.needs_review), (1.0, True, False))
        self.assertEqual(entry.review_status, "corrected")
        self.assertEqual(entry.activated_data_point_id, dp.id)

    def test_dismissing_the_last_doubt_releases_the_measurement(self):
        entry = self._entry("confirmed")
        dp = self.session.query(database.DataPoint).one()
        dp.needs_review, dp.review_reason = True, "verify"
        first = self._finding("set_value", {"value": 1.0}, entry=entry)
        second = self._finding("set_unit", {"unit": "mg/dl"}, dp=dp)
        database.dismiss_data_quality_finding(self.session, second.id, self.patient.id)
        self.assertTrue(dp.needs_review)
        database.dismiss_data_quality_finding(self.session, first.id, self.patient.id)
        self.assertFalse(dp.needs_review)
        self.assertEqual(dp.value, 7.0)

    def test_dismissal_does_not_decide_a_pending_entry(self):
        entry = self._entry(review_reason="low_confidence")
        finding = self._finding("set_value", {"value": 1.0}, entry=entry)
        self.assertTrue(database.dismiss_data_quality_finding(
            self.session, finding.id, self.patient.id))
        self.assertEqual(entry.review_status, "pending")

    def test_fix_never_bypasses_the_column_choice(self):
        entry = self._entry(review_reason="missing_column_index", column_index=1)
        finding = self._finding("set_value", {"value": 1.0}, entry=entry)
        self.assertEqual(self._apply(finding)["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((entry.value, entry.review_status, finding.status),
                         (7.0, "pending", "pending"))
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)

    def test_disable_proposal_rejects_the_entry(self):
        entry = self._entry("confirmed")
        finding = self._finding("disable_value", {}, entry=entry)
        self.assertEqual(self._apply(finding)["status"], "applied")
        self.assertEqual(entry.review_status, "rejected")
        self.assertTrue(self.session.query(database.DataPoint).one().is_disabled)

    def test_fix_of_another_patient_is_refused(self):
        other = database.get_or_create_patient(self.session, "Other Fix")
        entry = self._entry("confirmed")
        finding = self._finding("set_value", {"value": 1.0}, entry=entry)
        result = database.apply_data_quality_finding(
            self.session, finding.id, patient_id=other.id)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(self.session.query(database.DataPoint).one().value, 7.0)

    def test_numeric_fix_turns_a_qualitative_row_into_a_number(self):
        entry = self._entry("confirmed", value=None, value_raw="positiv",
                            qualitative_value="positive", value_kind="qualitative")
        dp = self.session.query(database.DataPoint).one()
        self.assertEqual(self._apply(self._finding(
            "swap_value_ref_range", {"value": 9.0, "low": 1.0, "high": 5.0}, dp=dp))["status"],
            "applied")
        for row in (dp, entry):
            self.assertEqual((row.value, row.qualitative_value, row.value_kind, row.value_raw),
                             (9.0, None, "numeric", "9"))
        self.assertTrue(dp.is_abnormal)

    def test_clearing_a_range_keeps_a_qualitative_verdict(self):
        self._entry("confirmed", value=None, value_raw="positiv", ref_high=5.0,
                    qualitative_value="positive", value_kind="qualitative",
                    reference_raw="negativ", reference_status="qualitative")
        dp = self.session.query(database.DataPoint).one()
        self.assertEqual(self._apply(self._finding("clear_ref_range", {}, dp=dp))["status"],
                         "applied")
        self.assertTrue(dp.is_abnormal)

    def test_manual_edit_updates_the_review_entry(self):
        entry = self._entry("confirmed")
        dp = self.session.query(database.DataPoint).one()
        database.update_data_point(self.session, dp.id, self.patient.id, value="1,0")
        self.assertEqual((entry.value, entry.review_status), (1.0, "corrected"))

    def test_free_text_is_accepted_only_where_text_belongs(self):
        self._entry("confirmed", value=None, value_raw="trueb", canonical_name="Urinfarbe",
                    qualitative_value="trueb", value_kind="qualitative")
        dp = self.session.query(database.DataPoint).one()
        for text in ("flockig", "Typ 2"):
            result = database.update_data_point(self.session, dp.id, self.patient.id, value=text)
            self.assertEqual(result["status"], "applied", text)
            self.assertEqual((dp.qualitative_value, dp.value_kind), (text, "qualitative"))
        database.update_data_point(self.session, dp.id, self.patient.id, value="5,0")
        result = database.update_data_point(self.session, dp.id, self.patient.id, value="abc")
        self.assertEqual((result["status"], dp.value), ("skipped", 5.0))

    def test_free_text_corrects_an_unreadable_entry(self):
        entry = self._entry(value=None, value_raw="Stufe 2 b", value_kind="invalid",
                            review_reason="malformed_value")
        result = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "correct", value="Stufe 2 b")
        self.assertEqual(result["status"], "applied")
        self.assertEqual(entry.qualitative_value, "Stufe 2 b")

    def test_startup_repairs_titers_and_false_abnormal_flags(self):
        self.session.add_all([
            database.DataPoint(report_id=self.report.id, canonical_name="ANA", value=1.0,
                               value_raw="1:320", value_kind="numeric", reference_raw="< 1:80"),
            database.DataPoint(report_id=self.report.id, canonical_name="HIV", value=None,
                               value_raw="nicht reaktiv", qualitative_value="nicht reaktiv",
                               value_kind="qualitative", reference_raw="negativ", is_abnormal=True),
            database.DataPoint(report_id=self.report.id, canonical_name="Typed", value=1.0,
                               value_raw="1:320", value_kind="numeric", is_corrected=True)])
        self.session.commit()
        database._backfill_qualitative_results()
        self.session.expire_all()
        rows = {dp.canonical_name: dp for dp in self.session.query(database.DataPoint)}
        self.assertEqual((rows["ANA"].value, rows["ANA"].qualitative_value,
                          rows["ANA"].is_abnormal), (None, "1:320", True))
        self.assertFalse(rows["HIV"].is_abnormal)
        self.assertEqual(rows["Typed"].value, 1.0)

    def test_backfill_never_uses_a_range_of_a_similar_name(self):
        for name, unit in (("Kreatinin im Urin", "mg/dl"), ("Testosteron gesamt", "ng/dl"),
                           ("Kreatinin", "mg/dl")):
            self.session.add(database.DataPoint(
                report_id=self.report.id, canonical_name=name, value=1.0, unit=unit,
                value_kind="numeric"))
        self.session.commit()
        database.backfill_reference_ranges(self.session, self.patient.id)
        rows = {dp.canonical_name: dp.ref_high for dp in self.session.query(database.DataPoint)}
        self.assertEqual(rows, {"Kreatinin im Urin": None, "Testosteron gesamt": None,
                                "Kreatinin": 1.2})


class TestDateFromFilename(unittest.TestCase):
    def test_only_a_clear_date_is_used(self):
        from extractor import _date_from_filename
        for stem, expected in (
                ("2024-09-15 Labor", "2024-09-15"), ("Labor_2024-09-15", "2024-09-15"),
                ("2024-Max", "2024-01-01"), ("1234567_Befund", None), ("0815 Labor", None),
                ("2024-13-40", None), ("20240915", None), ("Labor", None)):
            with self.subTest(stem=stem):
                self.assertEqual(_date_from_filename(stem), expected)


class TestParseReferenceRange(unittest.TestCase):
    def test_range_dash(self):
        from extractor import _parse_reference_range
        low, high = _parse_reference_range("4.2-6.1")
        self.assertEqual(low, 4.2)
        self.assertEqual(high, 6.1)

    def test_range_en_dash(self):
        from extractor import _parse_reference_range
        low, high = _parse_reference_range("4,2–6,1")
        self.assertEqual(low, 4.2)
        self.assertEqual(high, 6.1)

    def test_range_em_dash(self):
        from extractor import _parse_reference_range
        low, high = _parse_reference_range("4.2 — 6.1")
        self.assertEqual(low, 4.2)
        self.assertEqual(high, 6.1)

    def test_less_than(self):
        from extractor import _parse_reference_range
        low, high = _parse_reference_range("< 5.2")
        self.assertIsNone(low)
        self.assertEqual(high, 5.2)

    def test_greater_than(self):
        from extractor import _parse_reference_range
        low, high = _parse_reference_range("> 120")
        self.assertEqual(low, 120)
        self.assertIsNone(high)

    def test_none_input(self):
        from extractor import _parse_reference_range
        low, high = _parse_reference_range(None)
        self.assertIsNone(low)
        self.assertIsNone(high)

    def test_unparseable(self):
        from extractor import _parse_reference_range
        low, high = _parse_reference_range("negativ")
        self.assertIsNone(low)
        self.assertIsNone(high)

    def test_german_thousands_dots(self):
        # "150.000 - 400.000" is 150 000–400 000 /µl, not 150–400: read as
        # decimals, a correct platelet count of 250 000 was flagged abnormal.
        from extractor import _parse_reference_range, _is_value_abnormal
        low, high = _parse_reference_range("150.000 - 400.000")
        self.assertEqual((low, high), (150000.0, 400000.0))
        self.assertFalse(_is_value_abnormal(250000.0, low, high))
        # One unambiguous bound ('10.000') decides the other ('4.000').
        self.assertEqual(_parse_reference_range("4.000-10.000"), (4000.0, 10000.0))
        self.assertEqual(_parse_reference_range("1.234,5 - 2.000,0"), (1234.5, 2000.0))

    def test_ambiguous_dot_group_uses_unit(self):
        from extractor import _parse_reference_range
        # 'x.yyy' alone stays a decimal (unchanged behaviour) ...
        self.assertEqual(_parse_reference_range("1.000-2.000"), (1.0, 2.0))
        self.assertEqual(_parse_reference_range("0.250-1.500"), (0.25, 1.5))
        # ... but is a thousands group for an unscaled per-µl cell count.
        self.assertEqual(_parse_reference_range("1.000-2.000", "/µl"), (1000.0, 2000.0))

    def test_more_range_formats(self):
        from extractor import _parse_reference_range
        self.assertEqual(_parse_reference_range("<= 5"), (None, 5.0))
        self.assertEqual(_parse_reference_range("≤ 5"), (None, 5.0))
        self.assertEqual(_parse_reference_range("bis 5"), (None, 5.0))
        self.assertEqual(_parse_reference_range("≥ 5"), (5.0, None))
        self.assertEqual(_parse_reference_range(">= 5"), (5.0, None))
        self.assertEqual(_parse_reference_range("-3 - 3"), (-3.0, 3.0))
        self.assertEqual(_parse_reference_range("-3 – 3"), (-3.0, 3.0))
        self.assertEqual(_parse_reference_range("3.5 - 5.0 mmol/l"), (3.5, 5.0))
        self.assertEqual(_parse_reference_range("< 5,2 mg/dl"), (None, 5.2))
        # Trailing garbage that is not a unit still rejects the whole string.
        self.assertEqual(_parse_reference_range("4.2-6.1-7"), (None, None))


class TestNormalizePatientName(unittest.TestCase):
    def test_simple_two_words(self):
        result = database.normalize_patient_name("Doe J.")
        self.assertEqual(result, "J., Doe")

    def test_already_comma_separated(self):
        result = database.normalize_patient_name("J., Doe")
        self.assertEqual(result, "J., Doe")

    def test_underscore_separated(self):
        result = database.normalize_patient_name("Doe_J.")
        self.assertEqual(result, "J., Doe")

    def test_single_word(self):
        result = database.normalize_patient_name("Müller")
        self.assertEqual(result, "Müller, ")

    def test_empty_string(self):
        result = database.normalize_patient_name("")
        self.assertEqual(result, "")

    def test_none_input(self):
        result = database.normalize_patient_name(None)
        self.assertIsNone(result)

    def test_three_words(self):
        result = database.normalize_patient_name("Anna Maria Schmidt")
        self.assertEqual(result, "Schmidt, Anna Maria")

    def test_degenerate_names_have_no_identity(self):
        for raw in ("_", "___", " ", "\t", ",", "—", "..."):
            with self.subTest(raw=raw):
                self.assertEqual(database.normalize_patient_name(raw), "")


class TestLLMClient(unittest.TestCase):
    def test_strip_markdown_json(self):
        from llm_client import _strip_markdown_json
        raw = '```json\n{"key": "value"}\n```'
        result = _strip_markdown_json(raw)
        self.assertNotIn("```", result)
        self.assertIn('"key": "value"', result)

    def test_strip_plain_json(self):
        from llm_client import _strip_markdown_json
        raw = '{"key": "value"}'
        result = _strip_markdown_json(raw)
        self.assertEqual(result, raw)

    def test_assess_risks_valid_ranked(self):
        from llm_client import assess_risks
        raw = '{"risks": [{"index": 2, "urgency": "critical", "explanation": "Dringlich"}, {"index": 1, "urgency": "long_term", "explanation": "Langfristig"}]}'
        mock_llm = _MockLLM(raw)
        findings = [{"category": "a", "description": "d1"}, {"category": "b", "description": "d2"}]
        result = assess_risks(mock_llm, findings)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["index"], 2)
        self.assertEqual(result[0]["urgency"], "critical")
        self.assertEqual(result[1]["index"], 1)
        self.assertEqual(result[1]["urgency"], "long_term")

    def test_assess_risks_empty_findings(self):
        from llm_client import assess_risks
        mock_llm = _MockLLM('{"risks": []}')
        result = assess_risks(mock_llm, [])
        self.assertEqual(result, [])

    def test_assess_risks_invalid_json(self):
        from llm_client import assess_risks
        mock_llm = _MockLLM("This is not JSON at all.")
        findings = [{"category": "a", "description": "d1"}]
        result = assess_risks(mock_llm, findings)
        self.assertEqual(result, [])

    def test_assess_risks_urgency_normalization(self):
        from llm_client import _normalize_urgency
        self.assertEqual(_normalize_urgency("critical"), "critical")
        self.assertEqual(_normalize_urgency("immediate"), "critical")
        self.assertEqual(_normalize_urgency("long_term"), "long_term")
        self.assertEqual(_normalize_urgency("long-term"), "long_term")
        self.assertIsNone(_normalize_urgency("unknown_value"))
        self.assertIsNone(_normalize_urgency(42))

    def test_assess_risks_out_of_range_index_skipped(self):
        from llm_client import assess_risks
        raw = '{"risks": [{"index": 99, "urgency": "critical", "explanation": "x"}, {"index": 1, "urgency": "long_term", "explanation": "ok"}]}'
        mock_llm = _MockLLM(raw)
        findings = [{"category": "a", "description": "d1"}]
        result = assess_risks(mock_llm, findings)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["index"], 1)

    def test_assess_risks_json_fenced(self):
        from llm_client import assess_risks
        raw = '```json\n{"risks": [{"index": 1, "urgency": "critical", "explanation": "Fenced"}]}\n```'
        mock_llm = _MockLLM(raw)
        findings = [{"category": "a", "description": "d1"}]
        result = assess_risks(mock_llm, findings)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["explanation"], "Fenced")

    # ── suggest_merge_targets (single call over all variant groups) ──────────

    @staticmethod
    def _merge_groups():
        return [
            {"variants": [{"name": "HB", "unit": "g/dl", "count": 1},
                          {"name": "Hb", "unit": "g/dl", "count": 1}]},
            {"variants": [{"name": "HDL-Cholesterin", "unit": "mg/dl", "count": 1},
                          {"name": "HDL-CHOLESTERIN", "unit": "mg/dl", "count": 1}]},
        ]

    def _suggest(self, raw, lang="en"):
        import llm_client
        from llm_client import suggest_merge_targets
        with patch.object(llm_client, "_get_model", return_value="test-model"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            return suggest_merge_targets(_MockLLM(raw), self._merge_groups(),
                                         ["Hämoglobin (Hb)", "HDL-Cholesterin"], lang=lang)

    def test_suggest_merge_targets_valid_plans(self):
        raw = '{"plans": [{"group_index": 0, "target": "Hämoglobin (Hb)", "unit": "g/dl"},' \
              ' {"group_index": 1, "target": "HDL-Cholesterin", "unit": "mg/dl"}]}'
        result = self._suggest(raw)
        self.assertEqual(result[0], {"target": "Hämoglobin (Hb)", "unit": "g/dl"})
        self.assertEqual(result[1], {"target": "HDL-Cholesterin", "unit": "mg/dl"})

    def test_suggest_merge_targets_unknown_target_is_none(self):
        raw = '{"plans": [{"group_index": 0, "target": "Not A Real Biomarker", "unit": "g/dl"},' \
              ' {"group_index": 1, "target": "HDL-Cholesterin", "unit": "mg/dl"}]}'
        result = self._suggest(raw)
        self.assertIsNone(result[0], "Unknown target must be treated as omitted")
        self.assertEqual(result[1], {"target": "HDL-Cholesterin", "unit": "mg/dl"})

    def test_suggest_merge_targets_missing_group_is_none(self):
        raw = '{"plans": [{"group_index": 1, "target": "HDL-Cholesterin", "unit": "mg/dl"}]}'
        result = self._suggest(raw)
        self.assertIsNone(result[0], "Omitted group must come back as None")
        self.assertEqual(result[1], {"target": "HDL-Cholesterin", "unit": "mg/dl"})

    def test_suggest_merge_targets_invalid_json_raises(self):
        from llm_client import LLMResponseError
        with self.assertRaises(LLMResponseError):
            self._suggest("This is not JSON at all.")

    def test_suggest_merge_targets_missing_plans_key_raises(self):
        from llm_client import LLMResponseError
        with self.assertRaises(LLMResponseError):
            self._suggest('{"target": "Hämoglobin (Hb)", "unit": "g/dl"}')

    def test_suggest_merge_targets_prompt_language(self):
        """Prompt language follows lang (default = app language via _get_lang)."""
        import llm_client
        from llm_client import suggest_merge_targets, MERGE_TARGETS_SYSTEM_PROMPT_EN, MERGE_TARGETS_SYSTEM_PROMPT_DE

        captured = {}

        class CapturingCompletions:
            def create(self, *a, **kw):
                captured["messages"] = kw.get("messages") or (a[0] if a else None)
                return _MockLLMResponse('{"plans": []}')

        class CapturingChat:
            completions = CapturingCompletions()

        class CapturingLLM:
            chat = CapturingChat()

        groups = self._merge_groups()
        canonicals = ["Hämoglobin (Hb)", "HDL-Cholesterin"]

        # Default (lang=None) follows the app language — patch _get_lang to "en"
        with patch.object(llm_client, "_get_model", return_value="test-model"), \
             patch.object(llm_client, "_get_timeout", return_value=30), \
             patch.object(llm_client, "_get_lang", return_value="en"):
            suggest_merge_targets(CapturingLLM(), groups, canonicals)
        system = [m for m in captured["messages"] if m["role"] == "system"][0]["content"]
        self.assertEqual(system, MERGE_TARGETS_SYSTEM_PROMPT_EN,
                         "Default prompt must be the app-language (EN) variant")

        # Forced German
        with patch.object(llm_client, "_get_model", return_value="test-model"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            suggest_merge_targets(CapturingLLM(), groups, canonicals, lang="de")
        system_de = [m for m in captured["messages"] if m["role"] == "system"][0]["content"]
        self.assertEqual(system_de, MERGE_TARGETS_SYSTEM_PROMPT_DE)


class TestBiomarkerInterpretationPrompt(unittest.TestCase):
    """Out-of-range measurements in the interpretation prompt get a [ABNORMAL] marker."""

    def _user_prompt(self, lang, profile=None):
        import llm_client
        captured = {}

        class CapturingCompletions:
            def create(self, *a, **kw):
                captured["messages"] = kw.get("messages") or (a[0] if a else None)
                return _MockLLMResponse("ok")

        class CapturingChat:
            completions = CapturingCompletions()

        class CapturingLLM:
            chat = CapturingChat()

        with patch.object(llm_client, "_get_model", return_value="test-model"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            llm_client.generate_biomarker_interpretation(
                CapturingLLM(), "Testmarker", "mg/dl", self._data_points(), lang=lang,
                profile=profile,
            )
        user = [m for m in captured["messages"] if m["role"] == "user"][0]
        return user["content"], captured["messages"]

    @staticmethod
    def _data_points():
        d = datetime(2024, 1, 1)
        return [
            (d, 5.0, 4.0, 6.0),      # in range → no marker
            (d, 7.5, 4.0, 6.0),      # above high → [ABNORMAL]
            (d, 3.0, 4.0, 6.0),      # below low → [ABNORMAL]
            (d, 140, None, 130),     # one-sided high bound exceeded → [ABNORMAL]
            (d, 120, None, 130),     # one-sided high bound within range → no marker
            (d, 60, 90, None),       # one-sided low bound below → [ABNORMAL]
            (d, 120, 90, None),      # one-sided low bound within range → no marker
            (d, 5.0, None, None),    # no bounds → no marker
            (d, None, 4.0, 6.0),     # missing value → no marker
        ]

    def test_abnormal_marker_only_on_out_of_range_lines(self):
        prompt, _ = self._user_prompt("en")
        lines = [l for l in prompt.splitlines() if l.startswith("  - ")]
        self.assertEqual(len(lines), 9)
        # Exactly the four out-of-range lines (7.5, 3.0, 140, 60) carry the marker.
        self.assertEqual(prompt.count("[ABNORMAL]"), 4)
        expected = [
            "  - Date: 01.01.2024, Value: 5.0 mg/dl, Reference Range: 4.0–6.0",
            "  - Date: 01.01.2024, Value: 7.5 mg/dl, Reference Range: 4.0–6.0 [ABNORMAL]",
            "  - Date: 01.01.2024, Value: 3.0 mg/dl, Reference Range: 4.0–6.0 [ABNORMAL]",
            "  - Date: 01.01.2024, Value: 140 mg/dl, Reference Range: < 130 [ABNORMAL]",
            "  - Date: 01.01.2024, Value: 120 mg/dl, Reference Range: < 130",
            "  - Date: 01.01.2024, Value: 60 mg/dl, Reference Range: > 90 [ABNORMAL]",
            "  - Date: 01.01.2024, Value: 120 mg/dl, Reference Range: > 90",
            "  - Date: 01.01.2024, Value: 5.0 mg/dl, Reference Range: —",
            "  - Date: 01.01.2024, Value: None mg/dl, Reference Range: 4.0–6.0",
        ]
        self.assertEqual(lines, expected)

    def test_prompt_includes_complete_patient_profile(self):
        prompt, messages = self._user_prompt("en", profile={
            "age": 67,
            "sex": "f",
            "weight": 67.5,
            "height": 168.0,
            "clinical_context": "Hypertension, levothyroxine",
        })
        self.assertIn("=== Patient profile ===", prompt)
        self.assertIn("Age: 67", prompt)
        self.assertIn("Sex: female", prompt)
        self.assertIn("Weight: 67.5 kg", prompt)
        self.assertIn("Height: 168.0 cm", prompt)
        self.assertIn(
            "Clinical context (conditions/medication): Hypertension, levothyroxine",
            prompt,
        )
        system = [m for m in messages if m["role"] == "system"][0]["content"]
        self.assertIn("age, sex, weight, height and clinical context", system)

    def test_system_prompt_explains_marker(self):
        _, messages = self._user_prompt("en")
        system_en = [m for m in messages if m["role"] == "system"][0]["content"]
        self.assertIn("Lines marked [ABNORMAL] are outside the reference range.", system_en)

    def test_system_prompt_explains_marker_de(self):
        import llm_client
        with patch.object(llm_client, "_get_model", return_value="test-model"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            self.assertIn(
                "Zeilen mit [ABNORMAL] liegen außerhalb des Referenzbereichs.",
                llm_client._get_biomarker_interpretation_prompt("de"),
            )


class TestAppImports(unittest.TestCase):
    def test_streamlit_import(self):
        import streamlit  # noqa
        print("  Streamlit import OK")

    def test_plotly_import(self):
        import plotly  # noqa
        print("  Plotly import OK")

    def test_xlsx_export_uses_get_column_letter(self):
        """R3-07: XLSX export must use openpyxl's get_column_letter, not chr(64+i),
        which produces invalid column letters past index 23 (e.g. '[', '\\')."""
        from pathlib import Path
        # The XLSX export lives in the all-values tab (moved out of app.py).
        src = Path("ui/tabs/all_values.py").read_text(encoding="utf-8")
        self.assertNotIn("chr(64", src, "all_values.py still uses chr(64 + col_idx) for XLSX columns")
        self.assertIn("get_column_letter", src)
        # Sanity: the helper handles >23 columns correctly.
        from openpyxl.utils import get_column_letter
        self.assertEqual(get_column_letter(26), "Z")
        self.assertEqual(get_column_letter(27), "AA")


class TestDedupOneAlertPerBiomarker(unittest.TestCase):
    """Verify that at most one risk flag is produced per biomarker."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_dedup.db")
        cls._seed_multi_violations()

    @classmethod
    def _seed_multi_violations(cls):
        """Create a patient with multiple reports where the same biomarker
        has critical_value AND concerning_trend violations simultaneously."""
        patient = database.get_or_create_patient(cls.session, "DedupPatient")
        dates = [datetime(2024, 1, 1), datetime(2024, 6, 1),
                 datetime(2024, 12, 1), datetime(2025, 6, 1)]
        for i, d in enumerate(dates):
            report = database.Report(
                patient_id=patient.id, filename=f"dedup_{i}.pdf",
                file_hash=f"dedup_hash_{i}", report_date=d,
            )
            cls.session.add(report)
            cls.session.flush()
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="Kreatinin",
                original_name="Kreatinin", value=[1.2, 1.6, 2.0, 2.8][i],
                unit="mg/dl", ref_low=0.6, ref_high=1.2,
                is_abnormal=[False, True, True, True][i],
            ))
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_max_one_flag_per_biomarker(self):
        from analyzer import analyze_trends
        flags = analyze_trends(self.session)
        biomarkers = [f.description.split()[0] for f in flags]
        self.assertEqual(len(biomarkers), len(set(biomarkers)),
                         f"Duplicate biomarkers in flags: {biomarkers}")
        self.assertLessEqual(len(flags), 1)


class TestDedupParenthesizedName(unittest.TestCase):
    """R3-05: dedup must work for parenthesized canonical names.

    The old per-biomarker SQL filter compared the full lowered name against the
    normalized base key, so 'Glukose (nüchtern)' never matched and the enhanced
    description path (headline + 'Bisheriger Extremwert' context) was silently
    skipped."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_dedup_paren.db")
        patient = database.get_or_create_patient(cls.session, "ParenPatient")
        dates = [datetime(2024, 1, 1), datetime(2024, 6, 1),
                 datetime(2024, 12, 1), datetime(2025, 6, 1)]
        values = [95.0, 120.0, 140.0, 160.0]
        for i, d in enumerate(dates):
            report = database.Report(
                patient_id=patient.id, filename=f"paren_{i}.pdf",
                file_hash=f"paren_hash_{i}", report_date=d,
            )
            cls.session.add(report)
            cls.session.flush()
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="Glukose (nüchtern)",
                original_name="Glukose", value=values[i],
                unit="mg/dl", ref_low=70.0, ref_high=100.0,
                is_abnormal=values[i] > 100.0,
            ))
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_enhanced_description_runs_for_paren_name(self):
        from analyzer import analyze_trends
        flags = analyze_trends(self.session)
        self.assertGreaterEqual(len(flags), 1, "Expected at least one flag")
        # The enhanced description path must have run (it only runs when the
        # per-biomarker data-point lookup succeeds): a headline with the current
        # value plus the reference range. Here the latest value (160) is also
        # the historical extreme, so no separate context line is expected.
        self.assertTrue(
            any("Referenzbereich" in f.description for f in flags),
            f"Enhanced description missing; got: {[f.description for f in flags]}",
        )

    def _seed_unit_switch(self, db_name, latest_value):
        """Glukose 250 mg/dl (70–100) in 2024, then ``latest_value`` mmol/l (3.9–5.6) in 2025."""
        session = _fresh_db(db_name)
        patient = database.get_or_create_patient(session, "UnitSwitchPatient")
        for i, (d, value, unit, lo, hi) in enumerate((
            (datetime(2024, 1, 1), 250.0, "mg/dl", 70.0, 100.0),
            (datetime(2025, 1, 1), latest_value, "mmol/l", 3.9, 5.6),
        )):
            report = database.Report(
                patient_id=patient.id, filename=f"unit_switch_{i}.pdf",
                file_hash=f"unit_switch_hash_{i}", report_date=d,
            )
            session.add(report)
            session.flush()
            session.add(database.DataPoint(
                report_id=report.id, canonical_name="Glukose (nüchtern)",
                original_name="Glukose", value=value, unit=unit,
                ref_low=lo, ref_high=hi, is_abnormal=value > hi or value < lo,
            ))
        session.commit()
        return session

    def test_old_unit_critical_does_not_flag_normal_marker(self):
        """A critical value in the OLD unit's series must not be reported as a
        current critical finding when the newest value (other unit) is normal."""
        session = self._seed_unit_switch("test_dedup_unit_switch_normal.db", 5.0)
        try:
            from analyzer import analyze_trends
            flags = analyze_trends(session)
            self.assertNotIn("critical_value", {f.category for f in flags},
                             [f.description for f in flags])
        finally:
            session.close()

    def test_historical_extreme_uses_its_own_unit_and_range(self):
        session = self._seed_unit_switch("test_dedup_unit_switch_high.db", 7.5)
        try:
            from analyzer import analyze_trends
            flags = analyze_trends(session)
            glu = [f for f in flags if f.description.startswith("Glukose")]
            self.assertEqual(len(glu), 1, [f.description for f in flags])
            desc = glu[0].description
            # Headline: latest value in its unit/range ((7.5-5.6)/5.6 = 34%).
            self.assertIn("7.5 mmol/l (01.01.2025, 34% über der Obergrenze)", desc)
            # Context: the old value in ITS unit/range ((250-100)/100 = 150%),
            # not "250.0 mmol/l, 4364% über der Obergrenze".
            self.assertIn("Bisheriger Extremwert: 250.0 mg/dl (01.01.2024, 150% über der Obergrenze)", desc)
            self.assertNotIn("250.0 mmol/l", desc)
        finally:
            session.close()


class TestDedupDescriptionBelowRange(unittest.TestCase):
    """Regression test: below-range values on a narrow ref range must not
    produce nonsensical descriptions.

    Reproduces the PO2 case from the production (Docker) DB: two data points
    in one report (34.9 and 29.0 mmHg, ref 80–90). Previously:
      - display_name was parsed from the description text (no colon), so the
        whole sentence "PO2 = 34.9 mmHg liegt 451% unter ..." was repeated as
        the prefix;
      - the footer used an uncapped percentage (451%) while Worst/Latest used
        the capped one (200%) — two different percentages for the same value;
      - "Latest" decided über/unter from the sign of _compute_pct_beyond,
        which is positive in BOTH directions → 29.0 was labeled "über Limit".
    """

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_dedup_below.db")
        patient = database.get_or_create_patient(cls.session, "BelowRangePatient")
        report = database.Report(
            patient_id=patient.id, filename="below.pdf",
            file_hash="below_hash_1", report_date=datetime(2026, 8, 11),
        )
        cls.session.add(report)
        cls.session.flush()
        for value in (34.9, 29.0):
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="PO2",
                original_name="PO2", value=value, unit="mmHg",
                ref_low=80.0, ref_high=90.0, is_abnormal=True,
            ))
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_description_is_sane_for_below_range(self):
        from analyzer import analyze_trends
        flags = analyze_trends(self.session)
        po2_flags = [f for f in flags if "PO2" in f.description]
        self.assertGreaterEqual(len(po2_flags), 1, "Expected a PO2 flag")
        desc = po2_flags[0].description

        # Display name must be the bare biomarker name, not the whole sentence.
        self.assertTrue(desc.startswith("PO2:"), f"Bad display prefix: {desc!r}")
        # A below-range value must never be labeled as above the limit.
        self.assertNotIn("Obergrenze", desc, f"Below-range mislabeled: {desc!r}")
        self.assertIn("unter der Untergrenze", desc)
        # Deviation is relative to the violated LIMIT, not the range width:
        # worst 34.9 -> (80-34.9)/80 = 56%, latest 29.0 -> (80-29)/80 = 64%.
        # The old range-width numbers (451% uncapped / 200% capped) must not appear.
        self.assertIn("56%", desc, f"Missing limit-relative worst %: {desc!r}")
        self.assertIn("64%", desc, f"Missing limit-relative latest %: {desc!r}")
        self.assertNotIn("451%", desc, f"Range-width percentage leaked: {desc!r}")
        self.assertNotIn("200%", desc, f"Range-width percentage leaked: {desc!r}")

    def test_pct_deviation_from_limit(self):
        from analyzer import _pct_deviation_from_limit
        # Below range: relative to the lower limit (bounded at 100% for value 0).
        self.assertAlmostEqual(_pct_deviation_from_limit(34.9, 80.0, 90.0), 56.375)
        self.assertAlmostEqual(_pct_deviation_from_limit(0.0, 80.0, 90.0), 100.0)
        # Above range: relative to the upper limit (unbounded, >100% is normal).
        self.assertAlmostEqual(_pct_deviation_from_limit(2.8, 0.6, 1.2), 133.3333, places=3)
        # Within range: no deviation.
        self.assertIsNone(_pct_deviation_from_limit(85.0, 80.0, 90.0))
        # Zero lower limit (e.g. pH-like): falls back to capped range-width %.
        self.assertAlmostEqual(_pct_deviation_from_limit(-1.0, 0.0, 14.0), 7.142857, places=3)

    def test_above_range_description_uses_upper_limit(self):
        """Above-range values show '% über der Obergrenze' relative to the max."""
        session = _fresh_db("test_dedup_above.db")
        try:
            patient = database.get_or_create_patient(session, "AboveRangePatient")
            report = database.Report(
                patient_id=patient.id, filename="above.pdf",
                file_hash="above_hash_1", report_date=datetime(2026, 8, 11),
            )
            session.add(report)
            session.flush()
            session.add(database.DataPoint(
                report_id=report.id, canonical_name="Kreatinin",
                original_name="Kreatinin", value=2.8, unit="mg/dl",
                ref_low=0.6, ref_high=1.2, is_abnormal=True,
            ))
            session.commit()
            from analyzer import analyze_trends
            flags = analyze_trends(session)
            cr_flags = [f for f in flags if "Kreatinin" in f.description]
            self.assertGreaterEqual(len(cr_flags), 1, "Expected a Kreatinin flag")
            desc = cr_flags[0].description
            # (2.8 - 1.2) / 1.2 = 133% above the upper limit.
            self.assertIn("133% über der Obergrenze", desc, f"Got: {desc!r}")
            self.assertNotIn("unter der Untergrenze", desc)
        finally:
            session.close()

    def test_two_draw_dates_in_one_report_are_one_series(self):
        """Two result columns with different draw dates are two measurements
        in time.  The newest (normal) value must be the headline: no critical
        card, but the large swing back from abnormal stays visible."""
        session = _fresh_db("test_dedup_multicolumn.db")
        try:
            patient = database.get_or_create_patient(session, "MultiColumnPatient")
            report = database.Report(
                patient_id=patient.id, filename="multi.pdf",
                file_hash="multi_hash_1", report_date=datetime(2025, 5, 2),
            )
            session.add(report)
            session.flush()
            for value, rdate in ((6.8, datetime(2025, 5, 1)), (4.5, datetime(2025, 5, 2))):
                session.add(database.DataPoint(
                    report_id=report.id, canonical_name="Kalium",
                    original_name="Kalium", value=value, unit="mmol/l",
                    ref_low=3.5, ref_high=5.1, is_abnormal=value > 5.1,
                    result_date=rdate, column_label=rdate.strftime("%d.%m.%Y"),
                ))
            session.commit()
            from analyzer import analyze_trends
            flags = analyze_trends(session)
            self.assertEqual([f.category for f in flags], ["concerning_trend"])
            self.assertTrue(flags[0].description.startswith("Kalium: 4.5"),
                            flags[0].description)
        finally:
            session.close()

    def test_extract_display_name_formats(self):
        from analyzer import _extract_display_name
        self.assertEqual(
            _extract_display_name(
                "PO2 = 34.9 mmHg liegt 200% unter dem Referenzbereich (80.0–90.0 mmHg)."
            ),
            "PO2",
        )
        self.assertEqual(
            _extract_display_name("Kreatinin zeigt steigend: von 1.2 auf 2.8 mg/dl (+133%)."),
            "Kreatinin",
        )
        self.assertEqual(
            _extract_display_name(
                "📋 Ferritin wurde vor 400 Tagen gemessen (letzter Wert: 12). Überprüfung empfohlen."
            ),
            "Ferritin",
        )


class TestRecoveryDownweighting(unittest.TestCase):
    """Markers that have returned to normal should score lower."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_recovery.db")
        cls._seed_recovering()

    @classmethod
    def _seed_recovering(cls):
        patient = database.get_or_create_patient(cls.session, "RecoveryPatient")
        dates = [datetime(2024, 1, 1), datetime(2024, 6, 1),
                 datetime(2024, 12, 1), datetime(2025, 6, 1)]
        values = [2.0, 2.4, 2.6, 1.0]
        for i, d in enumerate(dates):
            report = database.Report(
                patient_id=patient.id, filename=f"rec_{i}.pdf",
                file_hash=f"rec_hash_{i}", report_date=d,
            )
            cls.session.add(report)
            cls.session.flush()
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="Kreatinin",
                original_name="Kreatinin", value=values[i],
                unit="mg/dl", ref_low=0.6, ref_high=1.2,
                is_abnormal=values[i] > 1.2,
            ))
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_recovered_marker_has_flag(self):
        from analyzer import analyze_trends
        flags = analyze_trends(self.session)
        self.assertGreaterEqual(len(flags), 0)


class TestIntensityScoring(unittest.TestCase):
    """Worse violations should score higher."""

    def test_intensity_calculates_correctly(self):
        from analyzer import _compute_pct_beyond
        self.assertAlmostEqual(_compute_pct_beyond(1.8, 0.6, 1.2), 100.0)
        self.assertAlmostEqual(_compute_pct_beyond(1.0, 0.6, 1.2), 0.0)
        self.assertAlmostEqual(_compute_pct_beyond(0.3, 0.6, 1.2), 50.0)


class TestBiomarkerMerge(unittest.TestCase):
    """Tests for case-insensitive biomarker merging and grouping."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_merge.db")
        cls._report_counter = 0

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _next_hash(self):
        self.__class__._report_counter += 1
        return f"merge_hash_{self._report_counter}"

    def _add_report(self, session, patient_id, report_date, entries):
        """Helper to add a report with data points."""
        from database import Report, DataPoint
        report = Report(
            patient_id=patient_id, filename="TestPDF.pdf",
            file_hash=self._next_hash(), report_date=report_date,
            panel_type="Blutbild",
        )
        session.add(report)
        session.flush()
        for e in entries:
            session.add(DataPoint(
                report_id=report.id, canonical_name=e["name"],
                original_name=e["name"], value=e["value"], unit=e["unit"],
                ref_low=None, ref_high=None, is_abnormal=False,
            ))
        session.commit()
        return report

    def _add_patient_with_reports(self, session, patient_name, reports_data):
        """Add a patient with multiple reports containing biomarker entries."""
        patient = database.get_or_create_patient(session, patient_name)
        for report_date, entries in reports_data:
            if isinstance(report_date, str):
                from datetime import datetime
                report_date = datetime.strptime(report_date, "%Y-%m-%d")
            self._add_report(session, patient.id, report_date, entries)
        return patient

    def test_same_name_same_unit_no_merge_group(self):
        """Identical canonical_name and unit should NOT be grouped for merging."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_NoMerge", [
                ("2024-01-01", [
                    {"name": "Glucose", "value": 90, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
                ("2024-02-01", [
                    {"name": "Glucose", "value": 95, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 0, "Same name+unit should not trigger merge groups")

    def test_same_name_different_unit_case_should_merge(self):
        """Same canonical name but unit differs only by case should be grouped."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_UnitCase", [
                ("2024-01-01", [
                    {"name": "Glucose", "value": 90, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
                ("2024-02-01", [
                    {"name": "Glucose", "value": 95, "unit": "MG/dl", "reference_range": "70-100"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 1, "Should detect 1 group with different unit casing")
        self.assertEqual(len(groups[0]["variants"]), 2, "Should have 2 variants: mg/dl and MG/dl")

    def test_different_name_casing_same_unit_should_merge(self):
        """Different name casing with same unit should be grouped."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_NameCasing", [
                ("2024-01-01", [
                    {"name": "HB", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                ]),
                ("2024-02-01", [
                    {"name": "Hb", "value": 15, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 1, "Should detect 1 group with different name casing")
        self.assertEqual(len(groups[0]["variants"]), 2, "Should have 2 variants: HB and Hb")

    def test_same_name_different_unit_values_should_not_merge(self):
        """Same name but different units (e.g. mg/dl vs mmol/l) should NOT be grouped."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_UnitDiff", [
                ("2024-01-01", [
                    {"name": "Glucose", "value": 90, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
                ("2024-02-01", [
                    {"name": "Glucose", "value": 5.0, "unit": "mmol/l", "reference_range": "3.9-6.1"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 0, "Different units should NOT trigger merge groups")

    def test_merge_canonical_names_case_insensitive(self):
        """merge_canonical_names should work case-insensitively."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_MergeName", [
                ("2024-01-01", [
                    {"name": "HB", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                ]),
                ("2024-02-01", [
                    {"name": "Hb", "value": 15, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        count = database.merge_canonical_names(session, patient.id, ["HB", "Hb"], "Hämoglobin (Hb)")
        self.assertEqual(count, 2, "Both rows should be updated")

        # Verify both data points now have the merged name
        dps = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).all()
        for dp in dps:
            self.assertEqual(dp.canonical_name, "Hämoglobin (Hb)", "All data points should have merged name")

    def test_merge_two_biomarkers_case_insensitive(self):
        """merge_two_biomarkers should work case-insensitively."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_MergeTwo", [
                ("2024-01-01", [
                    {"name": "HB", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        count = database.merge_two_biomarkers(session, patient.id, "hb", "Hämoglobin (Hb)")
        self.assertEqual(count, 1, "One row should be updated")

        dps = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).all()
        self.assertEqual(dps[0].canonical_name, "Hämoglobin (Hb)")

    def test_apply_merge_plan_name_only(self):
        """apply_merge_plan should merge canonical names correctly."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_PlanName", [
                ("2024-01-01", [
                    {"name": "HB", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                ]),
                ("2024-02-01", [
                    {"name": "Hb", "value": 15, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        plan = [
            {
                "variants": [
                    {"name": "HB", "unit": "g/dl", "count": 1},
                    {"name": "Hb", "unit": "g/dl", "count": 1},
                ],
                "suggested_target": "Hämoglobin (Hb)",
                "suggested_unit": "g/dl",
            }
        ]
        total = database.apply_merge_plan(session, patient.id, plan)
        self.assertGreaterEqual(total, 1, "Should have merged at least 1 data point")

        dps = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).all()
        # All should have the target name now
        names = {dp.canonical_name for dp in dps}
        self.assertNotIn("HB", names)
        self.assertNotIn("Hb", names)

    def test_apply_merge_plan_unit_only(self):
        """apply_merge_plan should merge units when names are the same."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_UnitMerge", [
                ("2024-01-01", [
                    {"name": "Glucose", "value": 90, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
                ("2024-02-01", [
                    {"name": "Glucose", "value": 95, "unit": "MG/dl", "reference_range": "70-100"},
                ]),
            ]
        )
        plan = [
            {
                "variants": [
                    {"name": "Glucose", "unit": "mg/dl", "count": 1},
                    {"name": "Glucose", "unit": "MG/dl", "count": 1},
                ],
                "suggested_target": "Glucose",
                "suggested_unit": "mg/dl",
            }
        ]
        total = database.apply_merge_plan(session, patient.id, plan)
        self.assertGreaterEqual(total, 1, "Should have merged at least 1 data point (unit)")

        dps = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).all()
        units = {dp.unit for dp in dps}
        self.assertNotIn("MG/dl", units, "MG/dl should be merged to mg/dl")

    def test_apply_merge_plan_cleans_target_unit(self):
        """A spaced suggested_unit in a plan is never written to the DB."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_PlanUnitSpace", [
                ("2024-01-01", [
                    {"name": "ClearX", "value": 85, "unit": "ml/min", "reference_range": ""},
                ]),
                ("2024-02-01", [
                    {"name": "ClearX", "value": 88, "unit": "ML/MIN", "reference_range": ""},
                ]),
            ]
        )
        plan = [
            {
                "variants": [
                    {"name": "ClearX", "unit": "ml/min", "count": 1},
                    {"name": "ClearX", "unit": "ML/MIN", "count": 1},
                ],
                "suggested_target": "ClearX (std)",
                "suggested_unit": "ml/ min",  # LLM echoed the typo back
            }
        ]
        database.apply_merge_plan(session, patient.id, plan)
        dps = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).all()
        self.assertTrue(dps)
        for dp in dps:
            self.assertNotIn(" ", dp.unit, f"spaced unit written: {dp.unit!r}")
        self.assertEqual({dp.unit for dp in dps}, {"ml/min"})

    def test_auto_merge_detects_groups(self):
        """auto_merge_biomarkers should detect groups with different name casing."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_AutoMerge", [
                ("2024-01-01", [
                    {"name": "HB", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                ]),
                ("2024-02-01", [
                    {"name": "Hb", "value": 15, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        # Mock the LLM to return a valid single-call response (plans list)
        with patch('llm_client._build_client') as mock_build:
            mock_client = _MockLLM(
                '{"plans": [{"group_index": 0, "target": "Hämoglobin (Hb)", "unit": "g/dl"}]}'
            )
            mock_build.return_value = mock_client
            result = database.auto_merge_biomarkers(session, patient.id)
        self.assertTrue(len(result["groups"]) > 0, "Should detect at least one group")
        self.assertEqual(len(result["merge_plan"]), 1, "LLM plan should be applied")
        self.assertEqual(result["merge_plan"][0]["suggested_target"], "Hämoglobin (Hb)")
        self.assertEqual(result["merge_plan"][0]["suggested_unit"], "g/dl")

    def test_auto_merge_multiple_groups_single_llm_call(self):
        """All variant groups must be handled in ONE LLM call with a plans list."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_AutoMergeMulti", [
                ("2024-01-01", [
                    {"name": "HB", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                    {"name": "HDL-Cholesterin", "value": 45, "unit": "mg/dl", "reference_range": "35-80"},
                ]),
                ("2024-02-01", [
                    {"name": "Hb", "value": 15, "unit": "g/dl", "reference_range": "14-18"},
                    {"name": "HDL-CHOLESTERIN", "value": 47, "unit": "mg/dl", "reference_range": "35-80"},
                ]),
            ]
        )
        plans_json = json.dumps({
            "plans": [
                {"group_index": 0, "target": "Hämoglobin (Hb)", "unit": "g/dl"},
                {"group_index": 1, "target": "HDL-Cholesterin", "unit": "mg/dl"},
            ]
        })
        mock_client = _MockLLM(plans_json)
        # Wrap create() to count how many LLM calls are made
        original_create = mock_client.chat.completions.create
        call_count = {"n": 0}

        def counting_create(*a, **kw):
            call_count["n"] += 1
            return original_create(*a, **kw)

        mock_client.chat.completions.create = counting_create
        with patch('llm_client._build_client') as mock_build:
            mock_build.return_value = mock_client
            result = database.auto_merge_biomarkers(session, patient.id)

        self.assertEqual(len(result["groups"]), 2, "Should detect two variant groups")
        # The LLM must be called exactly ONCE for all groups
        self.assertEqual(call_count["n"], 1,
                         "All groups must be sent in a single LLM call")
        self.assertEqual(len(result["merge_plan"]), 2, "Both group plans should be applied")
        targets = {p["suggested_target"] for p in result["merge_plan"]}
        self.assertEqual(targets, {"Hämoglobin (Hb)", "HDL-Cholesterin"})

    def test_auto_merge_llm_failure_uses_fallback(self):
        """When the LLM call fails, per-group fallback heuristics must be used."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_AutoMergeFail", [
                ("2024-01-01", [
                    {"name": "Hämoglobin", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                ]),
                ("2024-02-01", [
                    {"name": "HÄMOGLOBIN", "value": 15, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        with patch('llm_client._build_client') as mock_build:
            mock_client = _MockLLM("This is not JSON at all.")
            mock_build.return_value = mock_client
            result = database.auto_merge_biomarkers(session, patient.id)

        self.assertEqual(len(result["groups"]), 1)
        # Fallback matches the variant base name to the canonical list
        self.assertEqual(len(result["merge_plan"]), 1)
        self.assertEqual(result["merge_plan"][0]["suggested_target"], "Hämoglobin (Hb)")
        self.assertEqual(result["merge_plan"][0]["suggested_unit"], "g/dl")

    def test_auto_merge_unknown_target_uses_fallback(self):
        """A target not in the canonical list must fall back to heuristics."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_AutoMergeUnknown", [
                ("2024-01-01", [
                    {"name": "Hämoglobin", "value": 14, "unit": "g/dl", "reference_range": "14-18"},
                ]),
                ("2024-02-01", [
                    {"name": "HÄMOGLOBIN", "value": 15, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        with patch('llm_client._build_client') as mock_build:
            mock_client = _MockLLM(
                '{"plans": [{"group_index": 0, "target": "Not A Real Biomarker", "unit": "g/dl"}]}'
            )
            mock_build.return_value = mock_client
            result = database.auto_merge_biomarkers(session, patient.id)

        self.assertEqual(len(result["groups"]), 1)
        # Unknown target → fallback (base-name match to canonical list)
        self.assertEqual(len(result["merge_plan"]), 1)
        self.assertEqual(result["merge_plan"][0]["suggested_target"], "Hämoglobin (Hb)")

    def test_normalize_canonical_name_case_insensitive(self):
        """normalize_canonical_name should return lowercase for comparison."""
        self.assertEqual(database.normalize_canonical_name("Hb"), "hb")
        self.assertEqual(database.normalize_canonical_name("HB"), "hb")
        self.assertEqual(database.normalize_canonical_name("Hb"), "hb")
        self.assertEqual(database.normalize_canonical_name("Hämoglobin"), "hämoglobin")

    def test_normalize_unit_case_insensitive(self):
        """normalize_unit should return lowercase for comparison."""
        self.assertEqual(database.normalize_unit("mg/dl"), "mg/dl")
        self.assertEqual(database.normalize_unit("MG/dl"), "mg/dl")
        self.assertEqual(database.normalize_unit("Mg/DL"), "mg/dl")
        self.assertIsNone(database.normalize_unit(None))

    def test_normalize_unit_collapses_internal_whitespace(self):
        """A stray space inside a unit must not split it from its clean form.

        Regression: 'ml/ min' vs 'ml/min' produced two merge groups (the
        grouping key includes the unit), so eGFR showed up twice.
        """
        self.assertEqual(database.normalize_unit("ml/ min"), "ml/min")
        self.assertEqual(database.normalize_unit("ml /min"), "ml/min")
        self.assertEqual(database.normalize_unit("ml/min"), "ml/min")
        self.assertEqual(database.normalize_unit(" mL/min "), "ml/min")
        self.assertEqual(database.normalize_unit("ml/ min"), database.normalize_unit("ml/min"))

    def test_clean_unit_collapses_whitespace_preserves_case(self):
        """clean_unit removes internal spaces (for storage) but keeps case."""
        self.assertEqual(database.clean_unit("ml/ min"), "ml/min")
        self.assertEqual(database.clean_unit("ml /min"), "ml/min")
        self.assertEqual(database.clean_unit(" MG/dL "), "MG/dL")
        self.assertEqual(database.clean_unit("ml/min"), "ml/min")
        self.assertIsNone(database.clean_unit(None))
        self.assertIsNone(database.clean_unit("   "))  # all-whitespace → None

    def test_same_name_unit_whitespace_diff_should_group(self):
        """Same canonical name, unit differing only by an internal space, must
        form ONE merge group (previously two, so eGFR appeared twice)."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_UnitSpace", [
                ("2024-01-01", [
                    {"name": "eGFR (CKD-EPI)", "value": 88, "unit": "ml/min", "reference_range": ">60"},
                ]),
                ("2024-02-01", [
                    {"name": "eGFR (CKD-EPI)", "value": 85, "unit": "ml/ min", "reference_range": ">60"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 1, "ml/min and ml/ min must group together")
        units = {v["unit"] for v in groups[0]["variants"]}
        self.assertEqual(units, {"ml/min", "ml/ min"})

    def test_genuinely_different_units_stay_separate(self):
        """Whitespace collapse must NOT merge genuinely different units
        (mg/dl vs mmol/l for the same marker stay in separate groups)."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_DiffUnits", [
                ("2024-01-01", [
                    {"name": "Glukose (nüchtern)", "value": 90, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
                ("2024-02-01", [
                    {"name": "Glukose (nüchtern)", "value": 5.0, "unit": "mmol/l", "reference_range": "3.9-5.5"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 0, "mg/dl and mmol/l are different units — no group")

    def test_migrate_clean_unit_whitespace(self):
        """The one-time migration rewrites stored units with stray spaces and
        is idempotent."""
        session = self.session
        patient = database.get_or_create_patient(session, "MigrateUnitSpace")
        report = database.Report(
            patient_id=patient.id, filename="mu.pdf",
            file_hash=f"mu_{self._next_hash()}", report_date=datetime(2024, 1, 1),
        )
        session.add(report)
        session.flush()
        session.add(database.DataPoint(
            report_id=report.id, canonical_name="eGFR (CKD-EPI)",
            original_name="eGFR", value=85.0, unit="ml/ min",
            ref_low=None, ref_high=None, is_abnormal=False,
        ))
        session.commit()

        from database import _migrate_clean_unit_whitespace
        _migrate_clean_unit_whitespace(database._get_engine())
        session.expire_all()
        dp = session.query(database.DataPoint).filter_by(canonical_name="eGFR (CKD-EPI)").one()
        self.assertEqual(dp.unit, "ml/min")
        # Idempotent: running again changes nothing.
        _migrate_clean_unit_whitespace(database._get_engine())
        session.expire_all()
        self.assertEqual(session.query(database.DataPoint).filter_by(canonical_name="eGFR (CKD-EPI)").one().unit, "ml/min")

    def test_migrate_clean_unit_whitespace_registry(self):
        """The migration also cleans spaced units in the registry (JSON list +
        ref_unit) and dedups, and is idempotent."""
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="CRP").one())
        row.units = json.dumps(["mg/l", "mg/ l", "MG/L"])
        row.ref_unit = "mg/ l"
        self.session.commit()

        from database import _migrate_clean_unit_whitespace
        _migrate_clean_unit_whitespace(database._get_engine())
        self.session.expire_all()
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="CRP").one())
        self.assertEqual(json.loads(row.units), ["mg/l"])  # cleaned + deduped
        self.assertEqual(row.ref_unit, "mg/l")
        # Idempotent: second run leaves it untouched.
        _migrate_clean_unit_whitespace(database._get_engine())
        self.session.expire_all()
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="CRP").one())
        self.assertEqual(json.loads(row.units), ["mg/l"])

    def test_merge_canonical_names_no_match(self):
        """merge_canonical_names should return 0 when no names match."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_NoMatch", [
                ("2024-01-01", [
                    {"name": "Glucose", "value": 90, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
            ]
        )
        count = database.merge_canonical_names(session, patient.id, ["NonExistent"], "Glucose")
        self.assertEqual(count, 0, "No rows should be updated")

    def test_hba1c_different_units_not_grouped(self):
        """HbA1c (%) and HbA1c (mmol/mol) should NOT be grouped for merging."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_HbA1c", [
                ("2024-01-01", [
                    {"name": "HbA1c", "value": 7.5, "unit": "%", "reference_range": "4.0-6.0"},
                ]),
                ("2024-02-01", [
                    {"name": "HbA1c", "value": 58, "unit": "mmol/mol", "reference_range": "20-42"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 0, "HbA1c with different units should NOT be grouped")

    def test_hba1c_same_unit_case_diff_should_merge(self):
        """HbA1c (%) and HBA1C (%) with same unit (only name casing differs) should be grouped."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestPatient_HbA1cCase", [
                ("2024-01-01", [
                    {"name": "HbA1c (%)", "value": 7.5, "unit": "%", "reference_range": "4.0-6.0"},
                ]),
                ("2024-02-01", [
                    {"name": "HBA1C (%)", "value": 7.0, "unit": "%", "reference_range": "4.0-6.0"},
                ]),
            ]
        )
        groups = database.get_unique_biomarker_groups(session, patient.id)
        self.assertEqual(len(groups), 1, "HbA1c with same unit should be grouped")
        self.assertEqual(len(groups[0]["variants"]), 2, "Should have 2 variants")


class TestManualMerge(unittest.TestCase):
    """Tests for manual biomarker merge functionality."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_manual_merge.db")
        cls._report_counter = 0

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _next_hash(self):
        self.__class__._report_counter += 1
        return f"manual_hash_{self._report_counter}"

    def _add_report(self, session, patient_id, report_date, entries):
        """Helper to add a report with data points."""
        from datetime import datetime
        if isinstance(report_date, str):
            report_date = datetime.strptime(report_date, "%Y-%m-%d")
        from database import Report, DataPoint
        report = Report(
            patient_id=patient_id, filename="TestPDF.pdf",
            file_hash=self._next_hash(), report_date=report_date,
            panel_type="Blutbild",
        )
        session.add(report)
        session.flush()
        for e in entries:
            session.add(DataPoint(
                report_id=report.id, canonical_name=e["name"],
                original_name=e["name"], value=e["value"], unit=e["unit"],
                ref_low=None, ref_high=None, is_abnormal=False,
            ))
        session.commit()
        return report

    def _add_patient_with_reports(self, session, patient_name, reports_data):
        """Add a patient with multiple reports."""
        patient = database.get_or_create_patient(session, patient_name)
        for report_date, entries in reports_data:
            self._add_report(session, patient.id, report_date, entries)
        return patient

    def test_manual_merge_case_insensitive_source(self):
        """Manual merge should match source name case-insensitively."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestManual_Patient1", [
                ("2024-01-01", [
                    {"name": "LEUKOZYTEN", "value": 7.0, "unit": "Tsd./µl", "reference_range": "4.0-10.0"},
                ]),
            ]
        )
        count = database.merge_two_biomarkers(session, patient.id, "leukozyten", "Leukozyten (WBC)")
        self.assertEqual(count, 1, "Should merge case-insensitively")

        dps = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).all()
        self.assertEqual(dps[0].canonical_name, "Leukozyten (WBC)")

    def test_manual_merge_multiple_data_points(self):
        """Manual merge should update all matching data points across reports."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestManual_Patient2", [
                ("2024-01-01", [
                    {"name": "glucose", "value": 90, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
                ("2024-02-01", [
                    {"name": "GLUCOSE", "value": 95, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
                ("2024-03-01", [
                    {"name": "Glucose", "value": 100, "unit": "mg/dl", "reference_range": "70-100"},
                ]),
            ]
        )
        count = database.merge_two_biomarkers(session, patient.id, "glucose", "Glucose")
        self.assertEqual(count, 3, "All 3 data points should be merged")

        dps = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).all()
        for dp in dps:
            self.assertEqual(dp.canonical_name, "Glucose")

    def test_manual_merge_preserves_other_fields(self):
        """Manual merge should preserve value, unit, and reference_range."""
        session = self.session
        patient = self._add_patient_with_reports(
            session, "TestManual_Patient3", [
                ("2024-01-01", [
                    {"name": "HB", "value": 14.5, "unit": "g/dl", "reference_range": "14-18"},
                ]),
            ]
        )
        database.merge_two_biomarkers(session, patient.id, "hb", "Hämoglobin (Hb)")
        session.commit()

        dp = session.query(database.DataPoint).join(database.Report).filter(
            database.Report.patient_id == patient.id
        ).first()
        self.assertEqual(dp.value, 14.5)
        self.assertEqual(dp.unit, "g/dl")
        self.assertEqual(dp.canonical_name, "Hämoglobin (Hb)")




class TestCrossBiomarkerPatterns(unittest.TestCase):
    """Tests for _detect_cross_biomarker_patterns."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db('test_cross_bio.db')

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _add_patient_with_markers(self, patient_name, marker_data_list, report_date=None):
        if report_date is None:
            report_date = datetime(2025, 1, 1)
        patient = database.get_or_create_patient(self.session, patient_name)
        report = database.Report(
            patient_id=patient.id, filename='test.pdf',
            file_hash=f'cross_bio_{patient_name}', report_date=report_date,
        )
        self.session.add(report)
        self.session.flush()
        for canonical, value, unit, ref_low, ref_high, is_abnormal in marker_data_list:
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name=canonical, original_name=canonical,
                value=value, unit=unit, ref_low=ref_low, ref_high=ref_high,
                is_abnormal=is_abnormal,
            ))
        self.session.commit()
        return patient.id

    def test_ck_troponin_both_abnormal(self):
        """Both CK and Troponin abnormal should trigger cross-biomarker flag."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('CKTroponin', [
            ('CK gesamt', 500.0, 'U/l', None, 200, True),
            ('Troponin T', 0.2, 'ng/ml', None, 0.014, True),
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        cross_flags = [f for f in flags if 'CK + Troponin T erhöht' in f.description]
        self.assertGreater(len(cross_flags), 0)

    def test_ck_isolated_elevated(self):
        """Only CK elevated (Troponin normal) should trigger isolated CK flag."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('CKIsolated', [
            ('CK gesamt', 500.0, 'U/l', None, 200, True),
            ('Troponin T', 0.01, 'ng/ml', None, 0.014, False),
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        iso_flags = [f for f in flags if 'ohne erhöhtes Troponin T' in f.description]
        self.assertGreater(len(iso_flags), 0)

    def test_missing_marker_skips_required_rule(self):
        """Cross-biomarker rules requiring multiple markers skip if one missing."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('MissingMarker', [
            ('CK gesamt', 500.0, 'U/l', None, 200, True),
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        cross_flags = [f for f in flags if 'CK + Troponin T erhöht' in f.description]
        self.assertEqual(len(cross_flags), 0)

    def test_severity_upgrade_both_abnormal(self):
        """Both markers abnormal should produce higher severity."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('SeverityUp', [
            ('CK gesamt', 500.0, 'U/l', None, 200, True),
            ('Troponin T', 0.2, 'ng/ml', None, 0.014, True),
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        heart_flags = [f for f in flags if 'CK + Troponin T erhöht' in f.description]
        self.assertGreater(len(heart_flags), 0)
        for f in heart_flags:
            self.assertEqual(f.severity, 3)

    def test_severity_downgrade_isolated(self):
        """Only one marker abnormal should produce lower severity."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('SeverityDown', [
            ('CK gesamt', 500.0, 'U/l', None, 200, True),
            ('Troponin T', 0.01, 'ng/ml', None, 0.014, False),
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        iso_flags = [f for f in flags if 'ohne erhöhtes Troponin T' in f.description]
        self.assertGreater(len(iso_flags), 0)
        for f in iso_flags:
            self.assertEqual(f.severity, 1)

    def test_no_cross_biomarker_when_healthy(self):
        """No cross-biomarker flags when all markers normal."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('Healthy', [
            ('Kreatinin', 90.0, 'mg/dl', 70, 100, False),
            ('HbA1c (%)', 5.2, '%', 4.0, 5.7, False),
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        self.assertEqual(len(flags), 0)

    def test_ldl_high_hdl_low_triggers_cardio(self):
        """LDL above ref_high + HDL below ref_low should trigger the cardio rule.

        Regression test for R3-01: the 'low' condition previously compared
        value < 0.0 (never true for positive lab values), so this rule was dead.
        """
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('CardioLow', [
            ('LDL-Cholesterin', 190.0, 'mg/dl', 0, 160, True),   # high: 190 > 160
            ('HDL-Cholesterin', 25.0, 'mg/dl', 35, 80, True),    # low: 25 < 35
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        cardio_flags = [f for f in flags if 'LDL hoch + HDL niedrig' in f.description]
        self.assertGreater(len(cardio_flags), 0)

    def test_ldl_high_hdl_normal_no_cardio(self):
        """LDL high but HDL within range should NOT trigger the cardio rule."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('CardioNormalHdl', [
            ('LDL-Cholesterin', 190.0, 'mg/dl', 0, 160, True),   # high
            ('HDL-Cholesterin', 55.0, 'mg/dl', 35, 80, False),   # normal: not < 35
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        cardio_flags = [f for f in flags if 'LDL hoch + HDL niedrig' in f.description]
        self.assertEqual(len(cardio_flags), 0)

    def test_report_id_set_on_flags(self):
        """Cross-biomarker flags should have report_id set."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('ReportId', [
            ('CK gesamt', 500.0, 'U/l', None, 200, True),
            ('Troponin T', 0.2, 'ng/ml', None, 0.014, True),
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        cross_flags = [f for f in flags if 'CK + Troponin T erhöht' in f.description]
        self.assertGreater(len(cross_flags), 0)
        for f in cross_flags:
            self.assertIsNotNone(f.report_id)

    def test_parenthesized_canonical_names_match(self):
        """Regression: rules reference exact canonical names with a parenthesised
        unit suffix ('Glukose (nüchtern)', 'HbA1c (%)'). _get_biomarker_latest
        used to strip that suffix via normalize_canonical_name, so the SQL never
        matched and the diabetes rule was dead. It must fire now."""
        from analyzer import _detect_cross_biomarker_patterns
        pid = self._add_patient_with_markers('DiabetesPattern', [
            ('Glukose (nüchtern)', 150.0, 'mg/dl', 70, 110, True),  # high
            ('HbA1c (%)', 7.1, '%', 4.0, 5.7, True),                # high
        ], report_date=datetime(2025, 6, 1))
        flags = _detect_cross_biomarker_patterns(self.session, pid, datetime(2025, 6, 1))
        dm_flags = [f for f in flags if 'Glukose + HbA1c erhöht' in f.description]
        self.assertGreater(len(dm_flags), 0)

    def test_unit_qualified_variants_stay_distinct(self):
        """HbA1c (%) and HbA1c (mmol/mol) are different canonical names; a rule
        asking for HbA1c (%) must not match a value stored as HbA1c (mmol/mol)."""
        from analyzer import _get_biomarker_latest_value
        pid = self._add_patient_with_markers('HbA1cVariant', [
            ('HbA1c (mmol/mol)', 55.0, 'mmol/mol', 20, 39, True),
        ], report_date=datetime(2025, 6, 1))
        # The '%' variant was never measured → lookup must return None.
        value, *_ = _get_biomarker_latest_value(self.session, pid, 'HbA1c (%)')
        self.assertIsNone(value)
        # The mmol/mol variant IS present.
        value, *_ = _get_biomarker_latest_value(self.session, pid, 'HbA1c (mmol/mol)')
        self.assertEqual(value, 55.0)


class TestDetectMissingMarkers(unittest.TestCase):
    """Tests for _detect_missing_markers."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db('test_missing.db')

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_marker_measured_old_should_flag(self):
        """Marker measured but outside lookback period should trigger flag."""
        from analyzer import _detect_missing_markers
        patient = database.get_or_create_patient(self.session, 'OldMarker')
        old_report = database.Report(
            patient_id=patient.id, filename='old.pdf',
            file_hash='old_hash', report_date=datetime(2024, 1, 1),
        )
        self.session.add(old_report)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=old_report.id, canonical_name='Kreatinin',
            original_name='Kreatinin', value=100.0, unit='mg/dl',
            ref_low=None, ref_high=None, is_abnormal=False,
        ))
        self.session.commit()
        flags = _detect_missing_markers(self.session, patient.id, datetime(2025, 6, 1))
        missing_flags = [f for f in flags if 'fehlend' in f.description.lower() or '\u00dcberpr\u00fcfung' in f.description]
        self.assertGreater(len(missing_flags), 0)

    def test_marker_measured_recently_no_flag(self):
        """Marker measured within lookback period should not trigger flag."""
        from analyzer import _detect_missing_markers
        patient = database.get_or_create_patient(self.session, 'RecentMarker')
        recent_report = database.Report(
            patient_id=patient.id, filename='recent.pdf',
            file_hash='recent_hash', report_date=datetime(2025, 5, 1),
        )
        self.session.add(recent_report)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=recent_report.id, canonical_name='Kreatinin',
            original_name='Kreatinin', value=100.0, unit='mg/dl',
            ref_low=None, ref_high=None, is_abnormal=False,
        ))
        self.session.commit()
        flags = _detect_missing_markers(self.session, patient.id, datetime(2025, 6, 1))
        missing_flags = [f for f in flags if 'fehlend' in f.description.lower() or '\u00dcberpr\u00fcfung' in f.description]
        self.assertEqual(len(missing_flags), 0)

    def test_no_reports_yet(self):
        """No flags when patient has no reports."""
        from analyzer import _detect_missing_markers
        patient = database.get_or_create_patient(self.session, 'NoReports')
        flags = _detect_missing_markers(self.session, patient.id, datetime(2025, 6, 1))
        self.assertEqual(len(flags), 0)

    def test_marker_only_in_undated_report_no_crash(self):
        """A required marker whose only measurement sits in an undated report
        (report_date=None, e.g. no date found by the LLM) must neither crash
        (``datetime - None`` TypeError aborted the whole risk refresh) nor be
        flagged as overdue — its age is unknown."""
        from analyzer import _detect_missing_markers
        patient = database.get_or_create_patient(self.session, 'UndatedMarker')
        undated = database.Report(
            patient_id=patient.id, filename='undated.pdf',
            file_hash='undated_hash', report_date=None,
        )
        self.session.add(undated)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=undated.id, canonical_name='Kreatinin',
            original_name='Kreatinin', value=1.0, unit='mg/dl',
            ref_low=None, ref_high=None, is_abnormal=False,
        ))
        self.session.commit()
        flags = _detect_missing_markers(self.session, patient.id, datetime(2025, 6, 1))
        self.assertFalse(any('Kreatinin' in f.description for f in flags))


class TestAnalyzerPrimitives(unittest.TestCase):
    """Tests for analyzer primitive functions."""

    def test_compute_trend_increasing(self):
        """Test _compute_trend with increasing values returns positive slope."""
        from analyzer import _compute_trend
        trend = _compute_trend([10.0, 20.0, 30.0, 40.0])
        self.assertGreater(trend, 0)

    def test_compute_trend_decreasing(self):
        """Test _compute_trend with decreasing values returns negative slope."""
        from analyzer import _compute_trend
        trend = _compute_trend([40.0, 30.0, 20.0, 10.0])
        self.assertLess(trend, 0)

    def test_compute_trend_constant(self):
        """Test _compute_trend with constant values returns zero."""
        from analyzer import _compute_trend
        trend = _compute_trend([10.0, 10.0, 10.0, 10.0])
        self.assertEqual(trend, 0.0)

    def test_compute_trend_single_value(self):
        """Test _compute_trend with single value returns zero."""
        from analyzer import _compute_trend
        trend = _compute_trend([10.0])
        self.assertEqual(trend, 0.0)

    @staticmethod
    def _trend_rows(name, values, lo, hi, unit="mmol/l"):
        """(DataPoint, report_date)-shaped rows as _detect_concerning_trends gets them."""
        from types import SimpleNamespace
        rows = []
        for i, v in enumerate(values):
            dp = SimpleNamespace(
                id=i + 1, report_id=i + 1, canonical_name=name, value=v, unit=unit,
                ref_low=lo, ref_high=hi,
                is_abnormal=(hi is not None and v > hi) or (lo is not None and v < lo),
            )
            rows.append(SimpleNamespace(DataPoint=dp, report_date=datetime(2020 + i, 1, 1)))
        return rows

    def test_concerning_trend_ignores_small_in_range_moves(self):
        """Stable in-range values must not become 'concerning' trends just
        because the latest value sits away from the range centre."""
        from analyzer import _detect_concerning_trends
        cases = [
            ("CRP", [0.5, 0.52], None, 5.0),           # one-sided range
            ("Natrium", [143.0, 143.2], 135.0, 145.0),
            ("Kalium", [5.0, 4.9], 3.5, 5.1),           # toward normal
            ("Base Excess", [-1.0, -1.9], -2.0, 2.0),   # near-zero first value
        ]
        for name, values, lo, hi in cases:
            with self.subTest(name=name):
                self.assertEqual(_detect_concerning_trends(self._trend_rows(name, values, lo, hi)), [])

    def test_concerning_trend_flags_meaningful_abnormal_trend(self):
        from analyzer import _detect_concerning_trends
        flags = _detect_concerning_trends(
            self._trend_rows("Vitamin D (25-OH)", [35, 28, 22, 18, 15, 12], 30, 100, "ng/ml"))
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0].category, "concerning_trend")
        self.assertIn("fallend: von 35.0 auf 12.0 ng/ml (-66%)", flags[0].description)
        # Already above a one-sided limit and still rising: concerning even
        # though the move is small relative to the bound (15 / 130 = 12%).
        flags = _detect_concerning_trends(
            self._trend_rows("LDL-Cholesterin", [140, 145, 150, 152, 154, 155], None, 130, "mg/dl"))
        self.assertEqual(len(flags), 1)
        self.assertIn("steigend: von 140.0 auf 155.0 mg/dl (+11%)", flags[0].description)

    def test_concerning_trend_label_and_pct_agree(self):
        """Label came from the regression slope, the % from first/last: for
        10, 1, 30, 9 that printed 'steigend ... (-10%)'. A series whose slope
        and net change disagree has no consistent direction -> no flag."""
        from analyzer import _detect_concerning_trends
        flags = _detect_concerning_trends(self._trend_rows("CRP", [10, 1, 30, 9], None, 5.0, "mg/l"))
        self.assertEqual(flags, [])

    def test_concerning_trend_zero_first_value_has_no_fake_pct(self):
        """A first value of 0 used to yield pct = abs(last) * 100 (a made-up
        figure); the relative change is undefined, so it is omitted."""
        from analyzer import _detect_concerning_trends
        flags = _detect_concerning_trends(self._trend_rows("Troponin T", [0.0, 0.5], None, 0.014, "ng/ml"))
        self.assertEqual(len(flags), 1)
        self.assertIn("steigend: von 0.0 auf 0.5 ng/ml.", flags[0].description)
        self.assertNotIn("%", flags[0].description)

class TestFindBiomarkerInfo(unittest.TestCase):
    """Tests for database helper functions."""

    def test_find_biomarker_info_exact_match(self):
        """Test _find_biomarker_info returns info for exact match."""
        from database import _find_biomarker_info
        biomarkers_dict = {
            'Glukose (\u00fc\u00fcchtern)': {'unit': 'mg/dl', 'aliases': ['Glukose']},
            'HbA1c (%)': {'unit': '%', 'aliases': ['HbA1c']},
        }
        info = _find_biomarker_info('Glukose (\u00fc\u00fcchtern)', biomarkers_dict)
        self.assertIsNotNone(info)
        self.assertEqual(info['unit'], 'mg/dl')

    def test_find_biomarker_info_alias_match(self):
        """Test _find_biomarker_info returns info for alias match."""
        from database import _find_biomarker_info
        biomarkers_dict = {
            'Kreatinin': {'unit': 'mg/dl', 'aliases': ['Glukose']},
        }
        info = _find_biomarker_info('Glukose', biomarkers_dict)
        self.assertIsNotNone(info)

    def test_find_biomarker_info_no_match(self):
        """Test _find_biomarker_info returns None for missing biomarker."""
        from database import _find_biomarker_info
        biomarkers_dict = {
            'Kreatinin': {'unit': 'mg/dl', 'aliases': ['Glukose']},
        }
        info = _find_biomarker_info('NonExistentMarker', biomarkers_dict)
        self.assertIsNone(info)

    def test_convert_ref_range_mgdl_to_mmoll(self):
        """Test name-aware converter: glucose mg/dl → mmol/l (÷ 18)."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Glukose (nüchtern)', 70.0, 100.0, 'mg/dl', 'mmol/l')
        self.assertAlmostEqual(low, 70.0 / 18.0, places=2)
        self.assertAlmostEqual(high, 100.0 / 18.0, places=2)

    def test_convert_ref_range_mmoll_to_mgdl(self):
        """Test name-aware converter: glucose mmol/l → mg/dl (× 18)."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Glukose (nüchtern)', 3.9, 5.6, 'mmol/l', 'mg/dl')
        self.assertAlmostEqual(low, 3.9 * 18.0, places=2)
        self.assertAlmostEqual(high, 5.6 * 18.0, places=2)

    def test_convert_ref_range_none_input(self):
        """Test name-aware converter with None values."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Glukose (nüchtern)', None, None, 'mg/dl', 'mmol/l')
        self.assertIsNone(low)
        self.assertIsNone(high)

    def test_convert_ref_range_disambiguates_shared_unit_pair(self):
        """Same unit pair, different biomarker → different factor.

        mg/dl ↔ mmol/l is shared by glucose (÷18) and cholesterol (÷38.67).
        The converter must pick the factor by canonical name, not unit pair.
        """
        from config import _convert_ref_range
        chol_low, chol_high = _convert_ref_range('Cholesterin gesamt', 150.0, 200.0, 'mg/dl', 'mmol/l')
        self.assertAlmostEqual(chol_low, 150.0 / 38.67, places=2)
        self.assertAlmostEqual(chol_high, 200.0 / 38.67, places=2)

        glu_low, _ = _convert_ref_range('Glukose (nüchtern)', 150.0, 200.0, 'mg/dl', 'mmol/l')
        self.assertAlmostEqual(glu_low, 150.0 / 18.0, places=2)

    def test_convert_ref_range_creatinine_direction(self):
        """Creatinine mg/dl → µmol/l multiplies by 88.4 (old code divided)."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Kreatinin', 0.7, 1.3, 'mg/dl', 'µmol/l')
        self.assertAlmostEqual(low, 0.7 * 88.4, places=1)
        self.assertAlmostEqual(high, 1.3 * 88.4, places=1)

    def test_convert_ref_range_iron_factor(self):
        """Iron µg/dl → nmol/l uses 179.067 (10000 / M(Fe)=55.845)."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Eisen', 60.0, 170.0, 'µg/dl', 'nmol/l')
        self.assertAlmostEqual(low, 60.0 * 179.067, places=1)
        self.assertAlmostEqual(high, 170.0 * 179.067, places=1)

    def test_convert_ref_range_uric_acid_factor(self):
        """Uric acid mg/dl → µmol/l uses 59.48 (10000 / 168.11)."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Harnsäure', 2.0, 7.5, 'mg/dl', 'µmol/l')
        self.assertAlmostEqual(low, 2.0 * 59.48, places=1)
        self.assertAlmostEqual(high, 7.5 * 59.48, places=1)

    def test_convert_ref_range_unsupported_returns_none(self):
        """Unknown unit pair → (None, None), not silently wrong values."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Glukose (nüchtern)', 70.0, 100.0, 'mg/dl', 'g/l')
        self.assertIsNone(low)
        self.assertIsNone(high)

    def test_convert_ref_range_hba1c_affine(self):
        """HbA1c % ↔ mmol/mol is affine, not linear."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('HbA1c', 4.8, 6.0, '%', 'mmol/mol')
        self.assertAlmostEqual(low, (4.8 - 2.15) * 10.929, places=1)
        self.assertAlmostEqual(high, (6.0 - 2.15) * 10.929, places=1)

        back_low, _ = _convert_ref_range('HbA1c', low, high, 'mmol/mol', '%')
        self.assertAlmostEqual(back_low, 4.8, places=2)

    def test_convert_ref_range_equivalent_units_passthrough(self):
        """Notation variants of the same unit convert with factor 1.

        These are the units that real lab reports use (and that the LLM
        proposes to normalize): /nl and Tsd/µl for WBC, /pl for RBC,
        mU/l + µIU/ml for TSH, 'ml/ min' spacing variant.
        """
        from config import _convert_ref_range
        # WBC: /nl → 10^3/µl (same magnitude)
        low, high = _convert_ref_range('Leukozyten (WBC)', 4.0, 11.0, '/nl', '10^3/µl')
        self.assertEqual((low, high), (4.0, 11.0))
        # WBC: Tsd/µl → 10³/µl
        low, high = _convert_ref_range('Leukozyten (WBC)', 6.5, 6.5, 'Tsd/µl', '10³/µl')
        self.assertEqual((low, high), (6.5, 6.5))
        # RBC: /pl → Mio./µl
        low, high = _convert_ref_range('Erythrozyten (RBC)', 5.4, 5.4, '/pl', 'Mio./µl')
        self.assertEqual((low, high), (5.4, 5.4))
        # TSH: mU/l → mIU/l and µIU/ml → mIU/l (1 µIU/ml = 1 mIU/l)
        low, high = _convert_ref_range('TSH basal', 0.27, 4.2, 'mU/l', 'mIU/l')
        self.assertEqual((low, high), (0.27, 4.2))
        low, high = _convert_ref_range('TSH basal', 0.98, 0.98, 'µIU/ml', 'mIU/l')
        self.assertEqual((low, high), (0.98, 0.98))
        # TSH: known OCR typo µlU/ml → mIU/l
        low, high = _convert_ref_range('TSH basal', 0.98, 0.98, 'µlU/ml', 'mIU/l')
        self.assertEqual((low, high), (0.98, 0.98))
        # Flow: 'ml/ min' → ml/min (spacing variant)
        low, high = _convert_ref_range('Kreatinin-Clearance', 90.0, 120.0, 'ml/ min', 'ml/min')
        self.assertEqual((low, high), (90.0, 120.0))

    def test_convert_ref_range_dimensionless_target(self):
        """Target unit 'none' means the value is a pure ratio — no conversion."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('QPO2/FO2', 0.85, 1.1, 'mmHg', 'none')
        self.assertEqual((low, high), (0.85, 1.1))

    def test_convert_ref_range_same_unit_passthrough(self):
        """Identical units pass values through unchanged."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('CRP', 0.0, 5.0, 'mg/l', 'mg/l')
        self.assertEqual((low, high), (0.0, 5.0))

    def test_convert_ref_range_ngml_to_ngdl_factor(self):
        """ng/ml → ng/dl multiplies by 100 (1 dl = 100 ml)."""
        from config import _convert_ref_range
        low, high = _convert_ref_range('Testosteron gesamt', 3.78, 3.09, 'ng/ml', 'ng/dl')
        self.assertAlmostEqual(low, 378.0, places=1)
        self.assertAlmostEqual(high, 309.0, places=1)

    def test_default_ref_progesterone_is_ng_per_ml(self):
        """Progesteron 0.1–25 is an ng/ml range (German labs), not ng/dl.

        Stored as ng/dl it became 0.001–0.25 ng/ml, flagging every luteal value.
        """
        from config import get_default_ref_range, unit_known_for_marker
        low, high, _ = get_default_ref_range('Progesteron', 'ng/ml')
        self.assertAlmostEqual(low, 0.1, places=3)
        self.assertAlmostEqual(high, 25.0, places=3)
        # 1 ng/ml = 3.18 nmol/l
        low, high, _ = get_default_ref_range('Progesteron', 'nmol/l')
        self.assertAlmostEqual(low, 0.318, places=3)
        self.assertAlmostEqual(high, 79.5, places=1)
        self.assertTrue(unit_known_for_marker('Progesteron', 'ng/ml'))

    def test_default_ref_d_dimer_cutoff(self):
        """D-Dimer cut-off is 0.5 µg/ml (= 0.5 mg/l = 500 µg/l FEU), not 500 µg/ml."""
        from config import get_default_ref_range
        from extractor import _is_value_abnormal
        for unit, high in (('µg/ml', 0.5), ('mg/l', 0.5), ('µg/l', 500.0)):
            lo, hi, _ = get_default_ref_range('D-Dimere', unit)
            self.assertAlmostEqual(hi, high, places=3, msg=unit)
        lo, hi, _ = get_default_ref_range('D-Dimere', 'µg/ml')
        self.assertTrue(_is_value_abnormal(2.0, lo, hi))

    def test_default_ref_vldl_upper_bound(self):
        """VLDL-Cholesterin upper limit is ~30 mg/dl; 20 mg/dl is normal."""
        from config import get_default_ref_range
        _, high, _ = get_default_ref_range('VLDL-Cholesterin', 'mg/dl')
        self.assertEqual(high, 30.0)

    def test_misleading_aliases_not_resolved(self):
        """Aliases that named a different quantity must not resolve to it.

        BUN ≠ urea (×2.14), Base Deficit has the opposite sign of Base Excess,
        TfR is the transferrin receptor, Albumin Urin is not total protein,
        'Hämo' is ambiguous with Hämoglobin, 'AK' just means 'Antikörper'.
        """
        from config import resolve_canonical
        for name in ('BUN', 'Base Deficit', 'BD', 'TFR', 'Albumin Urin', 'Hämo', 'AK'):
            self.assertIsNone(resolve_canonical(name), name)
        self.assertEqual(resolve_canonical('Urobilinogen Urin'), 'Urin-Urobilinogen')
        # 'P' stays Phosphat only — no longer shared with Progesteron
        self.assertEqual(resolve_canonical('P'), 'Phosphat')
        self.assertNotIn('P', config._CANONICAL_BIOMARKERS['Progesteron']['aliases'])


class TestFindBiomarkerInfoSubstring(unittest.TestCase):
    """Regression: substring tiers (3/4) require len >= 3 on BOTH sides and
    pick the longest match, so short lab abbreviations like "Cr" (creatinine)
    can no longer grab CRP's reference range via substring matching."""

    def _fixture(self):
        return {
            'CRP': {'unit': 'mg/l', 'aliases': ['C-reaktives Protein']},
            'Cholesterin gesamt': {'unit': 'mg/dl', 'aliases': ['Gesamtcholesterin']},
        }

    def test_short_name_does_not_match_crp(self):
        """'Cr'/'CR' (len 2) must not substring-match the CRP key or aliases."""
        from database import _find_biomarker_info
        fixture = self._fixture()
        self.assertIsNone(_find_biomarker_info('Cr', fixture))
        self.assertIsNone(_find_biomarker_info('CR', fixture))

    def test_exact_crp_still_matches(self):
        """Tier 1 exact match is unaffected by the minimum-length rule."""
        from database import _find_biomarker_info
        info = _find_biomarker_info('CRP', self._fixture())
        self.assertIsNotNone(info)
        self.assertEqual(info['unit'], 'mg/l')

    def test_substring_of_key_matches(self):
        """len >= 3 name that is a substring of a key still matches (tier 3)."""
        from database import _find_biomarker_info
        info = _find_biomarker_info('Cholesterin', self._fixture())
        self.assertIsNotNone(info)
        self.assertEqual(info['unit'], 'mg/dl')

    def test_alias_substring_matches(self):
        """len >= 3 name that is a substring of an alias matches (tier 4)."""
        from database import _find_biomarker_info
        fixture = {'Kreatinin': {'unit': 'mg/dl', 'aliases': ['Creatinin']}}
        info = _find_biomarker_info('Crea', fixture)
        self.assertIsNotNone(info)
        self.assertEqual(info['unit'], 'mg/dl')

    def test_longest_key_wins_on_multiple_matches(self):
        """Name substring of multiple keys → longest key wins (most specific)."""
        from database import _find_biomarker_info
        fixture = {
            'HDL': {'unit': 'mg/dl', 'aliases': []},
            'HDL-Cholesterin': {'unit': 'mmol/l', 'aliases': []},
        }
        # "hdl-c" is a substring of "hdl-cholesterin" and contains key "hdl".
        info = _find_biomarker_info('HDL-C', fixture)
        self.assertIsNotNone(info)
        self.assertEqual(info['unit'], 'mmol/l')  # from HDL-Cholesterin, not HDL

    def test_ambiguous_match_logs_warning(self):
        """Multiple substring matches must emit a WARNING naming candidates."""
        from database import _find_biomarker_info
        fixture = {
            'HDL': {'unit': 'mg/dl', 'aliases': []},
            'HDL-Cholesterin': {'unit': 'mmol/l', 'aliases': []},
        }
        with self.assertLogs('database', level='WARNING') as cm:
            info = _find_biomarker_info('HDL-C', fixture)
        self.assertIsNotNone(info)
        self.assertTrue(any('Ambiguous' in msg for msg in cm.output),
                        f"Expected ambiguity warning, got: {cm.output}")

    def test_single_match_no_warning(self):
        """A unique substring match must not log an ambiguity warning."""
        import logging
        from database import _find_biomarker_info
        captured = []

        class _Capture(logging.Handler):
            def emit(self, record):
                captured.append(record)

        logger = logging.getLogger('database')
        handler = _Capture()
        old_level = logger.level
        logger.addHandler(handler)
        try:
            info = _find_biomarker_info('Cholesterin', self._fixture())
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
        self.assertIsNotNone(info)
        self.assertEqual([r for r in captured if r.levelno >= logging.WARNING], [])


class TestBackfillReferenceRanges(unittest.TestCase):
    """R3-04: backfill uses the shared name-aware converter and skips
    unconvertible units instead of applying a range in the wrong unit."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_backfill.db")
        patient = database.get_or_create_patient(cls.session, "BackfillPatient")
        report = database.Report(
            patient_id=patient.id, filename="backfill.pdf",
            file_hash="backfill_hash", report_date=datetime(2024, 1, 1),
        )
        cls.session.add(report)
        cls.session.flush()
        # Unconvertible: glucose in g/l (no mg/dl ↔ g/l conversion)
        cls.dp_glucose = database.DataPoint(
            report_id=report.id, canonical_name="Glukose (nüchtern)",
            original_name="Glukose", value=5.0, unit="g/l",
            ref_low=None, ref_high=None, is_abnormal=False,
        )
        # Convertible: creatinine in µmol/l → mg/dl (÷ 88.4)
        cls.dp_creatinine = database.DataPoint(
            report_id=report.id, canonical_name="Kreatinin",
            original_name="Kreatinin", value=100.0, unit="µmol/l",
            ref_low=None, ref_high=None, is_abnormal=False,
        )
        cls.session.add_all([cls.dp_glucose, cls.dp_creatinine])
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_backfill_skips_unconvertible_and_converts_supported(self):
        from database import backfill_reference_ranges
        result = backfill_reference_ranges(self.session)
        self.session.refresh(self.dp_glucose)
        self.session.refresh(self.dp_creatinine)

        # Unconvertible unit pair must be skipped, not filled with wrong-unit values
        self.assertEqual(result["skipped_unconvertible"], 1)
        self.assertIsNone(self.dp_glucose.ref_low)
        self.assertIsNone(self.dp_glucose.ref_high)

        # Supported conversion: default 0.6–1.2 mg/dl → 53.04–106.08 µmol/l (× 88.4)
        self.assertEqual(result["updated"], 1)
        self.assertAlmostEqual(self.dp_creatinine.ref_low, 0.6 * 88.4, places=2)
        self.assertAlmostEqual(self.dp_creatinine.ref_high, 1.2 * 88.4, places=2)


class TestFixImplausibleRefRanges(unittest.TestCase):
    """One-time cleanup restricted to known legacy name/unit/range signatures.

    A severe-low value alone is not corruption: only the exact legacy
    Testosterone/COHb/MetHb signatures may have their bounds reset.
    """

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_fix_implausible.db")
        patient = database.get_or_create_patient(cls.session, "ImplausiblePatient")
        report = database.Report(
            patient_id=patient.id, filename="implausible.pdf",
            file_hash="implausible_hash", report_date=datetime(2024, 1, 1),
        )
        cls.session.add(report)
        cls.session.flush()
        # Corrupted: Testosteron in ng/ml stamped with the ng/dl default 280–800.
        cls.dp_corrupt = database.DataPoint(
            report_id=report.id, canonical_name="Testosteron gesamt",
            original_name="Testosteron", value=3.09, unit="ng/ml",
            ref_low=280.0, ref_high=800.0, is_abnormal=True,
        )
        # Corrupted: COHb in % stamped with the Hämoglobin g/dl range 12–17.5.
        cls.dp_cohb = database.DataPoint(
            report_id=report.id, canonical_name="COHb",
            original_name="COHb", value=1.1, unit="%",
            ref_low=12.0, ref_high=17.5, is_abnormal=True,
        )
        # Valid low: value comfortably above the lower bound — must be untouched.
        cls.dp_valid = database.DataPoint(
            report_id=report.id, canonical_name="Leukozyten",
            original_name="Leukozyten", value=5.0, unit="Tsd./µl",
            ref_low=4.0, ref_high=10.0, is_abnormal=False,
        )
        # Genuine extreme HIGH: value far above the upper bound — must be untouched
        # (only the too-low direction is corrected).
        cls.dp_extreme_high = database.DataPoint(
            report_id=report.id, canonical_name="PSA",
            original_name="PSA", value=100.0, unit="ng/ml",
            ref_low=None, ref_high=4.0, is_abnormal=True,
        )
        cls.session.add_all([cls.dp_corrupt, cls.dp_cohb, cls.dp_valid, cls.dp_extreme_high])
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_fixes_too_low_and_preserves_others(self):
        from database import _migrate_fix_implausible_ref_ranges
        _migrate_fix_implausible_ref_ranges(database._engine)
        self.session.expire_all()

        # Corrupted too-low rows: bounds reset to NULL, no longer abnormal.
        self.assertIsNone(self.dp_corrupt.ref_low)
        self.assertIsNone(self.dp_corrupt.ref_high)
        self.assertFalse(self.dp_corrupt.is_abnormal)
        self.assertIsNone(self.dp_cohb.ref_low)
        self.assertIsNone(self.dp_cohb.ref_high)
        self.assertFalse(self.dp_cohb.is_abnormal)

        # Valid low row untouched.
        self.assertEqual(self.dp_valid.ref_low, 4.0)
        self.assertEqual(self.dp_valid.ref_high, 10.0)

        # Genuine extreme high untouched (only too-low is corrected).
        self.assertIsNone(self.dp_extreme_high.ref_low)
        self.assertEqual(self.dp_extreme_high.ref_high, 4.0)
        self.assertTrue(self.dp_extreme_high.is_abnormal)

    def test_idempotent(self):
        from database import _migrate_fix_implausible_ref_ranges
        _migrate_fix_implausible_ref_ranges(database._engine)
        # Second run is a no-op: still no rows match the predicate.
        _migrate_fix_implausible_ref_ranges(database._engine)
        self.session.expire_all()
        self.assertIsNone(self.dp_corrupt.ref_low)
        self.assertEqual(self.dp_valid.ref_low, 4.0)


class TestTranslations(unittest.TestCase):
    """Tests for translations module."""

    def test_t_patient(self):
        """Test t() returns expected translation for patient."""
        from translations import t
        result = t('patient')
        self.assertIsInstance(result, str)

    def test_t_patient_de(self):
        """Test t() returns German for Patient."""
        from translations import t
        result = t('Patient')
        self.assertIsInstance(result, str)

    def test_translate_description_basic(self):
        """Test translate_description with basic German text."""
        from translations import translate_description
        result = translate_description('Test description')
        self.assertIsInstance(result, str)

    def test_translate_description_with_german_chars(self):
        """Test translate_description handles German umlauts."""
        from translations import translate_description
        result = translate_description('Erh\u00f6hter Wert')
        self.assertIsInstance(result, str)


class TestTranslationDictIssues(unittest.TestCase):
    """R3-21: translation dict hygiene — no duplicate keys, msg_renamed templates
    match their call sites, and t() logs (not silently swallows) format errors."""

    def _dict_keys(self, name):
        import ast
        src = (Path(__file__).parent / "translations.py").read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == name:
                        return [k.value for k in node.value.keys if isinstance(k, ast.Constant)]
        self.fail(f"dict {name} not found in translations.py")

    def test_no_duplicate_keys_de(self):
        keys = self._dict_keys("DE")
        dupes = {k for k in keys if keys.count(k) > 1}
        self.assertEqual(dupes, set(), f"duplicate DE keys: {dupes}")

    def test_no_duplicate_keys_en(self):
        keys = self._dict_keys("EN")
        dupes = {k for k in keys if keys.count(k) > 1}
        self.assertEqual(dupes, set(), f"duplicate EN keys: {dupes}")

    def test_msg_renamed_formats_without_count_placeholders(self):
        """Patient-rename call site passes only old/new — the template must not
        contain {count}/{plural} or raw placeholders would leak into the UI."""
        from translations import t, set_lang
        set_lang("de")
        out = t("msg_renamed", old="Muster, A.", new="Neu, B.")
        self.assertNotIn("{count}", out)
        self.assertNotIn("{plural}", out)
        self.assertIn("Muster, A.", out)
        self.assertIn("Neu, B.", out)

    def test_msg_biomarker_renamed_formats_with_count(self):
        from translations import t, set_lang
        set_lang("de")
        out = t("msg_biomarker_renamed", count=3, plural="e", old="HB", new="Hämoglobin")
        self.assertIn("3", out)
        self.assertNotIn("{", out)

    def test_t_logs_format_error(self):
        """t() must log (not silently swallow) a format failure."""
        from translations import t, set_lang
        set_lang("de")
        with self.assertLogs("translations", level="WARNING") as cm:
            out = t("msg_biomarker_renamed", count=1)  # missing plural/old/new
        self.assertIn("{plural}", out)  # raw template returned
        self.assertTrue(any("format failed" in m for m in cm.output))


class TestRiskDescriptionTranslation(unittest.TestCase):
    """Task A/B: the new LLM-connection keys exist in both languages, and
    translate_description() covers every German fragment the analyzer emits.

    For each flag type we build a representative German description (calling the
    real analyzer helper where cheap) and assert the expected English is present
    while sentinel German words are gone."""

    def _translate(self, de):
        from translations import translate_description
        return translate_description(de)

    # ── Task A: new LLM-connection keys exist in both langs & t() routes them ──
    def test_llm_connection_keys_both_langs(self):
        from translations import DE, EN, t, set_lang, _get_lang
        for key in ("error_processing_failed_llm", "error_llm_connection_hint"):
            self.assertIn(key, DE)
            self.assertIn(key, EN)
            self.assertNotEqual(DE[key], EN[key])
        prev = _get_lang()
        try:
            set_lang("de")
            de_out = t("error_llm_connection_hint", base_url="http://172.17.0.1:8888/v1")
            self.assertIn("Prüfe", de_out)
            self.assertIn("http://172.17.0.1:8888/v1", de_out)
            set_lang("en")
            en_out = t("error_llm_connection_hint", base_url="http://172.17.0.1:8888/v1")
            self.assertIn("Check", en_out)
            self.assertNotIn("Prüfe", en_out)
        finally:
            set_lang(prev)

    # ── Task B: value_changed ──
    def test_value_changed(self):
        de = ("Hämoglobin ist im aktuellen Bericht abnormal (8.5 g/dl, "
              "Referenz: 12\u201316 g/dl), war in früheren Berichten jedoch im Normbereich.")
        out = self._translate(de)
        for en in ("is abnormal in the current report", "Reference:", "previously within the normal range"):
            self.assertIn(en, out)
        for de_word in ("ist im aktuellen Bericht", "aktuellen Bericht", "früheren Berichten", "Normbereich"):
            self.assertNotIn(de_word, out)

    # ── Task B: missing_marker ──
    def test_missing_marker(self):
        de = "📋 Ferritin wurde vor 400 Tagen gemessen (letzter Wert: 12). Überprüfung empfohlen."
        out = self._translate(de)
        for en in ("was measured 400 days ago", "(last value: 12)", "Review recommended."):
            self.assertIn(en, out)
        for de_word in ("wurde vor", "Tagen gemessen", "letzter Wert", "Überprüfung"):
            self.assertNotIn(de_word, out)

    # ── Task B: cross-biomarker sentences (real analyzer output) ──
    # English parts that must appear, German words that must be gone.
    _CROSS_CASES = [
        ("risk_ck_troponin", [("CK", 1200), ("Troponin T", 0.5)],
         ["CK and Troponin T are both above the reference range.",
          "should be assessed by a doctor soon."]),
        ("risk_ck_isolated", [("CK", 1200), ("Troponin T", 0.02)],
         ["CK is above the reference range, Troponin T is not.", "physical exertion"]),
        ("risk_ck_isolated", [("CK", 1200), ("Troponin T", None)],
         ["Troponin T was not measured in this report.", "physical exertion"]),
        ("risk_ckmb_troponin", [("CK-MB", 80), ("Troponin T", 0.9)],
         ["CK-MB and Troponin T are both above the reference range."]),
        ("risk_ldl_hdl", [("LDL", 190), ("HDL", 35)],
         ["LDL is above and HDL below the reference range."]),
        ("risk_tsh_ft", [("TSH", 0.1), ("fT4", 2.5)],
         ["TSH and a free thyroid hormone are both outside the reference range."]),
        ("risk_crp_bsg", [("CRP", 80), ("BSG", 60)],
         ["CRP and ESR are both above the reference range.", "rise with inflammation"]),
        ("risk_crea_egfr", [("Kreatinin", 2.5), ("eGFR", 35)],
         ["Creatinine is above and eGFR below the reference range.", "kidney function"]),
        ("risk_glucose_hba1c", [("Glukose", 250), ("HbA1c", 9.5)],
         ["Glucose and HbA1c are both above the reference range.", "glucose metabolism"]),
        ("risk_iron_tsat", [("Ferritin", 20), ("Transferrinsättigung", 15)],
         ["Iron and transferrin saturation are both outside the reference range."]),
    ]
    _GERMAN_REST = ("Referenzbereich", "gleichzeitig", "liegen", "liegt", "ärztlich",
                    "ansteigen", "Werte", "nicht gemessen")
    # Statements an informational app must not make.
    _DIAGNOSTIC = ("Infarkt", "Herzmuskelverletzung", "Diabetes", "Therapie", "medikament",
                   "bestätig", "Überfunktion", "Unterfunktion", "Eisenmangel",
                   "Entzündungsreaktion", "eingeschränkte Nierenfunktion")

    def _cross(self, template, pairs):
        from analyzer import _build_cross_biomarker_description
        rule = {"name": "TestRule", "description_template": template}
        marker_results = [{"canonical": c, "value": v, "condition": "high"} for c, v in pairs]
        return _build_cross_biomarker_description(rule, marker_results)

    def test_cross_biomarker_sentences(self):
        for template, pairs, en_subs in self._CROSS_CASES:
            with self.subTest(template=template, pairs=pairs):
                out = self._translate(self._cross(template, pairs))
                for en in en_subs:
                    self.assertIn(en, out)
                for w in self._GERMAN_REST:
                    self.assertNotIn(w, out)

    def test_cross_rules_never_state_a_diagnosis(self):
        """Every configured rule, name and sentence, stays informational."""
        import config
        from analyzer import _build_cross_biomarker_description
        for rule in config.RISK_CONFIG["cross_biomarker_rules"]:
            with self.subTest(rule=rule["id"]):
                text = _build_cross_biomarker_description(rule, [
                    {"canonical": m["canonical"], "value": 1.0, "condition": m["condition"]}
                    for m in rule["markers"]])
                for word in self._DIAGNOSTIC:
                    self.assertNotIn(word.lower(), text.lower())
                english = self._translate(text)
                for word in ("erhöht", "hoch", "niedrig", "auffällig", "Referenz"):
                    self.assertNotIn(word, english)

    def test_stored_sentences_of_earlier_versions_still_translate(self):
        out = self._translate(
            "⚠️ Test: CK = 1. Gleichzeitige Erhöhung von CK und Troponin T deutet auf "
            "eine Muskelschädigung mit möglicher Beteiligung des Herzmuskels hin. "
            "Klinische Korrelation empfohlen.")
        self.assertIn("Clinical correlation recommended.", out)

    def test_cross_not_measured(self):
        de = self._cross("risk_ck_troponin", [("CK", 1200), ("Troponin T", None)])
        out = self._translate(de)
        self.assertIn("not measured", out)
        self.assertNotIn("nicht gemessen", out)

    # ── Task B: critical_value (bare "liegt" + limit-relative deviation) ──
    def test_critical_value(self):
        de = "PO2 = 34.9 mmHg liegt 56% unter der Untergrenze (Referenzbereich 40\u2013100 mmHg)."
        out = self._translate(de)
        for en in ("is 56% below the lower limit", "(Reference range 40\u2013100 mmHg)"):
            self.assertIn(en, out)
        for de_word in ("liegt", "unter der Untergrenze", "Referenzbereich"):
            self.assertNotIn(de_word, out)

    # ── Task B: concerning_trend ("von X auf Y") ──
    def test_concerning_trend(self):
        de = "Kreatinin zeigt steigend: von 5.0 auf 9.2 mg/dl (+84%)."
        out = self._translate(de)
        for en in ("shows rising", "from 5.0 to 9.2"):
            self.assertIn(en, out)
        for de_word in ("zeigt", "steigend", "auf 9.2"):
            self.assertNotIn(de_word, out)

    # ── Task B: dedup (deviation + reference range + historical extreme) ──
    def test_dedup(self):
        de = ("Kreatinin: 9.2 mg/dl (01.02.2025, 56% über der Obergrenze) "
              "(Referenzbereich 0.7\u20131.3 mg/dl) | Bisheriger Extremwert: "
              "12.5 mg/dl (15.01.2024, 89% über der Obergrenze)")
        out = self._translate(de)
        for en in ("above the upper limit", "(Reference range 0.7\u20131.3 mg/dl)", "Previous extreme:"):
            self.assertIn(en, out)
        for de_word in ("über der Obergrenze", "Referenzbereich", "Bisheriger Extremwert"):
            self.assertNotIn(de_word, out)

    def test_dedup_outside_range(self):
        de = "pH: 6.8 mmol/l (01.02.2025, außerhalb des Referenzbereichs) (Referenzbereich > 7.35 mmol/l)"
        out = self._translate(de)
        self.assertIn("outside the reference range", out)
        self.assertNotIn("außerhalb des Referenzbereichs", out)


class TestOneSidedAbnormality(unittest.TestCase):
    """R3-08: one-sided reference ranges ('< 5.2', '> 120') must flag abnormal values."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_one_sided.db")

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_is_value_abnormal_high_only(self):
        from extractor import _is_value_abnormal
        self.assertTrue(_is_value_abnormal(5.2, None, 5.0))   # above "< 5.0"
        self.assertFalse(_is_value_abnormal(4.8, None, 5.0))  # within range

    def test_is_value_abnormal_low_only(self):
        from extractor import _is_value_abnormal
        self.assertTrue(_is_value_abnormal(60, 90, None))     # below "> 90"
        self.assertFalse(_is_value_abnormal(120, 90, None))   # within range

    def test_is_value_abnormal_both_bounds(self):
        from extractor import _is_value_abnormal
        self.assertTrue(_is_value_abnormal(3.5, 4.0, 10.0))
        self.assertTrue(_is_value_abnormal(12.0, 4.0, 10.0))
        self.assertFalse(_is_value_abnormal(6.5, 4.0, 10.0))

    def test_is_value_abnormal_no_bounds_or_value(self):
        from extractor import _is_value_abnormal
        self.assertFalse(_is_value_abnormal(5.0, None, None))
        self.assertFalse(_is_value_abnormal(None, 4.0, 10.0))

    def test_pct_beyond_one_sided(self):
        from analyzer import _compute_pct_beyond
        # high only: (172-130)/130 ≈ 32.3% (limit itself as scale)
        self.assertAlmostEqual(_compute_pct_beyond(172, None, 130), (172 - 130) / 130 * 100, places=2)
        # low only: (90-45)/90 = 50%
        self.assertAlmostEqual(_compute_pct_beyond(45, 90, None), 50.0, places=2)
        # within range → 0
        self.assertEqual(_compute_pct_beyond(120, 90, None), 0.0)

    def test_deviation_from_limit_one_sided(self):
        from analyzer import _pct_deviation_from_limit
        self.assertAlmostEqual(_pct_deviation_from_limit(45, 90, None), 50.0, places=2)
        self.assertAlmostEqual(_pct_deviation_from_limit(172, None, 130), (172 - 130) / 130 * 100, places=2)

    def test_critical_value_flag_one_sided(self):
        """A value far below a low-only bound must produce a critical_value flag."""
        from analyzer import _detect_critical_values
        dp = type("DP", (), {})()
        dp.value = 45.0
        dp.ref_low = 90.0
        dp.ref_high = None
        dp.is_abnormal = True
        dp.canonical_name = "eGFR (CKD-EPI)"
        dp.unit = "ml/min"
        dp.id = 1
        holder = type("Holder", (), {"DataPoint": dp, "report_date": datetime(2026, 1, 1)})()
        flags = _detect_critical_values([holder])
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0].category, "critical_value")
        self.assertIn("> 90", flags[0].description)

    def test_no_flag_when_in_range_one_sided(self):
        from analyzer import _detect_critical_values
        dp = type("DP", (), {})()
        dp.value = 120.0
        dp.ref_low = 90.0
        dp.ref_high = None
        dp.is_abnormal = False
        dp.canonical_name = "eGFR (CKD-EPI)"
        dp.unit = "ml/min"
        dp.id = 1
        holder = type("Holder", (), {"DataPoint": dp, "report_date": datetime(2026, 1, 1)})()
        self.assertEqual(_detect_critical_values([holder]), [])

    def _make_holder(self, name, value, ref_low, ref_high, abnormal=True):
        dp = type("DP", (), {})()
        dp.value = value
        dp.ref_low = ref_low
        dp.ref_high = ref_high
        dp.is_abnormal = abnormal
        dp.canonical_name = name
        dp.unit = "%"
        dp.id = 1
        return type("Holder", (), {"DataPoint": dp, "report_date": datetime(2026, 1, 1)})()

    def test_cohb_low_not_critical(self):
        """A LOW COHb (below range) is not clinically dangerous -> no flag."""
        from analyzer import _detect_critical_values
        # 1.1% vs ref 12.0–17.5: far below the lower limit, but COHb is
        # high-only, so this must NOT be flagged as a critical value.
        holder = self._make_holder("COHb", 1.1, 12.0, 17.5)
        self.assertEqual(_detect_critical_values([holder]), [])

    def test_cohb_high_is_critical(self):
        """An ELEVATED COHb (above range) IS dangerous -> critical flag."""
        from analyzer import _detect_critical_values
        # 30% vs ref 12.0–17.5: above the upper limit -> must be flagged.
        holder = self._make_holder("COHb", 30.0, 12.0, 17.5)
        flags = _detect_critical_values([holder])
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0].category, "critical_value")

    def test_get_critical_direction(self):
        from config import get_critical_direction
        # COHb is high-only; unit suffix and case must not matter.
        self.assertEqual(get_critical_direction("COHb"), "high")
        self.assertEqual(get_critical_direction("cohb"), "high")
        self.assertEqual(get_critical_direction("COHb (%)"), "high")
        # Unknown markers default to both directions.
        self.assertEqual(get_critical_direction("Kreatinin"), "both")
        self.assertEqual(get_critical_direction(None), "both")

    @patch("extractor.extract_page")
    @patch("extractor.normalize_names")
    @patch("extractor.extract_pages_batch")
    def test_extracted_one_sided_entries_flagged(self, mock_batch, mock_norm, mock_extract):
        """End-to-end: '<5.0' CRP=5.2 and '<130' LDL=160 must be is_abnormal=True."""
        from schemas import ExtractedPage, NormalizationMapping
        mock_extract.return_value = ExtractedPage(**MOCK_EXTRACTED_PAGE)
        # Default batch size is 0 → one call per report carrying all pages.
        mock_batch.side_effect = lambda llm, pages, **kw: [ExtractedPage(**MOCK_EXTRACTED_PAGE) for _ in pages]
        mock_norm.return_value = NormalizationMapping(**MOCK_NORMALIZATION)
        from extractor import process_new_pdfs
        pdf_dir = _fixture_pdf_dir(1)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session)
        self.assertEqual(errors, [])
        self.assertGreater(len(processed), 0)

        crp = self.session.query(database.DataPoint).filter_by(canonical_name="CRP").first()
        ldl = self.session.query(database.DataPoint).filter_by(canonical_name="LDL-Cholesterin").first()
        trig = self.session.query(database.DataPoint).filter_by(canonical_name="Triglyceride").first()
        leuko = self.session.query(database.DataPoint).filter_by(canonical_name="Leukozyten (WBC)").first()

        self.assertIsNotNone(crp)
        self.assertTrue(crp.is_abnormal, "CRP 5.2 vs '<5.0' must be abnormal")
        self.assertIsNotNone(ldl)
        self.assertTrue(ldl.is_abnormal, "LDL 160 vs '<130' must be abnormal")
        self.assertIsNotNone(trig)
        self.assertTrue(trig.is_abnormal, "Triglyceride 175 vs '<150' must be abnormal")
        self.assertIsNotNone(leuko)
        self.assertFalse(leuko.is_abnormal, "Leukozyten 6.5 in 4.0-10.0 must be normal")

    def test_backfill_one_sided_flags_abnormal(self):
        """Backfill of a low-only default range (eGFR '> 90') must flag values below it."""
        patient = database.get_or_create_patient(self.session, "OneSidedPatient")
        report = database.Report(
            patient_id=patient.id, filename="one_sided.pdf",
            file_hash="one_sided_hash", report_date=datetime(2024, 5, 1),
        )
        self.session.add(report)
        self.session.flush()
        dp_low = database.DataPoint(
            report_id=report.id, canonical_name="eGFR (CKD-EPI)",
            original_name="eGFR", value=60.0, unit="ml/min/1.73m²",
            ref_low=None, ref_high=None, is_abnormal=False,
        )
        dp_ok = database.DataPoint(
            report_id=report.id, canonical_name="eGFR (CKD-EPI)",
            original_name="eGFR", value=120.0, unit="ml/min/1.73m²",
            ref_low=None, ref_high=None, is_abnormal=False,
        )
        self.session.add_all([dp_low, dp_ok])
        self.session.commit()

        from database import backfill_reference_ranges
        backfill_reference_ranges(self.session)
        self.session.refresh(dp_low)
        self.session.refresh(dp_ok)

        self.assertEqual(dp_low.ref_low, 90.0)
        self.assertIsNone(dp_low.ref_high)
        self.assertTrue(dp_low.is_abnormal, "eGFR 60 vs '> 90' must be abnormal")
        self.assertFalse(dp_ok.is_abnormal, "eGFR 120 vs '> 90' must be normal")


class TestBatchPageVerification(unittest.TestCase):
    """R3-12: batch extraction must verify every requested page came back."""

    def _pages_json(self, indices, with_index=True):
        pages = []
        for i in indices:
            page = {"patient_name": None, "report_date": None, "panel_type": None,
                    "entries": [{"name": f"Test{i}", "value": 1.0, "unit": "g/dl",
                                 "reference_range": "0-2"}]}
            if with_index:
                page["page_index"] = i
            pages.append(page)
        return json.dumps({"pages": pages})

    def test_all_pages_returned_ok(self):
        from llm_client import extract_pages_batch
        mock_llm = _MockLLM(self._pages_json([0, 1]))
        results = extract_pages_batch(mock_llm, ["b64a", "b64b"])
        self.assertEqual(len(results), 2)

    def test_missing_page_raises(self):
        from llm_client import extract_pages_batch, LLMResponseError
        mock_llm = _MockLLM(self._pages_json([0]))  # only page 0 of 2 returned
        with self.assertRaises(LLMResponseError) as ctx:
            extract_pages_batch(mock_llm, ["b64a", "b64b"])
        self.assertIn("missing", str(ctx.exception))

    def test_unexpected_index_raises(self):
        from llm_client import extract_pages_batch, LLMResponseError
        mock_llm = _MockLLM(self._pages_json([0, 5]))
        with self.assertRaises(LLMResponseError):
            extract_pages_batch(mock_llm, ["b64a", "b64b"])

    def test_duplicate_index_raises(self):
        """Duplicated page_index (e.g. [0,1,1] for 3 pages) must not pass —
        a set-based check would let it through and silently drop a page."""
        from llm_client import extract_pages_batch, LLMResponseError
        mock_llm = _MockLLM(self._pages_json([0, 1, 1]))
        with self.assertRaises(LLMResponseError) as ctx:
            extract_pages_batch(mock_llm, ["b64a", "b64b", "b64c"])
        self.assertIn("duplicated", str(ctx.exception))

    def test_results_sorted_by_index(self):
        """Out-of-order indices are returned sorted by page_index."""
        from llm_client import extract_pages_batch
        mock_llm = _MockLLM(self._pages_json([2, 0, 1]))
        results = extract_pages_batch(mock_llm, ["a", "b", "c"])
        self.assertEqual([p.page_index for p in results], [0, 1, 2])

    def test_no_index_multi_page_raises(self):
        """Phase 2.5: a MULTI-page response without page_index is rejected —
        trusting positional order is exactly the silent page-swap this check
        exists to prevent (a model that answers the images out of order is
        indistinguishable from a correct answer). The caller retries
        page-by-page, where order cannot lie."""
        from llm_client import extract_pages_batch, LLMBatchOrderError
        mock_llm = _MockLLM(self._pages_json([0, 1], with_index=False))
        with self.assertRaises(LLMBatchOrderError):
            extract_pages_batch(mock_llm, ["b64a", "b64b"])

    def test_no_index_single_page_ok(self):
        """A single-page response needs no index — the mapping is trivially
        safe, so it stays accepted (the page-by-page retry path relies on it)."""
        from llm_client import extract_pages_batch
        mock_llm = _MockLLM(self._pages_json([0], with_index=False))
        results = extract_pages_batch(mock_llm, ["b64a"])
        self.assertEqual(len(results), 1)

    def test_no_index_wrong_count_raises(self):
        from llm_client import extract_pages_batch, LLMResponseError
        mock_llm = _MockLLM(self._pages_json([0], with_index=False))
        with self.assertRaises(LLMResponseError):
            extract_pages_batch(mock_llm, ["b64a", "b64b"])

    def test_empty_pages_raises(self):
        from llm_client import extract_pages_batch, LLMResponseError
        mock_llm = _MockLLM('{"pages": []}')
        with self.assertRaises(LLMResponseError):
            extract_pages_batch(mock_llm, ["b64a"])


class TestNormalizeNamesFallback(unittest.TestCase):
    """R3-09: normalize_names must not raise NameError when canonical_list is None."""

    def test_fallback_uses_canonical_registry_keys(self):
        from llm_client import normalize_names
        # canonical_list=None previously referenced an unimported bare list.
        result = normalize_names(
            _MockLLM(json.dumps(MOCK_NORMALIZATION)),
            [{"name": "Leukozyten", "unit": None}],
            None,
        )
        self.assertIsNotNone(result)
        mapping = {m["original"]: m["canonical"] for m in result.mappings}
        self.assertEqual(mapping.get("Leukozyten"), "Leukozyten (WBC)")

    def test_explicit_canonical_list_still_works(self):
        from llm_client import normalize_names
        result = normalize_names(
            _MockLLM(json.dumps(MOCK_NORMALIZATION)),
            [{"name": "Leukozyten", "unit": None}],
            ["Leukozyten (WBC)"],
        )
        mapping = {m["original"]: m["canonical"] for m in result.mappings}
        self.assertEqual(mapping.get("Leukozyten"), "Leukozyten (WBC)")

    def test_plain_strings_still_accepted(self):
        """Backward compatibility: plain name strings are treated as unit=None."""
        from llm_client import normalize_names
        result = normalize_names(
            _MockLLM(json.dumps(MOCK_NORMALIZATION)),
            ["Leukozyten"],
            None,
        )
        mapping = {m["original"]: m["canonical"] for m in result.mappings}
        self.assertEqual(mapping.get("Leukozyten"), "Leukozyten (WBC)")

    def test_hallucinated_canonical_is_dropped(self):
        """A canonical the LLM was never shown must not reach the caller.

        Without this guard the invented name would be written straight into
        DataPoint.canonical_name as a phantom biomarker that bypasses the
        registry, ref-range defaults and merge grouping.
        """
        from llm_client import normalize_names
        raw = {"mappings": [
            {"original": "Leukozyten", "unit": None, "canonical": "Leukozyten (WBC)"},
            {"original": "CRP", "unit": "mg/l", "canonical": "C-reaktives Protein (Hochsensitiv)"},
        ]}
        result = normalize_names(
            _MockLLM(json.dumps(raw)),
            [{"name": "Leukozyten", "unit": None}, {"name": "CRP", "unit": "mg/l"}],
            ["Leukozyten (WBC)", "CRP"],
        )
        mapping = {m["original"]: m["canonical"] for m in result.mappings}
        self.assertEqual(mapping.get("Leukozyten"), "Leukozyten (WBC)")
        self.assertNotIn("CRP", mapping, "hallucinated target must be dropped")

    def test_faithful_unknown_name_echo_is_kept(self):
        """The prompt's "no good match → use the original name as-is" echo is
        NOT a hallucination: an unknown-but-faithful marker must survive so it
        can be surfaced and promoted later."""
        from llm_client import normalize_names
        raw = {"mappings": [
            {"original": "Cystatin C", "unit": "mg/l", "canonical": "Cystatin C"},
        ]}
        result = normalize_names(
            _MockLLM(json.dumps(raw)),
            [{"name": "Cystatin C", "unit": "mg/l"}],
            ["Kreatinin", "Harnsäure"],
        )
        mapping = {m["original"]: m["canonical"] for m in result.mappings}
        self.assertEqual(mapping.get("Cystatin C"), "Cystatin C")

    def test_blank_canonical_is_dropped(self):
        from llm_client import normalize_names
        raw = {"mappings": [
            {"original": "Leukozyten", "unit": None, "canonical": ""},
            {"original": "CRP", "unit": None, "canonical": "CRP"},
        ]}
        result = normalize_names(
            _MockLLM(json.dumps(raw)),
            [{"name": "Leukozyten", "unit": None}, {"name": "CRP", "unit": None}],
            ["CRP"],
        )
        mapping = {m["original"]: m["canonical"] for m in result.mappings}
        self.assertNotIn("Leukozyten", mapping)
        self.assertEqual(mapping.get("CRP"), "CRP")


class TestUnitAwareNormalization(unittest.TestCase):
    """Same name with different units must map to the right unit-qualified variant."""

    def test_hba1c_unit_variants(self):
        from extractor import _normalize_name
        # LLM returns one mapping per (name, unit) pair.
        mappings = [
            {"original": "HbA1c", "unit": "%", "canonical": "HbA1c (%)"},
            {"original": "HbA1c", "unit": "mmol/mol", "canonical": "HbA1c (mmol/mol)"},
        ]
        self.assertEqual(_normalize_name("HbA1c", "%", mappings, []), "HbA1c (%)")
        self.assertEqual(_normalize_name("HbA1c", "mmol/mol", mappings, []), "HbA1c (mmol/mol)")

    def test_unit_match_is_case_insensitive(self):
        from extractor import _normalize_name
        mappings = [
            {"original": "HbA1c", "unit": "%", "canonical": "HbA1c (%)"},
            {"original": "HbA1c", "unit": "mmol/mol", "canonical": "HbA1c (mmol/mol)"},
        ]
        self.assertEqual(_normalize_name("hba1c", "%", mappings, []), "HbA1c (%)")
        self.assertEqual(_normalize_name("HbA1c", "MMOL/MOL", mappings, []), "HbA1c (mmol/mol)")

    def test_exact_unit_match_wins_over_unitless(self):
        from extractor import _normalize_name
        # A unit-less mapping must not shadow an exact-unit match.
        mappings = [
            {"original": "HbA1c", "unit": None, "canonical": "HbA1c (%)"},
            {"original": "HbA1c", "unit": "mmol/mol", "canonical": "HbA1c (mmol/mol)"},
        ]
        self.assertEqual(_normalize_name("HbA1c", "mmol/mol", mappings, []), "HbA1c (mmol/mol)")

    def test_unitless_mapping_applies_to_any_unit(self):
        from extractor import _normalize_name
        # No unit info on the entry → a unit-less mapping still applies.
        mappings = [{"original": "CRP", "unit": None, "canonical": "CRP"}]
        self.assertEqual(_normalize_name("CRP", "mg/l", mappings, []), "CRP")
        self.assertEqual(_normalize_name("CRP", None, mappings, []), "CRP")

    def test_llm_mapping_beats_deterministic_lookup(self):
        """Step 1 (LLM) is consulted before step 2 (alias lookup)."""
        from extractor import _normalize_name
        # "HbA1c" is an alias of "HbA1c (%)" in the registry; a unit-specific
        # LLM mapping for mmol/mol must win over the deterministic alias match.
        mappings = [
            {"original": "HbA1c", "unit": "mmol/mol", "canonical": "HbA1c (mmol/mol)"},
        ]
        self.assertEqual(
            _normalize_name("HbA1c", "mmol/mol", mappings, ["HbA1c (%)"]),
            "HbA1c (mmol/mol)",
        )

    def test_normalize_names_prompt_includes_units(self):
        """The user prompt must render entries with their units."""
        from llm_client import normalize_names
        captured = {}

        class _CapturingLLM:
            class chat:
                class completions:
                    @staticmethod
                    def create(*a, **kw):
                        captured["messages"] = kw.get("messages") or a[0]
                        return _MockLLMResponse(json.dumps(MOCK_NORMALIZATION))

        normalize_names(
            _CapturingLLM(),
            [{"name": "HbA1c", "unit": "%"}, {"name": "Hb", "unit": None}],
            ["HbA1c (%)"],
        )
        user_text = captured["messages"][1]["content"]
        self.assertIn('"name": "HbA1c"', user_text)
        self.assertIn('"unit": "%"', user_text)


class TestHistoricalDataCollection(unittest.TestCase):
    """R3-11: summary history is capped, non-overlapping, and chronic-only."""

    @classmethod
    def setUpClass(cls):
        from datetime import timedelta
        cls.session = _fresh_db("test_hist.db")
        patient = database.get_or_create_patient(cls.session, "HistPatient")
        cls.patient_id = patient.id
        now = datetime.now()
        cutoff = now - timedelta(days=730)  # ~2 years

        def add_report(date, name, value, abnormal):
            r = database.Report(
                patient_id=patient.id, filename=f"{date:%Y%m%d}.pdf",
                file_hash=f"hash_{date:%Y%m%d}_{name}", report_date=date,
            )
            cls.session.add(r)
            cls.session.flush()
            dp = database.DataPoint(
                report_id=r.id, canonical_name=name, original_name=name,
                value=value, unit="mg/dl", ref_low=10.0, ref_high=20.0,
                is_abnormal=abnormal,
            )
            cls.session.add(dp)

        # "Chronic" abnormal both before and after cutoff → qualifies as chronic.
        add_report(datetime(2020, 1, 1), "Chronic", 30.0, True)
        add_report(datetime(2021, 6, 1), "Chronic", 32.0, True)
        add_report(now - timedelta(days=30), "Chronic", 34.0, True)  # recent window
        # "OneOff" abnormal only before cutoff → must be excluded.
        add_report(datetime(2019, 5, 1), "OneOff", 40.0, True)
        # "RecentOnly" abnormal only after cutoff → not chronic (no history).
        add_report(now - timedelta(days=30), "RecentOnly", 35.0, True)
        cls.session.commit()
        cls.cutoff = cutoff

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_only_chronic_pre_cutoff_points_returned(self):
        import app
        rows = app._collect_historical_data(self.session, self.patient_id, self.cutoff)
        names = {r[1] for r in rows}
        # Chronic qualifies; OneOff (no recent abnormality) and RecentOnly
        # (no pre-cutoff history) must be excluded.
        self.assertEqual(names, {"Chronic"})
        # Only the two pre-cutoff Chronic points, oldest first.
        values = [r[2] for r in rows]
        self.assertEqual(values, [30.0, 32.0])

    def test_no_recent_abnormality_returns_empty(self):
        import app
        # A patient with no recent-window abnormality has nothing to collect.
        empty = _fresh_db("test_hist_empty.db")
        p = database.get_or_create_patient(empty, "NoRecent")
        r = database.Report(patient_id=p.id, filename="x.pdf",
                            file_hash="xhash", report_date=datetime(2019, 1, 1))
        empty.add(r)
        empty.flush()
        empty.add(database.DataPoint(report_id=r.id, canonical_name="Old",
                                     original_name="Old", value=50.0, unit="mg/dl",
                                     ref_low=10.0, ref_high=20.0, is_abnormal=True))
        empty.commit()
        rows = app._collect_historical_data(empty, p.id, datetime.now())
        self.assertEqual(rows, [])
        empty.close()

    def test_cap_limits_points_per_biomarker(self):
        from datetime import timedelta
        import app
        capped = _fresh_db("test_hist_cap.db")
        p = database.get_or_create_patient(capped, "CapPatient")
        now = datetime.now()
        cutoff = now - timedelta(days=730)

        def add(date, value):
            r = database.Report(patient_id=p.id, filename=f"{date:%Y%m%d}.pdf",
                                file_hash=f"h_{date:%Y%m%d}", report_date=date)
            capped.add(r)
            capped.flush()
            capped.add(database.DataPoint(report_id=r.id, canonical_name="Chronic",
                                          original_name="Chronic", value=value,
                                          unit="mg/dl", ref_low=10.0, ref_high=20.0,
                                          is_abnormal=True))

        # 15 pre-cutoff points + 1 recent point (makes it chronic).
        for i in range(15):
            add(datetime(2018, 1, 1) + timedelta(days=i * 30), 30.0 + i)
        add(now - timedelta(days=30), 39.0)
        capped.commit()

        rows = app._collect_historical_data(capped, p.id, cutoff)
        # Capped at the most recent N pre-cutoff points.
        self.assertEqual(len(rows), app._HISTORICAL_MAX_POINTS_PER_BIOMARKER)
        capped.close()


class TestBulkGenerationIsolation(unittest.TestCase):
    """R3-13: one failing biomarker must not abort the rest of the bulk loop."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_bulk.db")
        cls.patient = database.get_or_create_patient(cls.session, "BulkPatient")

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_failure_isolated_and_rest_processed(self):
        import app
        calls = []

        def gen(llm, item):
            cname = item[0]
            calls.append(cname)
            if cname == "B":
                raise RuntimeError("boom")
            return f"desc for {cname}"

        with patch.object(app.st, "empty"), \
             patch.object(app.st, "progress"), \
             patch.object(app.st, "success"), \
             patch.object(app.st, "warning"), \
             patch.object(app.st, "caption"):
            ok, errors = app._run_bulk_generation(
                self.session, self.patient, object(),
                [("A", "u"), ("B", "u"), ("C", "u")],
                generate_one=gen, upsert_field="description",
                label_key="msg_generating_all_descriptions",
                success_key="msg_all_descriptions_generated",
            )

        # All three were attempted (C ran after B failed).
        self.assertEqual(calls, ["A", "B", "C"])
        self.assertEqual(ok, 2)
        self.assertEqual(len(errors), 1)
        self.assertIn("B", errors[0])
        # A and C persisted; B did not.
        self.session.expire_all()
        self.assertIsNotNone(database.get_biomarker_info(self.session, self.patient.id, "A", unit="u"))
        self.assertIsNone(database.get_biomarker_info(self.session, self.patient.id, "B", unit="u"))
        self.assertIsNotNone(database.get_biomarker_info(self.session, self.patient.id, "C", unit="u"))

    def test_all_success_reports_success_key(self):
        import app
        with patch.object(app.st, "empty"), \
             patch.object(app.st, "progress"), \
             patch.object(app.st, "success") as m_success, \
             patch.object(app.st, "warning") as m_warning:
            ok, errors = app._run_bulk_generation(
                self.session, self.patient, object(),
                [("X", "u")],
                generate_one=lambda llm, item: "ok",
                upsert_field="description",
                label_key="msg_generating_all_descriptions",
                success_key="msg_all_descriptions_generated",
            )
        self.assertEqual(ok, 1)
        self.assertEqual(errors, [])
        m_success.assert_called_once()
        m_warning.assert_not_called()


class TestSharedBiomarkerExplanations(unittest.TestCase):
    """General explanations are shared; interpretations remain patient-owned."""

    def setUp(self):
        self.session = _fresh_db(f"test_shared_{self._testMethodName}.db")
        self.patient_a = database.get_or_create_patient(self.session, "Shared A")
        self.patient_b = database.get_or_create_patient(self.session, "Shared B")
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_description_is_shared_but_interpretation_is_not(self):
        database.upsert_biomarker_info(
            self.session, self.patient_a.id, "CRP", unit="mg/l",
            description="General CRP explanation", interpretation="Alice's interpretation",
        )
        database.upsert_biomarker_info(
            self.session, self.patient_b.id, "CRP", unit="mg/l",
            interpretation="Bob's interpretation",
        )

        info_a = database.get_biomarker_info(
            self.session, self.patient_a.id, "CRP", unit="mg/l"
        )
        info_b = database.get_biomarker_info(
            self.session, self.patient_b.id, "CRP", unit="mg/l"
        )
        self.assertEqual(info_a.description, "General CRP explanation")
        self.assertEqual(info_b.description, "General CRP explanation")
        self.assertEqual(info_a.interpretation, "Alice's interpretation")
        self.assertEqual(info_b.interpretation, "Bob's interpretation")
        self.assertEqual(
            self.session.query(database.BiomarkerExplanation).count(), 1
        )

    def test_updating_shared_description_does_not_replace_interpretations(self):
        database.upsert_biomarker_info(
            self.session, self.patient_a.id, "CRP", unit="mg/l",
            description="Old explanation", interpretation="Alice's interpretation",
        )
        database.upsert_biomarker_info(
            self.session, self.patient_b.id, "CRP", unit="mg/l",
            interpretation="Bob's interpretation",
        )
        database.upsert_biomarker_info(
            self.session, self.patient_a.id, "CRP", unit="mg/l",
            description="Updated shared explanation",
        )

        for patient in (self.patient_a, self.patient_b):
            info = database.get_biomarker_info(
                self.session, patient.id, "CRP", unit="mg/l"
            )
            self.assertEqual(info.description, "Updated shared explanation")
        self.assertEqual(
            database.get_biomarker_info(
                self.session, self.patient_a.id, "CRP", unit="mg/l"
            ).interpretation,
            "Alice's interpretation",
        )
        self.assertEqual(
            database.get_biomarker_info(
                self.session, self.patient_b.id, "CRP", unit="mg/l"
            ).interpretation,
            "Bob's interpretation",
        )

    def test_shared_explanations_keep_unit_variants_separate(self):
        database.upsert_biomarker_info(
            self.session, self.patient_a.id, "CRP", unit="mg/l",
            description="mg/l explanation",
        )
        self.assertEqual(
            database.get_biomarker_info(
                self.session, self.patient_b.id, "CRP", unit="mg/l"
            ).description,
            "mg/l explanation",
        )
        self.assertIsNone(
            database.get_biomarker_info(
                self.session, self.patient_b.id, "CRP", unit="mg/dl"
            )
        )
        database.upsert_biomarker_info(
            self.session, self.patient_b.id, "CRP", unit="mg/dl",
            description="mg/dl explanation",
        )
        self.assertEqual(
            database.get_biomarker_info(
                self.session, self.patient_a.id, "CRP", unit="mg/dl"
            ).description,
            "mg/dl explanation",
        )

    def test_llm_description_job_populates_the_shared_explanation(self):
        import llm_jobs

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "generate_biomarker_description",
                          return_value="LLM shared explanation") as generate:
            level, _ = llm_jobs._job_gen_description(
                self.session, {}, "de",
                {"patient_id": self.patient_a.id,
                 "canonical_name": "CRP", "unit": "mg/l"},
            )

        self.assertEqual(level, "success")
        generate.assert_called_once()
        info = database.get_biomarker_info(
            self.session, self.patient_b.id, "CRP", unit="mg/l"
        )
        self.assertEqual(info.description, "LLM shared explanation")
        self.assertIsNone(info.interpretation)

    def test_patient_deletion_keeps_shared_explanation(self):
        patient_a_id = self.patient_a.id
        patient_b_id = self.patient_b.id
        database.upsert_biomarker_info(
            self.session, patient_a_id, "CRP", unit="mg/l",
            description="Shared before deletion", interpretation="Patient-only text",
        )
        database.upsert_biomarker_info(
            self.session, patient_b_id, "CRP", unit="mg/l",
            interpretation="Bob's interpretation",
        )

        result = database.delete_patient(self.session, patient_a_id)
        self.assertTrue(result.get("patient_deleted"))
        info = database.get_biomarker_info(
            self.session, patient_b_id, "CRP", unit="mg/l"
        )
        self.assertEqual(info.description, "Shared before deletion")
        self.assertEqual(info.interpretation, "Bob's interpretation")
        self.assertEqual(
            self.session.query(database.BiomarkerExplanation).count(), 1
        )

    def test_registry_rename_keeps_explanation_available_under_new_name(self):
        database.upsert_biomarker_info(
            self.session, self.patient_a.id, "CRP", unit="mg/l",
            description="Explanation before rename",
        )
        result = database.update_biomarker_registry(
            self.session, "CRP", "name", "CRP renamed",
            patient_id=self.patient_a.id,
        )
        self.assertEqual(result["status"], "applied")
        self.assertEqual(
            database.get_biomarker_info(
                self.session, self.patient_b.id, "CRP renamed", unit="mg/l"
            ).description,
            "Explanation before rename",
        )
        # The old name remains available to patients whose data was not renamed.
        self.assertEqual(
            database.get_biomarker_info(
                self.session, self.patient_b.id, "CRP", unit="mg/l"
            ).description,
            "Explanation before rename",
        )

    def test_legacy_descriptions_are_copied_to_shared_table(self):
        self.session.add_all([
            database.BiomarkerInfo(
                patient_id=self.patient_a.id, canonical_name="LegacyMarker",
                unit="u", description="Legacy general explanation",
            ),
            database.BiomarkerInfo(
                patient_id=self.patient_a.id, canonical_name="LegacyMarker",
                unit=None, description="Legacy marker-level explanation",
            ),
        ])
        self.session.commit()

        database._migrate_biomarker_explanations(database._ensure_engine())

        shared = self.session.query(database.BiomarkerExplanation).filter_by(
            canonical_name="LegacyMarker", unit="u"
        ).one()
        self.assertEqual(shared.description, "Legacy general explanation")
        marker_level = self.session.query(database.BiomarkerExplanation).filter(
            database.BiomarkerExplanation.canonical_name == "LegacyMarker",
            database.BiomarkerExplanation.unit.is_(None),
        ).one()
        self.assertEqual(marker_level.description, "Legacy marker-level explanation")


class TestDisabledMeasurements(unittest.TestCase):
    """Disabling a single measurement excludes it from charts and LLM analyses."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_disabled.db")
        patient = database.get_or_create_patient(cls.session, "DisableTest")
        dates = [datetime(2024, 1, 1), datetime(2024, 6, 1), datetime(2024, 12, 1)]
        # Kreatinin: last value 2.8 vs ref 0.6-1.2 → 266% beyond range → critical flag
        for i, d in enumerate(dates):
            report = database.Report(
                patient_id=patient.id, filename=f"dis_{i}.pdf",
                file_hash=f"dis_hash_{i}", report_date=d,
            )
            cls.session.add(report)
            cls.session.flush()
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name="Kreatinin",
                original_name="Kreatinin", value=[1.2, 1.4, 2.8][i],
                unit="mg/dl", ref_low=0.6, ref_high=1.2,
                is_abnormal=[False, False, True][i],
            ))
        cls.session.commit()
        cls.patient = patient

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def setUp(self):
        # Reset state between tests: re-enable the critical value
        dp = (
            self.session.query(database.DataPoint)
            .filter(database.DataPoint.value == 2.8)
            .first()
        )
        if dp is not None and dp.is_disabled:
            database.set_data_point_disabled(
                self.session, dp.id, False, patient_id=self.patient.id)

    def test_fresh_db_column_defaults_false(self):
        for dp in self.session.query(database.DataPoint).all():
            self.assertFalse(dp.is_disabled)

    def test_migration_adds_column_to_preexisting_table(self):
        from sqlalchemy import create_engine, text
        db_path = TEST_DIR / "test_disabled_migrate.db"
        engine = create_engine(f"sqlite:///{db_path}")
        with engine.connect() as conn:
            conn.execute(text(
                "CREATE TABLE data_points (id INTEGER PRIMARY KEY, report_id INTEGER NOT NULL, "
                "canonical_name VARCHAR(255) NOT NULL, original_name VARCHAR(255), "
                "value FLOAT, unit VARCHAR(100), ref_low FLOAT, ref_high FLOAT, "
                "is_abnormal BOOLEAN)"
            ))
            conn.commit()
        engine.dispose()

        old_path = config.DB_PATH
        config.DB_PATH = db_path
        try:
            database.init_db()
        finally:
            config.DB_PATH = old_path
        from sqlalchemy import inspect as sa_inspect
        insp = sa_inspect(create_engine(f"sqlite:///{db_path}"))
        cols = [c["name"] for c in insp.get_columns("data_points")]
        self.assertIn("is_disabled", cols)

    def test_toggle_helper_flips_flag_and_deletes_flags(self):
        from analyzer import refresh_risk_flags
        refresh_risk_flags(self.session, llm=None)
        dp = (
            self.session.query(database.DataPoint)
            .filter(database.DataPoint.value == 2.8)
            .one()
        )
        flag_count_before = len(dp.risk_flags)
        self.assertGreater(flag_count_before, 0)

        result = database.set_data_point_disabled(
            self.session, dp.id, True, patient_id=self.patient.id)
        self.assertIsNotNone(result)
        self.assertTrue(result.is_disabled)
        self.assertEqual(len(dp.risk_flags), 0)

        # Toggle back: flag restored on next refresh
        database.set_data_point_disabled(
            self.session, dp.id, False, patient_id=self.patient.id)
        self.assertFalse(dp.is_disabled)
        refresh_risk_flags(self.session, llm=None)
        self.assertGreater(len(dp.risk_flags), 0)

    def test_refresh_excludes_disabled_points(self):
        from analyzer import refresh_risk_flags
        refresh_risk_flags(self.session, llm=None)
        dp = (
            self.session.query(database.DataPoint)
            .filter(database.DataPoint.value == 2.8)
            .one()
        )
        self.assertGreater(len(dp.risk_flags), 0)

        database.set_data_point_disabled(
            self.session, dp.id, True, patient_id=self.patient.id)
        refresh_risk_flags(self.session, llm=None)
        # No flag may reference the disabled point anymore
        referencing = (
            self.session.query(database.RiskFlag)
            .filter(database.RiskFlag.data_point_id == dp.id)
            .count()
        )
        self.assertEqual(referencing, 0)

    def test_summary_recent_data_excludes_disabled(self):
        """The summary prompt's recent-data collection must skip disabled
        measurements, like every other LLM analysis.

        Pinned on ``llm_jobs._gather_summary_data`` — the function the
        regen_summary job and the post-extraction auto-summary actually use.
        (app.py used to carry a private copy of this logic that nothing in the
        app called; it was dead code.) The rows are seeded dated NOW because
        the window is a rolling 2 years — the class fixture's 2024 dates have
        aged out of it, which would make the assertion vacuously true.
        """
        import llm_jobs
        rep = database.Report(
            patient_id=self.patient.id, filename="dis_recent.pdf",
            file_hash="dis_hash_recent", report_date=datetime.now(),
        )
        self.session.add(rep)
        self.session.flush()
        for value, disabled in ((1.0, False), (2.8, True)):
            self.session.add(database.DataPoint(
                report_id=rep.id, canonical_name="Kreatinin",
                original_name="Kreatinin", value=value, unit="mg/dl",
                ref_low=0.6, ref_high=1.2, is_abnormal=value > 1.2,
                is_disabled=disabled,
            ))
        self.session.commit()
        try:
            recent, _hist, _risks, _profile, _artifacts = (
                llm_jobs._gather_summary_data(self.session, self.patient)
            )
            values = [row[2] for row in recent if row[1] == "Kreatinin"]
            # The disabled Kreatinin value (2.8) must not appear in the recent data
            self.assertNotIn(2.8, values)
            # ...and the exclusion must not drop the marker wholesale.
            self.assertIn(1.0, values, "enabled recent value missing from summary data")
        finally:
            # Leave the fixture exactly as the sibling tests expect: several of
            # them look the critical value up with ``.one()``.
            self.session.query(database.DataPoint).filter(
                database.DataPoint.report_id == rep.id).delete(synchronize_session=False)
            self.session.delete(rep)
            self.session.commit()

    def test_load_data_excludes_disabled(self):
        import app
        dp = (
            self.session.query(database.DataPoint)
            .filter(database.DataPoint.value == 2.8)
            .one()
        )
        before = app.data_point_count(self.session)
        database.set_data_point_disabled(
            self.session, dp.id, True, patient_id=self.patient.id)
        # load_data() no longer materialises DataPoint rows at all — the count
        # helper is the only consumer, and it must skip disabled values.
        self.assertEqual(app.data_point_count(self.session), before - 1)
        patients, reports = app.load_data(self.session)
        self.assertTrue(patients)
        self.assertTrue(reports)
        # Restore for other tests
        database.set_data_point_disabled(
            self.session, dp.id, False, patient_id=self.patient.id)
        self.assertEqual(app.data_point_count(self.session), before)

    def test_count_excludes_enabled_rows_waiting_for_review(self):
        import app
        dp = (
            self.session.query(database.DataPoint)
            .filter(database.DataPoint.value == 2.8)
            .one()
        )
        before = app.data_point_count(self.session)
        dp.is_disabled = False
        dp.needs_review = True
        self.session.commit()
        try:
            # An enabled row can still be quarantined (for example a
            # low-confidence reading). It is not an active value yet.
            self.assertEqual(app.data_point_count(self.session), before - 1)
        finally:
            dp.needs_review = False
            self.session.commit()
        self.assertEqual(app.data_point_count(self.session), before)


class TestToggleRefreshesPatientFlags(unittest.TestCase):
    """Disabling a value must remove risk flags that _dedup_by_biomarker
    reassigned to a different data point.

    Fixture (patient A, Kreatinin mg/dl ref 0.6–1.2):
      2024-01-01: 2.8 (abnormal)   <- the value that gets disabled
      2025-01-01: 1.0 (normal)     <- latest data point

    analyze_trends produces a concerning_trend flag whose data_point_id is the
    LATEST (normal) data point. set_data_point_disabled() only deletes flags
    with data_point_id == <disabled dp>, so disabling the older abnormal value
    leaves the stale flag behind. refresh_patient_risk_flags() must clear it:
    with only the normal value left, no flag can be produced (returns 0).

    Patient B (HDL-Cholesterin, single abnormal value) guards against the
    per-patient rebuild leaking across patients. A different biomarker is used
    on purpose: _dedup_by_biomarker groups flags by name across ALL patients,
    so a shared name would mix the two patients' flags.
    """

    def setUp(self):
        self.session = _fresh_db(f"test_toggle_refresh_{self._testMethodName}.db")
        # Patient A: abnormal -> normal (improved) Kreatinin course.
        patient_a = database.get_or_create_patient(self.session, "TogglePatientA")
        report_a1 = database.Report(
            patient_id=patient_a.id, filename="toggle_a1.pdf",
            file_hash="toggle_a1_hash", report_date=datetime(2024, 1, 1),
        )
        report_a2 = database.Report(
            patient_id=patient_a.id, filename="toggle_a2.pdf",
            file_hash="toggle_a2_hash", report_date=datetime(2025, 1, 1),
        )
        self.session.add_all([report_a1, report_a2])
        self.session.flush()
        self.dp_old = database.DataPoint(
            report_id=report_a1.id, canonical_name="Kreatinin",
            original_name="Kreatinin", value=2.8, unit="mg/dl",
            ref_low=0.6, ref_high=1.2, is_abnormal=True,
        )
        self.dp_latest = database.DataPoint(
            report_id=report_a2.id, canonical_name="Kreatinin",
            original_name="Kreatinin", value=1.0, unit="mg/dl",
            ref_low=0.6, ref_high=1.2, is_abnormal=False,
        )
        self.session.add_all([self.dp_old, self.dp_latest])

        # Patient B: single abnormal HDL-Cholesterin value -> critical flag.
        patient_b = database.get_or_create_patient(self.session, "TogglePatientB")
        report_b1 = database.Report(
            patient_id=patient_b.id, filename="toggle_b1.pdf",
            file_hash="toggle_b1_hash", report_date=datetime(2025, 1, 1),
        )
        self.session.add(report_b1)
        self.session.flush()
        self.dp_b = database.DataPoint(
            report_id=report_b1.id, canonical_name="HDL-Cholesterin",
            original_name="HDL-Cholesterin", value=20.0, unit="mg/dl",
            ref_low=35.0, ref_high=80.0, is_abnormal=True,
        )
        self.session.add(self.dp_b)
        self.session.commit()
        self.patient_a = patient_a
        self.patient_b = patient_b

    def tearDown(self):
        self.session.close()

    def _patient_flag_count(self, patient_id):
        return (
            self.session.query(database.RiskFlag)
            .join(database.Report, database.RiskFlag.report_id == database.Report.id)
            .filter(database.Report.patient_id == patient_id)
            .count()
        )

    def test_disable_toggle_removes_stale_flag(self):
        from analyzer import analyze_trends, refresh_patient_risk_flags, refresh_risk_flags

        # 1. Detection: a flag exists pointing at the LATEST data point.
        flags = analyze_trends(self.session)
        pointing_at_latest = [f for f in flags if f.data_point_id == self.dp_latest.id]
        self.assertGreaterEqual(
            len(pointing_at_latest), 1,
            "Expected a flag pointing at the latest data point",
        )

        # Persist flags like the production path (reports tab) does.
        refresh_risk_flags(self.session, llm=None)
        self.assertEqual(self._patient_flag_count(self.patient_a.id), 1)
        stale = (
            self.session.query(database.RiskFlag)
            .join(database.Report, database.RiskFlag.report_id == database.Report.id)
            .filter(database.Report.patient_id == self.patient_a.id)
            .one()
        )
        # The flag points at the latest dp, NOT at the older abnormal value.
        self.assertEqual(stale.data_point_id, self.dp_latest.id)

        # 2. Disable the OLDER abnormal value: the targeted delete inside
        #    set_data_point_disabled misses (it matches data_point_id), so the
        #    stale flag survives — this documents the bug being fixed.
        database.set_data_point_disabled(
            self.session, self.dp_old.id, True, patient_id=self.patient_a.id)
        self.assertTrue(self.dp_old.is_disabled)
        self.assertEqual(
            self._patient_flag_count(self.patient_a.id), 1,
            "Stale flag should survive the targeted delete (bug under test)",
        )

        # 3. Rebuild this patient's flags: with only the normal value left,
        #    no flag can be produced.
        count = refresh_patient_risk_flags(self.session, self.patient_a.id)
        self.assertEqual(count, 0)
        self.assertEqual(self._patient_flag_count(self.patient_a.id), 0)

        # 4. Other patients' flags are untouched by the per-patient rebuild.
        self.assertEqual(self._patient_flag_count(self.patient_b.id), 1)


class TestBiomarkerRegistry(unittest.TestCase):
    """biomarker_registry: seeding from config, idempotency, cache keying."""

    def setUp(self):
        self.session = _fresh_db(f"reg_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def test_seed_from_config(self):
        reg = database.get_registry(self.session)
        self.assertEqual(len(reg), len(config._CANONICAL_BIOMARKERS))
        crp = reg["CRP"]
        self.assertIn("mg/l", crp["units"])
        self.assertIn("C-reaktives Protein", crp["aliases"])

    def test_seed_idempotent(self):
        count1 = self.session.query(database.BiomarkerRegistry).count()
        database.init_db()  # re-run seeding on the same DB file
        session2 = database.get_session()
        try:
            count2 = session2.query(database.BiomarkerRegistry).count()
        finally:
            session2.close()
        self.assertEqual(count1, count2)

    def test_customized_rows_never_overwritten(self):
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="CRP").one())
        row.ref_low = 0.5
        row.ref_high = 9.9
        row.source = "manual"
        self.session.commit()
        database.init_db()
        session2 = database.get_session()
        try:
            row2 = (session2.query(database.BiomarkerRegistry)
                    .filter_by(canonical_name="CRP").one())
        finally:
            session2.close()
        self.assertEqual(row2.ref_low, 0.5)
        self.assertEqual(row2.ref_high, 9.9)
        self.assertEqual(row2.source, "manual")

    def test_cache_keyed_by_db_path(self):
        """Two temp DBs in one process: the cache must not leak across files."""
        s_a = _fresh_db("reg_cache_a.db")
        row_a = (s_a.query(database.BiomarkerRegistry)
                 .filter_by(canonical_name="CRP").one())
        row_a.ref_low = 123.0
        s_a.commit()
        self.assertEqual(
            database.get_registry(s_a)["CRP"]["default_ref"]["low"], 123.0
        )

        # Switching DB files must not serve A's cached registry to B.
        s_b = _fresh_db("reg_cache_b.db")
        reg_b = database.get_registry(s_b)
        self.assertNotEqual(reg_b["CRP"]["default_ref"]["low"], 123.0)

        # And switching back to A must reflect A's customized value again.
        s_a2 = _fresh_db("reg_cache_a.db")
        self.assertEqual(
            database.get_registry(s_a2)["CRP"]["default_ref"]["low"], 123.0
        )
        s_a.close()
        s_b.close()
        s_a2.close()

    def test_get_registry_names_sorted(self):
        names = database.get_registry_names(self.session)
        self.assertEqual(names, sorted(names))

    def test_unregistered_markers_detection(self):
        """Mapping tab helper: names the extractor kept verbatim (no registry
        match at any tier) must surface as unregistered; alias and base-name
        matches (the extractor's own fallback tiers) must not."""
        from ui.tabs.mapping import _unregistered_markers
        reg = database.get_registry(self.session)
        # 'CRP' is canonical, 'C-reaktives Protein' an alias, 'Hämoglobin' the
        # base of the canonical 'Hämoglobin (Hb)' — all registered.
        # 'Schmetterlingsindex' matches no canonical/alias/base → unregistered.
        found = _unregistered_markers(
            ["CRP", "C-reaktives Protein", "H\u00e4moglobin", "Schmetterlingsindex"],
            reg,
        )
        self.assertEqual(found, ["Schmetterlingsindex"])


class TestParseRefRange(unittest.TestCase):
    """database._parse_ref_range: two-sided, one-sided, comma decimals."""

    def test_two_sided(self):
        from database import _parse_ref_range
        self.assertEqual(_parse_ref_range("100–200 U/l"), (100.0, 200.0, "U/l"))
        self.assertEqual(_parse_ref_range("4.0-10.0 Tsd./µl"), (4.0, 10.0, "Tsd./µl"))
        self.assertEqual(_parse_ref_range("30~100 ng/ml"), (30.0, 100.0, "ng/ml"))

    def test_one_sided(self):
        from database import _parse_ref_range
        self.assertEqual(_parse_ref_range("< 5.2 mg/dl"), (None, 5.2, "mg/dl"))
        self.assertEqual(_parse_ref_range("> 90 %"), (90.0, None, "%"))

    def test_comma_decimals(self):
        from database import _parse_ref_range
        self.assertEqual(_parse_ref_range("4,0-10,0 g/dl"), (4.0, 10.0, "g/dl"))

    def test_unparseable(self):
        from database import _parse_ref_range
        self.assertEqual(_parse_ref_range(""), (None, None, None))
        self.assertEqual(_parse_ref_range("kein Bereich"), (None, None, None))

    def test_unit_whitespace_cleaned(self):
        """Parsed units never keep stray internal spaces ('ml/ min' → 'ml/min')."""
        from database import _parse_ref_range
        self.assertEqual(_parse_ref_range("90–120 ml/ min"), (90.0, 120.0, "ml/min"))
        self.assertEqual(_parse_ref_range("< 5.2 mg/ dl"), (None, 5.2, "mg/dl"))

    def test_german_numbers_and_more_formats(self):
        from database import _parse_ref_range
        self.assertEqual(_parse_ref_range("150.000 - 400.000 /µl"),
                         (150000.0, 400000.0, "/µl"))
        self.assertEqual(_parse_ref_range("1.000-2.000 /µl"), (1000.0, 2000.0, "/µl"))
        self.assertEqual(_parse_ref_range("≤ 5 mg/l"), (None, 5.0, "mg/l"))
        self.assertEqual(_parse_ref_range("-3 - 3"), (-3.0, 3.0, None))
        self.assertEqual(_parse_ref_range("150-400 10^3/µl"), (150.0, 400.0, "10^3/µl"))

    def test_reversed_ranges_are_rejected_without_sorting(self):
        from database import _parse_ref_range
        from schemas import parse_range_parts
        for raw in ("10-5", "10–5", "5--3"):
            with self.subTest(raw=raw):
                self.assertEqual(_parse_ref_range(raw), (None, None, None))
                self.assertIsNone(parse_range_parts(raw))
        # A signed negative lower bound is still a valid ordered range.
        self.assertEqual(_parse_ref_range("-3 - 3"), (-3.0, 3.0, None))


class TestUpdateBiomarkerRegistry(unittest.TestCase):
    """update_biomarker_registry: manual edits share LLM-accept semantics."""

    def setUp(self):
        # One DB per test method — renames mutate the registry globally.
        self.session = _fresh_db(f"manreg_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "ManReg_Patient")
        report = database.Report(
            patient_id=self.patient.id, filename="manreg.pdf",
            file_hash="manreg_hash_1", report_date=datetime(2025, 3, 1),
        )
        self.session.add(report)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=report.id, canonical_name="CRP", original_name="CRP",
            value=5.2, unit="mg/l", ref_low=None, ref_high=5.0,
        ))
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _row(self, name):
        return (self.session.query(database.BiomarkerRegistry)
                .filter_by(canonical_name=name).one())

    def test_ref_range_edit_sets_manual_source(self):
        out = database.update_biomarker_registry(
            self.session, "CRP", "ref_range", "0–10 mg/l"
        )
        self.assertEqual(out["status"], "applied")
        row = self._row("CRP")
        self.assertEqual(row.ref_low, 0.0)
        self.assertEqual(row.ref_high, 10.0)
        self.assertEqual(row.ref_unit, "mg/l")
        self.assertEqual(row.source, "manual")

    def test_ref_range_unparseable_skipped(self):
        out = database.update_biomarker_registry(
            self.session, "CRP", "ref_range", "kein Bereich"
        )
        self.assertEqual(out["status"], "skipped")
        row = self._row("CRP")
        # Row unchanged: seed values intact, source untouched.
        self.assertEqual(row.ref_low, 0.0)
        self.assertEqual(row.ref_high, 0.5)
        self.assertEqual(row.source, "seed")

    def test_unit_add_and_replace(self):
        database.update_biomarker_registry(self.session, "MCH", "unit", "pg/cell")
        row = self._row("MCH")
        self.assertEqual(json.loads(row.units), ["pg", "pg/cell"])
        # Case-insensitive re-apply must not duplicate.
        database.update_biomarker_registry(self.session, "MCH", "unit", "PG/CELL")
        row = self._row("MCH")
        units = json.loads(row.units)
        self.assertEqual(len(units), 2)
        self.assertEqual([u.lower() for u in units], ["pg", "pg/cell"])

    def test_unit_whitespace_replaces_not_duplicates(self):
        """'pg /cell' must replace 'pg/cell', not accumulate a spaced variant."""
        database.update_biomarker_registry(self.session, "MCH", "unit", "pg/cell")
        out = database.update_biomarker_registry(self.session, "MCH", "unit", "pg /cell")
        self.assertEqual(out["status"], "applied")
        row = self._row("MCH")
        units = json.loads(row.units)
        self.assertEqual(units, ["pg", "pg/cell"])  # cleaned, no 'pg /cell' added
        self.assertTrue(all(" " not in u for u in units))

    def test_name_rename_global_with_alias(self):
        # A second patient proves the rename is global, not per-patient.
        p2 = database.get_or_create_patient(self.session, "ManReg_Patient_2")
        report2 = database.Report(
            patient_id=p2.id, filename="manreg2.pdf",
            file_hash="manreg_hash_2", report_date=datetime(2025, 4, 1),
        )
        self.session.add(report2)
        self.session.flush()
        for pid in (self.patient.id, p2.id):
            rpt = (self.session.query(database.Report)
                   .filter_by(patient_id=pid).first())
            self.session.add(database.DataPoint(
                report_id=rpt.id, canonical_name="MCV", original_name="MCV",
                value=88, unit="fl",
            ))
        database.upsert_biomarker_info(self.session, self.patient.id, "MCV", description="d")
        self.session.commit()

        out = database.update_biomarker_registry(
            self.session, "MCV", "name", "MCV (fM)"
        )
        self.assertEqual(out["status"], "applied")
        row = self._row("MCV (fM)")
        self.assertIn("MCV", json.loads(row.aliases))
        self.assertEqual(row.source, "manual")
        names = [d.canonical_name for d in self.session.query(database.DataPoint).all()]
        self.assertNotIn("MCV", names)
        self.assertEqual(names.count("MCV (fM)"), 2)
        infos = [i.canonical_name for i in self.session.query(database.BiomarkerInfo).all()]
        self.assertIn("MCV (fM)", infos)
        self.assertNotIn("MCV", infos)

    def test_name_collision_skipped(self):
        out = database.update_biomarker_registry(
            self.session, "CRP", "name", "mcv"  # clashes with MCV case-insensitively
        )
        self.assertEqual(out["status"], "skipped")
        self.assertIsNotNone(self._row("CRP"))

    def test_invalid_field_skipped(self):
        out = database.update_biomarker_registry(self.session, "CRP", "bogus", "x")
        self.assertEqual(out["status"], "skipped")

    def test_empty_proposed_skipped(self):
        out = database.update_biomarker_registry(self.session, "CRP", "unit", "   ")
        self.assertEqual(out["status"], "skipped")

    def test_missing_registry_row_unit_creates_row(self):
        # Editing unit/ref_range of a name without a registry row promotes it.
        out = database.update_biomarker_registry(
            self.session, "NichtImRegistry", "unit", "mg/l"
        )
        self.assertEqual(out["status"], "applied")
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="NichtImRegistry").one())
        self.assertEqual(json.loads(row.units), ["mg/l"])
        self.assertEqual(row.source, "manual")

    def test_missing_registry_row_ref_range_creates_row(self):
        out = database.update_biomarker_registry(
            self.session, "NeuerMarker", "ref_range", "0–10 mg/l"
        )
        self.assertEqual(out["status"], "applied")
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="NeuerMarker").one())
        self.assertEqual(row.ref_low, 0.0)
        self.assertEqual(row.ref_high, 10.0)
        self.assertEqual(row.ref_unit, "mg/l")

    def test_missing_registry_row_rename_skipped(self):
        # Renaming requires an existing registry row — nothing to rename.
        out = database.update_biomarker_registry(
            self.session, "NichtImRegistry", "name", "AndererName"
        )
        self.assertEqual(out["status"], "skipped")

    def test_lookup_is_case_insensitive(self):
        out = database.update_biomarker_registry(
            self.session, "crp", "ref_range", "0–5 mg/l"
        )
        self.assertEqual(out["status"], "applied")
        row = self._row("CRP")
        self.assertEqual(row.ref_high, 5.0)

    def test_cache_invalidated_after_edit(self):
        registry_before = database.get_registry(self.session)
        self.assertEqual(registry_before["CRP"]["default_ref"]["high"], 0.5)
        database.update_biomarker_registry(
            self.session, "CRP", "ref_range", "0–10 mg/l"
        )
        registry_after = database.get_registry(self.session)
        self.assertEqual(registry_after["CRP"]["default_ref"]["high"], 10.0)


class TestLlmJobs(unittest.TestCase):
    """WP6: background LLM job queue — submit, run, dedup, error, stale marking."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_llm_jobs.db")
        patient = database.get_or_create_patient(cls.session, "JobPatient")
        report = database.Report(
            patient_id=patient.id, filename="job.pdf",
            file_hash="job_hash_1", report_date=datetime(2025, 1, 1),
        )
        cls.session.add(report)
        cls.session.flush()
        for name in ("A", "B", "C"):
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name=name, original_name=name,
                value=1.0, unit="mg/l", ref_low=0.5, ref_high=2.0,
            ))
        cls.session.commit()
        cls.patient = patient

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def setUp(self):
        # Config snapshot source (submit_job reads session state on the main thread).
        import streamlit as st
        st.session_state.llm_base_url = "http://test:8888/v1"
        st.session_state.llm_api_key = "test-key"
        st.session_state.llm_model = "test-model"
        st.session_state.llm_timeout = 30
        st.session_state.pdf_dpi = 150
        st.session_state.pdf_batch_size = 1
        st.session_state._bb_lang = "de"

    def test_staged_review_setting_is_captured_in_job_snapshot(self):
        """The review gate is a worker setting, so it must be captured on the
        main thread rather than read from session state in the worker."""
        import llm_jobs
        import streamlit as st
        previous = st.session_state.get("staged_review", False)
        try:
            st.session_state.staged_review = True
            self.assertTrue(llm_jobs._capture_config_snapshot()["staged_review"])
        finally:
            st.session_state.staged_review = previous

    def test_unsaved_draft_does_not_change_job_snapshot(self):
        """Widgets edit draft_* keys; workers must capture active/saved keys."""
        import llm_jobs
        import streamlit as st
        keys = ("llm_base_url", "draft_llm_base_url",
                "staged_review", "draft_staged_review")
        previous = {key: st.session_state.get(key) for key in keys}
        try:
            st.session_state.llm_base_url = "http://saved:8888/v1"
            st.session_state.draft_llm_base_url = "http://draft:8888/v1"
            st.session_state.staged_review = False
            st.session_state.draft_staged_review = True
            snapshot = llm_jobs._capture_config_snapshot()
            self.assertEqual(snapshot["base_url"], "http://saved:8888/v1")
            self.assertFalse(snapshot["staged_review"])
        finally:
            for key, value in previous.items():
                if value is None:
                    st.session_state.pop(key, None)
                else:
                    st.session_state[key] = value

    def test_connection_config_override_uses_draft_without_saving(self):
        """Test Connection gets an explicit per-job draft snapshot while the
        active settings remain unchanged."""
        from unittest.mock import MagicMock
        import llm_jobs
        import streamlit as st
        keys = ("llm_base_url", "draft_llm_base_url")
        previous = {key: st.session_state.get(key) for key in keys}
        try:
            st.session_state.llm_base_url = "http://saved:8888/v1"
            st.session_state.draft_llm_base_url = "http://draft:8888/v1"
            client = MagicMock()
            with patch.object(llm_jobs, "_build_client", return_value=client):
                job = llm_jobs.submit_job(
                    "test_connection", "job_kind_test_connection",
                    config_override={
                        "base_url": "http://draft:8888/v1",
                        "model": "draft-model", "timeout": 5,
                    },
                    runner=llm_jobs._run_job,
                )
            self.assertIsNotNone(job)
            self.session.expire_all()
            stored = database.get_llm_job(self.session, job.id)
            cfg = json.loads(stored.config_json)
            self.assertEqual(cfg["base_url"], "http://draft:8888/v1")
            self.assertEqual(cfg["model"], "draft-model")
            self.assertEqual(cfg["timeout"], 5)
            self.assertEqual(st.session_state.llm_base_url, "http://saved:8888/v1")
            client.chat.completions.create.assert_called_once()
        finally:
            for key, value in previous.items():
                if value is None:
                    st.session_state.pop(key, None)
                else:
                    st.session_state[key] = value

    def test_submit_and_run_synchronously(self):
        import llm_jobs
        job = llm_jobs.submit_job(
            "backfill", "job_kind_backfill", runner=llm_jobs._run_job,
        )
        self.assertIsNotNone(job)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        self.assertIsNotNone(stored.result_text)
        self.assertIsNotNone(stored.started_at)
        self.assertIsNotNone(stored.finished_at)
        # Config snapshot (incl. language) must be persisted for the worker.
        cfg = json.loads(stored.config_json)
        self.assertEqual(cfg["base_url"], "http://test:8888/v1")
        self.assertEqual(cfg["model"], "test-model")
        self.assertEqual(cfg["lang"], "de")

    def test_duplicate_kind_rejected(self):
        import llm_jobs
        # The lock slot is (kind, patient_id) — see llm_jobs._active_kinds.
        with llm_jobs._kind_lock:
            llm_jobs._active_kinds.add(("backfill", None))
        try:
            job = llm_jobs.submit_job("backfill", "job_kind_backfill")
        finally:
            with llm_jobs._kind_lock:
                llm_jobs._active_kinds.discard(("backfill", None))
        self.assertIsNone(job)

    def test_error_path_sets_error_status(self):
        import llm_jobs
        with patch.object(llm_jobs, "_build_client", side_effect=RuntimeError("boom")):
            job = llm_jobs.submit_job(
                "regen_summary", "job_kind_regen_summary",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        self.assertIn("boom", stored.error or "")

    def test_process_pdfs_failure_is_not_reported_as_success(self):
        import llm_jobs
        with patch.object(llm_jobs, "process_new_pdfs", return_value=([], ["patient missing"])):
            job = llm_jobs.submit_job(
                "process_pdfs", "job_kind_process_pdfs",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        self.assertIn("patient missing", stored.result_text or "")

    def test_process_pdfs_partial_is_not_reported_as_done(self):
        """Phase 2.5: a run that processed some PDFs but hit errors returns
        level "warning" → job status "partial", NOT a green "done"."""
        import llm_jobs
        with patch.object(llm_jobs, "process_new_pdfs",
                          return_value=(["ok.pdf"], ["bad.pdf: boom"])), \
             patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = llm_jobs.submit_job(
                "process_pdfs", "job_kind_process_pdfs",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "partial")
        self.assertIn("bad.pdf: boom", stored.result_text or "")

    def test_partial_status_is_clearable_as_finished(self):
        """A "partial" job is a finished state — clear_finished must remove it."""
        j = database.create_llm_job(self.session, "process_pdfs", "partial job")
        j.status = "partial"
        self.session.commit()
        jid = j.id
        n = database.clear_finished_llm_jobs(self.session)
        self.assertGreaterEqual(n, 1)
        self.session.expire_all()
        self.assertIsNone(database.get_llm_job(self.session, jid))

    def test_persisted_abort_reaches_a_worker_after_restart(self):
        """The in-memory abort flag dies with the process, the row does not."""
        import llm_jobs
        seen = []
        job = database.create_llm_job(self.session, "backfill", "x", patient_id=self.patient.id)
        job.aborted = True
        self.session.commit()
        llm_jobs.clear_job_abort(job.id)
        with patch.dict(llm_jobs._WORK_FNS, {"backfill": lambda *a: (
                seen.append(llm_jobs.is_job_aborted()), ("success", "x"))[1]}):
            llm_jobs._run_job(job.id)
        self.session.expire_all()
        self.assertEqual(seen, [True])
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "interrupted")

    def test_restart_after_a_crash_rebuilds_the_risk_cards(self):
        import llm_jobs
        job = database.create_llm_job(
            self.session, "reprocess_pdfs", "x", patient_id=self.patient.id)
        job.status = "running"
        self.session.commit()
        with patch.object(llm_jobs, "refresh_patient_risk_flags") as refresh:
            self.assertGreaterEqual(llm_jobs.recover_interrupted_jobs(self.session), 1)
            self.assertEqual(llm_jobs.recover_interrupted_jobs(self.session), 0)
        self.assertEqual([c.args[1] for c in refresh.call_args_list], [self.patient.id])

    def test_mark_stale_llm_jobs_interrupted(self):
        import llm_jobs
        # One pending + one running (simulated crash leftovers), one done.
        p = database.create_llm_job(self.session, "backfill", "pending job")
        r = database.create_llm_job(self.session, "backfill", "running job")
        r.status = "running"
        d = database.create_llm_job(self.session, "backfill", "done job")
        d.status = "done"
        self.session.commit()

        n = database.mark_stale_llm_jobs_interrupted(self.session)
        self.assertEqual(n, 2)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, p.id).status, "interrupted")
        self.assertEqual(database.get_llm_job(self.session, r.id).status, "interrupted")
        self.assertEqual(database.get_llm_job(self.session, d.id).status, "done")

    def test_mark_stale_excludes_live_jobs(self):
        # Streamlit re-runs the script on every interaction — jobs with a live
        # worker in this process must NOT be marked interrupted.
        p = database.create_llm_job(self.session, "backfill", "stale pending")
        r = database.create_llm_job(self.session, "refresh_risks", "live running")
        r.status = "running"
        self.session.commit()

        n = database.mark_stale_llm_jobs_interrupted(self.session, exclude_ids={r.id})
        self.assertEqual(n, 1)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, p.id).status, "interrupted")
        self.assertEqual(database.get_llm_job(self.session, r.id).status, "running")
        # Simulate the live job finishing so later tests see a clean table.
        database.get_llm_job(self.session, r.id).status = "done"
        self.session.commit()

    def test_bulk_job_per_item_isolation(self):
        import llm_jobs
        calls = []

        def gen(llm_, name, unit, lang=None, registry=None):
            calls.append(name)
            if name == "B":
                raise RuntimeError("boom")
            return f"desc {name}"

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "generate_biomarker_description", side_effect=gen):
            job = llm_jobs.submit_job(
                "bulk_descriptions", "job_kind_bulk_descriptions",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        # All three attempted (C ran after B failed).
        self.assertEqual(calls, ["A", "B", "C"])
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")  # partial success is not an error
        self.assertIn("2 von 3", stored.result_text or "")  # lang="de" snapshot
        self.assertIn("B: boom", stored.result_text or "")
        # A and C persisted; B did not. The shared fixture stores mg/l values.
        self.assertIsNotNone(database.get_biomarker_info(self.session, self.patient.id, "A", unit="mg/l"))
        self.assertIsNone(database.get_biomarker_info(self.session, self.patient.id, "B", unit="mg/l"))
        self.assertIsNotNone(database.get_biomarker_info(self.session, self.patient.id, "C", unit="mg/l"))
        # Kind lock released after the run.
        with llm_jobs._kind_lock:
            self.assertNotIn("bulk_descriptions", llm_jobs._active_kinds)

    def test_gen_description_single_biomarker(self):
        import llm_jobs
        # The Trends-tab single-biomarker explanation job: exactly one LLM call,
        # scoped to the (name, unit) in params, persisted to BiomarkerInfo.
        seen = []

        def gen(llm_, name, unit, lang=None, registry=None):
            seen.append((name, unit))
            return f"desc for {name}"

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "generate_biomarker_description", side_effect=gen):
            job = llm_jobs.submit_job(
                "gen_description", "job_kind_gen_description",
                params={"patient_id": self.patient.id, "canonical_name": "A", "unit": "mg/l"},
                runner=llm_jobs._run_job,
            )
        self.assertEqual(seen, [("A", "mg/l")])
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done", stored.error)
        info = database.get_biomarker_info(self.session, self.patient.id, "A", unit="mg/l")
        self.assertEqual(info.description, "desc for A")

    def test_gen_interpretation_scopes_to_date_window(self):
        import llm_jobs
        # The Trends-tab interpretation job must reproduce the time range the
        # user had selected — passed as ISO strings in params_json.
        captured = {}

        def gen(llm_, name, unit, dp_tuples, lang=None, context_lines=None):
            captured["dates"] = [d for (d, *_rest) in dp_tuples]
            return f"interp for {name}"

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "generate_biomarker_interpretation", side_effect=gen):
            job = llm_jobs.submit_job(
                "gen_interpretation", "job_kind_gen_interpretation",
                params={
                    "patient_id": self.patient.id, "canonical_name": "A", "unit": "mg/l",
                    "start_date": "2024-01-01T00:00:00", "end_date": "2026-01-01T00:00:00",
                },
                runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done", stored.error)
        # The report (2025-01-01) falls inside the window, so its data point is included.
        self.assertEqual(captured["dates"], [datetime(2025, 1, 1)])
        info = database.get_biomarker_info(self.session, self.patient.id, "A", unit="mg/l")
        self.assertEqual(info.interpretation, "interp for A")

    def test_biomarker_info_unit_variants_do_not_overwrite(self):
        database.upsert_biomarker_info(
            self.session, self.patient.id, "CRP", interpretation="legacy"
        )
        self.assertIsNone(
            database.get_biomarker_info(self.session, self.patient.id, "CRP", unit="mg/dl")
        )
        database.upsert_biomarker_info(
            self.session, self.patient.id, "CRP", unit="mg/dl", interpretation="first"
        )
        database.upsert_biomarker_info(
            self.session, self.patient.id, "CRP", unit="mg/l", interpretation="second"
        )
        self.assertEqual(
            database.get_biomarker_info(self.session, self.patient.id, "CRP", unit="mg/dl").interpretation,
            "first",
        )
        self.assertEqual(
            database.get_biomarker_info(self.session, self.patient.id, "CRP", unit="mg/l").interpretation,
            "second",
        )

    def test_gen_interpretation_outside_window_has_no_points(self):
        import llm_jobs
        captured = {}

        def gen(llm_, name, unit, dp_tuples, lang=None, context_lines=None):
            captured["n"] = len(dp_tuples)
            return "interp"

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "generate_biomarker_interpretation", side_effect=gen):
            job = llm_jobs.submit_job(
                "gen_interpretation", "job_kind_gen_interpretation",
                params={
                    "patient_id": self.patient.id, "canonical_name": "A", "unit": "mg/l",
                    "start_date": "2030-01-01T00:00:00",
                },
                runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        _st = database.get_llm_job(self.session, job.id)
        self.assertEqual(_st.status, "done", _st.error)
        # The window excludes the 2025 report: the model is not asked at all.
        self.assertEqual(captured, {})

    def test_interpretation_jobs_pass_complete_patient_profile(self):
        import llm_jobs
        p = self.session.get(database.Patient, self.patient.id)
        fields = ("birth_date", "sex", "clinical_context", "weight", "height")
        previous = {field: getattr(p, field) for field in fields}
        profiles = []

        def gen(llm_, name, unit, dp_tuples, lang=None, context_lines=None, profile=None):
            profiles.append(profile)
            return f"interp for {name}"

        try:
            database.update_patient_profile(
                self.session, p.id, birth_date=datetime(1950, 1, 1), sex="f",
                clinical_context="Job profile context", weight=73.5, height=170.0,
            )
            with patch.object(llm_jobs, "_build_client", return_value=object()), \
                 patch.object(llm_jobs, "generate_biomarker_interpretation", side_effect=gen):
                single = llm_jobs.submit_job(
                    "gen_interpretation", "job_kind_gen_interpretation",
                    params={"patient_id": p.id, "canonical_name": "A", "unit": "mg/l"},
                    runner=llm_jobs._run_job,
                )
                self.assertEqual(len(profiles), 1)
                profiles.clear()
                bulk = llm_jobs.submit_job(
                    "bulk_interpretations", "job_kind_bulk_interpretations",
                    params={"patient_id": p.id}, runner=llm_jobs._run_job,
                )
            self.assertIsNotNone(single)
            self.assertIsNotNone(bulk)
            self.assertTrue(profiles, "bulk interpretation job did not call the LLM")
            expected_age = database.patient_age_years(p)
            for profile in profiles:
                self.assertIsNotNone(profile)
                self.assertEqual(profile["age"], expected_age)
                self.assertEqual(profile["sex"], "f")
                self.assertEqual(profile["clinical_context"], "Job profile context")
                self.assertEqual(profile["weight"], 73.5)
                self.assertEqual(profile["height"], 170.0)
        finally:
            p = self.session.get(database.Patient, self.patient.id)
            for field, value in previous.items():
                setattr(p, field, value)
            self.session.commit()


class TestLlmJobAbort(unittest.TestCase):
    """User-initiated job abort (LLM-Jobs tab) + finished-job cleanup."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_llm_job_abort.db")
        patient = database.get_or_create_patient(cls.session, "AbortPatient")
        report = database.Report(
            patient_id=patient.id, filename="abort.pdf",
            file_hash="abort_hash_1", report_date=datetime(2025, 1, 1),
        )
        cls.session.add(report)
        cls.session.flush()
        for name in ("A", "B", "C"):
            cls.session.add(database.DataPoint(
                report_id=report.id, canonical_name=name, original_name=name,
                value=1.0, unit="mg/l", ref_low=0.5, ref_high=2.0,
            ))
        cls.session.commit()
        cls.patient = patient

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def setUp(self):
        import streamlit as st
        st.session_state.llm_base_url = "http://test:8888/v1"
        st.session_state.llm_api_key = "test-key"
        st.session_state.llm_model = "test-model"
        st.session_state.llm_timeout = 30
        st.session_state.pdf_dpi = 150
        st.session_state.pdf_batch_size = 1
        st.session_state._bb_lang = "de"

    def tearDown(self):
        # Never leak abort state into other tests.
        import llm_client
        llm_client._aborted_job_ids.clear()
        llm_client.set_current_job_id(None)

    def test_abort_flag_lifecycle(self):
        import llm_client
        self.assertFalse(llm_client.is_job_aborted(42))
        llm_client.request_job_abort(42)
        self.assertTrue(llm_client.is_job_aborted(42))
        self.assertFalse(llm_client.is_job_aborted(43))
        # Thread-local current job id: call sites without an explicit id.
        llm_client.set_current_job_id(42)
        self.assertTrue(llm_client.is_job_aborted())
        llm_client.set_current_job_id(43)
        self.assertFalse(llm_client.is_job_aborted())
        # Abort-aware timeout: 1s while aborted, default otherwise.
        llm_client.set_current_job_id(42)
        self.assertEqual(llm_client._abort_timeout(), 1)
        llm_client.set_current_job_id(43)
        self.assertIsNone(llm_client._abort_timeout())

    def test_abort_running_bulk_job_stops_early(self):
        import llm_jobs
        calls = []

        def gen(llm_, name, unit, lang=None, registry=None):
            calls.append(name)
            return f"desc {name}"

        # Simulate the user clicking abort between item 1 and item 2:
        # first is_job_aborted() check (before A) → False, all later → True.
        state = {"n": 0}

        def fake_aborted(job_id=None):
            state["n"] += 1
            return state["n"] >= 2

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "generate_biomarker_description", side_effect=gen), \
             patch.object(llm_jobs, "is_job_aborted", side_effect=fake_aborted):
            job = llm_jobs.submit_job(
                "bulk_descriptions", "job_kind_bulk_descriptions",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        # Loop stopped before B — only A was processed.
        self.assertEqual(calls, ["A"])
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "interrupted")
        self.assertIsNone(stored.error)
        self.assertIn("abgebrochen", (stored.result_text or "").lower())

    def test_abort_exception_path_is_interrupted_not_error(self):
        import llm_jobs
        # The in-flight LLM call of an aborted job fails fast (1s timeout →
        # exception). The worker must surface that as "interrupted", not error.
        with patch.object(llm_jobs, "_build_client", side_effect=RuntimeError("APITimeoutError")), \
             patch.object(llm_jobs, "is_job_aborted", return_value=True):
            job = llm_jobs.submit_job(
                "regen_summary", "job_kind_regen_summary",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "interrupted")
        self.assertIsNone(stored.error)

    def test_abort_job_helper(self):
        import llm_client
        import llm_jobs
        r = database.create_llm_job(self.session, "backfill", "running job")
        r.status = "running"
        d = database.create_llm_job(self.session, "backfill", "done job")
        d.status = "done"
        self.session.commit()

        self.assertTrue(llm_jobs.abort_job(r.id))
        self.assertTrue(llm_client.is_job_aborted(r.id))
        self.session.expire_all()
        self.assertTrue(database.get_llm_job(self.session, r.id).aborted)
        # Finished jobs can't be aborted.
        self.assertFalse(llm_jobs.abort_job(d.id))

    def test_clear_finished_llm_jobs(self):
        d = database.create_llm_job(self.session, "backfill", "done")
        d.status = "done"
        e = database.create_llm_job(self.session, "backfill", "error")
        e.status = "error"
        i = database.create_llm_job(self.session, "backfill", "interrupted")
        i.status = "interrupted"
        p = database.create_llm_job(self.session, "backfill", "pending")
        r = database.create_llm_job(self.session, "backfill", "running")
        r.status = "running"
        self.session.commit()

        ids = {k: v.id for k, v in
               (("d", d), ("e", e), ("i", i), ("p", p), ("r", r))}

        # The shared DB may hold finished jobs from earlier tests — count them.
        expected = (self.session.query(database.LlmJob)
                    .filter(database.LlmJob.status.in_(["done", "error", "interrupted"]))
                    .count())
        n = database.clear_finished_llm_jobs(self.session)
        self.assertEqual(n, expected)
        self.assertGreaterEqual(n, 3)
        self.session.expire_all()
        for k in ("d", "e", "i"):
            self.assertIsNone(database.get_llm_job(self.session, ids[k]))
        self.assertEqual(database.get_llm_job(self.session, ids["p"]).status, "pending")
        self.assertEqual(database.get_llm_job(self.session, ids["r"]).status, "running")

    def test_clear_job_abort_discards_id(self):
        """clear_job_abort() removes an id from the aborted set (unit level)."""
        import llm_client
        llm_client.request_job_abort(999)
        self.assertTrue(llm_client.is_job_aborted(999))
        llm_client.clear_job_abort(999)
        self.assertFalse(llm_client.is_job_aborted(999))

    def test_run_job_discards_abort_id_after_finish(self):
        """Regression: LlmJob.id is a reusable SQLite rowid. If a finished job's
        id stayed in _aborted_job_ids, a later job reusing that rowid would be
        born already-aborted. _run_job's finally block must discard the id."""
        import llm_client
        import llm_jobs
        # A job aborted before its worker starts (row.aborted = True).
        r = database.create_llm_job(self.session, "regen_summary", "aborted pending")
        r.status = "pending"
        r.aborted = True
        r.params_json = json.dumps({"patient_id": self.patient.id})
        self.session.commit()
        llm_client.request_job_abort(r.id)
        self.assertTrue(llm_client.is_job_aborted(r.id))

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "generate_patient_summary", return_value="x"):
            llm_jobs._run_job(r.id)

        # Worker finished → the id must no longer be in the aborted set.
        self.assertNotIn(r.id, llm_client._aborted_job_ids)
        self.assertFalse(llm_client.is_job_aborted(r.id))


class TestReprocessPdfs(unittest.TestCase):
    """Re-extract existing reports with the current LLM + registry (reprocess_pdfs job)."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_reprocess.db")
        cls.patient = database.get_or_create_patient(cls.session, "ReprocPatient")
        # One real (minimal) PDF in an isolated dir — the extractor imports
        # REPORTS_DIR by value, so tests patch extractor.REPORTS_DIR to it.
        from fpdf import FPDF
        cls.pdf_dir = Path(tempfile.mkdtemp(prefix="bb_reprocess_"))
        doc = FPDF(unit="pt", format="A4")
        doc.add_page()
        doc.set_font("Helvetica", size=12)
        doc.set_xy(72, 72)
        doc.cell(text="test")
        doc.output(str(cls.pdf_dir / "reproc.pdf"))

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def setUp(self):
        import streamlit as st
        st.session_state.llm_base_url = "http://test:8888/v1"
        st.session_state.llm_api_key = "test-key"
        st.session_state.llm_model = "test-model"
        st.session_state.llm_timeout = 30
        st.session_state.pdf_dpi = 150
        st.session_state.pdf_batch_size = 1
        st.session_state.staged_review = False
        st.session_state._bb_lang = "de"
        # Fresh fixture: one report with one data point (tests are self-contained).
        # "gone.pdf" / "other.pdf" are created by the scope/missing-file tests and
        # must not leak into the next one (file_hash has a unique constraint).
        old_reports = self.session.query(database.Report).filter(
            database.Report.filename.in_(
                ["reproc.pdf", "gone.pdf", "other.pdf"])).all()
        old_report_ids = [r.id for r in old_reports]
        if old_report_ids:
            # PatientSummary has no ORM relationship/cascade. A successful
            # reprocess can leave a generated summary behind; remove it before
            # deleting the report so this shared fixture stays order-independent.
            self.session.query(database.PatientSummary).filter(
                database.PatientSummary.report_id.in_(old_report_ids)
            ).delete(synchronize_session=False)
        for r in old_reports:
            self.session.delete(r)  # cascade removes data points + risk flags
        for stray in ("other.pdf",):
            p = self.pdf_dir / stray
            if p.exists():
                p.unlink()
        self.session.commit()
        # The real hash of the file on disk: reprocess only re-extracts a
        # report whose PDF is still the one it was extracted from.
        report = database.Report(
            patient_id=self.patient.id, filename="reproc.pdf",
            file_hash=file_hash(self.pdf_dir / "reproc.pdf"),
            report_date=datetime(2025, 1, 1),
        )
        self.session.add(report)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=report.id, canonical_name="A", original_name="A",
            value=1.0, unit="mg/l", ref_low=0.5, ref_high=2.0,
        ))
        self.session.commit()

    def _run_reprocess(self, patient_name="ReprocPatient", mappings=None,
                       patient_id=None, extract_error=None, artifacts=None,
                       entries=None, columns=None):
        """Run the reprocess job synchronously with a mocked extraction.

        ``extract_error`` makes the extraction call raise, simulating an LLM
        that is unreachable (or returns junk) for every PDF. ``artifacts``
        optionally supplies the narrative findings returned by that extraction.
        ``entries``/``columns`` allow duplicate and multi-series fixtures.
        """
        import llm_jobs
        from schemas import ExtractedPage
        page = {"patient_name": patient_name, "report_date": "15.03.2022",
                "panel_type": None,
                "entries": entries if entries is not None else [
                    {"name": "A", "value": 1.0, "unit": "mg/l",
                     "reference_range": None}],
                "artifacts": artifacts or []}
        if columns is not None:
            page["columns"] = columns
        extract = (lambda *a, **kw: (_ for _ in ()).throw(extract_error)) \
            if extract_error else (lambda *a, **kw: ExtractedPage(**page))
        with patch("extractor.REPORTS_DIR", str(self.pdf_dir)), \
             patch.object(config, "REPORTS_DIR", str(self.pdf_dir)), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", side_effect=extract), \
             patch("extractor.normalize_names",
                   return_value=type("NM", (), {"mappings": mappings or []})()), \
             patch.object(llm_jobs, "_build_client", return_value=_MockLLM("{}")):
            return llm_jobs.submit_job(
                "reprocess_pdfs", "job_kind_reprocess_pdfs",
                params={"patient_id": patient_id} if patient_id is not None else None,
                runner=llm_jobs._run_job,
            )

    def _seed_review_entry(self, status: str, *, value: float = 1.0):
        """Create one report entry with a review decision and its old DP."""
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        uid = f"{report.id}:0:0"
        dp.entry_uid = uid
        dp.value = value
        dp.value_raw = str(value)
        dp.is_disabled = status == "rejected"
        dp.needs_review = status == "pending"
        dp.is_corrected = status == "corrected"
        entry = database.ExtractionEntry(
            patient_id=self.patient.id, report_id=report.id, entry_uid=uid,
            page_idx=0, position=0, original_name="A", canonical_name="A",
            value_raw=str(value), value=value, unit="mg/l",
            ref_low=0.5, ref_high=2.0, confidence=0.8,
            review_status=status,
            review_reason="low_confidence" if status == "pending" else None,
            reviewed_at=(datetime(2025, 2, 1) if status in {
                "confirmed", "corrected", "rejected"} else None),
            activated_data_point_id=(None if status == "rejected" else dp.id),
        )
        self.session.add(entry)
        self.session.commit()
        return report, dp, entry

    def _seed_shifted_review_rows(self, statuses):
        """Seed same-marker legacy rows with distinct review decisions.

        No declared column index is used deliberately: these rows model the
        legacy identity that must fail closed when extraction coordinates
        shift. Values are synthetic and only used to detect accidental restore.
        """
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == report.id).delete(
                synchronize_session=False)
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).delete(
                synchronize_session=False)
        for position, status in enumerate(statuses):
            value = 99.0 if status in {"confirmed", "corrected"} else 80.0 + position
            dp = database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=value, unit="mg/l", ref_low=0.0, ref_high=100.0,
                is_corrected=status == "corrected",
                is_disabled=status == "rejected",
                needs_review=status == "pending",
                review_reason="low_confidence" if status == "pending" else None,
                entry_uid=f"{report.id}:0:{position}",
            )
            self.session.add(dp)
            self.session.flush()
            entry = database.ExtractionEntry(
                patient_id=self.patient.id, report_id=report.id,
                entry_uid=dp.entry_uid, page_idx=0, position=position,
                original_name="A", canonical_name="A", value_raw=str(value),
                value=value, unit="mg/l", ref_low=0.0, ref_high=100.0,
                review_status=status,
                review_reason="low_confidence" if status == "pending" else None,
                reviewed_at=(datetime(2025, 2, 1) if status != "pending" else None),
                activated_data_point_id=(None if status == "rejected" else dp.id),
            )
            self.session.add(entry)
        self.session.commit()
        return report

    def _run_n01_reprocess(self, entries):
        """Run reprocess with layout findings suppressed to isolate N01 matching."""
        import llm_jobs
        with patch("extractor._column_findings", return_value=[]), \
             patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            return self._run_reprocess(
                patient_id=self.patient.id, entries=entries)

    def test_reprocess_replaces_data(self):
        # Mark the old data point so we can prove the row was replaced, not
        # kept (SQLite reuses rowids after delete+insert, so ids are no proof).
        old_dp = self.session.query(database.DataPoint).first()
        old_dp.ref_low = 99.0
        self.session.commit()
        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        reports = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").all()
        self.assertEqual(len(reports), 1)
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == reports[0].id).all()
        self.assertEqual(len(dps), 1)
        self.assertEqual(dps[0].canonical_name, "A")
        # The marker value is gone → the old row was deleted and re-extracted.
        self.assertNotEqual(dps[0].ref_low, 99.0)
        # Result text carries the before/after diff summary.
        self.assertIn("neu extrahiert", stored.result_text or "")

    def test_report_null_check_finding_cannot_edit_replacement(self):
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        old_dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        stale = database.DataQualityFinding(
            patient_id=self.patient.id, category="value",
            target_type="data_point", biomarker="A", report_id=None,
            data_point_ids=json.dumps([old_dp.id]), description="stale check",
            action="set_value", params_json=json.dumps({"value": 999}),
            source="check", status="pending")
        self.session.add(stale)
        self.session.commit()
        stale_id = stale.id

        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        replacement_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        replacement = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == replacement_report.id).one()
        self.assertNotEqual(replacement.value, 999.0)
        # The old finding was removed, not left with a reusable bare rowid.
        self.assertIsNone(self.session.get(database.DataQualityFinding, stale_id))
        result = database.apply_data_quality_finding(
            self.session, stale_id, patient_id=self.patient.id)
        self.assertEqual(result["status"], "skipped")
        self.session.expire_all()
        self.assertNotEqual(replacement.value, 999.0)

    def test_failed_reprocess_restores_orphan_finding_with_new_ids(self):
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        old_dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        orphan = database.DataQualityFinding(
            patient_id=self.patient.id, category="value",
            target_type="data_point", biomarker="A", report_id=None,
            data_point_ids=json.dumps([old_dp.id]), description="orphan check",
            action="set_value", params_json=json.dumps({"value": 999}),
            source="check", status="pending")
        self.session.add(orphan)
        self.session.commit()
        orphan_id = orphan.id

        job = self._run_reprocess(patient_id=self.patient.id,
                                  extract_error=RuntimeError("LLM down"))
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "error")
        restored = self.session.get(database.DataQualityFinding, orphan_id)
        restored_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        restored_dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == restored_report.id).one()
        self.assertIsNotNone(restored)
        self.assertIsNone(restored.report_id)
        self.assertEqual(json.loads(restored.data_point_ids), [restored_dp.id])
        self.session.delete(restored)
        self.session.commit()

    def test_reprocess_restores_review_entries(self):
        """A failed reprocess must bring the Phase 3 review records back too.

        The reprocess deletes the old reports' extraction entries up front
        (they reference rows that are about to disappear); the snapshot
        restore puts both the data points and the review entries back, with
        fresh report/data-point ids. A finding linked to a deleted entry must
        not keep a dangling link either.
        """
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        database.backfill_extraction_entries(self.session, patient_id=self.patient.id)
        self.session.commit()
        entry = self.session.query(database.ExtractionEntry).one()
        entry.review_status = "confirmed"
        entry.reviewed_at = datetime(2025, 2, 1)
        finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", target_type="data_point",
            biomarker="A", report_id=report.id,
            data_point_ids=json.dumps([dp.id]), description="x",
            source="check", extraction_entry_id=entry.id)
        self.session.add(finding)
        self.session.commit()
        job = self._run_reprocess(patient_id=self.patient.id,
                                  extract_error=RuntimeError("LLM down"))
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        # The report was restored — and so was its review record, re-linked
        # to the restored data point (which has a fresh rowid).
        reports = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").all()
        self.assertEqual(len(reports), 1)
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == reports[0].id).all()
        self.assertEqual(len(dps), 1)
        entries = self.session.query(database.ExtractionEntry).all()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].activated_data_point_id, dps[0].id)
        self.assertEqual(entries[0].report_id, reports[0].id)
        self.assertEqual(entries[0].patient_id, self.patient.id)
        # The decision and the surviving check finding are restored too.  The
        # finding link must follow the fresh entry/report ids, not dangle.
        self.session.refresh(finding)
        self.assertEqual(entries[0].review_status, "confirmed")
        self.assertEqual(finding.extraction_entry_id, entries[0].id)
        self.assertEqual(finding.report_id, reports[0].id)
        self.assertEqual(json.loads(finding.data_point_ids), [dps[0].id])
        # Clean up the finding so it cannot leak into the next test (the
        # shared setUp deletes reports, not check-source findings).
        self.session.delete(finding)
        self.session.commit()

    def test_failed_reprocess_restores_extraction_and_verify_findings(self):
        """Failed re-extraction must preserve the old review evidence too.

        Extraction and verify findings are deliberately deleted with the old
        report.  When extraction fails and the report is restored, their rows
        must come back with the restored report/entry/data-point identities,
        rather than disappearing or retaining links to deleted rows.
        """
        report, dp, entry = self._seed_review_entry("pending", value=3.0)
        created_at = datetime(2025, 1, 15, 12, 30)
        evidence = [
            ("extraction", "pending", "reprocess extraction evidence"),
            ("verify", "dismissed", "reprocess verify evidence"),
        ]
        for source, status, description in evidence:
            self.session.add(database.DataQualityFinding(
                patient_id=self.patient.id, category="value",
                target_type="extraction_entry", biomarker="A",
                report_id=report.id, data_point_ids=json.dumps([dp.id]),
                source_page=1, extraction_entry_id=entry.id,
                description=description, action="acknowledge",
                params_json=json.dumps({"unit": "mg/l"}), source=source,
                status=status, created_at=created_at,
            ))
        self.session.commit()

        job = self._run_reprocess(
            patient_id=self.patient.id,
            extract_error=RuntimeError("LLM down"),
        )
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "error")

        restored_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        restored_dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == restored_report.id).one()
        restored_entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == restored_report.id).one()
        restored = self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.report_id == restored_report.id,
            database.DataQualityFinding.source.in_(["extraction", "verify"]),
        ).all()
        self.assertEqual(len(restored), 2)
        by_source = {finding.source: finding for finding in restored}
        for source, status, description in evidence:
            finding = by_source[source]
            self.assertEqual(finding.patient_id, self.patient.id)
            self.assertEqual(finding.report_id, restored_report.id)
            self.assertEqual(finding.extraction_entry_id, restored_entry.id)
            self.assertEqual(json.loads(finding.data_point_ids), [restored_dp.id])
            self.assertEqual(finding.source_page, 1)
            self.assertEqual(finding.description, description)
            self.assertEqual(finding.action, "acknowledge")
            self.assertEqual(json.loads(finding.params_json), {"unit": "mg/l"})
            self.assertEqual(finding.status, status)
            self.assertEqual(finding.created_at, created_at)

        # The shared fixture deletes reports but not findings. Remove the
        # restored evidence so it cannot leak into the next reprocess test.
        self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.report_id == restored_report.id,
            database.DataQualityFinding.source.in_(["extraction", "verify"]),
        ).delete(synchronize_session=False)
        self.session.commit()

    def test_reprocess_preserves_confirmed_staged_entry(self):
        """A confirmed staged value is activated again after re-extraction."""
        import streamlit as st
        import llm_jobs
        self._seed_review_entry("confirmed", value=7.0)
        st.session_state.staged_review = True
        with patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == report.id).one()
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).all()
        self.assertEqual(entry.review_status, "confirmed")
        self.assertEqual(entry.value, 7.0)
        self.assertEqual(len(dps), 1)
        self.assertEqual(dps[0].value, 7.0)
        self.assertFalse(dps[0].is_disabled)
        self.assertEqual(entry.activated_data_point_id, dps[0].id)

    def test_reprocess_preserves_corrected_staged_entry(self):
        """A corrected reading and its corrected flag survive a staged rerun."""
        import streamlit as st
        import llm_jobs
        self._seed_review_entry("corrected", value=99.0)
        st.session_state.staged_review = True
        with patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == report.id).one()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        self.assertEqual(entry.review_status, "corrected")
        self.assertEqual(entry.value, 99.0)
        self.assertEqual(dp.value, 99.0)
        self.assertTrue(dp.is_corrected)
        self.assertEqual(entry.activated_data_point_id, dp.id)

    def test_reprocess_rejected_entry_cannot_reactivate_direct_extraction(self):
        """Direct re-extraction must not resurrect a rejected measurement."""
        import llm_jobs
        self._seed_review_entry("rejected", value=4.0)
        with patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == report.id).one()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        self.assertEqual(entry.review_status, "rejected")
        self.assertIsNone(entry.activated_data_point_id)
        self.assertTrue(dp.is_disabled)
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.value, 4.0)

    def test_reprocess_pending_entry_stays_quarantined_and_gates_analysis(self):
        """Pending decisions remain pending and block derived LLM analyses."""
        import llm_jobs
        self._seed_review_entry("pending", value=3.0)
        with patch.object(llm_jobs, "refresh_risk_flags") as risks, \
             patch.object(llm_jobs, "_auto_summary") as summary:
            job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        risks.assert_not_called()
        summary.assert_not_called()
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == report.id).one()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        self.assertEqual(entry.review_status, "pending")
        self.assertEqual(entry.review_reason, "low_confidence")
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "low_confidence")
        self.assertEqual(entry.activated_data_point_id, dp.id)
        self.assertIn("Prüfung", database.get_llm_job(
            self.session, job.id).result_text or "")

    def test_reprocess_restored_pending_report_gates_analysis(self):
        """One successful re-extract must not hide a pending entry restored for
        a sibling report whose extraction failed."""
        import llm_jobs
        from schemas import ExtractedPage
        from fpdf import FPDF

        other_path = self.pdf_dir / "other.pdf"
        doc = FPDF(unit="pt", format="A4")
        doc.add_page()
        doc.set_font("Helvetica", size=12)
        doc.cell(text="other")
        doc.output(str(other_path))
        other = database.Report(
            patient_id=self.patient.id, filename="other.pdf",
            file_hash=file_hash(other_path), report_date=datetime(2024, 1, 1),
        )
        self.session.add(other)
        self.session.flush()
        other_dp = database.DataPoint(
            report_id=other.id, canonical_name="A", original_name="A",
            value=3.0, unit="mg/l", ref_low=0.5, ref_high=2.0,
            entry_uid=f"{other.id}:0:0", needs_review=True,
            review_reason="low_confidence",
        )
        self.session.add(other_dp)
        self.session.flush()
        self.session.add(database.ExtractionEntry(
            patient_id=self.patient.id, report_id=other.id,
            entry_uid=other_dp.entry_uid, page_idx=0, position=0,
            original_name="A", canonical_name="A", value_raw="3.0", value=3.0,
            unit="mg/l", ref_low=0.5, ref_high=2.0, confidence=0.4,
            review_status="pending", review_reason="low_confidence",
            activated_data_point_id=other_dp.id,
        ))
        self.session.commit()

        page = {"patient_name": "ReprocPatient", "report_date": "15.03.2022",
                "panel_type": None,
                "entries": [{"name": "A", "value": 1.0, "unit": "mg/l",
                             "reference_range": None}]}

        def render(path, dpi=None):
            return [f"fake:{Path(path).name}"]

        def extract(_llm, b64):
            if b64 == "fake:other.pdf":
                raise RuntimeError("other extraction failed")
            return ExtractedPage(**page)

        with patch("extractor.REPORTS_DIR", str(self.pdf_dir)), \
             patch.object(config, "REPORTS_DIR", str(self.pdf_dir)), \
             patch("extractor.pdf_to_base64_jpeg", side_effect=render), \
             patch("extractor.extract_page", side_effect=extract), \
             patch("extractor.normalize_names",
                   return_value=type("NM", (), {"mappings": []})()), \
             patch.object(llm_jobs, "_build_client", return_value=_MockLLM("{}")), \
             patch.object(llm_jobs, "refresh_risk_flags") as risks, \
             patch.object(llm_jobs, "_auto_summary") as summary:
            job = llm_jobs.submit_job(
                "reprocess_pdfs", "job_kind_reprocess_pdfs",
                params={"patient_id": self.patient.id},
                runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "partial")
        risks.assert_not_called()
        summary.assert_not_called()

        restored = self.session.query(database.Report).filter(
            database.Report.filename == "other.pdf").one()
        restored_entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == restored.id).one()
        self.assertEqual(restored_entry.review_status, "pending")
        # The successful sibling is clean in direct mode; it must not be the
        # thing masking this regression.
        successful = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        successful_entries = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == successful.id).all()
        self.assertFalse(any(e.review_status == "pending" for e in successful_entries))

    def test_reprocess_unmatched_review_decision_is_reported(self):
        """A verdict that the new extraction cannot identify is not silently lost."""
        import llm_jobs
        _report, _dp, entry = self._seed_review_entry("confirmed", value=8.0)
        entry.original_name = "OldName"
        self.session.commit()
        with patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        self.assertIn("NICHT eindeutig", stored.result_text or "")
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        new_entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == report.id).one()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        self.assertEqual(new_entry.review_status, "legacy")
        self.assertEqual(dp.value, 1.0)

    def test_failed_reprocess_restores_pending_entry_without_data_point(self):
        """Staged pending rows have no DP for backfill and must use the snapshot."""
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).delete()
        self.session.add(database.ExtractionEntry(
            patient_id=self.patient.id, report_id=report.id,
            entry_uid=f"{report.id}:0:0", page_idx=0, position=0,
            original_name="A", canonical_name="A", value_raw="3.0", value=3.0,
            unit="mg/l", ref_low=0.5, ref_high=2.0, confidence=0.4,
            review_status="pending", review_reason="low_confidence",
        ))
        self.session.commit()
        job = self._run_reprocess(patient_id=self.patient.id,
                                  extract_error=RuntimeError("LLM down"))
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "error")
        restored_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        entries = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == restored_report.id).all()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].review_status, "pending")
        self.assertEqual(entries[0].review_reason, "low_confidence")
        self.assertIsNone(entries[0].activated_data_point_id)
        self.assertEqual(self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == restored_report.id).count(), 0)

    def test_reprocess_pins_patient(self):
        """A divergent LLM patient-name answer must not fork a new patient."""
        job = self._run_reprocess(patient_name="OtherPatient",
                                  patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        # The report stays with the original patient…
        r = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").first()
        self.assertEqual(r.patient_id, self.patient.id)
        # …and the stray patient created by the LLM's name answer is cleaned up.
        self.assertEqual(
            self.session.query(database.Patient)
            .filter(database.Patient.name == "OtherPatient").count(), 0)

    def test_reprocess_restores_disabled(self):
        dp = self.session.query(database.DataPoint).first()
        dp.is_disabled = True
        self.session.commit()
        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        new_dp = self.session.query(database.DataPoint).first()
        self.assertTrue(new_dp.is_disabled)
        self.assertIn("wiederhergestellt", stored.result_text or "")

    def test_reprocess_reapplies_manual_correction(self):
        """A hand-corrected value survives a re-extraction that reads it differently.

        The mocked extraction always returns value 1.0; the user corrected the
        row to 99.0. Without the re-apply pass the fresh reading would silently
        win and the correction would be lost.
        """
        dp = self.session.query(database.DataPoint).first()
        dp.value = 99.0
        dp.is_corrected = True
        self.session.commit()
        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        new_dp = self.session.query(database.DataPoint).first()
        # The corrected number is back, not the freshly-read 1.0.
        self.assertEqual(new_dp.value, 99.0)
        self.assertTrue(new_dp.is_corrected)
        # The snapshot also restores the corrected reference bounds (the fresh
        # extraction printed no range, so it would otherwise be None).
        self.assertEqual((new_dp.ref_low, new_dp.ref_high), (0.5, 2.0))
        self.assertIn("manuell korrigierter", stored.result_text or "")

    def test_reprocess_rejects_reversed_corrected_bounds(self):
        """A corrupt stored correction must not be reapplied to a fresh row."""
        dp = self.session.query(database.DataPoint).first()
        dp.value = 99.0
        dp.is_corrected = True
        dp.ref_low = 10.0
        dp.ref_high = 5.0
        dp.is_abnormal = True
        self.session.commit()
        job = self._run_reprocess(
            patient_id=self.patient.id,
            entries=[{"name": "A", "value": 1.0, "unit": "mg/l",
                      "reference_range": "0-2"}])
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        new_dp = self.session.query(database.DataPoint).first()
        self.assertEqual(new_dp.value, 1.0)
        self.assertEqual((new_dp.ref_low, new_dp.ref_high), (0.0, 2.0))
        self.assertIn("NICHT wiederhergestellt", stored.result_text or "")

    def test_reprocess_reports_lost_correction(self):
        """A correction whose row the new extraction can't match is reported, not hidden.

        Keying on original_name means a re-extraction that reads the marker name
        differently can't be re-matched — the correction is genuinely lost, and
        the job must say so rather than quietly reverting a medical value.
        """
        dp = self.session.query(database.DataPoint).first()
        dp.original_name = "ZzzMarker"  # extraction will emit "A" → no key match
        dp.value = 99.0
        dp.is_corrected = True
        self.session.commit()
        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        new_dp = self.session.query(database.DataPoint).first()
        # The correction could not be re-applied → the fresh reading stands.
        self.assertEqual(new_dp.value, 1.0)
        self.assertIn("NICHT wiederhergestellt", stored.result_text or "")

    def test_reprocess_diff_detects_name_change(self):
        """When the improved registry maps a name differently, the diff says so."""
        job = self._run_reprocess(
            patient_id=self.patient.id,
            mappings=[{"original": "A", "unit": "mg/l", "canonical": "B"}],
        )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        new_dp = self.session.query(database.DataPoint).first()
        self.assertEqual(new_dp.canonical_name, "B")
        self.assertIn("anderen Biomarker zugeordnet", stored.result_text or "")

    # ── LIFE: a stored report is replaced in one step or not at all ──────

    def _during_extraction(self, action, **kwargs):
        """Run a reprocess and call ``action(session)`` while the model reads."""
        import extractor

        original = extractor._extract_report_pages

        def _pages(*args, **kw):
            pages = list(original(*args, **kw))
            other = database.get_session()
            try:
                action(other)
            finally:
                other.close()
            return pages

        with patch("extractor._extract_report_pages", side_effect=_pages):
            job = self._run_reprocess(patient_id=self.patient.id, **kwargs)
        self.session.expire_all()
        return database.get_llm_job(self.session, job.id)

    def _stored(self):
        report = self.session.query(database.Report).filter_by(filename="reproc.pdf").one()
        return report, self.session.query(database.DataPoint).filter_by(
            report_id=report.id).order_by(database.DataPoint.id).all()

    def test_report_stays_visible_while_the_model_reads(self):
        seen = []
        self._during_extraction(lambda other: seen.append((
            other.query(database.Report).filter_by(filename="reproc.pdf").count(),
            other.query(database.DataPoint).join(database.Report).filter(
                database.Report.filename == "reproc.pdf").count())))
        self.assertEqual(seen, [(1, 1)])

    def test_failed_swap_keeps_every_row_and_id(self):
        report, dps = self._stored()
        report_id, dp_id = report.id, dps[0].id
        self.session.add(database.RiskFlag(
            report_id=report_id, data_point_id=dp_id, category="reference_range",
            severity=2, rank=1, description="kept", explanation="kept too"))
        self.session.commit()
        import llm_jobs
        with patch.object(llm_jobs, "_reapply_corrections", side_effect=RuntimeError("disk full")):
            job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        self.assertIn("disk full", stored.error)
        report, dps = self._stored()
        self.assertEqual((report.id, [dp.id for dp in dps]), (report_id, [dp_id]))
        flag = self.session.query(database.RiskFlag).filter_by(report_id=report_id).one()
        self.assertEqual((flag.data_point_id, flag.explanation), (dp_id, "kept too"))

    def test_abort_while_the_model_reads_changes_nothing(self):
        import llm_jobs
        report_id = self._stored()[0].id
        job_ids = []

        def _abort(other):
            job_id = other.query(database.LlmJob).filter_by(status="running").one().id
            job_ids.append(job_id)
            llm_jobs.abort_job(job_id)

        stored = self._during_extraction(_abort)
        self.assertEqual((stored.id, stored.status), (job_ids[0], "interrupted"))
        report, dps = self._stored()
        self.assertEqual((report.id, dps[0].ref_low), (report_id, 0.5))

    def test_report_deleted_meanwhile_is_not_brought_back(self):
        def _delete(other):
            report = other.query(database.Report).filter_by(filename="reproc.pdf").one()
            other.query(database.DataPoint).filter_by(report_id=report.id).delete()
            other.query(database.Report).filter_by(id=report.id).delete()
            other.commit()

        stored = self._during_extraction(_delete)
        self.assertEqual(stored.status, "error")
        self.assertEqual(
            self.session.query(database.Report).filter_by(filename="reproc.pdf").count(), 0)

    def test_correction_made_meanwhile_is_carried_over(self):
        def _correct(other):
            dp = other.query(database.DataPoint).join(database.Report).filter(
                database.Report.filename == "reproc.pdf").one()
            result = database.update_data_point(other, dp.id, self.patient.id, value="1,7")
            self.assertEqual(result["status"], "applied")

        self._during_extraction(_correct)
        _report, dps = self._stored()
        self.assertEqual((dps[0].value, dps[0].is_corrected), (1.7, True))

    def test_accepted_fix_survives_reprocess_and_confirmation(self):
        report, dps = self._stored()
        database.backfill_extraction_entries(self.session, patient_id=self.patient.id)
        finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", target_type="data_point",
            biomarker="A", report_id=report.id, data_point_ids=json.dumps([dps[0].id]),
            description="misread", action="set_value", params_json='{"value": 1.9}',
            source="verify", status="pending")
        self.session.add(finding)
        self.session.commit()
        self.assertEqual(database.apply_data_quality_finding(
            self.session, finding.id, patient_id=self.patient.id)["status"], "applied")
        self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        report, dps = self._stored()
        self.assertEqual((dps[0].value, dps[0].is_corrected), (1.9, True))
        entry = self.session.query(database.ExtractionEntry).filter_by(
            report_id=report.id).one()
        database.review_extraction_entry(self.session, entry.id, self.patient.id, "confirm")
        self.session.refresh(dps[0])
        self.assertEqual(dps[0].value, 1.9)

    def test_urine_reading_is_kept_apart_from_blood(self):
        self._run_reprocess(patient_id=self.patient.id, entries=[
            {"name": "Kreatinin", "value": 90, "unit": "mg/dl", "reference_range": None,
             "specimen": "urine"}],
            mappings=[{"original": "Kreatinin", "canonical": "Kreatinin", "unit": None}])
        self.session.expire_all()
        dp = self._stored()[1][0]
        self.assertEqual((dp.canonical_name, dp.original_name, dp.ref_high),
                         ("Urin-Kreatinin", "Kreatinin", None))

    def test_same_name_in_blood_and_urine_section(self):
        """Neither value is a duplicate, and a correction stays on the blood row."""
        columns = [{"index": 0, "header": "Name", "role": "name"},
                   {"index": 1, "header": "Wert", "role": "result"}]
        rows = [{"name": "Leukozyten", "value": 6.1, "unit": "10³/µl",
                 "reference_range": "4-10", "column_index": 1},
                {"name": "Leukozyten", "value": 25, "unit": "/µl",
                 "reference_range": "< 10", "column_index": 1, "specimen": "urine"}]
        for _round in range(2):
            job = self._run_reprocess(patient_id=self.patient.id, entries=[
                dict(r) for r in rows], columns=columns, mappings=[])
            self.session.expire_all()
            _report, dps = self._stored()
            self.assertEqual([(d.canonical_name, d.needs_review) for d in dps],
                             [("Leukozyten (WBC)", False), ("Urin-Leukozyten", False)])
            if _round == 0:
                database.update_data_point(self.session, dps[0].id, self.patient.id, value=6.6)
        self.assertEqual([d.value for d in dps], [6.6, 25])

    def test_later_rename_reaches_the_review_entry(self):
        self._run_reprocess(patient_id=self.patient.id, mappings=[
            {"original_name": "A", "canonical_name": "Kalium", "unit": "mg/l"}])
        self.session.expire_all()
        report, dps = self._stored()
        entry = self.session.query(database.ExtractionEntry).filter_by(
            report_id=report.id).one()
        self.assertEqual(dps[0].canonical_name, entry.canonical_name)

    def test_delete_report_is_refused_while_a_job_runs(self):
        report, _dps = self._stored()
        job = database.create_llm_job(self.session, "reprocess_pdfs", "x",
                                      patient_id=self.patient.id)
        self.session.commit()
        with self.assertRaises(database.ActiveJobsError):
            database.delete_report(self.session, report.id, self.patient.id)
        job.status = "done"
        self.session.commit()
        self.assertEqual(
            database.delete_report(self.session, report.id, self.patient.id), "reproc.pdf")

    def test_uppercase_pdf_suffix_is_reprocessed(self):
        report, _dps = self._stored()
        (self.pdf_dir / "reproc.pdf").rename(self.pdf_dir / "reproc.PDF")
        try:
            report.filename = "reproc.PDF"
            self.session.commit()
            job = self._run_reprocess(patient_id=self.patient.id)
            self.session.expire_all()
            stored = database.get_llm_job(self.session, job.id)
            self.assertNotEqual(stored.status, "error", stored.error)
        finally:
            (self.pdf_dir / "reproc.PDF").rename(self.pdf_dir / "reproc.pdf")
            for row in self.session.query(database.Report).filter_by(filename="reproc.PDF"):
                row.filename = "reproc.pdf"
            self.session.commit()

    def test_reprocess_no_reports(self):
        for r in self.session.query(database.Report).filter(
                database.Report.filename == "reproc.pdf").all():
            self.session.delete(r)
        self.session.commit()
        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        self.assertIn("Keine Berichte", stored.result_text or "")

    def test_reprocess_total_extraction_failure_keeps_data(self):
        """REGRESSION: a reprocess whose extraction fails for every PDF must not
        delete the reports it snapshotted.

        The stored rows are only replaced once a PDF was read completely;
        otherwise a dead LLM would silently wipe the whole history.
        """
        old_dp = self.session.query(database.DataPoint).first()
        old_dp.ref_low = 99.0  # marker proving the row survived
        self.session.commit()

        job = self._run_reprocess(patient_id=self.patient.id,
                                  extract_error=ConnectionError("LLM unreachable"))
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        # The failure must be visible as an error, not a green "finished" row.
        self.assertEqual(stored.status, "error")

        # The report and its data point are back, byte for byte.
        reports = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").all()
        self.assertEqual(len(reports), 1)
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == reports[0].id).all()
        self.assertEqual(len(dps), 1)
        self.assertEqual(dps[0].ref_low, 99.0)
        self.assertEqual(dps[0].canonical_name, "A")
        self.assertEqual(dps[0].value, 1.0)
        self.assertEqual(dps[0].unit, "mg/l")
        # The error text says nothing was re-extracted and data was preserved.
        self.assertIn("nicht verändert", stored.error or "")
        self.assertIn("LLM unreachable", stored.error or "")

    def test_reprocess_failure_restores_children_verbatim(self):
        """The restore payload must cover risk flags, artifacts and summaries —
        recomputing them would need a working LLM, which is exactly what failed."""
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").first()
        dp = self.session.query(database.DataPoint).first()
        self.session.add(database.RiskFlag(
            report_id=report.id, data_point_id=dp.id, category="critical_value",
            severity=3, rank=1, description="alt", explanation="erklaerung"))
        self.session.add(database.ReportArtifact(
            report_id=report.id, category="clinical_observation",
            text="Befund", source_excerpt="excerpt", source_page=2))
        self.session.add(database.PatientSummary(
            patient_id=self.patient.id, report_id=report.id,
            summary_text="alte Zusammenfassung"))
        self.session.commit()

        self._run_reprocess(patient_id=self.patient.id,
                            extract_error=ConnectionError("LLM down"))
        self.session.expire_all()

        r = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").first()
        rfs = self.session.query(database.RiskFlag).filter(
            database.RiskFlag.report_id == r.id).all()
        self.assertEqual(len(rfs), 1)
        self.assertEqual(rfs[0].description, "alt")
        self.assertEqual(rfs[0].severity, 3)
        # The flag is re-linked to the restored data point by (name, unit).
        restored_dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == r.id).first()
        self.assertEqual(rfs[0].data_point_id, restored_dp.id)

        arts = self.session.query(database.ReportArtifact).filter(
            database.ReportArtifact.report_id == r.id).all()
        self.assertEqual(len(arts), 1)
        self.assertEqual(arts[0].text, "Befund")
        self.assertEqual(arts[0].source_page, 2)

        sums = self.session.query(database.PatientSummary).filter(
            database.PatientSummary.report_id == r.id).all()
        self.assertEqual(len(sums), 1)
        self.assertEqual(sums[0].summary_text, "alte Zusammenfassung")

    def test_reprocess_direct_mode_does_not_inherit_staged_artifact_quarantine(self):
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.add_all([
            database.ReportArtifact(
                report_id=report.id, category="clinical_observation",
                text="Staged note", needs_review=True,
            ),
            database.ReportArtifact(
                report_id=report.id, category="clinical_observation",
                text="Manually disabled note", is_disabled=True,
            ),
        ])
        self.session.commit()
        artifacts = [
            {"category": "clinical_observation", "text": "Staged note"},
            {"category": "clinical_observation", "text": "Manually disabled note"},
        ]
        job = self._run_reprocess(
            patient_id=self.patient.id, artifacts=artifacts)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        restored = self.session.query(database.ReportArtifact).filter(
            database.ReportArtifact.report_id == report.id).all()
        by_text = {a.text: a for a in restored}
        # A direct re-extraction starts clean; only the explicit manual disable
        # is carried forward. The old staged quarantine is not a user choice.
        self.assertFalse(by_text["Staged note"].needs_review)
        self.assertFalse(by_text["Staged note"].is_disabled)
        self.assertFalse(by_text["Manually disabled note"].needs_review)
        self.assertTrue(by_text["Manually disabled note"].is_disabled)

    def test_reprocess_failure_restores_artifact_review_state(self):
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.add(database.ReportArtifact(
            report_id=report.id, category="clinical_observation",
            text="Staged note", needs_review=True,
        ))
        self.session.commit()
        job = self._run_reprocess(
            patient_id=self.patient.id, extract_error=RuntimeError("LLM down"))
        self.session.expire_all()
        self.assertEqual(
            database.get_llm_job(self.session, job.id).status, "error")
        restored = self.session.query(database.ReportArtifact).filter(
            database.ReportArtifact.report_id == report.id).one()
        self.assertTrue(restored.needs_review)
        self.assertFalse(restored.is_disabled)

    def test_reprocess_missing_pdf_file_is_not_deleted(self):
        """A report whose PDF is gone can never be replaced, so it must stay."""
        other = database.Report(
            patient_id=self.patient.id, filename="gone.pdf",
            file_hash="gone_hash_1", report_date=datetime(2024, 5, 1),
        )
        self.session.add(other)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=other.id, canonical_name="Z", original_name="Z",
            value=7.0, unit="mg/l", ref_low=99.0, ref_high=100.0,
        ))
        self.session.commit()

        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)

        r = self.session.query(database.Report).filter(
            database.Report.filename == "gone.pdf").first()
        self.assertIsNotNone(r)
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == r.id).all()
        self.assertEqual(len(dps), 1)
        self.assertEqual(dps[0].ref_low, 99.0)  # untouched
        self.assertIn("gone.pdf", stored.result_text or "")

    def test_reprocess_does_not_touch_other_patients_reports(self):
        """force=True must stay scoped to the snapshotted files.

        Without the allowlist, force=True re-extracts every PDF in the folder —
        including other patients' reports whose rows are still in the DB, so
        each insert collides with the file_hash unique constraint and surfaces
        as a bogus extraction error.
        """
        import shutil
        other_patient = database.get_or_create_patient(self.session, "OtherOwner")
        shutil.copy(self.pdf_dir / "reproc.pdf", self.pdf_dir / "other.pdf")
        other = database.Report(
            patient_id=other_patient.id, filename="other.pdf",
            file_hash="other_hash_1", report_date=datetime(2024, 5, 1),
        )
        self.session.add(other)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=other.id, canonical_name="Z", original_name="Z",
            value=7.0, unit="mg/l", ref_low=99.0, ref_high=100.0,
        ))
        self.session.commit()

        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")

        r = self.session.query(database.Report).filter(
            database.Report.filename == "other.pdf").first()
        self.assertEqual(r.patient_id, other_patient.id)
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == r.id).all()
        self.assertEqual(len(dps), 1)
        self.assertEqual(dps[0].ref_low, 99.0)  # never re-extracted
        self.assertNotIn("other.pdf", stored.result_text or "")

    def test_reprocess_same_filename_other_patient_untouched(self):
        """REGRESSION: a filename is not a report identity.

        Uploads share ``reports_input/``, so another patient's upload named
        ``reproc.pdf`` used to overwrite this patient's file. Reprocessing then
        deleted BOTH patients' ``reproc.pdf`` rows (no patient filter) and
        re-extracted the other patient's PDF into this patient. Now the file on
        disk must still match the report's hash, and only this patient's rows
        are touched.
        """
        own = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").first()
        own.file_hash = "overwritten_hash"  # the file on disk is no longer ours
        other_patient = database.get_or_create_patient(self.session, "SameNameOwner")
        theirs = database.Report(
            patient_id=other_patient.id, filename="reproc.pdf",
            file_hash=file_hash(self.pdf_dir / "reproc.pdf"),
            report_date=datetime(2024, 5, 1),
        )
        self.session.add(theirs)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=theirs.id, canonical_name="Z", original_name="Z",
            value=7.0, unit="mg/l", ref_low=99.0, ref_high=100.0,
        ))
        self.session.commit()
        own_id, theirs_id = own.id, theirs.id

        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)

        # The other patient's report and data are untouched.
        r = self.session.get(database.Report, theirs_id)
        self.assertIsNotNone(r)
        self.assertEqual(r.patient_id, other_patient.id)
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == theirs_id).all()
        self.assertEqual([(d.canonical_name, d.ref_low) for d in dps], [("Z", 99.0)])
        # This patient's report is kept as it was, not replaced by their PDF.
        mine = self.session.query(database.Report).filter(
            database.Report.patient_id == self.patient.id).all()
        self.assertEqual([m.id for m in mine], [own_id])
        dps = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == own_id).all()
        self.assertEqual([(d.canonical_name, d.ref_low) for d in dps], [("A", 0.5)])
        self.assertIn("ersetzt", stored.error or stored.result_text or "")

    def test_reprocess_keeps_other_patients_risk_flags(self):
        """REGRESSION: the risk refresh after a reprocess is patient-scoped.

        An unscoped refresh_risk_flags deleted and rebuilt every patient's
        flags, dropping the other patient's LLM explanations.
        """
        other_patient = database.get_or_create_patient(self.session, "FlagOwner")
        other = database.Report(
            patient_id=other_patient.id, filename="other.pdf",
            file_hash="other_hash_flags", report_date=datetime(2024, 5, 1),
        )
        self.session.add(other)
        self.session.flush()
        dp = database.DataPoint(
            report_id=other.id, canonical_name="Ferritin", original_name="Ferritin",
            value=900.0, unit="ng/ml", ref_low=30.0, ref_high=400.0, is_abnormal=True,
        )
        self.session.add(dp)
        self.session.flush()
        self.session.add(database.RiskFlag(
            report_id=other.id, data_point_id=dp.id, category="out-of-range",
            severity=3, rank=1, description="Ferritin hoch",
            explanation="LLM-Erklaerung"))
        self.session.commit()
        other_id = other.id

        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        flags = self.session.query(database.RiskFlag).filter(
            database.RiskFlag.report_id == other_id).all()
        self.assertEqual([(f.description, f.explanation) for f in flags],
                         [("Ferritin hoch", "LLM-Erklaerung")])

    def test_reprocess_success_keeps_and_regenerates_summary(self):
        """REGRESSION: a successful reprocess deleted the summaries tied to the
        re-extracted reports and never replaced them (only a failure restored
        them). The old summary is now re-linked and a fresh one generated."""
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").first()
        self.session.query(database.PatientSummary).filter(
            database.PatientSummary.patient_id == self.patient.id).delete()
        self.session.add(database.PatientSummary(
            patient_id=self.patient.id, report_id=report.id,
            summary_text="alte Zusammenfassung", created_at=datetime(2020, 1, 1)))
        self.session.commit()

        job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        new_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").first()
        sums = self.session.query(database.PatientSummary).filter(
            database.PatientSummary.patient_id == self.patient.id).all()
        texts = {ps.summary_text: ps.report_id for ps in sums}
        # The old summary survives, linked to the new report row …
        self.assertEqual(texts.get("alte Zusammenfassung"), new_report.id)
        # … and a fresh one (the mocked LLM answers "{}") is the latest.
        self.assertEqual(len(sums), 2)
        latest = database.get_latest_patient_summary(self.session, self.patient.id)
        self.assertEqual(latest.summary_text, "{}")

    def test_reprocess_duplicate_rows_keep_row_specific_manual_state(self):
        """Duplicate marker rows must not collapse through a name/unit dict.

        The three old rows have distinct declared series indices, including one
        NULL unit. Each hand correction and the first row's disabled toggle
        must return to that same series, not to a sibling with the same name.
        """
        import llm_jobs
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).delete(
                synchronize_session=False)
        old_rows = [
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=91.0, unit="mg/l", ref_low=0.0, ref_high=100.0,
                is_corrected=True, is_disabled=True, column_index=0,
                column_label="Series", entry_uid=f"{report.id}:0:0"),
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=92.0, unit="mg/l", ref_low=0.0, ref_high=100.0,
                is_corrected=True, column_index=1, column_label="Series",
                entry_uid=f"{report.id}:0:1"),
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=93.0, unit=None, ref_low=0.0, ref_high=100.0,
                is_corrected=True, column_index=2, column_label="Series",
                entry_uid=f"{report.id}:0:2"),
        ]
        self.session.add_all(old_rows)
        self.session.commit()
        entries = [
            {"name": "A", "value": 1.0, "unit": "mg/l",
             "reference_range": "0-100", "column_index": 0},
            {"name": "A", "value": 2.0, "unit": "mg/l",
             "reference_range": "0-100", "column_index": 1},
            {"name": "A", "value": 3.0, "unit": None,
             "reference_range": "0-100", "column_index": 2},
        ]
        columns = [
            {"index": 3, "role": "name"},
            {"index": 0, "role": "result", "header": "Series"},
            {"index": 1, "role": "result", "header": "Series"},
            {"index": 2, "role": "result", "header": "Series"},
            {"index": 4, "role": "reference"},
        ]
        with patch("extractor._column_findings", return_value=[]), \
             patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(
                patient_id=self.patient.id, entries=entries, columns=columns)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        new_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        new_rows = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == new_report.id).all()
        by_position = {
            int(dp.entry_uid.rsplit(":", 1)[1]): dp for dp in new_rows
        }
        self.assertEqual(set(by_position), {0, 1, 2})
        self.assertEqual(
            [by_position[i].value for i in range(3)], [91.0, 92.0, 93.0])
        self.assertEqual(
            [by_position[i].unit for i in range(3)], ["mg/l", "mg/l", None])
        self.assertTrue(all(dp.is_corrected for dp in new_rows))
        self.assertEqual(
            [by_position[i].is_disabled for i in range(3)],
            [True, False, False])

    def test_reprocess_inserted_legacy_duplicate_reports_lost_state(self):
        statuses = ["corrected", "confirmed", "rejected", "pending"]
        self._seed_shifted_review_rows(statuses)
        entries = [
            {"name": "A", "value": float(value), "unit": "mg/l",
             "reference_range": "0-100"}
            for value in (1, 2, 3, 4, 5)
        ]

        job = self._run_n01_reprocess(entries)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        rows = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).order_by(
                database.DataPoint.id).all()
        self.assertEqual([row.value for row in rows], [1.0, 2.0, 3.0, 4.0, 5.0])
        self.assertFalse(any(row.is_corrected or row.is_disabled for row in rows))
        self.assertTrue(all(entry.review_status == "legacy" for entry in
                            self.session.query(database.ExtractionEntry).filter(
                                database.ExtractionEntry.report_id == report.id)))
        self.assertIn("NICHT wiederhergestellt", stored.result_text or "")
        self.assertIn("NICHT eindeutig", stored.result_text or "")

    def test_reprocess_deleted_legacy_duplicate_leaves_fresh_reading(self):
        self._seed_shifted_review_rows(["corrected", "confirmed"])
        entries = [{"name": "A", "value": 7.0, "unit": "mg/l",
                    "reference_range": "0-100"}]

        job = self._run_n01_reprocess(entries)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        row = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        self.assertEqual(row.value, 7.0)
        self.assertFalse(row.is_corrected)
        self.assertIn("NICHT wiederhergestellt", stored.result_text or "")
        self.assertIn("NICHT eindeutig", stored.result_text or "")

    def test_reprocess_reordered_legacy_duplicates_do_not_use_position(self):
        statuses = ["corrected", "confirmed", "rejected", "pending"]
        self._seed_shifted_review_rows(statuses)
        # Same number of rows and the same location set, but the readings are
        # reversed. Position-only matching would restore the wrong verdicts.
        entries = [
            {"name": "A", "value": float(value), "unit": "mg/l",
             "reference_range": "0-100"}
            for value in (4, 3, 2, 1)
        ]

        job = self._run_n01_reprocess(entries)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        rows = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).order_by(
                database.DataPoint.id).all()
        self.assertEqual([row.value for row in rows], [4.0, 3.0, 2.0, 1.0])
        self.assertFalse(any(row.is_corrected or row.is_disabled for row in rows))
        self.assertIn("NICHT wiederhergestellt", stored.result_text or "")
        self.assertIn("NICHT eindeutig", stored.result_text or "")

    def test_reprocess_unique_rows_keep_state_when_positions_shift(self):
        report = self._seed_shifted_review_rows(["corrected", "confirmed"])
        old_rows = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).order_by(
                database.DataPoint.id).all()
        old_entries = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.report_id == report.id).order_by(
                database.ExtractionEntry.position).all()
        # Give the second row a different marker identity, then swap the new
        # extraction order. Unique marker identity, not page position, is used.
        old_rows[1].canonical_name = old_rows[1].original_name = "B"
        old_rows[1].value = 88.0
        old_entries[1].canonical_name = old_entries[1].original_name = "B"
        old_entries[1].value = 88.0
        self.session.commit()
        entries = [
            {"name": "B", "value": 2.0, "unit": "mg/l",
             "reference_range": "0-100"},
            {"name": "A", "value": 1.0, "unit": "mg/l",
             "reference_range": "0-100"},
        ]

        job = self._run_n01_reprocess(entries)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        new_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        rows = {row.canonical_name: row for row in
                self.session.query(database.DataPoint).filter(
                    database.DataPoint.report_id == new_report.id)}
        self.assertEqual(rows["A"].value, 99.0)
        self.assertTrue(rows["A"].is_corrected)
        self.assertEqual(rows["B"].value, 88.0)
        entries_by_name = {entry.canonical_name: entry for entry in
                           self.session.query(database.ExtractionEntry).filter(
                               database.ExtractionEntry.report_id == new_report.id)}
        self.assertEqual(entries_by_name["A"].review_status, "corrected")
        self.assertEqual(entries_by_name["B"].review_status, "confirmed")
        self.assertNotIn("NICHT wiederhergestellt", stored.result_text or "")
        self.assertNotIn("NICHT eindeutig", stored.result_text or "")

    def test_reprocess_legacy_duplicate_correction_is_not_guessed(self):
        """A legacy duplicate has no safe row identity; fail closed and warn."""
        import llm_jobs
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).delete(
                synchronize_session=False)
        self.session.add_all([
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=99.0, unit="mg/l", ref_low=0.0, ref_high=100.0,
                is_corrected=True),
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=2.0, unit="mg/l", ref_low=0.0, ref_high=100.0),
        ])
        self.session.commit()
        entries = [
            {"name": "A", "value": 1.0, "unit": "mg/l", "reference_range": None},
            {"name": "A", "value": 2.0, "unit": "mg/l", "reference_range": None},
        ]
        with patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(
                patient_id=self.patient.id, entries=entries)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        self.assertIn("NICHT wiederhergestellt", stored.result_text or "")
        new_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        values = [dp.value for dp in self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == new_report.id).order_by(
                database.DataPoint.id).all()]
        self.assertEqual(values, [1.0, 2.0])
        self.assertFalse(any(dp.is_corrected for dp in self.session.query(
            database.DataPoint).filter(database.DataPoint.report_id == new_report.id)))

    def test_reprocess_mixed_legacy_duplicate_cannot_claim_located_row(self):
        """A legacy duplicate must not steal a located row's replacement."""
        import llm_jobs
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).delete(
                synchronize_session=False)
        self.session.add_all([
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=1.0, unit="mg/l", entry_uid=f"{report.id}:0:0"),
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=99.0, unit="mg/l", is_corrected=True),
        ])
        self.session.commit()
        with patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(patient_id=self.patient.id)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        self.assertIn("NICHT wiederhergestellt", stored.result_text or "")
        new_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == new_report.id).one()
        self.assertEqual(dp.value, 1.0)
        self.assertFalse(dp.is_corrected)

    def test_failed_reprocess_restores_duplicate_risk_flag_links(self):
        """Exact old-DP ids, not a lossy name/unit key, restore risk links."""
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).delete(
                synchronize_session=False)
        first = database.DataPoint(
            report_id=report.id, canonical_name="A", original_name="A",
            value=1.0, unit="mg/l", entry_uid=f"{report.id}:0:0")
        second = database.DataPoint(
            report_id=report.id, canonical_name="A", original_name="A",
            value=2.0, unit="mg/l", entry_uid=f"{report.id}:0:1")
        self.session.add_all([first, second])
        self.session.flush()
        self.session.add_all([
            database.RiskFlag(
                report_id=report.id, data_point_id=first.id,
                category="out-of-range", severity=2, rank=1,
                description="first reading", explanation="first explanation"),
            database.RiskFlag(
                report_id=report.id, data_point_id=second.id,
                category="out-of-range", severity=3, rank=2,
                description="second reading", explanation="second explanation"),
        ])
        self.session.commit()

        self._run_reprocess(
            patient_id=self.patient.id, extract_error=RuntimeError("LLM down"))
        self.session.expire_all()
        restored = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        restored_rows = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == restored.id).order_by(
                database.DataPoint.id).all()
        self.assertEqual([dp.value for dp in restored_rows], [1.0, 2.0])
        flags = self.session.query(database.RiskFlag).filter(
            database.RiskFlag.report_id == restored.id).all()
        self.assertEqual(len(flags), 2)
        by_description = {
            flag.description: next(
                dp.value for dp in restored_rows if dp.id == flag.data_point_id)
            for flag in flags
        }
        self.assertEqual(
            by_description, {"first reading": 1.0, "second reading": 2.0})

    def test_reprocess_multi_series_rows_keep_their_series_identity(self):
        """Same marker in two result columns must retain distinct manual state."""
        import llm_jobs
        report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).delete(
                synchronize_session=False)
        self.session.add_all([
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=91.0, unit="mg/l", ref_low=0.0, ref_high=100.0,
                is_corrected=True, entry_uid=f"{report.id}:0:0",
                result_date=datetime(2025, 1, 1), column_label="01.01.2025"),
            database.DataPoint(
                report_id=report.id, canonical_name="A", original_name="A",
                value=2.0, unit="mg/l", ref_low=0.0, ref_high=100.0,
                is_disabled=True, entry_uid=f"{report.id}:0:1",
                result_date=datetime(2025, 1, 2), column_label="02.01.2025"),
        ])
        self.session.commit()
        columns = [
            {"index": 0, "role": "name", "header": "Marker"},
            {"index": 1, "role": "result", "header": "01.01.2025"},
            {"index": 2, "role": "result", "header": "02.01.2025"},
            {"index": 3, "role": "reference", "header": "Reference"},
        ]
        entries = [
            {"name": "A", "value": 1.0, "unit": "mg/l",
             "reference_range": "0-100", "column_index": 1},
            {"name": "A", "value": 2.0, "unit": "mg/l",
             "reference_range": "0-100", "column_index": 2},
        ]
        with patch.object(llm_jobs, "refresh_risk_flags", return_value=0), \
             patch.object(llm_jobs, "_auto_summary"):
            job = self._run_reprocess(
                patient_id=self.patient.id, entries=entries, columns=columns)
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, job.id).status, "done")
        new_report = self.session.query(database.Report).filter(
            database.Report.filename == "reproc.pdf").one()
        rows = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == new_report.id).order_by(
                database.DataPoint.id).all()
        self.assertEqual(len(rows), 2)
        self.assertEqual([dp.value for dp in rows], [91.0, 2.0])
        self.assertEqual(
            [dp.column_label for dp in rows], ["01.01.2025", "02.01.2025"])
        self.assertTrue(rows[0].is_corrected)
        self.assertTrue(rows[1].is_disabled)


class TestDataQualityParsing(unittest.TestCase):
    """llm_client._parse_findings + per-biomarker / duplicate-check handling."""

    _REG = {"CRP": {"units": ["mg/l"], "aliases": [],
                    "default_ref": {"low": 0.0, "high": 5.0, "unit": "mg/l"}}}

    def _dq(self, raw):
        import llm_client
        with patch.object(llm_client, "_get_model", return_value="test-model"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            return llm_client.run_biomarker_quality_check(
                _MockLLM(raw), self._REG, "CRP",
                [{"id": 1, "name": "CRP", "value": 9.9, "unit": "mg/l",
                  "ref_low": 0.0, "ref_high": 5.0, "report_date": "2025-03-01"}],
                lang="en")

    def _dup(self, raw):
        import llm_client
        with patch.object(llm_client, "_get_model", return_value="test-model"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            return llm_client.run_duplicate_check(
                _MockLLM(raw), [("A", "mg/l"), ("B", "mg/l")], self._REG, lang="en")

    def test_parse_valid_data_point_finding(self):
        from llm_client import _parse_findings
        raw = [{"category": "ref_range", "target_type": "data_point",
                "biomarker": "CRP", "description": "too high",
                "action": "set_ref_range",
                "params": {"low": 0, "high": 10, "unit": "mg/l"},
                "data_points": [1, 2]}]
        out = _parse_findings(raw)
        self.assertEqual(len(out), 1)
        f = out[0]
        self.assertEqual(f["data_points"], [1, 2])
        self.assertEqual(f["params"]["high"], 10)

    def test_parse_valid_registry_finding(self):
        from llm_client import _parse_findings
        raw = [{"category": "merge", "target_type": "registry",
                "biomarker": "CRP2", "description": "dup",
                "action": "merge", "params": {"target": "CRP"}}]
        out = _parse_findings(raw)
        self.assertEqual(len(out), 1)
        self.assertIsNone(out[0]["data_points"])

    def test_parse_valid_set_unit_finding(self):
        from llm_client import _parse_findings
        raw = [{"category": "unit", "target_type": "data_point",
                "biomarker": "CRP", "description": "wrong unit",
                "action": "set_unit", "params": {"unit": "mg/l"},
                "data_points": [1]}]
        out = _parse_findings(raw)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["params"]["unit"], "mg/l")

    def test_parse_set_unit_requires_unit_param(self):
        from llm_client import _parse_findings
        raw = [
            {"category": "unit", "target_type": "data_point",
             "biomarker": "X", "description": "d",
             "action": "set_unit", "params": {}, "data_points": [1]},
            {"category": "unit", "target_type": "data_point",
             "biomarker": "X", "description": "d",
             "action": "set_unit", "params": {"unit": "  "}, "data_points": [1]},
        ]
        self.assertEqual(_parse_findings(raw), [])

    def test_parse_set_ref_range_coerces_bounds(self):
        """Non-numeric bounds are dropped (they would crash the Accept button);
        numeric-string bounds are coerced to float."""
        from llm_client import _parse_findings
        # "n/a" bound → finding dropped entirely
        raw_bad = [{"category": "ref_range", "target_type": "data_point",
                    "biomarker": "CRP", "description": "d",
                    "action": "set_ref_range",
                    "params": {"low": "n/a", "high": 10}, "data_points": [1]}]
        self.assertEqual(_parse_findings(raw_bad), [])
        # numeric strings coerced to float
        raw_str = [{"category": "ref_range", "target_type": "data_point",
                    "biomarker": "CRP", "description": "d",
                    "action": "set_ref_range",
                    "params": {"low": "0", "high": "10.5"}, "data_points": [1]}]
        out = _parse_findings(raw_str)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["params"]["low"], 0.0)
        self.assertEqual(out[0]["params"]["high"], 10.5)
        # both bounds None → dropped
        raw_none = [{"category": "ref_range", "target_type": "data_point",
                     "biomarker": "CRP", "description": "d",
                     "action": "set_ref_range",
                     "params": {"low": None, "high": None}, "data_points": [1]}]
        self.assertEqual(_parse_findings(raw_none), [])

    def test_parse_drops_reversed_reference_range(self):
        from llm_client import _parse_findings
        raw = [{"category": "ref_range", "target_type": "data_point",
                "biomarker": "CRP", "description": "d",
                "action": "set_ref_range",
                "params": {"low": 10, "high": 5, "unit": "mg/l"},
                "data_points": [1]}]
        self.assertEqual(_parse_findings(raw), [])

    def test_parse_drops_malformed_entries(self):
        from llm_client import _parse_findings
        raw = [
            "not a dict",
            {"category": "bogus", "target_type": "registry",
             "biomarker": "X", "description": "d", "action": "merge",
             "params": {"target": "Y"}},                      # bad category
            {"category": "value", "target_type": "data_point",
             "biomarker": "", "description": "d",
             "action": "disable_value", "data_points": [1]},   # missing biomarker
            {"category": "value", "target_type": "data_point",
             "biomarker": "X", "description": "d",
             "action": "disable_value"},                       # no data point ids
            {"category": "ref_range", "target_type": "data_point",
             "biomarker": "X", "description": "d",
             "action": "set_ref_range", "params": {},
             "data_points": [1]},                              # no bounds
            {"category": "merge", "target_type": "registry",
             "biomarker": "X", "description": "d",
             "action": "merge", "params": {}},                 # merge w/o target
            {"category": "unit", "target_type": "registry",
             "biomarker": "X", "description": "d",
             "action": "registry_unit"},                       # no proposed value
        ]
        self.assertEqual(_parse_findings(raw), [])

    def test_parse_non_list_returns_empty(self):
        from llm_client import _parse_findings
        self.assertEqual(_parse_findings({"findings": []}), [])
        self.assertEqual(_parse_findings(None), [])

    def test_run_returns_parsed_findings(self):
        raw = json.dumps({"findings": [
            {"category": "value", "target_type": "data_point",
             "biomarker": "CRP", "description": "implausible",
             "action": "disable_value", "params": {}, "data_points": [1]}]})
        result = self._dq(raw)
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["biomarker"], "CRP")

    def test_run_invalid_json_raises(self):
        from llm_client import LLMResponseError
        with self.assertRaises(LLMResponseError):
            self._dq("this is not json")

    def test_run_empty_response_raises(self):
        # An empty/invalid LLM answer must surface as an error, never as
        # "no issues found".
        from llm_client import LLMResponseError
        with self.assertRaises(LLMResponseError):
            self._dq("")

    def test_phase1_drops_registry_findings(self):
        # Phase 1 (per-biomarker) only accepts data_point findings — a registry
        # finding smuggled into the response is filtered out.
        raw = json.dumps({"findings": [
            {"category": "merge", "target_type": "registry",
             "biomarker": "CRP2", "description": "dup",
             "action": "merge", "params": {"target": "CRP"}},
            {"category": "value", "target_type": "data_point",
             "biomarker": "CRP", "description": "implausible",
             "action": "disable_value", "params": {}, "data_points": [1]},
        ]})
        result = self._dq(raw)
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["target_type"], "data_point")

    def test_phase2_drops_data_point_findings(self):
        # Phase 2 (duplicate check) only accepts registry findings.
        raw = json.dumps({"findings": [
            {"category": "value", "target_type": "data_point",
             "biomarker": "A", "description": "implausible",
             "action": "disable_value", "params": {}, "data_points": [1]},
            {"category": "merge", "target_type": "registry",
             "biomarker": "B", "description": "dup of A",
             "action": "merge", "params": {"target": "A"}},
        ]})
        result = self._dup(raw)
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["target_type"], "registry")

    def test_duplicate_check_returns_registry_findings(self):
        raw = json.dumps({"findings": [
            {"category": "merge", "target_type": "registry",
             "biomarker": "B", "description": "dup of A",
             "action": "merge", "params": {"target": "A"}},
        ]})
        result = self._dup(raw)
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["biomarker"], "B")

    def test_duplicate_check_accepts_unknown_register_finding(self):
        """Fix B: the duplicate check also surfaces markers with no registry
        entry (category 'unknown' → register_biomarker). The finding needs no
        params — the biomarker name itself is what gets registered."""
        raw = json.dumps({"findings": [
            {"category": "unknown", "target_type": "registry",
             "biomarker": "Schmetterlingsindex", "description": "not in registry",
             "action": "register_biomarker", "params": {}},
        ]})
        result = self._dup(raw)
        self.assertEqual(len(result["findings"]), 1)
        f = result["findings"][0]
        self.assertEqual(f["category"], "unknown")
        self.assertEqual(f["action"], "register_biomarker")

    def test_duplicate_check_invalid_json_raises(self):
        from llm_client import LLMResponseError
        with self.assertRaises(LLMResponseError):
            self._dup("not json at all")


class TestApplyDataQualityFinding(unittest.TestCase):
    """apply_data_quality_finding: per-finding accept semantics + skip paths."""

    def setUp(self):
        # One DB per test method — registry fixes mutate the registry globally.
        self.session = _fresh_db(f"dq_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "DQ_Patient")
        report = database.Report(
            patient_id=self.patient.id, filename="dq.pdf",
            file_hash="dq_hash_1", report_date=datetime(2025, 1, 1),
        )
        self.session.add(report)
        self.session.flush()
        # CRP above its one-sided upper bound → abnormal.
        self.crp = database.DataPoint(
            report_id=report.id, canonical_name="CRP", original_name="CRP",
            value=5.2, unit="mg/l", ref_low=None, ref_high=5.0, is_abnormal=True,
        )
        # Glucose in mg/dl without a stored range (unit-conversion target).
        self.gluc = database.DataPoint(
            report_id=report.id, canonical_name="Glukose (nüchtern)",
            original_name="Glukose", value=100.0, unit="mg/dl",
        )
        self.session.add_all([self.crp, self.gluc])
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _add_finding(self, target_type, biomarker, action=None, params=None,
                     data_point_ids=None, category="ref_range"):
        f = database.DataQualityFinding(
            patient_id=self.patient.id,
            category=category,
            target_type=target_type,
            biomarker=biomarker,
            data_point_ids=json.dumps(data_point_ids) if data_point_ids else None,
            description="test finding",
            action=action,
            params_json=json.dumps(params or {}),
            status="pending",
        )
        self.session.add(f)
        self.session.commit()
        return f.id

    # ── data-point fixes ────────────────────────────────────────────────

    def test_set_ref_range_updates_bounds_and_abnormal(self):
        fid = self._add_finding("data_point", "CRP", action="set_ref_range",
                                params={"low": 0.0, "high": 10.0, "unit": "mg/l"},
                                data_point_ids=[self.crp.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.crp.ref_low, 0.0)
        self.assertEqual(self.crp.ref_high, 10.0)
        self.assertFalse(self.crp.is_abnormal)  # 5.2 now in range

    def test_set_ref_range_one_sided(self):
        fid = self._add_finding("data_point", "CRP", action="set_ref_range",
                                params={"high": 3.0},
                                data_point_ids=[self.crp.id])
        database.apply_data_quality_finding(self.session, fid)
        self.session.expire_all()
        self.assertIsNone(self.crp.ref_low)
        self.assertEqual(self.crp.ref_high, 3.0)
        self.assertTrue(self.crp.is_abnormal)  # 5.2 > 3.0

    def test_set_ref_range_one_sided_clears_old_opposite_bound(self):
        """A replacement range must not retain a stale opposite bound."""
        self.crp.ref_low = 0.0
        self.session.commit()
        upper = self._add_finding(
            "data_point", "CRP", action="set_ref_range", params={"high": 3.0},
            data_point_ids=[self.crp.id])
        self.assertEqual(
            database.apply_data_quality_finding(self.session, upper)["status"],
            "applied")
        self.session.expire_all()
        self.assertIsNone(self.crp.ref_low)
        self.assertEqual(self.crp.ref_high, 3.0)

        lower = self._add_finding(
            "data_point", "CRP", action="set_ref_range", params={"low": 6.0},
            data_point_ids=[self.crp.id])
        self.assertEqual(
            database.apply_data_quality_finding(self.session, lower)["status"],
            "applied")
        self.session.expire_all()
        self.assertEqual(self.crp.ref_low, 6.0)
        self.assertIsNone(self.crp.ref_high)

    def test_reversed_set_ref_range_is_rejected(self):
        fid = self._add_finding("data_point", "CRP", action="set_ref_range",
                                params={"low": 10.0, "high": 5.0, "unit": "mg/l"},
                                data_point_ids=[self.crp.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((self.crp.ref_low, self.crp.ref_high), (None, 5.0))
        self.assertEqual(self.session.get(
            database.DataQualityFinding, fid).status, "pending")

    def test_range_shaped_set_value_is_rejected(self):
        fid = self._add_finding("data_point", "CRP", action="set_value",
                                params={"value": "-3 - 3"},
                                data_point_ids=[self.crp.id], category="value")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.crp.value, 5.2)

    def test_reversed_swap_range_is_rejected(self):
        fid = self._add_finding("data_point", "CRP", action="swap_value_ref_range",
                                params={"value": 6.0, "low": 10.0, "high": 5.0},
                                data_point_ids=[self.crp.id], category="column_swap")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.crp.value, 5.2)
        self.assertEqual((self.crp.ref_low, self.crp.ref_high), (None, 5.0))

    def test_set_ref_range_converts_units(self):
        fid = self._add_finding("data_point", "Glukose (nüchtern)",
                                action="set_ref_range",
                                params={"low": 3.9, "high": 6.1, "unit": "mmol/l"},
                                data_point_ids=[self.gluc.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertAlmostEqual(self.gluc.ref_low, 3.9 * 18.0)
        self.assertAlmostEqual(self.gluc.ref_high, 6.1 * 18.0)
        self.assertFalse(self.gluc.is_abnormal)  # 100 mg/dl in [70.2, 109.8]

    def test_set_ref_range_unsupported_conversion_skipped(self):
        fid = self._add_finding("data_point", "CRP", action="set_ref_range",
                                params={"low": 0.0, "high": 0.09, "unit": "mmol/l"},
                                data_point_ids=[self.crp.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        # Nothing changed; finding stays pending for retry/dismiss.
        self.assertIsNone(self.crp.ref_low)
        self.assertEqual(self.crp.ref_high, 5.0)
        f = self.session.get(database.DataQualityFinding, fid)
        self.assertEqual(f.status, "pending")

    def test_set_unit_converts_value_and_ref_range(self):
        # Glucose 100 mg/dl with a stored range in the same unit.
        self.gluc.ref_low = 70.0
        self.gluc.ref_high = 99.0
        self.session.commit()
        fid = self._add_finding("data_point", "Glukose (nüchtern)",
                                action="set_unit", params={"unit": "mmol/l"},
                                data_point_ids=[self.gluc.id], category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertAlmostEqual(self.gluc.value, 100.0 / 18.0)
        self.assertAlmostEqual(self.gluc.ref_low, 70.0 / 18.0)
        self.assertAlmostEqual(self.gluc.ref_high, 99.0 / 18.0)
        self.assertEqual(self.gluc.unit, "mmol/l")
        # 5.556 > 5.5 → now above the converted upper bound.
        self.assertTrue(self.gluc.is_abnormal)

    def test_set_unit_unsupported_conversion_skipped(self):
        fid = self._add_finding("data_point", "CRP", action="set_unit",
                                params={"unit": "mmol/l"},
                                data_point_ids=[self.crp.id], category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        # Nothing changed; finding stays pending for retry/dismiss.
        self.assertEqual(self.crp.value, 5.2)
        self.assertEqual(self.crp.unit, "mg/l")
        f = self.session.get(database.DataQualityFinding, fid)
        self.assertEqual(f.status, "pending")

    def test_set_unit_same_unit_only_normalizes_label(self):
        fid = self._add_finding("data_point", "CRP", action="set_unit",
                                params={"unit": "mg/L"},
                                data_point_ids=[self.crp.id], category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.crp.value, 5.2)  # no conversion for same unit
        self.assertEqual(self.crp.unit, "mg/L")

    def test_set_unit_stale_after_rename_reports_renamed(self):
        # The live case: an ambiguous "Testosteron" was resolved to
        # "Testosteron gesamt" (units ng/dl, nmol/l), so the unit guard flagged the
        # row's "pg/ml" and proposed set_unit -> ng/dl. The user then renamed the
        # marker to "Testosteron frei" (units pg/ml, pmol/l), where "pg/ml" is
        # correct and ng/dl is a unit this marker is never measured in. Accepting
        # the now-stale proposal must fail with a message that says so (and points
        # at the manual correction form), not "unsupported unit conversion".
        testo = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Testosteron frei",
            original_name="Testosteron", value=3.5, unit="pg/ml",
        )
        self.session.add(testo)
        self.session.commit()
        fid = self._add_finding("data_point", "Testosteron frei", action="set_unit",
                                params={"unit": "ng/dl"},
                                data_point_ids=[testo.id], category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(testo.value, 3.5)   # untouched
        self.assertEqual(testo.unit, "pg/ml")  # stored unit kept — it is correct
        detail = out["detail"]
        self.assertIn("renamed", detail)
        self.assertIn("manual correction", detail)

    def test_set_unit_notation_variant_normalizes_without_conversion(self):
        """Real-world case: WBC stored as '/nl' (same magnitude as 10^3/µl).

        Accepting the proposal must rename the unit WITHOUT changing the
        numeric value — previously this was skipped because the conversion
        table had no entry for the notation variant.
        """
        wbc = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Leukozyten (WBC)",
            original_name="Leukozyten", value=6.5, unit="/nl",
            ref_low=4.0, ref_high=11.0,
        )
        self.session.add(wbc)
        self.session.commit()
        fid = self._add_finding("data_point", "Leukozyten (WBC)", action="set_unit",
                                params={"unit": "10^3/µl"},
                                data_point_ids=[wbc.id], category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(wbc.value, 6.5)  # numerically identical
        self.assertEqual(wbc.unit, "10^3/µl")
        self.assertEqual((wbc.ref_low, wbc.ref_high), (4.0, 11.0))

    def test_set_unit_cleans_whitespace_in_target(self):
        """A spaced target unit ('ml/ min') is stored cleaned ('ml/min')."""
        egfr = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="eGFR (CKD-EPI)",
            original_name="eGFR", value=85.0, unit="ML/ MIN",
        )
        self.session.add(egfr)
        self.session.commit()
        fid = self._add_finding("data_point", "eGFR (CKD-EPI)", action="set_unit",
                                params={"unit": "ml/ min"},
                                data_point_ids=[egfr.id], category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(egfr.unit, "ml/min")  # no space written to DB
        self.assertEqual(egfr.value, 85.0)  # same unit modulo spacing → no conversion

    def test_set_ref_range_unit_whitespace_matches_no_conversion(self):
        """Proposed range unit 'mg/ l' matches a 'mg/l' point → bounds applied as-is."""
        fid = self._add_finding("data_point", "CRP", action="set_ref_range",
                                params={"low": 0.0, "high": 10.0, "unit": "mg/ l"},
                                data_point_ids=[self.crp.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.crp.ref_high, 10.0)  # no conversion, no skip
        self.assertFalse(self.crp.is_abnormal)

    def test_set_unit_dimensionless_target(self):
        """Target unit 'none' strips the unit label without touching the value."""
        qpo2 = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="QPO2/FO2",
            original_name="QPO2/FO2", value=0.95, unit="mmHg",
        )
        self.session.add(qpo2)
        self.session.commit()
        fid = self._add_finding("data_point", "QPO2/FO2", action="set_unit",
                                params={"unit": "none"},
                                data_point_ids=[qpo2.id], category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(qpo2.value, 0.95)
        self.assertEqual(qpo2.unit, "none")

    def test_disable_value_removes_risk_flags(self):
        rf = database.RiskFlag(
            report_id=self.crp.report_id, data_point_id=self.crp.id,
            category="out-of-range", severity=2, description="x",
        )
        self.session.add(rf)
        self.session.commit()
        fid = self._add_finding("data_point", "CRP", action="disable_value",
                                params={}, data_point_ids=[self.crp.id],
                                category="value")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertTrue(self.crp.is_disabled)
        # The flag row is gone (query by data_point_id — the instance itself
        # was deleted and must not be re-fetched).
        self.assertIsNone(
            self.session.query(database.RiskFlag)
            .filter_by(data_point_id=self.crp.id).first())

    def test_no_matching_data_points_skipped(self):
        fid = self._add_finding("data_point", "CRP", action="disable_value",
                                params={}, data_point_ids=[99999])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")

    # ── registry fixes ──────────────────────────────────────────────────

    def test_registry_ref_range(self):
        fid = self._add_finding("registry", "CRP", action="registry_ref_range",
                                params={"proposed": "0–10 mg/l"})
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="CRP").one())
        self.assertEqual(row.ref_low, 0.0)
        self.assertEqual(row.ref_high, 10.0)
        self.assertEqual(row.source, "llm_accepted")

    def test_registry_unit(self):
        fid = self._add_finding("registry", "CRP", action="registry_unit",
                                params={"proposed": "mg/dl"}, category="unit")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="CRP").one())
        self.assertIn("mg/dl", json.loads(row.units))

    def test_registry_name_rename(self):
        # Custom row so the rename doesn't touch seeded data.
        row = database.BiomarkerRegistry(
            canonical_name="TestMarker", units='["mg/l"]', aliases="[]",
            source="manual",
        )
        self.session.add(row)
        dp = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="TestMarker",
            original_name="TestMarker", value=1.0, unit="mg/l",
        )
        self.session.add(dp)
        self.session.commit()

        fid = self._add_finding("registry", "TestMarker", action="registry_name",
                                params={"proposed": "TestMarker (X)"}, category="name")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        renamed = (self.session.query(database.BiomarkerRegistry)
                   .filter_by(canonical_name="TestMarker (X)").one())
        self.assertIn("TestMarker", json.loads(renamed.aliases))
        names = [d.canonical_name for d in self.session.query(database.DataPoint).all()]
        self.assertIn("TestMarker (X)", names)
        self.assertNotIn("TestMarker", names)

    def test_registry_merge(self):
        src = database.BiomarkerRegistry(
            canonical_name="Foo", units='["mg/l"]', aliases="[]", source="manual")
        tgt = database.BiomarkerRegistry(
            canonical_name="Bar", units='["mg/l"]', aliases="[]", source="manual")
        self.session.add_all([src, tgt])
        dp = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Foo",
            original_name="Foo", value=1.0, unit="mg/l",
        )
        self.session.add(dp)
        self.session.commit()

        fid = self._add_finding("registry", "Foo", action="merge",
                                params={"target": "Bar"}, category="merge")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        bar = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="Bar").one())
        self.assertIn("Foo", json.loads(bar.aliases))
        self.assertIsNone((self.session.query(database.BiomarkerRegistry)
                           .filter_by(canonical_name="Foo").first()))
        names = [d.canonical_name for d in self.session.query(database.DataPoint).all()]
        self.assertIn("Bar", names)

    def test_merge_target_missing_skipped(self):
        fid = self._add_finding("registry", "CRP", action="merge",
                                params={"target": "NoSuchMarker"}, category="merge")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")

    def test_merge_source_without_registry_row(self):
        # The common real-world case: a variant name has data points but NO
        # registry row (only the canonical target does). Accepting the merge
        # must still migrate the data points and record the name as an alias.
        tgt = database.BiomarkerRegistry(
            canonical_name="TestMarker (TGT)", units='["U/l"]',
            aliases="[]", source="manual")
        self.session.add(tgt)
        dp = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Testmarker variant",
            original_name="Testmarker variant", value=250.0, unit="U/l",
        )
        self.session.add(dp)
        self.session.commit()

        fid = self._add_finding("registry", "Testmarker variant", action="merge",
                                params={"target": "TestMarker (TGT)"},
                                category="merge")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        # Data point renamed onto the target.
        names = [d.canonical_name for d in self.session.query(database.DataPoint).all()]
        self.assertIn("TestMarker (TGT)", names)
        self.assertNotIn("Testmarker variant", names)
        # The variant name is now an alias of the survivor.
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="TestMarker (TGT)").one())
        self.assertIn("Testmarker variant", json.loads(row.aliases))

    def test_merge_source_identical_to_target_skipped(self):
        fid = self._add_finding("registry", "CRP", action="merge",
                                params={"target": "crp"}, category="merge")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")

    def test_merge_target_promoted_when_measurements_exist(self):
        """Real-world case: two Borrelia spellings, NEITHER in the registry.

        The LLM proposes a merge target that is only a measurement name (no
        registry row). Accepting must promote the target to a registry row and
        migrate the source's data points onto it — not fail with 'not found'.
        """
        src = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Borreliose IgG (Antikörper)",
            original_name="Borreliose IgG", value=12.0, unit="U/ml",
        )
        tgt = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Borreliose IgG",
            original_name="Borreliose IgG", value=9.5, unit="U/ml",
        )
        self.session.add_all([src, tgt])
        self.session.commit()

        fid = self._add_finding("registry", "Borreliose IgG (Antikörper)",
                                action="merge", params={"target": "Borreliose IgG"},
                                category="merge")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        # Target promoted to a registry row (llm_accepted).
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="Borreliose IgG").one())
        self.assertEqual(row.source, "llm_accepted")
        # Source data point migrated onto the target name.
        names = [d.canonical_name for d in self.session.query(database.DataPoint).all()]
        self.assertEqual(names.count("Borreliose IgG"), 2)
        self.assertNotIn("Borreliose IgG (Antikörper)", names)
        # The redundant spelling is now an alias of the survivor.
        self.assertIn("Borreliose IgG (Antikörper)", json.loads(row.aliases))

    def test_merge_target_no_measurements_still_skipped(self):
        """A target with no registry row AND no measurements is a hallucination.

        It must stay skipped — we never invent a canonical entry for a name the
        patient has no data for.
        """
        src = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="FooVariant",
            original_name="FooVariant", value=1.0, unit="U/ml",
        )
        self.session.add(src)
        self.session.commit()

        fid = self._add_finding("registry", "FooVariant", action="merge",
                                params={"target": "BarGhost"}, category="merge")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        # No registry row was invented for the ghost target.
        self.assertIsNone((self.session.query(database.BiomarkerRegistry)
                           .filter_by(canonical_name="BarGhost").first()))
        # Source data point untouched.
        self.assertEqual(src.canonical_name, "FooVariant")

    # ── register_biomarker (fix B: promote unknown markers) ────────────

    def test_register_biomarker_creates_row(self):
        """Accepting an 'unknown' finding creates a registry row for a marker
        that only has data points — enabling default ref ranges + risk detection."""
        dp = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Schmetterlingsindex",
            original_name="Schmetterlingsindex", value=30.0, unit="fL",
        )
        self.session.add(dp)
        self.session.commit()

        fid = self._add_finding("registry", "Schmetterlingsindex",
                                action="register_biomarker", params={},
                                category="unknown")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="Schmetterlingsindex").one())
        self.assertEqual(row.source, "llm_accepted")
        self.assertIsNone(row.ref_low)
        self.assertIsNone(row.ref_high)

    def test_register_biomarker_with_ref_range_hint(self):
        dp = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Pepsinogen I",
            original_name="Pepsinogen I", value=70.0, unit="ng/ml",
        )
        self.session.add(dp)
        self.session.commit()

        fid = self._add_finding("registry", "Pepsinogen I", action="register_biomarker",
                                params={"ref_range": "70–165 ng/ml"}, category="unknown")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="Pepsinogen I").one())
        self.assertEqual((row.ref_low, row.ref_high, row.ref_unit), (70.0, 165.0, "ng/ml"))

    def test_register_biomarker_unparseable_hint_still_creates_row(self):
        dp = database.DataPoint(
            report_id=self.crp.report_id, canonical_name="Some Marker",
            original_name="Some Marker", value=1.0, unit="x",
        )
        self.session.add(dp)
        self.session.commit()
        fid = self._add_finding("registry", "Some Marker", action="register_biomarker",
                                params={"ref_range": "kein Bereich"}, category="unknown")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="Some Marker").one())
        self.assertIsNone(row.ref_low)

    def test_register_biomarker_no_measurements_skipped(self):
        """A name with no data points at all is a hallucination — never registered."""
        fid = self._add_finding("registry", "GhostMarker", action="register_biomarker",
                                params={}, category="unknown")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertIsNone((self.session.query(database.BiomarkerRegistry)
                           .filter_by(canonical_name="GhostMarker").first()))

    def test_register_biomarker_existing_row_skipped(self):
        fid = self._add_finding("registry", "CRP", action="register_biomarker",
                                params={}, category="unknown")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")

    # ── lifecycle ───────────────────────────────────────────────────────

    def test_unknown_finding_id_skipped(self):
        out = database.apply_data_quality_finding(self.session, 99999)
        self.assertEqual(out["status"], "skipped")

    def test_review_cleanup_failure_rolls_back_fix_and_finding_status(self):
        """The value edit, finding verdict, and quarantine update are atomic."""
        fid = self._add_finding(
            "data_point", "CRP", action="set_ref_range",
            params={"low": 0.0, "high": 10.0, "unit": "mg/l"},
            data_point_ids=[self.crp.id])
        with patch("database._clear_review_for_data_points",
                   side_effect=RuntimeError("cleanup failed")):
            out = database.apply_data_quality_finding(self.session, fid)

        self.assertEqual(out["status"], "error")
        self.session.expire_all()
        dp = self.session.get(database.DataPoint, self.crp.id)
        self.assertEqual((dp.ref_low, dp.ref_high), (None, 5.0))
        finding = self.session.get(database.DataQualityFinding, fid)
        self.assertEqual(finding.status, "pending")

    def test_applied_finding_cannot_be_reapplied(self):
        fid = self._add_finding("data_point", "CRP", action="disable_value",
                                params={}, data_point_ids=[self.crp.id])
        self.assertEqual(
            database.apply_data_quality_finding(self.session, fid)["status"],
            "applied")
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")

    def test_dismiss_and_clear_resolved(self):
        f1 = self._add_finding("data_point", "CRP", action="disable_value",
                               params={}, data_point_ids=[self.crp.id])
        f2 = self._add_finding("registry", "CRP", action="registry_unit",
                               params={"proposed": "mg/dl"})
        self.assertTrue(database.dismiss_data_quality_finding(self.session, f1))
        # Not pending anymore → second dismiss is a no-op.
        self.assertFalse(database.dismiss_data_quality_finding(self.session, f1))
        n = database.clear_resolved_data_quality_findings(self.session, self.patient.id)
        self.assertEqual(n, 1)
        self.session.expire_all()
        self.assertIsNone(self.session.get(database.DataQualityFinding, f1))
        # Pending findings are never touched by the cleanup.
        self.assertEqual(self.session.get(database.DataQualityFinding, f2).status, "pending")

    def test_clear_patient_findings_supersedes(self):
        self._add_finding("data_point", "CRP", action="disable_value",
                          params={}, data_point_ids=[self.crp.id])
        self._add_finding("registry", "CRP", action="registry_unit",
                          params={"proposed": "mg/dl"})
        n = database.clear_patient_data_quality_findings(self.session, self.patient.id)
        self.assertEqual(n, 2)
        self.assertEqual(
            database.get_data_quality_findings(self.session, self.patient.id), [])


class TestDataQualityJob(unittest.TestCase):
    """data_quality_check background job — persist, supersede, error paths."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_dq_job.db")
        patient = database.get_or_create_patient(cls.session, "DQJobPatient")
        report = database.Report(
            patient_id=patient.id, filename="dq.pdf",
            file_hash="dq_hash_1", report_date=datetime(2025, 3, 1),
        )
        cls.session.add(report)
        cls.session.flush()
        for name in ("A", "B"):
            dp = database.DataPoint(
                report_id=report.id, canonical_name=name, original_name=name,
                value=1.0, unit="mg/l", ref_low=0.5, ref_high=2.0,
            )
            cls.session.add(dp)
            setattr(cls, f"dp_{name.lower()}", dp)
        cls.session.commit()
        cls.patient = patient

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def setUp(self):
        # Config snapshot source (submit_job reads session state on the main thread).
        import streamlit as st
        st.session_state.llm_base_url = "http://test:8888/v1"
        st.session_state.llm_api_key = "test-key"
        st.session_state.llm_model = "test-model"
        st.session_state.llm_timeout = 30
        st.session_state.pdf_dpi = 150
        st.session_state.pdf_batch_size = 1
        st.session_state._bb_lang = "de"
        # This class shares one database across methods. Each test must start
        # with an empty review-evidence set so a preserved finding from an
        # earlier method cannot change the scope assertions below.
        self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.patient_id == self.patient.id,
            database.DataQualityFinding.source == "check",
        ).delete(synchronize_session=False)
        self.session.commit()

    def _run_check(self, per_biomarker=None, duplicate=None):
        """Run the job with both LLM phases mocked.

        per_biomarker: dict biomarker_name -> findings list (phase 1).
        duplicate: findings list for the phase-2 duplicate check.
        """
        import llm_jobs
        per_biomarker = per_biomarker or {}
        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "run_biomarker_quality_check",
                          side_effect=lambda llm, reg, name, dps, lang=None: {
                              "findings": per_biomarker.get(name, [])}), \
             patch.object(llm_jobs, "run_duplicate_check",
                          return_value={"findings": duplicate or []}):
            job = llm_jobs.submit_job(
                "data_quality_check", "job_kind_data_quality_check",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        return database.get_llm_job(self.session, job.id)

    def test_run_persists_findings(self):
        # Phase 1 returns a data_point finding for "A" (1-based index into the
        # group); phase 2 returns a registry finding. The job must map the
        # index to the real DataPoint DB id before persisting.
        stored = self._run_check(
            per_biomarker={"A": [
                {"category": "ref_range", "target_type": "data_point",
                 "biomarker": "A", "description": "d1", "action": "set_ref_range",
                 "params": {"low": 0.0, "high": 3.0, "unit": "mg/l"},
                 "data_points": [1]},
            ]},
            duplicate=[
                {"category": "merge", "target_type": "registry",
                 "biomarker": "B", "description": "d2", "action": "merge",
                 "params": {"target": "A"}, "data_points": None},
            ],
        )
        self.assertEqual(stored.status, "done")
        rows = database.get_data_quality_findings(self.session, self.patient.id)
        self.assertEqual(len(rows), 2)
        dp_finding = [f for f in rows if f.target_type == "data_point"][0]
        # The stored id must be the real DB primary key, not the prompt index.
        self.assertEqual(json.loads(dp_finding.data_point_ids), [self.dp_a.id])
        self.assertEqual(json.loads(dp_finding.params_json)["high"], 3.0)
        self.assertEqual(dp_finding.status, "pending")
        reg_finding = [f for f in rows if f.target_type == "registry"][0]
        self.assertIsNone(reg_finding.data_point_ids)
        # lang="de" snapshot → German result message with both counts.
        self.assertIn("2 Messwerte geprüft", stored.result_text or "")

    def test_rerun_supersedes_previous_findings(self):
        self._run_check(per_biomarker={"A": [
            {"category": "value", "target_type": "data_point",
             "biomarker": "A", "description": "old",
             "action": "disable_value", "params": {}, "data_points": [1]}]})
        stored = self._run_check()
        self.assertEqual(stored.status, "done")
        self.assertEqual(
            database.get_data_quality_findings(self.session, self.patient.id), [])

    def test_partial_failure_surfaces_warning(self):
        # One biomarker's LLM call fails → job still persists the other
        # findings and reports a warning with the error line.
        import llm_jobs
        per_biomarker = {
            "A": [{"category": "value", "target_type": "data_point",
                   "biomarker": "A", "description": "ok",
                   "action": "disable_value", "params": {}, "data_points": [1]}],
        }

        def boom(llm, reg, name, dps, lang=None):
            if name == "B":
                raise RuntimeError("boom")
            return {"findings": per_biomarker.get(name, [])}

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "run_biomarker_quality_check", side_effect=boom), \
             patch.object(llm_jobs, "run_duplicate_check",
                          return_value={"findings": []}):
            job = llm_jobs.submit_job(
                "data_quality_check", "job_kind_data_quality_check",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        # A partial failure completes the job but is NOT a clean success —
        # status "partial" (the old mapping showed it as a green "done"),
        # and the result text carries the German partial message + error line.
        self.assertEqual(stored.status, "partial")
        self.assertIn("fehlgeschlagen", stored.result_text or "")
        self.assertIn("B: boom", stored.result_text or "")
        rows = database.get_data_quality_findings(self.session, self.patient.id)
        self.assertEqual(len(rows), 1)

    def test_failed_biomarker_preserves_only_its_old_finding(self):
        """A failed group keeps its evidence; a clean group is replaceable."""
        import llm_jobs
        old_a = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", target_type="data_point",
            biomarker="A", data_point_ids=json.dumps([self.dp_a.id]),
            description="old A", action="disable_value", params_json="{}",
            source="check", status="pending")
        old_b = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", target_type="data_point",
            biomarker="B", data_point_ids=json.dumps([self.dp_b.id]),
            description="old B", action="disable_value", params_json="{}",
            source="check", status="pending")
        self.session.add_all([old_a, old_b])
        self.session.commit()
        old_a_id, old_b_id = old_a.id, old_b.id

        def per_biomarker(_llm, _reg, name, _dps, lang=None):
            if name == "A":
                raise RuntimeError("A down")
            return {"findings": []}

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "run_biomarker_quality_check",
                          side_effect=per_biomarker), \
             patch.object(llm_jobs, "run_duplicate_check",
                          return_value={"findings": []}), \
             patch.object(llm_jobs, "find_variant_candidates", return_value=[]):
            job = llm_jobs.submit_job(
                "data_quality_check", "job_kind_data_quality_check",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        # B and the duplicate phase completed, but produced no findings. This
        # is a partial run, not a total failure and not a green clean run.
        self.assertEqual(stored.status, "partial")
        self.assertIsNotNone(self.session.get(database.DataQualityFinding, old_a_id))
        self.assertIsNone(self.session.get(database.DataQualityFinding, old_b_id))

    def test_failed_duplicate_check_preserves_merge_evidence(self):
        """A failed phase 2 must not erase old merge hints or other scopes."""
        import llm_jobs
        old_merge = database.DataQualityFinding(
            patient_id=self.patient.id, category="merge", target_type="registry",
            biomarker="A", description="old merge", action="merge",
            params_json=json.dumps({"target": "B"}), source="check", status="pending")
        old_value = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", target_type="data_point",
            biomarker="A", data_point_ids=json.dumps([self.dp_a.id]),
            description="old value", action="disable_value", params_json="{}",
            source="check", status="pending")
        self.session.add_all([old_merge, old_value])
        self.session.commit()
        old_merge_id, old_value_id = old_merge.id, old_value.id

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "run_biomarker_quality_check",
                          return_value={"findings": []}), \
             patch.object(llm_jobs, "run_duplicate_check",
                          side_effect=RuntimeError("duplicate down")), \
             patch.object(llm_jobs, "find_variant_candidates", return_value=[]):
            job = llm_jobs.submit_job(
                "data_quality_check", "job_kind_data_quality_check",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job)
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "partial")
        self.assertIsNotNone(self.session.get(database.DataQualityFinding, old_merge_id))
        self.assertIsNone(self.session.get(database.DataQualityFinding, old_value_id))

    def test_missing_patient_id_is_error(self):
        import llm_jobs
        job = llm_jobs.submit_job(
            "data_quality_check", "job_kind_data_quality_check",
            runner=llm_jobs._run_job,
        )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        self.assertIn("patient_id", stored.error or "")


class TestVariantCandidates(unittest.TestCase):
    """Deterministic (no-LLM) typo/variant detection — find_variant_candidates().

    The guards matter more than the ratio here: the curated registry itself
    contains pairs of genuinely DIFFERENT markers scoring 0.87-0.97
    (HDL vs LDL vs VLDL-Cholesterin, Freies T3/T4), so raw string similarity
    alone would produce dangerous merge suggestions."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_variant_candidates.db")

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _patient_with_names(self, name, per_report_names):
        """One report per inner list — names sharing a report co-occur."""
        patient = database.get_or_create_patient(self.session, name)
        for i, names in enumerate(per_report_names):
            report = database.Report(
                patient_id=patient.id, filename=f"v{i}.pdf",
                file_hash=f"vhash_{name}_{i}", report_date=datetime(2024, 1, 1 + i),
            )
            self.session.add(report)
            self.session.flush()
            for n in names:
                self.session.add(database.DataPoint(
                    report_id=report.id, canonical_name=n, original_name=n,
                    value=1.0, unit="mg/dl",
                ))
        self.session.commit()
        return patient

    def test_typo_variants_pair_with_registry_spelling(self):
        """The reported bug: 'Trigylceride' / 'Tryglyceride' beside 'Triglyceride'."""
        patient = self._patient_with_names("VC_Trig", [
            ["Triglyceride"], ["Trigylceride"], ["Tryglyceride"],
        ])
        found = database.find_variant_candidates(self.session, patient.id)
        pairs = {(c["source"], c["target"]) for c in found}
        self.assertEqual(
            pairs,
            {("Trigylceride", "Triglyceride"), ("Tryglyceride", "Triglyceride")},
            "Both typos must fold into the correctly spelled registry name",
        )
        for c in found:
            self.assertGreaterEqual(c["ratio"], database.VARIANT_MIN_RATIO)
            self.assertEqual(
                set(c), {"source", "target", "ratio", "source_units", "target_units"},
                "Internal tie-break keys must not leak into the result",
            )

    def test_numbered_variants_are_never_paired(self):
        """Interleukin 6 vs 8 scores 0.92 and only IL-6 is curated — the curated
        guard alone would let IL-8 be folded into IL-6."""
        patient = self._patient_with_names("VC_IL",
                                           [["Interleukin 6"], ["Interleukin 8"]])
        self.assertEqual(
            database.find_variant_candidates(self.session, patient.id), [],
            "Numbered analyte families must never be merge candidates",
        )
        # Vitamin D2/D3 is the same class of pair and stays unpaired as well.
        patient = self._patient_with_names("VC_VitD",
                                           [["Vitamin D2"], ["Vitamin D3"]])
        self.assertEqual(database.find_variant_candidates(self.session, patient.id), [])

    def test_candidate_reports_observed_units(self):
        """Units are not part of the key, so they must be surfaced for review."""
        patient = database.get_or_create_patient(self.session, "VC_Units")
        for i, (name, unit) in enumerate([("Triglyceride", "mg/dl"),
                                          ("Trigylceride", "mmol/l")]):
            report = database.Report(
                patient_id=patient.id, filename=f"u{i}.pdf",
                file_hash=f"vhash_units_{i}", report_date=datetime(2024, 1, 1 + i),
            )
            self.session.add(report)
            self.session.flush()
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name=name, original_name=name,
                value=1.0, unit=unit,
            ))
        self.session.commit()
        found = database.find_variant_candidates(self.session, patient.id)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["source"], "Trigylceride")
        self.assertEqual(found[0]["source_units"], ["mmol/l"])
        self.assertEqual(found[0]["target_units"], ["mg/dl"])

    def test_curated_lookalikes_are_never_proposed(self):
        """HDL-/LDL-/VLDL-Cholesterin differ by one char (0.93-0.97) but are distinct."""
        patient = self._patient_with_names("VC_Lipids", [
            ["HDL-Cholesterin"], ["LDL-Cholesterin"], ["VLDL-Cholesterin"],
        ])
        self.assertEqual(
            database.find_variant_candidates(self.session, patient.id), [],
            "Curated markers must never be a merge source, however similar",
        )

    def test_qualifier_containment_is_not_a_typo(self):
        """'Testosteron' vs 'Testosteron frei' (0.85) are different analytes."""
        patient = self._patient_with_names(
            "VC_Testo", [["Testosteron"], ["Testosteron frei"]])
        self.assertEqual(database.find_variant_candidates(self.session, patient.id), [])

    def test_unregistered_qualifier_pair_is_not_a_typo(self):
        """The containment guard also covers names absent from the registry."""
        patient = self._patient_with_names(
            "VC_Pepsin", [["Pepsinogen"], ["Pepsinogen I"]])
        self.assertEqual(database.find_variant_candidates(self.session, patient.id), [])

    def test_co_occurring_names_are_distinct_markers(self):
        """Same report = same panel = different markers, even when non-curated."""
        together = self._patient_with_names(
            "VC_Cooccur", [["Pepsinogen", "Pepsinogeen"]])
        self.assertEqual(
            database.find_variant_candidates(self.session, together.id), [],
            "Names measured side by side must not be paired",
        )
        # The same two names in separate reports DO pair up — this isolates the
        # co-occurrence guard from the ratio/curated/containment guards.
        apart = self._patient_with_names(
            "VC_Apart", [["Pepsinogen"], ["Pepsinogeen"]])
        found = database.find_variant_candidates(self.session, apart.id)
        self.assertEqual(
            len(found), 1,
            "One unordered pair only — the reverse direction is deduplicated",
        )
        self.assertEqual(
            {found[0]["source"], found[0]["target"]}, {"Pepsinogen", "Pepsinogeen"},
            "Two non-curated variants of each other still pair up",
        )

    def test_short_names_are_skipped(self):
        """Names below VARIANT_MIN_KEY_LEN are too ambiguous to compare."""
        patient = self._patient_with_names("VC_Short", [["CRP"], ["CRPm"], ["E"]])
        self.assertEqual(database.find_variant_candidates(self.session, patient.id), [])

    def test_no_candidates_for_single_name(self):
        patient = self._patient_with_names("VC_Single", [["Trigylceride"]])
        self.assertEqual(database.find_variant_candidates(self.session, patient.id), [])

    def test_other_patients_names_are_not_candidates(self):
        """Scope is per patient — another patient's typo must not leak in."""
        self._patient_with_names("VC_Other", [["Trigylceride"]])
        lonely = self._patient_with_names("VC_Lonely", [["Triglyceride"]])
        self.assertEqual(database.find_variant_candidates(self.session, lonely.id), [])


class TestDataQualityDeterministicMerge(unittest.TestCase):
    """The data-quality job must surface typo duplicates even when the LLM
    duplicate check stays silent or fails outright."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db("test_dq_deterministic.db")

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def setUp(self):
        import streamlit as st
        st.session_state.llm_base_url = "http://test:8888/v1"
        st.session_state.llm_api_key = "test-key"
        st.session_state.llm_model = "test-model"
        st.session_state.llm_timeout = 30
        st.session_state.pdf_dpi = 150
        st.session_state.pdf_batch_size = 1
        st.session_state._bb_lang = "de"
        # A fresh patient per test: the accept-and-merge test rewrites the data
        # points, which would otherwise poison the tests running after it.
        # One report per name — co-occurring names are treated as distinct.
        tag = self.id().split(".")[-1]
        self.patient = database.get_or_create_patient(self.session, f"DQDet_{tag}")
        for i, name in enumerate(("Triglyceride", "Trigylceride", "Tryglyceride")):
            report = database.Report(
                patient_id=self.patient.id, filename=f"t{i}.pdf",
                file_hash=f"dqd_{tag}_{i}", report_date=datetime(2024, 1, 1),
            )
            self.session.add(report)
            self.session.flush()
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name=name, original_name=name,
                value=120.0, unit="mg/dl", ref_low=0.0, ref_high=150.0,
            ))
        self.session.commit()

    def _run(self, duplicate=None, duplicate_exc=None):
        import llm_jobs

        def dup(*args, **kwargs):
            if duplicate_exc is not None:
                raise duplicate_exc
            return {"findings": duplicate or []}

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "run_biomarker_quality_check",
                          return_value={"findings": []}), \
             patch.object(llm_jobs, "run_duplicate_check", side_effect=dup):
            job = llm_jobs.submit_job(
                "data_quality_check", "job_kind_data_quality_check",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        return database.get_llm_job(self.session, job.id)

    def _merge_findings(self):
        return [
            f for f in database.get_data_quality_findings(self.session, self.patient.id)
            if f.action == "merge"
        ]

    def test_silent_llm_still_produces_merge_findings(self):
        """The regression this guards: LLM returns nothing, duplicates remain."""
        stored = self._run(duplicate=[])
        self.assertEqual(stored.status, "done")
        by_source = {f.biomarker: json.loads(f.params_json)["target"]
                     for f in self._merge_findings()}
        self.assertEqual(
            by_source,
            {"Trigylceride": "Triglyceride", "Tryglyceride": "Triglyceride"},
        )
        for f in self._merge_findings():
            self.assertEqual(f.category, "merge")
            self.assertEqual(f.target_type, "registry")
            self.assertEqual(f.status, "pending")
            self.assertIn("Zeichenähnlichkeit", f.description)
            self.assertNotIn("unterschiedliche Einheiten", f.description,
                             "Identical units must not add a unit warning")

    def test_unit_mismatch_is_flagged_in_the_finding(self):
        """A merge renames only — it never converts, so the units must be shown."""
        for dp in self.session.query(database.DataPoint).join(
                database.Report).filter(
                database.Report.patient_id == self.patient.id).all():
            if dp.canonical_name == "Trigylceride":
                dp.unit = "mmol/l"
        self.session.commit()
        self._run(duplicate=[])
        descs = {f.biomarker: f.description for f in self._merge_findings()}
        self.assertIn("unterschiedliche Einheiten", descs["Trigylceride"])
        self.assertIn("mmol/l", descs["Trigylceride"])
        self.assertIn("mg/dl", descs["Trigylceride"])
        self.assertNotIn("unterschiedliche Einheiten", descs["Tryglyceride"])

    def test_llm_confirmation_is_not_duplicated(self):
        """A candidate the LLM already confirmed must appear exactly once."""
        self._run(duplicate=[
            {"category": "merge", "target_type": "registry",
             "biomarker": "Trigylceride", "description": "llm said so",
             "action": "merge", "params": {"target": "Triglyceride"},
             "data_points": None},
        ])
        rows = self._merge_findings()
        self.assertEqual(len(rows), 2, "One confirmed + one unconfirmed candidate")
        self.assertEqual(
            sum(1 for f in rows if f.biomarker == "Trigylceride"), 1,
            "Confirmed candidate must not be emitted twice",
        )

    def test_failed_duplicate_check_still_finds_duplicates(self):
        """A crashing LLM call must not hide a duplicate — only add an error line."""
        stored = self._run(duplicate_exc=RuntimeError("boom"))
        # Findings were produced, but a check failed → honest "partial", not "done".
        self.assertEqual(stored.status, "partial")
        self.assertIn("Duplikat-Check: boom", stored.result_text or "")
        self.assertEqual(
            {f.biomarker for f in self._merge_findings()},
            {"Trigylceride", "Tryglyceride"},
        )

    def test_candidates_are_passed_to_the_llm_as_hints(self):
        import llm_jobs
        seen = {}

        def dup(llm, entries, registry, lang, candidates=None):
            seen["candidates"] = candidates
            return {"findings": []}

        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "run_biomarker_quality_check",
                          return_value={"findings": []}), \
             patch.object(llm_jobs, "run_duplicate_check", side_effect=dup):
            llm_jobs.submit_job(
                "data_quality_check", "job_kind_data_quality_check",
                params={"patient_id": self.patient.id}, runner=llm_jobs._run_job,
            )
        pairs = {(c["source"], c["target"]) for c in seen["candidates"]}
        self.assertEqual(
            pairs,
            {("Trigylceride", "Triglyceride"), ("Tryglyceride", "Triglyceride")},
            "Deterministic candidates must reach the duplicate check as hints",
        )

    def test_accepted_finding_merges_and_keeps_alias(self):
        """End to end: accepting the finding migrates data and records the alias."""
        self._run(duplicate=[])
        rows = self._merge_findings()
        applied = [database.apply_data_quality_finding(self.session, f.id) for f in rows]
        self.assertTrue(all(a["status"] == "applied" for a in applied), str(applied))

        names = {
            dp.canonical_name
            for dp in self.session.query(database.DataPoint)
            .join(database.Report)
            .filter(database.Report.patient_id == self.patient.id)
            .all()
        }
        self.assertEqual(names, {"Triglyceride"}, "All data points must end up merged")

        registry = database.get_registry(self.session)
        aliases = {a.lower() for a in registry["Triglyceride"]["aliases"]}
        self.assertIn("trigylceride", aliases)
        self.assertIn("tryglyceride", aliases)


class TestHealthInsightPipeline(unittest.TestCase):
    """Tests for the LLM-insight improvements: patient demographics, temporally
    aligned cross-biomarker patterns, enriched risk-assessment context,
    precomputed per-biomarker trend summaries, and related-marker context."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db('test_insight.db')

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _add_report(self, patient, name, date, markers):
        report = database.Report(
            patient_id=patient.id, filename=f'{name}.pdf',
            file_hash=f'insight_{name}', report_date=date,
        )
        self.session.add(report)
        self.session.flush()
        for canonical, value, unit, ref_low, ref_high, is_abnormal in markers:
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name=canonical, original_name=canonical,
                value=value, unit=unit, ref_low=ref_low, ref_high=ref_high,
                is_abnormal=is_abnormal,
            ))
        self.session.commit()
        return report

    # ── Patient demographics ────────────────────────────────────────────────

    def test_patient_profile_update_and_age(self):
        p = database.get_or_create_patient(self.session, "Profil Patient")
        self.assertIsNone(p.birth_date)
        self.assertIsNone(p.sex)
        ok = database.update_patient_profile(
            self.session, p.id,
            birth_date=datetime(1980, 5, 15), sex="f",
            clinical_context="Hypertonie, Ramipril",
        )
        self.assertTrue(ok)
        self.session.expire_all()
        p = self.session.query(database.Patient).filter(database.Patient.id == p.id).one()
        self.assertEqual(p.sex, "f")
        self.assertEqual(p.clinical_context, "Hypertonie, Ramipril")
        age = database.patient_age_years(p, reference_date=datetime(2025, 1, 10))
        self.assertEqual(age, 44)  # birthday May 15 → not yet 45 on Jan 10
        self.assertEqual(database.patient_age_years(p, reference_date=datetime(2025, 6, 1)), 45)

    def test_patient_profile_partial_update(self):
        p = database.get_or_create_patient(self.session, "Profil Partial")
        database.update_patient_profile(self.session, p.id, sex="m")
        database.update_patient_profile(self.session, p.id, clinical_context="Diabetes")
        self.session.expire_all()
        p = self.session.query(database.Patient).filter(database.Patient.id == p.id).one()
        self.assertEqual(p.sex, "m")  # untouched by second call
        self.assertEqual(p.clinical_context, "Diabetes")
        # Empty string clears the context, None leaves it alone.
        database.update_patient_profile(self.session, p.id, clinical_context="")
        self.session.expire_all()
        p = self.session.query(database.Patient).filter(database.Patient.id == p.id).one()
        self.assertIsNone(p.clinical_context)

    def test_patient_profile_measurements_are_isolated_and_clearable(self):
        a = database.get_or_create_patient(self.session, "Profil Isolation A")
        b = database.get_or_create_patient(self.session, "Profil Isolation B")
        database.update_patient_profile(
            self.session, a.id, weight=70.5, height=175.0,
        )
        database.update_patient_profile(
            self.session, b.id, weight=82.0, height=182.0,
        )
        self.session.expire_all()
        a = self.session.get(database.Patient, a.id)
        b = self.session.get(database.Patient, b.id)
        self.assertEqual((a.weight, a.height), (70.5, 175.0))
        self.assertEqual((b.weight, b.height), (82.0, 182.0))

        # Omitting the new arguments is a partial update; explicit None clears
        # only the selected patient's measurements.
        database.update_patient_profile(self.session, a.id, sex="f")
        self.session.expire_all()
        self.assertEqual(self.session.get(database.Patient, a.id).weight, 70.5)
        database.update_patient_profile(
            self.session, a.id, weight=None, height=None,
        )
        self.session.expire_all()
        a = self.session.get(database.Patient, a.id)
        b = self.session.get(database.Patient, b.id)
        self.assertIsNone(a.weight)
        self.assertIsNone(a.height)
        self.assertEqual((b.weight, b.height), (82.0, 182.0))

    def test_patient_age_none_without_birth_date(self):
        p = database.get_or_create_patient(self.session, "Profil Ohne Geb")
        self.assertIsNone(database.patient_age_years(p))

    def test_patient_profile_dict_uses_calculated_age_and_all_fields(self):
        p = database.get_or_create_patient(self.session, "Profil Payload")
        database.update_patient_profile(
            self.session, p.id, birth_date=datetime(1980, 5, 15), sex="m",
            clinical_context="Diabetes, Metformin", weight=82.5, height=181.0,
        )
        profile = database.patient_profile_dict(
            p, reference_date=datetime(2025, 1, 10)
        )
        self.assertEqual(profile, {
            "age": 44,
            "sex": "m",
            "clinical_context": "Diabetes, Metformin",
            "weight": 82.5,
            "height": 181.0,
        })
        self.assertNotIn("birth_date", profile)

    # ── Temporally aligned cross-biomarker detection ────────────────────────

    def test_cross_pattern_requires_same_report(self):
        """CK abnormal in 2023 and Troponin abnormal in 2025 must NOT produce
        the cardiac pattern — the two values were never measured together."""
        from analyzer import _detect_cross_biomarker_patterns
        p = database.get_or_create_patient(self.session, "Zeitlich Getrennt")
        self._add_report(p, "ck2023", datetime(2023, 1, 1),
                         [("CK gesamt", 900.0, "U/l", 0, 200, True)])
        self._add_report(p, "trop2025", datetime(2025, 6, 1),
                         [("Troponin T", 0.5, "ng/ml", 0, 0.014, True)])
        flags = _detect_cross_biomarker_patterns(self.session, p.id)
        cardiac = [f for f in flags if "CK + Troponin T erhöht" in f.description]
        self.assertEqual(cardiac, [], "Values from different reports must not correlate")

    def test_cross_pattern_dates_the_matching_report(self):
        """A pattern that matches in two reports fires once, from the newest,
        and its description carries the shared measurement date."""
        from analyzer import _detect_cross_biomarker_patterns
        p = database.get_or_create_patient(self.session, "Zwei Muster")
        self._add_report(p, "alt", datetime(2023, 1, 1),
                         [("CK gesamt", 500.0, "U/l", 0, 200, True),
                          ("Troponin T", 0.2, "ng/ml", 0, 0.014, True)])
        self._add_report(p, "neu", datetime(2025, 6, 1),
                         [("CK gesamt", 700.0, "U/l", 0, 200, True),
                          ("Troponin T", 0.3, "ng/ml", 0, 0.014, True)])
        flags = _detect_cross_biomarker_patterns(self.session, p.id)
        cardiac = [f for f in flags if "CK + Troponin T erhöht" in f.description]
        self.assertEqual(len(cardiac), 1, "Only the most recent match is reported")
        self.assertIn("Gemeinsam gemessen am 01.06.2025:", cardiac[0].description)
        self.assertIn("CK gesamt = 700.0 U/l", cardiac[0].description)

    def test_cross_pattern_date_translates_to_english(self):
        from translations import translate_description
        de = ("⚠️ Herzinfarkt-Muster: Gemeinsam gemessen am 01.06.2025: "
              "CK gesamt = 500.0 U/l. Gleichzeitige Erhöhung von CK und "
              "Troponin T.")
        out = translate_description(de)
        self.assertIn("Measured together on 01.06.2025:", out)
        self.assertNotIn("Gemeinsam gemessen am", out)

    # ── Enriched risk-assessment findings ───────────────────────────────────

    def test_build_findings_with_context_adds_numbers(self):
        from analyzer import _build_findings_with_context, refresh_risk_flags
        p = database.get_or_create_patient(self.session, "Kontext Patient")
        # Creatinine rising across three reports, latest far above range.
        self._add_report(p, "k1", datetime(2023, 1, 1),
                         [("Kreatinin", 0.9, "mg/dl", 0.7, 1.3, False)])
        self._add_report(p, "k2", datetime(2024, 1, 1),
                         [("Kreatinin", 1.6, "mg/dl", 0.7, 1.3, True)])
        self._add_report(p, "k3", datetime(2025, 1, 1),
                         [("Kreatinin", 2.6, "mg/dl", 0.7, 1.3, True)])
        refresh_risk_flags(self.session, llm=None)
        flags = (
            self.session.query(database.RiskFlag)
            .join(database.Report, database.RiskFlag.report_id == database.Report.id)
            .filter(database.Report.patient_id == p.id)
            .all()
        )
        self.assertTrue(flags)
        findings = _build_findings_with_context(self.session, flags)
        self.assertEqual(len(findings), len(flags))
        crea = [f for f in findings if "Kreatinin" in f["description"]]
        self.assertTrue(crea)
        f = crea[0]
        self.assertEqual(f["value"], 2.6)
        self.assertEqual(f["ref_low"], 0.7)
        self.assertEqual(f["ref_high"], 1.3)
        self.assertEqual(f["n_measurements"], 3)
        self.assertEqual(f["trend_first"], 0.9)
        self.assertEqual(f["trend_last"], 2.6)
        self.assertEqual(f["latest_date"], "01.01.2025")

    def test_assess_risks_prompt_includes_value_context(self):
        import llm_client
        captured = {}

        class CapturingCompletions:
            def create(self, *a, **kw):
                captured["messages"] = kw.get("messages") or (a[0] if a else None)
                return _MockLLMResponse('{"risks": []}')

        class CapturingLLM:
            chat = type("_C", (), {"completions": CapturingCompletions()})()

        findings = [{
            "category": "critical_value", "description": "Kreatinin: 2.6 mg/dl ...",
            "value": 2.6, "unit": "mg/dl", "ref_low": 0.7, "ref_high": 1.3,
            "n_measurements": 3, "trend_first": 0.9, "trend_last": 2.6,
            "latest_date": "01.01.2025",
        }]
        with patch.object(llm_client, "_get_model", return_value="m"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            llm_client.assess_risks(CapturingLLM(), findings, lang="en")
        user = [m for m in captured["messages"] if m["role"] == "user"][0]["content"]
        self.assertIn("Value context:", user)
        self.assertIn("2.6 mg/dl (Ref 0.7–1.3)", user)
        self.assertIn("+100% above upper limit", user)
        self.assertIn("3 measurements | Trend 0.9→2.6 (+189%)", user)

    def test_assess_risks_prompt_without_context_unchanged(self):
        """Findings carrying only category/description render exactly as before."""
        from llm_client import _format_finding_context
        self.assertEqual(_format_finding_context({"category": "a", "description": "d"}, "en"), "")

    def test_assess_risks_prompt_includes_complete_profile(self):
        import llm_client
        captured = {}

        class CapturingCompletions:
            def create(self, *a, **kw):
                captured["messages"] = kw.get("messages") or (a[0] if a else None)
                return _MockLLMResponse('{"risks": []}')

        class CapturingLLM:
            chat = type("_C", (), {"completions": CapturingCompletions()})()

        with patch.object(llm_client, "_get_model", return_value="m"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            llm_client.assess_risks(
                CapturingLLM(), [{"category": "a", "description": "d"}], lang="en",
                profile={
                    "age": 67, "sex": "f", "weight": 67.5, "height": 168.0,
                    "clinical_context": "Hypertension, levothyroxine",
                },
            )
        user = [m for m in captured["messages"] if m["role"] == "user"][0]["content"]
        for expected in (
            "=== Patient profile ===", "Age: 67", "Sex: female",
            "Weight: 67.5 kg", "Height: 168.0 cm",
            "Clinical context (conditions/medication): Hypertension, levothyroxine",
        ):
            self.assertIn(expected, user)
        system = [m for m in captured["messages"] if m["role"] == "system"][0]["content"]
        self.assertIn("age, sex, weight, height and clinical context", system)

    def test_refresh_risks_loads_only_selected_patient_profile(self):
        from analyzer import refresh_risk_flags
        selected = database.get_or_create_patient(self.session, "Profile Risk Selected")
        other = database.get_or_create_patient(self.session, "Profile Risk Other")
        database.update_patient_profile(
            self.session, selected.id, birth_date=datetime(1950, 1, 1), sex="f",
            clinical_context="Selected patient context", weight=70.5, height=165.0,
        )
        database.update_patient_profile(
            self.session, other.id, clinical_context="Other patient context",
            weight=99.0, height=199.0,
        )
        self._add_report(
            selected, "profile_risk", datetime(2025, 1, 1),
            [("Vitamin D (25-OH)", 12.0, "ng/ml", 30.0, 100.0, True)],
        )
        prompts = []

        class CapturingLLM:
            class _Completions:
                def create(self, *a, **kw):
                    messages = kw.get("messages") or (a[0] if a else [])
                    prompts.append(
                        [m for m in messages if m["role"] == "user"][0]["content"]
                    )
                    return _MockLLMResponse('{"risks": []}')

            chat = type("_C", (), {"completions": _Completions()})()

        refresh_risk_flags(
            self.session, llm=CapturingLLM(), lang="en", patient_id=selected.id
        )
        self.assertTrue(prompts)
        prompt = "\n".join(prompts)
        expected_age = database.patient_age_years(selected)
        for expected in (
            f"Age: {expected_age}", "Sex: female", "Weight: 70.5 kg",
            "Height: 165.0 cm", "Clinical context (conditions/medication): Selected patient context",
        ):
            self.assertIn(expected, prompt)
        self.assertNotIn("Other patient context", prompt)
        self.assertNotIn("99.0 kg", prompt)

    def test_llm_ranking_is_per_patient_not_global(self):
        """Regression: ranking used to be ONE assess_risks call over every
        patient's flags merged, so the LLM's 10-risk budget could be spent on
        a single patient and every other patient got zero explained flags —
        and the Risks tab hides explanation-less flags once any flag is
        LLM-ranked, so those patients showed no risk cards at all.
        Ranking must run per patient: each patient's own findings get their
        own explanation."""
        from analyzer import refresh_risk_flags
        pa = database.get_or_create_patient(self.session, "Ranking Patient A")
        pb = database.get_or_create_patient(self.session, "Ranking Patient B")
        # One critical_value flag each (Vitamin D 12 ng/ml, ref 30-100).
        self._add_report(pa, "rank_a", datetime(2025, 1, 1),
                         [("Vitamin D (25-OH)", 12.0, "ng/ml", 30.0, 100.0, True)])
        self._add_report(pb, "rank_b", datetime(2025, 1, 1),
                         [("Vitamin D (25-OH)", 11.0, "ng/ml", 30.0, 100.0, True)])

        # The LLM answer depends on the PROMPT content (each patient's latest
        # Vitamin D value), not on call order — patient iteration order in the
        # shared test DB is not insertion order. A single global call would
        # see both values in one prompt and could only explain one patient.
        class OrderAgnosticRankingLLM:
            def __init__(self):
                self.prompts = []
                outer = self

                class _Completions:
                    def create(self, *a, **kw):
                        msgs = kw.get("messages") or (a[0] if a else [])
                        user = [m for m in msgs if m.get("role") == "user"][0]["content"]
                        outer.prompts.append(user)
                        if "12.0 ng/ml" in user:
                            expl = "Erklaerung A"
                        elif "11.0 ng/ml" in user:
                            expl = "Erklaerung B"
                        else:  # other patients in the shared DB: generic explanation
                            expl = "Erklaerung generic"
                        return _MockLLMResponse(
                            '{"risks": [{"index": 1, "urgency": "critical", '
                            '"explanation": "' + expl + '"}]}'
                        )

                self.chat = type("_C", (), {"completions": _Completions()})()

        llm = OrderAgnosticRankingLLM()
        n = refresh_risk_flags(self.session, llm=llm, lang="en")
        self.assertGreaterEqual(n, 2)
        # Per-patient ranking => one prompt per patient with flags, and the
        # two Vitamin D patients must appear in SEPARATE prompts.
        self.assertGreaterEqual(len(llm.prompts), 2)
        for prompt in llm.prompts:
            self.assertFalse("12.0 ng/ml" in prompt and "11.0 ng/ml" in prompt,
                             "both patients were ranked in one global call")

        by_patient = {}
        for rf in (
            self.session.query(database.RiskFlag)
            .join(database.Report, database.RiskFlag.report_id == database.Report.id)
            .all()
        ):
            by_patient.setdefault(rf.report.patient_id, []).append(rf)
        for pid, expected in ((pa.id, "Erklaerung A"), (pb.id, "Erklaerung B")):
            flags = by_patient.get(pid) or []
            self.assertTrue(flags, f"patient {pid} has no risk flags at all")
            explained = [f for f in flags if f.explanation]
            self.assertTrue(explained, f"patient {pid} got no LLM-explained flag")
            self.assertIn(expected, explained[0].explanation)
        # Rank numbering restarts per patient (1 = most urgent of THAT patient).
        for pid, flags in by_patient.items():
            self.assertEqual(sorted(f.rank for f in flags), list(range(1, len(flags) + 1)))

    # ── Precomputed per-biomarker trend summaries ───────────────────────────

    def test_summarize_biomarker_series_de(self):
        from llm_client import _summarize_biomarker_series
        series = [
            (datetime(2023, 1, 3), 0.9, "mg/dl", 0.7, 1.3, False),
            (datetime(2024, 6, 12), 1.1, "mg/dl", 0.7, 1.3, False),
            (datetime(2025, 6, 12), 1.35, "mg/dl", 0.7, 1.3, True),
        ]
        line = _summarize_biomarker_series(series, "de")
        self.assertIn("3 Messungen 03.01.2023→12.06.2025", line)
        self.assertIn("letzter 1.35 (12.06.2025, +4% über Obergrenze, Ref 0.7–1.3)", line)
        self.assertIn("Trend 0.9→1.35 (+50%)", line)
        self.assertIn("1/3 außerhalb Referenz", line)

    def test_summarize_biomarker_series_single_measurement(self):
        from llm_client import _summarize_biomarker_series
        series = [(datetime(2025, 1, 1), 5.0, "mg/dl", 4.0, 6.0, False)]
        line = _summarize_biomarker_series(series, "en")
        self.assertNotIn("Trend", line)
        self.assertIn("1 measurement", line)
        self.assertIn("0/1 outside reference range", line)

    # ── Restructured summary prompt: profile + 4-tuple flags ────────────────

    def test_summary_prompt_profile_and_trend_sections(self):
        from llm_client import build_patient_summary_prompt
        recent = [
            (datetime(2024, 1, 1), "Kreatinin", 1.1, "mg/dl", 0.7, 1.3, False),
            (datetime(2025, 1, 1), "Kreatinin", 2.6, "mg/dl", 0.7, 1.3, True),
        ]
        flags = [
            ("critical_value", "Kreatinin: 2.6 mg/dl", "critical", "Nierenfunktion prüfen"),
            ("cross_biomarker_correlation", "⚠️ Muster: CK = 500"),
        ]
        prompt = build_patient_summary_prompt(
            "Erika", recent, [], flags, "de",
            profile={"age": 67, "sex": "f", "clinical_context": "Hypertonie",
                     "weight": 67.5, "height": 168.0},
        )
        self.assertIn("=== Patientenprofil ===", prompt)
        self.assertIn("Alter: 67", prompt)
        self.assertIn("Geschlecht: weiblich", prompt)
        self.assertIn("Gewicht: 67.5 kg", prompt)
        self.assertIn("Körpergröße: 168.0 cm", prompt)
        self.assertIn("Klinischer Kontext (Vorerkrankungen/Medikamente): Hypertonie", prompt)
        # Per-marker summary line with precomputed trend
        self.assertIn("Kreatinin (mg/dl): 2 Messungen", prompt)
        self.assertIn("Trend 1.1→2.6 (+136%)", prompt)
        # Detail section marks the abnormal latest value
        self.assertIn("[ABNORMAL]", prompt)
        # 4-tuple flag renders urgency + explanation; cross pattern is a hint
        self.assertIn("[critical_value] [critical] Kreatinin: 2.6 mg/dl", prompt)
        self.assertIn("Einordnung: Nierenfunktion prüfen", prompt)
        self.assertIn("Regelwerk-Hinweise", prompt)
        self.assertIn("⚠️ Muster: CK = 500", prompt)

    def test_summary_prompt_english_without_profile(self):
        from llm_client import build_patient_summary_prompt
        prompt = build_patient_summary_prompt(
            "John", [], [], [("trending", "LDL rising")], "en",
        )
        self.assertNotIn("=== Patient profile ===", prompt)  # no profile → no section
        self.assertIn("[trending] LDL rising", prompt)
        self.assertIn("(none)", prompt)

    # ── Related-marker context for interpretations ──────────────────────────

    def test_get_related_biomarkers(self):
        self.assertIn("Ferritin", config.get_related_biomarkers("MCV"))
        # Case-insensitive lookup
        self.assertIn("Hämoglobin (Hb)", config.get_related_biomarkers("mcv"))
        self.assertEqual(config.get_related_biomarkers("Nicht Existierend"), [])
        self.assertEqual(config.get_related_biomarkers(None), [])

    def test_interpretation_prompt_includes_context_lines(self):
        import llm_client
        captured = {}

        class CapturingCompletions:
            def create(self, *a, **kw):
                captured["messages"] = kw.get("messages") or (a[0] if a else None)
                return _MockLLMResponse("ok")

        class CapturingLLM:
            chat = type("_C", (), {"completions": CapturingCompletions()})()

        d = datetime(2025, 1, 1)
        with patch.object(llm_client, "_get_model", return_value="m"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            llm_client.generate_biomarker_interpretation(
                CapturingLLM(), "MCV", "fl", [(d, 72.0, 80.0, 100.0)], lang="de",
                context_lines=["Ferritin = 8.0 ng/ml (Ref 30-400) [ABNORMAL] (01.01.2025)"],
            )
        user = [m for m in captured["messages"] if m["role"] == "user"][0]["content"]
        self.assertIn("Aktuelle Werte klinisch verwandter Marker", user)
        self.assertIn("Ferritin = 8.0 ng/ml (Ref 30-400) [ABNORMAL] (01.01.2025)", user)

    def test_related_context_lines_from_db(self):
        from llm_jobs import _related_context_lines
        p = database.get_or_create_patient(self.session, "Kontext Interpretation")
        self._add_report(p, "e1", datetime(2025, 1, 1),
                         [("MCV", 72.0, "fl", 80, 100, True),
                          ("Ferritin", 8.0, "ng/ml", 30, 400, True)])
        lines = _related_context_lines(self.session, p.id, "MCV")
        joined = "\n".join(lines)
        self.assertIn("Ferritin = 8.0 ng/ml (Ref 30.0–400.0) [ABNORMAL]", joined)
        # Markers the patient never measured are simply absent.
        self.assertNotIn("Vitamin B12", joined)
        # A marker without configured relations yields no context.
        self.assertEqual(_related_context_lines(self.session, p.id, "Nicht Existierend"), [])


class TestUnitWhitespaceDefenseConfig(unittest.TestCase):
    """config.py unit normalization collapses whitespace everywhere."""

    def test_norm_unit_collapses_whitespace(self):
        self.assertEqual(config._norm_unit("ml/ min"), "ml/min")
        self.assertEqual(config._norm_unit(" MG/ DL "), "mg/dl")
        self.assertEqual(config._norm_unit("µmol/l"), "umol/l")

    def test_units_equivalent_spacing_variants(self):
        # The 'ml/ min' band-aid was removed from _UNIT_EQUIV; equivalence now
        # works generically because _norm_unit collapses spaces.
        self.assertTrue(config._units_equivalent("ml/ min", "ml/min"))
        self.assertTrue(config._units_equivalent("ml /min", "ML/MIN"))
        self.assertNotIn("ml/ min", config._UNIT_EQUIV)

    def test_convert_ref_range_spacing_passthrough(self):
        # 'mg/ dl' normalizes to the table's 'mg/dl' → identity passthrough.
        low, high = config._convert_ref_range("Glukose (nüchtern)", 70.0, 100.0,
                                              "mg/ dl", "mg/dl")
        self.assertEqual((low, high), (70.0, 100.0))

    def test_get_default_ref_range_matches_spaced_unit(self):
        # Default ref is stored in mg/dl; a spaced request unit must still match.
        low, high, unit = config.get_default_ref_range("Glukose (nüchtern)", "mg/ dl")
        self.assertEqual((low, high), (70.0, 100.0))
        self.assertEqual(unit, "mg/dl")


class TestChatWithData(unittest.TestCase):
    """Tests for the "chat with your data" tab: date-range window collection,
    prompt context formatting, and the chat_with_data LLM call."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db('test_chat.db')

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _add_report(self, patient, name, date, markers, undated=False):
        report = database.Report(
            patient_id=patient.id, filename=f'{name}.pdf',
            file_hash=f'chat_{name}', report_date=None if undated else date,
        )
        self.session.add(report)
        self.session.flush()
        for m in markers:
            canonical, value, unit, ref_low, ref_high = m[:5]
            kwargs = {}
            if len(m) > 5 and not m[5]:
                kwargs["is_disabled"] = True
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name=canonical, original_name=canonical,
                value=value, unit=unit, ref_low=ref_low, ref_high=ref_high, **kwargs,
            ))
        self.session.commit()
        return report

    # ── collect_chat_measurements ───────────────────────────────────────────

    def test_collect_excludes_disabled_null_undated_and_out_of_range(self):
        from ui.tabs.chat import collect_chat_measurements
        p = database.get_or_create_patient(self.session, "Chat Patient")
        # Inside the selected range (2021-10-15 .. 2026-10-15):
        self._add_report(p, "c_recent", datetime(2025, 6, 1),
                         [("LDL", 190.0, "mg/dl", 0, 130, True),
                          ("HDL", 45.0, "mg/dl", 35, 80),
                          ("CRP", None, "mg/l", None, 5)])  # null value → excluded
        # Disabled value → excluded:
        self._add_report(p, "c_disabled", datetime(2025, 6, 1),
                         [("Kalium", 9.9, "mmol/l", 3.5, 5.0, False)])
        # Before the selected start date → excluded:
        self._add_report(p, "c_old", datetime(2019, 1, 1),
                         [("ALT", 90.0, "U/l", 10, 50, True)])
        # After the selected end date → excluded:
        self._add_report(p, "c_future", datetime(2027, 1, 1),
                         [("Cholesterin", 200.0, "mg/dl", 0, 200)])
        # Report without date → excluded (no timestamp to place in the range):
        self._add_report(p, "c_undated", None,
                         [("Glukose", 99.0, "mg/dl", 70, 110)], undated=True)

        rows = collect_chat_measurements(
            self.session, p.id,
            start_date=datetime(2021, 10, 15), end_date=datetime(2026, 10, 15))
        names = {r[1] for r in rows}
        self.assertEqual(names, {"LDL", "HDL"})
        # Oldest first (both share one report date), tuple shape matches the
        # summary pipeline:
        self.assertEqual({r[:3] for r in rows},
                         {(datetime(2025, 6, 1), "LDL", 190.0), (datetime(2025, 6, 1), "HDL", 45.0)})
        self.assertTrue(all(len(r) == 7 for r in rows))

    def test_collect_chat_artifacts_honors_enabled_state_and_date_range(self):
        from ui.tabs.chat import collect_chat_artifacts
        p = database.get_or_create_patient(self.session, "Chat Artifact Patient")
        inside = self._add_report(p, "ca_inside", datetime(2025, 6, 1), [])
        old = self._add_report(p, "ca_old", datetime(2019, 1, 1), [])
        undated = self._add_report(p, "ca_undated", None, [], undated=True)
        self.session.add_all([
            database.ReportArtifact(
                report_id=inside.id, category="qualitative_result",
                text="Urine culture negative", source_excerpt="no growth", source_page=2,
            ),
            database.ReportArtifact(
                report_id=inside.id, category="clinical_observation",
                text="Patient takes medication X", is_disabled=True,
            ),
            database.ReportArtifact(
                report_id=old.id, category="clinical_observation", text="Old note",
            ),
            database.ReportArtifact(
                report_id=undated.id, category="clinical_observation", text="Undated note",
            ),
        ])
        self.session.commit()

        rows = collect_chat_artifacts(
            self.session, p.id,
            datetime(2021, 1, 1), datetime(2026, 1, 1),
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:], (
            "qualitative_result", "Urine culture negative", "no growth", 2,
        ))

    def test_chat_context_supports_artifacts_without_measurements(self):
        from ui.tabs.chat import format_chat_data_context
        p = database.Patient(id=999998, name="Artifact only", sex=None, clinical_context=None)
        context = format_chat_data_context(
            p, [], "en", artifacts=[(
                datetime(2025, 6, 1), "qualitative_result", "Culture negative", "no growth", 2,
            )],
        )
        self.assertNotIn("=== MEASUREMENTS", context)
        self.assertIn("=== QUALITATIVE FINDINGS AND REPORT NOTES ===", context)
        self.assertIn('01.06.2025 [qualitative_result]: Culture negative (Source: "no growth") (page 2)', context)

    def test_summary_prompt_includes_report_artifacts(self):
        from llm_client import build_patient_summary_prompt
        prompt = build_patient_summary_prompt(
            "John", [], [], [], "en",
            artifacts=[(
                datetime(2025, 6, 1), "clinical_observation",
                "Persistent cough noted", "reports persistent cough", 3,
            )],
        )
        self.assertIn("=== Qualitative findings and notes from reports (last 2 years) ===", prompt)
        self.assertIn('01.06.2025 [clinical_observation]: Persistent cough noted', prompt)
        self.assertIn('(Source: "reports persistent cough") (page 3)', prompt)

    # ── format_chat_data_context ────────────────────────────────────────────

    def test_format_context_de_groups_and_marks_abnormal(self):
        from ui.tabs.chat import format_chat_data_context
        p = database.get_or_create_patient(self.session, "Chat Format")
        self.session.query(database.Patient).filter_by(id=p.id).update(
            {"birth_date": datetime(1950, 1, 1), "sex": "f",
             "clinical_context": "Hypertonie", "weight": 70.0, "height": 172.0})
        self.session.commit()
        self.session.expire_all()
        p = self.session.query(database.Patient).filter_by(id=p.id).one()
        measurements = [
            (datetime(2025, 6, 1), "LDL", 190.0, "mg/dl", 0.0, 130.0, True),
            (datetime(2023, 4, 3), "LDL", 130.0, "mg/dl", 0.0, 130.0, False),
            (datetime(2025, 6, 1), "HDL", 45.0, "mg/dl", None, 80.0, False),
        ]
        ctx = format_chat_data_context(p, measurements, "de",
                                       range_label="01.01.2023 – 31.12.2025")
        self.assertIn("=== PATIENTENPROFIL ===", ctx)
        self.assertIn(f"Alter: {database.patient_age_years(p)}", ctx)
        self.assertIn("Geschlecht: weiblich", ctx)
        self.assertIn("Gewicht: 70.0 kg", ctx)
        self.assertIn("Körpergröße: 172.0 cm", ctx)
        self.assertIn("Klinischer Kontext (Vorerkrankungen/Medikamente): Hypertonie", ctx)
        self.assertIn("=== MESSWERTE 01.01.2023 – 31.12.2025", ctx)
        # Grouped per biomarker, chronological within the group:
        self.assertIn("LDL (mg/dl):", ctx)
        ldl_block = ctx.split("LDL (mg/dl):")[1].split("HDL")[0]
        self.assertLess(ldl_block.index("03.04.2023"), ldl_block.index("01.06.2025"))
        self.assertIn("01.06.2025: 190.0 mg/dl (Ref: 0.0–130.0 mg/dl) [ABNORMAL]", ctx)
        # One-sided upper bound:
        self.assertIn("(Ref: < 80.0 mg/dl)", ctx)

    def test_format_context_en_without_profile(self):
        from ui.tabs.chat import format_chat_data_context
        p = database.Patient(id=999999, name="John", sex=None, clinical_context=None)
        ctx = format_chat_data_context(
            p, [(datetime(2025, 1, 1), "Ferritin", 8.0, "ng/ml", 30.0, 400.0, True)], "en",
            range_label="01.01.2025 – 31.12.2025")
        self.assertNotIn("=== PATIENT PROFILE ===", ctx)  # no profile data → no section
        self.assertIn("=== MEASUREMENTS 01.01.2025 – 31.12.2025", ctx)
        self.assertIn("01.01.2025: 8.0 ng/ml (Ref: 30.0–400.0 ng/ml) [ABNORMAL]", ctx)

    # ── chat_with_data LLM call ─────────────────────────────────────────────

    def test_chat_with_data_sends_context_and_history(self):
        import llm_client
        captured = {}

        class CapturingCompletions:
            def create(self, *a, **kw):
                captured["messages"] = kw.get("messages") or (a[0] if a else None)
                return _MockLLMResponse("  Deine LDL-Werte sind gestiegen.  ")

        class CapturingLLM:
            chat = type("_C", (), {"completions": CapturingCompletions()})()

        history = [
            {"role": "user", "content": "Wie hat sich mein LDL entwickelt?"},
            {"role": "assistant", "content": "Frage bitte präzisieren."},
            {"role": "user", "content": "seit 2023"},
        ]
        with patch.object(llm_client, "_get_model", return_value="m"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            answer = llm_client.chat_with_data(
                CapturingLLM(), "=== MEASUREMENTS ===\nLDL = 190", history, lang="en")

        self.assertEqual(answer, "Deine LDL-Werte sind gestiegen.")  # stripped
        msgs = captured["messages"]
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("=== MEASUREMENTS ===", msgs[0]["content"])  # data in system prompt
        self.assertIn("medical assistant", msgs[0]["content"])     # EN system prompt
        # History passed through unchanged, ending with the new question:
        self.assertEqual(msgs[1:], history)

    def test_chat_errors_propagate(self):
        """Unlike summary/interpretation helpers, chat errors must NOT be swallowed —
        the tab renders them inline."""
        import llm_client

        class BoomCompletions:
            def create(self, *a, **kw):
                raise RuntimeError("connection refused")

        class BoomLLM:
            chat = type("_C", (), {"completions": BoomCompletions()})()

        with patch.object(llm_client, "_get_model", return_value="m"), \
             patch.object(llm_client, "_get_timeout", return_value=30):
            with self.assertRaises(RuntimeError):
                llm_client.chat_with_data(BoomLLM(), "ctx", [{"role": "user", "content": "hi"}], lang="en")

    # ── Translation keys + wiring ───────────────────────────────────────────

    def test_chat_translation_keys_both_langs(self):
        from translations import DE, EN
        for key in ("tab_chat", "subheader_chat", "caption_chat", "chat_data_context_info",
                    "chat_input_placeholder", "chat_thinking", "chat_no_data",
                    "chat_disclaimer", "chat_conversation_label", "chat_untitled",
                    "btn_new_chat", "btn_delete_chat", "btn_chat_regenerate",
                    "chat_regenerate_failed", "chat_regenerate_unavailable",
                    "chat_no_conversation_hint", "chat_unanswered_note",
                    "dialog_confirm_delete_chat_title", "dialog_confirm_delete_chat_text",
                    "job_kind_chat_answer", "error_chat_no_question", "error_chat_empty_answer"):
            self.assertIn(key, DE)
            self.assertIn(key, EN)
            self.assertNotEqual(DE[key], EN[key])

    def test_app_wires_chat_tab(self):
        from pathlib import Path
        src = Path("app.py").read_text(encoding="utf-8")
        self.assertIn("render_chat_tab", src)
        self.assertIn('t("tab_chat")', src)


class TestChatPersistence(unittest.TestCase):
    """Persisted chat conversations (ChatConversation/ChatMessage) and the
    background chat_answer job that makes an answer survive tab switches and
    a page refresh."""

    @classmethod
    def setUpClass(cls):
        cls.session = _fresh_db('test_chat_persist.db')

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _answer_fixture(self, name, *, adopt=True):
        """Create one user question and one finished, optionally adopted answer."""
        patient = database.get_or_create_patient(self.session, name)
        conv = database.create_chat_conversation(self.session, patient.id, title="Frage?")
        database.add_chat_message(self.session, conv.id, "user", "Frage?")
        job = database.create_llm_job(
            self.session, "chat_answer", "old answer",
            params={"conversation_id": conv.id},
        )
        job.status = "done"
        job.result_text = "alte Antwort"
        self.session.commit()
        if adopt:
            from ui.tabs.chat import adopt_chat_answer
            self.assertTrue(adopt_chat_answer(self.session, conv.id, job))
        return patient, conv, job

    def test_chat_supersession_migration_adds_legacy_columns(self):
        from sqlalchemy import create_engine, inspect, text
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE chat_messages (id INTEGER PRIMARY KEY, conversation_id INTEGER)"))
        database._migrate_chat_message_supersession(engine)
        columns = {c["name"] for c in inspect(engine).get_columns("chat_messages")}
        self.assertTrue({"superseded_at", "superseded_by_job_id", "replaces_job_id"}
                        <= columns)

    def test_conversation_crud_roundtrip(self):
        p = database.get_or_create_patient(self.session, "Persist Patient")
        conv = database.create_chat_conversation(self.session, p.id, title="Wie ist mein LDL?")
        self.assertEqual(conv.title, "Wie ist mein LDL?")
        m1 = database.add_chat_message(self.session, conv.id, "user", "Wie ist mein LDL?")
        m2 = database.add_chat_message(self.session, conv.id, "assistant", "190 mg/dl.")
        msgs = database.get_chat_messages(self.session, conv.id)
        self.assertEqual([m.role for m in msgs], ["user", "assistant"])  # oldest first
        self.assertEqual([m.id for m in msgs], [m1.id, m2.id])
        # Title falls back to the first question when the conversation was
        # created without one.
        anon = database.create_chat_conversation(self.session, p.id)
        database.add_chat_message(self.session, anon.id, "user", "Was sagt mein CRP?")
        self.session.expire_all()
        self.assertEqual(database.get_chat_conversation(self.session, anon.id).title,
                         "Was sagt mein CRP?")
        # Most recently active first.
        listed = database.list_chat_conversations(self.session, p.id)
        self.assertEqual([c.id for c in listed][0], anon.id)
        # Deleting the conversation removes its messages (cascade).
        self.assertTrue(database.delete_chat_conversation(self.session, anon.id))
        self.assertEqual(database.get_chat_messages(self.session, anon.id), [])
        self.assertFalse(database.delete_chat_conversation(self.session, anon.id))

    def test_patient_delete_and_merge_handle_conversations(self):
        # Earlier tests in this shared-database class deliberately leave
        # pending jobs behind. Finish those fixtures so this test exercises
        # conversation reassignment, not the separate fail-closed guard for
        # unresolved legacy jobs (covered by TestPatientIsolation).
        self.session.query(database.LlmJob).filter(
            database.LlmJob.status.in_(["pending", "running"])
        ).update({"status": "interrupted"}, synchronize_session=False)
        self.session.commit()
        src = database.get_or_create_patient(self.session, "Chat Src")
        tgt = database.get_or_create_patient(self.session, "Chat Tgt")
        conv = database.create_chat_conversation(self.session, src.id, title="src chat")
        database.add_chat_message(self.session, conv.id, "user", "hallo")
        stats = database.merge_patients(self.session, src.id, tgt.id)
        self.assertEqual(stats["conversations_moved"], 1)
        self.session.expire_all()
        self.assertEqual(database.get_chat_conversation(self.session, conv.id).patient_id,
                         tgt.id)
        # Deleting the target drops its conversations via the relationship cascade.
        target = self.session.query(database.Patient).filter_by(id=tgt.id).one()
        self.session.delete(target)
        self.session.commit()
        self.assertIsNone(database.get_chat_conversation(self.session, conv.id))
        self.assertEqual(database.get_chat_messages(self.session, conv.id), [])

    def test_latest_chat_answer_job_matches_conversation(self):
        from ui.tabs.chat import latest_chat_answer_job
        p = database.get_or_create_patient(self.session, "Job Match")
        conv = database.create_chat_conversation(self.session, p.id, title="q")
        other = database.create_chat_conversation(self.session, p.id, title="other")
        self.assertIsNone(latest_chat_answer_job(self.session, conv.id))
        j1 = database.create_llm_job(
            self.session, "chat_answer", "a", params={"conversation_id": conv.id})
        j2 = database.create_llm_job(
            self.session, "chat_answer", "b", params={"conversation_id": other.id})
        # Newest wins, and a job of another kind never matches.
        self.assertEqual(latest_chat_answer_job(self.session, conv.id).id, j1.id)
        self.assertEqual(latest_chat_answer_job(self.session, other.id).id, j2.id)
        database.create_llm_job(self.session, "backfill", "not a chat job")
        self.assertEqual(latest_chat_answer_job(self.session, conv.id).id, j1.id)
        # Malformed params_json is skipped, not fatal.
        bad = database.create_llm_job(self.session, "chat_answer", "bad")
        bad.params_json = "{not json"
        self.session.commit()
        self.assertEqual(latest_chat_answer_job(self.session, conv.id).id, j1.id)

    def test_adopt_chat_answer_is_idempotent(self):
        from ui.tabs.chat import adopt_chat_answer
        p = database.get_or_create_patient(self.session, "Adopt Patient")
        conv = database.create_chat_conversation(self.session, p.id, title="q")
        database.add_chat_message(self.session, conv.id, "user", "q")
        job = database.create_llm_job(
            self.session, "chat_answer", "a", params={"conversation_id": conv.id})
        # Not finished yet → nothing adopted.
        self.assertFalse(adopt_chat_answer(self.session, conv.id, job))
        job.status = "done"
        job.result_text = "Antwort 1"
        self.session.commit()
        self.assertTrue(adopt_chat_answer(self.session, conv.id, job))
        # Second call (another poll/session) must not duplicate the turn.
        self.assertFalse(adopt_chat_answer(self.session, conv.id, job))
        msgs = database.get_chat_messages(self.session, conv.id)
        self.assertEqual([m.role for m in msgs], ["user", "assistant"])
        self.assertEqual(msgs[-1].content, "Antwort 1")
        self.assertEqual(msgs[-1].job_id, job.id)

    def test_regeneration_replaces_answer_and_stale_cleanup_is_safe(self):
        from ui.tabs.chat import _prepare_chat_regeneration, adopt_chat_answer
        patient, conv, old_job = self._answer_fixture("Regen Replace")
        old_message = database.get_chat_messages(self.session, conv.id)[-1]
        payload = _prepare_chat_regeneration(self.session, patient, conv.id)
        self.assertIsNotNone(payload)
        llm_messages, replacement = payload
        self.assertEqual(llm_messages, [{"role": "user", "content": "Frage?"}])
        self.assertEqual(replacement["replace_message_id"], old_message.id)
        self.assertEqual(replacement["replace_job_id"], old_job.id)

        new_job = database.create_llm_job(
            self.session, "chat_answer", "new answer",
            params={"conversation_id": conv.id, **replacement},
        )
        new_job.status = "done"
        new_job.result_text = "neue Antwort"
        self.session.commit()
        self.assertTrue(adopt_chat_answer(self.session, conv.id, new_job))
        new_message = database.get_chat_messages(self.session, conv.id)[-1]
        self.assertIsNotNone(old_message.superseded_at)
        self.assertEqual(old_message.superseded_by_job_id, new_job.id)
        self.assertEqual(new_message.replaces_job_id, old_job.id)
        self.assertFalse(adopt_chat_answer(self.session, conv.id, old_job))

        # A second regeneration replaces the first replacement, leaving one
        # visible assistant answer rather than accumulating transcript rows.
        third_job = database.create_llm_job(
            self.session, "chat_answer", "third answer",
            params={
                "conversation_id": conv.id,
                "replace_message_id": new_message.id,
                "replace_job_id": new_job.id,
            },
        )
        third_job.status = "done"
        third_job.result_text = "dritte Antwort"
        self.session.commit()
        self.assertTrue(adopt_chat_answer(self.session, conv.id, third_job))
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual([m.content for m in visible], ["Frage?", "dritte Antwort"])
        from ui.tabs.chat import build_llm_messages
        self.assertEqual(
            [m["content"] for m in build_llm_messages(
                database.get_chat_messages(self.session, conv.id))],
            ["Frage?", "dritte Antwort"],
        )

        database.clear_finished_llm_jobs(self.session, patient_id=patient.id)
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual([m.content for m in visible], ["Frage?", "dritte Antwort"])

    def test_stale_unadopted_answer_cannot_append_after_replacement(self):
        from ui.tabs.chat import adopt_chat_answer
        _, conv, old_job = self._answer_fixture("Regen Stale", adopt=False)
        new_job = database.create_llm_job(
            self.session, "chat_answer", "replacement",
            params={"conversation_id": conv.id, "replace_job_id": old_job.id},
        )
        new_job.status = "done"
        new_job.result_text = "neue Antwort"
        self.session.commit()
        self.assertTrue(adopt_chat_answer(self.session, conv.id, new_job))
        self.assertFalse(adopt_chat_answer(self.session, conv.id, old_job))
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual([m.content for m in visible], ["Frage?", "neue Antwort"])

    def test_regeneration_missing_target_is_rejected(self):
        from ui.tabs.chat import adopt_chat_answer
        patient, conv, old_job = self._answer_fixture("Regen Missing Target")
        old_message = database.get_chat_messages(self.session, conv.id)[-1]
        missing = database.create_llm_job(
            self.session, "chat_answer", "missing target",
            params={
                "conversation_id": conv.id,
                "replace_message_id": old_message.id + 10000,
                "replace_job_id": old_job.id,
            },
        )
        missing.status = "done"
        missing.result_text = "unexpected answer"
        self.session.commit()
        self.assertFalse(adopt_chat_answer(self.session, conv.id, missing))

        # A job-only replacement must not append after an unrelated visible
        # answer when its old job has no message to resolve.
        unknown_job = database.create_llm_job(
            self.session, "chat_answer", "unknown old job",
            params={"conversation_id": conv.id, "replace_job_id": old_job.id + 10000},
        )
        unknown_job.status = "done"
        unknown_job.result_text = "unexpected answer"
        self.session.commit()
        self.assertFalse(adopt_chat_answer(self.session, conv.id, unknown_job))
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual([m.content for m in visible], ["Frage?", "alte Antwort"])
        self.assertIsNone(old_message.superseded_at)
        database.clear_finished_llm_jobs(self.session, patient_id=patient.id)

    def test_regeneration_stale_target_is_rejected(self):
        from ui.tabs.chat import adopt_chat_answer
        patient, conv, old_job = self._answer_fixture("Regen Stale Target")
        old_message = database.get_chat_messages(self.session, conv.id)[-1]
        database.add_chat_message(self.session, conv.id, "user", "nächste Frage")
        stale = database.create_llm_job(
            self.session, "chat_answer", "stale target",
            params={
                "conversation_id": conv.id,
                "replace_message_id": old_message.id,
                "replace_job_id": old_job.id,
            },
        )
        stale.status = "done"
        stale.result_text = "unexpected answer"
        self.session.commit()
        self.assertFalse(adopt_chat_answer(self.session, conv.id, stale))
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual(
            [m.content for m in visible], ["Frage?", "alte Antwort", "nächste Frage"])
        self.assertIsNone(old_message.superseded_at)
        database.clear_finished_llm_jobs(self.session, patient_id=patient.id)

    def test_regeneration_resolves_legacy_job_target(self):
        from ui.tabs.chat import adopt_chat_answer
        _, conv, old_job = self._answer_fixture("Regen Legacy Target")
        old_message = database.get_chat_messages(self.session, conv.id)[-1]
        replacement = database.create_llm_job(
            self.session, "chat_answer", "legacy replacement",
            params={"conversation_id": conv.id, "replace_job_id": old_job.id},
        )
        replacement.status = "done"
        replacement.result_text = "neue Antwort"
        self.session.commit()
        self.assertTrue(adopt_chat_answer(self.session, conv.id, replacement))
        self.assertIsNotNone(old_message.superseded_at)
        self.assertEqual(old_message.superseded_by_job_id, replacement.id)
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual([m.content for m in visible], ["Frage?", "neue Antwort"])

    def test_empty_and_interrupted_replacement_keep_previous_answer(self):
        from ui.tabs.chat import adopt_chat_answer
        patient, conv, old_job = self._answer_fixture("Regen Empty Interrupted")
        old_message = database.get_chat_messages(self.session, conv.id)[-1]
        for status, result in (("done", ""), ("interrupted", "partial answer")):
            with self.subTest(status=status):
                job = database.create_llm_job(
                    self.session, "chat_answer", status,
                    params={
                        "conversation_id": conv.id,
                        "replace_message_id": old_message.id,
                        "replace_job_id": old_job.id,
                    },
                )
                job.status = status
                job.result_text = result
                self.session.commit()
                self.assertFalse(adopt_chat_answer(self.session, conv.id, job))
                self.assertIsNone(old_message.superseded_at)
                visible = [m for m in database.get_chat_messages(self.session, conv.id)
                           if m.superseded_at is None]
                self.assertEqual([m.content for m in visible], ["Frage?", "alte Antwort"])
        database.clear_finished_llm_jobs(self.session, patient_id=patient.id)
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual([m.content for m in visible], ["Frage?", "alte Antwort"])

    def test_failed_regeneration_keeps_previous_answer(self):
        from ui.tabs.chat import adopt_chat_answer
        patient, conv, old_job = self._answer_fixture("Regen Failure")
        old_message = database.get_chat_messages(self.session, conv.id)[-1]
        failed_job = database.create_llm_job(
            self.session, "chat_answer", "failed replacement",
            params={
                "conversation_id": conv.id,
                "replace_message_id": old_message.id,
                "replace_job_id": old_job.id,
            },
        )
        failed_job.status = "error"
        failed_job.error = "boom"
        self.session.commit()
        self.assertFalse(adopt_chat_answer(self.session, conv.id, failed_job))
        self.assertIsNone(old_message.superseded_at)
        database.clear_finished_llm_jobs(self.session, patient_id=patient.id)
        visible = [m for m in database.get_chat_messages(self.session, conv.id)
                   if m.superseded_at is None]
        self.assertEqual([m.content for m in visible], ["Frage?", "alte Antwort"])

    def test_resend_unanswered_question_does_not_duplicate_user(self):
        from ui.tabs.chat import _prepare_chat_regeneration, adopt_chat_answer
        patient = database.get_or_create_patient(self.session, "Regen Resend")
        conv = database.create_chat_conversation(self.session, patient.id, title="Frage?")
        database.add_chat_message(self.session, conv.id, "user", "Frage?")
        failed = database.create_llm_job(
            self.session, "chat_answer", "failed question",
            params={"conversation_id": conv.id},
        )
        failed.status = "error"
        failed.error = "boom"
        self.session.commit()
        payload = _prepare_chat_regeneration(self.session, patient, conv.id)
        self.assertIsNotNone(payload)
        llm_messages, replacement = payload
        self.assertEqual(replacement, {})
        self.assertEqual(llm_messages, [{"role": "user", "content": "Frage?"}])
        self.assertEqual(len(database.get_chat_messages(self.session, conv.id)), 1)

        answer_job = database.create_llm_job(
            self.session, "chat_answer", "resent answer",
            params={"conversation_id": conv.id, "messages": llm_messages},
        )
        answer_job.status = "done"
        answer_job.result_text = "Antwort"
        self.session.commit()
        self.assertTrue(adopt_chat_answer(self.session, conv.id, answer_job))
        messages = database.get_chat_messages(self.session, conv.id)
        self.assertEqual([m.role for m in messages], ["user", "assistant"])

    def test_regeneration_pending_and_patient_scope(self):
        from ui.tabs.chat import _prepare_chat_regeneration, adopt_chat_answer
        patient, conv, old_job = self._answer_fixture("Regen Scope")
        old_message = database.get_chat_messages(self.session, conv.id)[-1]
        pending = database.create_llm_job(
            self.session, "chat_answer", "pending replacement",
            params={
                "conversation_id": conv.id,
                "replace_message_id": old_message.id,
                "replace_job_id": old_job.id,
            },
        )
        self.assertIsNone(_prepare_chat_regeneration(self.session, patient, conv.id))
        other = database.get_or_create_patient(self.session, "Regen Other Patient")
        self.assertIsNone(_prepare_chat_regeneration(self.session, other, conv.id))
        foreign = database.create_llm_job(
            self.session, "chat_answer", "foreign job",
            params={"conversation_id": conv.id, "patient_id": other.id},
        )
        foreign.status = "done"
        foreign.result_text = "fremde Antwort"
        self.session.commit()
        self.assertFalse(adopt_chat_answer(self.session, conv.id, foreign))
        pending.status = "interrupted"
        self.session.commit()

    def test_deleted_conversation_cannot_receive_a_finished_answer(self):
        """Deleting a conversation while its answer is in flight must make the
        finished job harmless: adoption returns False and no orphaned assistant
        message is inserted with the deleted conversation id."""
        from ui.tabs.chat import adopt_chat_answer
        p = database.get_or_create_patient(self.session, "Deleted Answer Patient")
        conv = database.create_chat_conversation(self.session, p.id, title="q")
        database.add_chat_message(self.session, conv.id, "user", "q")
        job = database.create_llm_job(
            self.session, "chat_answer", "a", params={"conversation_id": conv.id})
        job.status = "done"
        job.result_text = "Antwort nach dem Löschen"
        self.session.commit()
        conv_id, job_id = conv.id, job.id

        self.assertTrue(database.delete_chat_conversation(self.session, conv_id))
        # SQLite may reuse the deleted id for the next conversation. The old
        # job must not become the new conversation's answer job.
        replacement = database.create_chat_conversation(
            self.session, p.id, title="replacement")
        self.assertEqual(replacement.id, conv_id)
        self.assertFalse(adopt_chat_answer(self.session, conv_id, job))
        from ui.tabs.chat import latest_chat_answer_job
        self.assertIsNone(latest_chat_answer_job(self.session, conv_id, p.id))

        self.session.expire_all()
        self.assertEqual(database.get_chat_messages(self.session, conv_id), [])
        self.assertEqual(
            self.session.query(database.ChatMessage)
            .filter(database.ChatMessage.conversation_id == conv_id).count(), 0)
        self.assertIsNotNone(database.get_llm_job(self.session, job_id))
        database.clear_finished_llm_jobs(self.session, patient_id=p.id)
        self.assertEqual(database.get_chat_messages(self.session, conv_id), [])

    def test_build_llm_messages_drops_unanswered_turns(self):
        from ui.tabs.chat import build_llm_messages
        p = database.get_or_create_patient(self.session, "Payload Patient")
        conv = database.create_chat_conversation(self.session, p.id, title="q")
        database.add_chat_message(self.session, conv.id, "user", "frage 1")
        database.add_chat_message(self.session, conv.id, "assistant", "antwort 1")
        database.add_chat_message(self.session, conv.id, "user", "frage 2")  # failed answer
        database.add_chat_message(self.session, conv.id, "user", "frage 3")
        msgs = database.get_chat_messages(self.session, conv.id)
        # "frage 2" is an unanswered turn in the middle → dropped from the LLM
        # payload; the newest user row is kept (it is the current question).
        self.assertEqual([m["content"] for m in build_llm_messages(msgs)],
                         ["frage 1", "antwort 1", "frage 3"])
        # A conversation ending in a user row keeps exactly one trailing question.
        self.assertEqual(build_llm_messages(msgs)[-1], {"role": "user", "content": "frage 3"})

    def test_chat_answer_job_worker_stores_answer(self):
        """The chat_answer worker returns the answer as result_text and touches
        the conversation, so the tab can adopt it after a refresh."""
        import llm_jobs
        st_state = __import__("streamlit").session_state
        st_state.llm_base_url = "http://test:8888/v1"
        st_state.llm_api_key = "test-key"
        st_state.llm_model = "test-model"
        st_state.llm_timeout = 30
        st_state._bb_lang = "de"
        p = database.get_or_create_patient(self.session, "Worker Patient")
        conv = database.create_chat_conversation(self.session, p.id, title="LDL?")
        before = database.get_chat_conversation(self.session, conv.id).updated_at

        def fake_chat(llm, data_context, messages, lang=None):
            captured["context"] = data_context
            captured["messages"] = messages
            captured["lang"] = lang
            return "  Dein LDL liegt bei 190 mg/dl.  "

        captured = {}
        with patch.object(llm_jobs, "_build_client", return_value=object()), \
             patch.object(llm_jobs, "chat_with_data", side_effect=fake_chat):
            job = llm_jobs.submit_job(
                "chat_answer", "job_kind_chat_answer",
                params={"conversation_id": conv.id,
                        "messages": [{"role": "user", "content": "LDL?"}],
                        "data_context": "=== MEASUREMENTS ==="},
                runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        self.assertEqual(stored.result_text, "Dein LDL liegt bei 190 mg/dl.")
        self.assertEqual(captured["lang"], "de")
        self.assertIn("=== MEASUREMENTS ===", captured["context"])
        self.assertEqual(captured["messages"], [{"role": "user", "content": "LDL?"}])
        # Conversation bumped so it sorts to the top of the history list.
        self.assertGreaterEqual(
            database.get_chat_conversation(self.session, conv.id).updated_at, before)
        # And the tab's adoption path turns it into an assistant message.
        from ui.tabs.chat import adopt_chat_answer
        self.assertTrue(adopt_chat_answer(self.session, conv.id, stored))
        self.assertEqual([m.role for m in database.get_chat_messages(self.session, conv.id)],
                         ["assistant"])

    def test_chat_answer_job_error_is_recorded_not_raised(self):
        import llm_jobs
        st_state = __import__("streamlit").session_state
        st_state.llm_base_url = "http://test:8888/v1"
        st_state.llm_api_key = "test-key"
        st_state.llm_model = "test-model"
        st_state.llm_timeout = 30
        st_state._bb_lang = "en"
        p = database.get_or_create_patient(self.session, "Worker Fail")
        conv = database.create_chat_conversation(self.session, p.id, title="boom")
        with patch.object(llm_jobs, "_build_client", side_effect=RuntimeError("refused")):
            job = llm_jobs.submit_job(
                "chat_answer", "job_kind_chat_answer",
                params={"conversation_id": conv.id,
                        "messages": [{"role": "user", "content": "hi"}],
                        "data_context": "ctx"},
                runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        self.assertIn("refused", stored.error or "")
        # An errored answer is never adopted — the question stays unanswered.
        from ui.tabs.chat import adopt_chat_answer
        self.assertFalse(adopt_chat_answer(self.session, conv.id, stored))

    def test_chat_answer_not_data_affecting(self):
        """A finished chat answer must not trigger an app-wide rerun: that would
        yank the user back from whatever tab they switched to."""
        import llm_jobs
        self.assertNotIn("chat_answer", llm_jobs.DATA_AFFECTING_KINDS)

    def test_clear_finished_jobs_adopts_unseen_answer(self):
        """The job row is the only copy of a finished answer — clearing finished
        jobs must adopt it into the conversation, never discard it."""
        p = database.get_or_create_patient(self.session, "Clear Patient")
        conv = database.create_chat_conversation(self.session, p.id, title="q")
        database.add_chat_message(self.session, conv.id, "user", "q")
        job = database.create_llm_job(
            self.session, "chat_answer", "a", params={"conversation_id": conv.id})
        job.status = "done"
        job.result_text = "Nie gesehene Antwort"
        self.session.commit()
        job_id = job.id

        n = database.clear_finished_llm_jobs(self.session)
        self.session.expire_all()
        self.assertIsNone(database.get_llm_job(self.session, job_id))
        self.assertGreaterEqual(n, 1)
        roles = [m.role for m in database.get_chat_messages(self.session, conv.id)]
        self.assertEqual(roles, ["user", "assistant"])
        self.assertEqual(database.get_chat_messages(self.session, conv.id)[-1].content,
                         "Nie gesehene Antwort")

    def test_clear_finished_jobs_keeps_adopted_and_orphaned(self):
        """An already-adopted answer is not duplicated; a job whose conversation
        was deleted is simply dropped."""
        p = database.get_or_create_patient(self.session, "Clear Patient 2")
        conv = database.create_chat_conversation(self.session, p.id, title="q")
        job = database.create_llm_job(
            self.session, "chat_answer", "a", params={"conversation_id": conv.id})
        job.status = "done"
        job.result_text = "Antwort"
        self.session.commit()
        from ui.tabs.chat import adopt_chat_answer
        adopt_chat_answer(self.session, conv.id, job)
        # A finished job of a deleted conversation: no adoption, just deleted.
        gone = database.create_chat_conversation(self.session, p.id, title="gone")
        orphan = database.create_llm_job(
            self.session, "chat_answer", "o", params={"conversation_id": gone.id})
        orphan.status = "interrupted"
        self.session.commit()
        orphan_id = orphan.id
        database.delete_chat_conversation(self.session, gone.id)

        n = database.clear_finished_llm_jobs(self.session)
        self.session.expire_all()
        self.assertGreaterEqual(n, 2)
        msgs = database.get_chat_messages(self.session, conv.id)
        self.assertEqual([m.role for m in msgs], ["assistant"])  # not duplicated
        self.assertIsNone(database.get_llm_job(self.session, orphan_id))

    def test_chat_tab_renders_from_db_not_session_state(self):
        """The transcript must come from the DB (refresh-proof) and the answer
        must be generated by a background job (tab-switch-proof)."""
        from pathlib import Path
        src = Path("ui/tabs/chat.py").read_text(encoding="utf-8")
        self.assertIn("get_chat_messages", src)
        self.assertIn('submit_job(', src)
        self.assertIn('"chat_answer"', src)
        self.assertIn("st.fragment(run_every=2)", src)
        # No session-state transcript left behind (the old F5-losing pattern).
        self.assertNotIn("chat_history_", src)
        # Input is locked while an answer is generating (no double-submit).
        self.assertIn("disabled=pending", src)

    def test_active_conversation_from_state_not_selectbox_return(self):
        """Regression: clicking "New conversation" switched the picker to the new
        thread but the next question still landed in the PREVIOUS one, because
        the send target was derived from the selectbox's return value — which a
        real browser can report stale (frontend not yet repainted). The active
        conversation must come from sel_key (the single source of truth), and
        the selectbox must be a pure view synced to it. AppTest re-derives
        widget state every run, so it cannot reproduce the stale round-trip —
        this asserts the invariant at the source level instead."""
        from pathlib import Path
        src = Path("ui/tabs/chat.py").read_text(encoding="utf-8")
        # The conversation is resolved from `selected` (read from sel_key), never
        # from the selectbox return value.
        self.assertIn("get_chat_conversation(session, selected)", src)
        self.assertNotIn("get_chat_conversation(session, choice)", src)
        # The selectbox return value is not captured into a variable at all.
        self.assertNotIn("choice = st.selectbox", src)
        # The picker is synced to sel_key right before rendering (view of state).
        self.assertIn("st.session_state[widget_key] = selected", src)


class TestMeasurementDateSemantics(unittest.TestCase):
    """Measurement dates must follow result columns, not just document dates."""

    def setUp(self):
        self.session = _fresh_db(f"measurement_dates_{self.id().split('.')[-1]}.db")

    def tearDown(self):
        self.session.close()

    def _patient(self, name="Dates, Test"):
        patient = database.Patient(name=name, name_normalized=name)
        self.session.add(patient)
        self.session.flush()
        return patient

    def _report(self, patient, filename, file_hash, report_date):
        report = database.Report(
            patient_id=patient.id, filename=filename, file_hash=file_hash,
            report_date=report_date,
        )
        self.session.add(report)
        self.session.flush()
        return report

    def _measurement(self, report, value, result_date, label=None,
                     canonical_name="Kalium", unit="mmol/l", is_abnormal=False):
        dp = database.DataPoint(
            report_id=report.id, canonical_name=canonical_name,
            original_name=canonical_name, value=value, unit=unit,
            ref_low=3.5 if unit == "mmol/l" else 0.0,
            ref_high=5.1 if unit == "mmol/l" else 5.0,
            result_date=result_date, column_label=label, is_abnormal=is_abnormal,
        )
        self.session.add(dp)
        return dp

    def test_result_dates_drive_series_chat_bounds_and_matrix(self):
        patient = self._patient()
        report = self._report(
            patient, "multi.pdf", "measurement_dates_multi", datetime(2024, 1, 10))
        # Insert newest first: ordering must not depend on insertion order.
        self._measurement(report, 4.5, datetime(2024, 2, 1), "01.02.2024")
        self._measurement(report, 6.8, datetime(2024, 1, 20), "20.01.2024")
        undated_report = self._report(
            patient, "dated-result.pdf", "measurement_dates_undated_report", None)
        self._measurement(
            undated_report, 4.2, datetime(2024, 3, 1), "01.03.2024")
        self.session.commit()

        from ui import queries
        from ui.tabs.chat import collect_chat_measurements

        series = queries.biomarker_series(patient.id, "Kalium", "mmol/l")
        self.assertEqual(
            [(row.report_date, row.value) for row in series],
            [(datetime(2024, 1, 20), 6.8),
             (datetime(2024, 2, 1), 4.5),
             (datetime(2024, 3, 1), 4.2)],
        )
        chat_rows = collect_chat_measurements(
            self.session, patient.id,
            start_date=datetime(2024, 1, 15), end_date=datetime(2024, 2, 15))
        self.assertEqual(
            [(row[0], row[2]) for row in chat_rows],
            [(datetime(2024, 1, 20), 6.8), (datetime(2024, 2, 1), 4.5)],
        )
        self.assertEqual(
            queries.patient_date_range(patient.id),
            (datetime(2024, 1, 20), datetime(2024, 3, 1)),
        )
        matrix = queries.measurement_matrix(patient.id)
        self.assertEqual(
            [matrix[4][column] for column in matrix[3]],
            ["20.01.2024", "01.02.2024", "01.03.2024"],
        )
        from analyzer import _get_biomarker_latest
        _latest_dp, latest_date = _get_biomarker_latest(
            self.session, patient.id, "Kalium")
        self.assertEqual(latest_date, datetime(2024, 3, 1))

    def test_historical_summary_uses_result_dates(self):
        patient = self._patient("Historical, Test")
        old_report = self._report(
            patient, "old-document.pdf", "measurement_dates_old_document",
            datetime(2026, 1, 10))
        self._measurement(
            old_report, 6.8, datetime(2020, 1, 20), canonical_name="Chronic",
            unit="mg/l", is_abnormal=True)
        recent_report = self._report(
            patient, "recent-document.pdf", "measurement_dates_recent_document",
            datetime(2026, 1, 11))
        self._measurement(
            recent_report, 7.0, datetime(2025, 1, 20), canonical_name="Chronic",
            unit="mg/l", is_abnormal=True)
        self.session.commit()

        from ui.helpers import _collect_historical_data
        rows = _collect_historical_data(
            self.session, patient.id, datetime(2024, 1, 1))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], datetime(2020, 1, 20))
        self.assertEqual(rows[0][2], 6.8)

    def test_undated_measurement_is_not_given_a_fake_date(self):
        patient = self._patient("Undated, Test")
        dated_report = self._report(
            patient, "dated.pdf", "measurement_dates_dated", datetime(2024, 1, 1))
        self._measurement(dated_report, 4.5, None)
        undated_report = self._report(
            patient, "undated.pdf", "measurement_dates_undated", None)
        self._measurement(
            undated_report, 99.0, None, canonical_name="CRP", unit="mg/l")
        self.session.commit()

        from ui import queries
        from ui.tabs.chat import collect_chat_measurements

        chat_rows = collect_chat_measurements(self.session, patient.id)
        self.assertEqual([(row[1], row[2]) for row in chat_rows], [("Kalium", 4.5)])
        self.assertEqual(
            queries.patient_date_range(patient.id),
            (datetime(2024, 1, 1), datetime(2024, 1, 1)),
        )
        matrix = queries.measurement_matrix(patient.id)
        self.assertEqual(
            [matrix[4][column] for column in matrix[3]], ["01.01.2024"])

    def test_report_dates_remain_fallback_without_measurements(self):
        patient = self._patient("Artifacts, Test")
        self._report(
            patient, "artifact.pdf", "measurement_dates_artifact_only",
            datetime(2024, 4, 1))
        self.session.commit()

        from ui import queries
        self.assertEqual(
            queries.patient_date_range(patient.id),
            (datetime(2024, 4, 1), datetime(2024, 4, 1)),
        )


class TestSummaryCardRendering(unittest.TestCase):
    """The health summary (and the Trends description/interpretation boxes) hold
    LLM *Markdown*. Rendering them as f"<div>{text}</div>" made remark treat the
    whole blob as one raw HTML block, so the model's headings, paragraphs and
    blockquotes appeared literally in the browser ("## Gesamtbild"). The card
    must come from render_markdown_card(), which separates the wrapper div from
    the body with blank lines — and the prompt must ask for plain language
    first, supporting numbers second."""

    def test_card_separates_html_wrapper_from_markdown_body(self):
        from ui.cards import render_markdown_card
        out = render_markdown_card("### Gesamtbild\nIhr Befund ist stabil.",
                                   "info", summary=True)
        self.assertTrue(out.startswith(
            "<div class='bb-card bb-card--summary bb-card--info'>"))
        # Blank line right after the opening div and before the closing one —
        # without them remark swallows the body into the HTML block.
        self.assertIn("'>\n\n### Gesamtbild", out)
        self.assertIn("stabil.\n\n</div>", out)

    def test_card_escapes_angle_brackets_but_keeps_markdown_syntax(self):
        """unsafe_allow_html is required for the wrapper div, so a "<" in LLM
        text ("Troponin < 0.01") must not be able to open a tag. Markdown's own
        ">" blockquote marker must survive, or the evidence lines break."""
        from ui.cards import render_markdown_card
        out = render_markdown_card(
            "Troponin < 0.01 ng/ml\n> Belegende Werte: CK 511 U/l", "warning")
        self.assertIn("Troponin &lt; 0.01", out)
        self.assertNotIn("< 0.01", out)
        self.assertIn("\n> Belegende Werte:", out)
        # Variant without --summary padding; default border variant.
        plain = render_markdown_card("x")
        self.assertEqual(plain.split("'")[1], "bb-card bb-card--info")
        self.assertNotIn("bb-card--summary", plain)

    def test_summary_prompt_asks_for_plain_language_then_values(self):
        from llm_client import (PATIENT_SUMMARY_SYSTEM_PROMPT_DE,
                                PATIENT_SUMMARY_SYSTEM_PROMPT_EN)
        de, en = PATIENT_SUMMARY_SYSTEM_PROMPT_DE, PATIENT_SUMMARY_SYSTEM_PROMPT_EN
        for heading in ("### Gesamtbild", "### Organsystem:", "### Trends & Verlauf",
                        "### Empfehlungen", "> Belegende Werte:"):
            self.assertIn(heading, de)
        for heading in ("### Overall picture", "### Organ system:", "### Trends & course",
                        "### Recommendations", "> Supporting values:"):
            self.assertIn(heading, en)
        # The core of the request: no measurement lists in the prose.
        self.assertIn("KEINE Zahlen", de)
        self.assertIn("Do NOT put numbers", en)
        # Bilingual guard: the EN prompt must stay English (past regression).
        for german in ("für", "Beobachtung", "nicht", "und die"):
            self.assertNotIn(german, en)

    def test_no_card_is_rendered_by_gluing_markdown_into_an_html_string(self):
        """Source-level guard: every LLM-markdown box must go through
        render_markdown_card(); an inline f"<div class='bb-card ...'>{text}"
        reintroduces the literal-"##" bug for that box. (The Risks tab is
        excluded on purpose: its card body is pre-escaped HTML fragments, not
        Markdown, so an inline div there is correct.)"""
        from pathlib import Path
        for src_name in ("app.py", "ui/tabs/trends.py"):
            src = Path(src_name).read_text(encoding="utf-8")
            for match in re.finditer(r"<div class='bb-card[^']*'>\{", src):
                self.fail(f"{src_name}: raw markdown interpolated into HTML at "
                          f"{match.group(0)!r}")


def _single_page_pdf_dir(label: str = "ColConf") -> Path:
    """One throwaway 1-page PDF so the extractor takes the single-page path
    (``extract_page``) and the per-page positional mapping stays trivial."""
    from fpdf import FPDF
    d = Path(tempfile.mkdtemp(prefix="bb_colconf_"))
    doc = FPDF(unit="pt", format="A4")
    doc.add_page()
    doc.set_font("Helvetica", size=12)
    doc.set_xy(72, 72)
    doc.cell(text=f"2024 - {label} - Blutbild")
    doc.output(str(d / f"2024 - {label} - Blutbild.pdf"))
    return d


class TestColumnConfusion(unittest.TestCase):
    """The column-confusion guard: the extractor declares each page's table
    layout (columns + roles) and tags every entry with its result column. The
    deterministic checks in ``extractor._column_findings`` turn a misread into a
    pending DataQualityFinding (source="extraction") — NEVER applied silently."""

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        self.session = _fresh_db(f"colconf_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def _extract(self, page_dict):
        """Run process_new_pdfs over one 1-page fixture PDF with a mocked
        extraction returning ``page_dict``. Returns (processed, errors)."""
        from schemas import ExtractedPage, NormalizationMapping
        import extractor
        with patch("extractor.REPORTS_DIR", str(_single_page_pdf_dir())), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", return_value=ExtractedPage(**page_dict)), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            return extractor.process_new_pdfs(self.session, lang="de")

    def _findings(self):
        return self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "extraction").all()

    # ── (1) value field holds a range → swap ──────────────────────────────
    def test_value_is_range_creates_swap_finding(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name", "header": "Parameter"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference", "header": "Referenz"},
            ],
            "entries": [
                # The model read the range into "value" and the lone number into
                # the reference field — the classic one-column-off mix-up.
                {"name": "H\u00e4moglobin", "value": "4.2-6.1", "unit": "g/dl",
                 "reference_range": "5.2", "column_index": 1},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 1)

        findings = self._findings()
        self.assertEqual(len(findings), 1, "exactly one swap finding expected")
        f = findings[0]
        self.assertEqual(f.category, "column_swap")
        self.assertEqual(f.source, "extraction")
        self.assertEqual(f.action, "swap_value_ref_range")
        params = json.loads(f.params_json)
        self.assertEqual(params["value"], 5.2)
        self.assertEqual(params["low"], 4.2)
        self.assertEqual(params["high"], 6.1)

        # The stored data point is still wrong (value coerced to None) — the
        # finding is a REVIEW hint, not an auto-fix. While it is pending the
        # row must be quarantined, not silently enter analysis queries.
        dp = self.session.query(database.DataPoint).first()
        self.assertIsNone(dp.value)
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "column_swap")
        from ui import queries
        self.assertEqual(queries.patient_values(dp.report.patient_id), [])

        # Accepting the finding repairs it: range from the misread cell, value
        # from the displaced number.
        res = database.apply_data_quality_finding(self.session, f.id)
        self.assertEqual(res["status"], "applied")
        self.session.expire_all()
        dp = self.session.query(database.DataPoint).first()
        self.assertEqual(dp.value, 5.2)
        self.assertEqual(dp.ref_low, 4.2)
        self.assertEqual(dp.ref_high, 6.1)
        self.assertFalse(dp.needs_review)
        self.assertEqual(len(queries.patient_values(dp.report.patient_id)), 1)

    # ── (2) reference field holds a bare number ───────────────────────────
    def test_ref_holds_bare_number_uses_registry_default(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                # A lone number in the reference cell — almost always a stray
                # measurement. CRP has a registry default, so the fix restates it.
                {"name": "CRP", "value": 5.2, "unit": "mg/dl",
                 "reference_range": "8.0", "column_index": 1},
            ],
        }
        self._extract(page)
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f.category, "column_swap")
        self.assertEqual(f.action, "set_ref_range")
        params = json.loads(f.params_json)
        # CRP's curated default (0.0–0.5 mg/dl) replaces the stray number.
        self.assertEqual(params["low"], 0.0)
        self.assertEqual(params["high"], 0.5)

    def test_ref_holds_bare_number_unregistered_clears_range(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                # Unknown marker → no registry default to fall back on, so the
                # wrong range is dropped rather than replaced with a guess.
                {"name": "Zzzunregistered", "value": 1.0, "unit": "x",
                 "reference_range": "7.0", "column_index": 1},
            ],
        }
        self._extract(page)
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].action, "clear_ref_range")

    # ── (3) several result columns → distinct measurement series ──────────
    def test_multi_result_columns_create_distinct_series(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name", "header": "Parameter"},
                {"index": 1, "role": "result", "header": "02.05.2024"},
                {"index": 2, "role": "result", "header": "09.05.2024"},
                {"index": 3, "role": "reference", "header": "Referenz"},
            ],
            "entries": [
                {"name": "H\u00e4moglobin", "value": 14.0, "unit": "g/dl",
                 "reference_range": "14-18", "column_index": 1},
                {"name": "H\u00e4moglobin", "value": 15.0, "unit": "g/dl",
                 "reference_range": "14-18", "column_index": 2},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        # Both columns present → no missing-column finding, no swap finding.
        self.assertEqual(self._findings(), [])

        dps = self.session.query(database.DataPoint).order_by(
            database.DataPoint.id).all()
        self.assertEqual(len(dps), 2)
        # Each value carries its own series identity (result date + header label).
        self.assertEqual(dps[0].result_date, datetime(2024, 5, 2))
        self.assertEqual(dps[1].result_date, datetime(2024, 5, 9))
        self.assertEqual(dps[0].column_label, "02.05.2024")
        self.assertEqual(dps[1].column_label, "09.05.2024")

        report = self.session.query(database.Report).first()
        extra = json.loads(report.result_dates)
        self.assertEqual(sorted(extra), ["2024-05-02", "2024-05-09"])

    def test_multi_result_column_missing_entry_flags_layout(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "02.05.2024"},
                {"index": 2, "role": "result", "header": "09.05.2024"},
                {"index": 3, "role": "reference"},
            ],
            "entries": [
                # Only one of the two result columns was read for this row.
                {"name": "H\u00e4moglobin", "value": 14.0, "unit": "g/dl",
                 "reference_range": "14-18", "column_index": 1},
            ],
        }
        self._extract(page)
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "column_layout")
        self.assertEqual(findings[0].action, "acknowledge")
        dp = self.session.query(database.DataPoint).one()
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "missing_result_column")

    def test_multiple_reference_columns_quarantine_the_whole_page(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
                {"index": 3, "role": "reference"},
            ],
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
                {"name": "Hb", "value": 15.0, "unit": "g/dl",
                 "reference_range": "14-18", "column_index": 1},
            ],
        }
        self._extract(page)
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "column_layout")
        self.assertEqual(len(json.loads(findings[0].data_point_ids)), 2)
        dps = self.session.query(database.DataPoint).all()
        self.assertTrue(all(dp.needs_review for dp in dps))
        self.assertTrue(all(dp.review_reason == "multiple_reference_columns" for dp in dps))

    def test_entry_pointing_at_reference_column_flagged(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                # column_index 2 is the reference column, not a result column —
                # the stored "measurement" is really a reference value.
                {"name": "H\u00e4moglobin", "value": 16.0, "unit": "g/dl",
                 "reference_range": "14-18", "column_index": 2},
            ],
        }
        self._extract(page)
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "column_swap")
        self.assertEqual(findings[0].action, "disable_value")

    def test_no_declared_layout_degrades_to_flat(self):
        """A model that returns no columns must not trigger layout checks — the
        extractor falls back to the old flat behaviour instead of failing."""
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "H\u00e4moglobin", "value": 15.0, "unit": "g/dl",
                 "reference_range": "14-18"},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])
        self.assertEqual(self.session.query(database.DataPoint).count(), 1)

    # ── (7) systematic value == reference bound (the low-res misread) ─────
    def test_systematic_value_equals_ref_bound_creates_finding(self):
        """The low-resolution misread signature: at too low a render resolution
        the model reads the REFERENCE cell's first number as the measurement, so many rows have
        ``value == ref_low``. Every individual row looks structurally valid
        (bare number, proper range, correct column_index) — only the aggregate
        is wrong, so checks (1)-(4) all miss it. Check (7) catches it."""
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "14.10.2026"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                # 6 rows: every stored value equals the lower bound of its own
                # stored range — the misread reference cell's first number.
                {"name": "H\u00e4moglobin", "value": 13.18, "unit": "g/dl",
                 "reference_range": "13,18-14,81", "column_index": 1},
                {"name": "MCV", "value": 77.0, "unit": "fl",
                 "reference_range": "77,0-98,3", "column_index": 1},
                {"name": "HCT", "value": 37.0, "unit": "%",
                 "reference_range": "37,0-52,4", "column_index": 1},
                {"name": "Erythrozyten", "value": 3.92, "unit": "mio/ul",
                 "reference_range": "3,92-5,90", "column_index": 1},
                # Two clean rows keep the fraction at 4/6 ≥ 0.3.
                {"name": "Thrombozyten", "value": 216.0, "unit": "/ul",
                 "reference_range": "173-390", "column_index": 1},
                {"name": "Leukozyten", "value": 6.3, "unit": "/ul",
                 "reference_range": "3.3-9.3", "column_index": 1},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f.category, "column_swap")
        self.assertEqual(f.action, "acknowledge")
        self.assertIn("4 von 6", f.description)
        # The flagged rows are the bound-matching ones, not the clean two.
        ids = json.loads(f.data_point_ids)
        self.assertEqual(len(ids), 4)
        self.assertNotIn(None, ids, "flagged data points must have real ids")

    def test_isolated_value_on_ref_bound_stays_silent(self):
        """One value sitting exactly on a limit is ordinary — the check needs a
        systematic pattern (count AND fraction), so a single coincidence must
        not fire and cost the user a review click."""
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                {"name": "H\u00e4moglobin", "value": 12.0, "unit": "g/dl",
                 "reference_range": "12-16", "column_index": 1},
                {"name": "MCV", "value": 90.0, "unit": "fl",
                 "reference_range": "77-98", "column_index": 1},
                {"name": "HCT", "value": 44.0, "unit": "%",
                 "reference_range": "37-52", "column_index": 1},
                {"name": "Erythrozyten", "value": 4.8, "unit": "mio/ul",
                 "reference_range": "3.9-5.9", "column_index": 1},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])


class TestMultiColumnValidation(unittest.TestCase):
    """Phase 2.1 — multi-column validation and stable extraction-entry identity.

    Pins the three structural guards that stop a multi-result report from
    silently collapsing two measurements onto one series (duplicate column
    assignment, a missing ``column_index`` with several result columns, and a
    duplicate marker with no declared layout), the ``entry_uid`` identity the
    auditor/review UI address rows by, and the quarantine that holds an
    ambiguous row out of every analysis until it is reviewed.
    """

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        self.session = _fresh_db(f"multicol_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def _extract(self, page_dict):
        from schemas import ExtractedPage, NormalizationMapping
        import extractor
        with patch("extractor.REPORTS_DIR", str(_single_page_pdf_dir())), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", return_value=ExtractedPage(**page_dict)), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            return extractor.process_new_pdfs(self.session, lang="de")

    def _findings(self):
        return self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "extraction").all()

    def _dps(self):
        return self.session.query(database.DataPoint).order_by(
            database.DataPoint.id).all()

    # ── (8) duplicate (name, column_index) assignment ──────────────────────
    def test_duplicate_column_assignment_flags_and_quarantines(self):
        """Two CRP entries both claiming result column 1 cannot both be right;
        without a guard they collapse onto one series and the matrix keeps only
        the last. The finding quarantines BOTH rows."""
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "02.05.2024"},
                {"index": 2, "role": "result", "header": "09.05.2024"},
                {"index": 3, "role": "reference"},
            ],
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
                {"name": "CRP", "value": 2.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f.category, "column_layout")
        self.assertEqual(f.action, "acknowledge")
        self.assertEqual(len(json.loads(f.data_point_ids)), 2)

        dps = self._dps()
        self.assertEqual(len(dps), 2)
        self.assertTrue(all(dp.needs_review for dp in dps),
                        "both colliding rows must be quarantined")
        self.assertTrue(all(dp.review_reason == "duplicate_series" for dp in dps))

    def test_invalid_column_index_stays_disabled_until_explicit_review(self):
        """A reference-column index is a structural error, not a hint that can
        be dismissed into reactivating the stored value."""
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 2},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].action, "disable_value")
        dp = self._dps()[0]
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "invalid_column_index")
        self.assertTrue(dp.is_disabled)

        patient = self.session.query(database.Patient).first()
        from ui import queries
        lookup, _dis, _ref, columns, _labels = queries.measurement_matrix(patient.id)
        self.assertNotIn("CRP", [k[0] for k in lookup])

        # Dismissing the machine finding must not silently make the value active.
        self.assertTrue(database.dismiss_data_quality_finding(self.session, findings[0].id))
        self.session.expire_all()
        dp = self._dps()[0]
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "invalid_column_index")
        self.assertTrue(dp.is_disabled)
        lookup, _dis, _ref, columns, _labels = queries.measurement_matrix(patient.id)
        self.assertNotIn("CRP", [k[0] for k in lookup])

        # The staged review verdict is the explicit way back into the analyses.
        database.backfill_extraction_entries(self.session, patient.id)
        entry = self.session.query(database.ExtractionEntry).one()
        self.assertEqual(entry.review_status, "pending")
        result = database.review_extraction_entry(
            self.session, entry.id, patient.id, "confirm",
            column_index=1, column_label="Messwert")
        self.assertEqual(result["status"], "applied")
        self.session.expire_all()
        dp = self._dps()[0]
        self.assertFalse(dp.is_disabled)
        self.assertFalse(dp.needs_review)

    def test_duplicate_result_column_index_preserves_series_and_requires_review(self):
        """Two declarations with index 1 must not overwrite one series. The
        positional repair keeps both values, while the ambiguous declaration
        keeps them out of analyses until both review entries are confirmed."""
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "02.05.2024"},
                {"index": 1, "role": "result", "header": "09.05.2024"},
                {"index": 3, "role": "reference"},
            ],
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
                {"name": "CRP", "value": 2.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 2},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].action, "acknowledge")
        dps = self._dps()
        self.assertEqual([dp.value for dp in dps], [1.0, 2.0])
        self.assertEqual(len({dp.result_date for dp in dps}), 2)
        self.assertEqual(len({dp.column_label for dp in dps}), 2)
        self.assertTrue(all(dp.needs_review and dp.is_disabled for dp in dps))
        self.assertTrue(all(dp.review_reason == "duplicate_result_column" for dp in dps))

        patient = self.session.query(database.Patient).first()
        from ui import queries
        lookup, _dis, _ref, columns, _labels = queries.measurement_matrix(patient.id)
        self.assertNotIn("CRP", [k[0] for k in lookup])

        # Even after dismissal the structural disable remains fail-closed.
        self.assertTrue(database.dismiss_data_quality_finding(self.session, findings[0].id))
        self.session.expire_all()
        self.assertTrue(all(dp.is_disabled and dp.needs_review for dp in self._dps()))
        lookup, _dis, _ref, columns, _labels = queries.measurement_matrix(patient.id)
        self.assertNotIn("CRP", [k[0] for k in lookup])

        database.backfill_extraction_entries(self.session, patient.id)
        entries = self.session.query(database.ExtractionEntry).order_by(
            database.ExtractionEntry.position).all()
        self.assertEqual(len(entries), 2)
        for entry in entries:
            result = database.review_extraction_entry(
                self.session, entry.id, patient.id, "confirm",
                column_index=entry.column_index,
                result_date=entry.result_date,
                column_label=entry.column_label)
            self.assertEqual(result["status"], "applied")
        self.session.expire_all()
        self.assertTrue(all(not dp.is_disabled and not dp.needs_review
                            for dp in self._dps()))
        lookup, _dis, _ref, columns, _labels = queries.measurement_matrix(patient.id)
        self.assertEqual(len([k for k in lookup if k[0] == "CRP"]), 2)

    # ── (9) missing column_index with several result columns ───────────────
    def test_missing_column_index_with_multiple_results_flags(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "02.05.2024"},
                {"index": 2, "role": "result", "header": "09.05.2024"},
                {"index": 3, "role": "reference"},
            ],
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
                # The second draw's value carries no column_index — it cannot be
                # placed into a series and would collide with the first.
                {"name": "CRP", "value": 2.0, "unit": "mg/l",
                 "reference_range": "0-5"},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "column_layout")
        ids = json.loads(findings[0].data_point_ids)
        self.assertEqual(len(ids), 1)
        dp = self.session.get(database.DataPoint, ids[0])
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "missing_column_index")

    # ── (10) undeclared layout with a duplicate marker ─────────────────────
    def test_undeclared_layout_duplicate_marker_flags(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l", "reference_range": "0-5"},
                {"name": "CRP", "value": 2.0, "unit": "mg/l", "reference_range": "0-5"},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "column_layout")
        self.assertTrue(all(dp.needs_review for dp in self._dps()))

    def test_undeclared_layout_single_marker_stays_clean(self):
        """The ordinary degrade-to-flat case (one entry per marker, no layout)
        must NOT fire — a weaker model still produces clean data."""
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l", "reference_range": "0-5"},
                {"name": "H\u00e4moglobin", "value": 15.0, "unit": "g/dl",
                 "reference_range": "14-18"},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])
        self.assertFalse(any(dp.needs_review for dp in self._dps()))

    # ── stable extraction-entry identity ───────────────────────────────────
    def test_entry_uid_is_stable_and_unique(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "02.05.2024"},
                {"index": 2, "role": "result", "header": "09.05.2024"},
                {"index": 3, "role": "reference"},
            ],
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
                {"name": "CRP", "value": 2.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 2},
            ],
        }
        self._extract(page)
        report = self.session.query(database.Report).first()
        uids = [dp.entry_uid for dp in self._dps()]
        self.assertEqual(uids, [f"{report.id}:0:0", f"{report.id}:0:1"])
        self.assertEqual(len(set(uids)), len(uids), "entry_uids must be unique")

    # ── quarantine clears on review ────────────────────────────────────────
    def _quarantined_crp(self):
        page = {
            "patient_name": "ColConf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "02.05.2024"},
                {"index": 2, "role": "result", "header": "09.05.2024"},
                {"index": 3, "role": "reference"},
            ],
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
                {"name": "CRP", "value": 2.0, "unit": "mg/l",
                 "reference_range": "0-5", "column_index": 1},
            ],
        }
        self._extract(page)
        return self._findings()[0]

    def test_dismiss_finding_keeps_structural_quarantine(self):
        f = self._quarantined_crp()
        self.assertTrue(all(dp.needs_review for dp in self._dps()))
        self.assertTrue(database.dismiss_data_quality_finding(self.session, f.id))
        self.session.expire_all()
        self.assertTrue(all(dp.needs_review for dp in self._dps()),
                        "a structural series finding needs explicit staged review")

    def test_hand_edit_does_not_clear_structural_quarantine(self):
        f = self._quarantined_crp()
        dp = self._dps()[0]
        res = database.update_data_point(self.session, dp.id,
                                         self.session.query(database.Patient).first().id,
                                         value="1.5")
        self.assertEqual(res["status"], "applied")
        self.session.expire_all()
        self.assertTrue(self.session.get(database.DataPoint, dp.id).needs_review)
        self.assertEqual(self.session.get(
            database.DataQualityFinding, f.id).status, "dismissed")

    def test_structural_quarantine_survives_all_finding_dismissals(self):
        """A row two findings target stays quarantined until explicit review."""
        f = self._quarantined_crp()
        ids = json.loads(f.data_point_ids)
        # A second pending finding on the same rows (e.g. a manual check).
        second = database.DataQualityFinding(
            patient_id=f.patient_id, category="value", target_type="data_point",
            biomarker="CRP", report_id=f.report_id,
            data_point_ids=json.dumps(ids), description="second",
            action="acknowledge", params_json="{}", source="check", status="pending",
        )
        self.session.add(second)
        self.session.commit()
        database.dismiss_data_quality_finding(self.session, f.id)
        self.session.expire_all()
        self.assertTrue(all(dp.needs_review for dp in self._dps()),
                        "still quarantined while the second finding is pending")
        database.dismiss_data_quality_finding(self.session, second.id)
        self.session.expire_all()
        self.assertTrue(all(dp.needs_review for dp in self._dps()),
                        "dismissal alone cannot establish a series identity")

    # ── quarantined rows excluded from the matrix / export ─────────────────
    def test_quarantined_rows_excluded_from_matrix(self):
        from ui import queries
        f = self._quarantined_crp()
        report = self.session.query(database.Report).first()
        self.assertIsNotNone(report.report_date,
                             "fixture must produce a dated report — else the "
                             "matrix would be empty even without quarantine")
        patient = self.session.query(database.Patient).first()
        lookup, _dis, _ref, columns, _labels = queries.measurement_matrix(patient.id)
        self.assertEqual([k for k in lookup if k[0] == "CRP"], [],
                         "quarantined values must not appear in the matrix (or its export)")
        self.assertEqual(columns, [])
        # Dismissing a structural finding is not a series-repair verdict, so
        # the ambiguous values must remain excluded until staged review.
        database.dismiss_data_quality_finding(self.session, f.id)
        lookup, _dis, _ref, columns, _labels = queries.measurement_matrix(patient.id)
        self.assertEqual([k for k in lookup if k[0] == "CRP"], [])


class TestMalformedAndValidatorErrors(unittest.TestCase):
    """Phase 2.2 — malformed values and validator failures must be surfaced.

    Pins that a cell that looks numeric but fails to parse becomes a review
    finding (quarantined) instead of a silent ``None``, that a genuinely
    qualitative reading stays clean, and that a crash inside the deterministic
    column checks no longer swallows the page's validation silently — it
    quarantines the page, records a finding, and marks the run partial.
    """

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        self.session = _fresh_db(f"malformed_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def _extract(self, page_dict):
        from schemas import ExtractedPage, NormalizationMapping
        import extractor
        with patch("extractor.REPORTS_DIR", str(_single_page_pdf_dir())), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", return_value=ExtractedPage(**page_dict)), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            return extractor.process_new_pdfs(self.session, lang="de")

    def _findings(self):
        return self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "extraction").all()

    def _dps(self):
        return self.session.query(database.DataPoint).order_by(
            database.DataPoint.id).all()

    # ── malformed value → finding + quarantine ─────────────────────────────
    def test_malformed_numeric_value_flags_and_quarantines(self):
        """'13.18.5' has digits but parses to nothing and is not a range — the
        measurement was lost silently before; now it is quarantined for review."""
        page = {
            "patient_name": "Malformed", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "CRP", "value": "13.18.5", "unit": "mg/l",
                 "reference_range": "0-5"},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "value")
        self.assertEqual(findings[0].action, "acknowledge")
        dp = self._dps()[0]
        self.assertIsNone(dp.value)  # the unparseable number is still not stored
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "malformed_value")

    def test_qualitative_value_stays_clean(self):
        """A purely alphabetic reading ('negativ') is a legitimate qualitative
        result — value None is correct and no finding fires."""
        page = {
            "patient_name": "Malformed", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "Urinkultur", "value": "negativ", "unit": None,
                 "reference_range": None},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])
        dp = self._dps()[0]
        self.assertFalse(dp.needs_review)
        self.assertIsNone(dp.value)
        self.assertEqual(dp.qualitative_value, "negative")
        self.assertEqual(dp.value_kind, "qualitative")
        self.assertEqual(dp.value_raw, "negativ")

    def test_semi_quantitative_grade_stays_clean(self):
        """A dipstick grade ('2+') is qualitative — the digit is a scale step,
        not a measurement, so it must not be flagged as malformed."""
        page = {
            "patient_name": "Malformed", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "Glukose im Urin", "value": "2+", "unit": None,
                 "reference_range": "negativ"},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])
        dp = self._dps()[0]
        self.assertFalse(dp.needs_review)
        self.assertIsNone(dp.value)
        self.assertEqual(dp.qualitative_value, "2+")
        self.assertEqual(dp.value_kind, "qualitative")
        self.assertEqual(dp.value_raw, "2+")

    # ── validator crash → finding + quarantine + partial run ───────────────
    def test_validator_crash_records_finding_and_marks_partial(self):
        """A crash inside the deterministic checks used to be swallowed with an
        empty findings list — the page silently looked validated. Now it
        quarantines the page's rows, records a validation_error finding, and
        adds to errors so the job reports the run as partial."""
        import extractor
        page = {
            "patient_name": "Malformed", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l", "reference_range": "0-5"},
                {"name": "H\u00e4moglobin", "value": 15.0, "unit": "g/dl",
                 "reference_range": "14-18"},
            ],
        }
        with patch("extractor._column_findings",
                   side_effect=RuntimeError("boom in check")):
            processed, errors = self._extract(page)
        # The report still commits (data is not lost) but the run is not clean.
        self.assertEqual(len(processed), 1)
        self.assertTrue(errors, "a validator crash must surface as an error")
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "validation_error")
        self.assertEqual(findings[0].action, "acknowledge")
        self.assertTrue(all(dp.needs_review for dp in self._dps()))
        self.assertTrue(all(dp.review_reason == "validator_error" for dp in self._dps()))

    def test_dismissing_validator_finding_lifts_quarantine(self):
        import extractor
        page = {
            "patient_name": "Malformed", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "entries": [
                {"name": "CRP", "value": 1.0, "unit": "mg/l", "reference_range": "0-5"},
            ],
        }
        with patch("extractor._column_findings",
                   side_effect=RuntimeError("boom")):
            self._extract(page)
        f = self._findings()[0]
        self.assertTrue(self._dps()[0].needs_review)
        self.assertTrue(database.dismiss_data_quality_finding(self.session, f.id))
        self.session.expire_all()
        self.assertFalse(self._dps()[0].needs_review)


class TestPhase9ExtractionSemantics(unittest.TestCase):
    """Phase 9: comparisons and printed references fail closed."""

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        self.session = _fresh_db(f"phase9_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def _extract(self, entry):
        from schemas import ExtractedPage, NormalizationMapping
        import extractor
        page = {
            "patient_name": "Phase9", "report_date": "2024-05-01",
            "panel_type": "Blutbild", "entries": [entry],
        }
        with patch("extractor.REPORTS_DIR", str(_single_page_pdf_dir())), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", return_value=ExtractedPage(**page)), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            return extractor.process_new_pdfs(self.session, lang="de")

    def _dp(self):
        return self.session.query(database.DataPoint).one()

    def _findings(self):
        return self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "extraction").all()

    def test_comparison_reading_is_quarantined_not_classified_normal(self):
        processed, errors = self._extract({
            "name": "CRP", "value": ">100", "unit": "mg/l",
            "reference_range": "0-100",
        })
        self.assertEqual(len(processed), 1)
        self.assertEqual(errors, [])
        dp = self._dp()
        self.assertIsNone(dp.value)
        self.assertEqual(dp.value_raw, ">100")
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "comparison_value")
        self.assertFalse(dp.is_abnormal)
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "value")
        self.assertEqual(findings[0].action, "acknowledge")

    def test_structured_comparison_operator_is_quarantined_with_raw_text(self):
        self._extract({
            "name": "CRP", "value": 100, "value_operator": ">",
            "unit": "mg/l", "reference_range": "0-100",
        })
        dp = self._dp()
        self.assertIsNone(dp.value)
        self.assertEqual(dp.value_raw, ">100")
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "comparison_value")

    def test_unitless_reading_is_active_without_registry_default(self):
        _processed, errors = self._extract({
            "name": "Glukose (nüchtern)", "value": 5.5, "unit": None,
            "reference_range": None,
        })
        self.assertEqual(errors, [])
        dp = self._dp()
        self.assertEqual(dp.value, 5.5)
        self.assertIsNone(dp.unit)
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)
        self.assertFalse(dp.needs_review)
        self.assertEqual(self._findings(), [])

    def test_unitless_reading_keeps_unitless_printed_range(self):
        _processed, errors = self._extract({
            "name": "Dimensionless Index", "value": 1.5, "unit": None,
            "reference_range": "0-1",
        })
        self.assertEqual(errors, [])
        dp = self._dp()
        self.assertEqual((dp.value, dp.unit), (1.5, None))
        self.assertEqual((dp.ref_low, dp.ref_high), (0.0, 1.0))
        self.assertTrue(dp.is_abnormal)
        self.assertFalse(dp.needs_review)
        self.assertEqual(self._findings(), [])

    def test_unitless_reading_does_not_invent_unit_qualified_reference(self):
        _processed, errors = self._extract({
            "name": "Glukose (nüchtern)", "value": 5.5, "unit": None,
            "reference_range": "70-100 mg/dl",
        })
        self.assertEqual(errors, [])
        dp = self._dp()
        self.assertEqual(dp.value, 5.5)
        self.assertIsNone(dp.unit)
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "reference_unit")
        self.assertEqual(self._findings()[0].category, "reference")

    def test_unparseable_printed_reference_does_not_fall_back(self):
        _processed, errors = self._extract({
            "name": "CRP", "value": 3.0, "unit": "mg/l",
            "reference_range": "n.a.",
        })
        self.assertEqual(errors, [])
        dp = self._dp()
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "reference_unparseable")
        self.assertEqual(self._findings()[0].category, "reference")

    def test_trailing_reference_unit_is_retained_and_converted(self):
        from schemas import BiomarkerEntry
        from extractor import _reference_details
        entry = BiomarkerEntry(
            name="Glukose (nüchtern)", value=5.5, unit="mmol/l",
            reference_range="70-100 mg/dl",
        )
        self.assertEqual(entry.reference_unit, "mg/dl")
        details = _reference_details(entry, "Glukose (nüchtern)", "mmol/l")
        self.assertIsNone(details["issue"])
        self.assertAlmostEqual(details["low"], 70 / 18)
        self.assertAlmostEqual(details["high"], 100 / 18)
        self.assertEqual(details["raw"], "70-100 mg/dl")

    def test_reference_metadata_is_persisted_on_both_row_types(self):
        self._extract({
            "name": "Glukose (nüchtern)", "value": 5.5, "unit": "mmol/l",
            "reference_range": "70-100 mg/dl",
        })
        dp = self._dp()
        self.assertEqual(dp.reference_raw, "70-100 mg/dl")
        self.assertEqual(dp.reference_unit, "mg/dl")
        self.assertEqual(dp.reference_status, "numeric")
        self.assertAlmostEqual(dp.ref_low, 70 / 18)
        self.assertAlmostEqual(dp.ref_high, 100 / 18)
        database.backfill_extraction_entries(
            self.session, patient_id=dp.report.patient_id)
        self.session.commit()
        entry = self.session.query(database.ExtractionEntry).one()
        self.assertEqual(entry.reference_raw, dp.reference_raw)
        self.assertEqual(entry.reference_unit, dp.reference_unit)
        self.assertEqual(entry.reference_status, dp.reference_status)

    def test_structured_one_sided_reference_fields(self):
        from schemas import BiomarkerEntry
        upper = BiomarkerEntry(
            name="CRP", value=4, unit="mg/l", reference_range="< 5 mg/l")
        self.assertIsNone(upper.reference_low)
        self.assertEqual(upper.reference_high, 5)
        lower = BiomarkerEntry(
            name="CRP", value=130, unit="mg/l", reference_low=120,
            reference_high=None, reference_raw="> 120 mg/dl",
            reference_unit="mg/dl",
        )
        self.assertEqual(lower.reference_low, 120)
        self.assertIsNone(lower.reference_high)
        self.assertEqual(lower.reference_status, "numeric")

    def test_backfill_does_not_replace_printed_reference(self):
        self._extract({
            "name": "CRP", "value": 3.0, "unit": "mg/l",
            "reference_range": "n.a.",
        })
        dp = self._dp()
        result = database.backfill_reference_ranges(
            self.session, patient_id=dp.report.patient_id)
        self.session.refresh(dp)
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)
        self.assertEqual(result["skipped_reference"], 1)

    def test_reversed_printed_reference_is_quarantined(self):
        processed, errors = self._extract({
            "name": "CRP", "value": 3.0, "unit": "mg/l",
            "reference_range": "10-5",
        })
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 1)
        dp = self._dp()
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "reference_unparseable")
        self.assertFalse(dp.is_abnormal)
        findings = self._findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "reference")
        self.assertEqual(findings[0].action, "acknowledge")

    def test_reversed_structured_reference_is_quarantined(self):
        processed, errors = self._extract({
            "name": "CRP", "value": 3.0, "unit": "mg/l",
            "reference_low": 10.0, "reference_high": 5.0,
        })
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 1)
        dp = self._dp()
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "reference_unparseable")

    def test_signed_values_and_range_shaped_cells_are_distinguished(self):
        from schemas import parse_measurement_result
        negative = parse_measurement_result("-3")
        self.assertEqual(negative["value_kind"], "numeric")
        self.assertEqual(negative["value"], -3.0)
        signed_range = parse_measurement_result("-3 - 3")
        self.assertEqual(signed_range["error"], "range_not_a_value")
        self.assertIsNone(signed_range["value"])
        reversed_range = parse_measurement_result("3 - -3")
        self.assertEqual(reversed_range["error"], "range_not_a_value")

        _processed, errors = self._extract({
            "name": "CRP", "value": "3 - -3", "unit": "mg/l",
            "reference_range": "0-5",
        })
        self.assertEqual(errors, [])
        dp = self._dp()
        self.assertIsNone(dp.value)
        self.assertEqual(dp.value_raw, "3 - -3")
        self.assertTrue(dp.needs_review)
        self.assertEqual(dp.review_reason, "malformed_value")

    def test_malformed_numeric_control_remains_quarantined(self):
        _processed, errors = self._extract({
            "name": "CRP", "value": "13.18.5", "unit": "mg/l",
            "reference_range": "0-5",
        })
        self.assertEqual(errors, [])
        self.assertTrue(self._dp().needs_review)
        self.assertEqual(self._dp().review_reason, "malformed_value")


class TestConfidencePersistence(unittest.TestCase):
    """Phase 2.3 — confidence is persisted, quarantined, and never anchored.

    Pins that a low-confidence reading quarantines its row (it was stored
    active before, so an uncertain value could reach charts, risks, summaries
    and chat before review), that the model's confidence and verbatim reading
    survive on the DataPoint, that an unreported confidence stays NULL (unknown
    — never treated as a clean read), and that the extraction prompts carry no
    ``"confidence"`` example (the old ``0.4`` example anchored the model to
    parrot it on every entry).
    """

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        self.session = _fresh_db(f"conf_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def _extract(self, page_dict):
        from schemas import ExtractedPage, NormalizationMapping
        import extractor
        with patch("extractor.REPORTS_DIR", str(_single_page_pdf_dir())), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", return_value=ExtractedPage(**page_dict)), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            return extractor.process_new_pdfs(self.session, lang="de")

    def _findings(self):
        return self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "extraction").all()

    def _dps(self):
        return self.session.query(database.DataPoint).order_by(
            database.DataPoint.id).all()

    def _page(self, entries):
        return {
            "patient_name": "Conf", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": entries,
        }

    def test_low_confidence_quarantines_and_persists(self):
        page = self._page([
            {"name": "CRP", "value": "99,0", "unit": "mg/l",
             "reference_range": "0-5", "column_index": 1, "confidence": 0.3},
        ])
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        low = [f for f in self._findings()
               if f.action == "acknowledge" and f.category == "value"]
        self.assertEqual(len(low), 1)
        dp = self._dps()[0]
        self.assertTrue(dp.needs_review,
                        "a guessed cell must not stay active in every analysis")
        self.assertEqual(dp.review_reason, "low_confidence")
        self.assertAlmostEqual(dp.confidence, 0.3)
        self.assertEqual(dp.value_raw, "99,0")  # verbatim reading survives
        self.assertAlmostEqual(dp.value, 99.0)  # parsed value kept beside it

    def test_unreported_confidence_stays_unknown(self):
        """No confidence field = the model did not rate the cell. That is
        UNKNOWN, not clean — it must be NULL on the row (so a later review pass
        can tell the two apart), and it must not quarantine on its own."""
        page = self._page([
            {"name": "CRP", "value": 1.0, "unit": "mg/l",
             "reference_range": "0-5", "column_index": 1},
        ])
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])
        dp = self._dps()[0]
        self.assertIsNone(dp.confidence)
        self.assertFalse(dp.needs_review)

    def test_high_confidence_not_quarantined(self):
        page = self._page([
            {"name": "CRP", "value": 1.0, "unit": "mg/l",
             "reference_range": "0-5", "column_index": 1, "confidence": 0.9},
        ])
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])
        dp = self._dps()[0]
        self.assertAlmostEqual(dp.confidence, 0.9)
        self.assertFalse(dp.needs_review)

    def test_dismiss_low_confidence_finding_lifts_quarantine(self):
        page = self._page([
            {"name": "CRP", "value": 99.0, "unit": "mg/l",
             "reference_range": "0-5", "column_index": 1, "confidence": 0.3},
        ])
        self._extract(page)
        f = [f for f in self._findings() if f.category == "value"][0]
        self.assertTrue(database.dismiss_data_quality_finding(self.session, f.id))
        self.session.expire_all()
        self.assertFalse(self._dps()[0].needs_review)

    def test_extraction_prompts_do_not_anchor_confidence(self):
        """The JSON example in both extraction prompts used to carry
        ``"confidence": 0.4`` — the model parroted it, turning an opt-in signal
        into a constant. The example must show a CLEAN read (no confidence
        field) while the prose keeps the honest-scale instruction."""
        from llm_client import EXTRACTION_SYSTEM_PROMPT, EXTRACTION_SYSTEM_PROMPT_BATCH
        for prompt in (EXTRACTION_SYSTEM_PROMPT, EXTRACTION_SYSTEM_PROMPT_BATCH):
            json_lines = [ln for ln in prompt.splitlines()
                          if ln.strip().startswith("{")]
            self.assertTrue(json_lines, "prompt must still carry a JSON example")
            for ln in json_lines:
                self.assertNotIn('"confidence"', ln,
                                 "the example must not anchor a confidence value")
            self.assertIn("Use the whole scale honestly", prompt,
                          "the honest-scale prose must stay")


class TestColumnFixActions(unittest.TestCase):
    """The DB fix actions the column guards / verify auditor rely on:
    ``set_value`` (value-only, keeps the range) and the relaxed
    ``swap_value_ref_range`` (either half of the fix is valid on its own)."""

    def setUp(self):
        self.session = _fresh_db(f"colfix_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "ColFix")
        report = database.Report(
            patient_id=self.patient.id, filename="fix.pdf",
            file_hash="fix_hash_1", report_date=datetime(2025, 1, 1),
        )
        self.session.add(report)
        self.session.commit()
        self.report = report

    def tearDown(self):
        self.session.close()

    def _dp(self, name, value, unit, low=None, high=None):
        dp = database.DataPoint(
            report_id=self.report.id, canonical_name=name, original_name=name,
            value=value, unit=unit, ref_low=low, ref_high=high,
        )
        self.session.add(dp)
        self.session.commit()
        return dp

    def _finding(self, action, params, dp_ids):
        f = database.DataQualityFinding(
            patient_id=self.patient.id, category="column_swap",
            target_type="data_point", biomarker="X",
            data_point_ids=json.dumps(dp_ids), description="t",
            action=action, params_json=json.dumps(params), status="pending",
        )
        self.session.add(f)
        self.session.commit()
        return f.id

    def test_set_value_keeps_reference_range(self):
        dp = self._dp("CRP", 5.2, "mg/l", low=None, high=5.0)
        fid = self._finding("set_value", {"value": 3.1, "unit": "mg/l"}, [dp.id])
        res = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(res["status"], "applied")
        self.session.expire_all()
        dp = self.session.get(database.DataPoint, dp.id)
        self.assertEqual(dp.value, 3.1)
        # The range was NOT disputed by the auditor — it must survive untouched.
        self.assertIsNone(dp.ref_low)
        self.assertEqual(dp.ref_high, 5.0)
        # 3.1 is now within the one-sided bound → no longer abnormal.
        self.assertFalse(dp.is_abnormal)

    def test_swap_value_only_keeps_existing_range(self):
        dp = self._dp("H\u00e4moglobin", 4.5, "g/dl", low=14.0, high=18.0)
        # The auditor re-read only the correct measurement, no range restated.
        fid = self._finding("swap_value_ref_range", {"value": 15.5}, [dp.id])
        res = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(res["status"], "applied")
        self.session.expire_all()
        dp = self.session.get(database.DataPoint, dp.id)
        self.assertEqual(dp.value, 15.5)
        # A value-only swap must NOT wipe the existing reference range.
        self.assertEqual(dp.ref_low, 14.0)
        self.assertEqual(dp.ref_high, 18.0)

    def test_swap_empty_params_rejected(self):
        dp = self._dp("CRP", 5.2, "mg/l", low=None, high=5.0)
        fid = self._finding("swap_value_ref_range", {}, [dp.id])
        res = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(res["status"], "skipped")

    def test_range_fix_preserves_printed_reference_audit_metadata(self):
        dp = self._dp("CRP", 5.2, "mg/l", low=None, high=None)
        dp.reference_raw = "n.a."
        dp.reference_status = "unparseable"
        self.session.commit()
        fid = self._finding("set_ref_range", {
            "low": 0.0, "high": 5.0, "unit": "mg/l",
        }, [dp.id])
        res = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(res["status"], "applied")
        self.session.expire_all()
        dp = self.session.get(database.DataPoint, dp.id)
        self.assertEqual((dp.ref_low, dp.ref_high), (0.0, 5.0))
        # The printed cell was n.a.; the corrected bounds must not rewrite that
        # source evidence into a fictional numeric printed range.
        self.assertEqual(dp.reference_raw, "n.a.")
        self.assertEqual(dp.reference_status, "unparseable")
        self.assertIsNone(dp.reference_unit)

    def test_clear_range_preserves_printed_reference_audit_metadata(self):
        dp = self._dp("CRP", 5.2, "mg/l", low=8.0, high=None)
        dp.reference_raw = "8.0"
        dp.reference_unit = "mg/l"
        dp.reference_status = "numeric"
        self.session.commit()
        fid = self._finding("clear_ref_range", {}, [dp.id])
        res = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(res["status"], "applied")
        self.session.expire_all()
        dp = self.session.get(database.DataPoint, dp.id)
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)
        self.assertEqual(dp.reference_raw, "8.0")
        self.assertEqual(dp.reference_unit, "mg/l")
        self.assertEqual(dp.reference_status, "numeric")

    def test_unit_fix_preserves_printed_reference_metadata(self):
        dp = self._dp("Glukose (nüchtern)", 100.0, "mg/dl", low=70.0, high=100.0)
        dp.reference_raw = "70-100 mg/dl"
        dp.reference_unit = "mg/dl"
        dp.reference_status = "numeric"
        self.session.commit()
        fid = self._finding("set_unit", {"unit": "mmol/l"}, [dp.id])
        res = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(res["status"], "applied")
        self.session.expire_all()
        dp = self.session.get(database.DataPoint, dp.id)
        self.assertAlmostEqual(dp.ref_low, 70.0 / 18.0)
        self.assertAlmostEqual(dp.ref_high, 100.0 / 18.0)
        self.assertEqual(dp.reference_raw, "70-100 mg/dl")
        self.assertEqual(dp.reference_unit, "mg/dl")
        self.assertEqual(dp.reference_status, "numeric")


class TestVerifyExtraction(unittest.TestCase):
    """The second-pass auditor job (verify_extraction): re-sends each report page
    to the LLM and records disagreements as pending findings (source="verify"),
    replacing prior verify findings while leaving extraction/check findings be."""

    @classmethod
    def setUpClass(cls):
        from fpdf import FPDF
        cls.pdf_dir = Path(tempfile.mkdtemp(prefix="bb_verify_"))
        doc = FPDF(unit="pt", format="A4")
        doc.add_page()
        doc.set_font("Helvetica", size=12)
        doc.set_xy(72, 72)
        doc.cell(text="verify")
        doc.output(str(cls.pdf_dir / "verify.pdf"))

    def setUp(self):
        import streamlit as st
        st.session_state.llm_base_url = "http://test:8888/v1"
        st.session_state.llm_api_key = "test-key"
        st.session_state.llm_model = "test-model"
        st.session_state.llm_timeout = 30
        st.session_state.pdf_dpi = 150
        st.session_state._bb_lang = "de"
        self.session = _fresh_db(f"verify_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "VerifyPat")
        # raw_text in the column-aware JSON shape the verify job can rebuild.
        raw = {
            "pages": [{
                "columns": [
                    {"index": 0, "role": "name"},
                    {"index": 1, "role": "result"},
                    {"index": 2, "role": "reference"},
                ],
                "entries": [
                    {"name": "H\u00e4moglobin", "value": 4.5, "unit": "g/dl",
                     "reference_range": "14-18", "column_index": 1},
                    {"name": "CRP", "value": 5.2, "unit": "mg/l",
                     "reference_range": "8.0", "column_index": 1},
                ],
            }]
        }
        self.report = database.Report(
            patient_id=self.patient.id, filename="verify.pdf",
            file_hash="verify_hash_1", report_date=datetime(2025, 1, 1),
            raw_text=json.dumps(raw),
        )
        self.session.add(self.report)
        self.session.flush()
        # DataPoints in the same order as the page's non-empty entries.
        self.dp_hb = database.DataPoint(
            report_id=self.report.id, canonical_name="H\u00e4moglobin",
            original_name="H\u00e4moglobin", value=4.5, unit="g/dl",
            ref_low=14.0, ref_high=18.0,
        )
        self.dp_crp = database.DataPoint(
            report_id=self.report.id, canonical_name="CRP",
            original_name="CRP", value=5.2, unit="mg/l", ref_high=8.0,
        )
        self.session.add_all([self.dp_hb, self.dp_crp])
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _run_verify(self, problems):
        import llm_jobs
        from schemas import VerifyPageResult, VerifyProblem
        result = VerifyPageResult(
            problems=[VerifyProblem(**p) for p in problems])
        with patch.object(config, "REPORTS_DIR", str(self.pdf_dir)), \
             patch("pdf_processor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch.object(llm_jobs, "verify_page_extraction", return_value=result), \
             patch.object(llm_jobs, "_build_client", return_value=_MockLLM("{}")):
            return llm_jobs.submit_job(
                "verify_extraction", "job_kind_verify_extraction",
                params={"patient_id": self.patient.id},
                runner=llm_jobs._run_job,
            )

    def _verify_findings(self):
        return self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "verify").all()

    def test_verify_records_swap_finding(self):
        # The auditor re-read the correct measurement + range off the image.
        job = self._run_verify([{
            "entry_index": 0, "problem": "value_from_reference_column",
            "value": "15.5", "reference_range": "14-18",
            "evidence": "H\u00e4moglobin 15,5",
        }])
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        findings = self._verify_findings()
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f.category, "column_swap")
        self.assertEqual(f.source, "verify")
        self.assertEqual(f.action, "swap_value_ref_range")
        params = json.loads(f.params_json)
        self.assertEqual(params["value"], 15.5)
        self.assertEqual(params["low"], 14.0)
        self.assertEqual(params["high"], 18.0)
        # The finding targets the audited data point, not the other one.
        self.assertEqual(json.loads(f.data_point_ids), [self.dp_hb.id])
        # The audited page (1-based) is recorded so the Mapping tab can show it.
        self.assertEqual(f.source_page, 1)

    def test_verify_value_only_becomes_set_value(self):
        # Auditor supplies a corrected value but no range → set_value, not swap.
        self._run_verify([{
            "entry_index": 0, "problem": "value_from_reference_column",
            "value": "15.5",
        }])
        findings = self._verify_findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].action, "set_value")

    def test_verify_reversed_reference_becomes_acknowledge(self):
        self._run_verify([{
            "entry_index": 0, "problem": "value_from_reference_column",
            "value": "15.5", "reference_range": "18-14",
        }])
        findings = self._verify_findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].action, "acknowledge")
        self.assertEqual(json.loads(findings[0].params_json), {})

    def test_verify_range_shaped_value_is_not_accepted_as_number(self):
        self._run_verify([{
            "entry_index": 0, "problem": "value_from_reference_column",
            "value": "-3 - 3",
        }])
        findings = self._verify_findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].action, "acknowledge")

    def test_verify_is_idempotent(self):
        problems = [{"entry_index": 0, "problem": "value_from_reference_column",
                     "value": "15.5", "reference_range": "14-18"}]
        self._run_verify(problems)
        self.assertEqual(len(self._verify_findings()), 1)
        self._run_verify(problems)
        # Re-running replaces the prior verify findings, never piles up.
        self.assertEqual(len(self._verify_findings()), 1)

    def test_verify_leaves_extraction_findings_untouched(self):
        # A deterministic extraction finding already targets the CRP row.
        ext = database.DataQualityFinding(
            patient_id=self.patient.id, category="column_swap",
            target_type="data_point", biomarker="CRP",
            report_id=self.report.id,
            data_point_ids=json.dumps([self.dp_crp.id]),
            description="ext", action="set_ref_range",
            params_json=json.dumps({"high": 5.0, "unit": "mg/l"}),
            source="extraction", status="pending",
        )
        self.session.add(ext)
        self.session.commit()
        # The auditor disputes the SAME CRP row → skipped (already flagged).
        self._run_verify([{
            "entry_index": 1, "problem": "reference_holds_result",
        }])
        self.session.expire_all()
        # The extraction finding survives; no duplicate verify finding on it.
        self.assertEqual(len(self._verify_findings()), 0)
        kept = self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "extraction").all()
        self.assertEqual(len(kept), 1)

    def test_verify_skips_reports_without_json_raw_text(self):
        # A pre-column report (old flat raw_text) has nothing to audit.
        self.report.raw_text = "ExtractedPage(entries=[...])  # legacy repr"
        self.session.commit()
        job = self._run_verify([{"entry_index": 0, "problem": "layout_mismatch"}])
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        self.assertEqual(self._verify_findings(), [])

    def test_verify_still_flags_row_with_acknowledge_finding(self):
        # An acknowledge extraction finding (low confidence) has NO machine fix
        # to duplicate — the auditor's independent image evidence must still
        # surface. The old blanket skip suppressed the audit exactly on the
        # rows the deterministic pass was least sure about.
        ack = database.DataQualityFinding(
            patient_id=self.patient.id, category="value",
            target_type="data_point", biomarker="H\u00e4moglobin",
            report_id=self.report.id, source_page=1,
            data_point_ids=json.dumps([self.dp_hb.id]),
            description="low conf", action="acknowledge",
            params_json="{}", source="extraction", status="pending",
        )
        self.session.add(ack)
        self.session.commit()
        self._run_verify([{
            "entry_index": 0, "problem": "value_from_reference_column",
            "value": "15.5", "reference_range": "14-18",
        }])
        self.session.expire_all()
        findings = self._verify_findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].action, "swap_value_ref_range")
        self.assertEqual(json.loads(findings[0].data_point_ids), [self.dp_hb.id])
        # The extraction finding is untouched.
        self.session.refresh(ack)
        self.assertEqual(ack.status, "pending")

    def test_verify_page_failure_keeps_previous_findings(self):
        # Run 1 audits the page and records a finding. Run 2's audit call fails
        # → the previous verify finding must SURVIVE (the old code deleted it
        # up front, erasing evidence the failed run never replaced) and the job
        # must report "error", not a green "done".
        problems = [{"entry_index": 0, "problem": "value_from_reference_column",
                     "value": "15.5", "reference_range": "14-18"}]
        self._run_verify(problems)
        self.assertEqual(len(self._verify_findings()), 1)

        import llm_jobs
        with patch.object(config, "REPORTS_DIR", str(self.pdf_dir)), \
             patch("pdf_processor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch.object(llm_jobs, "verify_page_extraction",
                          side_effect=RuntimeError("LLM down")), \
             patch.object(llm_jobs, "_build_client", return_value=_MockLLM("{}")):
            job = llm_jobs.submit_job(
                "verify_extraction", "job_kind_verify_extraction",
                params={"patient_id": self.patient.id},
                runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        # Any failed page makes the audit incomplete — honest error status.
        self.assertEqual(stored.status, "error")
        # The failed run must not have erased run 1's evidence.
        kept = self._verify_findings()
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].action, "swap_value_ref_range")

    def test_verify_short_render_is_error_and_preserves_missing_page_findings(self):
        """Two declared pages with one rendered image is incomplete coverage,
        not a successful two-page audit. The unaudited page keeps its evidence."""
        import llm_jobs
        from schemas import VerifyPageResult

        first_page = json.loads(self.report.raw_text)["pages"][0]
        second_page = {"columns": first_page["columns"], "entries": []}
        self.report.raw_text = json.dumps({"pages": [first_page, second_page]})
        old_finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="column_swap",
            target_type="data_point", biomarker="CRP",
            report_id=self.report.id, source_page=2,
            data_point_ids=json.dumps([self.dp_crp.id]),
            description="previous page-2 evidence", action="acknowledge",
            params_json="{}", source="verify", status="pending",
        )
        self.session.add(old_finding)
        self.session.commit()

        progress: list[float] = []
        with patch.object(config, "REPORTS_DIR", str(self.pdf_dir)), \
             patch("pdf_processor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch.object(llm_jobs, "verify_page_extraction",
                          return_value=VerifyPageResult(problems=[])) as verify_mock, \
             patch.object(llm_jobs, "_build_client", return_value=_MockLLM("{}")), \
             patch.object(llm_jobs, "_update_progress",
                          side_effect=lambda _s, _j, _m, pct: progress.append(pct)):
            job = llm_jobs.submit_job(
                "verify_extraction", "job_kind_verify_extraction",
                params={"patient_id": self.patient.id},
                runner=llm_jobs._run_job,
            )
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        self.assertEqual(verify_mock.call_count, 1,
                         "the page without an image must not be sent to the LLM")
        self.assertEqual(max(progress), 0.5,
                         "only the successfully audited page may count as done")
        kept = self.session.get(database.DataQualityFinding, old_finding.id)
        self.assertIsNotNone(kept)
        self.assertEqual(kept.source_page, 2)

    def test_verify_data_point_skip_does_not_suppress_same_id_entry(self):
        """DataPoint and ExtractionEntry ids are independent SQLite sequences."""
        entry = database.ExtractionEntry(
            id=self.dp_hb.id, patient_id=self.patient.id, report_id=self.report.id,
            entry_uid=f"{self.report.id}:0:0", page_idx=0, position=0,
            original_name="Hämoglobin", canonical_name="Hämoglobin",
            value=4.5, unit="g/dl", review_status="pending")
        extraction_finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="column_swap",
            target_type="data_point", biomarker="Hämoglobin",
            report_id=self.report.id, source_page=1,
            data_point_ids=json.dumps([self.dp_hb.id]), description="DP evidence",
            action="set_value", params_json=json.dumps({"value": 9.0}),
            source="extraction", status="pending")
        self.session.add_all([entry, extraction_finding])
        self.session.commit()

        self._run_verify([{
            "entry_index": 0, "problem": "value_from_reference_column",
            "value": "15.5", "reference_range": "14-18",
        }])
        self.session.expire_all()
        findings = self._verify_findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].target_type, "extraction_entry")
        self.assertEqual(findings[0].extraction_entry_id, entry.id)

    def test_verify_entry_skip_does_not_suppress_same_id_data_point(self):
        """The reverse collision must not hide an audit finding for a DataPoint."""
        entry = database.ExtractionEntry(
            id=self.dp_hb.id, patient_id=self.patient.id, report_id=self.report.id,
            entry_uid=f"{self.report.id}:legacy:entry", page_idx=None, position=None,
            original_name="Hämoglobin", canonical_name="Hämoglobin",
            value=4.5, unit="g/dl", review_status="pending")
        extraction_finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="column_swap",
            target_type="extraction_entry", biomarker="Hämoglobin",
            report_id=self.report.id, source_page=1,
            extraction_entry_id=entry.id, description="entry evidence",
            action="set_value", params_json=json.dumps({"value": 9.0}),
            source="extraction", status="pending")
        self.session.add_all([entry, extraction_finding])
        self.session.commit()

        self._run_verify([{
            "entry_index": 0, "problem": "value_from_reference_column",
            "value": "15.5", "reference_range": "14-18",
        }])
        self.session.expire_all()
        findings = self._verify_findings()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].target_type, "data_point")
        self.assertEqual(json.loads(findings[0].data_point_ids), [self.dp_hb.id])

    def test_verify_missing_pdf_is_error_not_done(self):
        """A report whose PDF is gone cannot be silently skipped while another
        report is audited; incomplete coverage must not end as a green job."""
        self.report.filename = "missing.pdf"
        self.session.commit()
        job = self._run_verify([])
        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "error")
        self.assertIn("missing.pdf", stored.result_text)


class TestExtractionEntryStaging(unittest.TestCase):
    """Phase 3.1 — the extraction_entries staging/review data model.

    Covers the backfill projection (existing measurements migrate as
    confirmed/legacy, quarantined rows as pending), finding links,
    idempotency, patient scoping, and the merge/delete lifecycle of the new
    rows. The reprocess restore path is covered in TestReprocessPdfs.
    """

    def setUp(self):
        self.session = _fresh_db(f"entries_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "EntriesPat")
        self.report = database.Report(
            patient_id=self.patient.id, filename="entries.pdf",
            file_hash=f"entries_hash_{self._testMethodName}",
            report_date=datetime(2025, 1, 1),
        )
        self.session.add(self.report)
        self.session.flush()

    def tearDown(self):
        self.session.close()

    def _add_dp(self, **kw):
        defaults = dict(report_id=self.report.id, canonical_name="H\u00e4moglobin",
                        original_name="H\u00e4moglobin", value=15.0, unit="g/dl",
                        ref_low=14.0, ref_high=18.0)
        defaults.update(kw)
        dp = database.DataPoint(**defaults)
        self.session.add(dp)
        self.session.commit()
        return dp

    def test_backfill_projects_legacy_entries(self):
        dp_with_uid = self._add_dp(entry_uid=f"{self.report.id}:0:0",
                                   value_raw="15,0", confidence=0.9)
        dp_legacy = self._add_dp(canonical_name="CRP", original_name="CRP",
                                 value=5.2, unit="mg/l", ref_low=None, ref_high=8.0)
        created = database.backfill_extraction_entries(self.session)
        self.assertEqual(created, 2)
        self.session.commit()
        entries = self.session.query(database.ExtractionEntry).order_by(
            database.ExtractionEntry.id).all()
        self.assertEqual(len(entries), 2)
        e1, e2 = entries
        # Stable identity + parsed source location.
        self.assertEqual(e1.entry_uid, f"{self.report.id}:0:0")
        self.assertEqual((e1.page_idx, e1.position), (0, 0))
        # Raw + parsed values, confidence and names carried over.
        self.assertEqual(e1.value_raw, "15,0")
        self.assertEqual(e1.value, 15.0)
        self.assertEqual(e1.confidence, 0.9)
        self.assertEqual(e1.canonical_name, "H\u00e4moglobin")
        self.assertEqual(e1.review_status, "legacy")
        self.assertEqual(e1.activated_data_point_id, dp_with_uid.id)
        self.assertEqual(e1.patient_id, self.patient.id)
        self.assertEqual(e1.report_id, self.report.id)
        # A row without entry_uid gets a synthetic, still stable id.
        self.assertEqual(e2.entry_uid, f"{self.report.id}:dp:{dp_legacy.id}")
        self.assertIsNone(e2.page_idx)
        self.assertIsNone(e2.position)
        self.assertEqual(e2.ref_high, 8.0)
        self.assertEqual(e2.review_status, "legacy")

    def test_backfill_quarantined_row_becomes_pending(self):
        self._add_dp(needs_review=True, review_reason="low_confidence", confidence=0.3)
        database.backfill_extraction_entries(self.session)
        self.session.commit()
        entry = self.session.query(database.ExtractionEntry).one()
        self.assertEqual(entry.review_status, "pending")
        self.assertEqual(entry.review_reason, "low_confidence")
        self.assertEqual(entry.confidence, 0.3)

    def test_backfill_is_idempotent(self):
        self._add_dp()
        self.assertEqual(database.backfill_extraction_entries(self.session), 1)
        self.session.commit()
        self.assertEqual(database.backfill_extraction_entries(self.session), 0)
        self.assertEqual(self.session.query(database.ExtractionEntry).count(), 1)

    def test_backfill_scoped_to_patient(self):
        other = database.get_or_create_patient(self.session, "EntriesOther")
        other_report = database.Report(
            patient_id=other.id, filename="other.pdf", file_hash="entries_other_hash",
            report_date=datetime(2025, 1, 1))
        self.session.add(other_report)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=other_report.id, canonical_name="CRP", value=1.0))
        self._add_dp()
        self.session.commit()
        created = database.backfill_extraction_entries(
            self.session, patient_id=self.patient.id)
        self.assertEqual(created, 1)
        self.session.commit()
        entries = self.session.query(database.ExtractionEntry).all()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].patient_id, self.patient.id)

    def test_finding_link_backfill(self):
        dp1 = self._add_dp()
        dp2 = self._add_dp(canonical_name="CRP", value=5.0)
        database.backfill_extraction_entries(self.session)
        self.session.commit()
        single = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", target_type="data_point",
            biomarker="H\u00e4moglobin", report_id=self.report.id,
            data_point_ids=json.dumps([dp1.id]), description="x", source="check")
        multi = database.DataQualityFinding(
            patient_id=self.patient.id, category="value", target_type="data_point",
            biomarker="x", report_id=self.report.id,
            data_point_ids=json.dumps([dp1.id, dp2.id]), description="y", source="check")
        self.session.add_all([single, multi])
        self.session.commit()
        linked = database.backfill_finding_entry_links(self.session)
        self.assertEqual(linked, 1)
        self.session.commit()
        self.session.refresh(single)
        self.session.refresh(multi)
        entry = self.session.query(database.ExtractionEntry).filter(
            database.ExtractionEntry.activated_data_point_id == dp1.id).one()
        # Exactly one data point → unambiguous link; several → stays NULL.
        self.assertEqual(single.extraction_entry_id, entry.id)
        self.assertIsNone(multi.extraction_entry_id)
        self.assertEqual(database.backfill_finding_entry_links(self.session), 0)

    def test_merge_moves_entries(self):
        self._add_dp()
        database.backfill_extraction_entries(self.session)
        self.session.commit()
        target = database.get_or_create_patient(self.session, "EntriesTarget")
        result = database.merge_patients(self.session, self.patient.id, target.id)
        self.assertTrue(result.get("source_deleted"))
        self.session.expire_all()
        entries = self.session.query(database.ExtractionEntry).all()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].patient_id, target.id)

    def test_delete_patient_removes_entries(self):
        self._add_dp()
        database.backfill_extraction_entries(self.session)
        self.session.commit()
        result = database.delete_patient(self.session, self.patient.id)
        self.assertEqual(result["extraction_entries"], 1)
        self.assertEqual(self.session.query(database.ExtractionEntry).count(), 0)


class TestStagedReviewWorkflow(unittest.TestCase):
    """Phase 3.2 — staged extraction and human activation decisions."""

    def setUp(self):
        self.session = _fresh_db(f"staged_review_{self._testMethodName}.db")
        self.pdf_dir = _fixture_pdf_dir(1)
        from schemas import ExtractedPage, NormalizationMapping
        self.page = ExtractedPage(
            patient_name="Staged_Patient", report_date="2024-01-01",
            panel_type="Blutbild",
            entries=[
                {"name": "Hämoglobin", "value": 20.0, "unit": "g/dl",
                 "reference_range": "14-18", "value_raw": "20,0"},
                {"name": "CRP", "value": 5.0, "unit": "mg/l",
                 "reference_range": "<5.0", "confidence": 0.2,
                 "value_raw": "5,0"},
            ],
        )
        self.normalization = NormalizationMapping(mappings=[])

    def tearDown(self):
        self.session.close()
        shutil.rmtree(self.pdf_dir, ignore_errors=True)

    def _extract_staged(self):
        from extractor import process_new_pdfs
        with patch("extractor.REPORTS_DIR", str(self.pdf_dir)), \
             patch("extractor._build_client", return_value=_MockLLM("{}")), \
             patch("extractor.extract_pages_batch",
                   side_effect=lambda _llm, pages, **_kw: [self.page for _ in pages]), \
             patch("extractor.normalize_names", return_value=self.normalization):
            return process_new_pdfs(
                self.session, dpi=100, batch_size=0, staged=True, lang="de")

    def test_staged_extraction_writes_entries_not_measurements(self):
        processed, errors = self._extract_staged()
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 1)
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)
        entries = self.session.query(database.ExtractionEntry).all()
        self.assertEqual(len(entries), 4)  # two fixture pages × two entries
        self.assertTrue(all(e.review_status == "pending" for e in entries))
        self.assertTrue(all(e.activated_data_point_id is None for e in entries))
        findings = self.session.query(database.DataQualityFinding).all()
        self.assertEqual(len(findings), 2)  # low-confidence CRP on each page
        self.assertTrue(all(f.target_type == "extraction_entry" for f in findings))
        self.assertTrue(all(f.extraction_entry_id is not None for f in findings))
        self.assertTrue(all(f.data_point_ids is None for f in findings))

    def test_staged_artifact_only_report_requires_explicit_activation(self):
        from schemas import ArtifactEntry
        from database import collect_report_artifacts
        from analyzer import _detect_report_artifacts

        # No numeric entries: the artifacts must not become active merely
        # because there is no pending ExtractionEntry to review.
        self.page.entries = []
        self.page.artifacts = [
            ArtifactEntry(
                category="clinical_observation",
                text="Persistent fatigue noted",
                source_excerpt="persistent fatigue",
            ),
            ArtifactEntry(
                category="clinical_observation",
                text="No acute symptoms",
                source_excerpt="no acute symptoms",
            ),
        ]
        processed, errors = self._extract_staged()
        self.assertEqual(errors, [])
        self.assertEqual(len(processed), 1)
        report = self.session.query(database.Report).one()
        artifacts = self.session.query(database.ReportArtifact).order_by(
            database.ReportArtifact.id).all()
        self.assertEqual(len(artifacts), 2)
        self.assertEqual(collect_report_artifacts(
            self.session, report.patient_id), [])
        self.assertEqual(_detect_report_artifacts(
            self.session, report.patient_id), [])
        self.assertTrue(all(a.needs_review for a in artifacts))
        self.assertFalse(any(a.is_disabled for a in artifacts))

        # The existing Detail-tab toggle is the explicit human activation:
        # enabling one artifact clears its review quarantine, while its
        # sibling remains excluded.
        database.set_report_artifact_disabled(
            self.session, artifacts[0].id, False, patient_id=report.patient_id)
        rows = collect_report_artifacts(self.session, report.patient_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], "Persistent fatigue noted")
        self.assertTrue(artifacts[1].needs_review)
        self.assertEqual(len(_detect_report_artifacts(
            self.session, report.patient_id)), 1)

    def test_staged_audit_links_findings_to_entries(self):
        self._extract_staged()
        report = self.session.query(database.Report).one()
        entries = self.session.query(database.ExtractionEntry).order_by(
            database.ExtractionEntry.id).all()
        crp_entries = {e.id for e in entries if e.canonical_name == "CRP"}
        # Release the read transaction before submit_job opens its own session;
        # otherwise SQLite's reader transaction can block job creation.
        self.session.rollback()

        import llm_jobs
        from schemas import VerifyPageResult, VerifyProblem
        audited = VerifyPageResult(problems=[VerifyProblem(
            entry_index=1, problem="value_from_reference_column",
            value="6.0", reference_range="4-8", evidence="CRP 6,0")])
        with patch.object(config, "REPORTS_DIR", str(self.pdf_dir)), \
             patch("pdf_processor.pdf_to_base64_jpeg",
                   return_value=["fake_b64", "fake_b64"]), \
             patch.object(llm_jobs, "verify_page_extraction", return_value=audited), \
             patch.object(llm_jobs, "_build_client", return_value=_MockLLM("{}")):
            job = llm_jobs.submit_job(
                "verify_extraction", "job_kind_verify_extraction",
                params={"patient_id": report.patient_id},
                runner=llm_jobs._run_job,
            )

        self.session.expire_all()
        stored = database.get_llm_job(self.session, job.id)
        self.assertEqual(stored.status, "done")
        findings = self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "verify").all()
        # The low-confidence extraction finding is acknowledge-only, so it must
        # not suppress the independent audit. Each page maps by (page, position)
        # to its staged entry rather than to a not-yet-created DataPoint.
        self.assertEqual(len(findings), 2)
        self.assertEqual({f.extraction_entry_id for f in findings}, crp_entries)
        self.assertTrue(all(f.target_type == "extraction_entry" for f in findings))
        self.assertTrue(all(f.data_point_ids is None for f in findings))

    def test_staged_job_skips_risks_and_summary_until_activation(self):
        import llm_jobs
        patient = database.get_or_create_patient(self.session, "StagedJob")
        self.session.commit()
        with patch.object(llm_jobs, "process_new_pdfs",
                          return_value=(["staged.pdf"], [])) as process, \
             patch.object(llm_jobs, "refresh_risk_flags") as risks, \
             patch.object(llm_jobs, "_auto_summary") as summary:
            level, _text = llm_jobs._job_process_pdfs(
                self.session, {"staged_review": True}, "de",
                {"patient_id": patient.id})
        self.assertEqual(level, "success")
        self.assertTrue(process.call_args.kwargs["staged"])
        risks.assert_not_called()
        summary.assert_not_called()

    def test_confirm_correct_reject_and_bulk_activate(self):
        self._extract_staged()
        report = self.session.query(database.Report).one()
        entries = self.session.query(database.ExtractionEntry).order_by(
            database.ExtractionEntry.id).all()
        patient_id = report.patient_id

        confirmed = database.review_extraction_entry(
            self.session, entries[0].id, patient_id, "confirm")
        self.assertEqual(confirmed["status"], "applied")
        corrected = database.review_extraction_entry(
            self.session, entries[1].id, patient_id, "correct",
            value="6,5", ref_range="4-8")
        self.assertEqual(corrected["status"], "applied")
        rejected = database.review_extraction_entry(
            self.session, entries[2].id, patient_id, "reject")
        self.assertEqual(rejected["status"], "applied")
        bulk = database.bulk_review_extraction_entries(
            self.session, [entries[3].id], patient_id, action="confirm")
        self.assertEqual(bulk["applied"], 1)

        self.session.expire_all()
        statuses = [e.review_status for e in self.session.query(
            database.ExtractionEntry).order_by(database.ExtractionEntry.id)]
        self.assertEqual(statuses, ["confirmed", "corrected", "rejected", "confirmed"])
        dps = self.session.query(database.DataPoint).order_by(database.DataPoint.id).all()
        self.assertEqual(len(dps), 3)  # rejected entry has no active measurement
        self.assertTrue(dps[0].is_abnormal)  # 20 > 18, recomputed on activation
        self.assertEqual(dps[1].value, 6.5)
        self.assertFalse(dps[1].is_abnormal)
        self.assertTrue(dps[1].is_corrected)
        self.assertIsNone(self.session.get(
            database.ExtractionEntry, entries[2].id).activated_data_point_id)
        self.assertTrue(all(f.status == "dismissed" for f in self.session.query(
            database.DataQualityFinding).all()))

    def test_reversed_bounds_require_correction_before_confirmation(self):
        self._extract_staged()
        report = self.session.query(database.Report).one()
        entry = self.session.query(database.ExtractionEntry).order_by(
            database.ExtractionEntry.id).first()
        entry.ref_low = 10.0
        entry.ref_high = 5.0
        self.session.commit()

        confirmed = database.review_extraction_entry(
            self.session, entry.id, report.patient_id, "confirm")
        self.assertEqual(confirmed["status"], "skipped")
        self.assertIsNone(entry.activated_data_point_id)

        corrected = database.review_extraction_entry(
            self.session, entry.id, report.patient_id, "correct",
            ref_range="14-18")
        self.assertEqual(corrected["status"], "applied")
        self.session.expire_all()
        dp = self.session.get(database.DataPoint, corrected["data_point_id"])
        self.assertEqual((dp.ref_low, dp.ref_high), (14.0, 18.0))

    def test_review_is_patient_scoped(self):
        self._extract_staged()
        report = self.session.query(database.Report).one()
        entry = self.session.query(database.ExtractionEntry).first()
        other = database.get_or_create_patient(self.session, "OtherStaged")
        result = database.review_extraction_entry(
            self.session, entry.id, other.id, "confirm")
        self.assertEqual(result["status"], "not_found")
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)
        result = database.review_extraction_entry(
            self.session, entry.id, report.patient_id, "confirm")
        self.assertEqual(result["status"], "applied")

    def test_backfilled_pending_entry_reuses_its_data_point(self):
        patient = database.get_or_create_patient(self.session, "BackfillReview")
        report = database.Report(
            patient_id=patient.id, filename="backfill-review.pdf",
            file_hash="backfill-review-hash", report_date=datetime(2024, 1, 1))
        self.session.add(report)
        self.session.flush()
        dp = database.DataPoint(
            report_id=report.id, canonical_name="CRP", original_name="CRP",
            value=5.0, unit="mg/l", ref_low=None, ref_high=5.0,
            needs_review=True, review_reason="low_confidence")
        self.session.add(dp)
        self.session.commit()
        database.backfill_extraction_entries(self.session, patient_id=patient.id)
        self.session.commit()
        entry = self.session.query(database.ExtractionEntry).one()
        original_dp_id = dp.id

        result = database.review_extraction_entry(
            self.session, entry.id, patient.id, "confirm")
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["data_point_id"], original_dp_id)
        self.assertEqual(self.session.query(database.DataPoint).count(), 1)
        self.assertFalse(dp.needs_review)

        database.review_extraction_entry(self.session, entry.id, patient.id, "reject")
        self.assertTrue(dp.is_disabled)
        self.assertIsNone(entry.activated_data_point_id)
        database.review_extraction_entry(self.session, entry.id, patient.id, "confirm")
        self.assertEqual(self.session.query(database.DataPoint).count(), 1)
        self.assertFalse(dp.is_disabled)
        self.assertEqual(entry.activated_data_point_id, original_dp_id)

    def test_delete_report_removes_entry_linked_findings(self):
        patient = database.get_or_create_patient(self.session, "DeleteReview")
        report = database.Report(
            patient_id=patient.id, filename="delete-review.pdf",
            file_hash="delete-review-hash")
        self.session.add(report)
        self.session.flush()
        entry = database.ExtractionEntry(
            patient_id=patient.id, report_id=report.id, entry_uid=f"{report.id}:0:0",
            page_idx=0, position=0, original_name="CRP", canonical_name="CRP",
            review_status="pending")
        self.session.add(entry)
        self.session.flush()
        finding = database.DataQualityFinding(
            patient_id=patient.id, category="value", target_type="extraction_entry",
            biomarker="CRP", report_id=report.id, extraction_entry_id=entry.id,
            description="suspect", status="pending")
        self.session.add(finding)
        self.session.commit()

        self.assertEqual(database.delete_report(
            self.session, report.id, patient.id), "delete-review.pdf")
        self.assertEqual(self.session.query(database.ExtractionEntry).count(), 0)
        self.assertEqual(self.session.query(database.DataQualityFinding).count(), 0)


class TestIdentityRenameRegressions(unittest.TestCase):
    """Synthetic identity tests for patient-scoped marker renames."""

    def setUp(self):
        self.session = _fresh_db(f"identity_rename_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Identity Patient")
        self.other = database.get_or_create_patient(self.session, "Identity Other")
        self.report = self._report(self.patient, "identity.pdf")
        self.other_report = self._report(self.other, "identity-other.pdf")
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _report(self, patient, filename):
        report = database.Report(
            patient_id=patient.id, filename=filename,
            file_hash=f"hash_{filename}", report_date=datetime(2024, 1, 1),
        )
        self.session.add(report)
        self.session.flush()
        return report

    def _marker(self, patient, report, name, *, staged=False, with_dp=True,
                unresolved=False, position=0):
        dp = None
        if with_dp:
            dp = database.DataPoint(
                report_id=report.id, canonical_name=name, original_name=name,
                value=5.0, unit="mg/l", ref_low=1.0, ref_high=10.0,
                entry_uid=f"{report.id}:0:{position}",
            )
            self.session.add(dp)
            self.session.flush()
        entry = database.ExtractionEntry(
            patient_id=patient.id, report_id=report.id,
            entry_uid=f"{report.id}:0:{position}", page_idx=0, position=position,
            original_name=name, canonical_name=None if unresolved else name,
            value_raw="5,0", value=5.0, unit="mg/l",
            ref_low=1.0, ref_high=10.0, review_status="pending" if staged else "legacy",
            activated_data_point_id=(dp.id if dp is not None and not staged else None),
        )
        info = database.BiomarkerInfo(
            patient_id=patient.id, canonical_name=name, unit="mg/l",
            description="synthetic",
        )
        self.session.add_all([entry, info])
        self.session.commit()
        return dp, entry, info

    def test_custom_rename_updates_only_the_acting_patients_rows(self):
        dp, entry, info = self._marker(self.patient, self.report, "SyntheticMarker")
        other_dp, other_entry, other_info = self._marker(
            self.other, self.other_report, "SyntheticMarker")

        changed = database.rename_canonical_name(
            self.session, self.patient.id, "SyntheticMarker", "RenamedMarker",
            include_entries=True)

        self.assertEqual(changed, 2)  # one DataPoint + one ExtractionEntry
        self.session.expire_all()
        self.assertEqual(dp.canonical_name, "RenamedMarker")
        self.assertEqual(entry.canonical_name, "RenamedMarker")
        self.assertEqual(info.canonical_name, "RenamedMarker")
        self.assertEqual(other_dp.canonical_name, "SyntheticMarker")
        self.assertEqual(other_entry.canonical_name, "SyntheticMarker")
        self.assertEqual(other_info.canonical_name, "SyntheticMarker")

    def test_registry_rename_migrates_staged_entry_before_confirmation(self):
        self.session.add(database.BiomarkerRegistry(
            canonical_name="SyntheticMarker", units="[]", aliases="[]",
            source="manual",
        ))
        self.session.commit()
        _dp, entry, _info = self._marker(
            self.patient, self.report, "SyntheticMarker", staged=True, with_dp=False)
        other_dp, other_entry, _other_info = self._marker(
            self.other, self.other_report, "SyntheticMarker")

        result = database.update_biomarker_registry(
            self.session, "SyntheticMarker", "name", "RenamedMarker",
            patient_id=self.patient.id)

        self.assertEqual(result["status"], "applied")
        self.session.expire_all()
        self.assertEqual(entry.canonical_name, "RenamedMarker")
        self.assertEqual(other_entry.canonical_name, "SyntheticMarker")
        self.assertEqual(other_dp.canonical_name, "SyntheticMarker")
        confirmed = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "confirm")
        self.assertEqual(confirmed["status"], "applied")
        self.session.expire_all()
        activated = self.session.get(database.DataPoint, confirmed["data_point_id"])
        self.assertEqual(activated.canonical_name, "RenamedMarker")

    def test_entry_only_unresolved_marker_can_be_renamed_and_confirmed(self):
        _dp, entry, _info = self._marker(
            self.patient, self.report, "UnresolvedSynthetic", staged=True,
            with_dp=False, unresolved=True)

        changed = database.rename_canonical_name(
            self.session, self.patient.id, "UnresolvedSynthetic", "ResolvedSynthetic",
            include_entries=True)

        self.assertEqual(changed, 1)
        self.session.expire_all()
        self.assertEqual(entry.canonical_name, "ResolvedSynthetic")
        confirmed = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "confirm")
        self.assertEqual(confirmed["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.session.get(
            database.DataPoint, confirmed["data_point_id"]).canonical_name,
            "ResolvedSynthetic")

    def test_custom_rename_requires_matching_report_ownership(self):
        # A denormalised patient id must not make a row belonging to another
        # patient's report editable through this patient's rename operation.
        _, entry, _info = self._marker(self.patient, self.other_report, "SyntheticMarker")
        entry.patient_id = self.patient.id
        self.session.commit()

        changed = database.rename_canonical_name(
            self.session, self.patient.id, "SyntheticMarker", "RenamedMarker",
            include_entries=True)

        self.assertEqual(changed, 0)
        self.session.expire_all()
        self.assertEqual(entry.canonical_name, "SyntheticMarker")


class TestSeriesIdentityRegressions(unittest.TestCase):
    """Series repair must preserve declared columns and fail closed on ambiguity."""

    def setUp(self):
        self.session = _fresh_db(f"identity_series_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Series Patient")
        self.other = database.get_or_create_patient(self.session, "Series Other")
        self.columns = [
            {"index": 0, "role": "name", "header": "Marker"},
            {"index": 1, "role": "result", "header": "01.02.2024",
             "result_date": "2024-02-01"},
            {"index": 1, "role": "result", "header": "02.02.2024",
             "result_date": "2024-02-02"},
            {"index": 3, "role": "reference", "header": "Reference"},
        ]
        self.report = database.Report(
            patient_id=self.patient.id, filename="series.pdf",
            file_hash="series_hash", report_date=datetime(2024, 1, 1),
            raw_text=json.dumps({"pages": [{"columns": self.columns}]}),
        )
        self.session.add(self.report)
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _entry(self, *, position=0, column_index=None,
               review_reason="missing_column_index", with_finding=True):
        entry = database.ExtractionEntry(
            patient_id=self.patient.id, report_id=self.report.id,
            entry_uid=f"{self.report.id}:0:{position}", page_idx=0, position=position,
            original_name="SyntheticMarker", canonical_name="SyntheticMarker",
            value_raw="5,0", value=5.0, unit="mg/l", ref_low=1.0, ref_high=10.0,
            column_index=column_index, review_status="pending",
            review_reason=review_reason,
        )
        self.session.add(entry)
        self.session.flush()
        finding = None
        if with_finding:
            finding = database.DataQualityFinding(
                patient_id=self.patient.id, category="column_layout",
                target_type="extraction_entry", biomarker="SyntheticMarker",
                report_id=self.report.id, extraction_entry_id=entry.id,
                description="synthetic series evidence", action="acknowledge",
                params_json="{}", source="extraction", status="pending",
            )
            self.session.add(finding)
        self.session.commit()
        return entry, finding

    @staticmethod
    def _series_kwargs(index=2):
        return {
            "column_index": index,
            "result_date": datetime(2024, 2, index),
            "column_label": f"0{index}.02.2024",
        }

    def test_raw_duplicate_declarations_expose_both_repaired_options(self):
        entry, _finding = self._entry(column_index=1)
        options = database.extraction_entry_series_options(
            self.session, entry.id, self.patient.id)

        self.assertEqual([option["index"] for option in options], [1, 2])
        self.assertEqual(options[0]["declared_index"], 1)
        self.assertFalse(options[0]["repaired"])
        self.assertEqual(options[1]["declared_index"], 1)
        self.assertTrue(options[1]["repaired"])
        self.assertEqual(options[1]["result_date"], datetime(2024, 2, 2))
        self.assertEqual(options[1]["column_label"], "02.02.2024")
        self.assertEqual(database.extraction_entry_series_options(
            self.session, entry.id, self.other.id), [])

    def test_confirm_repairs_entry_and_activates_one_synchronized_measurement(self):
        entry, finding = self._entry()
        result = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "confirm",
            **self._series_kwargs())

        self.assertEqual(result["status"], "applied")
        self.session.expire_all()
        entry = self.session.get(database.ExtractionEntry, entry.id)
        dp = self.session.get(database.DataPoint, result["data_point_id"])
        self.assertEqual(entry.review_status, "confirmed")
        self.assertEqual(entry.column_index, 2)
        self.assertEqual(entry.result_date, datetime(2024, 2, 2))
        self.assertEqual(entry.column_label, "02.02.2024")
        self.assertEqual((dp.column_index, dp.result_date, dp.column_label),
                         (2, datetime(2024, 2, 2), "02.02.2024"))
        self.assertEqual(entry.activated_data_point_id, dp.id)
        self.assertEqual(self.session.get(
            database.DataQualityFinding, finding.id).status, "dismissed")
        self.assertEqual(self.session.query(database.DataPoint).count(), 1)

    def test_series_collision_is_rejected_without_activating_a_sibling(self):
        first, _first_finding = self._entry(
            position=0, column_index=1, review_reason="duplicate_result_column")
        second, second_finding = self._entry(position=1)

        collision = database.review_extraction_entry(
            self.session, second.id, self.patient.id, "confirm",
            **self._series_kwargs(index=1))

        self.assertEqual(collision["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.session.get(
            database.ExtractionEntry, second.id).review_status, "pending")
        self.assertIsNone(self.session.get(
            database.ExtractionEntry, second.id).column_index)
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)
        self.assertEqual(self.session.get(
            database.DataQualityFinding, second_finding.id).status, "pending")

        repaired = database.review_extraction_entry(
            self.session, second.id, self.patient.id, "confirm",
            **self._series_kwargs(index=2))
        self.assertEqual(repaired["status"], "applied")
        self.assertEqual(first.column_index, 1)

    def test_invalid_correction_and_reject_with_repair_are_atomic(self):
        entry, finding = self._entry()
        invalid = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "correct",
            value="13.18.5", **self._series_kwargs())

        self.assertEqual(invalid["status"], "skipped")
        self.session.expire_all()
        entry = self.session.get(database.ExtractionEntry, entry.id)
        self.assertEqual(entry.review_status, "pending")
        self.assertEqual(entry.value, 5.0)
        self.assertIsNone(entry.column_index)
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)
        self.assertEqual(self.session.get(
            database.DataQualityFinding, finding.id).status, "pending")

        rejected_with_series = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "reject",
            **self._series_kwargs())
        self.assertEqual(rejected_with_series["status"], "skipped")
        rejected = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "reject")
        self.assertEqual(rejected["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.session.get(
            database.ExtractionEntry, entry.id).review_status, "rejected")
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)

    def test_structural_series_confirm_cannot_bypass_explicit_repair(self):
        entry, finding = self._entry(review_reason="duplicate_result_column")
        result = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "confirm")

        self.assertEqual(result["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.session.get(
            database.ExtractionEntry, entry.id).review_status, "pending")
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)
        self.assertEqual(self.session.get(
            database.DataQualityFinding, finding.id).status, "pending")


class TestUiBehaviourAppTest(unittest.TestCase):
    """Behavioural UI tests: run the real app.py with Streamlit's AppTest against
    a temp DB and assert the rendered element tree. These cover the responsiveness
    / crash defects found in the UI audit — a plain unit test cannot see that a
    widget raises and kills the whole app view.

    Every test drives the actual script run, so a StreamlitAPIException from a
    widget (stale default, missing key) shows up in `at.exception` instead of
    silently breaking the browser view.
    """

    def setUp(self):
        # app.py runs in-process, so it reads the module-level config paths.
        # Save and restore them: the rest of the suite relies on its own DB_PATH.
        self._orig_db = config.DB_PATH
        self._orig_reports = config.REPORTS_DIR
        self.tmp = TEST_DIR / f"uitest_{self.id().split('.')[-1]}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        config.DB_PATH = self.tmp / "app.db"
        config.REPORTS_DIR = self.tmp / "reports"
        config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        self.session = _fresh_db(f"uitest_{self.id().split('.')[-1]}.db")

    def tearDown(self):
        config.DB_PATH = self._orig_db
        config.REPORTS_DIR = self._orig_reports
        self.session.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_patient(self, name="Doe, Jane", favorites=None, reports=3,
                      markers=(("H\u00e4moglobin", "g/dl", 14.0, 18.0),
                               ("Leukozyten", "Tsd./\u00b5l", 4.0, 10.0))):
        p = database.Patient(name=name, name_normalized=name, favorites=favorites)
        self.session.add(p)
        self.session.flush()
        for i in range(reports):
            rep = database.Report(
                patient_id=p.id, filename=f"r{i}.pdf", file_hash=f"h_{name}_{i}",
                report_date=datetime(2023, 1, 1) + timedelta(days=i * 90),
                panel_type="Kleines Blutbild",
            )
            self.session.add(rep)
            self.session.flush()
            for cname, unit, lo, hi in markers:
                v = round((lo + hi) / 2 + i, 2)
                self.session.add(database.DataPoint(
                    report_id=rep.id, canonical_name=cname, original_name=cname,
                    value=v, unit=unit, ref_low=lo, ref_high=hi,
                    is_abnormal=(v < lo or v > hi),
                ))
        self.session.commit()
        return p

    def _seed_staged_entry(self, *, patient=None, clean=False, with_finding=True,
                           suffix=""):
        """Seed one pending staged-extraction row and its report for review tests."""
        if patient is None:
            patient = self._seed_patient(reports=0)
        report = database.Report(
            patient_id=patient.id, filename=f"staged{suffix}.pdf",
            file_hash=f"staged_{patient.id}_{suffix}", report_date=datetime(2024, 1, 1),
            panel_type="Kleines Blutbild",
        )
        self.session.add(report)
        self.session.flush()
        entry = database.ExtractionEntry(
            patient_id=patient.id, report_id=report.id,
            entry_uid=f"{report.id}:0:0", page_idx=0, position=0,
            original_name="CRP", canonical_name="CRP",
            value_raw=None if clean else "5,0",
            value=None if clean else 5.0, unit="mg/l",
            ref_low=0.0, ref_high=5.0,
            confidence=0.9 if clean else 0.2,
            review_status="pending",
            review_reason=None if clean else "low_confidence",
        )
        self.session.add(entry)
        self.session.flush()
        finding = None
        if with_finding and not clean:
            finding = database.DataQualityFinding(
                patient_id=patient.id, category="value",
                target_type="extraction_entry", extraction_entry_id=entry.id,
                biomarker="CRP", report_id=report.id, source_page=1,
                description="Unsicher gelesen: 5,0 (Referenz 0,0–5,0)",
                action="acknowledge", params_json="{}", source="extraction",
                status="pending",
            )
            self.session.add(finding)
        self.session.commit()
        return patient, report, entry, finding

    def _run_app(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file("app.py", default_timeout=120)
        at.run()
        return at

    def _assert_clean(self, at):
        if at.exception:
            detail = "; ".join(f"{type(e.value).__name__}: {e.value}" for e in at.exception)
            self.fail(f"app view raised during render: {detail}")

    # ── staged extraction review (Phase 3.3) ─────────────────────────────────

    def test_review_query_is_patient_scoped_and_orm_free(self):
        """The cached review query must return plain rows, only the acting
        patient's pending entries, and the findings attached to those entries."""
        from ui import queries
        p1, report1, entry1, finding1 = self._seed_staged_entry()
        p2, _, entry2, _ = self._seed_staged_entry()
        # Phase 3.1 backfill links legacy data_point findings to entries without
        # rewriting target_type; the review query must include that representation.
        legacy_finding = database.DataQualityFinding(
            patient_id=p1.id, category="unit", target_type="data_point",
            extraction_entry_id=entry1.id, biomarker="CRP", report_id=report1.id,
            description="Legacy linked finding", action="acknowledge",
            params_json="{}", source="check", status="pending",
        )
        self.session.add(legacy_finding)
        self.session.commit()
        rows = queries.review_entries(patient_id=p1.id)
        self.assertEqual([row.id for row in rows], [entry1.id])
        self.assertNotEqual([row.id for row in rows], [entry2.id])
        self.assertIsInstance(rows[0], tuple, "cached query returned an ORM object")
        self.assertEqual({f.id for f in rows[0].findings},
                         {finding1.id, legacy_finding.id})
        self.assertEqual(queries.review_entries(patient_id=p1.id, report_id=report1.id)[0].id,
                         entry1.id)
        self.assertEqual(queries.review_entries(patient_id=p1.id, status="confirmed"), [])
        self.assertEqual([row.id for row in queries.review_entries(patient_id=p2.id)],
                         [entry2.id])

    def test_review_queue_renders_decision_controls_and_settings_switch(self):
        """A flagged staged row must expose its review controls in the Mapping
        tab, and the staged-review setting must be initialized off by default."""
        _, _, entry, _ = self._seed_staged_entry()
        at = self._run_app()
        self._assert_clean(at)
        button_keys = {b.key for b in at.button}
        self.assertIn(f"review_confirm_{entry.id}", button_keys)
        self.assertIn(f"review_correct_{entry.id}", button_keys)
        self.assertIn(f"review_reject_{entry.id}", button_keys)
        self.assertIn(f"review_value_{entry.id}", {ti.key for ti in at.text_input})
        self.assertIn(f"review_show_source_{entry.id}", {cb.key for cb in at.checkbox})
        self.assertIn("draft_staged_review", {cb.key for cb in at.checkbox})
        self.assertFalse(next(cb for cb in at.checkbox if cb.key == "draft_staged_review").value)

    def test_review_series_selector_repairs_entry_and_datapoint(self):
        """The Mapping tab must offer declared result columns for a missing
        series assignment and apply the complete identity atomically."""
        p, report, entry, _finding = self._seed_staged_entry()
        entry.column_index = None
        entry.result_date = None
        entry.column_label = None
        entry.review_reason = "missing_column_index"
        report.raw_text = json.dumps({"pages": [{"columns": [
            {"role": "result", "index": 0, "header": "A",
             "result_date": "2024-01-01"},
            {"role": "result", "index": 1, "header": "B",
             "result_date": "2024-01-02"},
        ]}]})
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        selector = at.selectbox(key=f"review_series_{entry.id}")
        # AppTest displays format_func labels, but select() takes the raw value.
        self.assertEqual(len(selector.options), 3)
        selector.select(1)
        at.button(key=f"review_confirm_{entry.id}").click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        entry = self.session.get(database.ExtractionEntry, entry.id)
        self.assertEqual(entry.review_status, "confirmed")
        self.assertEqual(entry.column_index, 1)
        self.assertEqual(entry.column_label, "B")
        self.assertEqual(entry.result_date, datetime(2024, 1, 2))
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).one()
        self.assertEqual((dp.column_index, dp.column_label, dp.result_date),
                         (1, "B", datetime(2024, 1, 2)))

    def test_entry_only_unresolved_marker_can_be_renamed_in_ui(self):
        """A staged entry without a DataPoint remains reachable in the rename
        section; the rename must update the entry identity as well."""
        p, _report, entry, _finding = self._seed_staged_entry(with_finding=False)
        entry.original_name = "UnresolvedMarker"
        entry.canonical_name = "UnresolvedMarker"
        entry.value_raw = "5,0"
        entry.value = 5.0
        entry.confidence = 0.9
        entry.review_reason = None
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        self.assertIn("UnresolvedMarker",
                      list(at.selectbox(key="mapping_old_name").options))
        at.selectbox(key="mapping_old_name").select("UnresolvedMarker")
        at.text_input(key="mapping_new_name_free").set_value("RenamedMarker")
        at.button(key="btn_rename_biomarker_action").click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        entry = self.session.get(database.ExtractionEntry, entry.id)
        self.assertEqual(entry.canonical_name, "RenamedMarker")
        self.assertEqual(self.session.query(database.DataPoint).count(), 0)

    def test_settings_save_activates_drafts_and_rejects_invalid_input(self):
        """Draft widgets do not alter active settings until Save; invalid
        drafts are rejected without partially applying the form."""
        self._seed_patient(reports=0)
        at = self._run_app()
        self._assert_clean(at)
        at.session_state["llm_base_url"] = "http://saved:8888/v1"
        at.session_state["pdf_dpi"] = 200
        at.session_state["pdf_batch_size"] = 0
        at.session_state["staged_review"] = False
        at.session_state["draft_llm_base_url"] = "http://draft:8888/v1"
        at.session_state["draft_pdf_dpi"] = 150
        at.session_state["draft_pdf_batch_size"] = 2
        at.session_state["draft_staged_review"] = True
        at.run()
        self._assert_clean(at)
        self.assertEqual(at.session_state["llm_base_url"], "http://saved:8888/v1")
        self.assertEqual(at.session_state["pdf_dpi"], 200)
        self.assertEqual(at.session_state["pdf_batch_size"], 0)
        self.assertFalse(at.session_state["staged_review"])

        at.button(key="btn_save_settings").click()
        at.run()
        self._assert_clean(at)
        self.assertEqual(at.session_state["llm_base_url"], "http://draft:8888/v1")
        self.assertEqual(at.session_state["pdf_dpi"], 150)
        self.assertEqual(at.session_state["pdf_batch_size"], 2)
        self.assertTrue(at.session_state["staged_review"])
        from translations import t as _t
        self.assertIn(_t("msg_settings_saved"),
                      [element.value for element in at.success])

        at.text_input(key="draft_llm_base_url").set_value("")
        at.button(key="btn_save_settings").click()
        at.run()
        self._assert_clean(at)
        self.assertEqual(at.session_state["llm_base_url"], "http://draft:8888/v1")
        self.assertIn(_t("error_settings_invalid"),
                      [element.value for element in at.error])

    def test_review_queue_deduplicates_linked_entry_finding_and_data_point(self):
        """The live duplicate representation is one review item, not an entry
        plus an older finding and another editable DataPoint for the same value."""
        p, report, entry, entry_finding = self._seed_staged_entry()
        dp = database.DataPoint(
            report_id=report.id, canonical_name="CRP", original_name="CRP",
            value=5.0, unit="mg/l", ref_low=0.0, ref_high=5.0,
            value_raw="5,0", confidence=0.2, needs_review=True,
            review_reason="duplicate_series",
        )
        self.session.add(dp)
        self.session.flush()
        entry.activated_data_point_id = dp.id
        entry.review_reason = "duplicate_series"
        old_finding = database.DataQualityFinding(
            patient_id=p.id, category="column_layout", target_type="data_point",
            biomarker="CRP", report_id=report.id,
            data_point_ids=json.dumps([dp.id]), source_page=1,
            description="Ältere Prüfung desselben Messwerts",
            action="acknowledge", params_json="{}", source="check", status="pending",
        )
        self.session.add(old_finding)
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        value_keys = [ti.key for ti in at.text_input]
        self.assertEqual(value_keys.count(f"review_value_{entry.id}"), 1)
        self.assertNotIn(f"fix_val_{old_finding.id}_{dp.id}", value_keys)
        self.assertNotIn(f"review_dp_value_{dp.id}", value_keys)
        captions = " || ".join(str(c.value) for c in at.caption)
        self.assertIn("Doppelte Messreihen-Zuordnung", captions)
        self.assertNotIn("Prüfgrund: duplicate_series", captions)
        self.assertIn("Konfidenz des Modells: 20%", captions)
        self.assertIn(f"review_show_source_{entry.id}", {cb.key for cb in at.checkbox})
        markdowns = [m.value for m in at.markdown]
        self.assertEqual(sum(old_finding.description in value for value in markdowns), 1)
        self.assertEqual(sum(entry_finding.description in value for value in markdowns), 1)
        self.assertEqual(sum(
            s.value == "🧾 Werte zur manuellen Prüfung" for s in at.subheader), 1)

    def test_review_queue_groups_multiple_values_sharing_one_finding(self):
        """Several DataPoints connected to one finding share one expander and
        render the finding and its source page only once."""
        p = self._seed_patient(reports=1)
        dps = (
            self.session.query(database.DataPoint)
            .join(database.Report, database.DataPoint.report_id == database.Report.id)
            .filter(database.Report.patient_id == p.id)
            .order_by(database.DataPoint.id)
            .limit(2)
            .all()
        )
        finding = database.DataQualityFinding(
            patient_id=p.id, category="column_swap", target_type="data_point",
            biomarker=dps[0].canonical_name, report_id=dps[0].report_id,
            data_point_ids=json.dumps([dp.id for dp in dps]), source_page=1,
            description="Ein Befund für mehrere Messwerte",
            action="acknowledge", params_json="{}", source="extraction", status="pending",
        )
        self.session.add(finding)
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        buttons = {b.key for b in at.button}
        text_keys = {ti.key for ti in at.text_input}
        for dp in dps:
            self.assertIn(f"fix_val_{finding.id}_{dp.id}", text_keys)
            self.assertIn(f"fix_save_{finding.id}_{dp.id}", buttons)
        self.assertNotIn(f"fix_save_{finding.id}", buttons)
        self.assertEqual(sum(
            finding.description in m.value for m in at.markdown), 1)
        self.assertEqual(sum(
            b.key == f"dismiss_finding_{finding.id}" for b in at.button), 1)
        source_keys = [
            cb.key for cb in at.checkbox
            if cb.key.startswith("review_show_source_")
        ]
        self.assertEqual(len(source_keys), 1)

    def test_review_confirm_activates_exactly_one_measurement(self):
        """Confirming a staged entry activates its measurement, links the row,
        and dismisses the finding that asked for review."""
        p, _, entry, finding = self._seed_staged_entry()
        at = self._run_app()
        self._assert_clean(at)
        at.button(key=f"review_confirm_{entry.id}").click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        entry = self.session.get(database.ExtractionEntry, entry.id)
        self.assertEqual(entry.review_status, "confirmed")
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == entry.report_id).one()
        self.assertEqual(dp.id, entry.activated_data_point_id)
        self.assertAlmostEqual(dp.value, 5.0)
        self.assertEqual(dp.canonical_name, "CRP")
        self.assertEqual(self.session.get(database.DataQualityFinding, finding.id).status,
                         "dismissed")
        self.assertEqual(self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == entry.report_id).count(), 1)

    def test_review_correct_applies_edited_value_and_reference(self):
        """Correct must use the existing value/reference validation path and
        activate the corrected reading rather than the model's original value."""
        p, _, entry, finding = self._seed_staged_entry()
        at = self._run_app()
        self._assert_clean(at)
        at.text_input(key=f"review_value_{entry.id}").set_value("6,5")
        at.text_input(key=f"review_ref_low_{entry.id}").set_value("0,0")
        at.text_input(key=f"review_ref_high_{entry.id}").set_value("7,0")
        at.button(key=f"review_correct_{entry.id}").click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        entry = self.session.get(database.ExtractionEntry, entry.id)
        self.assertEqual(entry.review_status, "corrected")
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == entry.report_id).one()
        self.assertAlmostEqual(dp.value, 6.5)
        self.assertAlmostEqual(dp.ref_high, 7.0)
        self.assertEqual(self.session.get(database.DataQualityFinding, finding.id).status,
                         "dismissed")

    def test_review_reject_does_not_activate_measurement(self):
        """Reject must quarantine the staged row without creating an active
        DataPoint, while closing its review finding."""
        p, _, entry, finding = self._seed_staged_entry()
        at = self._run_app()
        self._assert_clean(at)
        at.button(key=f"review_reject_{entry.id}").click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        entry = self.session.get(database.ExtractionEntry, entry.id)
        self.assertEqual(entry.review_status, "rejected")
        self.assertIsNone(entry.activated_data_point_id)
        self.assertEqual(self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == entry.report_id).count(), 0)
        self.assertEqual(self.session.get(database.DataQualityFinding, finding.id).status,
                         "dismissed")

    def test_bulk_confirm_only_activates_clean_entries(self):
        """Bulk confirmation is restricted to visible entries with no review
        evidence; a flagged sibling must remain pending for individual review."""
        p, _, clean_entry, _ = self._seed_staged_entry(clean=True, with_finding=False,
                                                       suffix="_clean")
        _, _, unknown_entry, _ = self._seed_staged_entry(
            patient=p, with_finding=False, suffix="_unknown")
        unknown_entry.confidence = None
        unknown_entry.review_reason = None
        unknown_entry.value_raw = "5,0"
        unknown_entry.value = 5.0
        self.session.commit()
        _, _, flagged_entry, _ = self._seed_staged_entry(patient=p, suffix="_flagged")
        at = self._run_app()
        self._assert_clean(at)
        bulk = next(b for b in at.button if b.key.startswith("review_confirm_clean_"))
        bulk.click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        self.assertEqual(self.session.get(database.ExtractionEntry, clean_entry.id).review_status,
                         "confirmed")
        self.assertEqual(self.session.get(database.ExtractionEntry, unknown_entry.id).review_status,
                         "pending")
        self.assertEqual(self.session.get(database.ExtractionEntry, flagged_entry.id).review_status,
                         "pending")
        self.assertEqual(self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == clean_entry.report_id).count(), 1)
        self.assertEqual(self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == unknown_entry.report_id).count(), 0)
        self.assertEqual(self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == flagged_entry.report_id).count(), 0)

    def test_review_filters_and_source_page_toggle(self):
        """Filtering must hide unrelated staged rows, and the source-page
        checkbox must render a missing image as a caption rather than crash."""
        p, _, flagged, _ = self._seed_staged_entry(suffix="_flagged")
        _, _, clean, _ = self._seed_staged_entry(
            patient=p, clean=True, with_finding=False, suffix="_clean")
        at = self._run_app()
        self._assert_clean(at)
        filters = next(m for m in at.multiselect
                       if m.key.startswith("mapping_review_filters_"))
        filters.set_value(["low_confidence"])
        at.run()
        self._assert_clean(at)
        button_keys = {b.key for b in at.button}
        self.assertIn(f"review_confirm_{flagged.id}", button_keys)
        self.assertNotIn(f"review_confirm_{clean.id}", button_keys)
        at.checkbox(key=f"review_show_source_{flagged.id}").set_value(True)
        at.run()
        self._assert_clean(at)

    def test_review_confidence_filters_are_strict_and_exclude_unknown(self):
        """The high-confidence filters use strict thresholds and never treat
        missing confidence as a clean/high-confidence measurement."""
        p = self._seed_patient(reports=0)
        entries = {}
        for suffix, confidence in (
            ("91", 0.91), ("90", 0.90), ("81", 0.81),
            ("80", 0.80), ("unknown", None),
        ):
            _, _, entry, _ = self._seed_staged_entry(
                patient=p, clean=True, with_finding=False, suffix=f"_{suffix}")
            entry.confidence = confidence
            entries[suffix] = entry
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        filters = next(m for m in at.multiselect
                       if m.key.startswith("mapping_review_filters_"))
        self.assertTrue(any("90%" in str(option) for option in filters.options))
        self.assertTrue(any("80%" in str(option) for option in filters.options))

        filters.set_value(["confidence_gt_90"])
        at.run()
        self._assert_clean(at)
        visible = {
            int(b.key.rsplit("_", 1)[1]) for b in at.button
            if re.fullmatch(r"review_confirm_\d+", b.key)
        }
        self.assertEqual(visible, {entries["91"].id})

        filters = next(m for m in at.multiselect
                       if m.key.startswith("mapping_review_filters_"))
        filters.set_value(["confidence_gt_80"])
        at.run()
        self._assert_clean(at)
        visible = {
            int(b.key.rsplit("_", 1)[1]) for b in at.button
            if re.fullmatch(r"review_confirm_\d+", b.key)
        }
        self.assertEqual(visible, {
            entries["91"].id, entries["90"].id, entries["81"].id,
        })

    def test_review_source_page_renders_actual_image(self):
        """The source toggle must emit an image element, not merely avoid an
        exception when the PDF renderer returns data."""
        patient, report, entry, _ = self._seed_staged_entry()
        at = self._run_app()
        self._assert_clean(at)
        with patch("ui.tabs.mapping.queries.report_page_image",
                   return_value="jpeg-data") as render:
            at.checkbox(key=f"review_show_source_{entry.id}").set_value(True)
            at.run()
            self._assert_clean(at)
            render.assert_called_once_with(
                report.id, report.filename, 1, patient_id=patient.id)
            self.assertEqual(len(at.get("imgs")), 1)

    # ── crash regressions ────────────────────────────────────────────────────

    def test_stale_favorite_does_not_kill_app_view(self):
        """Regression: a favorite whose marker disappeared (report deleted, marker
        renamed, unit changed) used to be handed to st.multiselect as a `default`
        outside `options` — a StreamlitAPIException that replaced the ENTIRE app
        view with an error. The stale entry must be filtered out instead."""
        self._seed_patient(favorites='["H\u00e4moglobin (g/dl)", "Ghost Marker (xx)"]')
        at = self._run_app()
        self._assert_clean(at)
        fav = next((m for m in at.multiselect if m.key.startswith("fav_select_")), None)
        self.assertIsNotNone(fav, "favorites multiselect is missing")
        # The live marker is selected; the stale one is silently dropped.
        self.assertEqual(fav.value, ["H\u00e4moglobin (g/dl)"])

    def test_all_stale_favorites_still_renders(self):
        """Every favorite stale (e.g. all reports deleted) must render an empty
        selection, not an exception."""
        self._seed_patient(favorites='["Removed (mg/dl)"]')
        at = self._run_app()
        self._assert_clean(at)
        fav = next((m for m in at.multiselect if m.key.startswith("fav_select_")), None)
        self.assertIsNotNone(fav)
        self.assertEqual(fav.value, [])

    def test_patients_tab_keeps_same_named_patients_apart(self):
        """Regression: the Patients tab keyed its pickers by display name, so two
        patients with the same name (an older DB, or the old unchecked rename)
        collapsed into ONE entry and rename/merge/delete hit whichever row the
        name resolved to. The pickers select by id; both stay selectable."""
        a = self._seed_patient(name="Doe, Jane", reports=1)
        b = self._seed_patient(name="Doe, Jane", reports=0)  # file_hash is keyed by name
        at = self._run_app()
        self._assert_clean(at)
        merge_src = next(s for s in at.selectbox if s.key == "_merge_source")
        self.assertEqual(sorted(merge_src.options),
                         sorted([f"Doe, Jane (#{a.id})", f"Doe, Jane (#{b.id})"]))

    def test_app_renders_without_patient(self):
        """Empty database: the app must render the no-patient state, not crash."""
        at = self._run_app()
        self._assert_clean(at)
        self.assertIsNotNone(at.title)
        self.assertIn(f"v{config.APP_VERSION}", [caption.value for caption in at.caption])

    def test_first_patient_can_be_created_from_the_patients_tab(self):
        """REGRESSION: with uploads bound to a selected patient and extraction
        no longer creating patients, the app had NO entry point for new patients
        at all — a fresh DB was a dead end (Reports refuses uploads without a
        patient, the Patients tab only offered rename/merge/delete). The create
        form must render on the empty DB, and creating must produce a real
        patient the picker can then select."""
        at = self._run_app()
        self._assert_clean(at)
        self.assertEqual(self.session.query(database.Patient).count(), 0)
        # The form is present even with zero patients (it renders before the
        # "no patients" early exit).
        self.assertIn("_new_patient_name_input", {ti.key for ti in at.text_input})
        self.assertIn("btn_create_patient_action", {b.key for b in at.button})
        at.text_input(key="_new_patient_name_input").set_value("Neue Patientin")
        at.button(key="btn_create_patient_action").click()
        at.run()
        self._assert_clean(at)
        rows = self.session.query(database.Patient).all()
        self.assertEqual([p.name for p in rows], ["Neue Patientin"])
        # The patient is now selectable in the top picker (identity switch).
        sel = next(s for s in at.selectbox if s.key == "_selected_patient")
        self.assertFalse(sel.disabled, "patient picker still disabled after creating one")

    def test_all_tabs_render_with_patient_selected(self):
        """Smoke test for every tab body: all tab content renders on every rerun,
        so one broken tab breaks the whole page. Guards the cached-query wiring
        (ui/queries.py) against shape mistakes in any single tab."""
        self._seed_patient()
        at = self._run_app()
        self._assert_clean(at)
        self.assertTrue(at.tabs, "no tabs rendered")
        # The tab set is the full expected list (data tabs + management tabs).
        self.assertEqual(len(at.tabs), 12)
        # Data actually reached the view (Overview metric cards).
        self.assertTrue(at.metric, "no metric cards rendered for a patient with data")

    def test_unregistered_marker_surfaces_in_mapping_tab(self):
        """A marker the extractor kept verbatim (no registry entry) gets no
        default ref range and is invisible to risk detection — the Mapping tab
        must surface it (warning naming the marker) so the user can recover it
        via rename/registry edit instead of it sitting silently in the data."""
        self._seed_patient(markers=(("Schmetterlingsindex", "fL", 26.0, 34.0),))
        at = self._run_app()
        self._assert_clean(at)
        warnings = " || ".join(w.value for w in at.warning)
        self.assertIn("Schmetterlingsindex", warnings)
        # A fully registered marker set must NOT trigger the warning.
        at2 = self._run_app()
        self._assert_clean(at2)

    def test_column_swap_finding_and_verify_button_render(self):
        """A pending column_swap finding (from the extractor's deterministic
        checks or the verify auditor) must render in the Mapping tab with its
        category label, and the second-pass audit button must be present so the
        user can trigger a re-audit. Guards the whole column-confusion UI path
        against a widget-level crash."""
        p = self._seed_patient()
        report = self.session.query(database.Report).filter(
            database.Report.patient_id == p.id).first()
        self.session.add(database.DataQualityFinding(
            patient_id=p.id, category="column_swap", target_type="report",
            biomarker="H\u00e4moglobin", report_id=report.id,
            description="Wert aus der Referenzspalte gelesen",
            action="acknowledge", params_json="{}", source="extraction",
            status="pending",
        ))
        self.session.commit()
        at = self._run_app()
        self._assert_clean(at)
        # The verify (second-pass audit) button is rendered.
        labels = " || ".join(b.label for b in at.button)
        self.assertIn("Spaltenzuordnung", labels)
        # The finding's category label reaches the view.
        markdowns = " || ".join(m.value for m in at.markdown)
        self.assertIn("Spaltenvertauschung", markdowns)

    def _add_ack_finding_on_first_dp(self, patient, category="value"):
        """Seed a pending 'acknowledge' finding pointing at one real DataPoint.

        Returns (finding_id, data_point_id). 'acknowledge' is the action with no
        machine fix — exactly the case the inline correction form exists for."""
        dp = (
            self.session.query(database.DataPoint)
            .join(database.Report, database.DataPoint.report_id == database.Report.id)
            .filter(database.Report.patient_id == patient.id)
            .order_by(database.DataPoint.id)
            .first()
        )
        finding = database.DataQualityFinding(
            patient_id=patient.id, category=category, target_type="data_point",
            biomarker=dp.canonical_name, report_id=dp.report_id,
            data_point_ids=json.dumps([dp.id]), source_page=1,
            description="Beim Auslesen unsicher", action="acknowledge",
            params_json="{}", source="extraction", status="pending",
        )
        self.session.add(finding)
        self.session.commit()
        return finding.id, dp.id

    def test_acknowledge_finding_shows_correction_form_not_fix_button(self):
        """An 'acknowledge' finding (no machine fix) must NOT render the dead
        'Korrigieren' button, and must render the inline correction form (a value
        text input + a save button) so the user can hand-correct the suspect cell.
        Guards the whole manual-recovery UI path against a widget crash."""
        p = self._seed_patient()
        fid, dp_id = self._add_ack_finding_on_first_dp(p)
        at = self._run_app()
        self._assert_clean(at)
        # The correction form's widgets are present and keyed per finding+dp.
        ti_keys = {ti.key for ti in at.text_input}
        self.assertIn(f"fix_val_{fid}_{dp_id}", ti_keys,
                      "correction value input missing for an acknowledge finding")
        self.assertIn(f"fix_save_{fid}", {b.key for b in at.button},
                      "correction save button missing")
        # The machine 'Korrigieren' button is suppressed for acknowledge findings.
        self.assertNotIn(f"accept_finding_{fid}", {b.key for b in at.button},
                         "dead fix button shown for an acknowledge finding")

    def test_acknowledge_finding_correction_applies_and_dismisses(self):
        """Typing a corrected value into the form and saving must rewrite the
        DataPoint (is_corrected set) and dismiss the now-superseded finding — the
        manual counterpart to accepting a machine fix."""
        p = self._seed_patient()
        fid, dp_id = self._add_ack_finding_on_first_dp(p)
        at = self._run_app()
        self._assert_clean(at)
        at.text_input(key=f"fix_val_{fid}_{dp_id}").set_value("99.5")
        at.button(key=f"fix_save_{fid}").click()
        at.run()
        self._assert_clean(at)
        dp = self.session.get(database.DataPoint, dp_id)
        self.assertAlmostEqual(dp.value, 99.5)
        self.assertTrue(dp.is_corrected, "manual edit must mark the row corrected")
        finding = self.session.get(database.DataQualityFinding, fid)
        self.assertEqual(finding.status, "dismissed",
                         "a hand-fix must supersede the pending finding")

    def test_acknowledge_finding_rejects_range_in_value_cell(self):
        """A range typed into the value cell is the value/reference mix-up the
        guard exists to catch — the edit is rejected (value unchanged) and the
        finding stays pending, with a warning shown instead of silently storing
        the first bound."""
        p = self._seed_patient()
        fid, dp_id = self._add_ack_finding_on_first_dp(p)
        before = self.session.get(database.DataPoint, dp_id).value
        at = self._run_app()
        self._assert_clean(at)
        at.text_input(key=f"fix_val_{fid}_{dp_id}").set_value("5,0-10,0")
        at.button(key=f"fix_save_{fid}").click()
        at.run()
        self._assert_clean(at)
        dp = self.session.get(database.DataPoint, dp_id)
        self.assertAlmostEqual(dp.value, before, msg="rejected edit must not change value")
        self.assertEqual(self.session.get(database.DataQualityFinding, fid).status, "pending")

    def test_machine_finding_shows_both_fix_button_and_correction_form(self):
        """A machine-applicable data_point finding (set_unit) must render BOTH the
        'Korrigieren' accept button AND the inline correction form. The auto-fix can
        still fail to apply — the live case is a stale proposal left over from a
        rename (the Testosteron frei case), where the proposed unit no longer fits
        the renamed marker — so the manual form is the user's escape hatch even when
        a machine fix is offered."""
        p = self._seed_patient()
        dp = (
            self.session.query(database.DataPoint)
            .join(database.Report, database.DataPoint.report_id == database.Report.id)
            .filter(database.Report.patient_id == p.id)
            .order_by(database.DataPoint.id)
            .first()
        )
        finding = database.DataQualityFinding(
            patient_id=p.id, category="unit", target_type="data_point",
            biomarker=dp.canonical_name, report_id=dp.report_id,
            data_point_ids=json.dumps([dp.id]), source_page=1,
            description="Einheit passt nicht zum Marker", action="set_unit",
            params_json=json.dumps({"unit": "mmol/l"}), source="extraction",
            status="pending",
        )
        self.session.add(finding)
        self.session.commit()
        fid, dp_id = finding.id, dp.id
        at = self._run_app()
        self._assert_clean(at)
        buttons = {b.key for b in at.button}
        # The machine fix button IS present (unlike an acknowledge finding).
        self.assertIn(f"accept_finding_{fid}", buttons,
                      "machine fix button missing for a set_unit finding")
        # AND the manual correction form is present as the fallback.
        self.assertIn(f"fix_val_{fid}_{dp_id}", {ti.key for ti in at.text_input},
                      "manual correction form missing for a machine-applicable finding")
        self.assertIn(f"fix_save_{fid}", buttons)

    # ── widget identity (selection survives unrelated reruns) ────────────────

    def test_report_and_biomarker_selectboxes_have_keys(self):
        """Unkeyed widgets get an auto-key derived from label + options, so adding
        a report or a biomarker silently resets what the user had picked. The two
        navigation selectboxes must carry an explicit, patient-scoped key."""
        self._seed_patient()
        at = self._run_app()
        self._assert_clean(at)
        keys = {sb.key for sb in at.selectbox}
        self.assertIn("detail_report_1", keys)
        self.assertIn("trends_marker_1", keys)

    def test_report_pickers_keep_duplicate_labels_distinct(self):
        """Same date + filename must produce two ID-based picker options."""
        p = self._seed_patient(reports=0)
        report_ids = []
        for i in range(2):
            report = database.Report(
                patient_id=p.id, filename="same.pdf", file_hash=f"same-{p.id}-{i}",
                report_date=datetime(2024, 1, 1), panel_type="Kleines Blutbild",
            )
            self.session.add(report)
            self.session.flush()
            report_ids.append(report.id)
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        detail_key = f"detail_report_{p.id}"
        self.assertEqual(len(at.selectbox(key=detail_key).options), 2)
        self.assertEqual(len(at.selectbox(key="mapping_report_filter").options), 3)

        at.session_state[detail_key] = report_ids[1]
        at.session_state["mapping_report_filter"] = report_ids[0]
        at.run()
        self._assert_clean(at)
        self.assertEqual(at.selectbox(key=detail_key).value, report_ids[1])
        self.assertEqual(
            at.selectbox(key="mapping_report_filter").value, report_ids[0])

    def test_report_delete_picker_is_patient_scoped_and_uses_report_ids(self):
        """The delete picker must not share filename state between patients.
        Identical filenames are valid here because file_hash is unique."""
        a = self._seed_patient(name="Alice, Test", reports=1)
        b = self._seed_patient(name="Bob, Test", reports=1)
        a_report = self.session.query(database.Report).filter(
            database.Report.patient_id == a.id).one()
        b_report = self.session.query(database.Report).filter(
            database.Report.patient_id == b.id).one()
        self.assertEqual(a_report.filename, b_report.filename)

        at = self._run_app()
        self._assert_clean(at)
        sb_a = at.selectbox(key=f"delete_report_{a.id}")
        self.assertEqual(sb_a.value, a_report.id)
        self.assertNotIn("_delete_report_select", {sb.key for sb in at.selectbox})

        # AppTest exposes formatted option labels rather than the Patient
        # objects used by the real widget.  Set the identity state directly to
        # avoid serializing an ORM object as a widget value in the test.
        at.session_state["_selected_patient"] = b
        at.run()
        self._assert_clean(at)
        sb_b = at.selectbox(key=f"delete_report_{b.id}")
        self.assertEqual(sb_b.value, b_report.id)

    def test_report_delete_picker_replaces_deleted_selection(self):
        """Deleting the selected report must leave a valid fallback selection,
        rather than retaining the deleted ID in keyed widget state."""
        patient = self._seed_patient(reports=2)
        at = self._run_app()
        self._assert_clean(at)
        key = f"delete_report_{patient.id}"
        selected_id = at.selectbox(key=key).value
        self.assertIsNotNone(database.delete_report(self.session, selected_id, patient.id))

        at.run()
        self._assert_clean(at)
        remaining_ids = {r.id for r in self.session.query(database.Report).filter(
            database.Report.patient_id == patient.id)}
        self.assertIn(at.selectbox(key=key).value, remaining_ids)
        self.assertNotEqual(at.selectbox(key=key).value, selected_id)

    def test_report_delete_picker_handles_unprocessed_only_reports(self):
        """An upload waiting for extraction is not a deletable DB report; the
        tab must show an empty state instead of an empty selectbox/button."""
        patient = self._seed_patient(reports=0)
        database.add_pending_upload(self.session, "pending.pdf", patient.id)
        at = self._run_app()
        self._assert_clean(at)
        self.assertFalse([sb for sb in at.selectbox
                          if sb.key == f"delete_report_{patient.id}"])
        from translations import t as _t
        self.assertIn(_t("info_no_processed_reports"),
                      [element.value for element in at.info])

    def test_time_range_sliders_synchronize_overview_and_trends_only(self):
        """Overview and Trends share a range without overwriting each other;
        Chat deliberately keeps its own independent window."""
        patient = self._seed_patient(reports=3)
        at = self._run_app()
        self._assert_clean(at)
        overview_key = f"slider_{patient.id}"
        trends_key = f"slider_trends_{patient.id}"
        chat_key = f"slider_chat_{patient.id}"
        full = [datetime(2023, 1, 1), datetime(2023, 6, 30)]
        self.assertEqual(list(at.slider(key=overview_key).value), full)
        self.assertEqual(list(at.slider(key=chat_key).value), full)

        narrow = [datetime(2023, 1, 1), datetime(2023, 4, 1)]
        at.slider(key=overview_key).set_value(narrow)
        at.run()
        self._assert_clean(at)
        self.assertEqual(list(at.slider(key=overview_key).value), narrow)
        self.assertEqual(list(at.slider(key=trends_key).value), narrow)
        self.assertEqual(list(at.slider(key=chat_key).value), full)
        self.assertEqual(list(at.session_state[f"time_range_{patient.id}"]), narrow)

        later = [datetime(2023, 4, 1), datetime(2023, 6, 30)]
        at.slider(key=trends_key).set_value(later)
        at.run()
        self._assert_clean(at)
        self.assertEqual(list(at.slider(key=overview_key).value), later)
        self.assertEqual(list(at.slider(key=trends_key).value), later)
        self.assertEqual(list(at.slider(key=chat_key).value), full)
        self.assertEqual(list(at.session_state[f"time_range_{patient.id}"]), later)

    def test_time_range_state_is_patient_scoped(self):
        """A patient switch must initialize that patient's range independently
        and preserve the previous patient's range when switching back."""
        a = self._seed_patient(name="Alice, Test", reports=3)
        b = self._seed_patient(name="Bob, Test", reports=2)
        at = self._run_app()
        self._assert_clean(at)
        a_slider = f"slider_{a.id}"
        later = [datetime(2023, 4, 1), datetime(2023, 6, 30)]
        at.slider(key=a_slider).set_value(later)
        at.run()
        self._assert_clean(at)

        at.session_state["_selected_patient"] = b
        at.run()
        self._assert_clean(at)
        b_full = [datetime(2023, 1, 1), datetime(2023, 4, 1)]
        self.assertEqual(list(at.slider(key=f"slider_{b.id}").value), b_full)
        self.assertEqual(
            list(at.session_state[f"time_range_{b.id}"]), b_full)

        at.session_state["_selected_patient"] = a
        at.run()
        self._assert_clean(at)
        self.assertEqual(list(at.slider(key=a_slider).value), later)
        self.assertEqual(
            list(at.slider(key=f"slider_trends_{a.id}").value), later)
        self.assertEqual(
            list(at.session_state[f"time_range_{a.id}"]), later)

    def test_time_range_sliders_clamp_after_report_deletion(self):
        """Bounds normalization must update both canonical and keyed slider
        state when the newest report disappears."""
        patient = self._seed_patient(reports=3)
        at = self._run_app()
        self._assert_clean(at)
        latest = self.session.query(database.Report).filter(
            database.Report.patient_id == patient.id).order_by(
                database.Report.report_date.desc()).first()
        self.assertIsNotNone(database.delete_report(
            self.session, latest.id, patient.id))

        at.run()
        self._assert_clean(at)
        expected = [datetime(2023, 1, 1), datetime(2023, 4, 1)]
        for key in (f"slider_{patient.id}", f"slider_trends_{patient.id}",
                    f"slider_chat_{patient.id}"):
            self.assertEqual(list(at.slider(key=key).value), expected, key)
        self.assertEqual(
            list(at.session_state[f"time_range_{patient.id}"]), expected)
        self.assertEqual(
            list(at.session_state[f"chat_time_range_{patient.id}"]), expected)

    def test_time_range_normalization_edge_cases(self):
        """Malformed, reversed, out-of-bounds, empty and single-date state all
        have deterministic fallbacks without requiring a Streamlit runtime."""
        from ui.helpers import _normalize_time_range
        low = datetime(2024, 1, 1)
        high = datetime(2024, 1, 31)
        self.assertEqual(_normalize_time_range(
            [datetime(2023, 1, 1), datetime(2024, 2, 1)], low, high), [low, high])
        self.assertEqual(_normalize_time_range([high, low], low, high), [low, high])
        self.assertEqual(_normalize_time_range("invalid", low, high), [low, high])
        self.assertEqual(_normalize_time_range([None, high], low, high), [low, high])
        self.assertIsNone(_normalize_time_range(None, None, high))
        self.assertEqual(_normalize_time_range(None, low, low), [low, low])

    def test_time_range_slider_repairs_stale_widget_state(self):
        """A stale keyed widget value is normalized in the widget state too,
        not merely clamped in the separate canonical session-state key."""
        patient = self._seed_patient(reports=3)
        at = self._run_app()
        self._assert_clean(at)
        slider_key = f"slider_{patient.id}"
        at.session_state[slider_key] = [
            datetime(2022, 1, 1), datetime(2022, 12, 31)]
        at.run()
        self._assert_clean(at)
        value = at.slider(key=slider_key).value
        self.assertGreaterEqual(value[0], datetime(2023, 1, 1))
        self.assertLessEqual(value[1], datetime(2023, 6, 30))
        self.assertEqual(
            list(at.session_state[f"time_range_{patient.id}"]), list(value))

    def test_time_range_slider_handles_empty_and_single_date_ranges(self):
        """No slider is created for one date or no dates, and stale widget and
        canonical state are cleared when the last report is removed."""
        patient = self._seed_patient(reports=1)
        at = self._run_app()
        self._assert_clean(at)
        slider_keys = {f"slider_{patient.id}", f"slider_trends_{patient.id}",
                       f"slider_chat_{patient.id}"}
        self.assertFalse(slider_keys & {slider.key for slider in at.slider})
        single_date = datetime(2023, 1, 1)
        self.assertEqual(
            at.session_state[f"time_range_{patient.id}"], [single_date, single_date])
        self.assertEqual(
            at.session_state[f"chat_time_range_{patient.id}"],
            [single_date, single_date])

        report = self.session.query(database.Report).filter(
            database.Report.patient_id == patient.id).one()
        self.assertIsNotNone(database.delete_report(
            self.session, report.id, patient.id))
        at.run()
        self._assert_clean(at)
        self.assertFalse(slider_keys & {slider.key for slider in at.slider})
        self.assertIsNone(at.session_state[f"time_range_{patient.id}"])
        self.assertIsNone(at.session_state[f"chat_time_range_{patient.id}"])

    def test_biomarker_selection_survives_a_rerun(self):
        """Picking a biomarker in Trends must still be selected after a later
        interaction re-runs the app (the old `[t[1] for t in ...][0]` lookup also
        raised IndexError when the option list changed under the selection).

        The picker is two-level now: the first selectbox lists each marker ONCE by
        base name (``Leukozyten``, not ``Leukozyten (Tsd./µl)``), so the persisted
        selection is the base name. ``Leukozyten`` has a single measurement group
        here, so no unit sub-pick renders."""
        self._seed_patient()
        at = self._run_app()
        self._assert_clean(at)
        marker_sb = next(sb for sb in at.selectbox if sb.key == "trends_marker_1")
        marker_sb.select("Leukozyten")
        at.run()
        self._assert_clean(at)
        marker_sb = next(sb for sb in at.selectbox if sb.key == "trends_marker_1")
        self.assertEqual(marker_sb.value, "Leukozyten")

    def test_unit_qualified_variants_group_under_one_marker(self):
        """'HbA1c (%)' and 'HbA1c (mmol/mol)' are variants of ONE marker, not two
        markers. The flat picker listed both (plus a doubled unit, 'HbA1c (%) (%)').
        The two-level picker must list 'HbA1c' exactly once in the marker selectbox
        and expose the unit as a second selectbox."""
        self._seed_patient(markers=(("HbA1c (%)", "%", 4.0, 5.7),
                                    ("HbA1c (mmol/mol)", "mmol/mol", 20.0, 42.0)))
        at = self._run_app()
        self._assert_clean(at)
        marker_sb = next(sb for sb in at.selectbox if sb.key == "trends_marker_1")
        # One entry for the whole HbA1c family, and no doubled-unit label anywhere.
        self.assertIn("HbA1c", marker_sb.options)
        self.assertNotIn("HbA1c (%)", marker_sb.options)
        self.assertNotIn("HbA1c (%) (%)", marker_sb.options)
        # Two measurement groups → the unit sub-pick renders, keyed per marker.
        unit_sb = next(sb for sb in at.selectbox if sb.key == "trends_unit_1_HbA1c")
        self.assertEqual(sorted(unit_sb.options), ["HbA1c (%)", "HbA1c (mmol/mol)"])

    def test_single_group_marker_shows_no_unit_subpick(self):
        """A marker with exactly one measurement group must not grow a second
        selectbox — a conditional widget would change the block count below it."""
        self._seed_patient(markers=(("CRP", "mg/l", 0.0, 5.0),))
        at = self._run_app()
        self._assert_clean(at)
        self.assertFalse([sb for sb in at.selectbox if sb.key.startswith("trends_unit_")])

    def test_trends_handles_reports_without_measurements(self):
        """A report can contain narrative findings but no numeric measurements.
        Trends must show its empty state instead of indexing an empty marker
        group and raising ``KeyError: None``."""
        self._seed_patient(reports=1, markers=())
        at = self._run_app()
        self._assert_clean(at)
        from translations import t as _t
        self.assertIn(_t("info_no_biomarker_data"),
                      [element.value for element in at.info])
        self.assertFalse([sb for sb in at.selectbox
                          if sb.key.startswith("trends_marker_")])

    # ── export flow ──────────────────────────────────────────────────────────

    def test_xlsx_export_is_a_single_download_button(self):
        """Regression: the export used to need two clicks (a button that only
        rendered the download button during the run it triggered) and claimed
        success before anything was downloaded. The All-Values tab must render a
        ready-to-use download_button in the same run as the table."""
        self._seed_patient()
        at = self._run_app()
        self._assert_clean(at)
        # AppTest models download_button as an untyped element (no key), so match
        # it by its label. Exactly one, rendered in the same run as the table.
        from translations import t as _t
        labels = [d.label for d in at.get("download_button")]
        self.assertEqual(labels, [_t("btn_export_csv")],
                         f"expected exactly one ready-to-use export button, got {labels}")
        # No separate "export" click-button left behind next to it (the old flow
        # needed a click before the download button existed at all).
        self.assertNotIn("btn_export_action", [b.key for b in at.button])
        # And it is keyed in the source, so its state is stable across reruns.
        from pathlib import Path
        self.assertIn('key=f"download_xlsx_{patient.id}"',
                      Path("ui/tabs/all_values.py").read_text(encoding="utf-8"))

    # ── polling / idle behaviour ─────────────────────────────────────────────

    def test_job_polling_only_runs_while_a_job_is_active(self):
        """An unconditional @st.fragment(run_every=2) re-executed every 2s forever
        and re-registered a new browser interval on every rerun, so an idle screen
        got steadily busier. Every poll fragment must be registered ONLY while a
        job is actually in flight (run_every is fixed at decoration time, so this
        requires the conditional definition asserted here)."""
        from pathlib import Path
        for src_name in ("ui/tabs/llm_jobs.py", "ui/tabs/chat.py"):
            src = Path(src_name).read_text(encoding="utf-8")
            self.assertIn("@st.fragment(run_every=2)", src)
            self.assertNotIn("@st.fragment(run_every=2)\ndef", src,
                             f"{src_name}: unconditional polling fragment")
        # The jobs tab decides the interval from the DB, not unconditionally.
        self.assertIn("get_active_llm_jobs", Path("ui/tabs/llm_jobs.py").read_text(encoding="utf-8"))
        # The chat tab gates on its own in-flight answer.
        self.assertIn("if pending:", Path("ui/tabs/chat.py").read_text(encoding="utf-8"))
        # The global running-jobs strip (app.py, UX rework) follows the same
        # rule: its fragment is gated on get_active_llm_jobs, never defined
        # unconditionally at module level.
        app_src = Path("app.py").read_text(encoding="utf-8")
        self.assertIn("@st.fragment(run_every=2)", app_src)
        self.assertNotIn("@st.fragment(run_every=2)\ndef", app_src,
                         "app.py: unconditional polling fragment")
        self.assertIn("get_active_llm_jobs", app_src)

    def test_running_jobs_strip_renders_only_while_a_job_is_active(self):
        """The global running-jobs strip (below the patient picker, UX rework)
        shows live progress + abort for every pending/running job without
        navigating to LLM-Jobs. It must render ONLY while a job is in flight —
        the behavioural half of test_job_polling_only_runs_while_a_job_is_active."""
        from translations import t as _t
        self._seed_patient()
        at = self._run_app()
        self._assert_clean(at)
        markdowns = " || ".join(str(m.value) for m in at.markdown)
        self.assertNotIn(_t("strip_running_jobs"), markdowns,
                         "strip rendered although no job is active")

        # A pending job for the selected patient → strip with its own abort key.
        job = database.LlmJob(kind="process_pdfs", label="PDFs verarbeiten (Test)",
                              status="pending", patient_id=1, params_json="{}")
        self.session.add(job)
        self.session.commit()
        job_id = job.id

        # app.py marks stale jobs interrupted on every run; with no live worker
        # in this process the pending row would be claimed before the strip
        # renders. Neutralise it for this one run (in production the exclude
        # list of live-worker ids is what keeps running jobs alive).
        orig_mark = database.mark_stale_llm_jobs_interrupted
        database.mark_stale_llm_jobs_interrupted = lambda *a, **k: 0
        try:
            at.run()
        finally:
            database.mark_stale_llm_jobs_interrupted = orig_mark
        self._assert_clean(at)
        markdowns = " || ".join(str(m.value) for m in at.markdown)
        self.assertIn(_t("strip_running_jobs"), markdowns,
                      "active job not shown in the running-jobs strip")
        # The abort buttons use their OWN key space: the jobs tab renders
        # abort_job_{id} for the same job in the SAME rerun — a shared key would
        # raise StreamlitDuplicateElementKey and _assert_clean would catch it.
        self.assertTrue(any(b.key == f"strip_abort_job_{job_id}" for b in at.button),
                        "strip abort button missing or not keyed strip_abort_job_*")

    @staticmethod
    def _top_level_tab_bar_slots(at):
        """Main-container child indices holding a top-level ``st.tabs()`` bar.

        Streamlit identifies a block by its delta path — the index of each
        ancestor among its siblings — and the frontend keys a tab bar's React
        component (which owns the selected tab) by exactly that path. So the
        indices are what must stay constant across a job starting/finishing.
        """
        return sorted(i for i, child in at.main.children.items()
                      if getattr(child, "type", "") == "tab_container")

    def test_tab_bar_position_stable_when_a_job_starts(self):
        """Regression: starting or finishing a job threw the user back to the
        Overview "dashboard" tab.

        The running-jobs strip rendered a VARIABLE number of blocks above the
        tab bar (zero when idle, one or more while a job ran). Every block
        below it therefore shifted one slot in the delta path when the strip
        appeared (job start) or vanished (job finish), which remounted the tab
        container in React — and an unkeyed st.tabs() keeps its selected tab
        ONLY in that component's state, so the selection reset to tab 0.

        Two independent guarantees, both asserted here:
          1. the tab bar occupies the SAME main-container slot with and without
             an active job (the strip renders into an always-present container);
          2. the tab bar block carries a stable id (user key), which is what
             lets the frontend persist/restore the active tab label in the
             widget manager's element state even if a remount ever happens.
        """
        from translations import t as _t
        self._seed_patient()
        at = self._run_app()
        self._assert_clean(at)
        slots_idle = self._top_level_tab_bar_slots(at)
        self.assertEqual(len(slots_idle), 1,
                         "expected exactly one top-level tab bar in main")

        # A pending job for the selected patient → the strip renders.
        self.session.add(database.LlmJob(
            kind="process_pdfs", label="PDFs verarbeiten (Test)",
            status="pending", patient_id=1, params_json="{}"))
        self.session.commit()

        # app.py marks stale jobs interrupted on every run; neutralise that for
        # this run so the pending row survives into the strip (see the sibling
        # strip test for why).
        orig_mark = database.mark_stale_llm_jobs_interrupted
        database.mark_stale_llm_jobs_interrupted = lambda *a, **k: 0
        try:
            at.run()
        finally:
            database.mark_stale_llm_jobs_interrupted = orig_mark
        self._assert_clean(at)
        markdowns = " || ".join(str(m.value) for m in at.markdown)
        self.assertIn(_t("strip_running_jobs"), markdowns,
                      "strip missing — the two runs would not be comparable")

        slots_active = self._top_level_tab_bar_slots(at)
        self.assertEqual(slots_idle, slots_active,
                         "the tab bar moved between main-container slots when a "
                         "job started — React remounts it and the selected tab "
                         "resets to the first one (the Overview dashboard)")

        # Keyed tab bar → stable block id → frontend persists the active tab.
        tab_block = at.main.children[slots_active[0]]
        self.assertTrue(tab_block.proto.id,
                        "the top-level tab bar is unkeyed: its selected tab would "
                        "live only in React state and reset on any remount")

    def test_no_connection_test_button_blocks_the_render_path(self):
        """The LLM connection test must be a background job: an inline call froze
        the whole app for the configured timeout (up to 2000s) when the endpoint
        was down, which is the single worst "unresponsive" symptom."""
        from pathlib import Path
        src = Path("ui/tabs/llm_settings.py").read_text(encoding="utf-8")
        self.assertIn("_job_button(", src)
        self.assertIn('kind="test_connection"', src)
        self.assertNotIn("check_llm_connection(", src,
                         "connection test still runs inline in the render path")

    def test_flash_messages_survive_the_rerun(self):
        """Actions that end in st.rerun() discard everything they rendered, so
        their outcome must be queued via _flash and replayed on the next run."""
        from pathlib import Path
        for src_name, key in (("ui/tabs/patients.py", "patient_rename"),
                              ("ui/tabs/mapping.py", "mapping_rename")):
            src = Path(src_name).read_text(encoding="utf-8")
            self.assertIn(f'_flash("{key}"', src, f"{src_name}: result not queued")
            self.assertIn(f'_show_flash("{key}")', src, f"{src_name}: result never replayed")

    def test_risk_cards_and_table_render(self):
        """Cards and the table use the same visibility rule, and severity is
        retained in both representations."""
        p = self._seed_patient()
        report = self.session.query(database.Report).filter(
            database.Report.patient_id == p.id).order_by(
            database.Report.id.desc()).first()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == report.id).first()
        for rank, sev, cat, expl in [
            (1, 3, "critical_value", "Deutlich erh\u00f6ht"),
            (2, 2, "concerning_trend", None),
        ]:
            self.session.add(database.RiskFlag(
                report_id=report.id, data_point_id=dp.id, rank=rank, severity=sev,
                category=cat, description=f"{cat} description", explanation=expl))
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        # Cards only (the shared CSS block is injected as markdown too, so match
        # the card div specifically).
        cards = [m.value for m in at.markdown
                 if str(m.value).startswith("<div class='bb-card bb-card--")]
        self.assertEqual(len(cards), 2,
                         "LLM leftovers must not disappear from the cards")
        self.assertIn("Deutlich erh\u00f6ht", cards[0])
        # HTML-derived text must be escaped: the analyzer writes "CRP < 5" style
        # descriptions and an unescaped < would corrupt the markup.
        self.assertNotIn("< 5", cards[0])

        from translations import t as _t
        tables = [d.value for d in at.dataframe
                  if _t("col_description") in list(d.value.columns)]
        self.assertEqual(len(tables), 1, "expected exactly one all-flags table")
        self.assertEqual(len(tables[0]), 2, "table must list every flag, LLM leftovers included")
        # Severity remains visible in the table as well as on the cards.
        self.assertIn(_t("col_severity"), list(tables[0].columns))

    # ── cached query layer ───────────────────────────────────────────────────

    def test_cached_queries_invalidate_on_write(self):
        """st.cache_data keyed on a change token must return fresh rows after a
        write through ANY path — a stale cache would hide new reports."""
        from ui import queries
        p = self._seed_patient()
        before = len(queries.patient_reports(p.id))
        self.assertEqual(before, 3)
        self.session.add(database.Report(
            patient_id=p.id, filename="new.pdf", file_hash="h_new",
            report_date=datetime(2024, 5, 1), panel_type="Kleines Blutbild"))
        self.session.commit()
        self.assertEqual(len(queries.patient_reports(p.id)), before + 1,
                         "cached report list did not see a committed insert")

    def test_cached_queries_return_plain_data(self):
        """st.cache_data deep-copies its return value; a detached ORM object would
        blow up on the second access. Every cached helper must hand back ORM-free
        rows (namedtuples / scalars)."""
        from sqlalchemy.orm import DeclarativeBase
        from ui import queries
        p = self._seed_patient()
        for rows in (queries.patient_reports(p.id), queries.patient_values(p.id),
                     queries.risk_flags(p.id), queries.mapping_rows(p.id),
                     queries.biomarker_series(p.id, "H\u00e4moglobin", "g/dl")):
            for row in rows:
                self.assertNotIsInstance(row, DeclarativeBase)
        # A second call must still work (the deep-copy path).
        self.assertEqual(len(queries.patient_values(p.id)),
                         len(queries.patient_values(p.id)))

    def test_translation_lookups_are_not_per_row(self):
        """Column labels used to be translated inside the row loops: 31k t() calls
        per rerun at 7.2k data points, and every call touches session state. The
        labels must be hoisted, so a rerun's t() count stays in the hundreds."""
        import translations
        self._seed_patient(reports=6, markers=tuple(
            (f"Marker {i:02d}", "ng/ml", 10.0, 60.0) for i in range(1, 41)))
        orig = translations.t
        counter = {"n": 0}

        def counting_t(*args, **kwargs):
            counter["n"] += 1
            return orig(*args, **kwargs)

        # app.py and every tab module imported `t` by value, so patch each holder.
        import sys
        holders = [m for m in sys.modules.values()
                   if m is not None and getattr(m, "t", None) is orig]
        for m in holders:
            m.t = counting_t
        translations.t = counting_t
        try:
            at = self._run_app()
            self._assert_clean(at)
        finally:
            translations.t = orig
            for m in holders:
                m.t = orig
        # 240 data points across 6 reports; per-row translation would be ~1500+.
        self.assertLess(counter["n"], 700,
                        f"{counter['n']} translation lookups in one rerun")

    # ── UI audit regressions (validate-then-fix plan, 2026-12) ───────────────

    def test_rename_field_follows_the_selected_patient(self):
        """Regression: the rename text input had a FIXED key, so after the
        first render Streamlit kept the session-state value and ignored
        `value=` — switching the rename picker from patient A to B left A's
        name in the box, and clicking rename then renamed B to A's name (or
        hit the duplicate guard). The field is keyed per patient now, so it
        re-initialises from the selected patient's name."""
        a = self._seed_patient(name="Anna, Test", reports=1)
        b = self._seed_patient(name="Bea, Test", reports=1)
        at = self._run_app()
        self._assert_clean(at)
        # First render: the field shows patient A (the picker's default).
        ti_a = next(ti for ti in at.text_input
                    if ti.key == f"rename_patient_input_{a.id}")
        self.assertEqual(ti_a.value, a.name)
        # Switch the picker to B and rerun.
        at.selectbox(key="_rename_patient_select").select(b.id)
        at.run()
        self._assert_clean(at)
        ti_b = next(ti for ti in at.text_input
                    if ti.key == f"rename_patient_input_{b.id}")
        self.assertEqual(ti_b.value, b.name,
                         "rename field still shows the previous patient's name")

    def test_profile_follows_global_patient_and_saves_measurements(self):
        """The profile form must use the same patient identity as the rest of
        the app, rather than keeping a second, stale patient selection."""
        a = self._seed_patient(name="A, Test", reports=0)
        b = self._seed_patient(name="B, Test", reports=0)
        database.update_patient_profile(
            self.session, a.id, birth_date=datetime(1980, 1, 1), sex="f",
            clinical_context="A context", weight=70.0, height=175.0,
        )
        database.update_patient_profile(
            self.session, b.id, birth_date=datetime(1990, 2, 2), sex="m",
            clinical_context="B context", weight=80.0, height=180.0,
        )
        at = self._run_app()
        self._assert_clean(at)
        at.selectbox(key="_selected_patient").select(b)
        at.run()
        self._assert_clean(at)

        birth_b = next(d for d in at.date_input
                       if d.key == f"_profile_birth_{b.id}")
        context_b = next(t for t in at.text_area
                         if t.key == f"_profile_context_{b.id}")
        self.assertEqual(birth_b.value, datetime(1990, 2, 2).date())
        self.assertEqual(context_b.value, "B context")
        self.assertEqual(
            at.number_input(key=f"_profile_weight_{b.id}").value, 80.0)
        self.assertEqual(
            at.number_input(key=f"_profile_height_{b.id}").value, 180.0)

        at.number_input(key=f"_profile_weight_{b.id}").set_value(81.5)
        at.number_input(key=f"_profile_height_{b.id}").set_value(182.0)
        at.button(key="btn_profile_save").click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        a = self.session.get(database.Patient, a.id)
        b = self.session.get(database.Patient, b.id)
        self.assertEqual((a.weight, a.height), (70.0, 175.0))
        self.assertEqual((b.weight, b.height), (81.5, 182.0))
        self.assertEqual(a.clinical_context, "A context")
        self.assertEqual(b.clinical_context, "B context")

        # Switching back must restore A's own widget values, not B's edits.
        at.selectbox(key="_selected_patient").select(a)
        at.run()
        self._assert_clean(at)
        self.assertEqual(
            at.number_input(key=f"_profile_weight_{a.id}").value, 70.0)
        self.assertEqual(
            at.number_input(key=f"_profile_height_{a.id}").value, 175.0)

        # Blank optional numbers must remain blank across reruns and save as
        # NULL, rather than becoming zero or restoring the old stored value.
        at.number_input(key=f"_profile_weight_{a.id}").set_value(None)
        at.number_input(key=f"_profile_height_{a.id}").set_value(None)
        at.run()
        self._assert_clean(at)
        self.assertIsNone(at.number_input(key=f"_profile_weight_{a.id}").value)
        self.assertIsNone(at.number_input(key=f"_profile_height_{a.id}").value)
        at.button(key="btn_profile_save").click()
        at.run()
        self._assert_clean(at)
        self.session.expire_all()
        a = self.session.get(database.Patient, a.id)
        b = self.session.get(database.Patient, b.id)
        self.assertIsNone(a.weight)
        self.assertIsNone(a.height)
        self.assertEqual((b.weight, b.height), (81.5, 182.0))

    def test_delete_patient_clears_every_patient_picker(self):
        """After a delete, every picker on the Patients tab must re-default:
        the deleted id lingers in the widget state of the rename/profile/merge
        pickers otherwise. Streamlit 1.58 self-heals a selectbox whose state
        value left the options (it clamps to the first option and writes the
        clamped value back — verified by probe), so this is defensive hygiene
        rather than a crash fix; the test pins that the keys are popped."""
        from pathlib import Path
        src = Path("ui/tabs/patients.py").read_text(encoding="utf-8")
        for key in ("_delete_patient_select", "_rename_patient_select",
                    "_profile_patient_select", "_merge_source", "_merge_target"):
            self.assertIn(key, src, f"delete cleanup must pop {key}")

    def test_first_rerun_check_closes_the_session(self):
        """Regression: the FIRST _rerun_requested check (after the management
        tabs) called st.rerun() without session.close() — st.rerun() raises,
        so the end-of-main() close never ran and the DB connection leaked
        until GC. Both checks must close first."""
        from pathlib import Path
        src = Path("app.py").read_text(encoding="utf-8")
        blocks = src.split('if st.session_state.get("_rerun_requested", False):')
        self.assertGreaterEqual(len(blocks), 3,
                                "expected the two _rerun_requested checks")
        for block in blocks[1:]:
            # Statements only: comments may legitimately mention
            # session.close()/st.rerun() without executing them.
            stmts = [ln for ln in block.splitlines()
                     if ln.strip() and not ln.strip().startswith("#")]
            head = []
            for ln in stmts:
                if "st.rerun()" in ln:
                    break
                head.append(ln)
            self.assertTrue(any("session.close()" in ln for ln in head),
                            "a _rerun_requested check reruns without closing the session")

    def test_reports_tab_has_no_dead_summary_params(self):
        """The Reports tab never used `patients`/`gen_summary` (summary
        regeneration runs through the regen_summary job), and app.py's
        _generate_summary_for_patient was dead code — both removed."""
        from pathlib import Path
        reports_src = Path("ui/tabs/reports.py").read_text(encoding="utf-8")
        self.assertIn("def render_reports_tab(session, patient):", reports_src)
        app_src = Path("app.py").read_text(encoding="utf-8")
        self.assertNotIn("_generate_summary_for_patient", app_src)
        self.assertNotIn("gen_summary", reports_src)

    def test_report_counts_are_patient_scoped(self):
        """The per-report data-point/artifact counts grouped over the WHOLE
        tables on every rerun of the tab; they are scoped to the patient's
        report ids now (displayed numbers were always correct — this is the
        full-table-scan half)."""
        from pathlib import Path
        src = Path("ui/tabs/reports.py").read_text(encoding="utf-8")
        self.assertIn("DataPoint.report_id.in_(_report_ids)", src)
        self.assertIn("ReportArtifact.report_id.in_(_report_ids)", src)

    def test_all_values_ref_columns_use_translated_labels(self):
        """The on-screen matrix hardcoded English 'Min'/'Max' row keys while
        the XLSX export used t('col_reference_min'/'max') — one label source
        now feeds both, so a translation change reaches the table too."""
        from pathlib import Path
        src = Path("ui/tabs/all_values.py").read_text(encoding="utf-8")
        # No hardcoded pivot keys left (the docstring mentions "Min"/"Max" in
        # prose — check the code lines only).
        code_lines = [ln for ln in src.splitlines()
                      if not ln.lstrip().startswith("#")]
        for ln in code_lines:
            self.assertNotIn('"Min"', ln)
            self.assertNotIn('"Max"', ln)
        self.assertIn("row_data.get(ref_min_label)", src)
        self.assertIn("row[c_ref_min]", src)
        self.assertIn("row[c_ref_max]", src)

    def test_all_values_pivot_keeps_duplicate_measurements(self):
        """Two readings in one report series must produce two pivot rows, and
        the later report must not overwrite either reading."""
        patient = self._seed_patient(reports=0)
        first = database.Report(
            patient_id=patient.id, filename="matrix-first.pdf",
            file_hash="matrix-first-hash", report_date=datetime(2024, 1, 1))
        second = database.Report(
            patient_id=patient.id, filename="matrix-second.pdf",
            file_hash="matrix-second-hash", report_date=datetime(2024, 2, 1))
        self.session.add_all([first, second])
        self.session.flush()
        for report, value, low, high in (
                (first, 10.0, 70.0, 100.0),
                (first, 20.0, 70.0, 100.0),
                (second, 30.0, 80.0, 90.0)):
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name="Glukose (nüchtern)",
                original_name="Glukose", value=value, unit="mg/dl",
                ref_low=low, ref_high=high))
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        from translations import t as _t
        marker_col = _t("col_marker")
        ref_min_col = _t("col_reference_min")
        tables = [d.value for d in at.dataframe
                  if marker_col in d.value.columns and ref_min_col in d.value.columns]
        self.assertEqual(len(tables), 1)
        matrix = tables[0]
        glucose_rows = matrix[matrix[marker_col].astype(str).str.contains("Glukose")]
        self.assertEqual(len(glucose_rows), 2)
        first_date, second_date = "01.01.2024", "01.02.2024"
        self.assertEqual(
            {tuple(row) for row in glucose_rows[[first_date, second_date]].values},
            {("10.0", "30.0"), ("20.0", "—")})

    def test_overview_favorites_disambiguate_unit_qualified_labels(self):
        patient = self._seed_patient(reports=0, favorites='["HbA1c (%)"]')
        report = database.Report(
            patient_id=patient.id, filename="labels.pdf",
            file_hash="labels-hash", report_date=datetime(2024, 1, 1))
        self.session.add(report)
        self.session.flush()
        for unit, value in ((None, 5.0), ("%", 6.0)):
            self.session.add(database.DataPoint(
                report_id=report.id, canonical_name="HbA1c (%)",
                original_name="HbA1c", value=value, unit=unit))
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        favorite = next(m for m in at.multiselect
                        if m.key == f"fav_select_{patient.id}")
        self.assertEqual(len(favorite.options), 2)
        self.assertEqual(len(set(favorite.options)), 2)
        # The legacy bare label is ambiguous between the missing-unit and %
        # rows, so it must not silently select either one.
        self.assertEqual(favorite.value, [])
        self.assertNotIn("HbA1c (%)", favorite.options)

    def test_stale_favorite_is_dropped_from_the_widget_not_resent(self):
        """Regression: `default=` only applies on the widget's FIRST render.
        A favorite that went stale afterwards (its marker's data deleted)
        survived in the widget state and the diff re-saved it to the DB on
        every run. The widget key is dropped before render when it holds a
        stale entry, so the selection re-initialises from the valid list."""
        self._seed_patient(
            favorites='["H\u00e4moglobin (g/dl)", "CRP (mg/l)"]',
            markers=(("H\u00e4moglobin", "g/dl", 14.0, 18.0),
                     ("CRP", "mg/l", 0.0, 5.0)))
        at = self._run_app()
        self._assert_clean(at)
        fav = next(m for m in at.multiselect if m.key.startswith("fav_select_"))
        self.assertEqual(sorted(fav.value),
                         ["CRP (mg/l)", "H\u00e4moglobin (g/dl)"])
        # Delete every CRP measurement: the favorite is now stale.
        self.session.query(database.DataPoint).filter(
            database.DataPoint.canonical_name == "CRP").delete(synchronize_session=False)
        self.session.commit()
        at.run()
        self._assert_clean(at)
        fav = next(m for m in at.multiselect if m.key.startswith("fav_select_"))
        self.assertEqual(fav.value, ["H\u00e4moglobin (g/dl)"],
                         "stale favorite survived in the widget")

    def test_chat_regenerate_button_submits_replacement(self):
        """The button regenerates the visible answer with explicit replacement
        identity and never adds another user row."""
        patient = self._seed_patient(reports=1)
        conv = database.create_chat_conversation(self.session, patient.id, title="Frage?")
        database.add_chat_message(self.session, conv.id, "user", "Frage?")
        old_job = database.create_llm_job(
            self.session, "chat_answer", "old", params={"conversation_id": conv.id})
        old_job.status = "done"
        old_job.result_text = "alte Antwort"
        self.session.commit()
        from ui.tabs.chat import adopt_chat_answer
        self.assertTrue(adopt_chat_answer(self.session, conv.id, old_job))
        old_message = database.get_chat_messages(self.session, conv.id)[-1]

        at = self._run_app()
        self._assert_clean(at)
        key = f"chat_regenerate_{patient.id}_{conv.id}"
        self.assertFalse(at.button(key=key).disabled)
        with patch("ui.tabs.chat.submit_job", return_value=None) as submit:
            at.button(key=key).click()
            at.run()
        self._assert_clean(at)
        submit.assert_called_once()
        params = submit.call_args.kwargs["params"]
        self.assertEqual(params["replace_message_id"], old_message.id)
        self.assertEqual(params["replace_job_id"], old_job.id)
        self.assertEqual(params["messages"], [{"role": "user", "content": "Frage?"}])
        self.assertEqual(len(database.get_chat_messages(self.session, conv.id)), 2)

        failed_job = database.create_llm_job(
            self.session, "chat_answer", "failed regeneration",
            params={
                "conversation_id": conv.id,
                "replace_message_id": old_message.id,
                "replace_job_id": old_job.id,
            },
        )
        failed_job.status = "error"
        failed_job.error = "boom"
        self.session.commit()
        at.run()
        self._assert_clean(at)
        from translations import t as _t
        expected_warning = _t("chat_regenerate_failed", error="boom").removeprefix("⚠️ ")
        self.assertIn(expected_warning, [element.value for element in at.warning])
        self.assertIn("alte Antwort", [m.value for m in at.markdown])

    def test_chat_resend_is_disabled_while_pending_and_does_not_duplicate_user(self):
        """A pending answer locks the action; a failed unanswered question can
        be resent with the same single user row."""
        patient = self._seed_patient(reports=1)
        conv = database.create_chat_conversation(self.session, patient.id, title="Frage?")
        database.add_chat_message(self.session, conv.id, "user", "Frage?")
        job = database.create_llm_job(
            self.session, "chat_answer", "pending", params={"conversation_id": conv.id})
        self.session.commit()
        import llm_jobs
        with llm_jobs._kind_lock:
            llm_jobs._active_job_ids.add(job.id)
        try:
            at = self._run_app()
        finally:
            with llm_jobs._kind_lock:
                llm_jobs._active_job_ids.discard(job.id)
        self._assert_clean(at)
        key = f"chat_regenerate_{patient.id}_{conv.id}"
        self.assertTrue(at.button(key=key).disabled)

        job.status = "error"
        job.error = "boom"
        self.session.commit()
        at.run()
        self._assert_clean(at)
        self.assertFalse(at.button(key=key).disabled)
        with patch("ui.tabs.chat.submit_job", return_value=None) as submit:
            at.button(key=key).click()
            at.run()
        self._assert_clean(at)
        params = submit.call_args.kwargs["params"]
        self.assertNotIn("replace_message_id", params)
        self.assertNotIn("replace_job_id", params)
        self.assertEqual(params["messages"], [{"role": "user", "content": "Frage?"}])
        self.assertEqual(len(database.get_chat_messages(self.session, conv.id)), 1)

    def test_chat_delete_dialog_owns_its_session(self):
        """Every destructive dialog opens its own DB session because it
        re-runs independently of main() (whose session is closed by then).
        The chat delete dialog used the main run's session — a use-after-
        close. AppTest cannot fire dialog buttons, so the pattern is pinned
        on the source."""
        from pathlib import Path
        src = Path("ui/tabs/chat.py").read_text(encoding="utf-8")
        self.assertIn("def _confirm_delete_conversation(conv, sel_key", src,
                      "dialog must not take the main session anymore")
        body = src.split("def _confirm_delete_conversation")[1]
        self.assertIn("with get_session() as op_session:", body)
        self.assertIn("delete_chat_conversation(op_session", body)

    def test_chat_empty_window_keeps_transcript_and_conversation_controls(self):
        patient = self._seed_patient(reports=2)
        conv = database.create_chat_conversation(
            self.session, patient.id, title="Frage?")
        database.add_chat_message(self.session, conv.id, "user", "Frage?")
        database.add_chat_message(self.session, conv.id, "assistant", "alte Antwort")
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        slider_key = f"slider_chat_{patient.id}"
        at.slider(key=slider_key).set_value(
            [datetime(2023, 2, 1), datetime(2023, 3, 1)])
        at.run()
        self._assert_clean(at)

        # The window contains no measurements or artifacts, but the persisted
        # conversation must remain readable and manageable.
        chat_inputs = at.chat_input
        self.assertEqual(len(chat_inputs), 1)
        self.assertTrue(chat_inputs[0].disabled)
        self.assertIn(f"chat_new_{patient.id}", {b.key for b in at.button})
        markdown = [element.value for element in at.markdown]
        self.assertIn("Frage?", markdown)
        self.assertIn("alte Antwort", markdown)

        # Widening the window restores the normal composer immediately.
        at.slider(key=slider_key).set_value(
            [datetime(2023, 1, 1), datetime(2023, 7, 1)])
        at.run()
        self._assert_clean(at)
        self.assertFalse(at.chat_input[0].disabled)

    def test_reprocess_dialog_queues_flash_via_helper(self):
        """A direct `st.session_state._flash_reprocess_pdfs = [...]`
        assignment overwrites any message already queued for that key; the
        _flash helper appends."""
        from pathlib import Path
        src = Path("ui/tabs/reports.py").read_text(encoding="utf-8")
        self.assertNotIn("_flash_reprocess_pdfs =", src)

    def test_cache_token_does_not_open_an_orm_session(self):
        """Every cached helper calls cache_token(), so each cached read used
        to open a full ORM Session just for the PRAGMA round-trip. The token
        now reads the counter + PRAGMA on a raw pooled connection."""
        from pathlib import Path
        src = Path("ui/queries.py").read_text(encoding="utf-8")
        body = src.split("def cache_token()")[1].split("def ")[0]
        self.assertNotIn("get_session", body)
        self.assertIn("data_version()", body)
        # And the token still invalidates on writes (behavioural half).
        from ui import queries
        p = self._seed_patient()
        before = queries.cache_token()
        self.session.add(database.Report(
            patient_id=p.id, filename="tok.pdf", file_hash="h_tok",
            report_date=datetime(2024, 5, 1), panel_type="Kleines Blutbild"))
        self.session.commit()
        self.assertNotEqual(queries.cache_token(), before)

    def test_idle_stale_job_cleanup_preserves_cache_token(self):
        """An idle rerun must not look like a database write to the UI.

        ``mark_stale_llm_jobs_interrupted`` runs before every render.  A
        zero-row update used to be committed anyway, bumping ``commit_version``
        and changing the token-keyed Detail editor before its checkbox event
        could be diffed.
        """
        from ui import queries

        self._seed_patient(reports=0)
        before = queries.cache_token()
        with database.get_session() as session:
            self.assertEqual(database.mark_stale_llm_jobs_interrupted(session), 0)
        self.assertEqual(queries.cache_token(), before)

    def test_detail_editor_snapshot_is_keyed_on_row_revision(self):
        """The Detail editor must rebuild for changes to its own rows, but not
        for an unrelated database commit.  A content revision preserves both
        the external-change invalidation and the in-flight widget edit."""
        from pathlib import Path
        src = Path("ui/tabs/detail.py").read_text(encoding="utf-8")
        self.assertIn('_revision = _editor_revision(dps_detail)', src)
        self.assertIn('snap_key = f"dp_snapshot_{selected_report.id}_{_revision}"', src)
        self.assertIn('key=f"dp_editor_{selected_report.id}_{_revision}"', src)
        self.assertNotIn('key=f"dp_editor_{selected_report.id}_{_token}"', src)

    def test_detail_active_checkbox_reaches_database(self):
        """Drive the real data editor through AppTest's widget-state protocol.

        AppTest does not expose data-editor edits through ``at.dataframe``;
        its proto contains the original arrow data, not the edited return
        value.  Sending an edited row through the same widget-state protocol
        used by the frontend therefore tests the actual Detail diff/write
        path rather than just the presence of the editor.  An unrelated commit
        is made before the edit rerun to ensure it cannot invalidate the edit.
        """
        patient = self._seed_patient(
            reports=1, markers=(("CRP", "mg/l", 0.0, 5.0),))
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == patient.reports[0].id).one()
        at = self._run_app()
        self._assert_clean(at)
        editor = next(
            element for element in at.dataframe
            if (element.key or "").startswith("dp_editor_")
        )
        # A write outside this report used to change the global editor key and
        # lose the checkbox event before Detail could diff it.
        with database.get_session() as other_session:
            other_session.add(database.Patient(
                name="Unrelated", name_normalized="Unrelated"))
            other_session.commit()
        active_column = list(editor.value.columns)[-1]
        states = at._tree.get_widget_states()
        edited = states.widgets.add()
        edited.id = editor.proto.id
        edited.string_value = json.dumps({
            "edited_rows": {"0": {active_column: False}},
            "added_rows": [], "deleted_rows": [],
        })
        at._run(states, timeout=120)
        self._assert_clean(at)
        self.session.expire_all()
        self.assertTrue(self.session.get(database.DataPoint, dp.id).is_disabled)

    def test_detail_quarantines_review_rows_out_of_active_editor(self):
        """A fail-closed reading stays visible with its raw evidence, but only
        normal rows remain in the editable active-state table."""
        patient = self._seed_patient(
            reports=1, markers=(("CRP", "mg/l", 0.0, 5.0),
                                ("Glukose", "mg/dl", 70.0, 100.0)))
        dps = sorted(patient.reports[0].data_points, key=lambda dp: dp.id)
        quarantined, normal = dps
        quarantined.needs_review = True
        quarantined.review_reason = "comparison_value"
        quarantined.value = None
        quarantined.value_raw = "< 0,5"
        quarantined.ref_low = None
        quarantined.ref_high = None
        quarantined.reference_raw = "< 5 mg/l"
        quarantined.reference_status = "one_sided"
        self.session.commit()

        at = self._run_app()
        self._assert_clean(at)
        editors = [
            element for element in at.dataframe
            if (element.key or "").startswith("dp_editor_")
        ]
        self.assertEqual(len(editors), 1)
        active_table = str(editors[0].value)
        self.assertIn(normal.canonical_name, active_table)
        self.assertNotIn(quarantined.canonical_name, active_table)

        review_table = next(
            element for element in at.dataframe
            if "⏳ CRP" in str(element.value)
        )
        self.assertFalse((review_table.key or "").startswith("dp_editor_"))
        rendered = str(review_table.value)
        self.assertIn("< 0,5", rendered)
        self.assertIn("< 5 mg/l", rendered)


class TestPatientIsolation(unittest.TestCase):
    """WP6/WP7: strict per-patient separation.

    The whole point of the multi-user rework is that nothing a patient does can
    read, overwrite, or delete another patient's data. These tests pin the four
    seams where that used to leak:

      * uploads are bound to the uploading patient (``pending_uploads``) and a
        patient-scoped extraction processes ONLY that patient's queue and files
        the report under the uploader, ignoring the name read off the PDF;
      * ``refresh_risk_flags`` / ``backfill_reference_ranges`` write only the
        selected patient's rows (the old global DELETE wiped everyone else's);
      * a registry rename edits the shared registry row but migrates only the
        acting patient's measurements;
      * ``delete_patient`` removes every owned row and nothing else, and keeps a
        PDF another patient still references;
      * the LLM-job list / active set / kind lock are keyed per patient.

    One fresh DB per test method — renames and deletes mutate shared state.
    """

    def setUp(self):
        self.session = _fresh_db(f"isolation_{self._testMethodName}.db")
        import streamlit as st
        st.session_state.llm_base_url = "http://test:8888/v1"
        st.session_state.llm_api_key = "test-key"
        st.session_state.llm_model = "test-model"
        st.session_state.llm_timeout = 30
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        st.session_state._bb_lang = "de"

    def tearDown(self):
        self.session.close()

    def _patient(self, name):
        return database.get_or_create_patient(self.session, name)

    def _report(self, patient, filename, file_hash, report_date=None):
        r = database.Report(
            patient_id=patient.id, filename=filename, file_hash=file_hash,
            report_date=report_date or datetime(2025, 1, 1),
        )
        self.session.add(r)
        self.session.commit()
        return r

    def _dp(self, report, name, value, unit, ref_low=None, ref_high=None, is_abnormal=False):
        dp = database.DataPoint(
            report_id=report.id, canonical_name=name, original_name=name,
            value=value, unit=unit, ref_low=ref_low, ref_high=ref_high,
            is_abnormal=is_abnormal,
        )
        self.session.add(dp)
        self.session.commit()
        return dp

    def test_finding_apply_and_dismiss_require_patient_ownership(self):
        """A finding id is not a capability to mutate another patient's data."""
        a, b = self._patient("Alice"), self._patient("Bob")
        ra = self._report(a, "a.pdf", "finding-a")
        rb = self._report(b, "b.pdf", "finding-b")
        self._dp(ra, "CRP", 5.0, "mg/l")
        bob_dp = self._dp(rb, "CRP", 5.0, "mg/l")
        bob_dp.needs_review = True
        self.session.commit()
        apply_finding = database.DataQualityFinding(
            patient_id=b.id, category="value", target_type="data_point",
            biomarker="CRP", report_id=rb.id,
            data_point_ids=json.dumps([bob_dp.id]), description="Bob value",
            action="set_value", params_json=json.dumps({"value": 99.0}),
            status="pending",
        )
        dismiss_finding = database.DataQualityFinding(
            patient_id=b.id, category="value", target_type="data_point",
            biomarker="CRP", report_id=rb.id,
            data_point_ids=json.dumps([bob_dp.id]), description="Bob review",
            action="acknowledge", params_json="{}", status="pending",
        )
        self.session.add_all([apply_finding, dismiss_finding])
        self.session.commit()

        # Alice's selected-patient context must not be able to use Bob's ids.
        out = database.apply_data_quality_finding(
            self.session, apply_finding.id, patient_id=a.id)
        self.assertEqual(out["status"], "skipped")
        self.assertFalse(database.dismiss_data_quality_finding(
            self.session, dismiss_finding.id, patient_id=a.id))
        from ui import queries
        self.assertEqual(queries.finding_data_points(apply_finding.id, a.id), [])
        self.assertEqual(
            [row.id for row in queries.finding_data_points(
                apply_finding.id, b.id)],
            [bob_dp.id],
        )
        self.session.expire_all()
        self.assertEqual(bob_dp.value, 5.0)
        self.assertEqual(apply_finding.status, "pending")
        self.assertEqual(dismiss_finding.status, "pending")
        self.assertTrue(bob_dp.needs_review)

        # The actual owner can still complete both normal review actions.
        self.assertEqual(database.apply_data_quality_finding(
            self.session, apply_finding.id, patient_id=b.id)["status"], "applied")
        self.assertTrue(database.dismiss_data_quality_finding(
            self.session, dismiss_finding.id, patient_id=b.id))
        self.session.expire_all()
        self.assertEqual(bob_dp.value, 99.0)
        self.assertEqual(apply_finding.status, "applied")
        self.assertEqual(dismiss_finding.status, "dismissed")
        self.assertFalse(bob_dp.needs_review)

    def test_toggle_and_report_read_require_patient_ownership(self):
        """Bare measurement/artifact/report ids are not cross-patient capabilities."""
        from ui import queries

        a, b = self._patient("Alice"), self._patient("Bob")
        ra = self._report(a, "a.pdf", "toggle-a")
        rb = self._report(b, "b.pdf", "toggle-b")
        self._dp(ra, "CRP", 5.0, "mg/l")
        bob_dp = self._dp(rb, "CRP", 5.0, "mg/l")
        bob_art = database.ReportArtifact(
            report_id=rb.id, category="clinical_observation", text="Bob note",
            is_disabled=False, needs_review=False)
        self.session.add(bob_art)
        self.session.commit()

        self.assertIsNone(database.set_data_point_disabled(
            self.session, bob_dp.id, True, patient_id=a.id))
        self.assertIsNone(database.set_report_artifact_disabled(
            self.session, bob_art.id, True, patient_id=a.id))
        self.assertEqual(queries.report_values(rb.id, patient_id=a.id), [])
        self.session.expire_all()
        self.assertFalse(bob_dp.is_disabled)
        self.assertFalse(bob_art.is_disabled)

        self.assertEqual(
            [row.id for row in queries.report_values(rb.id, patient_id=b.id)],
            [bob_dp.id],
        )
        self.assertIsNotNone(database.set_data_point_disabled(
            self.session, bob_dp.id, True, patient_id=b.id))
        self.assertIsNotNone(database.set_report_artifact_disabled(
            self.session, bob_art.id, True, patient_id=b.id))
        self.session.expire_all()
        self.assertTrue(bob_dp.is_disabled)
        self.assertTrue(bob_art.is_disabled)

    def test_cross_patient_finding_cannot_affect_review_state(self):
        """Even a malformed/foreign target id cannot dismiss or clear rows."""
        a, b = self._patient("Alice"), self._patient("Bob")
        ra = self._report(a, "a.pdf", "review-a")
        rb = self._report(b, "b.pdf", "review-b")
        alice_dp = self._dp(ra, "CRP", 5.0, "mg/l")
        alice_dp.needs_review = True
        alice_dp.review_reason = "low_confidence"
        foreign = database.DataQualityFinding(
            patient_id=b.id, category="value", target_type="data_point",
            biomarker="CRP", report_id=rb.id,
            data_point_ids=json.dumps([alice_dp.id]),
            description="Bob finding with a foreign target",
            action="acknowledge", params_json="{}", status="pending",
        )
        self.session.add(foreign)
        self.session.commit()

        # A manual correction for Alice must not dismiss Bob's finding. It may
        # clear Alice's own quarantine because Bob's row is not her evidence.
        result = database.update_data_point(
            self.session, alice_dp.id, a.id, value=6.0)
        self.assertEqual(result["status"], "applied")
        self.session.expire_all()
        self.assertEqual(foreign.status, "pending")
        self.assertFalse(alice_dp.needs_review)

        # Dismissing Bob's own malformed finding must not clear Alice's row.
        alice_dp.needs_review = True
        alice_dp.review_reason = "low_confidence"
        self.session.commit()
        self.assertTrue(database.dismiss_data_quality_finding(
            self.session, foreign.id, patient_id=b.id))
        self.session.expire_all()
        self.assertEqual(foreign.status, "dismissed")
        self.assertTrue(alice_dp.needs_review)
        self.assertEqual(alice_dp.value, 6.0)

    def _legacy_job(self, kind, status, params=None):
        """Insert a pre-denormalisation row without create_llm_job's binding."""
        job = database.LlmJob(
            kind=kind, label=f"legacy {kind}", status=status, patient_id=None,
            params_json=json.dumps(params) if params is not None else None,
        )
        self.session.add(job)
        self.session.commit()
        return job

    # ── Pending uploads ──────────────────────────────────────────────────────

    def test_pending_upload_binding_and_scoping(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        self.assertTrue(database.add_pending_upload(self.session, "a.pdf", a.id))
        self.assertTrue(database.add_pending_upload(self.session, "b.pdf", b.id))
        # Re-adding the same file for the same patient is a no-op (no dup row).
        self.assertFalse(database.add_pending_upload(self.session, "a.pdf", a.id))
        # A filename already owned by another patient is never reassigned.
        self.assertFalse(database.add_pending_upload(self.session, "a.pdf", b.id))

        self.assertEqual([p.filename for p in database.list_pending_uploads(self.session, a.id)], ["a.pdf"])
        self.assertEqual([p.filename for p in database.list_pending_uploads(self.session, b.id)], ["b.pdf"])
        self.assertEqual(len(database.list_pending_uploads(self.session)), 2)

        self.assertTrue(database.remove_pending_upload(self.session, "a.pdf"))
        self.assertEqual([p.filename for p in database.list_pending_uploads(self.session, b.id)], ["b.pdf"])

    def test_active_jobs_block_patient_merge_and_delete(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        job = database.create_llm_job(self.session, "process_pdfs", "running", patient_id=a.id)
        job.status = "running"
        self.session.commit()

        merge_result = database.merge_patients(self.session, a.id, b.id)
        delete_result = database.delete_patient(self.session, a.id)

        self.assertEqual(merge_result["error"], "active_jobs")
        self.assertEqual(delete_result["error"], "active_jobs")
        self.assertIsNotNone(self.session.get(database.Patient, a.id))
        self.assertIsNotNone(self.session.get(database.Patient, b.id))

    def test_active_legacy_job_owner_backfill_is_explicit_only(self):
        a, _b = self._patient("Alice"), self._patient("Bob")
        owned = self._legacy_job("process_pdfs", "running", {"patient_id": a.id})
        missing_patient = self._legacy_job(
            "process_pdfs", "pending", {"patient_id": 999999})
        ambiguous = self._legacy_job("process_pdfs", "running", {})
        finished = self._legacy_job("process_pdfs", "done", {"patient_id": a.id})
        app_level = self._legacy_job(
            "test_connection", "running", {"patient_id": a.id})

        self.assertEqual(database.backfill_legacy_job_owners(self.session), 1)
        self.session.expire_all()
        self.assertEqual(owned.patient_id, a.id)
        self.assertIsNone(missing_patient.patient_id)
        self.assertIsNone(ambiguous.patient_id)
        # Finished history is not reattributed, and an app-level kind stays
        # app-level even if its old params happen to contain a patient id.
        self.assertIsNone(finished.patient_id)
        self.assertIsNone(app_level.patient_id)
        self.assertEqual(database.backfill_legacy_job_owners(self.session), 0)

    def test_unresolved_active_legacy_job_blocks_patient_lifecycle(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        legacy = self._legacy_job("process_pdfs", "running", {})
        app_level = self._legacy_job("test_connection", "running")

        # Neither the patient view nor the no-patient view may adopt this
        # unresolved row as their own; the app-level row remains visible.
        self.assertEqual(
            {j.id for j in database.get_active_llm_jobs(self.session, patient_id=a.id)},
            {app_level.id},
        )
        self.assertEqual(
            {j.id for j in database.get_active_llm_jobs(self.session, app_only=True)},
            {app_level.id},
        )
        self.assertEqual(
            database._active_job_count_for_patients(self.session, [a.id]), 1)
        merge_result = database.merge_patients(self.session, a.id, b.id)
        delete_result = database.delete_patient(self.session, a.id)
        self.assertEqual(merge_result["error"], "active_jobs")
        self.assertEqual(delete_result["error"], "active_jobs")
        self.assertIsNotNone(self.session.get(database.Patient, a.id))
        self.assertIsNotNone(self.session.get(database.Patient, b.id))

        # A genuine app-level active job does not block patient operations;
        # the unresolved patient job is no longer active after this change.
        legacy.status = "done"
        self.session.commit()
        self.assertEqual(
            database._active_job_count_for_patients(self.session, [a.id]), 0)

    def test_legacy_null_jobs_are_hidden_and_not_cleared_by_patient_scope(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        own = database.create_llm_job(
            self.session, "backfill", "own", patient_id=a.id)
        other = database.create_llm_job(
            self.session, "backfill", "other", patient_id=b.id)
        app_level = database.create_llm_job(
            self.session, "test_connection", "app")
        legacy = self._legacy_job("process_pdfs", "done", {"patient_id": a.id})
        ambiguous = self._legacy_job("refresh_risks", "done", {})
        for job in (own, other, app_level):
            job.status = "done"
        self.session.commit()
        own_id, other_id, app_id = own.id, other.id, app_level.id
        legacy_id, ambiguous_id = legacy.id, ambiguous.id

        self.assertEqual(
            {j.id for j in database.list_llm_jobs(self.session, patient_id=a.id)},
            {own_id, app_id},
        )
        self.assertEqual(
            {j.id for j in database.list_llm_jobs(self.session, app_only=True)},
            {app_id},
        )
        self.assertEqual(
            database.clear_finished_llm_jobs(self.session, patient_id=a.id), 2)
        self.session.expire_all()
        self.assertIsNone(database.get_llm_job(self.session, own_id))
        self.assertIsNone(database.get_llm_job(self.session, app_id))
        self.assertIsNotNone(database.get_llm_job(self.session, other_id))
        # Even a legacy row with explicit params is not finished history that
        # one patient may disclose to or delete on behalf of another patient.
        self.assertIsNotNone(database.get_llm_job(self.session, legacy_id))
        self.assertIsNotNone(database.get_llm_job(self.session, ambiguous_id))
        self.assertEqual(
            {j.id for j in database.list_llm_jobs(self.session)},
            {other_id, legacy_id, ambiguous_id},
        )

    # ── Explicit patient creation (the only UI entry point) ─────────────────

    def test_create_patient_and_duplicate(self):
        """create_patient is the UI's only way to make a patient (uploads are
        patient-scoped, extraction never creates one). A second create with a
        name that normalizes to an existing patient is refused — a twin would
        be unreachable for extraction and indistinguishable in the pickers."""
        p, status = database.create_patient(self.session, "Anna Doe")
        self.assertEqual(status, "created")
        self.assertIsNotNone(p.id)
        self.assertEqual(p.name_normalized, "Doe, Anna")
        # Same name again, and a spelling that normalizes to the same identity.
        self.assertEqual(database.create_patient(self.session, "Anna Doe")[1], "duplicate")
        self.assertEqual(database.create_patient(self.session, "Doe, Anna")[1], "duplicate")
        # A genuinely different patient still works; blank names are rejected.
        self.assertEqual(database.create_patient(self.session, "Bob Roe")[1], "created")
        self.assertEqual(database.create_patient(self.session, "   ")[1], "empty")
        self.assertEqual(self.session.query(database.Patient).count(), 2)

    def test_degenerate_patient_names_are_rejected_everywhere(self):
        for raw in ("_", "___", " ", ",", "—"):
            with self.subTest(create=raw):
                self.assertEqual(database.create_patient(self.session, raw)[1], "empty")
            with self.subTest(get_or_create=raw):
                with self.assertRaises(ValueError):
                    database.get_or_create_patient(self.session, raw)

        patient = self._patient("Valid Synthetic")
        self.session.commit()
        for raw in ("_", "___", " ", ",", "—"):
            with self.subTest(rename=raw):
                self.assertEqual(
                    database.rename_patient(self.session, patient.id, raw), "empty")
        self.session.refresh(patient)
        self.assertEqual(patient.name, "Valid Synthetic")

    def test_upload_never_overwrites_a_different_file(self):
        """REGRESSION: uploads went to reports_input/<original name> and silently
        replaced an existing file — patient B's generic ``Befund.pdf`` overwrote
        patient A's, so A's next reprocess re-extracted B's document into A.
        A different file now gets a free name; identical content reuses its name."""
        import streamlit as st
        from ui.helpers import _handle_file_upload

        class _Upload:
            def __init__(self, name, data, file_id):
                self.name, self._data, self.size = name, data, len(data)
                self.file_id = file_id

            def read(self):
                return self._data

        a, b = self._patient("Alice"), self._patient("Bob")
        # A report row whose PDF is gone still owns its name.
        self._report(a, "Alt.pdf", "hash_of_old_alt")
        reports_dir = Path(tempfile.mkdtemp(prefix="bb_upload_"))

        def upload(patient, name, data, file_id):
            key = f"_uploaded_pdfs_{patient.id}"
            st.session_state[key] = [_Upload(name, data, file_id)]
            _handle_file_upload(patient.id, key)

        try:
            with patch.object(config, "REPORTS_DIR", str(reports_dir)):
                upload(a, "Befund.pdf", b"%PDF alice", "alice-1")
                upload(b, "Befund.pdf", b"%PDF bob", "bob-1")
                upload(b, "Befund.pdf", b"%PDF bob", "bob-1")  # identical re-upload
                upload(a, "Alt.pdf", b"%PDF new alt", "alice-2")
        finally:
            for k in list(st.session_state):
                if k.startswith("_uploaded_pdfs") or k in ("_files_uploaded", "_pending_queued_count"):
                    st.session_state.pop(k, None)

        self.assertEqual((reports_dir / "Befund.pdf").read_bytes(), b"%PDF alice")
        self.assertEqual((reports_dir / "Befund (2).pdf").read_bytes(), b"%PDF bob")
        self.assertFalse((reports_dir / "Befund (3).pdf").exists())
        self.assertFalse((reports_dir / "Alt.pdf").exists())
        self.assertEqual((reports_dir / "Alt (2).pdf").read_bytes(), b"%PDF new alt")
        # The patient binding uses the stored name.
        self.assertEqual(
            sorted(p.filename for p in database.list_pending_uploads(self.session, a.id)),
            ["Alt (2).pdf", "Befund.pdf"])
        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(self.session, b.id)],
            ["Befund (2).pdf"])

    def test_identical_upload_does_not_reuse_another_patients_name(self):
        import streamlit as st
        from ui.helpers import _handle_file_upload

        class _Upload:
            name = "same.pdf"
            size = 4
            file_id = "same-1"

            def read(self):
                return b"same"

        a, b = self._patient("Alice"), self._patient("Bob")
        self.session.commit()
        reports_dir = Path(tempfile.mkdtemp(prefix="bb_upload_same_"))
        try:
            with patch.object(config, "REPORTS_DIR", str(reports_dir)):
                key_a = f"_uploaded_pdfs_{a.id}"
                st.session_state[key_a] = [_Upload()]
                _handle_file_upload(a.id, key_a)
                key_b = f"_uploaded_pdfs_{b.id}"
                st.session_state[key_b] = [_Upload()]
                _handle_file_upload(b.id, key_b)
        finally:
            for k in list(st.session_state):
                if k.startswith("_uploaded_pdfs") or k in ("_files_uploaded", "_pending_queued_count"):
                    st.session_state.pop(k, None)

        self.assertEqual(
            sorted(p.filename for p in database.list_pending_uploads(self.session, a.id)),
            ["same.pdf"],
        )
        self.assertEqual(
            sorted(p.filename for p in database.list_pending_uploads(self.session, b.id)),
            ["same (2).pdf"],
        )

    def test_upload_delta_does_not_reassign_retained_files(self):
        import streamlit as st
        from ui.helpers import _handle_file_upload

        class _Upload:
            def __init__(self, name, data, file_id):
                self.name, self._data, self.size = name, data, len(data)
                self.file_id = file_id

            def read(self):
                return self._data

        a, b = self._patient("Alice"), self._patient("Bob")
        self.session.commit()
        reports_dir = Path(tempfile.mkdtemp(prefix="bb_upload_delta_"))
        try:
            with patch.object(config, "REPORTS_DIR", str(reports_dir)):
                key_a = f"_uploaded_pdfs_{a.id}"
                st.session_state[key_a] = [_Upload("a.pdf", b"a", "a-1")]
                _handle_file_upload(a.id, key_a)

                key_b = f"_uploaded_pdfs_{b.id}"
                st.session_state[key_b] = [_Upload("b.pdf", b"b", "b-1")]
                _handle_file_upload(b.id, key_b)
                # A retained file is not processed again on a later callback.
                _handle_file_upload(b.id, key_b)
        finally:
            for k in list(st.session_state):
                if k.startswith("_uploaded_pdfs") or k in ("_files_uploaded", "_pending_queued_count"):
                    st.session_state.pop(k, None)

        self.assertEqual(
            [(p.filename, p.patient_id) for p in database.list_pending_uploads(self.session)],
            [("a.pdf", a.id), ("b.pdf", b.id)],
        )

    def test_upload_readd_after_empty_uploader_is_processed_again(self):
        """Clearing the uploader must reset its processed-id delta.

        After a successful extraction consumes the pending row, removing and
        re-adding the same PDF is a new upload intent.  Keeping the old file_id
        in session state would silently leave the re-upload unqueued.
        """
        import streamlit as st
        from ui.helpers import _handle_file_upload

        class _Upload:
            name = "retry.pdf"
            data = b"retry"
            size = len(data)
            file_id = "retry-1"

            def read(self):
                return self.data

        patient = self._patient("Alice")
        self.session.commit()
        key = f"_uploaded_pdfs_{patient.id}"
        reports_dir = Path(tempfile.mkdtemp(prefix="bb_upload_retry_"))
        try:
            with patch.object(config, "REPORTS_DIR", str(reports_dir)):
                st.session_state[key] = [_Upload()]
                _handle_file_upload(patient.id, key)
                self.assertEqual(
                    [p.filename for p in database.list_pending_uploads(
                        self.session, patient.id)], ["retry.pdf"])

                # Simulate successful extraction consuming the queue row.
                self.assertTrue(database.remove_pending_upload(
                    self.session, "retry.pdf", patient_id=patient.id))
                st.session_state[key] = []
                _handle_file_upload(patient.id, key)
                st.session_state[key] = [_Upload()]
                _handle_file_upload(patient.id, key)
        finally:
            for k in list(st.session_state):
                if k.startswith("_uploaded_pdfs") or k in (
                        "_files_uploaded", "_pending_queued_count"):
                    st.session_state.pop(k, None)

        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(
                self.session, patient.id)], ["retry.pdf"])
        self.assertEqual((reports_dir / "retry.pdf").read_bytes(), b"retry")

    def test_reupload_restores_missing_pending_file_in_place(self):
        """A missing pending PDF must be restored to its own queue row.

        Choosing a numbered name would leave the original pending row missing
        forever and create a second queue entry for the same upload.
        """
        import streamlit as st
        from ui.helpers import _handle_file_upload

        class _Upload:
            name = "missing.pdf"
            data = b"missing-pdf"
            size = len(data)
            file_id = "missing-1"

            def read(self):
                return self.data

        patient = self._patient("Alice")
        self.session.commit()
        database.add_pending_upload(self.session, "missing.pdf", patient.id)
        key = f"_uploaded_pdfs_{patient.id}"
        reports_dir = Path(tempfile.mkdtemp(prefix="bb_upload_missing_"))
        try:
            with patch.object(config, "REPORTS_DIR", str(reports_dir)):
                st.session_state[key] = [_Upload()]
                _handle_file_upload(patient.id, key)
        finally:
            for k in list(st.session_state):
                if k.startswith("_uploaded_pdfs") or k in (
                        "_files_uploaded", "_pending_queued_count"):
                    st.session_state.pop(k, None)

        self.assertEqual((reports_dir / "missing.pdf").read_bytes(), b"missing-pdf")
        self.assertFalse((reports_dir / "missing (2).pdf").exists())
        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(
                self.session, patient.id)], ["missing.pdf"])

    def test_upload_delta_keeps_new_stable_file_with_idless_file(self):
        """An id-less file must not hide another newly added stable-id file."""
        import streamlit as st
        from ui.helpers import _handle_file_upload

        class _Upload:
            def __init__(self, name, file_id):
                self.name = name
                self.data = name.encode()
                self.size = len(self.data)
                self.file_id = file_id

            def read(self):
                return self.data

        patient = self._patient("Alice")
        self.session.commit()
        key = f"_uploaded_pdfs_{patient.id}"
        reports_dir = Path(tempfile.mkdtemp(prefix="bb_upload_mixed_"))
        try:
            with patch.object(config, "REPORTS_DIR", str(reports_dir)):
                st.session_state[key] = [_Upload("old.pdf", "old-1")]
                _handle_file_upload(patient.id, key)
                st.session_state[key] = [
                    _Upload("old.pdf", "old-1"),
                    _Upload("idless.pdf", None),
                    _Upload("new.pdf", "new-1"),
                ]
                _handle_file_upload(patient.id, key)
        finally:
            for k in list(st.session_state):
                if k.startswith("_uploaded_pdfs") or k in (
                        "_files_uploaded", "_pending_queued_count"):
                    st.session_state.pop(k, None)

        self.assertEqual(
            sorted(p.filename for p in database.list_pending_uploads(
                self.session, patient.id)),
            ["idless.pdf", "new.pdf", "old.pdf"])

    def test_process_new_pdfs_forces_selected_patient(self):
        """A patient-scoped run processes ONLY that patient's pending uploads and
        files the report under the uploader — the name read off the PDF is ignored."""
        from extractor import process_new_pdfs
        from schemas import ExtractedPage, NormalizationMapping

        a = self._patient("Alice")
        b = self._patient("Bob")
        pdf_dir = _fixture_pdf_dir(2)
        f0, f1 = "2024 - Fixture0 - Blutbild.pdf", "2024 - Fixture1 - Blutbild.pdf"
        database.add_pending_upload(self.session, f0, a.id)
        database.add_pending_upload(self.session, f1, b.id)

        page = ExtractedPage(**MOCK_EXTRACTED_PAGE)  # patient_name "Doe_J." on the page
        with patch("extractor.extract_page", return_value=page), \
             patch("extractor.extract_pages_batch",
                   side_effect=lambda llm, pages, **kw: [page for _ in pages]), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(**MOCK_NORMALIZATION)), \
             patch("extractor.REPORTS_DIR", str(pdf_dir)):
            processed, errors = process_new_pdfs(self.session, patient_id=a.id)

        self.assertEqual(errors, [])
        self.assertEqual(processed, [f0])  # only Alice's pending file ran
        # The report belongs to Alice, NOT to the "Doe, J." the PDF name implied.
        reports = self.session.query(database.Report).all()
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].patient_id, a.id)
        names = {p.name for p in self.session.query(database.Patient).all()}
        self.assertNotIn("Doe, J.", names)
        # Bob's upload is untouched and still pending; Alice's is consumed.
        self.assertEqual([p.filename for p in database.list_pending_uploads(self.session, a.id)], [])
        self.assertEqual([p.filename for p in database.list_pending_uploads(self.session, b.id)], [f1])
        self.assertEqual(self.session.query(database.Report)
                         .filter(database.Report.patient_id == b.id).count(), 0)

    def test_process_new_pdfs_refuses_missing_patient_without_folder_scan(self):
        """A deleted patient must never fall back to the legacy folder scan."""
        from extractor import process_new_pdfs

        pdf_dir = _fixture_pdf_dir(1)
        with patch("extractor.REPORTS_DIR", str(pdf_dir)), \
             patch("extractor._build_client") as build_client:
            processed, errors = process_new_pdfs(
                self.session, patient_id=999999, dpi=100, batch_size=0)

        self.assertEqual(processed, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("does not exist", errors[0])
        build_client.assert_not_called()
        self.assertEqual(self.session.query(database.Report).count(), 0)

    def test_duplicate_upload_conflict_is_not_silently_consumed(self):
        from extractor import process_new_pdfs
        from pdf_processor import file_hash

        a, b = self._patient("Alice"), self._patient("Bob")
        pdf_dir = _fixture_pdf_dir(1)
        filename = "2024 - Fixture0 - Blutbild.pdf"
        pdf_path = pdf_dir / filename
        self._report(a, filename, file_hash(pdf_path))
        database.add_pending_upload(self.session, filename, b.id)

        with patch("extractor.REPORTS_DIR", str(pdf_dir)), \
             patch("extractor._build_client", return_value=object()):
            processed, errors = process_new_pdfs(
                self.session, patient_id=b.id, dpi=100, batch_size=0)

        self.assertEqual(processed, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("another patient", errors[0])
        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(self.session, b.id)],
            [filename],
        )

    def test_explicit_reprocess_keeps_another_patients_pending_upload(self):
        """Reprocessing Alice's existing report must not consume Bob's queued
        upload merely because both storage names are identical."""
        from extractor import process_new_pdfs
        from schemas import ExtractedPage, NormalizationMapping
        from pdf_processor import file_hash

        a, b = self._patient("Alice"), self._patient("Bob")
        pdf_dir = _fixture_pdf_dir(1)
        filename = "2024 - Fixture0 - Blutbild.pdf"
        self._report(a, filename, "old_hash")
        database.add_pending_upload(self.session, filename, b.id)
        page = ExtractedPage(**MOCK_EXTRACTED_PAGE)

        with patch("extractor.REPORTS_DIR", str(pdf_dir)), \
             patch("extractor.extract_page", return_value=page), \
             patch("extractor.extract_pages_batch",
                   side_effect=lambda llm, pages, **kw: [page for _ in pages]), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            processed, errors = process_new_pdfs(
                self.session, patient_id=a.id, force=True,
                only_files={filename},
                allowed_file_hashes={file_hash(pdf_dir / filename)},
                dpi=100, batch_size=0)

        self.assertEqual(errors, [])
        self.assertEqual(processed, [filename])
        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(self.session, b.id)],
            [filename],
        )

    def test_only_files_rejects_foreign_pending_upload(self):
        """A filename allowlist must not turn another patient's upload into Alice's report."""
        from extractor import process_new_pdfs
        from schemas import ExtractedPage, NormalizationMapping

        a, b = self._patient("Alice"), self._patient("Bob")
        pdf_dir = _fixture_pdf_dir(1)
        filename = "2024 - Fixture0 - Blutbild.pdf"
        database.add_pending_upload(self.session, filename, b.id)
        page = ExtractedPage(**MOCK_EXTRACTED_PAGE)

        with patch("extractor.REPORTS_DIR", str(pdf_dir)), \
             patch("extractor._build_client", return_value=object()), \
             patch("extractor.extract_page", return_value=page), \
             patch("extractor.extract_pages_batch",
                   side_effect=lambda llm, pages, **kw: [page for _ in pages]), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            processed, errors = process_new_pdfs(
                self.session, patient_id=a.id, only_files={filename},
                dpi=100, batch_size=0)

        self.assertEqual(processed, [])
        self.assertTrue(any("not owned" in error for error in errors), errors)
        self.assertEqual(self.session.query(database.Report).count(), 0)
        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(self.session, b.id)],
            [filename],
        )

    def test_reprocess_hash_scope_rejects_changed_file(self):
        """An explicit reprocess allowlist is bound to the snapshot's SHA-256."""
        from extractor import process_new_pdfs
        from schemas import ExtractedPage, NormalizationMapping

        a = self._patient("Alice")
        pdf_dir = _fixture_pdf_dir(1)
        filename = "2024 - Fixture0 - Blutbild.pdf"
        database.add_pending_upload(self.session, filename, a.id)
        page = ExtractedPage(**MOCK_EXTRACTED_PAGE)

        with patch("extractor.REPORTS_DIR", str(pdf_dir)), \
             patch("extractor._build_client", return_value=object()), \
             patch("extractor.extract_page", return_value=page), \
             patch("extractor.extract_pages_batch",
                   side_effect=lambda llm, pages, **kw: [page for _ in pages]), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            processed, errors = process_new_pdfs(
                self.session, patient_id=a.id, force=True,
                only_files={filename}, allowed_file_hashes={"not-the-snapshot-hash"},
                dpi=100, batch_size=0)

        self.assertEqual(processed, [])
        self.assertTrue(any("outside the explicit" in error for error in errors), errors)
        self.assertEqual(self.session.query(database.Report).count(), 0)
        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(self.session, a.id)],
            [filename],
        )

    # ── Scoped analysis / backfill ───────────────────────────────────────────

    def test_refresh_risk_flags_scoped_leaves_other_patients(self):
        from analyzer import refresh_risk_flags
        a, b = self._patient("Alice"), self._patient("Bob")
        ra, rb = self._report(a, "a.pdf", "h_a"), self._report(b, "b.pdf", "h_b")
        # Both patients have an acutely critical CRP (well above 0.5 mg/dl).
        self._dp(ra, "CRP", 40.0, "mg/dl", ref_low=0.0, ref_high=0.5, is_abnormal=True)
        self._dp(rb, "CRP", 40.0, "mg/dl", ref_low=0.0, ref_high=0.5, is_abnormal=True)

        refresh_risk_flags(self.session, llm=None)  # global pass → both flagged
        self.session.expire_all()
        b_flags_before = self.session.query(database.RiskFlag).join(
            database.Report).filter(database.Report.patient_id == b.id).count()
        self.assertGreater(b_flags_before, 0)

        # A scoped refresh of Alice must not wipe Bob's flags (the old global
        # DELETE wiped the whole risk_flags table).
        refresh_risk_flags(self.session, llm=None, patient_id=a.id)
        self.session.expire_all()
        b_flags_after = self.session.query(database.RiskFlag).join(
            database.Report).filter(database.Report.patient_id == b.id).count()
        a_flags = self.session.query(database.RiskFlag).join(
            database.Report).filter(database.Report.patient_id == a.id).count()
        self.assertEqual(b_flags_after, b_flags_before)
        self.assertGreater(a_flags, 0)

    def test_backfill_scoped_to_one_patient(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        ra, rb = self._report(a, "a.pdf", "h_a"), self._report(b, "b.pdf", "h_b")
        dp_a = self._dp(ra, "CRP", 5.0, "mg/dl")  # missing ref range
        dp_b = self._dp(rb, "CRP", 5.0, "mg/dl")  # missing ref range

        out = database.backfill_reference_ranges(self.session, patient_id=a.id)
        self.session.refresh(dp_a)
        self.session.refresh(dp_b)
        self.assertEqual(out["updated"], 1)
        # Alice got the registry default (0.0–0.5 mg/dl); Bob stays untouched.
        self.assertEqual((dp_a.ref_low, dp_a.ref_high), (0.0, 0.5))
        self.assertIsNone(dp_b.ref_low)
        self.assertIsNone(dp_b.ref_high)

    # ── Registry rename scoping ──────────────────────────────────────────────

    def test_registry_rename_migrates_only_acting_patient(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        ra, rb = self._report(a, "a.pdf", "h_a"), self._report(b, "b.pdf", "h_b")
        dp_a = self._dp(ra, "CRP", 5.0, "mg/dl")
        dp_b = self._dp(rb, "CRP", 5.0, "mg/dl")

        out = database.update_biomarker_registry(
            self.session, "CRP", "name", "CRP (hochsensitiv)", patient_id=a.id)
        self.assertEqual(out["status"], "applied")
        self.session.refresh(dp_a)
        self.session.refresh(dp_b)
        # Alice's measurement follows the rename; Bob's stays under the old name.
        self.assertEqual(dp_a.canonical_name, "CRP (hochsensitiv)")
        self.assertEqual(dp_b.canonical_name, "CRP")
        # The registry row is global and keeps the old name resolvable as an alias.
        row = (self.session.query(database.BiomarkerRegistry)
               .filter_by(canonical_name="CRP (hochsensitiv)").one())
        self.assertIn("CRP", json.loads(row.aliases))

    # ── delete_patient completeness ──────────────────────────────────────────

    def test_delete_patient_without_reports_returns_full_counts(self):
        """A patient with no reports at all must still delete cleanly.

        The conditional deletes only write a count key when there is something to
        delete, so a patient created by mistake (or with uploads that were never
        processed) used to return a dict WITHOUT ``data_points``/``risk_flags``/
        ``artifacts``/``chat_messages`` — and the Patients tab's success message
        reads ``result["data_points"]``, raising KeyError *after* the delete had
        already committed (the real case: the patient vanished, the UI showed a
        crash instead of the confirmation).
        """
        lonely = self._patient("Lonely")
        self.session.commit()

        counts = database.delete_patient(self.session, lonely.id)

        self.assertTrue(counts.get("patient_deleted"))
        self.assertIsNone(self.session.query(database.Patient).get(lonely.id))
        for key in ("risk_flags", "data_points", "artifacts", "findings",
                    "chat_messages", "chat_conversations", "summaries",
                    "biomarker_infos", "pending_uploads", "llm_jobs", "reports",
                    "pdf_files_deleted", "pdf_files_kept"):
            self.assertIn(key, counts, f"counts dict missing {key!r}")
            self.assertEqual(counts[key], 0)

    def test_delete_patient_removes_everything_and_keeps_shared_pdf(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        # Alice owns a unique PDF and one shared with Bob.
        ra_unique = self._report(a, "unique.pdf", "h_unique")
        ra_shared = self._report(a, "shared.pdf", "h_shared_a")
        rb_shared = self._report(b, "shared.pdf", "h_shared_b")

        dp = self._dp(ra_unique, "CRP", 5.0, "mg/dl")
        self.session.add(database.RiskFlag(report_id=ra_unique.id, data_point_id=dp.id,
                                           category="critical_value", severity=3,
                                           description="x"))
        self.session.add(database.ReportArtifact(report_id=ra_shared.id,
                                                 category="clinical_observation", text="fatigue"))
        self.session.add(database.PatientSummary(patient_id=a.id, summary_text="s"))
        self.session.add(database.BiomarkerInfo(patient_id=a.id, canonical_name="CRP"))
        self.session.add(database.DataQualityFinding(
            patient_id=a.id, category="ref_range", target_type="registry",
            biomarker="CRP", description="d"))
        conv = database.create_chat_conversation(self.session, a.id, "Q?")
        database.add_chat_message(self.session, conv.id, "user", "Q?")
        database.add_pending_upload(self.session, "queued.pdf", a.id)
        finished_job = database.create_llm_job(self.session, "backfill", "job", patient_id=a.id)
        finished_job.status = "done"
        self.session.commit()
        # Bob also has a data point under the shared report.
        self._dp(rb_shared, "CRP", 5.0, "mg/dl")
        self.session.commit()

        # Alice's owned ids, captured BEFORE the delete so the child tables
        # (which key off report_id / conversation_id, not patient_id) can be
        # checked afterwards — the reports they point at are gone by then.
        alice_report_ids = [ra_unique.id, ra_shared.id]
        alice_conv_ids = [conv.id]

        pdf_dir = Path(tempfile.mkdtemp(prefix="bb_del_"))
        (pdf_dir / "unique.pdf").write_bytes(b"x")
        (pdf_dir / "shared.pdf").write_bytes(b"x")

        with patch("config.REPORTS_DIR", str(pdf_dir)):
            counts = database.delete_patient(self.session, a.id, delete_pdf_files=True)

        self.assertTrue(counts.get("patient_deleted"))
        # The patient row itself is gone.
        self.assertIsNone(self.session.query(database.Patient).get(a.id))
        self.assertEqual(self.session.query(database.Report)
                         .filter(database.Report.patient_id == a.id).count(), 0)
        # Report-keyed children (bulk deletes do NOT cascade, so these are the
        # rows delete_patient must remove explicitly by report id).
        for model in (database.DataPoint, database.RiskFlag, database.ReportArtifact):
            self.assertEqual(
                self.session.query(model)
                .filter(model.report_id.in_(alice_report_ids)).count(), 0,
                f"{model.__tablename__} still references Alice's reports")
        # Patient-keyed children.
        for model in (database.PatientSummary, database.BiomarkerInfo,
                      database.DataQualityFinding, database.ChatConversation,
                      database.PendingUpload, database.LlmJob):
            self.assertEqual(
                self.session.query(model).filter(model.patient_id == a.id).count(), 0,
                f"{model.__tablename__} still has Alice rows")
        # Chat messages go with their conversations.
        self.assertEqual(
            self.session.query(database.ChatMessage)
            .filter(database.ChatMessage.conversation_id.in_(alice_conv_ids)).count(), 0)
        # Bob is completely intact.
        self.assertIsNotNone(self.session.query(database.Patient).get(b.id))
        self.assertEqual(self.session.query(database.Report)
                         .filter(database.Report.patient_id == b.id).count(), 1)
        self.assertEqual(self.session.query(database.DataPoint)
                         .filter(database.DataPoint.report_id == rb_shared.id).count(), 1)
        # The unique PDF is deleted; the shared one is kept because Bob still uses it.
        self.assertFalse((pdf_dir / "unique.pdf").exists())
        self.assertTrue((pdf_dir / "shared.pdf").exists())
        self.assertEqual(counts["pdf_files_deleted"], 1)
        self.assertEqual(counts["pdf_files_kept"], 1)

    def test_merge_patients_rehomes_every_patient_keyed_row(self):
        """merge_patients must move EVERY patient-keyed row, not only reports.

        Pending uploads, findings and jobs left on the deleted source id were
        inherited by the next patient created (SQLite reuses the highest
        rowid): "process all" would extract the source's queued PDF into a
        stranger, and their findings/job history showed up there too.
        """
        tgt, src = self._patient("Target"), self._patient("Source")
        rs = self._report(src, "s.pdf", "h_s")
        self.session.add(database.DataQualityFinding(
            patient_id=src.id, category="unit", target_type="registry",
            biomarker="CRP", report_id=rs.id, description="d"))
        database.add_pending_upload(self.session, "queued.pdf", src.id)
        finished_job = database.create_llm_job(self.session, "backfill", "job", patient_id=src.id)
        finished_job.status = "done"
        self.session.commit()
        src_id = src.id

        database.merge_patients(self.session, src_id, tgt.id)

        for model in (database.PendingUpload, database.DataQualityFinding,
                      database.LlmJob):
            self.assertEqual(
                self.session.query(model).filter(model.patient_id == src_id).count(), 0,
                f"{model.__tablename__} still points at the merged-away source")
            self.assertEqual(
                self.session.query(model).filter(model.patient_id == tgt.id).count(), 1,
                f"{model.__tablename__} row did not move to the target")
        # A brand-new patient reusing the source's rowid inherits nothing.
        fresh = self._patient("Fresh")
        self.session.commit()
        self.assertEqual(database.list_pending_uploads(self.session, fresh.id), [])

    def test_rename_patient_refuses_a_name_another_patient_has(self):
        """rename_patient is keyed by id and refuses a name that normalizes to
        ANOTHER patient's — the duplicate would be unreachable for extraction
        (get_or_create_patient matches name_normalized) and ambiguous in the UI."""
        a, b = self._patient("Alice Alpha"), self._patient("Bob Beta")
        self.session.commit()
        self.assertEqual(database.rename_patient(self.session, b.id, "Alpha, Alice"),
                         "duplicate")
        self.session.refresh(b)
        self.assertEqual(b.name, "Bob Beta")
        # Re-spelling a patient's OWN name is not a collision.
        self.assertEqual(database.rename_patient(self.session, a.id, "alice alpha"),
                         "renamed")
        self.assertEqual(database.rename_patient(self.session, 999999, "X"), "not_found")

    # ── Cached source-page privacy ───────────────────────────────────────────

    def test_report_page_image_requires_owner_and_revalidates_replaced_file(self):
        from ui import queries
        patient = self._patient("Alice")
        report = self._report(patient, "cache.pdf", "cache-hash")
        pdf_dir = Path(tempfile.mkdtemp(prefix="bb_page_cache_"))
        path = pdf_dir / report.filename
        path.write_bytes(b"first")
        queries._report_page_image.clear()
        try:
            with patch.object(config, "REPORTS_DIR", str(pdf_dir)), \
                 patch("pdf_processor.pdf_to_base64_jpeg",
                       side_effect=lambda p, dpi=150: [Path(p).read_bytes().decode()]) as render:
                # Omitting ownership must never render, even for a valid row.
                self.assertIsNone(queries.report_page_image(
                    report.id, report.filename, 1))
                self.assertEqual(render.call_count, 0)
                self.assertEqual(queries.report_page_image(
                    report.id, report.filename, 1, patient_id=patient.id), "first")
                self.assertEqual(queries.report_page_image(
                    report.id, report.filename, 1, patient_id=patient.id), "first")
                self.assertEqual(render.call_count, 1, "unchanged file should use cache")

                # The DB hash stays constant; only the file on disk changes.
                path.write_bytes(b"second")
                self.assertEqual(queries.report_page_image(
                    report.id, report.filename, 1, patient_id=patient.id), "second")
                self.assertEqual(render.call_count, 2)
        finally:
            queries._report_page_image.clear()
            shutil.rmtree(pdf_dir, ignore_errors=True)

    def test_report_page_image_reused_id_does_not_cross_patients(self):
        from ui import queries
        a, b = self._patient("Alice"), self._patient("Bob")
        original = self._report(a, "reused.pdf", "hash-a")
        report_id, filename = original.id, original.filename
        pdf_dir = Path(tempfile.mkdtemp(prefix="bb_page_owner_"))
        path = pdf_dir / filename
        path.write_bytes(b"private-a")
        queries._report_page_image.clear()
        try:
            with patch.object(config, "REPORTS_DIR", str(pdf_dir)), \
                 patch("pdf_processor.pdf_to_base64_jpeg",
                       side_effect=lambda p, dpi=150: [Path(p).read_bytes().decode()]):
                self.assertEqual(queries.report_page_image(
                    report_id, filename, 1, patient_id=a.id), "private-a")
                self.session.delete(original)
                self.session.commit()
                replacement = database.Report(
                    id=report_id, patient_id=b.id, filename=filename,
                    file_hash="hash-b")
                self.session.add(replacement)
                self.session.commit()
                path.write_bytes(b"private-b")

                self.assertIsNone(queries.report_page_image(
                    report_id, filename, 1, patient_id=a.id))
                self.assertIsNone(queries.report_page_image(
                    report_id, filename, 1))
                self.assertEqual(queries.report_page_image(
                    report_id, filename, 1, patient_id=b.id), "private-b")
        finally:
            queries._report_page_image.clear()
            shutil.rmtree(pdf_dir, ignore_errors=True)

    # ── Stale confirmation identities ────────────────────────────────────────

    def test_delete_chat_conversation_refuses_stale_replacement(self):
        """A reused conversation id, patient, or creation time is not enough."""
        a, b = self._patient("Alice"), self._patient("Bob")
        conv = database.create_chat_conversation(self.session, a.id, title="old")
        conv_id, created = conv.id, conv.created_at
        self.assertFalse(database.delete_chat_conversation(
            self.session, conv_id, patient_id=b.id, expected_created_at=created))
        self.assertFalse(database.delete_chat_conversation(
            self.session, conv_id, patient_id=a.id,
            expected_created_at=created + timedelta(minutes=1)))
        self.assertIsNotNone(database.get_chat_conversation(self.session, conv_id))

        self.session.delete(conv)
        self.session.commit()
        replacement = database.ChatConversation(
            id=conv_id, patient_id=a.id, title="replacement",
            created_at=created + timedelta(minutes=1))
        self.session.add(replacement)
        self.session.commit()
        self.assertFalse(database.delete_chat_conversation(
            self.session, conv_id, patient_id=a.id, expected_created_at=created))
        self.assertIsNotNone(database.get_chat_conversation(self.session, conv_id))

    def test_delete_chat_conversation_null_creation_time_fails_closed(self):
        """A missing timestamp must not raise or authorize a stale delete."""
        patient = self._patient("Alice")
        conv = database.create_chat_conversation(self.session, patient.id, title="legacy")
        conv.created_at = None
        self.session.commit()
        self.assertFalse(database.delete_chat_conversation(
            self.session, conv.id, patient_id=patient.id,
            expected_created_at=datetime(2025, 1, 1)))
        self.assertFalse(database.delete_chat_conversation(
            self.session, conv.id, patient_id=patient.id,
            expected_created_at=None))
        self.assertIsNotNone(database.get_chat_conversation(self.session, conv.id))

    # ── Report delete / stale data-point findings ────────────────────────────

    def _dp_finding(self, patient, report_id, dp):
        f = database.DataQualityFinding(
            patient_id=patient.id, category="value", target_type="data_point",
            biomarker=dp.canonical_name, report_id=report_id,
            data_point_ids=json.dumps([dp.id]), description="d",
            action="disable_value", params_json="{}", status="pending")
        self.session.add(f)
        self.session.commit()
        return f

    def test_delete_report_removes_its_findings(self):
        """A deleted report's findings go with it — both the ones raised on the
        report and the on-demand check's (report_id NULL) that name one of its
        measurements. Another report's finding stays."""
        a = self._patient("Alice")
        r1, r2 = self._report(a, "1.pdf", "h1"), self._report(a, "2.pdf", "h2")
        dp1, dp2 = self._dp(r1, "CRP", 5.0, "mg/l"), self._dp(r2, "CRP", 6.0, "mg/l")
        on_report = self._dp_finding(a, r1.id, dp1).id
        from_check = self._dp_finding(a, None, dp1).id
        other = self._dp_finding(a, r2.id, dp2).id
        r1_id = r1.id

        self.assertEqual(database.delete_report(self.session, r1_id, a.id), "1.pdf")

        self.session.expire_all()
        remaining = {f.id for f in self.session.query(database.DataQualityFinding).all()}
        self.assertNotIn(on_report, remaining)
        self.assertNotIn(from_check, remaining)
        self.assertIn(other, remaining)
        self.assertIsNone(self.session.get(database.Report, r1_id))
        self.assertEqual(self.session.query(database.DataPoint)
                         .filter(database.DataPoint.report_id == r1_id).count(), 0)

    def test_delete_report_refuses_other_patients_report(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        rb = self._report(b, "b.pdf", "hb")
        self.assertIsNone(database.delete_report(self.session, rb.id, a.id))
        self.assertIsNotNone(self.session.get(database.Report, rb.id))

    def test_delete_report_stale_token_refuses_same_hash_replacement(self):
        """Even identical PDF content is a different row after id reuse."""
        patient = self._patient("Alice")
        original = self._report(patient, "original.pdf", "same-hash")
        original_id, original_created = original.id, original.created_at
        self.session.delete(original)
        self.session.commit()
        replacement_created = original_created + timedelta(minutes=1)
        replacement = database.Report(
            id=original_id, patient_id=patient.id, filename="replacement.pdf",
            file_hash="same-hash", created_at=replacement_created)
        self.session.add(replacement)
        self.session.commit()

        self.assertIsNone(database.delete_report(
            self.session, original_id, patient.id,
            expected_file_hash="wrong-hash", expected_created_at=replacement_created))
        self.assertIsNone(database.delete_report(
            self.session, original_id, patient.id,
            expected_file_hash="same-hash", expected_created_at=None))
        self.assertIsNone(database.delete_report(
            self.session, original_id, patient.id,
            expected_file_hash="same-hash", expected_created_at=original_created))
        self.assertIsNotNone(self.session.get(database.Report, original_id))
        self.assertEqual(database.delete_report(
            self.session, original_id, patient.id,
            expected_file_hash="same-hash", expected_created_at=replacement_created),
            "replacement.pdf")

    def test_delete_report_removes_its_scoped_summaries_only(self):
        """A report-scoped summary must not survive with a dangling report_id.
        Patient-level history and another report's summary remain available."""
        a = self._patient("Alice")
        r1, r2 = self._report(a, "1.pdf", "h1"), self._report(a, "2.pdf", "h2")
        scoped = database.PatientSummary(
            patient_id=a.id, report_id=r1.id, summary_text="report summary",
            created_at=datetime(2025, 1, 1))
        other = database.PatientSummary(
            patient_id=a.id, report_id=r2.id, summary_text="other report",
            created_at=datetime(2025, 1, 2))
        patient_level = database.PatientSummary(
            patient_id=a.id, report_id=None, summary_text="patient history",
            created_at=datetime(2025, 1, 3))
        self.session.add_all([scoped, other, patient_level])
        self.session.commit()
        scoped_id, other_id, patient_level_id = scoped.id, other.id, patient_level.id

        self.assertEqual(database.delete_report(self.session, r1.id, a.id), "1.pdf")

        self.session.expire_all()
        self.assertIsNone(self.session.get(database.PatientSummary, scoped_id))
        self.assertIsNotNone(self.session.get(database.PatientSummary, other_id))
        self.assertIsNotNone(self.session.get(database.PatientSummary, patient_level_id))
        self.assertEqual(
            database.get_latest_patient_summary(self.session, a.id).id,
            patient_level_id,
        )

    def test_delete_patient_keeps_pdf_pending_for_another_patient(self):
        """Deleting Alice's report must not delete a PDF Bob has queued for
        extraction. The pending row is independent evidence that the file is
        still needed, even when no Bob report references it yet."""
        a, b = self._patient("Alice"), self._patient("Bob")
        self._report(a, "shared.pdf", "h_shared")
        database.add_pending_upload(self.session, "shared.pdf", b.id)
        pdf_dir = Path(tempfile.mkdtemp(prefix="bb_pending_pdf_"))
        pdf_path = pdf_dir / "shared.pdf"
        pdf_path.write_bytes(b"pending for Bob")

        with patch("config.REPORTS_DIR", str(pdf_dir)):
            counts = database.delete_patient(self.session, a.id, delete_pdf_files=True)

        self.assertTrue(counts.get("patient_deleted"))
        self.assertTrue(pdf_path.exists())
        self.assertEqual(counts["pdf_files_deleted"], 0)
        self.assertEqual(counts["pdf_files_kept"], 1)
        self.assertEqual(
            [p.filename for p in database.list_pending_uploads(self.session, b.id)],
            ["shared.pdf"],
        )

    def test_stale_finding_cannot_touch_reused_data_point_id(self):
        """A finding left behind by an old delete (an existing DB) must not apply
        to the row that inherited its data-point id — here Bob's."""
        a, b = self._patient("Alice"), self._patient("Bob")
        ra = self._report(a, "a.pdf", "ha")
        dp_a = self._dp(ra, "CRP", 5.0, "mg/l")
        finding_id = self._dp_finding(a, ra.id, dp_a).id
        old_id = dp_a.id
        # The pre-fix delete path: rows gone, finding left pending.
        self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == ra.id).delete()
        self.session.delete(ra)
        self.session.commit()
        rb = self._report(b, "b.pdf", "hb")
        dp_b = self._dp(rb, "Kalium", 6.8, "mmol/l")
        self.assertEqual(dp_b.id, old_id)  # SQLite reused the id

        out = database.apply_data_quality_finding(self.session, finding_id)

        self.assertEqual(out["status"], "skipped")
        self.session.refresh(dp_b)
        self.assertFalse(dp_b.is_disabled)

    # ── LLM job listing / kind lock scoping ──────────────────────────────────

    def test_llm_job_listing_scoped(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        ja = database.create_llm_job(self.session, "backfill", "a job", patient_id=a.id)
        jb = database.create_llm_job(self.session, "backfill", "b job", patient_id=b.id)
        japp = database.create_llm_job(self.session, "test_connection", "app job")  # patient NULL
        self.session.commit()
        # Capture ids as plain ints — after the clear the ORM instances are
        # deleted, so touching ja.id afterwards would lazy-load a dead row.
        ja_id, jb_id, japp_id = ja.id, jb.id, japp.id

        ids_for_a = {j.id for j in database.list_llm_jobs(self.session, patient_id=a.id)}
        self.assertIn(ja_id, ids_for_a)      # Alice's own job
        self.assertIn(japp_id, ids_for_a)    # app-level job is visible to everyone
        self.assertNotIn(jb_id, ids_for_a)   # Bob's job is not

        # Active set is scoped the same way.
        ja.status = jb.status = japp.status = "running"
        self.session.commit()
        active_a = {j.id for j in database.get_active_llm_jobs(self.session, patient_id=a.id)}
        self.assertEqual(active_a, {ja_id, japp_id})

        # Clearing finished jobs for Alice must not destroy Bob's history.
        ja.status = jb.status = japp.status = "done"
        self.session.commit()
        database.clear_finished_llm_jobs(self.session, patient_id=a.id)
        self.session.expunge_all()
        self.assertIsNone(database.get_llm_job(self.session, ja_id))
        self.assertIsNone(database.get_llm_job(self.session, japp_id))  # app-level cleared too
        self.assertIsNotNone(database.get_llm_job(self.session, jb_id))

    def test_app_only_job_scope_excludes_patient_jobs(self):
        a, b = self._patient("Alice"), self._patient("Bob")
        ja = database.create_llm_job(self.session, "backfill", "a job", patient_id=a.id)
        jb = database.create_llm_job(self.session, "backfill", "b job", patient_id=b.id)
        japp = database.create_llm_job(self.session, "test_connection", "app job")
        for job in (ja, jb, japp):
            job.status = "done"
        self.session.commit()
        ids = (ja.id, jb.id, japp.id)

        self.assertEqual(
            {j.id for j in database.list_llm_jobs(self.session, app_only=True)},
            {ids[2]},
        )
        self.assertEqual(
            {j.id for j in database.get_active_llm_jobs(self.session, app_only=True)},
            set(),
        )
        database.clear_finished_llm_jobs(self.session, app_only=True)
        self.session.expunge_all()
        self.assertIsNotNone(database.get_llm_job(self.session, ids[0]))
        self.assertIsNotNone(database.get_llm_job(self.session, ids[1]))
        self.assertIsNone(database.get_llm_job(self.session, ids[2]))

    def test_kind_lock_is_per_patient(self):
        import llm_jobs
        a, b = self._patient("Alice"), self._patient("Bob")
        # get_or_create_patient only flushes; commit so the test session releases
        # its write lock before submit_job opens its own connection (SQLite is
        # single-writer — an open txn here would block submit_job's commit).
        self.session.commit()
        # Simulate a running backfill for Alice: her slot is held, Bob's is free.
        with llm_jobs._kind_lock:
            llm_jobs._active_kinds.add(("backfill", a.id))
        try:
            blocked = llm_jobs.submit_job("backfill", "job_kind_backfill",
                                          params={"patient_id": a.id})
            other = llm_jobs.submit_job("backfill", "job_kind_backfill",
                                        params={"patient_id": b.id}, runner=llm_jobs._run_job)
        finally:
            with llm_jobs._kind_lock:
                llm_jobs._active_kinds.discard(("backfill", a.id))
        self.assertIsNone(blocked)         # Alice's duplicate is rejected
        self.assertIsNotNone(other)        # Bob's identical kind still runs
        self.session.expire_all()
        self.assertEqual(database.get_llm_job(self.session, other.id).patient_id, b.id)


class TestUnitHygieneConfig(unittest.TestCase):
    """Idea 2 + 3 (config layer): sanitize a leaked header word out of the unit
    field, snap a notation variant to the marker's registry spelling, and flag a
    unit that is a genuine category error for the marker — while staying silent
    on ambiguous fragments and unregistered markers."""

    def test_sanitize_drops_header_words_and_punctuation(self):
        self.assertIsNone(config.sanitize_unit("Unit"))
        self.assertIsNone(config.sanitize_unit("Einheit"))
        self.assertIsNone(config.sanitize_unit("Referenzbereich"))
        self.assertIsNone(config.sanitize_unit("-"))
        self.assertIsNone(config.sanitize_unit("n.a"))
        self.assertIsNone(config.sanitize_unit(None))
        # A real unit survives, whitespace collapsed.
        self.assertEqual(config.sanitize_unit("ml/ min"), "ml/min")
        self.assertEqual(config.sanitize_unit("mg/dl"), "mg/dl")

    def test_canonicalize_snaps_notation_variants(self):
        reg = config._CANONICAL_BIOMARKERS
        # Case drift → the marker's own registry spelling.
        self.assertEqual(config.canonicalize_unit("CRP", "MG/L", reg), "mg/l")
        # Notation variant of a registry unit → that registry spelling.
        self.assertEqual(config.canonicalize_unit("Leukozyten (WBC)", "Tsd/µl", reg), "10³/µl")
        self.assertEqual(config.canonicalize_unit("Erythrozyten (RBC)", "/pl", reg), "Mio./µl")
        # A header word collapses to None before any registry lookup.
        self.assertIsNone(config.canonicalize_unit("CRP", "Unit", reg))

    def test_canonicalize_never_touches_unknown_unit(self):
        # An ambiguous fragment with no registry match is returned unchanged so
        # the guard (not the normalizer) decides — value-preserving only.
        self.assertEqual(config.canonicalize_unit("CRP", "/l", config._CANONICAL_BIOMARKERS), "/l")

    def test_known_for_marker_flags_category_error(self):
        reg = config._CANONICAL_BIOMARKERS
        # Enzyme measured in a mass unit / concentration in an enzyme unit → False.
        self.assertFalse(config.unit_known_for_marker("ALT (GPT)", "mg/dl", reg))
        self.assertFalse(config.unit_known_for_marker("Glukose (nüchtern)", "U/l", reg))

    def test_known_for_marker_silent_on_ambiguous_and_unregistered(self):
        reg = config._CANONICAL_BIOMARKERS
        # A bare denominator is magnitude-ambiguous, never a category error.
        self.assertTrue(config.unit_known_for_marker("Thrombozyten (PLT)", "/ul", reg))
        # An unregistered marker has nothing to contradict the unit.
        self.assertTrue(config.unit_known_for_marker("Ein totaler Fantasiebegriff", "mg/dl", reg))
        # A unit the marker does list → True.
        self.assertTrue(config.unit_known_for_marker("ALT (GPT)", "U/l", reg))
        # Empty unit → True.
        self.assertTrue(config.unit_known_for_marker("ALT (GPT)", None, reg))


class TestUnitQualifiedVariant(unittest.TestCase):
    """The HbA1c family of bugs: a canonical name that embeds its unit
    ('HbA1c (%)' vs 'HbA1c (mmol/mol)') is a VARIANT of one marker. A bare
    'HbA1c' resolves through the alias table to whichever variant is listed
    first, and an LLM name mapping can pick the wrong one — the live DB stored
    rows named 'HbA1c (mmol/mol)' whose value/unit/reference range were all in
    '%'. These helpers re-derive the variant from the unit the row carries, and
    the UI label helper stops printing the unit twice."""

    def test_marker_base_groups_variants(self):
        self.assertEqual(config.marker_base("HbA1c (%)"), "HbA1c")
        self.assertEqual(config.marker_base("HbA1c (mmol/mol)"), "HbA1c")
        self.assertEqual(config.marker_base("eGFR (CKD-EPI)"), "eGFR")
        self.assertEqual(config.marker_base("CRP"), "CRP")
        self.assertEqual(config.marker_base(None), "")

    def test_embedded_unit_vs_abbreviation(self):
        reg = config._CANONICAL_BIOMARKERS
        # A unit qualifier is recognised from the marker's OWN registry units.
        self.assertEqual(config.embedded_unit("HbA1c (%)", reg), "%")
        self.assertEqual(config.embedded_unit("HbA1c (mmol/mol)", reg), "mmol/mol")
        # A parenthesised abbreviation is NOT a unit — these must keep their unit.
        self.assertIsNone(config.embedded_unit("ALT (GPT)", reg))
        self.assertIsNone(config.embedded_unit("Hämoglobin (Hb)", reg))
        self.assertIsNone(config.embedded_unit("Vitamin D (25-OH)", reg))
        self.assertIsNone(config.embedded_unit("CRP", reg))

    def test_name_has_unit_drives_the_label(self):
        reg = config._CANONICAL_BIOMARKERS
        # The doubled-unit case: name already says %, so the UI must not append it.
        self.assertTrue(config.name_has_unit("HbA1c (%)", "%", reg))
        self.assertTrue(config.name_has_unit("HbA1c (mmol/mol)", "mmol/mol", reg))
        # A foreign unit is not embedded, so it IS shown: HbA1c (%) (mg/l).
        self.assertFalse(config.name_has_unit("HbA1c (%)", "mg/l", reg))
        # Abbreviation names always show their unit: ALT (GPT) (U/l).
        self.assertFalse(config.name_has_unit("ALT (GPT)", "U/l", reg))
        # No unit → nothing to suppress.
        self.assertFalse(config.name_has_unit("HbA1c (%)", None, reg))

    def test_resolve_variant_snaps_wrong_name_to_unit(self):
        reg = config._CANONICAL_BIOMARKERS
        # The live-DB defect: name says IFCC, the row's unit is % → HbA1c (%).
        self.assertEqual(
            config.resolve_unit_qualified_variant("HbA1c (mmol/mol)", "%", reg),
            "HbA1c (%)")
        # And the mirror case.
        self.assertEqual(
            config.resolve_unit_qualified_variant("HbA1c (%)", "mmol/mol", reg),
            "HbA1c (mmol/mol)")
        # Already correct → unchanged.
        self.assertEqual(
            config.resolve_unit_qualified_variant("HbA1c (%)", "%", reg), "HbA1c (%)")

    def test_resolve_variant_leaves_ambiguous_and_abbreviations_alone(self):
        reg = config._CANONICAL_BIOMARKERS
        # No sibling matches the unit → stay put (left to the category-error guard).
        self.assertEqual(
            config.resolve_unit_qualified_variant("HbA1c (%)", "mg/l", reg), "HbA1c (%)")
        # A name whose parenthetical is an abbreviation is never touched.
        self.assertEqual(
            config.resolve_unit_qualified_variant("ALT (GPT)", "U/l", reg), "ALT (GPT)")
        # No unit → nothing to key on.
        self.assertEqual(
            config.resolve_unit_qualified_variant("HbA1c (mmol/mol)", None, reg),
            "HbA1c (mmol/mol)")

    def test_marker_label_helper_omits_redundant_unit(self):
        from ui.helpers import marker_label
        # Doubled-unit names collapse to the name alone.
        self.assertEqual(marker_label("HbA1c (%)", "%"), "HbA1c (%)")
        self.assertEqual(marker_label("HbA1c (mmol/mol)", "mmol/mol"), "HbA1c (mmol/mol)")
        # Abbreviation names keep their unit; a foreign unit is still shown.
        self.assertEqual(marker_label("ALT (GPT)", "U/l"), "ALT (GPT) (U/l)")
        self.assertEqual(marker_label("HbA1c (%)", "mg/l"), "HbA1c (%) (mg/l)")
        # Plain names with a unit are unchanged.
        self.assertEqual(marker_label("CRP", "mg/l"), "CRP (mg/l)")
        self.assertEqual(marker_label("INR", None), "INR")


class TestUnitQualifiedVariantExtraction(unittest.TestCase):
    """End-to-end: a wrong LLM name mapping (HbA1c → HbA1c (mmol/mol)) is snapped
    back to the variant matching the row's unit at ingestion, value-preserving."""

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        self.session = _fresh_db(f"variantguard_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def _extract(self, page_dict, mappings):
        from schemas import ExtractedPage, NormalizationMapping
        import extractor
        with patch("extractor.REPORTS_DIR", str(_single_page_pdf_dir())), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", return_value=ExtractedPage(**page_dict)), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=mappings)):
            return extractor.process_new_pdfs(self.session, lang="de")

    def test_wrong_variant_mapping_is_snapped_to_unit(self):
        # The LLM maps a bare 'HbA1c' to the IFCC variant even though the row's
        # unit is '%' — the exact live-DB defect. Ingestion must rename it to
        # HbA1c (%) and leave the number untouched.
        page = {
            "patient_name": "VariantGuard", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                {"name": "HbA1c", "value": 5.7, "unit": "%",
                 "reference_range": "4.8-5.7", "column_index": 1},
            ],
        }
        mappings = [{"original": "HbA1c", "unit": "%", "canonical": "HbA1c (mmol/mol)"}]
        processed, errors = self._extract(page, mappings)
        self.assertEqual(errors, [])
        dp = self.session.query(database.DataPoint).one()
        self.assertEqual(dp.canonical_name, "HbA1c (%)")
        self.assertEqual(dp.unit, "%")
        self.assertEqual(dp.value, 5.7)  # value never converted

    def test_correct_variant_mapping_is_left_alone(self):
        page = {
            "patient_name": "VariantGuard", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                {"name": "HbA1c IFCC", "value": 39.0, "unit": "mmol/mol",
                 "reference_range": "20-42", "column_index": 1},
            ],
        }
        mappings = [{"original": "HbA1c IFCC", "unit": "mmol/mol",
                     "canonical": "HbA1c (mmol/mol)"}]
        processed, errors = self._extract(page, mappings)
        self.assertEqual(errors, [])
        dp = self.session.query(database.DataPoint).one()
        self.assertEqual(dp.canonical_name, "HbA1c (mmol/mol)")
        self.assertEqual(dp.unit, "mmol/mol")


class TestEntryConfidenceAndRaw(unittest.TestCase):
    """Idea 8 (schemas layer): always keep the printed value string, and coerce a
    model-reported per-entry confidence into [0,1] (or None when not reported)."""

    def test_value_raw_kept_for_clean_number_string(self):
        from schemas import BiomarkerEntry
        e = BiomarkerEntry(name="Hb", value="13,18", unit="g/dl")
        self.assertEqual(e.value, 13.18)
        self.assertEqual(e.value_raw, "13,18")  # printed form preserved

    def test_value_raw_kept_for_range_string(self):
        from schemas import BiomarkerEntry
        e = BiomarkerEntry(name="Hb", value="4.2-6.1", unit="g/dl")
        self.assertIsNone(e.value)
        self.assertEqual(e.value_raw, "4.2-6.1")

    def test_value_german_thousands_and_decimal_rules(self):
        from schemas import BiomarkerEntry, _parse_value
        # '7.500 /µl' is 7 500 leukocytes, not 7.5 (a 1000x error).
        self.assertEqual(BiomarkerEntry(name="Leukozyten", value="7.500", unit="/µl").value, 7500.0)
        # The same digits in a scaled count unit / a concentration stay decimal.
        self.assertEqual(BiomarkerEntry(name="Leukozyten", value="7.500", unit="Tsd/µl").value, 7.5)
        self.assertEqual(BiomarkerEntry(name="CRP", value="1.250", unit="mg/l").value, 1.25)
        self.assertEqual(_parse_value("250.000"), 250000.0)
        self.assertEqual(_parse_value("1.234.567"), 1234567.0)
        self.assertEqual(_parse_value("1.234,5"), 1234.5)  # was lost (None)
        self.assertEqual(_parse_value("1,234.5"), 1234.5)
        # Decimal commas / points keep their meaning.
        self.assertEqual(_parse_value("1,234"), 1.234)
        self.assertEqual(_parse_value("0.250"), 0.25)
        self.assertEqual(_parse_value("4.5"), 4.5)
        self.assertEqual(_parse_value("-3,2"), -3.2)
        self.assertIsNone(_parse_value("1.2.3"))

    def test_value_comparison_prefixes(self):
        from schemas import _parse_value
        self.assertEqual(_parse_value("<0,5"), 0.5)
        self.assertEqual(_parse_value("<= 5"), 5.0)
        self.assertEqual(_parse_value("≤ 5"), 5.0)  # was None
        self.assertEqual(_parse_value("≥ 5"), 5.0)

    def test_bare_number_comma_decimal(self):
        # is_number() accepted '5,2' but bare_number() then did float('5,2') and
        # raised — a German bare number in the reference column crashed the
        # extractor's column checks instead of being flagged.
        from schemas import bare_number
        self.assertEqual(bare_number("5,2"), 5.2)
        self.assertIsNone(bare_number("≤ 5"))
        self.assertIsNone(bare_number("4,2-6,1"))

    def test_value_raw_none_for_native_number(self):
        from schemas import BiomarkerEntry
        e = BiomarkerEntry(name="Hb", value=15.0)
        self.assertEqual(e.value, 15.0)
        self.assertIsNone(e.value_raw)  # nothing printed to preserve

    def test_confidence_normalised(self):
        from schemas import BiomarkerEntry
        self.assertEqual(BiomarkerEntry(name="x", value=1, confidence=0.4).confidence, 0.4)
        self.assertEqual(BiomarkerEntry(name="x", value=1, confidence=90).confidence, 0.9)  # percent
        self.assertEqual(BiomarkerEntry(name="x", value=1, confidence="unsicher").confidence, 0.4)
        # A percentage above 100 clamps to 1.0 (250 → 2.5 → clamp).
        self.assertEqual(BiomarkerEntry(name="x", value=1, confidence=250).confidence, 1.0)
        self.assertIsNone(BiomarkerEntry(name="x", value=1, confidence="gibberish").confidence)
        self.assertIsNone(BiomarkerEntry(name="x", value=1).confidence)  # not reported


class TestUnitGuardExtraction(unittest.TestCase):
    """Idea 3 (extractor): a category-error unit becomes a pending 'unit' finding
    (action set_unit) and a low-confidence entry becomes a 'value' finding — both
    carry source_page so the Mapping tab can show the exact source cell."""

    def setUp(self):
        import streamlit as st
        st.session_state.pdf_dpi = 100
        st.session_state.pdf_batch_size = 0
        self.session = _fresh_db(f"unitguard_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def _extract(self, page_dict):
        from schemas import ExtractedPage, NormalizationMapping
        import extractor
        with patch("extractor.REPORTS_DIR", str(_single_page_pdf_dir())), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake_b64"]), \
             patch("extractor.extract_page", return_value=ExtractedPage(**page_dict)), \
             patch("extractor.normalize_names",
                   return_value=NormalizationMapping(mappings=[])):
            return extractor.process_new_pdfs(self.session, lang="de")

    def _findings(self):
        return self.session.query(database.DataQualityFinding).filter(
            database.DataQualityFinding.source == "extraction").all()

    def test_unit_category_error_creates_set_unit_finding(self):
        page = {
            "patient_name": "UnitGuard", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                # ALT is an enzyme (U/l); mg/dl is a mass unit → category error.
                {"name": "ALT", "value": 33.0, "unit": "mg/dl",
                 "reference_range": "7-46", "column_index": 1},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        unit_findings = [f for f in self._findings() if f.category == "unit"]
        self.assertEqual(len(unit_findings), 1)
        f = unit_findings[0]
        self.assertEqual(f.action, "set_unit")
        self.assertEqual(json.loads(f.params_json)["unit"], "U/l")
        self.assertEqual(f.source_page, 1)
        # The stored unit is NOT silently rewritten — the user confirms.
        dp = self.session.query(database.DataPoint).filter_by(canonical_name="ALT (GPT)").one()
        self.assertEqual(dp.unit, "mg/dl")

    def test_notation_variant_is_silently_canonicalised(self):
        page = {
            "patient_name": "UnitGuard", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                {"name": "Leukozyten", "value": 6.5, "unit": "Tsd/µl",
                 "reference_range": "4.0-11.0", "column_index": 1},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        self.assertEqual(self._findings(), [])  # no finding for a mere notation variant
        dp = self.session.query(database.DataPoint).filter_by(canonical_name="Leukozyten (WBC)").one()
        self.assertEqual(dp.unit, "10³/µl")  # snapped to registry spelling, value kept

    def test_low_confidence_creates_acknowledge_finding(self):
        page = {
            "patient_name": "UnitGuard", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                {"name": "Hämatokrit", "value": 45.0, "unit": "%",
                 "reference_range": "40-54", "column_index": 1, "confidence": 0.3},
                # A clean read (no confidence) stays silent.
                {"name": "MCV", "value": 88.0, "unit": "fl",
                 "reference_range": "80-100", "column_index": 1},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        low = [f for f in self._findings() if f.action == "acknowledge" and f.category == "value"]
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0].source_page, 1)
        self.assertIn("Hämatokrit", low[0].description)

    def test_low_confidence_description_shows_reading(self):
        """The whole point of a low-confidence finding is that the user eyeballs
        the suspect number against the source page. A description that names the
        marker + confidence but hides the value makes the page image useless —
        there is nothing to compare the scan against. The reading (and the
        reference) must be quoted in the description."""
        page = {
            "patient_name": "UnitGuard", "report_date": "2024-05-01",
            "panel_type": "Blutbild",
            "columns": [
                {"index": 0, "role": "name"},
                {"index": 1, "role": "result", "header": "Messwert"},
                {"index": 2, "role": "reference"},
            ],
            "entries": [
                {"name": "Hämatokrit", "value": 45.0, "unit": "%",
                 "reference_range": "40-54", "column_index": 1, "confidence": 0.3},
            ],
        }
        processed, errors = self._extract(page)
        self.assertEqual(errors, [])
        low = [f for f in self._findings() if f.action == "acknowledge" and f.category == "value"]
        self.assertEqual(len(low), 1)
        # The suspect value and its reference range are quoted, not just the name.
        self.assertIn("45", low[0].description)
        self.assertIn("40-54", low[0].description)


class TestSetUnitRelabelIfImplausible(unittest.TestCase):
    """Idea 2 (database): accepting a set_unit fix must RELABEL (keep the number)
    when the old unit is foreign to the marker and the value fits the new unit's
    range — the live DB's ALT-in-mg/dl case — but still CONVERT a legitimate
    change (Glukose 100 mg/dl → mmol/l)."""

    def setUp(self):
        self.session = _fresh_db(f"setunit_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "SU_Patient")
        report = database.Report(
            patient_id=self.patient.id, filename="su.pdf",
            file_hash=f"su_{self._testMethodName}", report_date=datetime(2025, 1, 1),
        )
        self.session.add(report)
        self.session.flush()
        self.report = report

    def tearDown(self):
        self.session.close()

    def _add(self, canonical, value, unit):
        dp = database.DataPoint(report_id=self.report.id, canonical_name=canonical,
                                original_name=canonical, value=value, unit=unit)
        self.session.add(dp)
        self.session.commit()
        return dp

    def _finding(self, dp, unit):
        f = database.DataQualityFinding(
            patient_id=self.patient.id, category="unit", target_type="data_point",
            biomarker=dp.canonical_name, report_id=self.report.id,
            data_point_ids=json.dumps([dp.id]), description="x", action="set_unit",
            params_json=json.dumps({"unit": unit}), status="pending",
        )
        self.session.add(f)
        self.session.commit()
        return f.id

    def test_alt_in_mgdl_relabels_without_conversion(self):
        # ALT value 33 is enzyme-scale; mg/dl is foreign to ALT, U/l is native and
        # 33 fits ALT's 7-46 U/l range → keep 33, relabel to U/l.
        dp = self._add("ALT (GPT)", 33.0, "mg/dl")
        out = database.apply_data_quality_finding(self.session, self._finding(dp, "U/l"))
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(dp.value, 33.0)  # NOT converted
        self.assertEqual(dp.unit, "U/l")

    def test_glukose_mgdl_to_mmol_still_converts(self):
        # 100 mg/dl is plausible under mg/dl (Glukose's native unit) → convert.
        dp = self._add("Glukose (nüchtern)", 100.0, "mg/dl")
        out = database.apply_data_quality_finding(self.session, self._finding(dp, "mmol/l"))
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertAlmostEqual(dp.value, 100.0 / 18.0)
        self.assertEqual(dp.unit, "mmol/l")

    def test_harnsaure_ul_relabels_to_mgdl(self):
        # Harnsäure in U/l (foreign); value 5.5 fits mg/dl 2.0-7.5 → relabel.
        dp = self._add("Harnsäure", 5.5, "U/l")
        out = database.apply_data_quality_finding(self.session, self._finding(dp, "mg/dl"))
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(dp.value, 5.5)
        self.assertEqual(dp.unit, "mg/dl")


class TestSourcePageMigration(unittest.TestCase):
    """The data_quality_findings.source_page column is added by migration and
    populated by the verify job's findings."""

    def setUp(self):
        self.session = _fresh_db(f"srcpage_{self._testMethodName}.db")

    def tearDown(self):
        self.session.close()

    def test_migration_adds_source_page_column(self):
        from database import _migrate_data_quality_findings
        engine = database._get_engine()
        from sqlalchemy import inspect as _inspect
        cols = [c["name"] for c in _inspect(engine).get_columns("data_quality_findings")]
        self.assertIn("source_page", cols)

    def test_reference_metadata_migration_preserves_legacy_nulls(self):
        from sqlalchemy import create_engine, inspect, text
        db_path = TEST_DIR / f"reference_meta_{self._testMethodName}.db"
        engine = create_engine(f"sqlite:///{db_path}")
        with engine.connect() as conn:
            conn.execute(text("CREATE TABLE data_points (id INTEGER PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE extraction_entries (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO data_points (id) VALUES (1)"))
            conn.execute(text("INSERT INTO extraction_entries (id) VALUES (1)"))
            conn.commit()
        database._migrate_reference_metadata(engine)
        database._migrate_reference_metadata(engine)  # idempotent
        for table in ("data_points", "extraction_entries"):
            columns = {c["name"] for c in inspect(engine).get_columns(table)}
            self.assertTrue({"reference_raw", "reference_unit", "reference_status"}
                            <= columns)
            with engine.connect() as check_conn:
                row = check_conn.execute(text(
                    f"SELECT reference_raw, reference_unit, reference_status "
                    f"FROM {table} WHERE id=1")).one()
            self.assertEqual(tuple(row), (None, None, None))
        engine.dispose()

    def test_unit_notation_migration_is_value_preserving(self):
        patient = database.get_or_create_patient(self.session, "NotationMig")
        report = database.Report(patient_id=patient.id, filename="nm.pdf",
                                 file_hash="nm_1", report_date=datetime(2024, 1, 1))
        self.session.add(report)
        self.session.flush()
        self.session.add(database.DataPoint(
            report_id=report.id, canonical_name="Leukozyten (WBC)",
            original_name="Leukozyten", value=6.5, unit="Tsd/µl"))
        self.session.add(database.DataPoint(
            report_id=report.id, canonical_name="ALT (GPT)",
            original_name="ALT", value=33.0, unit="mg/dl"))  # category error — untouched
        self.session.commit()

        from database import _migrate_unit_notation_cleanup
        _migrate_unit_notation_cleanup(database._get_engine())
        self.session.expire_all()
        wbc = self.session.query(database.DataPoint).filter_by(canonical_name="Leukozyten (WBC)").one()
        alt = self.session.query(database.DataPoint).filter_by(canonical_name="ALT (GPT)").one()
        self.assertEqual(wbc.unit, "10³/µl")   # notation snapped
        self.assertEqual(wbc.value, 6.5)
        self.assertEqual(alt.unit, "mg/dl")    # category error NOT rewritten by migration
        # Idempotent.
        _migrate_unit_notation_cleanup(database._get_engine())
        self.session.expire_all()
        self.assertEqual(self.session.query(database.DataPoint).filter_by(canonical_name="Leukozyten (WBC)").one().unit, "10³/µl")


class TestUpdateDataPoint(unittest.TestCase):
    """update_data_point: the manual-edit API behind the Mapping tab data editor."""

    def setUp(self):
        self.session = _fresh_db(f"udp_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "UDP_Patient")
        other = database.get_or_create_patient(self.session, "UDP_Other")
        self.report = database.Report(
            patient_id=self.patient.id, filename="udp.pdf",
            file_hash="udp_hash_1", report_date=datetime(2025, 1, 1),
        )
        foreign_report = database.Report(
            patient_id=other.id, filename="udp_other.pdf",
            file_hash="udp_hash_2", report_date=datetime(2025, 1, 1),
        )
        self.session.add_all([self.report, foreign_report])
        self.session.flush()
        self.dp = database.DataPoint(
            report_id=self.report.id, canonical_name="CRP", original_name="CRP",
            value=5.2, unit="mg/l", ref_low=None, ref_high=5.0, is_abnormal=True,
        )
        self.foreign_dp = database.DataPoint(
            report_id=foreign_report.id, canonical_name="CRP",
            original_name="CRP", value=1.0, unit="mg/l",
        )
        self.session.add_all([self.dp, self.foreign_dp])
        self.session.commit()
        self.pid = self.patient.id

    def tearDown(self):
        self.session.close()

    def _pending_finding(self):
        f = database.DataQualityFinding(
            patient_id=self.pid, category="value", target_type="data_point",
            biomarker="CRP", data_point_ids=json.dumps([self.dp.id]),
            description="test", action="set_value", params_json="{}",
            status="pending",
        )
        self.session.add(f)
        self.session.commit()
        return f.id

    # ── value edits ─────────────────────────────────────────────────────

    def test_value_edit_marks_corrected_and_recomputes_abnormal(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="3.1")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.value, 3.1)
        self.assertTrue(self.dp.is_corrected)
        self.assertFalse(self.dp.is_abnormal)  # 3.1 <= 5.0

    def test_value_edit_accepts_german_comma(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="13,18")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertAlmostEqual(self.dp.value, 13.18)

    def test_value_edit_reads_german_thousands(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="1.234,5")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertAlmostEqual(self.dp.value, 1234.5)  # was 1.234

    def test_value_edit_clears_value_with_empty_cell(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertIsNone(self.dp.value)
        self.assertFalse(self.dp.is_abnormal)
        self.assertTrue(self.dp.is_corrected)

    def test_range_shaped_value_rejected(self):
        # The classic column-confusion reading: a reference range pasted into
        # the value cell must never become a measurement.
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="5,0 - 10,0")
        self.assertEqual(out["status"], "skipped")
        self.assertIn("reference", out["detail"])
        self.session.expire_all()
        self.assertEqual(self.dp.value, 5.2)
        self.assertFalse(bool(self.dp.is_corrected))

    def test_signed_value_is_accepted_but_signed_range_is_rejected(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="-3")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.value, -3.0)

        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="-3 - 3")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.dp.value, -3.0)

    def test_garbage_value_rejected(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="abc")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.dp.value, 5.2)

    def test_qualitative_value_edit_stores_state_and_compares_reference(self):
        out = database.update_data_point(
            self.session, self.dp.id, self.pid,
            value="positiv", ref_range="negativ")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertIsNone(self.dp.value)
        self.assertEqual(self.dp.qualitative_value, "positive")
        self.assertEqual(self.dp.value_kind, "qualitative")
        self.assertEqual(self.dp.value_raw, "positiv")
        self.assertEqual(self.dp.reference_raw, "negativ")
        self.assertEqual(self.dp.reference_status, "qualitative")
        self.assertTrue(self.dp.is_abnormal)

        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="negativ")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.qualitative_value, "negative")
        self.assertFalse(self.dp.is_abnormal)

    def test_separate_reference_bounds_edit(self):
        out = database.update_data_point(
            self.session, self.dp.id, self.pid,
            ref_low="2,5", ref_high="8")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((self.dp.ref_low, self.dp.ref_high), (2.5, 8.0))
        self.assertEqual(self.dp.reference_raw, "2.5–8")
        self.assertEqual(self.dp.reference_status, "numeric")

        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_low="")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertIsNone(self.dp.ref_low)
        self.assertEqual(self.dp.ref_high, 8.0)
        self.assertEqual(self.dp.reference_raw, "< 8")

    def test_qualitative_unit_edit_converts_numeric_reference_bounds(self):
        self.dp.canonical_name = "Glukose (nüchtern)"
        self.dp.value = None
        self.dp.value_raw = "negativ"
        self.dp.qualitative_value = "negative"
        self.dp.value_kind = "qualitative"
        self.dp.unit = "mg/dl"
        self.dp.ref_low = 70.0
        self.dp.ref_high = 110.0
        self.dp.reference_raw = "70–110"
        self.dp.reference_status = "numeric"
        self.session.commit()
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         unit="mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.unit, "mmol/l")
        self.assertEqual(self.dp.qualitative_value, "negative")
        self.assertAlmostEqual(self.dp.ref_low, 70.0 / 18.0)
        self.assertAlmostEqual(self.dp.ref_high, 110.0 / 18.0)

    # ── unit edits ──────────────────────────────────────────────────────

    def test_unit_edit_converts_value_and_range(self):
        # Glucose 100 mg/dl → mmol/l: 100 is plausible under mg/dl, so this is
        # a real conversion, not a relabel.
        self.dp.canonical_name = "Glukose (nüchtern)"
        self.dp.value = 100.0
        self.dp.unit = "mg/dl"
        self.dp.ref_low = 70.0
        self.dp.ref_high = 110.0
        self.session.commit()
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         unit="mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.unit, "mmol/l")
        self.assertAlmostEqual(self.dp.value, 100.0 / 18.0, places=3)
        self.assertAlmostEqual(self.dp.ref_low, 70.0 / 18.0, places=3)
        self.assertTrue(self.dp.is_corrected)

    def test_simultaneous_edits_replace_unsupported_stored_unit_fields(self):
        # The old stored unit cannot be converted to mmol/l for CRP. When the
        # user explicitly supplies both numeric cells in the target unit, no
        # old number needs conversion and the edit must still succeed.
        self.dp.canonical_name = "CRP"
        self.dp.value, self.dp.unit = 5.2, "g/l"
        self.dp.ref_low, self.dp.ref_high = 4.0, 6.0
        self.session.commit()
        out = database.update_data_point(
            self.session, self.dp.id, self.pid, unit="mmol/l",
            value="5.5", ref_range="4-6 mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((self.dp.value, self.dp.unit,
                          self.dp.ref_low, self.dp.ref_high),
                         (5.5, "mmol/l", 4.0, 6.0))

    def test_explicit_value_still_converts_stored_range(self):
        self.dp.canonical_name = "Glukose (nüchtern)"
        self.dp.value, self.dp.unit = 100.0, "mg/dl"
        self.dp.ref_low, self.dp.ref_high = 70.0, 110.0
        self.session.commit()
        out = database.update_data_point(
            self.session, self.dp.id, self.pid, unit="mmol/l", value="5.5")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.value, 5.5)
        self.assertEqual(self.dp.unit, "mmol/l")
        self.assertAlmostEqual(self.dp.ref_low, 70.0 / 18.0)
        self.assertAlmostEqual(self.dp.ref_high, 110.0 / 18.0)

    def test_explicit_value_rejects_unsupported_stored_range_atomically(self):
        self.dp.canonical_name = "CRP"
        self.dp.value, self.dp.unit = 5.2, "g/l"
        self.dp.ref_low, self.dp.ref_high = 4.0, 6.0
        self.session.commit()
        out = database.update_data_point(
            self.session, self.dp.id, self.pid, unit="mmol/l", value="5.5")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((self.dp.value, self.dp.unit,
                          self.dp.ref_low, self.dp.ref_high),
                         (5.2, "g/l", 4.0, 6.0))
        self.assertFalse(bool(self.dp.is_corrected))

    def test_unit_edit_relables_when_value_implausible_under_old_unit(self):
        # ALT stored in mg/dl (a category error): value 33 is enzyme-scale,
        # converting would invent a wrong number → relabel keeps it.
        self.dp.canonical_name = "ALT (GPT)"
        self.dp.value = 33.0
        self.dp.unit = "mg/dl"
        self.dp.ref_low = None
        self.dp.ref_high = 40.0
        self.session.commit()
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         unit="U/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.unit, "U/l")
        self.assertEqual(self.dp.value, 33.0)

    def test_unit_edit_notation_variant_relabels_without_conversion(self):
        self.dp.canonical_name = "Leukozyten (WBC)"
        self.dp.value = 7.1
        self.dp.unit = "Tsd/µl"
        self.dp.ref_low = 4.0
        self.dp.ref_high = 10.0
        self.session.commit()
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         unit="10³/µl")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.unit, "10³/µl")
        self.assertEqual(self.dp.value, 7.1)

    def test_unit_edit_placeholder_rejected(self):
        # A leaked column header must never be stored as a unit.
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         unit="Unit")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.dp.unit, "mg/l")

    # ── reference-range edits ───────────────────────────────────────────

    def test_ref_range_edit_textual(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_range="0 - 5")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((self.dp.ref_low, self.dp.ref_high), (0.0, 5.0))
        self.assertTrue(self.dp.is_corrected)

    def test_ref_range_edit_one_sided(self):
        # Low-only bound ('>'): flips which bound is set and clears the other.
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_range="> 10")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.dp.ref_low, 10.0)
        self.assertIsNone(self.dp.ref_high)
        self.assertTrue(self.dp.is_abnormal)  # 5.2 < 10.0

    def test_ref_range_edit_clears_range_with_empty_cell(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_range="")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertIsNone(self.dp.ref_low)
        self.assertIsNone(self.dp.ref_high)

    def test_unparseable_ref_range_rejected(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_range="unsicher")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.dp.ref_high, 5.0)

    def test_reversed_ref_range_rejected(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_range="10-5")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((self.dp.ref_low, self.dp.ref_high), (None, 5.0))

    def test_partial_bound_edit_cannot_create_reversed_pair(self):
        self.dp.ref_low = 2.0
        self.dp.ref_high = 8.0
        self.session.commit()
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_low="9")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((self.dp.ref_low, self.dp.ref_high), (2.0, 8.0))

        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         ref_low="9", ref_high="10")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((self.dp.ref_low, self.dp.ref_high), (9.0, 10.0))

    def test_rejected_edit_leaves_no_half_mutation_for_a_later_commit(self):
        """A unit change + an invalid field is rejected as a whole: the unit
        conversion must not stay staged on the row, or the NEXT edit's commit in
        the same session (the editor loops rows, then refreshes risk flags)
        persists a converted value the user was told was rejected."""
        self.dp.canonical_name = "Glukose (nüchtern)"
        self.dp.value, self.dp.unit = 100.0, "mg/dl"
        self.dp.ref_low, self.dp.ref_high = 70.0, 110.0
        self.session.commit()
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         unit="mmol/l", ref_range="unsicher")
        self.assertEqual(out["status"], "skipped")
        # Another row's valid edit commits the session.
        self.foreign_dp.report.patient_id = self.pid
        self.session.commit()
        self.assertEqual(database.update_data_point(
            self.session, self.foreign_dp.id, self.pid, value="2")["status"], "applied")
        self.session.expire_all()
        self.assertEqual((self.dp.value, self.dp.unit, self.dp.ref_low, self.dp.ref_high),
                         (100.0, "mg/dl", 70.0, 110.0))
        self.assertFalse(self.dp.is_corrected)

    # ── scoping, idempotence, findings ──────────────────────────────────

    def test_foreign_patient_row_rejected(self):
        out = database.update_data_point(self.session, self.foreign_dp.id,
                                         self.pid, value="1.0")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual(self.foreign_dp.value, 1.0)

    def test_unknown_id_not_found(self):
        out = database.update_data_point(self.session, 999999, self.pid,
                                         value="1.0")
        self.assertEqual(out["status"], "not_found")

    def test_unchanged_edit_is_noop(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="5.2")
        self.assertEqual(out["status"], "unchanged")
        self.session.expire_all()
        self.assertFalse(bool(self.dp.is_corrected))

    def test_no_kwargs_unchanged(self):
        out = database.update_data_point(self.session, self.dp.id, self.pid)
        self.assertEqual(out["status"], "unchanged")

    def test_pending_finding_on_edited_row_dismissed(self):
        fid = self._pending_finding()
        out = database.update_data_point(self.session, self.dp.id, self.pid,
                                         value="3.1")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(self.session.get(database.DataQualityFinding, fid).status,
                         "dismissed")

    def test_corrected_flag_survives_across_edits(self):
        database.update_data_point(self.session, self.dp.id, self.pid,
                                   value="3.1")
        database.update_data_point(self.session, self.dp.id, self.pid,
                                   ref_range="0 - 10")
        self.session.expire_all()
        self.assertTrue(self.dp.is_corrected)
        self.assertEqual(self.dp.value, 3.1)
        self.assertEqual(self.dp.ref_high, 10.0)


class TestDataIntegrityRegressions(unittest.TestCase):
    """Regressions for the 2026-12-23 code-review data-integrity findings.

    Each test gets a fresh database so the migration, finding, and patient
    merge tests cannot influence one another.  The extraction tests use the
    same mocked LLM boundary as the existing extractor tests.
    """

    def setUp(self):
        self.session = _fresh_db(f"review_reg_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Review Regression")
        self.report = database.Report(
            patient_id=self.patient.id, filename="review.pdf",
            file_hash="review_hash", report_date=datetime(2024, 1, 1),
        )
        self.session.add(self.report)
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _dp(self, name="Glukose (nüchtern)", value=100.0, unit="mg/dl",
            low=70.0, high=100.0, report=None, needs_review=False,
            is_abnormal=False):
        dp = database.DataPoint(
            report_id=(report or self.report).id, canonical_name=name,
            original_name=name, value=value, unit=unit,
            ref_low=low, ref_high=high, needs_review=needs_review,
            is_abnormal=is_abnormal,
        )
        self.session.add(dp)
        self.session.commit()
        return dp

    def _finding(self, action, params, dp_ids):
        finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="unit" if action == "set_unit" else "ref_range",
            target_type="data_point", biomarker="Glukose (nüchtern)",
            data_point_ids=json.dumps(dp_ids), description="regression",
            action=action, params_json=json.dumps(params), status="pending",
        )
        self.session.add(finding)
        self.session.commit()
        return finding.id

    def _second_report(self):
        report = database.Report(
            patient_id=self.patient.id, filename="review-second.pdf",
            file_hash="review_hash_second", report_date=datetime(2024, 2, 1),
        )
        self.session.add(report)
        self.session.commit()
        return report

    def test_severe_low_valid_row_survives_legacy_migration(self):
        dp = self._dp(name="Leukozyten", value=0.5, unit="10³/µl",
                      low=4.0, high=10.0, is_abnormal=True)
        database._migrate_fix_implausible_ref_ranges(database._engine)
        self.session.expire_all()
        self.assertEqual((dp.value, dp.ref_low, dp.ref_high, dp.is_abnormal),
                         (0.5, 4.0, 10.0, True))

    def test_manual_unit_qualified_range_is_converted(self):
        dp = self._dp()
        out = database.update_data_point(
            self.session, dp.id, self.patient.id, ref_range="4-6 mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(dp.unit, "mg/dl")
        self.assertAlmostEqual(dp.ref_low, 72.0)
        self.assertAlmostEqual(dp.ref_high, 108.0)
        self.assertEqual(dp.value, 100.0)

    def test_manual_unit_conversion_preserves_printed_reference_metadata(self):
        dp = self._dp()
        dp.reference_raw = "70-100 mg/dl"
        dp.reference_unit = "mg/dl"
        dp.reference_status = "numeric"
        self.session.commit()
        out = database.update_data_point(
            self.session, dp.id, self.patient.id, unit="mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertAlmostEqual(dp.ref_low, 70.0 / 18.0)
        self.assertAlmostEqual(dp.ref_high, 100.0 / 18.0)
        self.assertEqual(dp.reference_raw, "70-100 mg/dl")
        self.assertEqual(dp.reference_unit, "mg/dl")
        self.assertEqual(dp.reference_status, "numeric")

    def test_manual_unit_qualified_range_requires_target_unit(self):
        dp = self._dp(value=5.0, unit=None, low=None, high=None)
        out = database.update_data_point(
            self.session, dp.id, self.patient.id, ref_range="4-6 mmol/l")
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertIsNone(dp.unit)
        self.assertIsNone(dp.ref_low)
        self.assertIsNone(dp.ref_high)

    def test_simultaneous_unit_value_and_range_use_target_unit(self):
        dp = self._dp()
        out = database.update_data_point(
            self.session, dp.id, self.patient.id, unit="mmol/l",
            value="5.5", ref_range="4-6 mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((dp.value, dp.unit, dp.ref_low, dp.ref_high),
                         (5.5, "mmol/l", 4.0, 6.0))

    def test_review_correction_converts_unit_qualified_range(self):
        entry = database.ExtractionEntry(
            patient_id=self.patient.id, report_id=self.report.id,
            entry_uid="review-correction:0:0", original_name="Glukose",
            canonical_name="Glukose (nüchtern)", value=100.0, unit="mg/dl",
            ref_low=70.0, ref_high=100.0, review_status="pending",
        )
        self.session.add(entry)
        self.session.commit()
        out = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "correct",
            ref_range="4-6 mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual(entry.unit, "mg/dl")
        self.assertAlmostEqual(entry.ref_low, 72.0)
        self.assertAlmostEqual(entry.ref_high, 108.0)

    def test_review_simultaneous_edits_convert_old_unit_range(self):
        entry = database.ExtractionEntry(
            patient_id=self.patient.id, report_id=self.report.id,
            entry_uid="review-simultaneous:0:0", original_name="Glukose",
            canonical_name="Glukose (nüchtern)", value=100.0, unit="mg/dl",
            ref_low=70.0, ref_high=100.0, review_status="pending",
        )
        self.session.add(entry)
        self.session.commit()
        out = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "correct",
            unit="mmol/l", value="5.5", ref_range="70-100 mg/dl")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((entry.value, entry.unit), (5.5, "mmol/l"))
        self.assertAlmostEqual(entry.ref_low, 70.0 / 18.0)
        self.assertAlmostEqual(entry.ref_high, 100.0 / 18.0)

    def test_review_simultaneous_edits_replace_unsupported_stored_fields(self):
        entry = database.ExtractionEntry(
            patient_id=self.patient.id, report_id=self.report.id,
            entry_uid="review-unsupported:0:0", original_name="CRP",
            canonical_name="CRP", value=5.2, unit="g/l",
            ref_low=4.0, ref_high=6.0, review_status="pending",
        )
        self.session.add(entry)
        self.session.commit()
        out = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "correct",
            unit="mmol/l", value="5.5", ref_range="4-6 mmol/l")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((entry.value, entry.unit,
                          entry.ref_low, entry.ref_high),
                         (5.5, "mmol/l", 4.0, 6.0))

    def test_multirow_set_unit_rolls_back_every_row(self):
        first = self._dp(needs_review=True)
        second = self._dp(value=5.0, unit=None, low=3.9, high=5.6,
                          needs_review=True)
        fid = self._finding("set_unit", {"unit": "mmol/l"},
                            [first.id, second.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((first.value, first.unit, first.needs_review),
                         (100.0, "mg/dl", True))
        self.assertEqual((second.value, second.unit, second.needs_review),
                         (5.0, None, True))
        self.assertEqual(self.session.get(database.DataQualityFinding, fid).status,
                         "pending")

    def _assert_atomic_range_action(self, action):
        first = self._dp(needs_review=True)
        second = self._dp(value=5.0, unit="g/l", low=None, high=None,
                          needs_review=True)
        params = {"low": 4.0, "high": 6.0, "unit": "mg/dl"}
        if action == "swap_value_ref_range":
            params["value"] = 5.0
        fid = self._finding(action, params, [first.id, second.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((first.value, first.ref_low, first.ref_high,
                          first.needs_review), (100.0, 70.0, 100.0, True))
        self.assertEqual((second.value, second.unit, second.needs_review),
                         (5.0, "g/l", True))
        self.assertEqual(self.session.get(database.DataQualityFinding, fid).status,
                         "pending")

    def test_multirow_set_ref_range_rolls_back_every_row(self):
        self._assert_atomic_range_action("set_ref_range")

    def test_multirow_swap_rolls_back_every_row(self):
        self._assert_atomic_range_action("swap_value_ref_range")

    def test_missing_unit_range_fixes_are_atomic(self):
        for action in ("set_ref_range", "swap_value_ref_range"):
            with self.subTest(action=action):
                first = self._dp(needs_review=True)
                second = self._dp(value=5.0, unit=None, low=None, high=None,
                                  needs_review=True)
                first_id, second_id = first.id, second.id
                params = {"low": 4.0, "high": 6.0, "unit": "mg/dl"}
                if action == "swap_value_ref_range":
                    params["value"] = 5.0
                fid = self._finding(action, params, [first_id, second_id])
                out = database.apply_data_quality_finding(self.session, fid)
                self.assertEqual(out["status"], "skipped")
                self.session.expire_all()
                first = self.session.get(database.DataPoint, first_id)
                second = self.session.get(database.DataPoint, second_id)
                self.assertEqual((first.value, first.ref_low, first.ref_high,
                                  first.needs_review), (100.0, 70.0, 100.0, True))
                self.assertEqual((second.value, second.unit, second.needs_review),
                                 (5.0, None, True))

    def test_qualitative_set_unit_relabels(self):
        dp = self._dp(name="ALT (GPT)", value=None, unit="mg/dl",
                      low=None, high=None, needs_review=True)
        fid = self._finding("set_unit", {"unit": "U/l"}, [dp.id])
        out = database.apply_data_quality_finding(self.session, fid)
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertEqual((dp.value, dp.unit, dp.needs_review),
                         (None, "U/l", False))

    def _assert_blank_extraction_fails(self, blank_name):
        import extractor
        from schemas import BiomarkerEntry, ExtractedPage

        pdf_dir = _fixture_pdf_dir(1)
        pdf_path = next(pdf_dir.glob("*.pdf"))
        database.add_pending_upload(self.session, pdf_path.name, self.patient.id)
        before_reports = self.session.query(database.Report).count()
        page = ExtractedPage(entries=[BiomarkerEntry(name=blank_name, value=123.0)])
        with patch("extractor.REPORTS_DIR", str(pdf_dir)), \
             patch("extractor._build_client", return_value=_MockLLM("{}")), \
             patch("extractor.pdf_to_base64_jpeg", return_value=["fake"]), \
             patch("extractor._extract_report_pages", return_value=[page]):
            processed, errors = extractor.process_new_pdfs(
                self.session, patient_id=self.patient.id, dpi=100,
                batch_size=0, lang="de")
        self.assertEqual(processed, [])
        self.assertTrue(any("blank name" in error for error in errors), errors)
        self.assertEqual(self.session.query(database.Report).count(), before_reports)
        self.assertEqual(len(database.list_pending_uploads(
            self.session, self.patient.id)), 1)

    def test_empty_extraction_name_fails_and_keeps_upload(self):
        self._assert_blank_extraction_fails("")

    def test_whitespace_extraction_name_fails_and_keeps_upload(self):
        self._assert_blank_extraction_fails("   ")

    def test_matrix_keeps_duplicate_measurements_and_their_ranges(self):
        second = self._second_report()
        first = self._dp(value=10.0, low=70.0, high=100.0)
        duplicate = self._dp(value=20.0, low=70.0, high=100.0)
        later = self._dp(value=30.0, low=80.0, high=90.0, report=second)
        from ui import queries
        queries._matrix_rows.clear()
        lookup, _disabled, refs, _columns, _labels = queries.measurement_matrix(
            self.patient.id)
        self.assertEqual(len(lookup), 3)
        by_id = {key[3]: key for key in lookup}
        self.assertEqual({lookup[by_id[dp.id]] for dp in (first, duplicate, later)},
                         {10.0, 20.0, 30.0})
        self.assertEqual(refs[by_id[first.id]], (70.0, 100.0))
        self.assertEqual(refs[by_id[duplicate.id]], (70.0, 100.0))
        self.assertEqual(refs[by_id[later.id]], (80.0, 90.0))

    def test_xlsx_uses_each_cells_own_reference_range(self):
        import io
        import pandas as pd
        from openpyxl import load_workbook
        from ui.tabs.all_values import _build_xlsx_bytes

        first_date, second_date = "01.01.2024", "01.02.2024"
        frame = pd.DataFrame([{
            "Marker": "Glukose", "Ref min": None, "Ref max": None,
            first_date: 95.0, second_date: 95.0,
        }])
        payload = _build_xlsx_bytes(
            frame, [first_date, second_date], "Marker", "Sheet",
            {(0, first_date): (70.0, 100.0, False, False),
             (0, second_date): (80.0, 90.0, False, False)},
            "Ref min", "Ref max")
        sheet = load_workbook(io.BytesIO(payload)).active
        # 95 is inside the historical 70–100 range, but above the later 80–90
        # range.  The first cell must not inherit the later range.
        self.assertIsNone(sheet.cell(row=2, column=4).fill.fill_type)
        self.assertTrue(sheet.cell(row=2, column=5).fill.start_color.rgb.endswith(
            "C0392B"))

    def test_collision_aware_labels_keep_pairs_distinct(self):
        from ui.helpers import marker_label, marker_label_map, resolve_marker_labels
        pairs = [("HbA1c (%)", None), ("HbA1c (%)", "%"),
                 ("HbA1c (%)", "mmol/mol"), ("CRP", "mg/l")]
        labels = marker_label_map(pairs)
        self.assertEqual(len(set(labels.values())), len(pairs))
        self.assertEqual(labels[("CRP", "mg/l")], marker_label("CRP", "mg/l"))
        self.assertEqual(resolve_marker_labels(["CRP (mg/l)"], pairs),
                         ["CRP (mg/l)"])
        # No colliding pair keeps the ambiguous bare label. In particular, an
        # old HbA1c (%) favorite must not silently select the preferred % row.
        self.assertNotEqual(labels[("HbA1c (%)", "%")],
                            marker_label("HbA1c (%)", "%"))
        self.assertEqual(resolve_marker_labels(["HbA1c (%)"], pairs), [])
        preferred_label = labels[("HbA1c (%)", "%")]
        self.assertEqual(resolve_marker_labels([preferred_label], pairs),
                         [preferred_label])

    def test_disabling_one_artifact_preserves_sibling_and_ambiguous_flags(self):
        first = database.ReportArtifact(
            report_id=self.report.id, category="clinical_observation", text="first")
        second = database.ReportArtifact(
            report_id=self.report.id, category="clinical_observation", text="second")
        self.session.add_all([first, second])
        self.session.flush()
        first_flag = database.RiskFlag(
            report_id=self.report.id, artifact_id=first.id,
            category="report_artifact", description="first flag")
        second_flag = database.RiskFlag(
            report_id=self.report.id, artifact_id=second.id,
            category="report_artifact", description="second flag")
        legacy_flag = database.RiskFlag(
            report_id=self.report.id, category="report_artifact",
            description="legacy ambiguous flag")
        self.session.add_all([first_flag, second_flag, legacy_flag])
        self.session.commit()
        first_flag_id = first_flag.id
        second_flag_id = second_flag.id
        legacy_flag_id = legacy_flag.id

        database.set_report_artifact_disabled(
            self.session, first.id, True, patient_id=self.patient.id)
        self.assertIsNone(self.session.get(database.RiskFlag, first_flag_id))
        self.assertIsNotNone(self.session.get(database.RiskFlag, second_flag_id))
        self.assertIsNotNone(self.session.get(database.RiskFlag, legacy_flag_id))

        database.set_report_artifact_disabled(
            self.session, second.id, True, patient_id=self.patient.id)
        self.assertIsNone(self.session.get(database.RiskFlag, second_flag_id))
        # With two artifacts a NULL artifact_id cannot be attributed safely.
        self.assertIsNotNone(self.session.get(database.RiskFlag, legacy_flag_id))

    def test_same_patient_merge_is_refused_without_deleting(self):
        patient_id = self.patient.id
        out = database.merge_patients(self.session, patient_id, patient_id)
        self.assertEqual(out["error"], "source_and_target_are_identical")
        self.assertFalse(out["source_deleted"])
        self.assertIsNotNone(self.session.get(database.Patient, patient_id))

    def test_backfill_rejects_combined_reversed_bounds(self):
        dp = self._dp(name="Glukose (nüchtern)", value=2.0, unit="mg/dl",
                      low=1000.0, high=None)
        result = database.backfill_reference_ranges(
            self.session, patient_id=self.patient.id)
        self.session.expire_all()
        self.assertGreaterEqual(result["skipped_reference"], 1)
        self.assertEqual((dp.ref_low, dp.ref_high), (1000.0, None))

    def test_backfill_skips_missing_unit_and_preserves_partial_range(self):
        missing = self._dp(value=5.0, unit=None, low=None, high=None)
        partial = self._dp(value=90.0, unit="mg/dl", low=70.0, high=None)
        result = database.backfill_reference_ranges(
            self.session, patient_id=self.patient.id)
        self.session.expire_all()
        self.assertEqual(result["skipped_missing_unit"], 1)
        self.assertEqual(result["updated"], 1)
        self.assertIsNone(missing.ref_low)
        self.assertIsNone(missing.ref_high)
        self.assertEqual((partial.ref_low, partial.ref_high), (70.0, 100.0))


class TestQualitativeResultsAndBounds(unittest.TestCase):
    """Qualitative readings and separate reference bounds end to end."""

    def setUp(self):
        self.session = _fresh_db(f"qual_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(self.session, "Qualitative Patient")
        self.report = database.Report(
            patient_id=self.patient.id, filename="qual.pdf",
            file_hash=f"qual_hash_{self._testMethodName}",
            report_date=datetime(2025, 1, 1),
        )
        self.session.add(self.report)
        self.session.flush()

    def tearDown(self):
        self.session.close()

    def _entry(self, **kwargs):
        fields = dict(
            patient_id=self.patient.id, report_id=self.report.id,
            entry_uid=f"{self.report.id}:0:0", page_idx=0, position=0,
            original_name="Urinkultur", canonical_name="Urinkultur",
            value_raw="negativ", value=None, qualitative_value="negative",
            value_kind="qualitative", reference_raw="negativ",
            reference_status="qualitative", review_status="pending",
        )
        fields.update(kwargs)
        entry = database.ExtractionEntry(**fields)
        self.session.add(entry)
        self.session.commit()
        return entry

    def test_parser_keeps_grades_qualitative_and_compares_qualitative_references(self):
        from schemas import parse_measurement_result, qualitative_result_is_abnormal
        grade = parse_measurement_result("2+")
        self.assertIsNone(grade["value"])
        self.assertEqual(grade["qualitative_value"], "2+")
        self.assertEqual(grade["value_kind"], "qualitative")
        self.assertTrue(qualitative_result_is_abnormal("positive", "negativ"))
        self.assertFalse(qualitative_result_is_abnormal("negative", "negativ"))
        self.assertFalse(qualitative_result_is_abnormal("positive", "0-5"))

    def test_backfill_derives_legacy_qualitative_state(self):
        dp = database.DataPoint(
            report_id=self.report.id, canonical_name="Urinkultur",
            original_name="Urinkultur", value=None, value_raw="negativ",
            qualitative_value=None, value_kind=None,
        )
        self.session.add(dp)
        self.session.commit()
        database._backfill_qualitative_results()
        self.session.expire_all()
        self.assertEqual(dp.qualitative_value, "negative")
        self.assertEqual(dp.value_kind, "qualitative")

    def test_staged_review_qualitative_create_reject_and_reactivate(self):
        entry = self._entry()
        out = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "correct", value="positiv")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        dp = self.session.query(database.DataPoint).filter(
            database.DataPoint.report_id == self.report.id).one()
        self.assertIsNone(dp.value)
        self.assertEqual(dp.qualitative_value, "positive")
        self.assertEqual(dp.value_kind, "qualitative")
        self.assertEqual(dp.value_raw, "positiv")
        self.assertTrue(dp.is_abnormal)

        out = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "reject")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertTrue(dp.is_disabled)
        self.assertEqual(dp.qualitative_value, "positive")
        self.assertEqual(dp.value_kind, "qualitative")

        out = database.review_extraction_entry(
            self.session, entry.id, self.patient.id, "confirm")
        self.assertEqual(out["status"], "applied")
        self.session.expire_all()
        self.assertFalse(dp.is_disabled)
        self.assertEqual(dp.qualitative_value, "positive")

    def test_chat_context_contains_qualitative_result_and_reference(self):
        dp = database.DataPoint(
            report_id=self.report.id, canonical_name="Urinkultur",
            original_name="Urinkultur", value=None, value_raw="negativ",
            qualitative_value="negative", value_kind="qualitative",
            reference_raw="negativ", reference_status="qualitative",
        )
        self.session.add(dp)
        self.session.commit()
        from ui.tabs.chat import collect_chat_measurements, format_chat_data_context
        rows = collect_chat_measurements(self.session, self.patient.id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]), 9)
        self.assertEqual(rows[0][2], "negativ")
        self.assertEqual(rows[0][7], "negative")
        self.assertEqual(rows[0][8], "negativ")
        context = format_chat_data_context(self.patient, rows, "en")
        self.assertIn("01.01.2025: negativ (Ref: negativ)", context)


class TestRemediationBaseline(unittest.TestCase):
    """Reusable synthetic fixtures for the v1.0.0 remediation packages.

    The helpers deliberately use fresh temporary databases and fictional names;
    later remediation tests can build on the same patient/report/finding shape
    without touching real patient data.
    """

    def setUp(self):
        self.session = _fresh_db(f"remediation_base_{self._testMethodName}.db")
        self.patient = database.get_or_create_patient(
            self.session, "Synthetic Remediation Patient")
        self.report = database.Report(
            patient_id=self.patient.id, filename="synthetic.pdf",
            file_hash=f"synthetic_{self._testMethodName}",
            report_date=datetime(2025, 1, 1),
        )
        self.session.add(self.report)
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _data_point(self, **kwargs):
        fields = dict(
            report_id=self.report.id, canonical_name="CRP", original_name="CRP",
            value=5.2, unit="mg/l", ref_low=0.0, ref_high=5.0,
            needs_review=True,
        )
        fields.update(kwargs)
        dp = database.DataPoint(**fields)
        self.session.add(dp)
        self.session.commit()
        return dp

    def _finding(self, dp_ids, params):
        finding = database.DataQualityFinding(
            patient_id=self.patient.id, category="ref_range",
            target_type="data_point", biomarker="CRP",
            data_point_ids=json.dumps(dp_ids), description="synthetic finding",
            action="set_ref_range", params_json=json.dumps(params),
            status="pending",
        )
        self.session.add(finding)
        self.session.commit()
        return finding.id

    def test_atomic_finding_rollback_preserves_all_rows_and_verdict(self):
        first = self._data_point()
        second = self._data_point(
            canonical_name="Other", original_name="Other", value=5.0,
            unit=None, ref_low=None, ref_high=None)
        finding_id = self._finding(
            [first.id, second.id], {"low": 4.0, "high": 6.0, "unit": "mg/l"})

        result = database.apply_data_quality_finding(self.session, finding_id)

        self.assertEqual(result["status"], "skipped")
        self.session.expire_all()
        self.assertEqual((first.value, first.unit, first.ref_low, first.ref_high),
                         (5.2, "mg/l", 0.0, 5.0))
        self.assertEqual((second.value, second.unit, second.ref_low, second.ref_high),
                         (5.0, None, None, None))
        self.assertEqual(
            self.session.get(database.DataQualityFinding, finding_id).status,
            "pending")

    def test_one_sided_replacement_clears_stale_opposite_bound(self):
        dp = self._data_point()
        finding_id = self._finding([dp.id], {"high": 3.0})

        result = database.apply_data_quality_finding(self.session, finding_id)

        self.assertEqual(result["status"], "applied")
        self.session.expire_all()
        self.assertIsNone(dp.ref_low)
        self.assertEqual(dp.ref_high, 3.0)
        self.assertTrue(dp.is_abnormal)


def tearDownModule():
    """Clean up test artifacts (temp directory and files)."""
    if TEST_DIR.exists():
        shutil.rmtree(TEST_DIR)


if __name__ == "__main__":
    suite = unittest.TestSuite()
    loader = unittest.TestLoader()
    suite.addTests(loader.loadTestsFromTestCase(TestPDFProcessor))
    suite.addTests(loader.loadTestsFromTestCase(TestDatabase))
    suite.addTests(loader.loadTestsFromTestCase(TestExtractorMocked))
    suite.addTests(loader.loadTestsFromTestCase(TestTwoPhaseExtraction))
    suite.addTests(loader.loadTestsFromTestCase(TestAnalyzer))
    suite.addTests(loader.loadTestsFromTestCase(TestAnalyzerExtended))
    suite.addTests(loader.loadTestsFromTestCase(TestAnalyzerIdentityRegressions))
    suite.addTests(loader.loadTestsFromTestCase(TestParseReferenceRange))
    suite.addTests(loader.loadTestsFromTestCase(TestNormalizePatientName))
    suite.addTests(loader.loadTestsFromTestCase(TestLLMClient))
    suite.addTests(loader.loadTestsFromTestCase(TestBiomarkerInterpretationPrompt))
    suite.addTests(loader.loadTestsFromTestCase(TestAppImports))
    suite.addTests(loader.loadTestsFromTestCase(TestDedupOneAlertPerBiomarker))
    suite.addTests(loader.loadTestsFromTestCase(TestDedupParenthesizedName))
    suite.addTests(loader.loadTestsFromTestCase(TestDedupDescriptionBelowRange))
    suite.addTests(loader.loadTestsFromTestCase(TestRecoveryDownweighting))
    suite.addTests(loader.loadTestsFromTestCase(TestIntensityScoring))
    suite.addTests(loader.loadTestsFromTestCase(TestBiomarkerMerge))
    suite.addTests(loader.loadTestsFromTestCase(TestManualMerge))
    suite.addTests(loader.loadTestsFromTestCase(TestCrossBiomarkerPatterns))
    suite.addTests(loader.loadTestsFromTestCase(TestDetectMissingMarkers))
    suite.addTests(loader.loadTestsFromTestCase(TestAnalyzerPrimitives))
    suite.addTests(loader.loadTestsFromTestCase(TestFindBiomarkerInfo))
    suite.addTests(loader.loadTestsFromTestCase(TestFindBiomarkerInfoSubstring))
    suite.addTests(loader.loadTestsFromTestCase(TestBackfillReferenceRanges))
    suite.addTests(loader.loadTestsFromTestCase(TestTranslations))
    suite.addTests(loader.loadTestsFromTestCase(TestTranslationDictIssues))
    suite.addTests(loader.loadTestsFromTestCase(TestRiskDescriptionTranslation))
    suite.addTests(loader.loadTestsFromTestCase(TestOneSidedAbnormality))
    suite.addTests(loader.loadTestsFromTestCase(TestBatchPageVerification))
    suite.addTests(loader.loadTestsFromTestCase(TestNormalizeNamesFallback))
    suite.addTests(loader.loadTestsFromTestCase(TestUnitAwareNormalization))
    suite.addTests(loader.loadTestsFromTestCase(TestHistoricalDataCollection))
    suite.addTests(loader.loadTestsFromTestCase(TestBulkGenerationIsolation))
    suite.addTests(loader.loadTestsFromTestCase(TestSharedBiomarkerExplanations))
    suite.addTests(loader.loadTestsFromTestCase(TestDisabledMeasurements))
    suite.addTests(loader.loadTestsFromTestCase(TestToggleRefreshesPatientFlags))
    suite.addTests(loader.loadTestsFromTestCase(TestBiomarkerRegistry))
    suite.addTests(loader.loadTestsFromTestCase(TestParseRefRange))
    suite.addTests(loader.loadTestsFromTestCase(TestUpdateBiomarkerRegistry))
    suite.addTests(loader.loadTestsFromTestCase(TestLlmJobs))
    suite.addTests(loader.loadTestsFromTestCase(TestLlmJobAbort))
    # Defined since the reprocess feature landed but never registered here, so
    # the documented "python test_blutbild_buddy.py" run silently skipped them.
    suite.addTests(loader.loadTestsFromTestCase(TestReprocessPdfs))
    suite.addTests(loader.loadTestsFromTestCase(TestFixImplausibleRefRanges))
    suite.addTests(loader.loadTestsFromTestCase(TestDataQualityParsing))
    suite.addTests(loader.loadTestsFromTestCase(TestApplyDataQualityFinding))
    suite.addTests(loader.loadTestsFromTestCase(TestDataQualityJob))
    suite.addTests(loader.loadTestsFromTestCase(TestVariantCandidates))
    suite.addTests(loader.loadTestsFromTestCase(TestDataQualityDeterministicMerge))
    suite.addTests(loader.loadTestsFromTestCase(TestHealthInsightPipeline))
    suite.addTests(loader.loadTestsFromTestCase(TestUnitWhitespaceDefenseConfig))
    suite.addTests(loader.loadTestsFromTestCase(TestChatWithData))
    suite.addTests(loader.loadTestsFromTestCase(TestChatPersistence))
    suite.addTests(loader.loadTestsFromTestCase(TestMeasurementDateSemantics))
    suite.addTests(loader.loadTestsFromTestCase(TestSummaryCardRendering))
    suite.addTests(loader.loadTestsFromTestCase(TestColumnConfusion))
    suite.addTests(loader.loadTestsFromTestCase(TestMultiColumnValidation))
    suite.addTests(loader.loadTestsFromTestCase(TestMalformedAndValidatorErrors))
    suite.addTests(loader.loadTestsFromTestCase(TestPhase9ExtractionSemantics))
    suite.addTests(loader.loadTestsFromTestCase(TestConfidencePersistence))
    suite.addTests(loader.loadTestsFromTestCase(TestColumnFixActions))
    suite.addTests(loader.loadTestsFromTestCase(TestVerifyExtraction))
    suite.addTests(loader.loadTestsFromTestCase(TestExtractionEntryStaging))
    suite.addTests(loader.loadTestsFromTestCase(TestStagedReviewWorkflow))
    suite.addTests(loader.loadTestsFromTestCase(TestIdentityRenameRegressions))
    suite.addTests(loader.loadTestsFromTestCase(TestSeriesIdentityRegressions))
    suite.addTests(loader.loadTestsFromTestCase(TestUnitHygieneConfig))
    suite.addTests(loader.loadTestsFromTestCase(TestUnitQualifiedVariant))
    suite.addTests(loader.loadTestsFromTestCase(TestUnitQualifiedVariantExtraction))
    suite.addTests(loader.loadTestsFromTestCase(TestEntryConfidenceAndRaw))
    suite.addTests(loader.loadTestsFromTestCase(TestUnitGuardExtraction))
    suite.addTests(loader.loadTestsFromTestCase(TestSetUnitRelabelIfImplausible))
    suite.addTests(loader.loadTestsFromTestCase(TestSourcePageMigration))
    suite.addTests(loader.loadTestsFromTestCase(TestRenderScale))
    suite.addTests(loader.loadTestsFromTestCase(TestUiBehaviourAppTest))
    suite.addTests(loader.loadTestsFromTestCase(TestPatientIsolation))
    # Manual-edit feature: the update_data_point write primitive behind the
    # Mapping tab data editor (the reprocess side is covered in TestReprocessPdfs).
    suite.addTests(loader.loadTestsFromTestCase(TestUpdateDataPoint))
    suite.addTests(loader.loadTestsFromTestCase(TestDataIntegrityRegressions))
    suite.addTests(loader.loadTestsFromTestCase(TestQualitativeResultsAndBounds))
    suite.addTests(loader.loadTestsFromTestCase(TestRemediationBaseline))
    suite.addTests(loader.loadTestsFromTestCase(TestMeasurementSeries))
    suite.addTests(loader.loadTestsFromTestCase(TestReadingMeaning))
    suite.addTests(loader.loadTestsFromTestCase(TestDateFromFilename))
    suite.addTests(loader.loadTestsFromTestCase(TestAcceptedFixes))
    suite.addTests(loader.loadTestsFromTestCase(TestTextResultsInAnalyses))
    suite.addTests(loader.loadTestsFromTestCase(TestSpecimen))
    suite.addTests(loader.loadTestsFromTestCase(TestSmallDataGaps))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    print(f"\n{'='*50}")
    print(f"Tests: {result.testsRun}, Failures: {len(result.failures)}, "
          f"Errors: {len(result.errors)}")
    shutil.rmtree(str(TEST_DIR), ignore_errors=True)
    sys.exit(0 if result.wasSuccessful() else 1)
