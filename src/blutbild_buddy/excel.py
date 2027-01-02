"""All results of one person as an Excel file."""

import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font

from blutbild_buddy import medication
from blutbild_buddy.assess import area_of
from blutbild_buddy.knowledge import names
from blutbild_buddy.records import result_value

HEAD = {
    "en": (("Results", ("Date", "Time", "Marker", "Printed as", "Area", "Result", "Unit", "Range",
                        "Range from", "Status", "Used", "Corrected", "Note",
                        "Only read by the AI", "Clarified with a doctor", "Date is from",
                        "Laboratory", "Report", "Printed range")),
           ("Findings", ("Date", "Finding", "Quote", "Area", "Follow-up", "Due", "Note",
                         "Only read by the AI")),
           ("Blood pressure", ("Date", "Time", "Upper (mmHg)", "Lower (mmHg)", "Pulse (/min)",
                               "Irregular heartbeat", "Note")),
           ("Home glucose", ("Date", "Time", "Context", "Value", "Unit", "Note")),
           ("Weight", ("Date", "Time", "Value", "Unit", "Note")),
           ("Medication", ("Medication", "Active ingredient", "From", "Dose", "Unit", "How often",
                           "Reason")),
           ("Personal ranges", ("Marker", "Range", "Unit", "Note"))),
    "de": (("Ergebnisse", ("Datum", "Uhrzeit", "Marker", "Name im Bericht", "Bereich", "Ergebnis",
                           "Einheit",
                           "Normbereich", "Quelle des Normbereichs", "Status", "Verwendet",
                           "Korrigiert", "Notiz", "Nur von der KI gelesen", "Ärztlich geklärt",
                           "Datum stammt von", "Labor", "Bericht", "Normbereich im Bericht")),
           ("Befunde", ("Datum", "Befund", "Zitat", "Bereich", "Kontrolle", "Fällig", "Notiz",
                        "Nur von der KI gelesen")),
           ("Blutdruck", ("Datum", "Uhrzeit", "Systolisch (mmHg)", "Diastolisch (mmHg)",
                          "Puls (/min)", "Unregelmäßiger Herzschlag", "Notiz")),
           ("Blutzucker zu Hause", ("Datum", "Uhrzeit", "Messsituation", "Wert", "Einheit",
                                     "Notiz")),
           ("Gewicht", ("Datum", "Uhrzeit", "Wert", "Einheit", "Notiz")),
           ("Medikamente", ("Medikament", "Wirkstoff", "Ab", "Dosis", "Einheit", "Wie oft",
                            "Grund")),
           ("Persönliche Normbereiche", ("Marker", "Normbereich", "Einheit", "Notiz"))),
}
WORDS = {
    "en": {"within": "within range", "above": "above range", "below": "below range",
           "expected": "as expected", "unexpected": "not as expected", "unknown": "not assessed",
           "personal": "set for this person", "printed": "report", "local": "this server",
           "default": "knowledge package", "needed": "needed", "planned": "planned", "none": "none",
           True: "yes", False: "no", "morning": "morning", "evening": "evening", "": "",
           "fasting": "fasting", "before_meal": "before a meal", "after_meal": "after a meal",
           "bedtime": "at bedtime", "random": "at a random time",
           "fasting_open": " – fasting?", "stopped": "not taken any more",
           "no_dose": "not known", "sample": "sample", "report": "report"},
    "de": {"within": "im Normbereich", "above": "über dem Normbereich",
           "below": "unter dem Normbereich",
           "expected": "wie erwartet", "unexpected": "nicht wie erwartet",
           "unknown": "nicht bewertet", "personal": "persönlich festgelegt", "printed": "Bericht",
           "local": "dieser Server", "default": "Wissensdatenbank", "needed": "nötig",
           "planned": "geplant", "none": "keine", True: "ja", False: "nein",
           "morning": "morgens", "evening": "abends", "": "",
           "fasting": "nüchtern", "before_meal": "vor einer Mahlzeit",
           "after_meal": "nach einer Mahlzeit", "bedtime": "zur Schlafenszeit",
           "random": "zu beliebiger Zeit", "fasting_open": " – nüchtern?",
           "stopped": "nicht mehr eingenommen", "no_dose": "nicht bekannt",
           "sample": "Probe", "report": "Bericht"},
}


def _text(value) -> object:
    """A text that starts like a formula must not become one."""
    return "'" + value if isinstance(value, str) and value[:1] in {*"=+-@\t"} else value


def _number(value: float, language: str) -> str:
    """The stored float without the six-significant-digit rounding of prose."""
    text = repr(float(value))
    if "e" in text:
        text = format(Decimal(text), "f")
    if text.endswith(".0"):
        text = text[:-2]
    return text.replace(".", ",") if language == "de" else text


def _result_value(one, knowledge, language: str):
    # An unsigned number stays a numeric cell. A signed number is text, so it
    # must not go through the formatter used in language-model facts.
    if one.kind == "number" and one.sign:
        return f"{one.sign} {_number(one.value, language)}"
    return result_value(one, knowledge, language)


def range_text(used, knowledge, language: str) -> str:
    if used is None:
        return ""
    if used.words:
        return " / ".join(getattr(knowledge.words[one].name, language) if one in knowledge.words
                          else one for one in used.words)
    if used.titer:
        return f"≤ 1:{used.titer}"
    low, high = (None if one is None else _number(one, language)
                 for one in (used.low, used.high))
    if low is None:
        return f"≤ {high}"
    return f"≥ {low}" if high is None else f"{low} – {high}"


def workbook(knowledge, results, findings, assessment, language: str, readings=(),
             glucose_readings=(), weight_readings=(), medications=(), ranges=(),
             reports=None) -> bytes:
    """`reports`: {id: (laboratory, file name)}"""
    words, reports = WORDS[language], reports or {}
    book = Workbook(write_only=True)

    def sheet(index: int, widths: tuple[int, ...]):
        title, columns = HEAD[language][index]
        page = book.create_sheet(title)
        page.freeze_panes = "A2"
        for number, width in enumerate(widths):
            page.column_dimensions["ABCDEFGHIJKLMNOPQRS"[number]].width = width
        cells = []
        for column in columns:
            cell = WriteOnlyCell(page, column)
            cell.font = Font(bold=True)
            cells.append(cell)
        page.append(cells)
        return page

    def area(area_id: str) -> str:
        found = knowledge.areas.get(area_id)
        return getattr(found.name, language) if found else ""

    page = sheet(0, (12, 8, 30, 26, 24, 14, 16, 18, 20, 20, 11, 11, 30, 24, 40, 16, 26, 30, 20))
    for one in results:
        judged, marker = assessment.seen[one.id], knowledge.markers.get(one.marker_id)
        page.append([_text(cell) if not isinstance(cell, (int, float)) else cell for cell in (
            one.date, one.time or "", (getattr(marker.name, language)
             + (words["fasting_open"] if names.fasting_open(one) else "")) if marker else one.name,
            one.printed.get("name", ""), area(area_of(knowledge, one)),
            _result_value(one, knowledge, language), one.unit or "",
            range_text(judged.used, knowledge, language),
            words[judged.used.source] if judged.used else "", words[judged.status],
            words[one.used], words[one.corrected], one.note, words[bool(one.ai)],
            f"{one.clarified['date']}: {one.clarified['note']}" if one.clarified else "",
            words[one.date_source], *reports.get(one.report_id, ("", "")),
            one.printed.get("range", ""))])
    page = sheet(1, (12, 40, 60, 24, 12, 12, 30, 24))
    for one in findings:
        page.append([_text(cell) for cell in (
            one.date, one.title, one.quote, area(one.area), words[one.follow_up], one.due,
            one.note, words[bool(one.ai)])])
    if readings:
        page = sheet(2, (12, 12, 14, 14, 12, 26, 40))
        for one in readings:
            page.append([one.day, one.time or words[one.part], one.systolic, one.diastolic,
                         one.pulse, words[one.irregular], _text(one.note)])
    if glucose_readings:
        page = sheet(3, (12, 12, 24, 14, 14, 40))
        for one in glucose_readings:
            page.append([one.day, one.time or "", words[one.context], one.value, one.unit,
                         _text(one.note)])
    if weight_readings:
        page = sheet(4, (12, 12, 14, 14, 40))
        for one in weight_readings:
            page.append([one.day, one.time or "", one.value, one.unit, _text(one.note)])
    if medications:
        page = sheet(5, (30, 26, 16, 20, 14, 24, 40))
        for one in medications:
            for step in one.steps:
                page.append([
                    _text(one.name), _text(one.substance),
                    step.day if step.precision == "day" else medication.when(step, language),
                    words["stopped"] if step.stopped else
                    words["no_dose"] if step.amount is None else step.amount,
                    medication.unit_name(step.unit, step.amount, language) if step.unit else "",
                    medication.frequency_name(step.frequency, language) if step.frequency else "",
                    _text(step.reason)])
    if ranges:
        page = sheet(6, (30, 20, 16, 40))
        for one in ranges:
            marker = knowledge.markers.get(one.marker_id)
            page.append([_text(getattr(marker.name, language) if marker else one.marker_id),
                         _text(one.printed), one.unit or "", _text(one.note)])
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()
