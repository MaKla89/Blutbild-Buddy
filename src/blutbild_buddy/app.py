"""Puts the server together."""

import contextlib
import re
import tempfile
from contextlib import asynccontextmanager

import anyio.to_thread
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException
from starlette.requests import cookie_parser as http_cookies
from starlette.responses import JSONResponse

from blutbild_buddy import backup, files, home_files, review, web_files
from blutbild_buddy.access import COOKIE, Public, is_signed_in
from blutbild_buddy.api import (
    about,
    accounts,
    backups,
    glucose,
    imports,
    knowledge,
    medications,
    model,
    names,
    people,
    readings,
    recheck,
    reports,
    results,
    risks,
    session,
    texts,
    weight,
)
from blutbild_buddy.config import Folder
from blutbild_buddy.db import Database
from blutbild_buddy.knowledge.store import Store
from blutbild_buddy.maintenance import Door, Maintenance
from blutbild_buddy.models import Report, SignIn, now
from blutbild_buddy.problems import Problem, log_failure, not_found
from blutbild_buddy.security import Busy, PasswordCheck, TooManyAttempts, new_setup_code
from blutbild_buddy.tasks import Worker

# Requests that change something must carry this header. Another website cannot
# add it without asking this server first, and the server never agrees.
GUARD = "x-blutbild-buddy"
MAX_BODY = 64 * 1024
SAFE = ("GET", "HEAD", "OPTIONS")
# Addresses that take a file. It is written to the disk while it arrives, and only
# from someone who is signed in, or from an admin if the address is only for them. The
# address finds it in `request.state.upload`.
UPLOADS = (
    (re.compile(r"/api/admin/backups/upload"), 4 * 1024 * 1024 * 1024),
    (re.compile(r"/api/admin/knowledge/file(/preview)?"), 4 * 1024 * 1024),
    (re.compile(r"/api/people/\w+/reports"), 40 * 1024 * 1024),
    (re.compile(r"/api/people/\w+/readings(/preview|/columns)?"), 10 * 1024 * 1024),
    (re.compile(r"/api/people/\w+/tables"), 10 * 1024 * 1024),
    (re.compile(r"/api/people/\w+/tables/copy"), 40 * 1024 * 1024),
    (re.compile(r"/api/people/\w+/glucose/(?:preview|import|columns)"), 10 * 1024 * 1024),
    (re.compile(r"/api/people/\w+/weight/(?:preview|import|columns)"), 10 * 1024 * 1024),
)

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; manifest-src 'self'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def _answer(problem: Problem) -> JSONResponse:
    return JSONResponse({"error": problem.code, **problem.details}, problem.status)


class Gate:
    """Runs before everything else: size, origin and headers."""

    def __init__(self, app, database: Database, door: Door):
        self.app = app
        self.database = database
        self.door = door

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        api = scope["path"].startswith("/api/")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                extra = dict(HEADERS)
                if api:
                    extra["Cache-Control"] = "no-store"
                message["headers"] = [
                    *message.get("headers", []),
                    *((name.lower().encode(), value.encode()) for name, value in extra.items()),
                ]
            await send(message)

        if not api:
            return await self._check(scope, receive, send_with_headers)
        if not self.door.enter():
            refused = _answer(Problem(503, "restoring"))
            return await refused(scope, receive, send_with_headers)
        try:
            return await self._check(scope, receive, send_with_headers)
        finally:
            self.door.leave()

    async def _check(self, scope, receive, send):
        headers = {name.decode("latin-1"): value.decode("latin-1")
                   for name, value in scope["headers"]}
        if scope["method"] not in SAFE and (
            headers.get(GUARD) != "1"
            or headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none")
        ):
            refused = _answer(Problem(403, "wrong_origin"))
            return await refused(scope, receive, send)

        state = scope.setdefault("state", {})
        limit = next((size for pattern, size in UPLOADS if scope["method"] == "POST"
                      and pattern.fullmatch(scope["path"])), None)
        if limit and not await anyio.to_thread.run_sync(
                self._knows, headers.get("cookie", ""), scope["path"].startswith("/api/admin/")):
            limit = None
        if limit is None:
            return await self._run(scope, receive, send, state)
        with tempfile.SpooledTemporaryFile(1024 * 1024, dir=self.database.folder.root) as file:
            state["upload"] = file
            return await self._run(scope, receive, send, state, limit)

    def _knows(self, cookies: str, as_admin: bool) -> bool:
        with self.database.read() as db:
            return is_signed_in(db, http_cookies(cookies).get(COOKIE), as_admin)

    async def _run(self, scope, receive, send, state, limit=None):
        # Read the body here, so that no address can be sent endless data. Nothing
        # is locked while a slow device is still sending.
        body, size, more = [], 0, scope["method"] not in SAFE
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            part = message.get("body", b"")
            more = message.get("more_body", False)
            size += len(part)
            if size > (limit or MAX_BODY):
                refused = _answer(Problem(413, "file_too_large" if limit else "too_large"))
                return await refused(scope, receive, send)
            if limit:
                try:
                    await anyio.to_thread.run_sync(state["upload"].write, part)
                except OSError:
                    refused = _answer(Problem(507, "disk_full"))
                    return await refused(scope, receive, send)
            else:
                body.append(part)
        delivered = False

        async def receive_body():
            nonlocal delivered
            if delivered or scope["method"] in SAFE:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": b"".join(body), "more_body": False}

        started = False

        async def send_and_remember(message):
            nonlocal started
            started = True
            await send(message)

        try:
            await self.app(scope, receive_body, send_and_remember)
        except Exception as error:
            log_failure(error)
            if started:
                raise ConnectionError("The answer could not be finished.") from None
            locked = isinstance(error, OperationalError) and "locked" in str(error.orig)
            refused = _answer(Problem(503, "busy") if locked else Problem(500, "failed"))
            return await refused(scope, receive, send)
        if "touch" in state:
            # Only the time shown in the list of devices. The next request saves it.
            with contextlib.suppress(OperationalError):
                await anyio.to_thread.run_sync(_touch, self.database, state["touch"])


def create_app(folder: Folder, announce=print, work: bool = True) -> FastAPI:
    """`announce` gets the setup code when there is no account yet.

    Without `work` the tests do the background work themselves.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Few threads: a household needs no more, and each one takes memory.
        anyio.to_thread.current_default_thread_limiter().total_tokens = 8
        app.state.worker.start()
        yield
        # A restore that has begun is finished first.
        await anyio.to_thread.run_sync(app.state.maintenance.wait)
        app.state.worker.close()
        app.state.database.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)
    app.state.database = Database(folder)
    app.state.passwords = PasswordCheck()
    door = Door()

    def begin():
        """At the start, and again after all data was replaced."""
        app.state.knowledge = Store()
        app.state.worker = Worker(app.state.database, work)
        app.state.setup_code = None
        with app.state.database.read() as db:
            files.tidy(folder, set(db.scalars(select(Report.id))))
            home_files.tidy(db, folder)
            if not session.has_accounts(db):
                app.state.setup_code = new_setup_code()
                announce(app.state.setup_code)
        with app.state.database.write() as db:
            if review.use_new_rules(db, app.state.knowledge.knowledge(db)):
                db.commit()

    begin()
    backup.tidy(folder)
    app.state.maintenance = Maintenance(app, door, begin)
    app.add_middleware(Gate, database=app.state.database, door=door)

    @app.exception_handler(Problem)
    def problem(_request, error: Problem):
        return _answer(error)

    @app.exception_handler(TooManyAttempts)
    def slow_down(_request, error: TooManyAttempts):
        return _answer(Problem(429, "too_many_attempts", seconds=error.seconds))

    @app.exception_handler(Busy)
    def busy(_request, _error):
        return _answer(Problem(503, "busy"))

    @app.exception_handler(RequestValidationError)
    def invalid(_request, error: RequestValidationError):
        # Names of the fields only: the values may be passwords or health data.
        fields = sorted({str(one["loc"][1]) for one in error.errors() if len(one["loc"]) > 1})
        return _answer(Problem(422, "invalid", fields=fields))

    @app.exception_handler(HTTPException)
    def other(_request, error: HTTPException):
        code = {404: "not_found", 405: "not_found"}.get(error.status_code, "failed")
        return _answer(Problem(404 if code == "not_found" else error.status_code, code))

    for router in (session.router, people.router, accounts.router, about.router,
                   knowledge.router, results.router, reports.router, readings.router,
                   glucose.router, imports.router, recheck.router, risks.router, names.router,
                   texts.router, model.router, backups.router, weight.router,
                   medications.router):
        app.include_router(router)

    @app.get("/{path:path}", dependencies=[Public])
    def interface(path: str):
        if path == "api" or path.startswith("api/"):
            raise not_found()
        return web_files.serve(path)

    return app


def _touch(database: Database, sign_in_id: str) -> None:
    with database.write() as db:
        db.execute(update(SignIn).where(SignIn.id == sign_in_id).values(last_used_at=now()))
        db.commit()
