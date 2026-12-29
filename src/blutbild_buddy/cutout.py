"""Finds the place of a question on a page of a PDF and enlarges it, for the AI review.
Also says where a saved value stands, so that a person can compare it, see places.py.

Only the text of the PDF says where something stands. Photos and most scans have none, and if
the place is not certain there is no cutout: a wrong one would be worse than the whole page.

Only the background worker and a short process of its own import this, because the libraries
need memory.

    python -m blutbild_buddy.cutout report.pdf < wanted.json > places.json
"""

import io
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from blutbild_buddy.aireview import Spot
from blutbild_buddy.knowledge.lookup import name_key
from blutbild_buddy.pdfrows import Word

DPI = 400
WIDEST = 2400  # pixels; many models make wider pictures smaller again
AROUND = 2  # rows above and below, so that nobody slips into the next one
MARGIN = 8  # points


@dataclass
class _Line:
    top: float
    bottom: float
    left: float
    right: float
    cells: list[str]  # as keys, from left to right
    words: list[Word] = field(default_factory=list)  # as printed

    @property
    def height(self) -> float:
        return self.top - self.bottom


def cut(file: Path, number: int, spot: Spot) -> bytes | None:
    """The rows around the place, below the headings of the columns. None if it is not certain."""
    try:
        with pdfium.PdfDocument(file) as document:
            page = document[number - 1]
            if page.get_rotation():
                return None
            lines = _lines(page)
            found = _sentence(lines, spot) if spot.sentence else _row(lines, spot)
            if found is None:
                return None
            strips = [lines[found[0]:found[1]]]
            heading = None if spot.sentence else _heading(lines[:found[0]], spot)
            if heading is not None:
                strips.insert(0, [heading])
            return _picture(page, strips)
    except pdfium.PdfiumError:
        return None


def places(file: Path, wanted: list[tuple[str, int, Spot, str]]) -> dict[str, dict]:
    """Where things stand on their pages, as parts of the width and height of the page.
    `wanted`: (key, page, spot, printed value). What is not certain is missing."""
    found, pages = {}, {}
    try:
        with pdfium.PdfDocument(file) as document:
            for key, number, spot, value in wanted:
                if number not in pages:
                    page = document[number - 1]
                    pages[number] = (page.get_bbox(), [] if page.get_rotation() else _lines(page))
                if place := _place(*pages[number], spot, value):
                    found[key] = place
    except pdfium.PdfiumError:
        pass  # what was found on the other pages is still right
    return found


def _place(box: tuple, lines: list[_Line], spot: Spot, value: str) -> dict | None:
    exact = (_sentence_lines if spot.sentence else _row_line)(lines, spot)
    if exact is None:
        return None
    left, bottom, right, top = box
    first, last = _around(lines, *exact)
    around, mine = lines[first:last], lines[exact[0]:exact[1] + 1]
    heading = None if spot.sentence else _heading(lines[:first], spot)
    every = [*around, *([heading] if heading else [])]

    def across(place: float) -> float:
        return round(min(1, max(0, (place - left) / (right - left))), 4)

    def strip(part: list[_Line], space: float) -> list[float]:
        """(upper end, lower end), counted from the top"""
        ends = max(one.top for one in part) + space, min(one.bottom for one in part) - space
        return [round(min(1, max(0, (top - one) / (top - bottom))), 4) for one in ends]

    cell = None if spot.sentence else _cell(mine[0], value)
    space = around[0].height * 0.4
    return {
        "shape": round((right - left) / (top - bottom), 4),
        "left": across(min(one.left for one in every) - MARGIN),
        "right": across(max(one.right for one in every) + MARGIN),
        "strip": strip(around, space),
        "heading": strip([heading], space) if heading else None,
        "mark": strip(mine, 1),
        "cell": [across(cell[0] - 2), across(cell[1] + 2)] if cell else None}


def _cell(line: _Line, value: str) -> tuple[float, float] | None:
    """(left, right) of the printed value. None if it does not stand there exactly once."""
    wanted = _key(value)
    cells: list[list[Word]] = []
    for word in line.words:
        if word.first or not cells:
            cells.append([])
        cells[-1].append(word)
    hits = [one for one in cells[1:] if wanted and _key("".join(word.text for word in one))
            == wanted]
    return (hits[0][0].left, hits[0][-1].right) if len(hits) == 1 else None


def words(file: Path, number: int) -> list[list[Word]]:
    """The printed lines of a page, to compare them with what the model has read."""
    try:
        with pdfium.PdfDocument(file) as document:
            page = document[number - 1]
            return [] if page.get_rotation() else [one.words for one in _lines(page)]
    except pdfium.PdfiumError:
        return []


def _lines(page) -> list[_Line]:
    """The printed lines from top to bottom. A wide gap separates two cells."""
    content = page.get_textpage()
    try:
        text = content.get_text_range()
        if len(text) != content.count_chars():
            return []  # a sign that needs two places: the boxes would belong to other signs
        signs = [(content.get_charbox(place, loose=True), sign)
                 for place, sign in enumerate(text) if not sign.isspace()]
    finally:
        content.close()
    signs = [one for one in signs if one[0][3] > one[0][1]]
    signs.sort(key=lambda one: -(one[0][1] + one[0][3]))
    rows: list[list] = []
    for box, sign in signs:
        middle = (box[1] + box[3]) / 2
        if rows and abs(rows[-1][0] - middle) < (box[3] - box[1]) * 0.4:
            rows[-1][1].append((box, sign))
        else:
            rows.append([middle, [(box, sign)]])
    return [_line(sorted(row)) for _middle, row in rows]


def _line(signs: list) -> _Line:
    top, bottom = max(box[3] for box, _sign in signs), min(box[1] for box, _sign in signs)
    cells, words, end = [], [], None
    for box, sign in signs:
        gap = (box[0] - end) / (top - bottom) if end is not None else 1
        if gap > 0.8:
            cells.append("")
        cells[-1] += sign
        if gap > 0.15:
            words.append(Word(box[0], box[2], sign, gap > 0.8))
        else:
            words[-1] = Word(words[-1].left, box[2], words[-1].text + sign, words[-1].first)
        end = box[2]
    return _Line(top, bottom, signs[0][0][0], max(box[2] for box, _sign in signs),
                 [_key(one) for one in cells], words)


def _key(text: str) -> str:
    return name_key(re.sub(r"[.:*\s]+$", "", text))


def _row(lines: list[_Line], spot: Spot) -> tuple[int, int] | None:
    exact = _row_line(lines, spot)
    return exact and _around(lines, *exact)


def _row_line(lines: list[_Line], spot: Spot) -> tuple[int, int] | None:
    """(first, last) line without its neighbours."""
    wanted = _key(spot.text)
    hits = [place for place, one in enumerate(lines) if wanted and wanted in one.cells]
    if len(hits) != spot.count:
        return None
    return hits[spot.number], hits[spot.number]


def _around(lines: list[_Line], first: int, last: int) -> tuple[int, int]:
    """With some rows above and below. A wide gap ends the table or the text."""
    near = lines[first].height * 3
    top, bottom = max(0, first - AROUND), min(len(lines) - 1, last + AROUND)
    while first > top and lines[first - 1].bottom - lines[first].top < near:
        first -= 1
    while last < bottom and lines[last].bottom - lines[last + 1].top < near:
        last += 1
    return first, last + 1


def _sentence(lines: list[_Line], spot: Spot) -> tuple[int, int] | None:
    exact = _sentence_lines(lines, spot)
    return exact and _around(lines, *exact)


def _sentence_lines(lines: list[_Line], spot: Spot) -> tuple[int, int] | None:
    wanted, keys = name_key(spot.text), ["".join(one.cells) for one in lines]
    every = "".join(keys)
    if not wanted or every.count(wanted) != 1:
        return None
    start = every.index(wanted)
    end, position, first, last = start + max(spot.length, len(wanted)), 0, 0, 0
    for place, key in enumerate(keys):
        if position <= start:
            first = place
        if position < end:
            last = place
        position += len(key)
    return first, last


def _heading(above: list[_Line], spot: Spot) -> _Line | None:
    """The nearest line above with the heading of a column."""
    wanted = {_key(one) for one in spot.headings} - {""}
    return next((one for one in reversed(above) if wanted & set(one.cells)), None)


def _picture(page, strips: list[list[_Line]]) -> bytes:
    """All strips are equally wide, so that the headings stand above their columns."""
    left, bottom, right, top = page.get_bbox()
    every = [one for strip in strips for one in strip]
    start = max(left, min(one.left for one in every) - MARGIN)
    end = min(right, max(one.right for one in every) + MARGIN)
    scale = min(DPI / 72, WIDEST / (end - start))
    pictures = []
    for strip in strips:
        space = strip[0].height * 0.4
        high = min(top, max(one.top for one in strip) + space)
        low = max(bottom, min(one.bottom for one in strip) - space)
        bitmap = page.render(scale=scale, crop=(
            start - left, low - bottom, right - end, top - high))
        pictures.append(bitmap.to_pil().convert("RGB"))
        bitmap.close()
    gap = round(6 * scale)
    paper = Image.new("RGB", (max(one.width for one in pictures), sum(
        one.height for one in pictures) + gap * (len(pictures) - 1)), "white")
    place = 0
    for one in pictures:
        paper.paste(one, (0, place))
        place += one.height + gap
    stream = io.BytesIO()
    paper.save(stream, "JPEG", quality=90)
    return stream.getvalue()


def main() -> None:
    wanted = [(key, page, Spot(**spot), value)
              for key, page, spot, value in json.load(sys.stdin)]
    sys.stdout.write(json.dumps(places(Path(sys.argv[1]), wanted)))


if __name__ == "__main__":
    main()
