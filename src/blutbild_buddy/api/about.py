"""The parts this app is made of, with their licences."""

import json
from functools import cache

from fastapi import APIRouter

from blutbild_buddy import licences
from blutbild_buddy.access import CurrentMe
from blutbild_buddy.web_files import WEB

router = APIRouter(prefix="/api")


@cache
def _web_parts() -> tuple:
    file = WEB / "licences.json"
    return tuple(json.loads(file.read_text("utf-8"))) if file.exists() else ()


@router.get("/licences")
def list_licences(me: CurrentMe):
    parts = [*licences.python_parts(), *_web_parts()]
    return sorted(parts, key=lambda part: part["name"].casefold())
