"""Where the saved values of a report stand on its pages, so that a person can compare them.

The text of the PDF is read in a short process of its own, because the library needs memory and
files from outside can be broken. Photos have no text, and the text of a scan is only guessed.
"""

import json
import subprocess
import sys
import threading
from dataclasses import asdict

from blutbild_buddy import aireview, files
from blutbild_buddy.config import Folder
from blutbild_buddy.models import Entry, Report

SECONDS = 60
_one_at_a_time = threading.Lock()  # a small NAS has no memory for several


def find(folder: Folder, report: Report, entries: list[Entry], items: set[str]) -> dict[str, dict]:
    """By the ID of the result or finding. See `cutout.places`."""
    if report.kind != "pdf":
        return {}
    wanted = [(one.item_id, one.page, asdict(aireview.spot_of(report, entries, one)),
               one.printed.get("value", ""))
              for one in entries if one.item_id in items and one.reading and one.page
              and _has_text(folder, report, one.page)]
    if not wanted:
        return {}
    try:
        with _one_at_a_time:
            done = subprocess.run(  # noqa: S603
                [sys.executable, "-m", "blutbild_buddy.cutout",
                 str(files.original(folder, report))],
                input=json.dumps(wanted).encode(), stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=SECONDS, check=False)
        return json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        return {}  # the whole page is shown instead


def _has_text(folder: Folder, report: Report, page: int) -> bool:
    file = files.page_file(folder, report.id, page, "txt")
    return file.is_file() and file.stat().st_size > 0
