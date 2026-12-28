"""The enlarged part of a page for the AI review. No cutout is better than a wrong one."""

import dataclasses
import io

import pypdfium2 as pdfium
import pytest
from PIL import Image

from blutbild_buddy import cutout, samples
from blutbild_buddy.aireview import Spot

HEADINGS = ("Ergebnis", "Referenzbereich")
REMARKS = ["Leichte Fettleber.", "Wir empfehlen eine Kontrolle in sechs Monaten."]


@pytest.fixture
def file(tmp_path):
    def make(sample=samples.BLOOD):
        path = tmp_path / "report.pdf"
        path.write_bytes(samples.pdf(sample))
        return path
    return make


def lines(file, spot):
    """(heading, texts of the rows) that the cutout shows, without spaces."""
    with pdfium.PdfDocument(file) as document:
        every = cutout._lines(document[0])
    first, last = (cutout._sentence if spot.sentence else cutout._row)(every, spot)
    heading = cutout._heading(every[:first], spot)
    return heading and heading.cells, [one.cells for one in every[first:last]]


def test_a_row_with_its_neighbours_and_the_headings(file):
    heading, rows = lines(file(), Spot("Kalium", headings=HEADINGS))
    assert heading == ["untersuchung", "ergebnis", "einheit", "referenzbereich"]
    assert [one[0] for one in rows] == [
        "klinischechemie", "natrium", "kalium", "kreatinin", "egfr(ckdepi)"]
    with Image.open(io.BytesIO(cutout.cut(file(), 1, Spot("Kalium", headings=HEADINGS)))) as one:
        assert one.width > 2000 and one.height < 800


@pytest.mark.parametrize("spot", [
    Spot("Kali"),  # only a part of the name
    Spot("Kalium", count=2),  # the model has read more rows than there are
    Spot("Unknown"), Spot(""), Spot("Not there", sentence=True)])
def test_no_cutout_if_the_place_is_not_certain(file, spot):
    assert cutout.cut(file(), 1, spot) is None


def test_the_second_row_with_the_same_name(file):
    row = ("Kalium", ["5,0"], "3,5 - 5,1", "mmol/l")
    page = dataclasses.replace(samples.BLOOD, rows=[*samples.BLOOD.rows, row])
    _heading, rows = lines(file(page), Spot("Kalium", 1, 2, HEADINGS))
    assert "5,0" in rows[2] and rows[2][0] == "kalium"
    assert cutout.cut(file(page), 1, Spot("Kalium")) is None


def test_a_sentence(file):
    page = dataclasses.replace(samples.BLOOD, remarks=REMARKS)
    spot = Spot("Wir empfehlen", sentence=True, length=40)
    heading, rows = lines(file(page), spot)
    assert heading is None and "wirempfehleneinekontrolleinsechsmonaten" in sum(rows, [])
    assert len(rows) <= 5
    assert cutout.cut(file(page), 1, spot)


def test_pages_that_do_not_start_at_zero_or_are_turned(file, tmp_path):
    spot, changed = Spot("Kalium", headings=HEADINGS), tmp_path / "changed.pdf"
    usual = Image.open(io.BytesIO(cutout.cut(file(), 1, spot)))
    with pdfium.PdfDocument(file()) as document:
        document[0].set_mediabox(-30, -40, 565, 802)
        document.save(changed)
    moved = Image.open(io.BytesIO(cutout.cut(changed, 1, spot)))
    assert moved.height == usual.height and abs(moved.width - usual.width) <= 1

    def dark(image):
        return image.convert("L").point(lambda one: 255 * (one < 128)).getbbox()
    assert all(abs(one - other) < 4 for one, other in zip(dark(moved), dark(usual), strict=True))
    with pdfium.PdfDocument(file()) as document:
        document[0].set_rotation(90)
        document.save(changed)
    assert cutout.cut(changed, 1, spot) is None


def test_a_photo_or_a_damaged_file(tmp_path):
    file = tmp_path / "file"
    file.write_bytes(b"no pdf")
    assert cutout.cut(file, 1, Spot("Kalium")) is None
