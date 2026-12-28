"""Names, words, dates and units as laboratories in many countries print them."""

from datetime import date

import pytest
from conftest import ok, refused
from fake_model import copied
from test_reports import base, get, owner, questions, upload  # noqa: F401

from blutbild_buddy import extract, meaning, reading, samples
from blutbild_buddy.knowledge import names
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.store import shipped

KNOWLEDGE = Knowledge(shipped())


@pytest.mark.parametrize(("marker", "printed"), [
    ("hba1c", "HbA1c|HbA1c (NGSP)|HbA1c nach NGSP|HbA1c n. IFCC|HbA1c (DCCT/NGSP)|HbA1c i. Vollblut"
              "|HbA1c im EDTA-Blut|HbA1c in %|HbA1c mmol/mol|HbA1c, HPLC|HbA1c-Wert|HbA1c rel."
              "|Glykiertes Hämoglobin|Hämoglobin A1c (HbA1c)"),
    ("igg", "IgG|IgG i.S.|Immunglobulin G|Immunglobulin G (IgG)|IgG gesamt"),
    ("igg_subclass_1", "IgG1|IgG Subklasse 1|IgG-Subklasse 1"),
    ("borrelia_igg", "Borrelien IgG|Borrelien-Antikörper (IgG)|Borrelia burgdorferi-Ak (IgG)"
                     "|IgG-Antikörper Borrelien"),
    ("borrelia_igm", "Borrelien-IgM-AK"), ("ebv_ebna_igg", "EBNA-1 (IgG)|EBV-EBNA IgG"),
    ("ttg_iga", "Transglutaminase (IgA)"), ("cardiolipin_igg", "Cardiolipin-Ak (IgG)"),
    ("alt", "GPT (ALT)|GPT/ALT|ALT/GPT 37 °C|GPT (ALAT)"), ("ggt", "y-GT|Gamma-GT (GGT)"),
    ("creatinine", "Kreatinin (Jaffé)|S-Kreatinin|Kreatinin i.S.|Kreatinin, enzym."),
    ("bilirubin_total", "Bilirubin ges.|Bilirubin, gesamt|Ges.-Bilirubin|Gesamtbilirubin"),
    ("leukocytes", "Leukocyten|LEUKOZYTEN"), ("potassium", "Kalium i.S.|K (Kalium)"),
    ("neutrophils", "Neutrophile abs.|Neutrophile %|Neutrophile Granulozyten absolut"),
    ("vitamin_d", "25-OH-Vitamin D3|Vitamin D (25-OH)|25-Hydroxy-Vitamin D"),
    ("testosterone_free", "Testosteron (frei)|freies Testosteron"),
])
def test_names_as_laboratories_print_them(marker, printed):
    for one in printed.split("|"):
        assert extract.find_marker(KNOWLEDGE, one, "blood") == (marker, None), one


@pytest.mark.parametrize("name", [
    "LDL/HDL", "HDL/LDL", "Cholesterin/HDL-Quotient", "HHV-6 (IgG)", "HHV-6 IgG",
    "Birkenpollen (IgE)", "Bilirubin (indirekt)", "Testosteron, bioverfügbar", "HbA2",
    "IgG-Index", "Protein S", "Borrelien IgG Immunoblot", "TSH-Rezeptor", "Glukose nach 1 h",
])
def test_similar_names_of_other_tests_are_not_taken(name):
    assert extract.find_marker(KNOWLEDGE, name, "blood") == (None, "marker_unknown")


@pytest.mark.parametrize(("name", "heading", "whole"), [
    ("IgG", "Borrelien-Antikörper", "Borrelien-Antikörper IgG"),
    ("IgM-Antikörper", "CMV:", "CMV IgM-Antikörper"), ("IgG", "Immunglobuline", "IgG"),
    ("IgG", "Klinische Chemie", "IgG"), ("Kalium", "Elektrolyte", "Kalium"), ("IgG", "", "IgG"),
])
def test_heading_says_what_was_measured(name, heading, whole):
    assert names.with_heading(name, heading) == whole
    assert names.with_heading(whole, heading) == whole


# The codes of a hospital laboratory, with the headings of the report.
CODES = {
    "Blutgase": "PH=blood_ph PCO2=pco2 PO2=po2 BE=base_excess O2S=oxygen_saturation "
                "HCO3=bicarbonate iCA++=ionized_calcium QPO2/FO2=horovitz",
    "POCT": "COHb=carboxyhemoglobin MetHb=methemoglobin",
    "Hämatologie": "LEUK=leukocytes ERY=erythrocytes HB=hemoglobin HCT=hematocrit MCV=mcv MCH=mch "
                   "MCHC=mchc THRO=platelets",
    "Gerinnung": "QUICK=prothrombin_time INR=inr PTT=aptt",
    "Klinische Chemie": "HST=urea KREAT=creatinine GFR=egfr_ckd_epi GFR_CKD=egfr_ckd_epi NA=sodium "
                        "K=potassium CA=calcium PROT=total_protein ALB=albumin CK=ck CK-MB=ck_mb "
                        "TropT=troponin_t GOT=ast GPT=alt AP=alkaline_phosphatase GGT=ggt LDH=ldh"}
LIKELY = {
    "NL-NA": "sodium", "NL-K": "potassium", "HB-BGA": "hemoglobin", "NL-LACT": "lactate",
    "NL-GLU": "glucose", "NL-CL": "chloride", "HBA1_N": "hba1c", "HBA": "hba1c",
    "S-GLU": "glucose", "HS": "uric_acid"}


def test_codes_instead_of_names():
    for heading, codes in CODES.items():
        for one in codes.split():
            code, marker = one.rsplit("=", 1)
            assert names.with_heading(code, heading) == code
            assert extract.find_marker(KNOWLEDGE, code, "blood") == (marker, None), code
    for code, marker in LIKELY.items():
        assert extract.find_marker(KNOWLEDGE, code, "blood") == (marker, "marker_likely"), code


@pytest.mark.parametrize("name", [
    "B-Lymphozyten", "B-LYMPH", "T-Lymphozyten", "P-LCR", "S-100", "BUN", "NL-TROP", "BLUTTYP"])
def test_codes_of_other_tests_are_not_guessed(name):
    assert extract.find_marker(KNOWLEDGE, name, "blood") == (None, "marker_unknown")


def test_similar_markers_for_a_code():
    assert set(extract.similar(KNOWLEDGE, "NL-TROP")) == {"troponin_t", "troponin_i"}


def row(name, value="1", unit="", material="blood", **more):
    return extract.Row(name=name, material=material, unit=unit,
                       values=[{"column": 1, "text": value}], **more)


def entry(one):
    page = extract.Page(columns=[{"index": 1, "role": "result"}], rows=[one], findings=[])
    _head, found = extract.entries(KNOWLEDGE, [(1, page, None, "")], extract.Known())
    return found[0]["content"]["marker_id"]


def test_antibodies_are_not_the_total_amount():
    assert entry(row("IgG", "11,2", "g/l")) == "igg"
    assert entry(row("IgG", "35", "U/ml", heading="Borrelien-Antikörper")) == "borrelia_igg"
    # The heading was overlooked: rather ask than guess.
    assert entry(row("IgG", "35", "U/ml")) is None
    assert entry(row("IgG", "positiv")) is None


def test_ph_of_blood_and_urine():
    assert entry(row("PH", "7,41")) == "blood_ph"
    assert entry(row("PH", "5,5")) == "urine_ph"  # with a question
    assert entry(row("PH", "7,0", material="urine")) == "urine_ph"


def test_a_guess_has_to_fit_the_unit():
    assert entry(row("HS", "5,4", "mg/dl")) == "uric_acid"
    assert entry(row("HS", "5,4", "U/l")) is None


@pytest.mark.parametrize(("text", "expected"), [
    ("3,5 à 5,1", (3.5, 5.1)), ("de 3,5 a 5,1 mmol/l", (3.5, 5.1)), ("od 3 do 5", (3, 5)),
    ("from 3 to 5", (3, 5)), ("von 3 bis 5", (3, 5)), ("entre 3 y 5", (3, 5)),
    ("от 3 до 5", (3, 5)), ("inférieur à 5", (None, 5)), ("jusqu'à 5", (None, 5)),
    ("hasta 5", (None, 5)), ("do 5", (None, 5)), ("bis zu 5", (None, 5)), ("ab 3", (3, None)),
    ("supérieur à 60", (60, None)), ("mayor de 60", (60, None)),
    ("4.0 - 10.0 10³/µl", (4, 10)), ("0-5", (0, 5)), ("5 a", None), ("-", None),
])
def test_ranges(text, expected):
    found = reading.expected(text, KNOWLEDGE)
    assert (found and (found.low, found.high)) == expected


@pytest.mark.parametrize(("text", "word"), [
    ("négatif", "negative"), ("NEGATIVO", "negative"), ("ujemny", "negative"),
    ("не обнаружено", "negative"), ("dodatni", "positive"), ("pozitif", "positive"),
    ("Traces", "trace"), ("siehe Kommentar", None),
])
def test_results_in_words(text, word):
    assert reading.value(text, KNOWLEDGE).word == word


@pytest.mark.parametrize(("text", "expected"), [
    ("14 mars 2026", (2026, 3, 14)), ("2 août 2025", (2025, 8, 2)), ("1er juin 2025", (2025, 6, 1)),
    ("5 juillet 2024", (2024, 7, 5)), ("14 de marzo de 2026", (2026, 3, 14)),
    ("March 14, 2026", (2026, 3, 14)), ("12-Mar-2025", (2025, 3, 12)),
    ("3 lutego 2025", (2025, 2, 3)), ("5 Ağu 2025", (2025, 8, 5)), ("14 марта 2026", (2026, 3, 14)),
    ("14 мая 2026", (2026, 5, 14)), ("2026/03/14", (2026, 3, 14)), ("2026.03.14.", (2026, 3, 14)),
    ("14. März 2024", (2024, 3, 14)), ("03/04/2026", (2026, 4, 3)),
    ("14 listopada 2025", None),  # November in Polish, October in Croatian
    ("Ergebnis 12 vom 2026", None),
])
def test_dates(text, expected):
    assert reading.day(text) == (date(*expected) if expected else None)


@pytest.mark.parametrize(("text", "unit"), [
    ("UI/L", "IU/l"), ("mUI/mL", "mIU/ml"), ("ммоль/л", "mmol/l"), ("г/дл", "g/dl"),
    ("10E9/L", "10³/µl"), ("10^9/л", "10³/µl"), ("Ед/л", "U/l"),
])
def test_units(text, unit):
    assert KNOWLEDGE.find_unit(text).id == unit


def page_of(**head):
    return [(1, extract.Page(columns=[], rows=[], findings=[], **head), None, "")]


@pytest.mark.parametrize(("head", "expected"), [
    ({"sample_date": "03/04/2026", "language": "en"}, None),
    ({"sample_date": "03/04/2026", "language": "fr"}, False),
    ({"sample_date": "03/04/2026", "report_date": "03/14/2026", "language": "en"}, True),
    ({"sample_date": "03/04/2026", "report_date": "14/04/2026", "language": "en"}, False),
    ({"sample_date": "03/04/2026", "birth_date": "03/02/1980", "language": "en"}, True),
    ({"sample_date": "03/04/2026", "birth_date": "02/03/1980", "language": "en"}, False),
    ({"sample_date": "03.04.2026", "language": "en"}, False),
])
def test_day_or_month_first(head, expected):
    known = extract.Known(birth_date=date(1980, 3, 2))
    assert extract.month_first(page_of(**head), known) is expected


FRENCH = samples.Sample(
    "french", "Alex Sample", "15/03/1980", "02/05/2024", "03/05/2024", "Laboratoire Exemple", [
        ("Hémoglobine glyquée", ["5,4"], "4,0 à 5,6", "%"),
        ("Kaliémie", ["4,3"], "3,5 à 5,1", "mmol/L"),
        ("Plaquettes", ["241"], "150 à 370", "G/L"),
        ("Recherche de nitrites", ["néant"], "néant", ""),
        ("Test inconnu", ["7"], "", "")])
MEANT = {"Hémoglobine glyquée": "hba1c", "Kaliémie": "potassium", "Plaquettes": "platelets",
         "Recherche de nitrites": "urine_nitrite", "néant": "negative",
         "Test inconnu": "not_in_the_list"}


@pytest.fixture
def french(owner, base, home, model):  # noqa: F811
    model.otherwise = copied(FRENCH, language="fr")
    model.otherwise["rows"][3]["material"] = "urine"
    model.meanings = MEANT
    report = upload(owner, base, FRENCH)
    home.work()
    return report


def test_a_report_in_another_language(owner, base, home, model, french):  # noqa: F811
    found = get(owner, base, french)
    assert found["date"] == "2024-05-02"
    assert questions(found) == {
        "Hémoglobine glyquée": ["marker_meant"], "Kaliémie": ["marker_meant"],
        "Plaquettes": ["marker_meant"], "Recherche de nitrites": ["marker_meant", "word_meant"],
        "Test inconnu": ["marker_unknown"]}
    refused(owner.post(f"{base}/reports/{french}/import"), 409, "questions_open")
    everything = [one["id"] for one in found["items"]]
    assert ok(owner.post(f"{base}/reports/{french}/meanings", json={"entries": everything})) == {
        "count": 4}
    found = get(owner, base, french)
    assert found["open"] == 1  # the unknown one is still a question
    assert not any(one["edited"] for one in found["items"])
    last = found["items"][-1]
    ok(owner.put(f"{base}/reports/{french}/entries/{last['id']}", json={"decision": "skip"}))
    ok(owner.post(f"{base}/reports/{french}/import"))
    results = {one["marker_id"]: one for one in ok(owner.get(f"{base}/results"))["results"]}
    assert set(results) == {"hba1c", "potassium", "platelets", "urine_nitrite"}
    assert {one["status"] for one in results.values()} == {"within", "expected"}
    assert (results["platelets"]["unit"], results["platelets"]["range"]["low"]) == ("10³/µl", 150)

    # Confirmed once, never asked again.
    asked = len(model.asked)
    model.otherwise = copied(FRENCH, language="fr", sample_date="02/11/2024")
    model.otherwise["rows"] = model.otherwise["rows"][:3]
    second = upload(owner, base, FRENCH, samples.SHORT)
    home.work()
    assert not questions(get(owner, base, second)) or all(
        "marker_meant" not in codes for codes in questions(get(owner, base, second)).values())
    assert len(model.asked) == asked


def test_a_report_with_codes(owner, base, home, model):  # noqa: F811
    page = samples.Sample(
        "codes", "Alex Sample", "15.03.1980", "02.05.2024", "03.05.2024", "Klinik Beispiel", [
            ("BLUTTYP", ["art"], "", ""), ("NL-K", ["4,3"], "3,5 - 5,1", "mmol/l"),
            ("HST", ["31"], "17 - 43", "mg/dl"), ("HS", ["5,4"], "2,4 - 5,7", "mg/dl"),
            ("HBA", ["36"], "20 - 42", "mmol/mol"), ("NL-TROP", ["6"], "< 14", "ng/l")])
    model.otherwise = copied(page)
    model.meanings = {"NL-TROP": "troponin_t", "HBA": "hemoglobin", "HS": "uric_acid"}
    report = upload(owner, base, page)
    home.work()
    found = get(owner, base, report)
    # What the model says about HBA does not fit the unit, so the app's own guess stays.
    assert questions(found) == {
        "NL-K": ["marker_likely"], "HS": ["marker_meant"], "HBA": ["marker_likely"],
        "NL-TROP": ["marker_meant"]}
    assert "HST = Urea" in model.asked[0]  # the other names help to understand a code
    ok(owner.post(f"{base}/reports/{report}/meanings", json={
        "entries": [one["id"] for one in found["items"]]}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    saved = {one["marker_id"] for one in ok(owner.get(f"{base}/results"))["results"]}
    # The kind of sample is no result.
    assert saved == {"potassium", "urea", "uric_acid", "hba1c", "troponin_t"}


def test_only_names_and_units_are_sent(model, french):
    assert len(model.asked) == 1
    text = model.asked[0]
    assert "Kaliémie" in text and "mmol/L" in text
    assert "4,3" not in text and "Alex" not in text


def test_undo_keeps_what_the_word_means(owner, base, french):  # noqa: F811
    path = f"{base}/reports/{french}/entries"
    one = get(owner, base, french)["items"][3]
    assert (one["printed"]["value"], one["content"]["value"]) == ("néant", "negative")
    changed = one["content"] | {"value": "positive"}
    del changed["date"]
    edited = ok(owner.put(f"{path}/{one['id']}", json={"decision": "use", "value": changed}))
    assert edited["edited"]
    back = ok(owner.put(f"{path}/{one['id']}", json={"decision": None}))
    assert (back["content"]["value"], back["edited"]) == ("negative", False)


def test_no_answer_only_means_a_question(owner, base, home, model, monkeypatch):  # noqa: F811
    model.otherwise = copied(FRENCH)
    monkeypatch.setattr(model, "meant", lambda _question: {"tests": "nonsense"})
    report = upload(owner, base, FRENCH)
    home.work()
    found = get(owner, base, report)
    assert found["state"] == "review"
    assert questions(found)["Kaliémie"] == ["marker_unknown"]


@pytest.mark.parametrize(("one", "marker", "fits"), [
    (row("Kaliémie", "4,3", "mmol/l"), "potassium", True),
    (row("Kaliémie", "4,3", "mmHg"), "potassium", False),
    (row("Kaliémie", "4,3", "mmol/l", "urine"), "potassium", False),
    (row("Kaliémie", "négatif"), "potassium", False),
    (row("Sérologie de Lyme IgM", "12", "U/ml"), "borrelia_igg", False),
    (row("Sérologie de Lyme IgG", "12", "U/ml"), "borrelia_igg", True),
    (row("Sérologie IgG", "12", "U/ml"), "igg", False),
    (row("Anything"), "invented_marker", False), (row("Anything"), "", False),
])
def test_impossible_answers_are_refused(one, marker, fits):
    assert meaning.fits(KNOWLEDGE, marker, one) == fits


def test_unclear_american_date_is_a_question(owner, base, home, model):  # noqa: F811
    model.otherwise = copied(samples.SHORT, sample_date="03/04/2024", report_date="",
                             birth_date="", language="en")
    report = upload(owner, base, samples.SHORT)
    home.work()
    found = get(owner, base, report)
    assert [one["code"] for one in found["head"]["questions"]] == ["date_order"]
    assert found["open"] == 1
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-03-04", "confirmed": True}))
    assert get(owner, base, report)["open"] == 0


def test_reading_again_uses_what_the_app_learned(owner, base, home, model):  # noqa: F811
    model.otherwise = copied(FRENCH)
    report = upload(owner, base, FRENCH)
    home.work()
    assert questions(get(owner, base, report))["Kaliémie"] == ["marker_unknown"]
    model.meanings = MEANT
    ok(owner.post(f"{base}/reports/{report}/read"))
    home.work()
    found = get(owner, base, report)
    assert questions(found)["Kaliémie"] == ["marker_meant"]
    assert len(found["items"]) == len(FRENCH.rows)  # and nothing twice


def test_old_mistakes_are_found_by_the_data_check(owner, base):  # noqa: F811
    ok(owner.post(f"{base}/results", json={
        "marker_id": "igg", "name": "Borrelien-Antikörper (IgG)", "date": "2026-01-02",
        "value": "35", "unit": "U/ml"}))
    found = [one for one in ok(owner.get(f"{base}/check")) if one["kind"] == "marker_known"]
    assert [one["marker"] for one in found] == ["borrelia_igg"]


def test_antibodies_against_hepatitis_a_and_the_core_of_hepatitis_b():
    for name, marker in (("Anti-HAV ges.", "hepatitis_a_antibodies"),
                         ("HAV-Antikörper", "hepatitis_a_antibodies"),
                         ("Anti-HBc gesamt", "hbc_antibodies"), ("HBc-Ak", "hbc_antibodies"),
                         ("Anti-HBs", "hbs_antibodies")):
        assert extract.find_marker(KNOWLEDGE, name, "blood") == (marker, None), name
    # IgM means a fresh infection. It must not disappear in the total amount.
    assert extract.find_marker(KNOWLEDGE, "Anti-HBc IgM", "blood") == (None, "marker_unknown")
    assert extract.find_marker(KNOWLEDGE, "Anti-HBc (IgM)", "blood")[1] == "marker_unclear"
    assert extract.find_marker(KNOWLEDGE, "CMV-Antikörper (IgM)", "blood") == ("cmv_igm", None)
