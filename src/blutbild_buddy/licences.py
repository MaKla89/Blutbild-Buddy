"""Licences of the Python parts that the app needs to run."""

import json
import re
from functools import cache
from importlib import metadata
from pathlib import Path

# Licences that allow free commercial use without duties for the app itself.
# The build of the interface reads the same list.
ALLOWED = frozenset(json.loads(
    Path(__file__).with_name("allowed_licences.json").read_text("utf-8")))
_LONG_NAMES = {
    "MIT License": "MIT",
    "Apache Software License": "Apache-2.0",
    "BSD License": "BSD",
    "ISC License (ISCL)": "ISC",
    "Python Software Foundation License": "PSF-2.0",
    # pypdfium2. The parts inside were read by hand: BSD, MIT, Apache, zlib and the like.
    "BSD-3-Clause, Apache-2.0, dependency licenses": "BSD-3-Clause AND Apache-2.0",
}


def is_allowed(expression: str) -> bool:
    """'A OR B' needs one allowed part, 'A AND B' needs all."""
    text = re.sub(r"[()]", " ", expression)
    return any(
        all(part.strip() in ALLOWED for part in re.split(r"\s+AND\s+", choice))
        for choice in re.split(r"\s+OR\s+", text)
    )


def _licence_of(info) -> str:
    declared = info.get("License-Expression")
    if declared:
        return declared
    named = [entry.rsplit(" :: ", 1)[-1] for entry in info.get_all("Classifier") or []
             if entry.startswith("License :: OSI Approved ::")]
    if named:
        return " AND ".join(sorted({_LONG_NAMES.get(name, name) for name in named}))
    line = (info.get("License") or "unknown").splitlines()[0]
    return _LONG_NAMES.get(line, line)


def _needed(name: str, seen: dict) -> None:
    key = re.sub(r"[-_.]+", "-", name).lower()
    if key in seen:
        return
    try:
        part = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return  # only needed on another system
    seen[key] = part
    for line in part.requires or []:
        requirement, _, marker = line.partition(";")
        if "extra" not in marker:
            _needed(re.match(r"[\w.-]+", requirement.strip())[0], seen)


@cache
def python_parts() -> tuple[dict, ...]:
    seen: dict = {}
    _needed("blutbild-buddy", seen)
    seen.pop("blutbild-buddy", None)
    parts = []
    for part in seen.values():
        texts = [file.read_text("utf-8") for file in part.files or []
                 if re.search(r"(^|/)(licen[cs]e|copying|notice)[^/]*$", str(file), re.IGNORECASE)
                 and ".dist-info" in str(file) and file.locate().is_file()]
        parts.append({"name": part.name, "version": part.version,
                      "licence": _licence_of(part.metadata), "text": "\n\n".join(texts)})
    return tuple(parts)
