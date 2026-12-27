"""Measured values or reference ranges? Fixed rules look at what the model said about a table.

The model says what each column holds. What stands in a column often proves it: nobody
measures "3.5 - 5.1", and a column that repeats the limits of the range is no sample.
What is proven is put right. What is only likely becomes one question for the column.
"""

import re

from blutbild_buddy import reading
from blutbild_buddy.extract import Cell, Column, Page, Row

_REFERENCE = re.compile(
    r"referen|r[ée]f[ée]ren|riferiment|rujuk|\br[ée]f\b|\bnorm(al)?(e[nrs]?|a|y|wert\w*|bereich\w*)?\b"
    r"|richtwert|sollwert|zielwert|zielbereich|grenzwert|\brange\b|\blimits?\b|\brango\b"
    r"|intervall|zakres|норм|референ", re.IGNORECASE)
_LOWER = re.compile(r"(von|from|min\.?|low(er)?|unter(e|er)?|de|da|od)"
                    r"|.*(untergrenze|untere[rn]? grenz\w*|lower limit|low limit).*", re.IGNORECASE)
_UPPER = re.compile(r"(bis|to|max\.?|high|upper|ober(e|er)?|à|a|do)"
                    r"|.*(obergrenze|obere[rn]? grenz\w*|upper limit|high limit).*", re.IGNORECASE)


def _plain(text: str) -> str:
    return re.sub(r"\s", "", text)


def _number(text: str) -> float | None:
    """A number without a sign: what a measurement looks like."""
    return reading.number(text) if re.fullmatch(r"\s*-?[\d.,\s]*\d\s*", text) else None


def _limits(text: str) -> tuple[float | None, float | None] | None:
    found = reading.limits(text)
    return found[:2] if found else None


def _is_span(text: str) -> bool:
    """ "3.5 - 5.1". A measurement never looks like this, except for counted cells in urine."""
    found = _limits(text)
    return bool(found) and None not in found


def _is_bound(text: str) -> bool:
    """ "<200" can be a range or a measurement."""
    found = _limits(text)
    return bool(found) and None in found


def _most(part: int, whole: int) -> bool:
    return whole > 0 and part * 2 > whole


class _Table:
    def __init__(self, page: Page):
        self.columns = {one.index: one for one in page.columns}
        self.rows = [(row, {cell.column: cell.text for cell in row.values}) for row in page.rows]
        self.doubtful: list[int] = []

    def results(self) -> list[int]:
        used = {index for _row, cells in self.rows for index in cells}
        return [index for index, one in sorted(self.columns.items())
                if one.role == "result" and index in used]

    def cells(self, index: int) -> list[tuple[Row, dict, str]]:
        return [(row, cells, cells[index]) for row, cells in self.rows if index in cells]

    def role(self, index: int, role: str) -> None:
        self.columns[index] = self.columns[index].model_copy(update={"role": role})

    def page(self, page: Page) -> Page:
        rows = [row.model_copy(update={"values": [Cell(column=index, text=text)
                                                  for index, text in sorted(cells.items())]})
                for row, cells in self.rows]
        return page.model_copy(update={
            "columns": [self.columns[index] for index in sorted(self.columns)],
            "rows": [row for row in rows if row.values], "doubtful": self.doubtful})

    # The rules

    def ranges_are_measurements(self) -> None:
        """The column called "range" holds plain numbers: it was mixed up with a sample."""
        ranges = [row.range for row, _cells in self.rows if row.range]
        numbers = sum(_number(one) is not None for one in ranges)
        if len(ranges) < 2 or not _most(numbers, len(ranges)):
            return
        index = next((one.index for one in self.columns.values() if one.role == "range"), None)
        header = self.columns[index].header if index is not None else ""
        swapped = any(self._holds_ranges(one) for one in self.results())
        if not swapped and (_REFERENCE.search(header) or reading.day(header) is None):
            return  # perhaps one limit without a sign. The review asks about these ranges.
        if index is None:
            index = max(self.columns, default=0) + 1
            self.columns[index] = Column(index=index, role="result")
        self.role(index, "result")
        for place, (row, cells) in enumerate(self.rows):
            if _number(row.range) is not None:
                cells[index] = row.range
                self.rows[place] = row.model_copy(update={"range": ""}), cells

    def _holds_ranges(self, index: int) -> bool:
        found = self.cells(index)
        spans = sum(_is_span(text) for *_rest, text in found)
        limits = spans + sum(_is_bound(text) for *_rest, text in found)
        # Counted cells in urine are printed as "0-5" and have a range beside them.
        free = sum(not row.range or _plain(row.range) == _plain(text)
                   or _number(row.range) is not None for row, _cells, text in found)
        if not _most(free, len(found)):
            return False
        if _REFERENCE.search(self.columns[index].header):
            return _most(limits, len(found))
        same = sum(_plain(row.range) == _plain(text) for row, _cells, text in found)
        # "<0.35" can be the result and the range of every row, for example of allergy tests.
        return len(found) > 1 and (_most(spans, len(found)) or spans and limits == len(found)
                                   or limits == same == len(found)
                                   and _most(self._numbers_beside(index), len(found)))

    def _numbers_beside(self, index: int) -> int:
        """Rows with a number in another column of results."""
        return sum(any(_number(text) is not None for key, text in cells.items() if key != index)
                   for _row, cells, _text in self.cells(index))

    def ranges_among_the_samples(self) -> None:
        for index in self.results():
            if self._holds_ranges(index):
                self._to_ranges(index)

    def _to_ranges(self, index: int) -> None:
        for place, (row, cells) in enumerate(self.rows):
            text = cells.pop(index, "")
            if text and not row.range:
                self.rows[place] = row.model_copy(update={"range": text}), cells
        taken = any(one.role == "range" for one in self.columns.values())
        self.role(index, "other" if taken else "range")

    def limits_in_two_columns(self) -> None:
        """ "from" and "to" beside each other."""
        for low, high in zip(self.results(), self.results()[1:], strict=False):
            heads = [self.columns[one].header.strip() for one in (low, high)]
            if not (_LOWER.fullmatch(heads[0]) and _UPPER.fullmatch(heads[1])):
                continue
            for place, (row, cells) in enumerate(self.rows):
                ends = [cells.pop(one, "") for one in (low, high)]
                if not row.range and any(ends):
                    text = " - ".join(ends) if all(ends) else (
                        f"> {ends[0]}" if ends[0] else f"< {ends[1]}")
                    self.rows[place] = row.model_copy(update={"range": text}), cells
            self.role(low, "other")
            self.role(high, "other")
            return

    def repeated_limits(self) -> None:
        """A column whose numbers are the limits of the range beside them. 0 proves nothing."""
        for index in self.results():
            found = [(limits, value) for row, _cells, text in self.cells(index)
                     if (limits := _limits(row.range)) and (value := _number(text))]
            if len(found) >= 3 and len(self.results()) > 1 and any(
                    sum(limits[side] == value for limits, value in found) >= 0.8 * len(found)
                    for side in (0, 1)):
                for _row, cells in self.rows:
                    cells.pop(index, None)
                self.role(index, "other")

    def single_rows(self) -> None:
        """Rows in which the model slipped by one column."""
        for place, (row, cells) in enumerate(self.rows):
            for index, text in list(cells.items()):
                others = [one for key, one in cells.items() if key != index]
                if not _is_span(text) or not any(_number(one) is not None for one in others):
                    continue
                if not row.range or _plain(row.range) == _plain(text):
                    del cells[index]
                    row = row.model_copy(update={"range": text})
                    self.rows[place] = row, cells
            if len(cells) == 1 and _number(row.range) is not None:
                [(index, text)] = cells.items()
                if _is_span(text):
                    # Both are there, but in each other's place. A person has a look.
                    cells[index] = row.range
                    self.rows[place] = row.model_copy(
                        update={"range": text, "unsure": True}), cells

    def doubts(self) -> None:
        """The heading says reference, or every value has a sign, and nothing proves it."""
        results = self.results()
        if len(results) < 2:
            return
        for index in results:
            found = self.cells(index)
            others = self._numbers_beside(index)
            signs = sum(_is_bound(text) for *_rest, text in found)
            free = sum(not row.range for row, *_rest in found)
            if _REFERENCE.search(self.columns[index].header) or (
                    len(found) > 2 and signs == free == len(found) and _most(others, len(found))):
                self.doubtful.append(index)


def check(page: Page) -> Page:
    """The same page with columns that hold what they say."""
    table = _Table(page)
    table.ranges_are_measurements()
    table.ranges_among_the_samples()
    table.limits_in_two_columns()
    table.repeated_limits()
    table.single_rows()
    table.doubts()
    return table.page(page)
