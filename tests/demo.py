"""The app with invented people and a pretend language model, to look around.

    .venv/bin/python tests/demo.py --port 8501

Nothing here is real, and nothing leaves the computer. Everything is kept in a
new temporary folder and is gone afterwards. Sign in as "Admin" with the password below.
"""

import argparse
import base64
import io
import json
import re
import socket
import tempfile
import time
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from fake_model import FakeModel, copied
from fastapi.testclient import TestClient
from PIL import Image

from blutbild_buddy import db, samples
from blutbild_buddy.app import create_app
from blutbild_buddy.config import Folder

PASSWORD = "invented password one"  # noqa: S105
TODAY = date.today()


def day(ago: int) -> str:
    return (TODAY - timedelta(days=ago)).strftime("%d.%m.%Y")


def report(name: str, ago: int, rows: list[tuple], remarks=()) -> samples.Sample:
    return samples.Sample(name, "Alex Sample", "14.05.1974", day(ago), day(ago - 1),
                          "Labor Musterstadt", [
                              (one[0], [one[1]], *one[2:]) if one[1:] else one for one in rows],
                          remarks=list(remarks))


def blood(ldl, hdl, trig, hba1c, ferritin, crea, gpt, hb="14,9", tsh="1,82") -> list[tuple]:
    return [
        ("Hämoglobin", hb, "13,5 - 17,5", "g/dl"),
        ("Leukozyten", "6,1", "3,9 - 10,2", "10³/µl"),
        ("Thrombozyten", "241", "150 - 370", "10³/µl"),
        ("Ferritin", ferritin, "30 - 400", "µg/l"),
        ("LDL-Cholesterin", ldl, "< 116", "mg/dl"),
        ("HDL-Cholesterin", hdl, "> 40", "mg/dl"),
        ("Triglyceride", trig, "< 150", "mg/dl"),
        ("HbA1c", hba1c, "4,0 - 5,6", "%"),
        ("Kreatinin", crea, "0,70 - 1,20", "mg/dl"),
        ("Kalium", "4,4", "3,5 - 5,1", "mmol/l"),
        ("Natrium", "140", "136 - 145", "mmol/l"),
        ("GPT (ALT)", gpt, "< 50", "U/l"),
        ("Gamma-GT", "31", "< 60", "U/l"),
        ("TSH", tsh, "0,27 - 4,20", "mU/l"),
    ]


def dose(ago: int, amount: float, reason: str = "", unit: str = "mg", frequency: str = "daily",
         precision: str = "day") -> dict:
    return {"day": str(TODAY - timedelta(days=ago)), "amount": amount, "unit": unit,
            "frequency": frequency, "reason": reason, "precision": precision}


MEDICATION = [
    ("Ramipril", "", [dose(420, 2.5, "Blutdruck zu hoch"),
                      dose(150, 5, "Blutdruck war noch zu hoch")]),
    ("Vitamin D3", "Colecalciferol", [dose(1000, 1000, "Mangel", "IU", precision="month")]),
    ("Ibuprofen", "", [dose(900, 400, "Rückenschmerzen", frequency="needed", precision="year"),
                       dose(240, 0, "Schmerzen sind weg")]),
]

REPORTS = [
    report("Blutbild Jahr 1", 1480, [*blood("121", "52", "118", "5,3", "168", "0,92", "24"),
                                     ("CRP", "1,2", "< 5,0", "mg/l")]),
    report("Blutbild Jahr 2", 1105, [*blood("129", "50", "131", "5,4", "142", "0,95", "27"),
                                     ("CRP", "0,9", "< 5,0", "mg/l"),
                                     ("Vitamin D (25-OH)", "24", "30 - 100", "µg/l")]),
    report("Blutbild Jahr 3", 730, [*blood("138", "47", "144", "5,6", "96", "0,97", "29"),
                                    ("CRP", "1,4", "< 5,0", "mg/l")]),
    report("Urin und Stuhl", 214, [
        ("INR", "1,0", "0,9 - 1,2", ""), ("Urinstatus",),
        ("Eiweiß", "negativ", "negativ", ""), ("Nitrit", "negativ", "negativ", ""),
    ], ["Ultraschall Oberbauch: Kleine Zyste in der linken Niere, vermutlich harmlos.",
        "Wir empfehlen eine Kontrolle in einem Jahr."]),
    report("Blutbild Jahr 4", 23, [
        *blood("151", "44", "162", "5,8", "61", "0,99", "33"),
        ("Vitamin D (25-OH)", "9", "30 - 100", "µg/l"),
        ("Vitamin B12", "412", "197 - 771", "ng/l")]),
]
OPEN = samples.Sample(
    "Neuer Befund", "Alex Sample", "14.05.1974", day(3), day(2), "Praxislabor am Beispielplatz", [
        ("Kalium", ["44"], "3,5 - 5,1", "mmol/l"),
        ("Kreatinin", ["1,01"], "0,70 - 1,20", "mg/dl"),
        ("Calcium", ["2,41"], "2,20 - 2,65", "mmol/l"),
        ("Magnesium", ["0,86"], "0,66 - 1,07", "mmol/l"),
        ("CK", ["187"], "< 190", "U/l"),
        ("Harnsäure", ["6,2"], "3,4 - 7,0", "mg/dl"),
    ], remarks=["Beurteilung: Leicht erhöhte Muskelwerte nach Sport möglich."])
# A report in another language, to see how unknown names are matched.
FRENCH = samples.Sample(
    "Bilan sanguin", "Robin Sample", "02/08/2015", day(12).replace(".", "/"),
    day(11).replace(".", "/"), "Laboratoire Exemple", [
        ("Hémoglobine", ["12,9"], "11,5 à 15,5", "g/dL"),
        ("Plaquettes", ["268"], "150 à 400", "G/L"),
        ("Fer sérique", ["38"], "50 à 120", "µg/dL"),
        ("Ferritine", ["9"], "15 à 80", "µg/L"),
        ("Kaliémie", ["4,2"], "3,5 à 5,1", "mmol/L"),
        ("Glycémie à jeun", ["88"], "70 à 100", "mg/dL"),
        ("Vitamine D (25-OH)", ["17"], "30 à 100", "µg/L"),
        ("Sérologie de Lyme IgG", ["négatif"], "négatif", ""),
    ])
MEANINGS = {
    "Hémoglobine": "hemoglobin", "Plaquettes": "platelets", "Fer sérique": "iron",
    "Ferritine": "ferritin", "Kaliémie": "potassium", "Glycémie à jeun": "glucose_fasting",
    "Vitamine D (25-OH)": "vitamin_d", "Sérologie de Lyme IgG": "borrelia_igg"}

# A sheet from a hospital: two samples of one day without readable times, and venous blood
# beside the ranges of arterial blood.
SHEET = samples.Sample("sheet", "Alex Sample", "14.05.1974", "", "", "Klinik Musterstadt", [
    ("Blutgase",),
    ("PH", ["7.38", "7.40"], "7,35 - 7,45", ""),
    ("PCO2", ["38.0", "41.5"], "35,0 - 45,0", "mmHg"),
    ("PO2", ["41,0", "43,0"], "75,0 - 100,0", "mmHg"),
    ("O2S", ["72", "75"], "94 - 98", "%"),
    ("Laktat", ["2,6", "1,4"], "0,5 - 2,2", "mmol/l"),
    ("BLUTTYP", ["venös", "venös"], "", "")], ["09.06.2026", "09.06.2026"])

# The new results, and those from before without their day.
BESIDE = samples.Sample("beside", "Alex Sample", "14.05.1974", "11.05.2026", "", "Praxislabor", [
    ("Kalium", ["4,3", "4,0"], "3,5 - 5,1", "mmol/l"),
    ("Natrium", ["141", "139"], "136 - 145", "mmol/l"),
    ("Harnsäure", ["6,1", "6,4"], "3,4 - 7,0", "mg/dl")], ["Ergebnis", "Vorwert"])

# A letter with several sentences, and a name that nobody knows, for two samples.
LETTER = samples.Sample("letter", "Alex Sample", "14.05.1974", "", "", "Praxis Beispiel", [
    ("Mustermarker", ["7", "8"], "1 - 9", "U/l"),
    ("Kalium", ["4,1", "4,3"], "3,5 - 5,1", "mmol/l")], ["04.03.2024", "11.03.2024"], remarks=[
        "Sonographie der Schilddrüse: Unauffälliger Befund.", "Leichte Fettleber.",
        "Wir empfehlen eine Kontrolle in sechs Monaten."])

# The report does not say whether the person was fasting, and prints the range for fasting.
SUGAR = samples.Sample("sugar", "Alex Sample", "14.05.1974", "12.05.2026", "", "Praxislabor", [
    ("Glukose", ["118"], "70 - 99", "mg/dl"), ("Kalium", ["4,2"], "3,5 - 5,1", "mmol/l")])

# What the pretend model says about names that the app does not know.
NAMES = {
    "Osteocalcin": {"en": "Osteocalcin", "de": "Osteocalcin", "area": "vitamins",
                    "low": 14, "high": 42},
    "Bone-Gla-Protein": {"en": "Osteocalcin", "de": "Osteocalcin", "area": "vitamins",
                         "low": 14, "high": 42, "same_as": "Osteocalcin"}}

# Parts of a question, and what the pretend model suggests then.
CHANGES = (
    ("Messfehler", 'CHANGE NOT_USED {value} "{said}"'),
    ("measurement error", 'CHANGE NOT_USED {value} "{said}"'),
    ("Tippfehler", 'CHANGE CORRECT {value} = {number} "{said}"'),
    ("typing error", 'CHANGE CORRECT {value} = {number} "{said}"'),
    ("sind in Ordnung", 'CHANGE CLARIFIED {open} "{said}"'),
    ("are fine", 'CHANGE CLARIFIED {open} "{said}"'),
    ("Praxis besprochen", 'CHANGE DISCUSSED [P1] "{said}"'),
    ("talked to my doctor", 'CHANGE DISCUSSED [P1] "{said}"'))

WORDS = {
    "en": {
        "change": "Good that you asked your doctor. You can check and accept my suggestion "
                  "below. Until then everything stays as it is.",
        "upper": "Upper blood pressure",
        "overall": "Two things stand out: vitamin D is clearly below its range, and LDL "
                   "cholesterol has been rising from report to report. HbA1c is slightly above "
                   "its range and fits this picture.\nKidneys, liver, thyroid and blood count "
                   "look unremarkable. The cyst found in the ultrasound still needs its check-up.",
        "area": "The newest results of this area are described here in simple words. What "
                "stands out is named first, then what is fine.",
        "risk": {"meaning": "The value has been outside its range and did not get better by "
                            "itself. Taken alone it is no illness, but it is worth asking about.",
                 "consequences": "If nobody looks at it for years, the risk of secondary "
                                 "problems can grow.",
                 "symptoms": "There is nothing typical to look out for.",
                 "next_step": "Bring this report to your next appointment and ask what the "
                              "right target is for you."},
        "within": "The newest result is within its range. The results before were similar, so "
                  "there is nothing unusual to see here.",
        "off": "The newest result is outside its range. Look at the direction as well: several "
               "reports in a row say more than a single one. Food, exercise and medication can "
               "play a part, which is why the doctor looks at the whole picture.",
        "explanation": "This marker is measured in the laboratory to see how well a part of the "
                       "body works. Unusual results can have many reasons, from the last meal to "
                       "an illness. That is why it is judged together with other markers.",
        "answer": "Your LDL cholesterol has risen from report to report {ldl}. Vitamin D is "
                  "clearly below its range {vitamin}. Both are good topics for your next "
                  "appointment: ask which LDL target suits you, and whether vitamin D should be "
                  "treated and checked again.",
        "together": "Yes, some of them fit together. Blood pressure {pressure}, triglycerides "
                    "{fat} and HbA1c {sugar} have been rising for years, while HDL cholesterol "
                    "is falling {hdl}. Your BMI of {bmi} counts as overweight.\nOne idea is a "
                    "metabolic syndrome, in which the body reacts less to insulin. The direction "
                    "of all these values fits. HbA1c is only slightly raised, in the range before "
                    "diabetes {{5.7 to 6.4 %}}, and the waist "
                    "measurement is missing. Fasting glucose and insulin would clarify it.\n"
                    "A second idea is the thyroid, but TSH is within its range {tsh}, which "
                    "speaks against it. The cyst in the kidney {cyst} usually has nothing to do "
                    "with this, but it still needs its check-up.\nBoth are only ideas. Ask your "
                    "doctor about them at your next appointment.",
        "holistic": {
            "summary": "The most important thing is a slow change over years: blood pressure "
                       "{pressure}, blood lipids {ldl} and blood sugar {sugar} all move in the "
                       "same direction. Your BMI of {bmi} and your father's diabetes fit this. "
                       "Kidneys, liver, thyroid and blood count look good.",
            "connections": [
                {"title": "Beginning metabolic syndrome", "certainty": "likely",
                 "explanation": "If the body reacts less to insulin, blood sugar, triglycerides "
                                "and blood pressure rise together, and HDL cholesterol falls.",
                 "fits": "Triglycerides {fat} and HbA1c {sugar} rise, HDL falls {hdl}, and blood "
                         "pressure is above its range {pressure}.",
                 "against": "HbA1c is only just in the range before diabetes {{5.7 to 6.4 %}}. "
                            "The waist measurement is not known.",
                 "clarify": "Fasting glucose and insulin, and measuring the waist."},
                {"title": "Pronounced vitamin D deficiency", "certainty": "possible",
                 "explanation": "Vitamin D has fallen clearly. This is common in winter, and more "
                                "body weight can lower the level as well.",
                 "fits": "Vitamin D is far below its range {vitamin}, and the sample is from "
                         "December.",
                 "against": "It does not explain blood pressure and blood lipids.",
                 "clarify": "Ask about calcium and parathyroid hormone, and a new test in spring."},
                {"title": "Raised blood pressure because of the kidneys", "certainty": "rule_out",
                 "explanation": "Rarely, a change in the kidney is behind rising blood pressure.",
                 "fits": "There is a cyst in the left kidney {cyst}, and blood pressure is rising "
                         "{pressure}.",
                 "against": "The report calls the cyst probably harmless.",
                 "clarify": "The check-up of the cyst that is due, with albumin in the urine."}],
            "missing": "Fasting glucose, insulin, waist measurement, and whether you smoke, would "
                       "help most."},
    },
    "de": {
        "change": "Gut, dass du nachgefragt hast. Unten kannst du meinen Vorschlag prüfen und "
                  "übernehmen. Bis dahin bleibt alles, wie es ist.",
        "upper": "Systolischer",
        "overall": "Zwei Dinge fallen auf: Vitamin D liegt deutlich unter dem Normbereich, und "
                   "das LDL-Cholesterin ist von Bericht zu Bericht gestiegen. HbA1c liegt leicht "
                   "über dem Normbereich und passt dazu.\nNieren, Leber, Schilddrüse und Blutbild "
                   "sind unauffällig. Die Zyste aus dem Ultraschall muss noch kontrolliert werden.",
        "area": "Hier stehen die neuesten Ergebnisse dieses Bereichs in einfachen Worten. Zuerst "
                "kommt, was auffällt, dann, was in Ordnung ist.",
        "risk": {"meaning": "Der Wert liegt außerhalb seines Normbereichs und hat sich nicht von "
                            "selbst gebessert. Allein ist das keine Krankheit, aber eine Frage "
                            "wert.",
                 "consequences": "Wenn über Jahre niemand darauf achtet, kann das Risiko für "
                                 "Folgen steigen.",
                 "symptoms": "Typische Beschwerden gibt es hier nicht.",
                 "next_step": "Nimm den Bericht zum nächsten Termin mit und frag, welcher "
                              "Zielwert für dich richtig ist."},
        "within": "Das neueste Ergebnis liegt im Normbereich. Die Werte davor waren ähnlich, es "
                  "gibt hier also nichts Auffälliges.",
        "off": "Das neueste Ergebnis liegt außerhalb des Normbereichs. Achte auch auf die "
               "Richtung: Mehrere Berichte hintereinander sagen mehr als einer. Ernährung, Sport "
               "und Medikamente können eine Rolle spielen, deshalb zählt das Gesamtbild.",
        "explanation": "Dieser Marker wird im Labor gemessen, um zu sehen, wie gut ein Teil des "
                       "Körpers arbeitet. Auffällige Ergebnisse können viele Gründe haben, von "
                       "der letzten Mahlzeit bis zu einer Krankheit. Deshalb wird er zusammen mit "
                       "anderen Markern beurteilt.",
        "answer": "Dein LDL-Cholesterin ist von Bericht zu Bericht gestiegen {ldl}. Vitamin D "
                  "liegt deutlich unter dem Normbereich {vitamin}. Beides sind gute Themen für "
                  "den nächsten Termin: Frag, welcher LDL-Zielwert zu dir passt und ob Vitamin D "
                  "behandelt und noch einmal gemessen werden sollte.",
        "together": "Ja, einige passen zusammen. Blutdruck {pressure}, Triglyceride {fat} und "
                    "HbA1c {sugar} steigen seit Jahren, während das HDL-Cholesterin sinkt {hdl}. "
                    "Dein BMI von {bmi} zählt als Übergewicht.\nEine Idee ist ein metabolisches "
                    "Syndrom, bei dem der Körper schwächer auf Insulin reagiert. Dazu passt die "
                    "Richtung all dieser Werte. HbA1c ist aber nur leicht erhöht, im Bereich vor "
                    "einem Diabetes {{5,7 bis 6,4 %}}, und der "
                    "Bauchumfang fehlt. Nüchternglukose und Insulin würden es klären.\nEine "
                    "zweite Idee ist die Schilddrüse, aber TSH liegt im Normbereich {tsh}, was "
                    "dagegen spricht. Die Zyste in der Niere {cyst} hat damit meist nichts zu "
                    "tun, muss aber noch kontrolliert werden.\nBeides sind nur Ideen. Sprich "
                    "beim nächsten Termin mit deiner Ärztin oder deinem Arzt darüber.",
        "holistic": {
            "summary": "Am wichtigsten ist eine langsame Veränderung über Jahre: Blutdruck "
                       "{pressure}, Blutfette {ldl} und Blutzucker {sugar} bewegen sich in "
                       "dieselbe Richtung. Dein BMI von {bmi} und der Diabetes deines Vaters "
                       "passen dazu. Nieren, Leber, Schilddrüse und Blutbild sehen gut aus.",
            "connections": [
                {"title": "Beginnendes metabolisches Syndrom", "certainty": "likely",
                 "explanation": "Wenn der Körper schwächer auf Insulin reagiert, steigen "
                                "Blutzucker, Triglyceride und Blutdruck gemeinsam, und das "
                                "HDL-Cholesterin sinkt.",
                 "fits": "Triglyceride {fat} und HbA1c {sugar} steigen, HDL sinkt {hdl}, und der "
                         "Blutdruck liegt über dem Normbereich {pressure}.",
                 "against": "HbA1c liegt nur knapp im Bereich vor einem Diabetes "
                            "{{5,7 bis 6,4 %}}. Der Bauchumfang ist nicht bekannt.",
                 "clarify": "Nüchternglukose und Insulin, und den Bauchumfang messen."},
                {"title": "Ausgeprägter Vitamin-D-Mangel", "certainty": "possible",
                 "explanation": "Vitamin D ist deutlich gesunken. Das ist im Winter häufig, und "
                                "auch mehr Körpergewicht kann den Wert senken.",
                 "fits": "Vitamin D liegt weit unter dem Normbereich {vitamin}, und die Probe ist "
                         "aus dem Dezember.",
                 "against": "Blutdruck und Blutfette erklärt das nicht.",
                 "clarify": "Frag nach Calcium und Parathormon, und nach einer neuen Messung im "
                            "Frühling."},
                {"title": "Blutdruck steigt wegen der Nieren", "certainty": "rule_out",
                 "explanation": "Selten steckt eine Veränderung der Niere hinter steigendem "
                                "Blutdruck.",
                 "fits": "In der linken Niere ist eine Zyste {cyst}, und der Blutdruck steigt "
                         "{pressure}.",
                 "against": "Der Bericht nennt die Zyste vermutlich harmlos.",
                 "clarify": "Die fällige Kontrolle der Zyste, zusammen mit Albumin im Urin."}],
            "missing": "Nüchternglukose, Insulin, der Bauchumfang und ob du rauchst, würden am "
                       "meisten helfen."},
    },
}


def pressure_table() -> bytes:
    """Invented readings as Omron exports them: some weeks a year ago, then every day."""
    lines = ["Date,Time,Systolic (mmHg),Diastolic (mmHg),Pulse (bpm),Irregular heartbeat,Notes"]
    for ago in [*range(420, 392, -1), *range(300, 279, -1), *range(178, -1, -1)]:
        base = 125 + (420 - ago) / 420 * 12
        for hour, more in ((7, 3), (20, -2)):
            swing = (ago * 7 + hour * 13) % 11 - 5
            upper, lower = round(base + more + swing), round(base * 0.62 + more / 2 + swing / 2)
            when = TODAY - timedelta(days=ago)
            if ago or hour == 7:
                lines.append(f"{when:%d %b %Y},{hour:02}:{(ago * 11) % 50:02},{upper},{lower},"
                             f"{62 + (ago * 5 + hour) % 9},{'Detected' if ago == 71 else '-'},-")
    return "\n".join(lines).encode()


# A handwritten list with blood pressure, as the pretend model reads it: (day, time, upper, lower,
# pulse). The second time it reads one number differently.
PHOTO = [("5.3.", "7:30", "128", "82", "64"), ("5.3.", "19:10", "134", "86", "70"),
         ("6.3.", "7:25", "131", "84", "66"), ("6.3.", "19:05", "137", "88", "71"),
         ("7.3.", "7:40", "126", "81", "63")]
PHOTO_SHAPE = 720 / 560


class DemoModel(FakeModel):
    """Copies the pages above and writes the texts above."""

    def __init__(self):
        super().__init__()
        self.pages: list[dict] = []
        self.photos = 0
        self.models = [
            {"id": "demo-model", "reasoning": {
                "supported_efforts": ["xhigh", "medium", "low", "none"],
                "default_effort": "xhigh"}},
            "demo-model-small"]
        self.otherwise = self.reply
        self.meanings = MEANINGS

    def look(self, question: str) -> dict:
        """The AI review does not say which report it is about, so all of them are searched."""
        answer = {}
        for one in (OPEN, LETTER, FRENCH, SHEET, samples.BLOOD, *REPORTS):
            self.truth = copied(one)
            answer = super().look(question)
            if answer["clear"]:
                break
        return answer

    def copied_readings(self, question) -> list[dict]:
        rest = {"note": "", "unsure": False}
        if not isinstance(question, str):
            self.photos += 1
            rows = [rest | dict(zip(("day", "time", "systolic", "diastolic", "pulse"), one,
                                    strict=True)) | {"irregular": ""} for one in PHOTO]
            if self.photos % 2 == 0:
                rows[3]["systolic"] = "131"
            return rows
        # One column per day: the dates in the first line, the weight in the second one.
        lines = [line.split(": ", 1) for line in question.split("LINES TO COPY:\n")[1].splitlines()]
        days = lines[0][1].split(";")[1:]
        return [rest | {"line": int(number), "day": day, "time": "", "value": value, "unit": "kg"}
                for number, line in lines[1:] if line.startswith("Gewicht")
                for day, value in zip(days, line.split(";")[1:], strict=False)]

    def kind_of(self, body: dict) -> dict:
        """A photo with the shape of the handwritten list is one, everything else a report."""
        data = re.search(r"base64,([\w+/=]+)", json.dumps(body))[1]
        width, height = Image.open(io.BytesIO(base64.b64decode(data))).size
        home = abs(width / height - PHOTO_SHAPE) < 0.01
        return {"kind": "home" if home else "report", "readings": ["pressure"] if home else []}

    def reply(self, body: dict) -> str:
        messages = body["messages"]
        question = messages[-1]["content"]
        if "took at home into JSON" in messages[0]["content"]:
            return json.dumps({"readings": self.copied_readings(question)})
        if not isinstance(question, str):  # with a picture
            if self.pages:
                return json.dumps(self.pages.pop(0))
            data = re.search(r"base64,([\w+/=]+)", json.dumps(question))[1]
            width, height = Image.open(io.BytesIO(base64.b64decode(data))).size
            if height > 2600 and width < height < 2 * width:  # the check of saved values
                return json.dumps(copied(REPORTS[-1]))
            page = copied(BESIDE if width == height else SHEET if width > height
                          else LETTER if height > 3 * width else SUGAR if height > 2 * width
                          else samples.BLOOD)
            if width > 3 * height:  # reads only the first sample, however often it is asked
                for row in page["rows"]:
                    row["values"][1]["text"] = row["values"][0]["text"]
            return json.dumps(page)
        words = WORDS["de" if "German" in messages[0]["content"] else "en"]
        if "table with blood pressure" in messages[0]["content"]:
            holds = {"Quando": "date", "Batida": "pulse", "Alta": "systolic", "Baixa": "diastolic"}
            return json.dumps({"columns": [
                {"number": int(number), "holds": holds.get(name, "other")} for number, name in
                re.findall(r"(\d+): (\w+)", question.splitlines()[0])]})
        if "tests that a program does not know" in messages[0]["content"]:
            listed, wanted = question.split("ALL TESTS")[1].split("ANSWER FOR")
            numbers = {name: int(number) for number, name in
                       re.findall(r"^(\d+): (.*?);", listed, re.MULTILINE)}
            return json.dumps({"tests": [
                {"en": "", "de": "", "area": "other", "low": None, "high": None}
                | NAMES.get(name, {}) | {"number": number, "same_as": numbers.get(
                    NAMES.get(name, {}).get("same_as"), 0)}
                for name, number in numbers.items()
                if str(number) in re.findall(r"\d+", wanted)]})
        if "How you think:" in messages[0]["content"]:
            def last(name):
                block = messages[0]["content"].split(f"\n{name}", 1)[1].split(":\n- ", 1)[1]
                found = re.findall(r"\[R\d+\]", re.split(r"\n[^-]", block)[0])
                return found[-1]
            def filled(text):
                return text.format(
                    pressure=last(words["upper"]), fat=last("Triglyceride"), sugar=last("HbA1c"),
                    hdl=last("HDL"), ldl=last("LDL"), tsh=last("TSH"), vitamin=last("Vitamin D"),
                    cyst="[F1]", bmi=re.search(r"BMI: ([\d.,]+)", messages[0]["content"])[1])
            if "Write the holistic analysis" in question:
                found = words["holistic"]
                return json.dumps(
                    {one: filled(found[one]) for one in ("summary", "missing")}
                    | {"connections": [{part: filled(text) for part, text in one.items()}
                                       for one in found["connections"]]}, ensure_ascii=False)
            if "belong together" in question or "zusammenhängen" in question:
                return filled(words["together"])
            for hint, line in CHANGES:
                if hint in question:
                    open_ = re.search(r"can be CLARIFIED: (.*)", messages[0]["content"])
                    number = re.findall(r"\d+(?:[.,]\d+)?", question)
                    about = next((one for one in ("Kalium", "Potassium") if one in question),
                                 "Vitamin D")
                    return words["change"] + "\n" + line.format(
                        value=last(about), open=open_ and open_[1],
                        number=number[-1] if number else "", said=question)
            vitamin = "Vitamin D"
            return words["answer"].format(ldl=last("LDL"), vitamin=last(vitamin))
        follow, notice = (re.findall(rf"^- {start}: (.*)", question, re.MULTILINE)
                          for start in ("What can follow", "What a person may notice"))
        if "four parts" in question:
            known = {"consequences": follow[0], "symptoms": notice[0]} if follow else {}
            return json.dumps(words["risk"] | known, ensure_ascii=False)
        for start, kind in (("Explain in general", "explanation"), ("Summarize", "area"),
                            ("Write the summary", "overall")):
            if question.startswith(start):
                return words[kind]
        newest = question.split(", newest last):")[-1].split("\n\n")[0]
        lines = [one for one in newest.splitlines() if one.startswith("- ") and "range" in one]
        if follow:
            return f"{words['off']}\n{follow[0]}\n{notice[0]}"
        return words["within" if lines and "within its range" in lines[-1] else "off"]


class Demo:
    """Fills a new folder through the normal addresses of the app."""

    def __init__(self, folder: Folder):
        self.model = DemoModel()
        codes: list[str] = []
        folder.prepare()
        db.upgrade(folder)
        self.app = create_app(folder, announce=codes.append)
        self.client = TestClient(self.app, headers={"x-blutbild-buddy": "1"})
        self.client.__enter__()  # starts the background work
        self.call("post", "/setup", code=codes[-1], name="Admin", password=PASSWORD)

    def call(self, method: str, path: str, **body):
        answer = self.client.request(method, f"/api{path}", json=body or None)
        if answer.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {answer.status_code} {answer.text}")
        return answer.json() if answer.content else None

    def wait(self, limit: float = 60):
        end = time.monotonic() + limit
        while any(one["state"] in ("waiting", "running", "no_model")
                  for one in self.call("get", "/tasks")["tasks"]):
            if time.monotonic() > end:
                raise RuntimeError("the background work does not end")
            time.sleep(0.05)

    def upload(self, base: str, one: samples.Sample, printed: samples.Sample | None = None,
               **head) -> str:
        """`printed`: what the page says, if the model misreads it."""
        self.model.pages.append(copied(one, **head))
        answer = self.client.post(f"/api{base}/reports", params={"name": f"{one.name}.pdf"},
                                  content=samples.pdf(printed or one))
        answer.raise_for_status()
        self.wait()
        return answer.json()["id"]

    def fill(self, languages=("en", "de")) -> None:
        self.call("put", "/admin/model", program="basalt", url=self.model.url, key=None,
                  model="demo-model", text_model="", silence_minutes=10, read_twice=False,
                  cloud_confirmed=False)
        for name, born, sex, notes in (
                ("Alex Sample", "1974-05-14", "male", "Father had type 2 diabetes"),
                ("Robin Sample", "2015-08-02", "female", "")):
            more = {"height_cm": 182, "context": notes} if notes else {}
            person = self.call("post", "/people", name=name, birth_date=born, sex=sex, **more)
            base = f"/people/{person['id']}"
            if name == "Alex Sample":
                self.call("post", f"{base}/weight", day=str(TODAY), value="94", unit="kg")
                for medication in MEDICATION:
                    self.medication(base, *medication)
            if name != "Alex Sample":
                self.upload(base, FRENCH, language="fr")
                continue
            for one in REPORTS:
                path = f"{base}/reports/{self.upload(base, one)}"
                shown = self.call("get", path)
                self.call("put", path, date=shown["date"], date_source=shown["date_source"],
                          lab=shown["lab"], confirmed=True)
                for item in shown["items"]:
                    if item["questions"]:
                        self.answer(path, item)
                self.call("post", f"{path}/import")
            self.client.post(f"/api{base}/readings", params={"name": "OMRON report.csv"},
                             content=pressure_table()).raise_for_status()
            for language in languages:
                self.call("post", f"{base}/texts", language=language, only_needed=True,
                          kinds=["interpretation", "area", "risk", "overall"])
                self.wait()
                markers = {one["marker_id"] for one in
                           self.call("get", f"{base}/results")["results"]} - {None}
                self.call("post", "/explanations", language=language, only_needed=True,
                          markers=sorted(markers))
                self.wait()
            right = [("Kalium", ["4,4"], *OPEN.rows[0][2:]), *OPEN.rows[1:]]
            self.upload(base, OPEN, replace(OPEN, rows=right))

    def medication(self, base: str, name: str, substance: str, steps: list[dict]) -> None:
        one = self.call("post", f"{base}/medications", name=name, substance=substance,
                        first=steps[0])
        for step in steps[1:]:
            self.call("post", f"{base}/medications/{one['id']}/steps", **step)

    def answer(self, path: str, item: dict) -> None:
        body = {"decision": "use", item["kind"]: item["content"]}
        if item["kind"] == "finding":
            if "Zyste" not in item["content"]["title"]:
                body = {"decision": "skip", "finding": None}
            else:
                body["finding"] = item["content"] | {
                    "title": "Kleine Zyste in der linken Niere", "area": "kidneys",
                    "follow_up": "needed", "due": str(TODAY + timedelta(days=151))}
        self.call("put", f"{path}/entries/{item['id']}", **body)

    def close(self):
        self.client.__exit__(None, None, None)
        self.model.close()


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8501, help="0 takes a free one")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blutbild-demo-") as place, socket.socket() as door:
        # Filling takes a while. Nobody else may take the port in the meantime.
        door.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        door.bind(("127.0.0.1", args.port))
        port = door.getsockname()[1]
        demo = Demo(Folder(Path(place)))
        demo.fill()
        print(f"Open http://127.0.0.1:{port}, name: Admin, password: {PASSWORD}", flush=True)
        uvicorn.Server(uvicorn.Config(
            demo.app, log_level="warning", lifespan="off",
            timeout_keep_alive=75)).run(sockets=[door])  # as in cli.py
        demo.close()


if __name__ == "__main__":
    main()
