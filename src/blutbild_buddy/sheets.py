"""Reads a table with measurements: CSV, Excel, or a PDF with text.

It runs in its own short process, because files from outside can be broken or huge.
Every cell becomes text, and dates become "2026-03-05", so that the rules in
pressure_file.py and value_tables.py see the same for every kind of file.

    python -m blutbild_buddy.sheets < file > table.json

With "lines" behind it, the answer has the printed lines instead of cells, for files that are no
table for the fixed rules. The language model copies the readings from them, see llm_readings.py.
"""

import csv
import io
import json
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time

MOST_ROWS = 30_000
MOST_COLUMNS = 60
MOST_IN_A_LINE = 1000  # columns, for the language model. Some lists have one for each day
MOST_UNPACKED = 200 * 1024 * 1024
SECONDS = 90


class SheetProblem(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class Found:
    """What a file contains, and how pressure_file.py or value_tables.py understood it."""

    layout: object  # which column holds what
    rows: list[list[str]]
    readings: list = field(default_factory=list)
    problems: list[dict] = field(default_factory=list)
    order: str | None = None  # day, month, or either: nothing in the file proves it
    skipped: list[str] = field(default_factory=list)  # names of other sheets


def width(rows: list[list[str]]) -> int:
    return max((len(one) for one in rows), default=0)


def padded(row: list[str], length: int) -> list[str]:
    """A cell or role for every column."""
    return [*row, *[""] * length][:length]


def cell(row: list[str], index: int | None) -> str:
    return row[index] if index is not None and index < len(row) else ""


def refused(number: int, row: list[str], code: str) -> dict:
    """A row that is left out, and why."""
    return {"row": number, "code": code, "text": " | ".join(one for one in row if one)[:160]}


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.time() == time():
            return value.date().isoformat()
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, float):
        return f"{value:g}"
    return re.sub(r"\s+", " ", str(value)).strip()[:200]


def _tidy(rows, columns: int = MOST_COLUMNS) -> list[list[str]]:
    """Without empty rows and without empty columns at the end."""
    found = []
    for row in rows:
        cells = [_cell(one) for one in row[:columns]]
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            found.append(cells)
        if len(found) > MOST_ROWS:
            raise SheetProblem("sheet_too_long")
    return found


def _excel(content: bytes, columns: int = MOST_COLUMNS) -> list[dict]:
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as packed:
            if sum(one.file_size for one in packed.infolist()) > MOST_UNPACKED:
                raise SheetProblem("sheet_too_long")
            if "xl/workbook.xml" not in packed.namelist():
                raise SheetProblem("sheet_unknown")
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        return [{"name": page.title, "rows": rows} for page in book.worksheets
                if (rows := _tidy(page.iter_rows(values_only=True), columns))]
    except SheetProblem:
        raise
    except Exception as error:
        raise SheetProblem("sheet_broken") from error


def _decode(content: bytes) -> str:
    for start, name in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"),
                        (b"\xfe\xff", "utf-16")):
        if content.startswith(start):
            return content.decode(name, "replace")
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("cp1252", "replace")


def _text(content: bytes) -> str:
    if b"\0" in content and content[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        raise SheetProblem("sheet_unknown")
    return _decode(content)


def _csv(content: bytes) -> list[dict]:
    text = _text(content)
    best: list[list[str]] = []
    # The right separator splits the most rows into the same number of columns.
    score = 0
    for separator in (";", "\t", ",", "|"):
        try:
            rows = _tidy(csv.reader(io.StringIO(text, newline=""), delimiter=separator))
        except csv.Error:
            continue
        widths = [len(one) for one in rows if len(one) > 1]
        usual = max(set(widths), key=widths.count, default=0)
        points = widths.count(usual) * min(usual, 6)
        if points > score:
            best, score = rows, points
    if not best:
        raise SheetProblem("sheet_unknown")
    return [{"name": "", "rows": best}]


def _pdf(content: bytes) -> list[dict]:
    """The text of the pages, one row for each printed line."""
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(content)
    except pdfium.PdfiumError as error:
        raise SheetProblem("sheet_broken") from error
    lines: list[list[str]] = []
    with document:
        for page in document:
            text = page.get_textpage()
            pieces = []
            for number in range(text.count_rects()):
                left, bottom, right, top = text.get_rect(number)
                piece = _cell(text.get_text_bounded(left, bottom, right, top))
                if piece:
                    pieces.append(((top + bottom) / 2, max(top - bottom, 1), left, piece))
            pieces.sort(key=lambda one: -one[0])
            row: list[tuple[float, str]] = []
            middle = 0.0
            for center, height, left, piece in pieces:
                if row and middle - center > height * 0.6:
                    lines.append([one for _left, one in sorted(row)])
                    row = []
                if not row:
                    middle = center
                row.append((left, piece))
            if row:
                lines.append([one for _left, one in sorted(row)])
            if len(lines) > MOST_ROWS:
                raise SheetProblem("sheet_too_long")
            text.close()
            page.close()
    if sum(len(one) for line in lines for one in line) < 40:
        raise SheetProblem("sheet_no_text")
    return [{"name": "", "rows": lines}]


def read(content: bytes) -> dict:
    if b"%PDF-" in content[:1024]:
        return {"kind": "pdf", "sheets": _pdf(content)}
    if content.startswith(b"PK\x03\x04"):
        return {"kind": "xlsx", "sheets": _excel(content)}
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        raise SheetProblem("sheet_old")  # .xls, or .xlsx with a password
    if content.startswith((b"\xff\xd8", b"\x89PNG", b"RIFF")):
        raise SheetProblem("sheet_picture")
    return {"kind": "csv", "sheets": _csv(content)}


def read_lines(content: bytes) -> dict:
    """The lines as they are printed, also of a text that is no table."""
    if b"%PDF-" in content[:1024]:
        lines = ["  ".join(row) for row in _pdf(content)[0]["rows"]]
    elif content.startswith(b"PK\x03\x04"):
        sheets = _excel(content, MOST_IN_A_LINE)
        lines = [line for one in sheets for line in (
            *([f"[{one['name']}]"] if len(sheets) > 1 else ()),
            *(" | ".join(row) for row in one["rows"]))]
    elif content.startswith((b"\xd0\xcf\x11\xe0", b"\xff\xd8", b"\x89PNG", b"RIFF")):
        return read(content)  # says what is wrong
    else:
        lines = [one.rstrip() for one in _text(content).splitlines() if one.strip()]
    if not lines:
        raise SheetProblem("sheet_unknown")
    return {"lines": lines}


def read_apart(stream, *how: str) -> dict:
    """The same in its own process. `how`: "lines" for the printed lines."""
    stream.seek(0)
    try:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "blutbild_buddy.sheets", *how], input=stream.read(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=SECONDS, check=False)
        answer = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError) as error:
        raise SheetProblem("sheet_broken") from error
    if "error" in answer:
        raise SheetProblem(answer["error"])
    return answer


def main() -> None:
    try:
        content = sys.stdin.buffer.read()
        answer = read_lines(content) if "lines" in sys.argv[1:] else read(content)
    except SheetProblem as error:
        answer = {"error": error.code}
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    main()
