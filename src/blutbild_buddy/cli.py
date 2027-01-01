"""The commands: serve, backup, restore, reset-password and doctor."""

import argparse
import contextlib
import sys
from pathlib import Path

from blutbild_buddy import __version__, config, lock
from blutbild_buddy.config import Config, ConfigError


def _say(text: str) -> None:
    print(text, flush=True)


def _announce(code: str) -> None:
    _say(
        "\n"
        "  There is no account yet. Open the app and use this code to create the first one:\n"
        f"\n      {code}\n\n"
        "  The code changes at every start and is not needed again afterwards.\n"
    )


def serve(settings: Config, _args) -> int:
    import uvicorn

    from blutbild_buddy import db
    from blutbild_buddy.app import create_app

    settings.folder.prepare()
    with lock.FolderLock(settings.folder.lock):
        db.upgrade(settings.folder)
        app = create_app(settings.folder, announce=_announce)
        shown = "localhost" if settings.host in ("127.0.0.1", "0.0.0.0", "::", "::1") else settings.host  # noqa: E501, S104
        _say(f"Blutbild-Buddy {__version__} is running: http://{shown}:{settings.port}")
        server = uvicorn.Server(uvicorn.Config(
            app, host=settings.host, port=settings.port, log_level="warning",
            access_log=False,  # addresses contain IDs of people
            server_header=False, proxy_headers=False, timeout_graceful_shutdown=5,
            # Longer than a reverse proxy keeps an idle connection, usually 60 seconds. Whoever
            # closes first can cut off a request that is just being sent.
            timeout_keep_alive=75,
            ws="none",
        ))
        with contextlib.suppress(KeyboardInterrupt):  # Ctrl+C, after everything was closed
            server.run()
        return 0 if server.started else 1


def backup(settings: Config, args) -> int:
    from blutbild_buddy import backup as backups

    target = Path(args.file).expanduser().resolve() if args.file else None
    _say(f"Saved and checked: {backups.create(settings.folder, target)}")
    return 0


def restore(settings: Config, args) -> int:
    from blutbild_buddy import backup as backups

    settings.folder.prepare()
    with lock.FolderLock(settings.folder.lock):
        before = backups.restore(settings.folder, Path(args.file).expanduser().resolve())
    _say(f"Restored: {args.file}")
    if before:
        _say(f"The state before is saved in {before}")
    return 0


def reset_password(settings: Config, args) -> int:
    from sqlalchemy import select

    from blutbild_buddy import activity
    from blutbild_buddy.api.session import new_link
    from blutbild_buddy.db import Database, current_revision, known_revisions
    from blutbild_buddy.models import Account, now
    from blutbild_buddy.security import name_key

    if current_revision(settings.folder.database) != known_revisions()[0]:
        raise ConfigError("There is no up-to-date database. Start the app once first.")
    database = Database(settings.folder)
    try:
        with database.write() as session:
            account = session.scalar(select(Account).where(Account.name_key == name_key(args.name)))
            if account is None:
                raise ConfigError(f"There is no account named {args.name}.")
            account.blocked_at = None
            token = new_link(session, "reset", account.name, 1, account_id=account.id)
            account.reset_notice_at = now()
            activity.record(session, "reset_link", target=account.name)
            session.commit()
    finally:
        database.close()
    _say(
        "Open the app and add this to its address within 24 hours:\n\n"
        f"    /link#{token}\n\n"
        f"For example: http://localhost:{settings.port}/link#{token}\n"
        "It works once. The old password works until then."
    )
    return 0


def doctor(settings: Config, _args) -> int:
    from blutbild_buddy import doctor as checks

    marks = {"ok": "OK     ", "note": "NOTE   ", "problem": "PROBLEM"}
    lines = checks.run(settings)
    for state, text in lines:
        _say(f"{marks[state]}  {text}")
    return 1 if any(state == "problem" for state, _text in lines) else 0


def parser() -> argparse.ArgumentParser:
    main_parser = argparse.ArgumentParser(
        prog="blutbild-buddy", description="Private overview of lab results for a household.")
    main_parser.add_argument("--version", action="version", version=__version__)
    main_parser.add_argument("--data", help="data folder (or BLUTBILD_DATA)")
    commands = main_parser.add_subparsers(dest="command", required=True)

    one = commands.add_parser("serve", help="start the app")
    one.add_argument("--host", help="address to listen on (or BLUTBILD_HOST), default 127.0.0.1")
    one.add_argument("--port", type=int, help=f"(or BLUTBILD_PORT), default {config.DEFAULT_PORT}")
    one.set_defaults(run=serve)

    one = commands.add_parser("backup", help="save a backup, also while the app is running")
    one.add_argument("file", nargs="?", help="default: a new file in the folder backups")
    one.set_defaults(run=backup)

    one = commands.add_parser("restore", help="replace all data by a backup; stop the app first")
    one.add_argument("file")
    one.set_defaults(run=restore)

    one = commands.add_parser(
        "reset-password", help="create a link for a new password and unblock the account")
    one.add_argument("name", help="name of the account")
    one.set_defaults(run=reset_password)

    one = commands.add_parser("doctor", help="check the setup")
    one.set_defaults(run=doctor)
    return main_parser


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        settings = config.load(args.data, getattr(args, "host", None), getattr(args, "port", None))
        return args.run(settings, args)
    except lock.AlreadyRunning:
        print("Another Blutbild-Buddy is using this data folder. Stop it first.", file=sys.stderr)
    except ConfigError as error:
        print(error, file=sys.stderr)
    return 1
