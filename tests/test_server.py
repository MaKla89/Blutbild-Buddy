import json
import sqlite3
import subprocess
import sys
import zipfile

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from conftest import PASSWORD, Home, ok, refused
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from blutbild_buddy import (
    backup,
    cli,
    config,
    db,
    doctor,
    licences,
    lock,
    samples,
    security,
    settings,
    web_files,
)
from blutbild_buddy.app import MAX_BODY
from blutbild_buddy.models import Base


def test_migrations_match_the_tables(folder):
    db.upgrade(folder)
    engine = db.make_engine(folder.database)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        assert compare_metadata(context, Base.metadata) == []
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
    engine.dispose()


def test_database_of_a_newer_version_is_refused(folder):
    db.upgrade(folder)
    engine = db.make_engine(folder.database)
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = '9999'")
    engine.dispose()
    with pytest.raises(config.ConfigError, match="newer version"):
        db.upgrade(folder)


def test_security_headers(home):
    for path in ("/", "/api/start", "/api/none"):
        headers = home.browser().get(path).headers
        assert "default-src 'none'" in headers["content-security-policy"]
        assert "unsafe" not in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff"
    assert home.browser().get("/api/start").headers["cache-control"] == "no-store"


def test_errors_are_logged_without_data(home, monkeypatch, caplog):
    def fails(*_args):
        raise ValueError("Alex Sample 5.4 mmol/l")

    monkeypatch.setattr("blutbild_buddy.api.session.has_accounts", fails)
    refused(home.browser().get("/api/start"), 500, "failed")
    assert "ValueError in test_server.py" in caplog.text and "Alex" not in caplog.text


def test_a_locked_database_is_a_refusal(home, monkeypatch, caplog):
    def fails(*_args):
        raise OperationalError("INSERT", {"name": "Alex Sample"},
                               sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr("blutbild_buddy.api.session.has_accounts", fails)
    refused(home.browser().get("/api/start"), 503, "busy")
    with home.app.state.database.read() as db, pytest.raises(OperationalError) as error:
        db.execute(text("SELECT * FROM none WHERE name = :name"), {"name": "Alex Sample"})
    assert "Alex" not in str(error.value)


def test_large_requests_are_refused(home):
    answer = home.browser().post("/api/sign-in", content=b"x" * (MAX_BODY + 1))
    assert answer.status_code == 413


def test_interface_files(tmp_path):
    (tmp_path / "web" / "assets").mkdir(parents=True)
    (tmp_path / "web" / "index.html").write_text("start")
    (tmp_path / "web" / "assets" / "app-1.js").write_text("code")
    (tmp_path / "secret.txt").write_text("secret")
    web = tmp_path / "web"
    assert "immutable" in web_files.serve("assets/app-1.js", web).headers["cache-control"]
    for path in ("", "p/1/overview", "settings/account"):
        assert str(web_files.serve(path, web).path).endswith("index.html")
    for path in ("../secret.txt", "assets/none.js", "/etc/passwd.txt", "%2e%2e/secret.txt", "a\0b"):
        assert web_files.serve(path, web).status_code == 404


def test_only_one_app_per_folder(folder):
    with lock.FolderLock(folder.lock):
        assert lock.is_held(folder.lock)
        with pytest.raises(lock.AlreadyRunning):
            lock.FolderLock(folder.lock).acquire()
        assert cli.main(["--data", str(folder.root), "restore", "some.zip"]) == 1
    assert not lock.is_held(folder.lock)


def test_backup_and_restore(folder, capsys):
    home = Home(folder)
    admin = home.set_up()
    ok(admin.post("/api/people", json={"name": "Alex Sample"}))
    saved = backup.create(folder)  # while the app is running
    ok(admin.post("/api/people", json={"name": "Second Sample"}))
    home.app.state.database.close()

    assert cli.main(["--data", str(folder.root), "restore", str(saved)]) == 0
    home = Home(folder)
    old = {"bb_session": admin.cookies["bb_session"]}
    assert home.browser().get("/api/me", cookies=old).status_code == 401
    names = [one["name"] for one in ok(home.sign_in("Admin").get("/api/people"))]
    assert names == ["Alex Sample"]
    home.app.state.database.close()

    # The state before the restore was kept.
    before = next(folder.backups.glob("*before-restore.zip"))
    backup.restore(folder, before)
    home = Home(folder)
    assert len(ok(home.sign_in("Admin").get("/api/people"))) == 2
    home.app.state.database.close()
    assert not list(folder.root.glob(".*-*"))


def test_backup_moves_to_another_computer(folder, tmp_path):
    home = Home(folder)
    home.set_up()
    saved = backup.create(folder, tmp_path / "copy.zip")
    other = config.Folder(tmp_path / "other")
    other.prepare()
    assert backup.restore(other, saved) is None
    db.upgrade(other)
    Home(other).sign_in("Admin", PASSWORD)


def test_backup_contains_the_reports(folder, tmp_path):
    home = Home(folder)
    admin = home.set_up()
    person = ok(admin.post("/api/people", json={"name": "Alex Sample"}))["id"]
    reports = f"/api/people/{person}/reports"
    report = ok(admin.post(reports, content=samples.pdf(samples.SHORT)))["id"]
    home.work()
    settings.encrypt(folder, "invented-key")
    saved = backup.create(folder, tmp_path / "copy.zip")
    with zipfile.ZipFile(saved) as archive:
        assert "secret.key" not in archive.namelist()
        assert f"reports/{report}/original.pdf" in archive.namelist()
    ok(admin.delete(f"{reports}/{report}"))
    home.app.state.database.close()
    backup.restore(folder, saved)
    home = Home(folder)
    admin = home.sign_in("Admin")
    found = ok(admin.get(reports))[0]
    assert (found["state"], found["error"], found["pages"]) == ("failed", "stopped", 1)
    assert admin.get(f"{reports}/{report}/file").content == samples.pdf(samples.SHORT)
    assert admin.get(f"{reports}/{report}/pages/1").status_code == 200
    home.app.state.database.close()


@pytest.mark.parametrize("damage", ["no zip", "wrong checksum", "other content"])
def test_damaged_backup_changes_nothing(folder, tmp_path, damage):
    db.upgrade(folder)
    before = folder.database.read_bytes()
    file = tmp_path / "bad.zip"
    file.write_bytes(b"no zip")
    if damage != "no zip":
        with zipfile.ZipFile(file, "w") as archive:
            archive.writestr("backup.json", json.dumps({"app": "blutbild-buddy", "sha256": "0"}))
            if damage == "wrong checksum":
                archive.writestr("blutbild.db", before)
    with pytest.raises(backup.BackupError):
        backup.restore(folder, file)
    assert folder.database.read_bytes() == before


def test_reset_password_command(home, admin, capsys):
    assert cli.main(["--data", str(home.folder.root), "reset-password", "nobody"]) == 1
    assert cli.main(["--data", str(home.folder.root), "reset-password", "admin"]) == 0
    token = capsys.readouterr().out.split("/link#")[1].split()[0]
    client = home.browser()
    ok(client.post("/api/links/use", json={"token": token, "password": "another-password-2"}))
    assert ok(client.get("/api/me"))["reset_notice_at"]


def test_doctor(folder, tmp_path, capsys):
    assert cli.main(["--data", str(folder.root), "doctor"]) in (0, 1)
    assert "no database yet" in capsys.readouterr().out
    mounts = tmp_path / "mounts"
    mounts.write_text("/dev/sda / ext4 rw 0 0\nnas:/x /mnt/my\\040nas nfs4 rw 0 0\n")
    assert doctor.file_system(tmp_path, str(mounts)) == "ext4"
    assert doctor.file_system(config.Path("/mnt/my nas/data"), str(mounts)) == "nfs4"


def test_settings_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("BLUTBILD_DATA", str(tmp_path))
    monkeypatch.setenv("BLUTBILD_PORT", "9000")
    loaded = config.load()
    assert (loaded.folder.root, loaded.host, loaded.port) == (tmp_path, "127.0.0.1", 9000)
    monkeypatch.setenv("BLUTBILD_PORT", "many")
    with pytest.raises(config.ConfigError):
        config.load()


def test_real_password_strength(fast_hashes):
    assert fast_hashes.memory_cost >= 19 * 1024 and fast_hashes.time_cost >= 2
    assert fast_hashes.verify(fast_hashes.hash("invented"), "invented")


def test_delay_grows_and_ends():
    clock = [0.0]
    check = security.PasswordCheck(clock=lambda: clock[0])
    waits = []
    for _ in range(16):
        try:
            assert not check.run("someone", lambda: False)
        except security.TooManyAttempts as error:
            waits.append(error.seconds)
            clock[0] += error.seconds
            check.run("someone", lambda: False)
    assert waits == sorted(waits) and waits[-1] == security.PasswordCheck.LONGEST_DELAY + 1
    clock[0] += 400
    assert check.run("someone", lambda: True)
    assert check.failures("someone") == 0


def test_all_licences_are_allowed():
    parts = licences.python_parts()
    assert len(parts) > 8
    bad = [(part["name"], part["licence"]) for part in parts
           if not licences.is_allowed(part["licence"])]
    assert bad == []
    assert licences.is_allowed("Apache-2.0 OR GPL-3.0-only")
    assert not licences.is_allowed("MIT AND LGPL-3.0-only")


def test_start_loads_no_heavy_libraries():
    code = "import sys, blutbild_buddy.app, blutbild_buddy.cli; print(*sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            check=True)
    assert not {"pandas", "numpy", "openai", "alembic", "PIL", "openpyxl", "pypdfium2_raw",
                "cryptography"} & set(result.stdout.split())
