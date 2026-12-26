"""Invented report pages, to test a language model without any real data.

The names, laboratories and values are made up. The PDF files are written here by
hand, with the standard fonts that every PDF viewer has.
"""

from dataclasses import dataclass, field

MARGIN, WIDTH, HEIGHT = 50, 595, 842


@dataclass(frozen=True)
class Sample:
    name: str
    patient: str
    birth_date: str
    taken: str
    reported: str
    laboratory: str
    # (heading) or (name, one value per date, range, unit)
    rows: list[tuple]
    dates: list[str] = field(default_factory=list)  # headers of several result columns
    remarks: list[str] = field(default_factory=list)
    range_first: bool = False


def _escape(text: str) -> bytes:
    raw = text.encode("cp1252", "replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _put(x: float, y: float, text: str, size: float = 10, bold: bool = False) -> bytes:
    font = b"F2" if bold else b"F1"
    return b"BT /%s %.1f Tf %.1f %.1f Td (%s) Tj ET\n" % (font, size, x, y, _escape(text))


def _page(one: Sample) -> bytes:
    out, y = [], HEIGHT - 60
    out.append(_put(MARGIN, y, one.laboratory, 15, True))
    out.append(_put(MARGIN, y - 16, "Musterweg 1, 00000 Musterstadt", 8))
    y -= 50
    out.append(_put(MARGIN, y, f"Patient: {one.patient}", 10, True))
    out.append(_put(320, y, f"Geburtsdatum: {one.birth_date}"))
    y -= 16
    if one.taken:
        out.append(_put(MARGIN, y, f"Entnahme: {one.taken}"))
    out.append(_put(320, y, f"Befunddatum: {one.reported}"))
    y -= 34
    columns = max(1, len(one.dates))
    first = 200
    step = 80
    after = first + step * columns
    unit, ranges = (after + 90, after) if one.range_first else (after, after + 85)
    out.append(_put(MARGIN, y, "Untersuchung", 10, True))
    for number, header in enumerate(one.dates or ["Ergebnis"]):
        out.append(_put(first + step * number, y, header, 10, True))
    out.append(_put(unit, y, "Einheit", 10, True))
    out.append(_put(ranges, y, "Referenzbereich", 10, True))
    out.append(b"%d %.1f m %d %.1f l S\n" % (MARGIN, y - 5, WIDTH - MARGIN, y - 5))
    y -= 20
    for row in one.rows:
        if len(row) == 1:
            y -= 6
            out.append(_put(MARGIN, y, row[0], 10, True))
        else:
            name, values, range_text, unit_text = row
            out.append(_put(MARGIN, y, name))
            for number, value in enumerate(values):
                out.append(_put(first + step * number, y, value))
            out.append(_put(unit, y, unit_text))
            out.append(_put(ranges, y, range_text))
        y -= 17
    y -= 14
    for text in one.remarks:
        out.append(_put(MARGIN, y, text))
        y -= 15
    out.append(_put(MARGIN, 40, "Erfundener Befund zum Testen. Invented report for testing.", 8))
    return b"".join(out)


def pdf(*samples: Sample) -> bytes:
    kids = b" ".join(b"%d 0 R" % (5 + 2 * number) for number in range(len(samples)))
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>",
             b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(samples)),
             font % b"Helvetica", font % b"Helvetica-Bold"]
    for number, one in enumerate(samples):
        content = _page(one)
        parts.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                     b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>"
                     % (WIDTH, HEIGHT, 6 + 2 * number))
        parts.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
    out, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, part)
    table = b"".join(b"%010d 00000 n \n" % one for one in places)
    return out + (b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\n"
                  b"startxref\n%d\n%%%%EOF\n" % (len(parts) + 1, table, len(parts) + 1, len(out)))


SHORT = Sample(
    "short", "Alex Sample", "15.03.1980", "02.05.2024", "03.05.2024", "Labor Musterstadt",
    [("Kalium", ["4,3"], "3,5 - 5,1", "mmol/l")])

BLOOD = Sample(
    "blood", "Alex Sample", "15.03.1980", "02.05.2024", "03.05.2024", "Labor Musterstadt", [
        ("Blutbild",),
        ("Leukozyten", ["6,42"], "3,9 - 10,2", "10³/µl"),
        ("Erythrozyten", ["4,71"], "3,9 - 5,2", "10³/nl"),
        ("Hämoglobin", ["13,8"], "12,0 - 15,6", "g/dl"),
        ("Hämatokrit", ["41,3"], "35,5 - 45,5", "%"),
        ("MCV", ["87,7"], "80 - 99", "fl"),
        ("Thrombozyten", ["248"], "150 - 370", "10³/µl"),
        ("Klinische Chemie",),
        ("Natrium", ["139"], "136 - 145", "mmol/l"),
        ("Kalium", ["4,3"], "3,5 - 5,1", "mmol/l"),
        ("Kreatinin", ["0,94"], "0,50 - 0,90", "mg/dl"),
        ("eGFR (CKD-EPI)", [">90"], "> 60", "ml/min/1.73m²"),
        ("GPT (ALT)", ["23"], "< 35", "U/l"),
        ("Gamma-GT", ["17"], "< 40", "U/l"),
        ("CRP", ["<0,5"], "< 5,0", "mg/l"),
        ("TSH", ["2,13"], "0,27 - 4,20", "mU/l"),
    ])

COLUMNS = Sample(
    "columns", "Robin Sample", "09.11.1967", "", "19.08.2024", "Praxislabor am Beispielplatz", [
        ("Gesamtcholesterin", ["231", "214"], "< 200", "mg/dl"),
        ("HDL-Cholesterin", ["48", "51"], "> 40", "mg/dl"),
        ("LDL-Cholesterin", ["156", "138"], "< 116", "mg/dl"),
        ("Triglyceride", ["167", "142"], "< 150", "mg/dl"),
        ("HbA1c", ["5,9", "5,8"], "4,0 - 5,6", "%"),
        ("Harnsäure", ["6,8", "6,1"], "3,4 - 7,0", "mg/dl"),
    ], ["06.02.2024", "14.08.2024"], range_first=True)

URINE = Sample(
    "urine", "Alex Sample", "15.03.1980", "02.05.2024", "03.05.2024", "Labor Musterstadt", [
        ("Urinstatus",),
        ("Eiweiß", ["(+)"], "negativ", ""),
        ("Glukose", ["negativ"], "negativ", ""),
        ("Nitrit", ["negativ"], "negativ", ""),
        ("Leukozyten", ["Spur"], "negativ", ""),
        ("Autoimmundiagnostik",),
        ("ANA", ["1:160"], "< 1:80", ""),
    ], remarks=["Beurteilung: Eiweiß im Urin grenzwertig.",
                "Wir empfehlen eine Kontrolle in drei Monaten."])

ALL = (BLOOD, COLUMNS, URINE)


def truth(one: Sample) -> list[dict]:
    """What a perfect model copies, value by value."""
    return [{"name": row[0], "column": number, "value": value, "range": row[2], "unit": row[3]}
            for row in one.rows if len(row) > 1 for number, value in enumerate(row[1])]
