"""Checks step by step whether a language model can do what the app needs.

Only invented pages are used, so this is safe with every server.
"""

import time
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from blutbild_buddy import efforts, extract, llm, samples

STEPS = ("reach", "sign_in", "model", "answer", "image", "structure", "page")


def picture(one: samples.Sample) -> bytes:
    from blutbild_buddy import pages

    with NamedTemporaryFile(suffix=".pdf") as file:
        file.write(samples.pdf(one))
        file.flush()
        return next(iter(pages.read(Path(file.name), "pdf")))[2]


def _reason(url: str, error: llm.ModelError) -> str:
    host = urlsplit(url).hostname or ""
    if error.code == "unreachable" and (host == "localhost" or host.startswith("127.")) and (
            Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()):
        return "localhost_in_container"
    return error.code


def test(client: llm.Client, areas: list[str], report: Callable[[list[dict]], None],
         writer: Callable[[], llm.Client] | None = None) -> dict:
    """The steps up to the first one that fails.

    `writer`: makes the client for texts, if a level of thinking was chosen for them.
    """
    done: list[dict] = []

    def step(name: str, call) -> bool:
        start = time.monotonic()
        report([*done, {"step": name, "state": "running"}])
        entry = {"step": name, "state": "ok"}
        try:
            entry |= call() or {}
        except llm.ModelError as error:
            entry |= {"state": "failed", "error": _reason(client.url.geturl(), error)}
        entry["seconds"] = round(time.monotonic() - start, 1)
        done.append(entry)
        report(done)
        return entry["state"] == "ok"

    offered: list[str] = []

    def reach():
        # Any answer proves that the computer and the program are there.
        try:
            offered.extend(client.models())
        except llm.Unreachable as error:
            if error.status is None:
                raise
        except llm.ModelError as error:
            if error.code == "bad_certificate":
                raise

    def sign_in():
        try:
            client.models()
        except llm.ModelError as error:
            if error.code == "key_wrong":
                raise

    def model():
        if offered and client.model not in offered:
            # Some programs know more names than they list.
            return {"note": "not_listed"}
        room = client.rooms.get(client.model)
        return {"context": room} if room else None

    def short():
        client.chat("Answer with one word.", "Which organ pumps blood?", max_tokens=2000,
                    thinking=False)

    def image():
        text = client.chat(
            "You read pictures of laboratory reports.",
            [{"type": "text", "text": "Which value is printed for Kalium? Answer with the number."},
             llm.Image(picture(samples.SHORT)).part()], max_tokens=2000, thinking=False)
        if "4,3" not in text and "4.3" not in text:
            raise llm.ModelError("image_misread")

    def structure():
        page = extract.read_page(client, picture(samples.SHORT), areas)
        if not page.rows:
            raise llm.ModelError("answer_invalid")
        return {"note": client.answers}

    def full():
        found = _score(extract.read_page(client, picture(samples.BLOOD), areas), samples.BLOOD)
        if found["values"] < found["total"]:
            return {"note": "some_wrong", "right": found["values"], "total": found["total"]}
        return {"right": found["values"], "total": found["total"]}

    def level():
        writing = writer()
        try:
            writing.chat("Answer with one word.", "Which organ pumps blood?", max_tokens=500,
                         thinking=writing.effort != efforts.NONE)
        except llm.ModelError as error:
            if error.code not in ("answer_cut", "answer_empty"):  # it only thought for long
                raise
        if not writing.takes_effort:
            raise llm.ModelError("level_refused")

    calls = (reach, sign_in, model, short, image, structure, full)
    all_ok = all(step(name, call) for name, call in zip(STEPS, calls, strict=True))
    if all_ok and writer and not step("level", level):
        # Without the level, the app works all the same.
        all_ok = done[-1]["error"] == "level_refused"
    return {"steps": done, "ok": all_ok, "answers": client.answers}


def _score(page: extract.Page, sample: samples.Sample) -> dict:
    """How many values, units and ranges were copied without a mistake."""
    def plain(text: str) -> str:
        return "".join(text.split()).replace("μ", "µ").lower()

    results = [one.index for one in page.columns if one.role == "result"] or [0]
    read = {}
    for row in page.rows:
        for number, cell in enumerate(row.values):
            place = results.index(cell.column) if cell.column in results else number
            read[plain(row.name), place] = (cell.text, row.unit, row.range)
    right = {"values": 0, "units": 0, "ranges": 0}
    wanted = samples.truth(sample)
    for one in wanted:
        value, unit, value_range = read.get((plain(one["name"]), one["column"]), ("", "?", "?"))
        right["values"] += plain(value) == plain(one["value"])
        right["units"] += plain(unit) == plain(one["unit"])
        right["ranges"] += plain(value_range) == plain(one["range"])
    return right | {"total": len(wanted), "invented": max(0, len(read) - len(wanted))}


def compare(client: llm.Client, areas: list[str], check: Callable[[], None]) -> dict:
    """All sample pages with one model."""
    total = {"values": 0, "units": 0, "ranges": 0, "total": 0, "invented": 0}
    start = time.monotonic()
    for sample in samples.ALL:
        check()
        try:
            found = _score(extract.read_page(client, picture(sample), areas), sample)
        except llm.Unreachable:
            raise
        except llm.ModelError as error:
            return total | {"error": error.code, "seconds": round(time.monotonic() - start, 1)}
        total = {name: total[name] + found[name] for name in total}
    return total | {"error": None, "seconds": round(time.monotonic() - start, 1)}
