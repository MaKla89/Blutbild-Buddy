"""The knowledge in use: the newest package plus what admins of this server changed.

Changes are kept apart from the package, one per entry. They survive a new
package. If the package changed the same entry, the change stays in use until an
admin has decided, see `Entry.conflict`.
"""

import json
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from threading import Lock

from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy.knowledge import checks
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.model import KINDS, Package, Part, dump, number
from blutbild_buddy.models import KnowledgeChange, KnowledgePackage


@cache
def shipped() -> Package:
    text = files("blutbild_buddy.knowledge").joinpath("shipped.json").read_text("utf-8")
    package, faults = checks.read_text(text)
    if package is None or faults:
        raise RuntimeError(f"The knowledge package of this version has faults: {faults[:3]}")
    return package


@dataclass(frozen=True)
class InUse:
    knowledge: Knowledge
    package: Package  # without local changes
    # Changes that no longer fit to the package and are therefore not used.
    unusable: frozenset[tuple[str, str]] = field(default_factory=frozenset)


def base_package(db: Session) -> Package:
    """The loaded package, or the one of this version if that is newer."""
    row = db.get(KnowledgePackage, 1)
    if row is None:
        return shipped()
    if number(row.version) < number(shipped().version):
        return shipped()
    package, _faults = checks.read(row.content)
    return package or shipped()


def find(package: Package, kind: str, entry_id: str) -> Part | None:
    return next((one for one in getattr(package, kind) if one.id == entry_id), None)


def with_entry(package: Package, kind: str, entry: Part) -> Package:
    old = getattr(package, kind)
    if any(one.id == entry.id for one in old):
        new = [entry if one.id == entry.id else one for one in old]
    else:
        new = [*old, entry]
    return package.model_copy(update={kind: new})


def without_entry(package: Package, kind: str, entry_id: str) -> Package:
    rest = [one for one in getattr(package, kind) if one.id != entry_id]
    return package.model_copy(update={kind: rest})


def combine(package: Package, changes: list[KnowledgeChange]) -> InUse:
    """Use every change that fits. One that does not must not stop the others."""
    result, unusable, local = package, set(), set()

    def parsed(change):
        return KINDS[change.kind].model_validate(change.content)

    everything = package
    for change in changes:
        everything = with_entry(everything, change.kind, parsed(change))
    if changes and not checks.check(everything):
        result = everything
        local = {(change.kind, change.entry_id) for change in changes}
    else:
        for change in changes:
            trial = with_entry(result, change.kind, parsed(change))
            key = (change.kind, change.entry_id)
            if checks.check(trial):
                unusable.add(key)
            else:
                result = trial
                local.add(key)
    own_ranges = frozenset(
        entry_id for kind, entry_id in local if kind == "markers"
        and find(result, kind, entry_id).ranges
        != getattr(find(package, kind, entry_id), "ranges", None))
    return InUse(Knowledge(result, own_ranges), package, frozenset(unusable))


def all_changes(db: Session) -> list[KnowledgeChange]:
    return list(db.scalars(select(KnowledgeChange).order_by(KnowledgeChange.changed_at)))


class Store:
    """Keeps the prepared knowledge until something changes.

    The key is read from the database each time, so that the server and the
    background worker always agree.
    """

    def __init__(self):
        self._lock = Lock()
        self._key: tuple | None = None
        self._current: InUse | None = None

    def key(self, db: Session) -> tuple:
        loaded = db.execute(select(KnowledgePackage.loaded_at)).scalar()
        changes = db.execute(select(KnowledgeChange.id, KnowledgeChange.changed_at)
                             .order_by(KnowledgeChange.id)).all()
        return (shipped().version, loaded, *map(tuple, changes))

    def in_use(self, db: Session) -> InUse:
        key = self.key(db)
        with self._lock:
            if key != self._key or self._current is None:
                self._current = combine(base_package(db), all_changes(db))
                self._key = key
            return self._current

    def knowledge(self, db: Session) -> Knowledge:
        return self.in_use(db).knowledge


@dataclass(frozen=True)
class Difference:
    kind: str
    entry_id: str
    change: str  # added, removed, changed
    fields: tuple[str, ...] = ()


def differences(old: Package, new: Package) -> list[Difference]:
    found = []
    for kind in ("units", "words", *KINDS):
        before = {one.id: dump(one) for one in getattr(old, kind)}
        after = {one.id: dump(one) for one in getattr(new, kind)}
        for entry_id in before.keys() | after.keys():
            left, right = before.get(entry_id), after.get(entry_id)
            if left == right:
                continue
            if left is None or right is None:
                found.append(Difference(kind, entry_id, "removed" if right is None else "added"))
                continue
            names = left.keys() | right.keys()
            changed = sorted(name for name in names if left.get(name) != right.get(name))
            found.append(Difference(kind, entry_id, "changed", tuple(changed)))
    return sorted(found, key=lambda one: (one.kind, one.entry_id))


def as_file(package: Package) -> str:
    return json.dumps(dump(package), ensure_ascii=False, indent=1)
