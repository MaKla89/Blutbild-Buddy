"""Turns an uploaded file into one picture and the text of each page.

Only the background worker imports this, because the libraries need memory.
"""

import io
import warnings
from collections.abc import Iterator
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdfium2 import raw

DPI = 200
LONGEST = 2400  # pixels; more costs time and context of the model, but shows no more
SMALL = 1200  # pixels, to see what kind of page it is
CLOSER = 1.15  # times as large, for the AI review
CLOSEST = 1.35  # for the second look in the check of saved values: again another picture
QUALITY = 85
MOST_PAGES = 60
MOST_BYTES = 110_000_000  # of an opened picture. A coloured A4 scan with 600 DPI fits
Image.MAX_IMAGE_PIXELS = 220_000_000  # normal photos are opened at a smaller size right away


class FileProblem(Exception):
    """`code` is translated by the interface."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _shrink(image: Image.Image, longest: int = LONGEST) -> None:
    if max(image.size) > longest:
        image.thumbnail((longest, longest), Image.Resampling.LANCZOS)


def _photo(image: Image.Image, longest: int = LONGEST) -> bytes:
    """Phones make photos that would need more memory than a small NAS can give."""
    progressive = bool(image.info.get("progressive"))
    if image.format == "JPEG" and not progressive:
        image.draft("RGB", (longest, longest))
    # Progressive ones are kept a second time while they are opened.
    if image.width * image.height * len(image.getbands()) * (1 + progressive) > MOST_BYTES:
        raise FileProblem("picture_too_large")
    _shrink(image, longest)
    return _jpeg(ImageOps.exif_transpose(image), longest)


def _jpeg(image: Image.Image, longest: int = LONGEST) -> bytes:
    _shrink(image, longest)
    stream = io.BytesIO()
    # Without the metadata, where a phone notes the place and time of a photo.
    image.convert("RGB").save(stream, "JPEG", quality=QUALITY)
    return stream.getvalue()


def second_look(jpeg: bytes) -> bytes:
    """The same page in another size and place, for the second of two readings.

    A model sees a picture in small squares. If they fall on other parts of the digits, a
    misread one is less likely to be misread in the same way again.
    """
    with Image.open(io.BytesIO(jpeg)) as image:
        scale = 0.85 if max(image.size) > 1800 else 1.2  # small ones must stay readable
        return _jpeg(_moved(image, scale))


def small_look(jpeg: bytes) -> bytes:
    """Enough to see what kind of page it is, and much less work for the model."""
    with Image.open(io.BytesIO(jpeg)) as image:
        return _photo(image, SMALL)


def _moved(image: Image.Image, scale: float) -> Image.Image:
    width, height = (round(side * scale) for side in image.size)
    paper = Image.new("RGB", (width + width // 25, height + height // 40), "white")
    paper.paste(image.resize((width, height), Image.Resampling.LANCZOS),
                (width // 25, height // 40))
    return paper


def closer_look(file: Path, kind: str, number: int, jpeg: bytes,
                times: float = CLOSER) -> bytes:
    """A page for the AI review: made from the original again, larger than at the first reading.
    It is moved a little as well, see `second_look`. `jpeg` is the page of the first reading."""
    with Image.open(io.BytesIO(jpeg)) as first:
        longest = round(max(first.size) * times)
    try:
        if kind == "pdf":
            with pdfium.PdfDocument(file) as document:
                page = document[number - 1]
                bitmap = page.render(scale=longest / (max(page.get_size()) or 1))
                image = bitmap.to_pil().convert("RGB")
                bitmap.close()
        else:
            with Image.open(file) as original:
                image = Image.open(io.BytesIO(_photo(original, longest)))
    except (pdfium.PdfiumError, FileProblem, OSError, ValueError):
        return second_look(jpeg)  # the first reading could open it, so this is rare
    # A small photo has nothing more to show, but the squares fall on other places.
    return _jpeg(_moved(image, longest / max(image.size)), 2 * LONGEST)


def _scale(page) -> float:
    """Normally 200 DPI. Some scanners write tiny pages around large pictures."""
    longest = max(page.get_size()) or 1
    scale = DPI / 72
    if longest * scale < 1500:
        for picture in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
            left, bottom, right, top = picture.get_bounds()
            width, height = picture.get_px_size()
            if right > left and top > bottom:
                scale = max(scale, min(width / (right - left), height / (top - bottom)))
    return min(scale, LONGEST / longest)


def _is_scan(page) -> bool:
    """Pictures cover most of the page. A text in it was then guessed by the scanner."""
    width, height = page.get_size()
    covered = 0
    for picture in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
        left, bottom, right, top = picture.get_bounds()
        covered += (max(0, min(right, width) - max(left, 0))
                    * max(0, min(top, height) - max(bottom, 0)))
    return covered > width * height * 0.6


def read(file: Path, kind: str) -> Iterator[tuple[int, int, bytes, str]]:
    """(page, number of pages, picture, text), one page after the other."""
    if kind == "pdf":
        yield from _pdf(file)
        return
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(file) as image:
                yield 1, 1, _photo(image), ""
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise FileProblem("picture_too_large") from error
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as error:
        raise FileProblem("file_damaged") from error


def _pdf(file: Path) -> Iterator[tuple[int, int, bytes, str]]:
    try:
        document = pdfium.PdfDocument(file)
    except pdfium.PdfiumError as error:
        locked = getattr(error, "err_code", None) == raw.FPDF_ERR_PASSWORD
        raise FileProblem("file_password" if locked else "file_damaged") from error
    try:
        count = len(document)
        if not count:
            raise FileProblem("file_damaged")
        if count > MOST_PAGES:
            raise FileProblem("too_many_pages")
        for number in range(count):
            page = document[number]
            try:
                bitmap = page.render(scale=_scale(page))
                picture = _jpeg(bitmap.to_pil())
                bitmap.close()
                content = ""
                if not _is_scan(page):
                    text = page.get_textpage()
                    content = text.get_text_bounded()
                    text.close()
                yield number + 1, count, picture, content
            except pdfium.PdfiumError as error:
                raise FileProblem("file_damaged") from error
            finally:
                page.close()
    finally:
        document.close()
