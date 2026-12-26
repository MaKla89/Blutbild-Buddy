import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).parent
REPORTS_DIR = BASE_DIR / "reports_input"
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "blutbild_buddy.db"

# User-facing release version; keep in sync with CHANGELOG.md.
APP_VERSION = "1.0.0"

# Default values (used when env var is not set)
_DEFAULT_UNSLOTH_BASE_URL = "http://localhost:8888/v1"
_DEFAULT_UNSLOTH_MODEL = "unsloth/Qwen3.6-35B-A3B-MTP-GGUF"
_DEFAULT_UNSLOTH_API_KEY = ""
_DEFAULT_LLM_TIMEOUT = "300"

# Settings widgets use draft_* keys; the existing keys remain the active/saved
# values read by workers and direct LLM callers.  Keeping the active names
# stable also preserves existing session-state callers and test fixtures.
SETTING_KEY_MAP = {
    "base_url": ("draft_llm_base_url", "llm_base_url"),
    "model": ("draft_llm_model", "llm_model"),
    "api_key": ("draft_llm_api_key", "llm_api_key"),
    "timeout": ("draft_llm_timeout", "llm_timeout"),
    "dpi": ("draft_pdf_dpi", "pdf_dpi"),
    "batch_size": ("draft_pdf_batch_size", "pdf_batch_size"),
    "staged_review": ("draft_staged_review", "staged_review"),
}

# Extraction errors that make the stored series identity untrustworthy. A
# dismissed finding is not a human review verdict for these rows: they remain
# quarantined until the staged review API explicitly confirms/corrects them.
STRUCTURAL_REVIEW_REASONS = frozenset({
    "invalid_column_index", "duplicate_result_column", "duplicate_series",
    "missing_column_index", "undeclared_layout", "missing_result_column",
})


def get_unsloth_base_url() -> str:
    """Lazily read LLM_BASE_URL so env changes after import are picked up."""
    return os.environ.get("LLM_BASE_URL", _DEFAULT_UNSLOTH_BASE_URL)


def get_unsloth_model() -> str:
    """Lazily read LLM_MODEL."""
    return os.environ.get("LLM_MODEL", _DEFAULT_UNSLOTH_MODEL)


def get_unsloth_api_key() -> str:
    """Lazily read LLM_API_KEY."""
    return os.environ.get("LLM_API_KEY", _DEFAULT_UNSLOTH_API_KEY)


def get_llm_timeout() -> int:
    """Lazily read LLM_TIMEOUT."""
    return int(os.environ.get("LLM_TIMEOUT", _DEFAULT_LLM_TIMEOUT))

# ── 3-Tier Biomarker Registry ────────────────────────────────────────────────
# Each entry: { canonical_name: { units: [...], aliases: [...], default_ref: {...} } }
# - canonical_name: single source of truth for display/storage
# - units: expected measurement units (may differ across labs)
# - aliases: lab-report names that map to this canonical name
# - default_ref: {low, high, unit} adult reference range (fallback when PDF omits it)
#   Units use the most common German lab convention; conversion handled by get_default_ref_range().
# ──────────────────────────────────────────────────────────────────────────────
_CANONICAL_BIOMARKERS: dict[str, dict] = {
    # Blutbild (CBC)
    "Leukozyten (WBC)": {"units": ["10³/µl", "/µl", "G/l"], "aliases": ["WBC", "Leukozyten", "weiße Blutkörperchen", "Leuko"],
        "default_ref": {"low": 4.0, "high": 11.0, "unit": "10³/µl"}},
    "Erythrozyten (RBC)": {"units": ["Mio./µl", "10⁶/µl", "T/l"], "aliases": ["RBC", "Erythrozyten", "rote Blutkörperchen", "Erythro"],
        "default_ref": {"low": 4.5, "high": 5.5, "unit": "Mio./µl"}},
    "Hämoglobin (Hb)": {"units": ["g/dl", "mmol/l"], "aliases": ["Hb", "Haemoglobin", "hemo globin", "Hgb", "Hämoglobin"],
        "default_ref": {"low": 12.0, "high": 17.5, "unit": "g/dl"}},
    "Hämatokrit (Hkt)": {"units": ["%", "l/l"], "aliases": ["Hkt", "Hct", "Hämatokrit", "Packed Cell Volume", "PCV"],
        "default_ref": {"low": 36.0, "high": 54.0, "unit": "%"}},
    "MCH": {"units": ["pg"], "aliases": ["Mean Corpuscular Hemoglobin", "MCH", "corpusculärer Hämoglobingehalt"],
        "default_ref": {"low": 27.0, "high": 33.0, "unit": "pg"}},
    "MCHC": {"units": ["g/dl", "g/l"], "aliases": ["Mean Corpuscular Hb Conc.", "MCHC", "corpusculäre Hämoglobinkonzentration"],
        "default_ref": {"low": 30.0, "high": 36.0, "unit": "g/dl"}},
    "MCV": {"units": ["fl"], "aliases": ["Mean Corpuscular Volume", "MCV", "corpusculäres Volumen"],
        "default_ref": {"low": 80.0, "high": 100.0, "unit": "fl"}},
    "Thrombozyten (PLT)": {"units": ["10³/µl", "G/l"], "aliases": ["PLT", "Thrombozyten", "Blutplättchen", "Platelets"],
        "default_ref": {"low": 150.0, "high": 400.0, "unit": "10³/µl"}},
    "Neutrophile Granulozyten": {"units": ["10³/µl", "/µl", "%"], "aliases": ["Neutrophile", "NEUT", "Seg", "segmentierte", "Stabsegende"],
        "default_ref": {"low": 40.0, "high": 75.0, "unit": "%"}},
    "Lymphozyten": {"units": ["10³/µl", "/µl", "%"], "aliases": ["LYM", "Lympho"],
        "default_ref": {"low": 20.0, "high": 45.0, "unit": "%"}},
    "Monozyten": {"units": ["10³/µl", "/µl", "%"], "aliases": ["MONO", "Mono"],
        "default_ref": {"low": 2.0, "high": 10.0, "unit": "%"}},
    "Eosinophile Granulozyten": {"units": ["10³/µl", "/µl", "%"], "aliases": ["EOS", "Eosinophile", "Eosino"],
        "default_ref": {"low": 0.0, "high": 4.0, "unit": "%"}},
    "Basophile Granulozyten": {"units": ["10³/µl", "/µl", "%"], "aliases": ["BASO", "Basophile", "Baso"],
        "default_ref": {"low": 0.0, "high": 1.0, "unit": "%"}},
    # Eisen & Vitamine
    "Ferritin": {"units": ["ng/ml", "µg/l", "ng/mL", "µg/L"], "aliases": ["Fer", "Ferritin", "Ferr"],
        "default_ref": {"low": 15.0, "high": 200.0, "unit": "ng/ml"}},
    "Eisen": {"units": ["µg/dl", "nmol/l"], "aliases": ["Serum-Eisen", "Fe", "serum iron", "Iron", "Eisenspiegel", "serum Fe", "BFE"],
        "default_ref": {"low": 60.0, "high": 170.0, "unit": "µg/dl"}},
    "Transferrin": {"units": ["mg/dl", "g/l"], "aliases": ["Transferrin", "Tf"],
        "default_ref": {"low": 200.0, "high": 360.0, "unit": "mg/dl"}},
    "Transferrinsättigung": {"units": ["%"], "aliases": ["TSAT", "Transferrin-Sättigung", "Transferrin saturation", "TS", "Eisensättigung"],
        "default_ref": {"low": 20.0, "high": 55.0, "unit": "%"}},
    "Vitamin B12": {"units": ["pg/ml", "pmol/l"], "aliases": ["B12", "Cobalamin", "Vitamin B 12", "Cyanocobalamin"],
        "default_ref": {"low": 200.0, "high": 900.0, "unit": "pg/ml"}},
    "Vitamin D (25-OH)": {"units": ["ng/ml", "nmol/l", "µg/l"], "aliases": ["Vit D", "Vitamin D", "25-OH-Vitamin D", "Calcidiol", "VD", "Vitamin D3"],
        "default_ref": {"low": 30.0, "high": 70.0, "unit": "ng/ml"}},
    "Folsäure": {"units": ["ng/ml", "nmol/l"], "aliases": ["Folat", "Folate", "Folic Acid", "Vitamin B9", "Folat", "Folsäure"],
        "default_ref": {"low": 4.0, "high": 20.0, "unit": "ng/ml"}},
    # Lipidstatus
    "Cholesterin gesamt": {"units": ["mg/dl", "mmol/l"], "aliases": ["Gesamtcholesterin", "Total Cholesterol", "Cholesterin", "TC", "Chol"],
        "default_ref": {"low": 0.0, "high": 200.0, "unit": "mg/dl"}},
    "HDL-Cholesterin": {"units": ["mg/dl", "mmol/l"], "aliases": ["HDL", "HDL-Chol", "high-density lipoprotein"],
        "default_ref": {"low": 40.0, "high": 90.0, "unit": "mg/dl"}},
    "LDL-Cholesterin": {"units": ["mg/dl", "mmol/l"], "aliases": ["LDL", "LDL-Chol", "low-density lipoprotein"],
        "default_ref": {"low": 0.0, "high": 116.0, "unit": "mg/dl"}},
    "Triglyceride": {"units": ["mg/dl", "mmol/l"], "aliases": ["TG", "Triglyzeride", "Triacylglycerole", "TAG"],
        "default_ref": {"low": 0.0, "high": 150.0, "unit": "mg/dl"}},
    "VLDL-Cholesterin": {"units": ["mg/dl", "mmol/l"], "aliases": ["VLDL", "very-low-density lipoprotein"],
        "default_ref": {"low": 2.0, "high": 30.0, "unit": "mg/dl"}},
    "Lipoprotein (a)": {"units": ["mg/dl", "nmol/l", "mg/L"], "aliases": ["Lp(a)", "Lipoprotein a", "LPa"],
        "default_ref": {"low": 0.0, "high": 30.0, "unit": "mg/dl"}},
    # Leberwerte
    "ALT (GPT)": {"units": ["U/l", "IU/l", "U/L"], "aliases": ["ALT", "GPT", "Alanin-Aminotransferase", "SGPT"],
        "default_ref": {"low": 7.0, "high": 46.0, "unit": "U/l"}},
    "AST (GOT)": {"units": ["U/l", "IU/l", "U/L"], "aliases": ["AST", "GOT", "Aspartat-Aminotransferase", "SGOT"],
        "default_ref": {"low": 10.0, "high": 40.0, "unit": "U/l"}},
    "Gamma-GT (GGT)": {"units": ["U/l", "IU/l", "U/L"], "aliases": ["GGT", "Gamma-GT", "γ-GT", "Gamma-glutamyltransferase"],
        "default_ref": {"low": 8.0, "high": 61.0, "unit": "U/l"}},
    "Alkalische Phosphatase (AP)": {"units": ["U/l", "IU/l", "U/L"], "aliases": ["AP", "ALP", "Alkaline Phosphatase", "alk. Phosphatase"],
        "default_ref": {"low": 40.0, "high": 130.0, "unit": "U/l"}},
    "Bilirubin gesamt": {"units": ["mg/dl", "µmol/l", "mg/dL", "µmol/L"], "aliases": ["Bili ges.", "Gesamtbilirubin", "Total Bilirubin", "TBil"],
        "default_ref": {"low": 0.2, "high": 1.2, "unit": "mg/dl"}},
    "Bilirubin direkt": {"units": ["mg/dl", "µmol/l", "mg/dL", "µmol/L"], "aliases": ["Bili dir.", "Direktes Bilirubin", "Conjugated Bilirubin", "DBil"],
        "default_ref": {"low": 0.0, "high": 0.3, "unit": "mg/dl"}},
    "Total Protein": {"units": ["g/dl", "g/l"], "aliases": ["Gesamtprotein", "TP", "Protein gesamt", "Protein"],
        "default_ref": {"low": 6.0, "high": 8.3, "unit": "g/dl"}},
    "Albumin": {"units": ["g/dl", "g/l"], "aliases": ["Alb", "Albumin"],
        "default_ref": {"low": 3.5, "high": 5.5, "unit": "g/dl"}},
    # Nierenwerte
    "Kreatinin": {"units": ["mg/dl", "mg/dL", "µmol/l", "µmol/L"], "aliases": ["Crea", "Creatinine", "Kreat"],
        "default_ref": {"low": 0.6, "high": 1.2, "unit": "mg/dl"}},
    "Harnstoff": {"units": ["mg/dl", "mmol/l", "mg/dL", "mmol/L"], "aliases": ["Urea", "Harnstoff", "Blutharnstoff"],
        "default_ref": {"low": 17.0, "high": 43.0, "unit": "mg/dl"}},
    "Harnsäure": {"units": ["mg/dl", "µmol/l", "mg/dL", "µmol/L"], "aliases": ["Harns.", "UA", "Uric Acid", "Harnsaure", "SA"],
        "default_ref": {"low": 2.0, "high": 7.5, "unit": "mg/dl"}},
    "eGFR (CKD-EPI)": {"units": ["ml/min/1.73m²", "ml/min/1.73m2", "ml/min"], "aliases": ["eGFR", "CKD-EPI", "EGFR", "estimated GFR", "Estimated Glomerular Filtration Rate", "glomeruläre Filtrationsrate"],
        "default_ref": {"low": 90.0, "high": None, "unit": "ml/min/1.73m²"}},
    "eGFR (MDRD)": {"units": ["ml/min/1.73m²", "ml/min/1.73m2"], "aliases": ["eGFR MDRD", "MDRD", "estimated GFR MDRD"],
        "default_ref": {"low": 90.0, "high": None, "unit": "ml/min/1.73m²"}},
    "Kreatinin-Clearance": {"units": ["ml/min"], "aliases": ["CrCl", "Krea-Clearance", "Creatinine Clearance"],
        "default_ref": {"low": 90.0, "high": None, "unit": "ml/min"}},
    "Cystatin C": {"units": ["mg/l", "mg/L", "mg/dl", "mg/dL", "µg/l", "µg/L"], "aliases": ["Cystatin", "Cyst C", "Zystatin"],
        "default_ref": {"low": 0.6, "high": 1.2, "unit": "mg/l"}},
    # Elektrolyte
    "Natrium": {"units": ["mmol/l", "mEq/l", "mmol/L", "mEq/L"], "aliases": ["Na", "Na+", "Natrium"],
        "default_ref": {"low": 136.0, "high": 145.0, "unit": "mmol/l"}},
    "Kalium": {"units": ["mmol/l", "mEq/l", "mmol/L", "mEq/L"], "aliases": ["K", "K+", "Kalium"],
        "default_ref": {"low": 3.5, "high": 5.0, "unit": "mmol/l"}},
    "Calcium": {"units": ["mg/dl", "mmol/l", "mg/dL", "mmol/L"], "aliases": ["Ca", "Ca2+", "Calcium", "Gesamtkalzium"],
        "default_ref": {"low": 8.5, "high": 10.5, "unit": "mg/dl"}},
    "Magnesium": {"units": ["mg/dl", "mmol/l", "mg/dL", "mmol/L"], "aliases": ["Mg", "Mg2+", "Magnesium"],
        "default_ref": {"low": 1.7, "high": 2.2, "unit": "mg/dl"}},
    "Chlorid": {"units": ["mmol/l", "mEq/l", "mmol/L", "mEq/L"], "aliases": ["Cl", "Cl-", "Chlorid"],
        "default_ref": {"low": 98.0, "high": 107.0, "unit": "mmol/l"}},
    "Phosphat": {"units": ["mg/dl", "mmol/l", "mg/dL", "mmol/L"], "aliases": ["P", "PO4", "Phosphor", "Inorganisches Phosphat"],
        "default_ref": {"low": 2.5, "high": 4.5, "unit": "mg/dl"}},
    # Schilddrüse
    "TSH basal": {"units": ["µIU/ml", "mIU/l", "µIU/mL", "mIU/L", "uIU/ml"], "aliases": ["TSH", "Thyreoidea-stimulierendes Hormon", "Thyrotropin"],
        "default_ref": {"low": 0.27, "high": 4.2, "unit": "µIU/ml"}},
    "fT3": {"units": ["pg/ml", "pmol/l", "pg/mL", "pmol/L"], "aliases": ["ft3", "Freies T3", "Free T3", "Triiodthyronin frei"],
        "default_ref": {"low": 2.0, "high": 4.4, "unit": "pg/ml"}},
    "fT4": {"units": ["ng/dl", "pmol/l", "ng/dL", "pmol/L"], "aliases": ["ft4", "Freies T4", "Free T4", "Thyroxin frei"],
        "default_ref": {"low": 0.93, "high": 1.7, "unit": "ng/dl"}},
    "TPO-Antikörper": {"units": ["IU/ml", "IU/L", "IE/ml", "IE/L", "U/ml", "U/L"], "aliases": ["TPO-Ab", "Anti-TPO", "TPO-AK", "Thyroperoxidase-Antikörper"],
        "default_ref": {"low": 0.0, "high": 34.0, "unit": "IU/ml"}},
    "TRAK": {"units": ["IU/l", "IU/L", "IE/l", "IE/L"], "aliases": ["TRAK", "TSI", "TSH-Rezeptor-Antikörper", "TSHR-Ab"],
        "default_ref": {"low": 0.0, "high": 1.5, "unit": "IU/l"}},
    # Entzündung & Immun
    "CRP": {"units": ["mg/dl", "mg/l", "mg/L", "mg/dL"], "aliases": ["C-reaktives Protein", "CRP", "hs-CRP", "high-sensitivity CRP"],
        "default_ref": {"low": 0.0, "high": 0.5, "unit": "mg/dl"}},
    "BSG": {"units": ["mm/r", "mm/h"], "aliases": ["Blutsenkungsgeschwindigkeit", "BSG", "ESR", "Sedimentation rate"],
        "default_ref": {"low": 0.0, "high": 20.0, "unit": "mm/h"}},
    "IL-6": {"units": ["pg/ml", "pg/mL"], "aliases": ["Interleukin-6", "IL6"],
        "default_ref": {"low": 0.0, "high": 7.0, "unit": "pg/ml"}},
    "TNF-alpha": {"units": ["pg/ml", "pg/mL"], "aliases": ["TNF-a", "TNF-alpha", "Tumor Necrosis Factor alpha", "TNF-α"],
        "default_ref": {"low": 0.0, "high": 8.0, "unit": "pg/ml"}},
    # Antikörper & Immunologie
    "Lactatdehydrogenase (LDH)": {"units": ["U/l", "IU/l", "U/L", "IU/L"], "aliases": ["LDH", "Lactatdehydrogenase", "Lactat dehydrogenase", "Lactic Dehydrogenase"],
        "default_ref": {"low": 100.0, "high": 250.0, "unit": "U/l"}},
    "IgE gesamt": {"units": ["IU/ml", "kU/l", "IU/ml", "kU/L"], "aliases": ["IgE", "Gesamt IgE", "Total IgE", "Immunoglobulin E"],
        "default_ref": {"low": 0.0, "high": 100.0, "unit": "IU/ml"}},
    "Rheumafaktor": {"units": ["IU/ml", "IU/L", "IE/ml", "IE/L", "U/ml", "U/L"], "aliases": ["RF", "Rheumatoid Factor", "Rheuma Faktor", "RF-IgM"],
        "default_ref": {"low": 0.0, "high": 15.0, "unit": "IU/ml"}},
    "Anti-Streptolysin O (ASO)": {"units": ["IU/ml", "IE/ml", "IU/L", "IE/L", "U/ml", "U/L"], "aliases": ["ASO", "ASL", "Antistreptolysin O", "Antistreptolysin", "Streptozym"],
        "default_ref": {"low": 0.0, "high": 200.0, "unit": "IU/ml"}},
    "ANA (Antikörper)": {"units": ["Ratio", "titer", "Einh./ml", "IE/ml"], "aliases": ["ANA", "Antinukleäre Antikörper", "Antinuclear Antibodies", "Autoantikörper"],
        "default_ref": {"low": 0.0, "high": 0.4, "unit": "Ratio"}},
    "ENA Pool": {"units": ["IU/ml", "IE/ml", "Einh./ml", "U/ml"], "aliases": ["ENA Pool Plus", "ENA-Pool", "Extractable Nuclear Antigens", "ENA Pool"],
        "default_ref": {"low": 0.0, "high": 7.0, "unit": "IU/ml"}},
    "Anti-Thyroglobulin (TgAb)": {"units": ["IU/ml", "IE/ml", "Einh./ml", "U/ml"], "aliases": ["Anti-Tg", "Anti TG", "Anti-Thyroglobulin Antibody", "TgAb", "Thyroglobulin-Antikörper"],
        "default_ref": {"low": 0.0, "high": 40.0, "unit": "IU/ml"}},
    # Nierenfunktion & Säure-Basen
    "Base Excess (BE)": {"units": ["mmol/l", "mEq/l", "mmol/L", "mEq/L"], "aliases": ["BE", "Base Excess", "Basenüberschuss"],
        "default_ref": {"low": -3.0, "high": 3.0, "unit": "mmol/l"}},
    # Blutzucker / Diabetes
    "Glukose (nüchtern)": {"units": ["mg/dl", "mmol/l", "mg/dL", "mmol/L"], "aliases": ["Glukose", "Blutzucker", "BZ", "Glucose", "fasting glucose", "Nüchternglukose"],
        "default_ref": {"low": 70.0, "high": 100.0, "unit": "mg/dl"}},
    "HbA1c (%)": {"units": ["%"], "aliases": ["HbA1c", "Glykogenisiertes Hämoglobin", "A1c", "Hemoglobin A1c", "HbA1c (TDH)"],
        "default_ref": {"low": 4.0, "high": 5.7, "unit": "%"}},
    "HbA1c (mmol/mol)": {"units": ["mmol/mol"], "aliases": ["HbA1c IFCC", "HbA1c (IFCC)", "HbA1c (SI)", "Hemoglobin A1c IFCC"],
        "default_ref": {"low": 20.0, "high": 39.0, "unit": "mmol/mol"}},
    "Insulin (nüchtern)": {"units": ["µIU/ml", "mIE/l", "µIU/mL", "mIE/L", "pmol/l", "pmol/L"], "aliases": ["Insulin", "fasting insulin", "Nüchterinsulin"],
        "default_ref": {"low": 2.6, "high": 24.9, "unit": "µIU/ml"}},
    "HOMA-Index": {"units": [], "aliases": ["HOMA", "HOMA-IR", "Homeostasis Model Assessment"],
        "default_ref": {"low": 0.0, "high": 2.5, "unit": ""}},
    # Herz & Gefäße
    "Homocystein": {"units": ["µmol/l", "µmol/L", "umol/l", "umol/L"], "aliases": ["Hcy", "Homocyst(e)in"],
        "default_ref": {"low": 5.0, "high": 15.0, "unit": "µmol/l"}},
    "CK gesamt": {"units": ["U/l", "IU/l", "U/L"], "aliases": ["CK", "CPK", "Creatin-Kinase", "Creatine Kinase"],
        "default_ref": {"low": 30.0, "high": 200.0, "unit": "U/l"}},
    "CK-MB": {"units": ["U/l", "IU/l", "U/L", "ng/ml", "ng/mL"], "aliases": ["CK-MB", "CK-Mass", "CK-MB Mass"],
        "default_ref": {"low": 0.0, "high": 5.0, "unit": "U/l"}},
    "Troponin T": {"units": ["ng/ml", "ng/mL", "µg/l", "µg/L", "ng/l", "ng/L", "pg/ml", "pg/mL"],
        "aliases": ["TnT", "cTnT", "cardiac Troponin T", "Troponin", "hs-TnT", "high-sens Troponin T"],
        "default_ref": {"low": 0.0, "high": 0.01, "unit": "ng/ml"}},
    "NT-proBNP": {"units": ["pg/ml", "pg/mL", "ng/l", "ng/L"], "aliases": ["NT-pro-BNP", "N-terminal pro B-type Natriuretic Peptide"],
        "default_ref": {"low": 0.0, "high": 125.0, "unit": "pg/ml"}},
    "Fibrinogen": {"units": ["mg/dl", "g/l", "mg/dL", "g/L"], "aliases": ["Fibrinogen", "Factor I", "FG"],
        "default_ref": {"low": 200.0, "high": 400.0, "unit": "mg/dl"}},
    "D-Dimere": {"units": ["µg/ml", "mg/l", "µg/mL", "mg/L", "FEU", "DDU"], "aliases": ["DDimer", "D-Dimer", "D-Dimers", "D-Dim"],
        "default_ref": {"low": 0.0, "high": 0.5, "unit": "µg/ml"}},
    # Hormone
    "Cortisol": {"units": ["µg/dl", "nmol/l", "µg/dL", "nmol/L"], "aliases": ["Cortisol", "Hydrocortison", "Cort"],
        "default_ref": {"low": 5.0, "high": 23.0, "unit": "µg/dl"}},
    "Testosteron gesamt": {"units": ["ng/dl", "nmol/l", "ng/dL", "nmol/L"], "aliases": ["Testosteron", "Total Testosterone", "T"],
        "default_ref": {"low": 280.0, "high": 800.0, "unit": "ng/dl"}},
    "Testosteron frei": {"units": ["pg/ml", "pmol/l", "pg/mL", "pmol/L"], "aliases": ["Freies Testosteron", "Free Testosterone", "fT"],
        "default_ref": {"low": 5.0, "high": 21.0, "unit": "pg/ml"}},
    "Östradiol (E2)": {"units": ["pg/ml", "pmol/l", "pg/mL", "pmol/L"], "aliases": ["E2", "Östradiol", "Estradiol", "Estradiol E2"],
        "default_ref": {"low": 10.0, "high": 400.0, "unit": "pg/ml"}},
    "Progesteron": {"units": ["ng/ml", "nmol/l", "ng/dl", "ng/mL", "nmol/L", "ng/dL"], "aliases": ["Progesteron"],
        "default_ref": {"low": 0.1, "high": 25.0, "unit": "ng/ml"}},
    "SHBG": {"units": ["nmol/l", "nmol/L", "IU/l", "IU/L"], "aliases": ["SHBG", "Sexual Hormone Binding Globulin", "HBG", "Sexualhormon-bindendes Globulin"],
        "default_ref": {"low": 15.0, "high": 115.0, "unit": "nmol/l"}},
    "LH": {"units": ["IU/l", "IU/L", "mIU/ml", "mIU/ml"], "aliases": ["LH", "Luteinisierendes Hormon", "Lutropin"],
        "default_ref": {"low": 1.5, "high": 9.3, "unit": "IU/l"}},
    "FSH": {"units": ["IU/l", "IU/L", "mIU/ml", "mIU/ml"], "aliases": ["FSH", "Follikel-stimulierendes Hormon", "Follicle Stimulating Hormone"],
        "default_ref": {"low": 1.5, "high": 12.4, "unit": "IU/l"}},
    "Prolaktin": {"units": ["ng/ml", "µg/l", "pg/ml", "ng/mL", "µg/L", "pg/mL"], "aliases": ["PRL", "Prolactin", "Prolaktin"],
        "default_ref": {"low": 4.0, "high": 23.0, "unit": "ng/ml"}},
    # Urin
    "Urin-pH": {"units": [], "aliases": ["pH Urin", "Urin pH", "pH im Urin"],
        "default_ref": {"low": 5.0, "high": 7.0, "unit": ""}},
    "Urin-spezifisches Gewicht": {"units": [], "aliases": ["spez. Gewicht Urin", "Dichte Urin", "SG Urin", "Specific Gravity"],
        "default_ref": {"low": 1.005, "high": 1.030, "unit": ""}},
    "Urin-Protein": {"units": ["mg/dl", "g/l", "mg/24h", "mg/24h", "mg/dL", "g/L"], "aliases": ["Protein Urin", "Urinprotein", "UP"],
        "default_ref": {"low": 0.0, "high": 30.0, "unit": "mg/24h"}},
    "Urin-Glukose": {"units": ["mg/dl", "mmol/l", "mg/dL", "mmol/L"], "aliases": ["Glukose Urin", "Zucker Urin", "Glykosurie"],
        "default_ref": {"low": 0.0, "high": 0.0, "unit": "mg/dl"}},
    "Urin-Keton": {"units": [], "aliases": ["Keton Urin", "Ketone Urine", "Ketonurie"],
        "default_ref": {"low": 0.0, "high": 0.0, "unit": ""}},
    "Urin-Bilirubin": {"units": [], "aliases": ["Bilirubin Urin"],
        "default_ref": {"low": 0.0, "high": 0.0, "unit": ""}},
    "Urin-Urobilinogen": {"units": ["mg/dl", "mg/l", "mg/dL", "mg/L"], "aliases": ["Urobilinogen", "Urobilinogen Urin", "Uro"],
        "default_ref": {"low": 0.1, "high": 1.0, "unit": "mg/dl"}},
    "Urin-Nitrit": {"units": [], "aliases": ["Nitrit Urin", "Nitrite Urine"],
        "default_ref": {"low": 0.0, "high": 0.0, "unit": ""}},
    "Urin-Leukozyten": {"units": [], "aliases": ["Leukozyten Urin", "Pyurie", "WBC Urine"],
        "default_ref": {"low": 0.0, "high": 0.0, "unit": ""}},
}


def get_canonical_names() -> list[str]:
    """Return the list of canonical biomarker names (backward-compatible)."""
    return list(_CANONICAL_BIOMARKERS.keys())


def get_biomarker_info(canonical_name: str, registry: dict | None = None) -> dict | None:
    """Return {units, aliases} for a canonical name, or None.

    ``registry`` defaults to the static config baseline; pass the active
    DB registry (database.get_registry) to honor accepted proposals.
    """
    return (registry if registry is not None else _CANONICAL_BIOMARKERS).get(canonical_name)


def resolve_canonical(name: str, unit: str | None = None, registry: dict | None = None) -> str | None:
    """Deterministically resolve an extracted biomarker name to its canonical name.

    Returns the canonical name if found via alias match, or None.
    If multiple aliases match, returns the first one found.

    ``registry`` defaults to the static config baseline; pass the active
    DB registry (database.get_registry) to honor accepted proposals.
    """
    name_lower = name.strip().lower()
    for canonical, info in (registry if registry is not None else _CANONICAL_BIOMARKERS).items():
        # Check exact canonical name match (case-insensitive)
        if canonical.lower() == name_lower:
            return canonical
        # Check aliases
        for alias in info.get("aliases", []):
            if alias.lower() == name_lower:
                return canonical
    return None


# Default ranges that describe men only. Applied to anyone else they mark a
# normal value as far too low, so they need a patient whose sex is known.
MALE_ONLY_DEFAULT_RANGES = {"testosteron gesamt", "testosteron frei"}
ANY_SEX = object()


def default_range_applies(canonical_name: str | None, sex) -> bool:
    """False when the default range of this marker is not meant for ``sex``."""
    return (sex is ANY_SEX or sex == "m"
            or (canonical_name or "").strip().lower() not in MALE_ONLY_DEFAULT_RANGES)


def get_default_ref_range(canonical_name: str, unit: str | None = None, registry: dict | None = None,
                          sex=ANY_SEX) -> tuple[float | None, float | None, str | None]:
    """Return (ref_low, ref_high, unit) from the default reference range for a biomarker.

    If the biomarker has no default_ref, no unit was supplied, or the provided
    unit doesn't match the stored unit, returns (None, None, None). A unitless
    measurement has no safe context for a unit-qualified registry range; callers
    must not compare its number with those bounds.

    ``registry`` defaults to the static config baseline; pass the active
    DB registry (database.get_registry) to honor accepted proposals.

    Unit conversion is supported for common lab conversions:
      - Glucose: mg/dl → mmol/l  (÷ 18)
      - Cholesterol: mg/dl → mmol/l  (÷ 38.67)
      - Triglycerides: mg/dl → mmol/l  (÷ 88.57)
      - Creatinine: mg/dl → µmol/l  (× 88.4)
      - Bilirubin: mg/dl → µmol/l  (× 17.1)
      - Urea: mg/dl → mmol/l  (÷ 6.006)
      - Iron: µg/dl → nmol/l  (× 179.067)
      - Vitamin B12: pg/ml → pmol/l  (× 0.738)
      - Vitamin D: ng/ml → nmol/l  (× 2.496)
      - Folate: ng/ml → nmol/l  (× 2.266)
      - Testosterone: ng/dl → nmol/l  (× 0.0347)
      - Estradiol: pg/ml → pmol/l  (× 3.671)
      - Progesterone: ng/ml → nmol/l  (× 3.18)
      - Cortisol: µg/dl → nmol/l  (× 27.59)
      - HbA1c % → mmol/mol  ((% - 2.15) × 10.929)
    """
    active_registry = registry if registry is not None else _CANONICAL_BIOMARKERS
    info = active_registry.get(canonical_name)
    if not info or "default_ref" not in info or not default_range_applies(canonical_name, sex):
        return None, None, None

    default_ref = info["default_ref"]
    ref_unit = default_ref.get("unit", "")
    ref_low = default_ref.get("low")
    ref_high = default_ref.get("high")

    if unit is None or not str(unit).strip():
        # A number without a unit cannot be compared with a unit-qualified
        # registry range.  The extractor/backfill must leave the bounds unknown
        # instead of inventing a unit context.
        return None, None, None
    if _norm_unit(unit) == _norm_unit(ref_unit):
        # Unit matches — return as-is.
        return ref_low, ref_high, ref_unit

    # Attempt unit conversion (name-aware). If unsupported, return no range
    # rather than a value in the wrong unit (which would cause false flags).
    converted_low, converted_high = _convert_ref_range(canonical_name, ref_low, ref_high, ref_unit, unit)
    if converted_low is None and converted_high is None:
        return None, None, None
    return converted_low, converted_high, unit.strip().lower()


# Per-biomarker linear conversion factors. Each entry is
# (canonical_name_lower, unit_a, unit_b, k) meaning ``value_in_unit_b = value_in_unit_a * k``.
# Both directions are indexed (the reverse uses 1/k). This makes the converter
# name-aware so biomarkers sharing a unit pair (e.g. glucose vs. cholesterol,
# both mg/dl ↔ mmol/l) use their own factor instead of the first branch winning.
_LINEAR_CONVERSIONS = [
    ("glukose (nüchtern)", "mg/dl", "mmol/l", 1.0 / 18.0),
    ("cholesterin gesamt", "mg/dl", "mmol/l", 1.0 / 38.67),
    ("hdl-cholesterin", "mg/dl", "mmol/l", 1.0 / 38.67),
    ("ldl-cholesterin", "mg/dl", "mmol/l", 1.0 / 38.67),
    ("vldl-cholesterin", "mg/dl", "mmol/l", 1.0 / 38.67),
    ("triglyceride", "mg/dl", "mmol/l", 1.0 / 88.57),
    ("harnstoff", "mg/dl", "mmol/l", 1.0 / 6.006),
    ("kreatinin", "mg/dl", "umol/l", 88.4),
    ("bilirubin gesamt", "mg/dl", "umol/l", 17.1),
    ("bilirubin direkt", "mg/dl", "umol/l", 17.1),
    ("harnsäure", "mg/dl", "umol/l", 59.48),
    ("eisen", "ug/dl", "nmol/l", 179.067),
    ("cortisol", "ug/dl", "nmol/l", 27.59),
    ("vitamin b12", "pg/ml", "pmol/l", 0.738),
    ("östradiol (e2)", "pg/ml", "pmol/l", 3.671),
    ("testosteron frei", "pg/ml", "pmol/l", 3.467),
    ("vitamin d (25-oh)", "ng/ml", "nmol/l", 2.496),
    ("folsäure", "ng/ml", "nmol/l", 2.266),
    ("testosteron gesamt", "ng/dl", "nmol/l", 0.0347),
    ("progesteron", "ng/dl", "nmol/l", 0.0318),
    ("progesteron", "ng/ml", "nmol/l", 3.18),
    # D-Dimer: µg/ml == mg/l (both 10⁻³ g per litre), µg/l is 1000× that.
    ("d-dimere", "ug/ml", "mg/l", 1.0),
    ("d-dimere", "ug/ml", "ug/l", 1000.0),
    # ng/ml is a common lab-report variant of ng/dl (1 dl = 100 ml → ×100).
    ("testosteron gesamt", "ng/ml", "ng/dl", 100.0),
    ("progesteron", "ng/ml", "ng/dl", 100.0),
]


def _norm_unit(unit: str) -> str:
    """Normalize a unit string for conversion-table lookup.

    Collapses internal whitespace (so 'ml/ min' == 'ml/min'), lower-cases and
    maps µ→u. Lab units never contain meaningful internal spaces, so collapsing
    every whitespace run is safe and keeps the conversion/equivalence tables
    free of per-spacing band-aids.
    """
    return re.sub(r"\s+", "", unit).lower().replace("µ", "u")


# Notation variants of the SAME physical unit. Keys are _norm_unit() forms;
# values are group ids. Two units in the same group need NO numeric conversion
# — only a label change (e.g. "/nl" → "10^3/µl", "tsd/µl" → "10³/µl").
_UNIT_EQUIV: dict[str, str] = {
    # Leukozyten / Thrombozyten: 10³ per µl (per nl is the same magnitude:
    # 1 µl = 1000 nl → X/nl == X·10³/µl)
    "/nl": "1e3_per_ul",
    "tsd/ul": "1e3_per_ul",
    "10^3/ul": "1e3_per_ul",
    "10³/ul": "1e3_per_ul",
    # Erythrozyten: 10⁶ per µl (1 µl = 10⁶ pl → X/pl == X·Mio./µl)
    "/pl": "1e6_per_ul",
    "mio./ul": "1e6_per_ul",
    "10^6/ul": "1e6_per_ul",
    "10⁶/ul": "1e6_per_ul",
    # TSH: mU/l == mIU/l (U/IU used interchangeably) and µIU/ml == mIU/l
    # (1 µIU/ml = 1000 µIU/l = 1 mIU/l). "ulu/ml" is a known OCR/typo of µIU/ml.
    "mu/l": "miu_per_l",
    "miu/l": "miu_per_l",
    "uiu/ml": "miu_per_l",
    "ulu/ml": "miu_per_l",
    # Flow: ml per minute. Spacing variants ('ml/ min', 'ml /min') are handled
    # by _norm_unit collapsing whitespace, so only the canonical form is listed.
    "ml/min": "ml_per_min",
    # eGFR is reported per minute normalised to body surface. The printed form
    # varies ('ml/min/1.73m²', 'ml/min/1.73m2', and the truncated 'ml/min/1.73'
    # an OCR pass emits when the superscript is dropped). All three are the SAME
    # quantity; 'ml/min' (the plain group above) is a DIFFERENT quantity (not
    # BSA-normalised) and must never collapse into this one.
    "ml/min/1.73m²": "ml_per_min_173",
    "ml/min/1.73m2": "ml_per_min_173",
    "ml/min/1.73": "ml_per_min_173",
    # Mass concentration where the metric prefix moved between numerator and
    # denominator but the ratio is identical: 1 ng/l == 1 pg/ml (both 10⁻⁹ g per
    # litre). Troponin T is printed both ways by different labs.
    "ng/l": "pg_per_ml",
    "pg/ml": "pg_per_ml",
    # Count per litre with a thousands prefix written as a word: 'Tsd/µl'
    # (Tausend) is the same magnitude as 10³/µl. Already covered above via
    # 'tsd/ul'; the bare '/µl' with no prefix is NOT here — it is ambiguous
    # about magnitude and handled by the ingestion guard, not silently rewritten.
}

# A display spelling to rewrite each notation group to when the marker has no
# registry unit to defer to (see canonicalize_unit). Keys are group ids.
_UNIT_CANONICAL_DISPLAY: dict[str, str] = {
    "1e3_per_ul": "10³/µl",
    "1e6_per_ul": "10⁶/µl",
    "miu_per_l": "mIU/l",
    "ml_per_min": "ml/min",
    "ml_per_min_173": "ml/min/1.73m²",
    "pg_per_ml": "pg/ml",
}

# Words that are column HEADERS, never measurement units. A vision model that
# reads the table header into the "unit" field emits exactly these (the live DB
# had the literal string "Unit" stored as a unit). Matching is on the
# whitespace-collapsed, lower-cased form. Deliberately only whole dictionary
# words — a real unit is never one of these, so dropping them is lossless.
_UNIT_TOKEN_BLACKLIST: frozenset[str] = frozenset({
    "unit", "units", "einheit", "u.e", "ue", "messgroesse", "messgröße",
    "ref", "refs", "referenz", "referenzbereich", "refrange", "reference",
    "norm", "normbereich", "soll", "sollbereich", "sollwert", "target",
    "wert", "messwert", "value", "result", "ergebnis", "messergebnis",
    "method", "methode", "methodik", "parameter", "label", "bezeichnung",
    "flag", "status", "hinweis", "test", "testart", "analyse", "parameter",
    "kuerzel", "kürzel", "abk", "abkuerzung", "abkürzung", "column", "spalte",
})


def _is_header_token(unit_norm: str) -> bool:
    """True when a normalised unit string is really a leaked column header."""
    return unit_norm in _UNIT_TOKEN_BLACKLIST


def sanitize_unit(unit: str | None) -> str | None:
    """Clean an extracted unit at ingestion. Returns None when it is not a unit.

    Collapses stray internal whitespace (like ``database.clean_unit``) and drops
    two classes of garbage the model emits: an empty/punctuation-only string,
    and a leaked column-header word ("Unit", "Einheit", "Referenzbereich", …).
    A header word is never a real unit, so returning None is safe.  The reading
    itself may be dimensionless and remains valid; callers must only avoid
    inventing a unit-qualified registry default for it.
    """
    if unit is None:
        return None
    cleaned = re.sub(r"\s+", "", str(unit))
    if not cleaned or cleaned in ("-", "—", "–", ".", "n.a", "n.n", "na", "nn"):
        return None
    if _is_header_token(cleaned.lower()):
        return None
    return cleaned


def canonicalize_unit(canonical_name: str | None, unit: str | None,
                      registry: dict | None = None) -> str | None:
    """Rewrite a unit to the marker's own registry spelling when safe.

    Value-preserving ONLY — it never changes the number, just the label, so it
    is safe to run on existing rows. Two rewrites:
      1. The unit already matches one of the marker's registry units
         (case/spacing-insensitive) → return that registry spelling. This fixes
         case drift ('ML/MIN' → 'ml/min') and keeps one marker on one spelling.
      2. The unit is a notation variant (same physical unit, see ``_UNIT_EQUIV``)
         of exactly one of the marker's registry units → return that registry
         spelling ('Tsd/µl' → '10³/µl', 'ng/l' → 'pg/ml', 'µIU/ml' → 'mIU/l').
    Anything else (an unknown or ambiguous unit) is returned unchanged so the
    ingestion guard can flag it rather than guess.
    """
    if unit is None:
        return None
    cleaned = sanitize_unit(unit)
    if cleaned is None:
        return None
    info = (registry if registry is not None else _CANONICAL_BIOMARKERS).get(canonical_name) if canonical_name else None
    reg_units = list((info or {}).get("units") or [])
    if not reg_units:
        return cleaned

    u_norm = _norm_unit(cleaned)
    # 1) Already one of the marker's units (modulo case/spacing) → registry spelling.
    for ru in reg_units:
        if _norm_unit(ru) == u_norm:
            return ru
    # 2) Notation variant of one or more registry units → the first such
    #    registry spelling ('Tsd/µl' → '10³/µl', 'ng/l' → 'pg/ml',
    #    'µIU/ml' → 'mIU/l', '/pl' → 'Mio./µl'). All are numerically identical.
    group = _UNIT_EQUIV.get(u_norm)
    if group is not None:
        matches = [ru for ru in reg_units if _UNIT_EQUIV.get(_norm_unit(ru)) == group]
        if matches:
            return matches[0]
        # The marker lists no unit in this group; normalise the notation to the
        # group's canonical display so at least the spelling is standard.
        return _UNIT_CANONICAL_DISPLAY.get(group, cleaned)
    return cleaned


def unit_known_for_marker(canonical_name: str | None, unit: str | None,
                          registry: dict | None = None) -> bool:
    """True when ``unit`` is a plausible unit for this marker.

    Plausible means EITHER it matches (or is a notation variant of) one of the
    marker's own registry units, OR it is not a recognised lab unit anywhere in
    the registry. The second clause keeps the guard quiet on ambiguous fragments
    ('/l', '/ml' — a truncated mantissa, not a category error) and on a real
    unit a marker happens not to list. Only a unit that IS a known unit for some
    marker but incompatible with THIS one — ALT in 'mg/dl', Glukose in 'U/l', a
    gross enzyme↔mass mix-up — returns False and gets flagged. An unregistered
    marker or an empty unit returns True (nothing to contradict the unit).
    Callers run this AFTER :func:`canonicalize_unit`, so a mere notation
    difference ('Tsd/µl' vs '10³/µl') is already reconciled and never reaches
    here as a mismatch."""
    if not unit:
        return True
    active = registry if registry is not None else _CANONICAL_BIOMARKERS
    u_norm = _norm_unit(unit)
    info = active.get(canonical_name) if canonical_name else None
    reg_units = list((info or {}).get("units") or [])
    # An unregistered marker (or one with no units listed) has nothing to
    # contradict the unit — we do not know what it is ever measured in, so a
    # unit that happens to match some OTHER marker is NOT evidence of a mix-up.
    # Flagging it would punish the very markers the Mapping tab already surfaces
    # as 'unregistered' (they have no registry units to compare against).
    if not reg_units:
        return True
    for ru in reg_units:
        if _norm_unit(ru) == u_norm or _units_equivalent(u_norm, _norm_unit(ru)):
            return True
    # Not compatible with this marker — is it a recognised lab unit at all? If it
    # is (used by some other marker), this is a category mix-up worth flagging;
    # if not, it is an unknown/ambiguous string we deliberately leave alone.
    #
    # A bare denominator with no numerator magnitude ('/l', '/ml', '/µl', '/ul')
    # is magnitude-AMBIGUOUS, not a category error: a count written '/µl' could
    # be 10³/µl or 10⁶/µl, and the guard cannot know which. So it is never
    # flagged, even though some marker (Leukozyten) lists a bare '/µl' — without
    # this, Thrombozyten stored as '/ul' would false-flag against Leukozyten's
    # '/µl'. Ambiguous fragments stay silent by design (see AGENTS notes).
    if u_norm.startswith("/"):
        return True
    recognised = any(
        _norm_unit(ru) == u_norm or _units_equivalent(u_norm, _norm_unit(ru))
        for entry in active.values() for ru in (entry.get("units") or [])
    )
    return not recognised


_SPECIMEN_WORD = re.compile(
    r"\b(?:(urin\w*|(?:sammel|spontan|mittelstrahl)urin|harn(?!stoff|s(?:ä|ae)ure)\w*)"
    r"|(stuhl\w*|stool)|(liquor\w*|csf))\b", re.IGNORECASE)
_SPECIMEN_PREFIX = {"urine": "Urin", "stool": "Stuhl", "csf": "Liquor"}


def specimen_of(name: str | None) -> str | None:
    """'urine', 'stool' or 'csf' when a marker name says so, else None (blood)."""
    match = _SPECIMEN_WORD.search(name or "")
    return ("urine", "stool", "csf")[match.lastindex - 1] if match else None


def marker_fits_specimen(canonical_name: str, specimen: str | None,
                         registry: dict | None = None) -> bool:
    """False when a urine/stool/CSF reading would be filed under a blood marker."""
    if specimen is None:
        return True
    active = registry if registry is not None else _CANONICAL_BIOMARKERS
    names = [canonical_name, *((active.get(canonical_name) or {}).get("aliases") or [])]
    return any(specimen_of(name) == specimen for name in names)


def specimen_marker_name(name: str, specimen: str | None,
                         registry: dict | None = None) -> str | None:
    """Marker name for a reading that is printed without its material.

    A urine section often just says 'Leukozyten'. Returns None when the name
    can be used as it is (blood, or the material is already in the name).
    """
    prefix = _SPECIMEN_PREFIX.get(specimen or "")
    if prefix is None or specimen_of(name) is not None:
        return None
    for candidate in (f"{prefix}-{name}", f"{name} {prefix}", f"{prefix} {name}"):
        resolved = resolve_canonical(candidate, registry=registry)
        if resolved:
            return resolved
    resolved = resolve_canonical(name, registry=registry)
    if resolved and marker_fits_specimen(resolved, specimen, registry):
        return resolved
    return f"{prefix}-{name}"


def marker_base(canonical_name: str | None) -> str:
    """Strip a trailing parenthetical from a canonical name.

    ``'HbA1c (%)'`` → ``'HbA1c'``, ``'eGFR (CKD-EPI)'`` → ``'eGFR'``,
    ``'CRP'`` → ``'CRP'``. Mirrors ``database._canonical_base`` — duplicated
    here because the dependency runs the other way (database imports config),
    so config must never import database.

    This is what makes the UI able to show ONE ``HbA1c`` entry instead of one
    per unit-qualified variant: ``HbA1c (%)`` and ``HbA1c (mmol/mol)`` share a
    base, so they group together and the unit becomes a second-level choice.
    """
    if not canonical_name:
        return ""
    name = canonical_name.strip()
    if "(" in name and name.endswith(")"):
        return name[:name.rfind("(")].strip()
    return name


def embedded_unit(canonical_name: str | None, registry: dict | None = None) -> str | None:
    """Return the unit a canonical name embeds in its trailing parenthetical.

    ``'HbA1c (%)'`` → ``'%'``, ``'HbA1c (mmol/mol)'`` → ``'mmol/mol'``.
    Returns ``None`` when the parenthetical is NOT a unit for this marker —
    ``'ALT (GPT)'``, ``'Hämoglobin (Hb)'``, ``'Vitamin D (25-OH)'``,
    ``'Östradiol (E2)'``, ``'eGFR (CKD-EPI)'``, ``'Base Excess (BE)'``.

    The test is the marker's OWN registry units (case/spacing/notation
    insensitive), which separates a unit qualifier from a parenthesised
    abbreviation with no hardcoded list of names — and stays cheap enough to
    call once per data point (a marker lists 1-4 units). A marker that embeds a
    unit it does not list in ``units`` reports no embedded unit; that is the
    safe direction, since the consequence is only that the UI prints the unit
    once more rather than swallowing a real one.
    """
    if not canonical_name:
        return None
    name = canonical_name.strip()
    if "(" not in name or not name.endswith(")"):
        return None
    inner = name[name.rfind("(") + 1:-1].strip()
    if not inner:
        return None
    info = (registry if registry is not None else _CANONICAL_BIOMARKERS).get(canonical_name)
    reg_units = list((info or {}).get("units") or [])
    inner_norm = _norm_unit(inner)
    for ru in reg_units:
        if _norm_unit(ru) == inner_norm or _units_equivalent(inner_norm, _norm_unit(ru)):
            return ru
    return None


def name_has_unit(canonical_name: str | None, unit: str | None,
                  registry: dict | None = None) -> bool:
    """True when ``canonical_name`` already embeds ``unit`` in its parenthetical.

    ``('HbA1c (%)', '%')`` → True; ``('HbA1c (%)', 'mmol/mol')`` → False;
    ``('ALT (GPT)', 'U/l')`` → False (``GPT`` is an abbreviation, not a unit).
    Equivalence-aware, so a notation variant counts as already-present. The UI
    uses this to avoid printing the unit twice — ``HbA1c (%)`` already says
    ``%``, so appending the stored unit yields the redundant ``HbA1c (%) (%)``.
    """
    if not unit:
        return False
    embedded = embedded_unit(canonical_name, registry)
    if embedded is None:
        return False
    return _norm_unit(embedded) == _norm_unit(unit) or _units_equivalent(embedded, unit)


def resolve_unit_qualified_variant(canonical: str | None, unit: str | None,
                                   registry: dict | None = None) -> str | None:
    """Snap a unit-qualified canonical name to the sibling variant matching ``unit``.

    ``('HbA1c (mmol/mol)', '%')`` → ``'HbA1c (%)'``.

    This is the ingestion fix for the unit drift that made one marker look like
    several. A name read off a PDF as a bare ``HbA1c`` resolves through the
    alias table to whichever variant is listed FIRST, and an LLM name mapping
    can pick the wrong one — so the live DB ended up with rows named
    ``HbA1c (mmol/mol)`` whose value, unit and reference range are all in ``%``.
    The name then contradicts the data, and every picker shows a phantom marker.

    Deliberately narrow, because guessing here would corrupt correct data:
      - fires only when BOTH names are unit-qualified variants of the SAME base
        (``embedded_unit`` non-null, ``marker_base`` equal), so a marker whose
        parenthetical is an abbreviation (``ALT (GPT)``) is never touched;
      - fires only when the row's unit is INCOMPATIBLE with the current name and
        EXACTLY matches a sibling's — never when no sibling fits (``HbA1c (%)
        `` stored as ``mg/l`` stays put and is left to the category-error guard);
      - renames only. The value, unit and reference range are never converted,
        so the number the lab printed is untouched.
    """
    if not canonical or not unit:
        return canonical
    active = registry if registry is not None else _CANONICAL_BIOMARKERS
    own_unit = embedded_unit(canonical, active)
    if own_unit is None:
        return canonical
    unit_norm = _norm_unit(unit)
    if _norm_unit(own_unit) == unit_norm or _units_equivalent(own_unit, unit):
        return canonical  # the name already says this unit — nothing to fix
    base = marker_base(canonical).lower()
    for other in active:
        if other == canonical or marker_base(other).lower() != base:
            continue
        other_unit = embedded_unit(other, active)
        if other_unit and (_norm_unit(other_unit) == unit_norm
                           or _units_equivalent(other_unit, unit)):
            return other
    return canonical


def _units_equivalent(from_unit: str, to_unit: str) -> bool:
    """True when both units are notation variants of the same physical unit."""
    a = _norm_unit(from_unit)
    b = _norm_unit(to_unit)
    if not a or not b:
        return False
    ga = _UNIT_EQUIV.get(a)
    gb = _UNIT_EQUIV.get(b)
    return ga is not None and ga == gb


# Index of (name, from_unit, to_unit) → multiplier. Built once at import time.
_CONVERSION_INDEX = {}
for _name, _ua, _ub, _k in _LINEAR_CONVERSIONS:
    _CONVERSION_INDEX[(_name, _ua, _ub)] = _k
    _CONVERSION_INDEX[(_name, _ub, _ua)] = 1.0 / _k


def _convert_ref_range(canonical_name: str | None, low: float | None, high: float | None, from_unit: str, to_unit: str) -> tuple[float | None, float | None]:
    """Convert reference range values between compatible units (name-aware).

    ``canonical_name`` disambiguates biomarkers that share a unit pair (e.g.
    glucose vs. cholesterol, both mg/dl ↔ mmol/l). Returns
    (converted_low, converted_high), or (None, None) when the conversion is not
    supported — callers must treat that as "no range", never as an unchanged value.
    """
    if low is None and high is None:
        return None, None

    from_u = _norm_unit(from_unit)
    to_u = _norm_unit(to_unit)
    if not from_u or not to_u:
        return None, None
    if from_u == to_u:
        # Identical unit — nothing to convert; values pass through unchanged.
        return low, high

    # Dimensionless target ("none", "—", "-"): the value is a pure ratio and
    # needs no numeric conversion — only the label changes.
    if to_u in ("none", "-", "—", ""):
        return low, high

    # Notation variants of the same physical unit (e.g. "/nl" → "10^3/µl"):
    # numerically identical, so values pass through unchanged.
    if _units_equivalent(from_u, to_u):
        return low, high

    # HbA1c: % ↔ mmol/mol — affine (offset + scale), handled before the linear table.
    if {from_u, to_u} == {"%", "mmol/mol"}:
        if to_u == "mmol/mol":
            return ((low - 2.15) * 10.929 if low is not None else None,
                    (high - 2.15) * 10.929 if high is not None else None)
        return ((low / 10.929) + 2.15 if low is not None else None,
                (high / 10.929) + 2.15 if high is not None else None)

    # Linear conversions, keyed by (canonical name, from_unit, to_unit).
    key = (canonical_name.strip().lower() if canonical_name else "", from_u, to_u)
    factor = _CONVERSION_INDEX.get(key)
    if factor is None:
        return None, None
    return _apply(low, high, factor, False)


def _apply(low: float | None, high: float | None, factor: float, divide: bool) -> tuple[float | None, float | None]:
    """Apply a conversion factor to low/high values.

    If divide=True, divides by factor; otherwise multiplies.
    """
    if divide:
        return (low / factor if low is not None else None), (high / factor if high is not None else None)
    else:
        return (low * factor if low is not None else None), (high * factor if high is not None else None)


CANONICAL_BIOMARKERS = get_canonical_names()  # backward-compatible list

# Per-biomarker critical-value direction. For most markers a value far beyond
# EITHER bound is dangerous ("both"). Some markers are only clinically
# meaningful in one direction, so a violation on the other side must NOT be
# flagged as a critical value:
#   "high" -> only values ABOVE the upper limit matter (e.g. COHb: elevated
#             carboxyhemoglobin = CO poisoning; a low value is not dangerous)
#   "low"  -> only values BELOW the lower limit matter (e.g. eGFR: reduced
#             kidney function is bad, an elevated value is not)
# Keyed by base name (case-insensitive, unit suffix in parens stripped).
# Any marker not listed here defaults to "both".
CRITICAL_DIRECTIONS = {
    "cohb": "high",
    "egfr": "low",
}


def get_critical_direction(canonical_name: str | None) -> str:
    """Return the clinically-meaningful direction for critical-value detection.

    Returns 'high' (only above-range is dangerous), 'low' (only below-range),
    or 'both' (default). Keyed by base name, case-insensitive, with any unit
    suffix in parens stripped so "COHb" and "COHb (%)" both resolve.
    """
    if not canonical_name:
        return "both"
    base = canonical_name.strip().lower()
    if "(" in base and base.endswith(")"):
        base = base[:base.rfind("(")].strip()
    return CRITICAL_DIRECTIONS.get(base, "both")


# Clinically related biomarker groups. When the LLM interprets ONE biomarker
# in isolation it cannot tell e.g. microcytic from macrocytic anaemia — the
# interpretation call therefore also receives the latest values of the
# markers listed here. Keyed by canonical name (exact case); lookup is
# case-insensitive. Kept deliberately small (3-6 markers) to bound prompt
# size for the local model.
RELATED_BIOMARKERS = {
    # ── Red blood cell panel ────────────────────────────────────────────────
    "Hämoglobin (Hb)": ["MCV", "MCH", "Hämatokrit (Hkt)", "Erythrozyten (RBC)", "Ferritin"],
    "Hämatokrit (Hkt)": ["Hämoglobin (Hb)", "MCV", "Erythrozyten (RBC)"],
    "Erythrozyten (RBC)": ["Hämoglobin (Hb)", "MCV", "Hämatokrit (Hkt)"],
    "MCV": ["Hämoglobin (Hb)", "MCH", "MCHC", "Ferritin", "Vitamin B12", "Folsäure"],
    "MCH": ["MCV", "MCHC", "Hämoglobin (Hb)"],
    "MCHC": ["MCV", "MCH", "Hämoglobin (Hb)"],
    "Ferritin": ["Eisen", "Transferrin", "Transferrinsättigung", "CRP", "Hämoglobin (Hb)", "MCV"],
    "Eisen": ["Ferritin", "Transferrin", "Transferrinsättigung", "Hämoglobin (Hb)", "MCV"],
    "Transferrin": ["Eisen", "Ferritin", "Transferrinsättigung"],
    "Transferrinsättigung": ["Eisen", "Ferritin", "Transferrin"],
    "Vitamin B12": ["Folsäure", "MCV", "Hämoglobin (Hb)"],
    "Folsäure": ["Vitamin B12", "MCV", "Hämoglobin (Hb)"],
    # ── White blood cells ───────────────────────────────────────────────────
    "Leukozyten (WBC)": ["Neutrophile Granulozyten", "Lymphozyten", "CRP"],
    "Neutrophile Granulozyten": ["Leukozyten (WBC)", "Lymphozyten", "CRP"],
    "Lymphozyten": ["Leukozyten (WBC)", "Neutrophile Granulozyten", "CRP"],
    "Thrombozyten (PLT)": ["Leukozyten (WBC)", "Hämoglobin (Hb)", "CRP"],
    # ── Liver ───────────────────────────────────────────────────────────────
    "ALT (GPT)": ["AST (GOT)", "Gamma-GT (GGT)", "Alkalische Phosphatase (AP)", "Bilirubin gesamt", "Albumin"],
    "AST (GOT)": ["ALT (GPT)", "Gamma-GT (GGT)", "Bilirubin gesamt", "Albumin"],
    "Gamma-GT (GGT)": ["ALT (GPT)", "AST (GOT)", "Alkalische Phosphatase (AP)", "Bilirubin gesamt"],
    "Alkalische Phosphatase (AP)": ["Gamma-GT (GGT)", "ALT (GPT)", "Bilirubin gesamt", "Calcium"],
    "Bilirubin gesamt": ["ALT (GPT)", "AST (GOT)", "Gamma-GT (GGT)", "Alkalische Phosphatase (AP)", "Hämoglobin (Hb)"],
    "Albumin": ["Total Protein", "Kreatinin", "ALT (GPT)", "CRP"],
    # ── Kidney ──────────────────────────────────────────────────────────────
    "Kreatinin": ["eGFR (CKD-EPI)", "Harnstoff", "Harnsäure", "Cystatin C", "Albumin"],
    "eGFR (CKD-EPI)": ["Kreatinin", "Harnstoff", "Cystatin C", "Albumin"],
    "Harnstoff": ["Kreatinin", "eGFR (CKD-EPI)", "Albumin"],
    "Harnsäure": ["Kreatinin", "eGFR (CKD-EPI)"],
    # ── Electrolytes ────────────────────────────────────────────────────────
    "Natrium": ["Kalium", "Chlorid", "Calcium", "Kreatinin"],
    "Kalium": ["Natrium", "Calcium", "Kreatinin", "eGFR (CKD-EPI)"],
    "Calcium": ["Albumin", "Phosphat", "Magnesium", "Vitamin D (25-OH)", "Kreatinin"],
    "Magnesium": ["Calcium", "Kalium", "Natrium"],
    "Chlorid": ["Natrium", "Kalium"],
    "Phosphat": ["Calcium", "Vitamin D (25-OH)", "Kreatinin"],
    # ── Thyroid ─────────────────────────────────────────────────────────────
    "TSH basal": ["fT3", "fT4", "TPO-Antikörper", "TRAK"],
    "fT3": ["TSH basal", "fT4"],
    "fT4": ["TSH basal", "fT3"],
    "TPO-Antikörper": ["TSH basal", "fT4", "fT3"],
    "TRAK": ["TSH basal", "fT4", "fT3"],
    # ── Metabolic / diabetes ────────────────────────────────────────────────
    "Glukose (nüchtern)": ["HbA1c (%)", "HbA1c (mmol/mol)", "Insulin (nüchtern)", "Triglyceride"],
    "HbA1c (%)": ["Glukose (nüchtern)", "HbA1c (mmol/mol)"],
    "HbA1c (mmol/mol)": ["Glukose (nüchtern)", "HbA1c (%)"],
    "Insulin (nüchtern)": ["Glukose (nüchtern)", "HbA1c (%)", "C-Peptid"],
    # ── Lipids ──────────────────────────────────────────────────────────────
    "Cholesterin gesamt": ["HDL-Cholesterin", "LDL-Cholesterin", "Triglyceride"],
    "HDL-Cholesterin": ["Cholesterin gesamt", "LDL-Cholesterin", "Triglyceride"],
    "LDL-Cholesterin": ["Cholesterin gesamt", "HDL-Cholesterin", "Triglyceride"],
    "Triglyceride": ["Cholesterin gesamt", "HDL-Cholesterin", "LDL-Cholesterin", "Glukose (nüchtern)"],
    # ── Inflammation ────────────────────────────────────────────────────────
    "CRP": ["BSG", "IL-6", "Albumin", "Leukozyten (WBC)", "Ferritin"],
    "BSG": ["CRP", "Albumin", "Leukozyten (WBC)"],
    "IL-6": ["CRP", "BSG", "Leukozyten (WBC)"],
    # ── Cardiac / muscle ────────────────────────────────────────────────────
    "CK gesamt": ["CK-MB", "Troponin T", "Kreatinin"],
    "CK-MB": ["CK gesamt", "Troponin T"],
    "Troponin T": ["CK gesamt", "NT-proBNP"],
    "NT-proBNP": ["Troponin T", "Kreatinin", "Albumin"],
    # ── Bone / nutrition ────────────────────────────────────────────────────
    "Vitamin D (25-OH)": ["Calcium", "Phosphat", "Parathormon (PTH)", "Magnesium"],
}


def get_related_biomarkers(canonical_name: str | None) -> list[str]:
    """Return clinically related canonical biomarker names (may be empty).

    Lookup is case-insensitive so registry variants with different casing still
    resolve. Returned names are canonical registry names — callers match them
    against DataPoint.canonical_name case-insensitively.
    """
    if not canonical_name:
        return []
    name = canonical_name.strip()
    for key, related in RELATED_BIOMARKERS.items():
        if key.lower() == name.lower():
            return list(related)
    return []


RISK_CONFIG = {
    "critical_margin_pct": 20,
    "concerning_trend_pct": 15,
    "concerning_trend_min_points": 2,
    "max_flags": 10,
    "improvement_lookback_years": 2,
    # Missing-marker detection
    "missing_marker_lookback_days": 180,
    "missing_marker_required_markers": [
        "Glukose (nüchtern)", "HbA1c (%)",
        "Cholesterin gesamt", "HDL-Cholesterin", "LDL-Cholesterin", "Triglyceride",
        "Kreatinin", "eGFR (CKD-EPI)",
        "TSH basal",
        "Ferritin", "Vitamin D (25-OH)", "Vitamin B12",
        "ALT (GPT)", "AST (GOT)", "Gamma-GT (GGT)",
        "Natrium", "Kalium",
    ],
    # A joint pattern older than this (seen from the newest measurement) is
    # history: it stays visible as information, never as a current warning.
    "cross_pattern_current_days": 365,
    # Cross-biomarker correlation rules
    "cross_biomarker_rules": [
        {
            "id": "ck_troponin_cardiac",
            "name": "CK + Troponin T erhöht",
            "description_template": "risk_ck_troponin",
            "pattern": "any_high",
            "markers": [
                {"canonical": "CK gesamt", "condition": "high"},
                {"canonical": "Troponin T", "condition": "high"},
            ],
            "severity_modifier": 1,  # upgrade severity
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "ck_troponin_isolated_ck",
            "name": "CK erhöht ohne erhöhtes Troponin T",
            "description_template": "risk_ck_isolated",
            "pattern": "any_high",
            "markers": [
                {"canonical": "CK gesamt", "condition": "high"},
                {"canonical": "Troponin T", "condition": "normal_or_missing"},
            ],
            "severity_modifier": -1,  # downgrade severity
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "ck_mb_troponin_cardiac",
            "name": "CK-MB + Troponin T erhöht",
            "description_template": "risk_ckmb_troponin",
            "pattern": "any_high",
            "markers": [
                {"canonical": "CK-MB", "condition": "high"},
                {"canonical": "Troponin T", "condition": "high"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "ldl_hdl_cardio",
            "name": "LDL hoch + HDL niedrig",
            "description_template": "risk_ldl_hdl",
            "pattern": "any_high",
            "markers": [
                {"canonical": "LDL-Cholesterin", "condition": "high"},
                {"canonical": "HDL-Cholesterin", "condition": "low"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "tsh_ft3_ft4_hyper",
            "name": "TSH niedrig + fT3 hoch",
            "description_template": "risk_tsh_ft",
            "pattern": "any_high",
            "markers": [
                {"canonical": "TSH basal", "condition": "low"},
                {"canonical": "fT3", "condition": "high"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "tsh_ft4_hyper",
            "name": "TSH niedrig + fT4 hoch",
            "description_template": "risk_tsh_ft",
            "pattern": "any_high",
            "markers": [
                {"canonical": "TSH basal", "condition": "low"},
                {"canonical": "fT4", "condition": "high"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "tsh_ft3_ft4_hypo",
            "name": "TSH hoch + fT3 niedrig",
            "description_template": "risk_tsh_ft",
            "pattern": "any_high",
            "markers": [
                {"canonical": "TSH basal", "condition": "high"},
                {"canonical": "fT3", "condition": "low"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "tsh_ft4_hypo",
            "name": "TSH hoch + fT4 niedrig",
            "description_template": "risk_tsh_ft",
            "pattern": "any_high",
            "markers": [
                {"canonical": "TSH basal", "condition": "high"},
                {"canonical": "fT4", "condition": "low"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "crp_bsg_inflammation",
            "name": "CRP + BSG erhöht",
            "description_template": "risk_crp_bsg",
            "pattern": "any_high",
            "markers": [
                {"canonical": "CRP", "condition": "high"},
                {"canonical": "BSG", "condition": "high"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "creatinine_egfr_renal",
            "name": "Kreatinin hoch + eGFR niedrig",
            "description_template": "risk_crea_egfr",
            "pattern": "any_high",
            "markers": [
                {"canonical": "Kreatinin", "condition": "high"},
                {"canonical": "eGFR (CKD-EPI)", "condition": "low"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "glucose_hba1c_diabetes",
            "name": "Glukose + HbA1c erhöht",
            "description_template": "risk_glucose_hba1c",
            "pattern": "any_high",
            "markers": [
                {"canonical": "Glukose (nüchtern)", "condition": "high"},
                {"canonical": "HbA1c (%)", "condition": "high"},
            ],
            "severity_modifier": 1,
            "category": "cross_biomarker_correlation",
        },
        {
            "id": "iron_transferrin",
            "name": "Eisen + Transferrinsättigung auffällig",
            "description_template": "risk_iron_tsat",
            "pattern": "any_high",
            "markers": [
                {"canonical": "Eisen", "condition": "abnormal"},
                {"canonical": "Transferrinsättigung", "condition": "abnormal"},
            ],
            "severity_modifier": 0,
            "category": "cross_biomarker_correlation",
        },
    ],
}
