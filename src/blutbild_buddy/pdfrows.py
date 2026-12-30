"""The text inside a PDF as a second witness: does a value really stand in its row and column?

The model copies the picture of a page. If the PDF has text, it says what is printed where.
A row is only *proven* if name, value, unit and range agree and nothing in it is left over.
A row only *differs* if another number stands where the value should be. Everything else is
unknown, and changes nothing. Pure rules without a library, see cutout.py for the words.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

from blutbild_buddy import reading
from blutbild_buddy.knowledge.lookup import name_key


@dataclass(frozen=True)
class Word:
    left: float
    right: float
    text: str
    first: bool = False  # after a wide gap, so probably the start of a cell


Line = list[Word]


@dataclass(frozen=True)
class Other:
    """What the PDF has instead of a value."""

    text: str = ""  # "" if it is not clear which one belongs there
    column: str = ""  # or the heading under which the value stands


@dataclass
class Rows:
    """What the text says about the values of a page, by (row, column)."""

    proven: set[tuple[int, int]] = field(default_factory=set)
    other: dict[tuple[int, int], Other] = field(default_factory=dict)
    # So many differences are no single mistakes: a slip of the model, or a text in another order.
    many: bool = False


_FLAG = re.compile(r"[HLNhl]{1,2}|[+*!↑↓▲▼|\[\]_.:…-]+")
_BEHIND = re.compile(r"(?<=\d)[HLhl+*!↑↓▲▼-]{1,2}$")
_SIGN = re.compile(r"[<>≤≥=~±+-]+")
_NUMBER = re.compile(r"[<>≤≥]?=?[+-]?\d[\d.,:]*")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("μ", "µ").casefold()
    return re.sub(r"[‐‑‒–—−]", "-", re.sub(r"\s", "", text))


def _open(text: str) -> str:
    return re.sub(r"[()\[\]]", "", _plain(text))


def _key(text: str) -> str:
    return name_key(re.sub(r"[.:*\s]+$", "", text))


def _end(words: Line, start: int, wanted: str, key) -> int | None:
    """Where the words end that make up this text, if they begin here."""
    found = ""
    for place in range(start, len(words)):
        found += words[place].text
        if key(found) == wanted:
            return place + 1
        if len(key(found)) > len(wanted) + 2:
            return None
    return None


def _after_name(line: Line, name: str) -> Line | None:
    wanted = _key(name)
    for start, word in enumerate(line):
        if word.first and wanted and (end := _end(line, start, wanted, _key)):
            # Dots that lead to the value belong to neither of them.
            while end < len(line) and re.fullmatch(r"[.:_…]+", line[end].text):
                end += 1
            return line[end:]
    return None


def _without(words: Line, text: str) -> Line | None:
    """The words without this unit or range. None if it is not there."""
    wanted = _open(text)
    if not wanted:
        return words
    for start in range(len(words) - 1, -1, -1):  # the range stands behind the value more often
        if end := _end(words, start, wanted, _open):
            if start and _SIGN.fullmatch(_plain(words[start - 1].text)) and (
                    not _FLAG.fullmatch(_plain(words[start - 1].text))):
                return None  # "<" belongs to it, and was not read
            return words[:start] + words[end:]
    return None


def _values(words: Line, texts: list[str], unit: str = "") -> list[Word] | None:
    """The places of the values, if the words hold exactly these ones in this order. `unit`: it
    is attached to each of them, as in "4,3mmol/l"."""
    found, place = [], 0
    for text in texts:
        wanted = _plain(text) + _plain(unit)
        while True:
            if place >= len(words):
                return None
            end = _end(words, place, wanted, _plain) or _end(
                words, place, wanted, lambda one: _BEHIND.sub("", _plain(one)))
            if end:
                break
            if not _FLAG.fullmatch(_plain(words[place].text)) or (
                    # "- 0,5" is not 0,5
                    _SIGN.fullmatch(_plain(words[place].text)) and place + 1 < len(words)
                    and not found):
                return None
            place += 1
        if any(_SIGN.fullmatch(_plain(one.text)) and words[place].left - one.right < (
                one.right - one.left) for one in words[max(0, place - 1):place]):
            return None
        found.append(Word(words[place].left, words[end - 1].right, text))
        place = end
    return found if all(_FLAG.fullmatch(_plain(one.text)) for one in words[place:]) else None


def _numbers(words: Line) -> list[Word] | None:
    """The single numbers in what is left of a row. None if something else stands there."""
    found, sign = [], ""
    for word in words:
        text = _plain(word.text)
        if re.fullmatch(r"[<>≤≥]=?", text):
            sign = word.text
        elif _NUMBER.fullmatch(_BEHIND.sub("", text)):
            bare = re.sub(r"(?<=\d)[HLhl+*!↑↓▲▼−–-]{1,2}$", "", word.text)
            found.append(Word(word.left, word.right, sign + bare))
            sign = ""
        elif sign or not _FLAG.fullmatch(text):
            return None
    return None if sign else found


def names_with_values(lines: list[Line]) -> list[str]:
    """What stands in the first cell of every line that has a number further right."""
    found = []
    for line in lines:
        end = next((place for place, one in enumerate(line) if place and one.first), len(line))
        if any(_NUMBER.fullmatch(_BEHIND.sub("", _plain(one.text))) for one in line[end:]):
            found.append(" ".join(one.text for one in line[:end]))
    return found


def _without_ranges(words: Line) -> Line:
    """Without every "3,5 - 5,1" and "< 5", whatever was read as the range of this row."""
    left, place = [], 0
    while place < len(words):
        end = next((end for end in range(min(len(words), place + 4), place, -1)
                    if (found := reading.limits(" ".join(one.text for one in words[place:end])))
                    and not found[2]), None)
        left += [] if end else [words[place]]
        place = end or place + 1
    return left


def _nearest(word: Word, anchors: dict[int, list[tuple[float, float]]]) -> int | None:
    """The column under which a word stands. None if it could be two."""
    def distance(place: tuple[float, float]) -> float:
        left, right = place
        return min(abs(word.left - left), abs(word.right - right),
                   abs(word.left + word.right - left - right) / 2)

    near = sorted((min(map(distance, places)), index) for index, places in anchors.items())
    if len(near) < 2 or near[0][0] * 3 > near[1][0]:
        return None
    return near[0][1]


def _headings(lines: list[Line], columns: dict[int, str]) -> dict[int, list[tuple[float, float]]]:
    """Where the headings of the columns stand, if all of them are in one line."""
    if len(set(map(_plain, columns.values()))) < len(columns) or not all(columns.values()):
        return {}
    for line in lines:
        found = {}
        for index, header in columns.items():
            hits = [(line[start].left, line[end - 1].right) for start, word in enumerate(line)
                    if word.first and (end := _end(line, start, _plain(header), _plain))]
            if len(hits) == 1:
                found[index] = hits
        if len(found) == len(columns):
            return found
    return {}


def _name(row) -> str:
    """As it stands in the row, without the heading that was put in front of it."""
    if row.heading and row.name != row.heading and row.name.startswith(f"{row.heading} "):
        return row.name[len(row.heading) + 1:]
    return row.name


def compare(page, lines: list[Line]) -> Rows:
    """`page` is an extract.Page, after its columns were checked."""
    result = Rows()
    if not lines:
        return result
    names = defaultdict(list)
    for place, row in enumerate(page.rows):
        names[_key(_name(row))].append(place)
    columns = {one.index: one.header for one in page.columns if one.role == "result"}
    anchors = defaultdict(list)
    fitting: list[tuple[int, list, list[Word]]] = []
    for places in names.values():
        rests = [rest for line in lines if (rest := _after_name(
            line, _name(page.rows[places[0]]))) is not None]
        # "Lymphozyten" is not "Lymphozyten absolut": nothing else in the cell of the name.
        alone = [rest for rest in rests if not rest or rest[0].first]
        if len(alone) == len(places):
            rests = alone
        if len(rests) != len(places):
            continue  # not certain which line it is
        for place, rest in zip(places, rests, strict=True):
            row = page.rows[place]
            cells = sorted(row.values, key=lambda one: one.column)
            texts = [one.text for one in cells]
            left = _without(rest, row.range)
            found = _values(left, texts, row.unit) if left and row.unit else None
            left = _without(left, row.unit) if left is not None else None
            found = found or (_values(left, texts) if left is not None else None)
            if found:
                fitting.append((place, cells, found))
                if len(cells) == len(columns):
                    for cell, word in zip(cells, found, strict=True):
                        anchors[cell.column].append((word.left, word.right))
            else:
                _differs(result, place, cells, rest, left, row.unit)
    if len(anchors) < len(columns):
        anchors = _headings(lines, columns)
    for place, cells, found in fitting:
        if len(cells) == len(columns) or not columns:
            result.proven |= {(place, cell.column) for cell in cells}
            continue
        for cell, word in zip(cells, found, strict=True):
            index = _nearest(word, anchors)
            if index == cell.column:
                result.proven.add((place, cell.column))
            elif index is not None:
                result.other[place, cell.column] = Other(column=columns[index])
    count = sum(len(row.values) for row in page.rows)
    result.many = len(result.other) > max(3, count * 0.2)
    return result


def _differs(result: Rows, place: int, cells: list, rest: Line, left: Line | None,
             unit: str) -> None:
    """Another number stands where the value should be."""
    if left is None:
        left = _without_ranges(rest)
        left = _without(left, unit) or left
    numbers = _numbers(left)
    if not numbers or not all(_NUMBER.fullmatch(_plain(one.text)) for one in cells):
        return
    printed = [_plain(one.text) for one in numbers]
    whole = "".join(_plain(one.text) for one in rest)
    if len(printed) == len(cells):
        for cell, number, text in zip(cells, numbers, printed, strict=True):
            if text != _plain(cell.text) and not _same(text, _plain(cell.text)):
                result.other[place, cell.column] = Other(number.text)
        return
    for cell in cells:
        # "1 240" can be one number or two, so it is enough if the signs are there.
        if _plain(cell.text) not in whole:
            result.other[place, cell.column] = Other()


def _same(left: str, right: str) -> bool:
    """4.3 and 4,3: not copied exactly, but no other number."""
    signs = [re.match(r"[<>≤≥]?=?", one)[0] for one in (left, right)]
    numbers = [reading.number(one[len(sign):]) for one, sign in zip(
        (left, right), signs, strict=True)]
    return signs[0] == signs[1] and numbers[0] is not None and numbers[0] == numbers[1]


SLIPPED = """\
The values that you gave for {names} do not stand in the rows or columns of these tests. You \
probably slipped by a row or a column. Find each name in the picture again, and copy only what \
stands in the same row."""


def told(page, rows: Rows) -> str:
    """For the model, if it probably slipped. It does not learn what the text says."""
    if not rows.many:
        return ""
    names = list(dict.fromkeys(page.rows[place].name for place, _column in rows.other))
    return SLIPPED.format(names=", ".join(f'"{one}"' for one in names[:8]))
