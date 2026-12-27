"""Saving, downloading, adding and restoring backups in the interface."""

import json
import os
import sqlite3
import threading
import time
import zipfile

import pytest
from alembic import command
from conftest import PASSWORD, Home, ok, refused
from sqlalchemy.exc import OperationalError

from blutbild_buddy import backup, db, samples
from blutbild_buddy.config import Folder
from blutbild_buddy.maintenance import Door, Maintenance

BASE = "/api/admin/backups"
MINE = {"password": PASSWORD}


def finish(home):
    home.app.state.maintenance.wait()
    return home.app.state.maintenance.job


def saved(home, admin):
    ok(admin.post(BASE))
    assert finish(home) == {"kind": "backup", "state": "done", "error": None}
    return ok(admin.get(BASE))["backups"][0]


def person(client, name="Alex Sample"):
    return ok(client.post("/api/people", json={"name": name}))["id"]


def names(client):
    return {one["name"] for one in ok(client.get("/api/people"))}


def actions(client):
    return [one["action"] for one in ok(client.get("/api/admin/activity"))["entries"]]


def test_save_and_restore_while_the_app_is_running(home, admin):
    olga = home.join(admin, "Olga")
    base = f"/api/people/{person(olga)}/reports"
    report = ok(olga.post(base, content=samples.pdf(samples.SHORT)))["id"]
    home.work()
    one = saved(home, admin)
    assert (one["kind"], one["reports"], one["usable"]) == ("backup", True, True)
    assert one["size"] > 1000

    person(olga, "Second Sample")
    ok(olga.delete(f"{base}/{report}"))
    ok(admin.post(f"{BASE}/{one['name']}/restore", json=MINE))
    assert finish(home) == {"kind": "restore", "state": "done", "error": None}

    # Everybody has to sign in again, and finds the state of that time.
    for client in (admin, olga):
        refused(client.get("/api/me"), 401, "signed_out")
    olga, admin = home.sign_in("Olga"), home.sign_in("Admin")
    assert names(olga) == {"Alex Sample"}
    assert olga.get(f"{base}/{report}/file").content == samples.pdf(samples.SHORT)
    assert actions(admin)[0] == "backup_restored"

    # The state before was saved, and is the way back.
    before = ok(admin.get(BASE))["backups"][0]
    assert before["kind"] == "before-restore"
    ok(admin.post(f"{BASE}/{before['name']}/restore", json=MINE))
    assert finish(home)["state"] == "done"
    assert names(home.sign_in("Olga")) == {"Alex Sample", "Second Sample"}
    assert not list(home.folder.root.glob(".*-*"))


def test_work_goes_on_after_a_restore(home, admin):
    alex = person(admin)
    one = saved(home, admin)
    ok(admin.post(f"{BASE}/{one['name']}/restore", json=MINE))
    finish(home)
    admin = home.sign_in("Admin")
    base = f"/api/people/{alex}/reports"
    report = ok(admin.post(base, content=samples.pdf(samples.SHORT)))["id"]
    home.work()
    assert ok(admin.get(f"{base}/{report}"))["pages"] == 1


def test_a_file_moves_to_another_computer(home, admin, tmp_path):
    person(admin)
    one = saved(home, admin)
    ticket = ok(admin.post(f"{BASE}/{one['name']}/download", json=MINE))["ticket"]
    answer = admin.get(f"{BASE}/{one['name']}/file", params={"ticket": ticket})
    assert answer.status_code == 200
    assert answer.headers["content-disposition"] == f'attachment; filename="{one["name"]}"'
    assert answer.headers["cache-control"] == "no-store"
    assert "backup_downloaded" in actions(admin)

    folder = Folder(tmp_path / "other")
    folder.prepare()
    other = Home(folder)
    new = other.set_up("Somebody")
    name = ok(new.post(f"{BASE}/upload", content=answer.content))["name"]
    shown = ok(new.get(BASE))["backups"]
    assert [(row["name"], row["kind"]) for row in shown] == [(name, "uploaded")]
    # The time of the backup, not of the upload.
    assert shown[0]["created"] == one["created"]
    ok(new.post(f"{BASE}/{name}/restore", json=MINE))
    assert finish(other)["state"] == "done"
    assert names(other.sign_in("Admin")) == {"Alex Sample"}
    refused(other.browser().post("/api/sign-in", json={"name": "Somebody", "password": PASSWORD}),
            400, "sign_in_wrong")
    other.app.state.database.close()


def test_reading_and_using_a_backup_needs_the_password(home, admin):
    name = saved(home, admin)["name"]
    for what in ("download", "restore"):
        refused(admin.post(f"{BASE}/{name}/{what}", json={"password": "wrong-password"}),
                400, "password_wrong")
    ticket = ok(admin.post(f"{BASE}/{name}/download", json=MINE))["ticket"]
    other = home.join(admin, "Second", is_admin=True)
    for client, given in ((admin, ""), (admin, "invented"), (other, ticket)):
        refused(client.get(f"{BASE}/{name}/file", params={"ticket": given}), 404, "not_found")
    home.app.state.maintenance._tickets[ticket] = (*home.app.state.maintenance._tickets[
        ticket][:2], time.monotonic() - 1)
    refused(admin.get(f"{BASE}/{name}/file", params={"ticket": ticket}), 404, "not_found")
    assert finish(home)["kind"] == "backup"


def test_only_files_of_the_folder(home, admin):
    saved(home, admin)
    (home.folder.root / "outside.zip").write_bytes(b"secret")
    os.symlink(home.folder.root / "outside.zip", home.folder.backups / "link.zip")
    (home.folder.backups / "own words.zip").write_bytes(b"no zip")
    shown = ok(admin.get(BASE))["backups"]
    assert {one["name"]: one["usable"] for one in shown if one["kind"] == "uploaded"} == {
        "own words.zip": False}
    for name in ("link.zip", "..%2Foutside.zip", "%2e%2e%2foutside.zip", "none.zip"):
        refused(admin.delete(f"{BASE}/{name}"), 404, "not_found")
        refused(admin.post(f"{BASE}/{name}/download", json=MINE), 404, "not_found")
    ok(admin.delete(f"{BASE}/own words.zip"))
    assert (home.folder.root / "outside.zip").exists()
    assert len(ok(admin.get(BASE))["backups"]) == 1
    assert actions(admin)[0] == "backup_deleted"


def test_uploads_are_for_admins_and_backups_only(home, admin):
    refused(admin.post(f"{BASE}/upload", content=b"no zip"), 422, "backup_unknown")
    # Nobody else can fill the disk: for them the limit of normal requests counts.
    olga = home.join(admin, "Olga")
    refused(olga.post(f"{BASE}/upload", content=b"x" * 100_000), 413, "too_large")
    refused(olga.post(f"{BASE}/upload", content=b"x"), 404, "not_found")
    assert ok(admin.get(BASE))["backups"] == []


def rewrite(source, target, change):
    """The same backup with other contents."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for name in old.namelist():
            new.writestr(name, change(name, old.read(name)))


@pytest.mark.parametrize(("damage", "code"), [
    ("content", "backup_broken"), ("newer", "backup_newer"), ("disk", "disk_full"),
    ("migration", "failed"), ("swap", "failed")])
def test_a_failed_restore_changes_nothing(home, admin, tmp_path, monkeypatch, damage, code):
    alex = person(admin)
    base = f"/api/people/{alex}/reports"
    report = ok(admin.post(base, content=samples.pdf(samples.SHORT)))["id"]
    name = saved(home, admin)["name"]
    file = home.folder.backups / name
    person(admin, "Second Sample")
    if damage == "content":
        rewrite(file, tmp_path / "new.zip",
                lambda name, data: data[:-9] if name.endswith(".db") else data)
        os.replace(tmp_path / "new.zip", file)
    elif damage == "newer":
        monkeypatch.setattr(db, "known_revisions", lambda: ["0000"])
    elif damage == "disk":
        monkeypatch.setattr(backup.shutil, "disk_usage",
                            lambda _place: type("Usage", (), {"free": 10}))
    elif damage == "migration":
        real = db.known_revisions()
        monkeypatch.setattr(db, "known_revisions", lambda: ["9999", *real])
        monkeypatch.setattr(db, "migrate", lambda _file: 1 / 0)
    else:
        def fails(source, target):
            if str(target).endswith("blutbild.db"):
                raise OSError(5, "invented")
            return replace(source, target)
        replace = os.replace
        monkeypatch.setattr(backup.os, "replace", fails)
    ok(admin.post(f"{BASE}/{name}/restore", json=MINE))
    assert finish(home) == {"kind": "restore", "state": "failed", "error": code}
    # Still signed in, and everything is there.
    assert names(admin) == {"Alex Sample", "Second Sample"}
    assert admin.get(f"{base}/{report}/file").content == samples.pdf(samples.SHORT)
    assert not list(home.folder.root.glob(".*-*"))


def test_nobody_is_inside_during_a_restore(home, admin, monkeypatch):
    name = saved(home, admin)["name"]
    inside, go = threading.Event(), threading.Event()
    real = backup.restore

    def slow(*args):
        inside.set()
        assert go.wait(10)
        return real(*args)

    monkeypatch.setattr(backup, "restore", slow)
    ok(admin.post(f"{BASE}/{name}/restore", json=MINE))
    assert inside.wait(10)
    try:
        for path in ("/api/me", "/api/health", BASE):
            refused(admin.get(path), 503, "restoring")
        assert admin.get("/settings/backup").status_code != 404
        refused(admin.post(BASE), 503, "restoring")
    finally:
        go.set()
    assert finish(home)["state"] == "done"
    refused(admin.get("/api/me"), 401, "signed_out")


def test_a_restore_does_not_cut_off_others(home, admin, monkeypatch):
    name = saved(home, admin)["name"]
    monkeypatch.setattr(Maintenance, "WAIT", 0.2)
    door = home.app.state.maintenance.door
    assert door.enter()  # somebody is still sending a file
    ok(admin.post(f"{BASE}/{name}/restore", json=MINE))
    assert finish(home)["error"] == "restore_busy"
    door.leave()
    ok(admin.get("/api/me"))


def test_a_database_in_use_is_not_replaced(home, admin):
    name = saved(home, admin)["name"]
    other = sqlite3.connect(home.folder.database, isolation_level=None)
    other.execute("BEGIN")
    other.execute("SELECT count(*) FROM accounts").fetchone()
    ok(admin.post(f"{BASE}/{name}/restore", json=MINE))
    assert finish(home)["state"] == "failed"
    other.close()
    ok(admin.get("/api/me"))


def test_one_job_at_a_time(home, admin, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(backup, "create", lambda _folder: go.wait(10))
    ok(admin.post(BASE))
    refused(admin.post(BASE), 409, "already_running")
    assert ok(admin.get(BASE))["job"]["state"] == "running"
    go.set()
    assert finish(home)["state"] == "done"


def test_door():
    door = Door()
    assert door.enter() and not door.close(0.01)
    assert door.enter()  # it opened again
    door.leave()
    threading.Timer(0.1, door.leave).start()
    assert door.close(5) and not door.enter()
    door.open()
    assert door.enter()


def test_backup_of_an_old_version_is_upgraded(folder, tmp_path):
    old = Folder(tmp_path / "old")
    old.prepare()
    first = db.known_revisions()[-1]
    command.upgrade(db._alembic(old.database), first)
    file = backup.create(old)
    db.upgrade(folder)
    backup.restore(folder, file)
    assert db.current_revision(folder.database) == db.known_revisions()[0]
    assert not list(folder.root.glob("*.db-*"))


def test_leftovers_are_removed_at_the_start(folder):
    folder.backups.mkdir()
    left = [folder.root / ".restore-old", folder.root / ".backup-new",
            folder.backups / "one.zip.part", folder.backups / "one.zip"]
    for one in left[:2]:
        one.mkdir()
    for one in left[2:]:
        one.write_bytes(b"x")
    for one in (left[0], left[2], left[3]):
        os.utime(one, (0, 0))
    backup.tidy(folder)
    assert [one.exists() for one in left] == [False, True, False, True]


def test_a_backup_tells_nothing_about_its_contents(home, admin):
    person(admin)
    saved(home, admin)
    assert "Sample" not in json.dumps(ok(admin.get(BASE)))


def test_an_unreadable_file_does_not_hide_the_others(home, admin):
    good = saved(home, admin)["name"]
    data = (home.folder.backups / good).read_bytes()
    with zipfile.ZipFile(home.folder.backups / good) as archive:
        entry = archive.getinfo(backup.MANIFEST)
    # The mark for "encrypted", in the entry itself and in the list at the end.
    locked = bytearray(data)
    locked[entry.header_offset + 6] |= 1
    locked[data.rindex(b"PK\x01\x02") + 8] |= 1
    # And a kind of compression that nobody knows.
    odd = bytearray(data)
    for place in (entry.header_offset + 8, data.rindex(b"PK\x01\x02") + 10):
        odd[place] = 77
    for name, content in (("locked.zip", locked), ("odd.zip", odd)):
        (home.folder.backups / name).write_bytes(content)
        refused(admin.post(f"{BASE}/upload", content=bytes(content)), 422, "backup_unknown")
    (home.folder.backups / os.fsdecode(b"gr\xfc\xdfe.zip")).write_bytes(data)
    shown = {one["name"]: one["usable"] for one in ok(admin.get(BASE))["backups"]}
    assert shown == {good: True, "locked.zip": False, "odd.zip": False}
    ok(admin.post(f"{BASE}/locked.zip/restore", json=MINE))
    assert finish(home)["error"] == "backup_broken"
    ok(admin.delete(f"{BASE}/locked.zip"))


def test_what_is_done_is_not_called_failed(home, admin, monkeypatch, caplog):
    def fails(*_args, **_more):
        raise OperationalError("INSERT", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr("blutbild_buddy.maintenance.activity", type("Log", (), {"record": fails}))
    # Adding a person writes to the log as well, so only the entries of the backups fail.
    name = saved(home, admin)["name"]
    # Reading everybody's results is only possible with an entry in the log.
    refused(admin.post(f"{BASE}/{name}/download", json=MINE), 503, "busy")
    data = (home.folder.backups / name).read_bytes()
    added = ok(admin.post(f"{BASE}/upload", content=data))["name"]
    ok(admin.delete(f"{BASE}/{added}"))
    person(admin)
    ok(admin.post(f"{BASE}/{name}/restore", json=MINE))
    assert finish(home) == {"kind": "restore", "state": "done", "error": None}
    assert names(home.sign_in("Admin")) == set()
    assert "OperationalError" in caplog.text


def test_leftovers_never_stop_the_start(folder, monkeypatch):
    (folder.root / ".restore-old").write_bytes(b"x")
    os.utime(folder.root / ".restore-old", (0, 0))

    def fails(*_args, **_more):
        raise PermissionError(13, "invented")

    monkeypatch.setattr(backup.Path, "unlink", fails)
    backup.tidy(folder)
