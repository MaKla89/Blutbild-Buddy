"""All names and data in the tests are invented."""

import pytest
from fake_model import FakeModel
from fastapi.testclient import TestClient

from blutbild_buddy import db, security
from blutbild_buddy.app import create_app
from blutbild_buddy.config import Folder
from blutbild_buddy.settings import ModelSettings, save_model
from blutbild_buddy.worker import TaskWorker

PASSWORD = "invented-password-1"


@pytest.fixture(scope="session", autouse=True)
def fast_hashes():
    """The real strength has its own test in test_security.py."""
    real = security._hasher
    security._hasher = type(real)(time_cost=1, memory_cost=8, parallelism=1)
    yield real
    security._hasher = real


@pytest.fixture
def folder(tmp_path):
    folder = Folder(tmp_path / "data")
    folder.prepare()
    return folder


@pytest.fixture
def no_text(monkeypatch):
    """The text of the PDF does not say what stands in a row, as with a scan. For tests about
    doubts that it would settle."""
    monkeypatch.setattr("blutbild_buddy.jobs._lines", lambda *_args: {})


class Home:
    """A running server and the browsers of its users."""

    def __init__(self, folder):
        self.folder = folder
        self.codes = []
        db.upgrade(folder)
        self.app = create_app(folder, announce=self.codes.append, work=False)

    def work(self):
        """What the background process does."""
        worker = TaskWorker(self.app.state.database)
        worker.work()

    def browser(self, agent="Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0") -> TestClient:
        return TestClient(self.app, headers={"x-blutbild-buddy": "1", "user-agent": agent})

    def set_up(self, name="Admin") -> TestClient:
        client = self.browser()
        ok(client.post("/api/setup", json={
            "code": self.codes[-1], "name": name, "password": PASSWORD}))
        return client

    def join(self, admin, name, is_admin=False) -> TestClient:
        token = ok(admin.post("/api/admin/invitations", json={
            "name": name, "is_admin": is_admin}))["token"]
        client = self.browser()
        ok(client.post("/api/links/use", json={"token": token, "password": PASSWORD}))
        return client

    def sign_in(self, name, password=PASSWORD) -> TestClient:
        client = self.browser()
        ok(client.post("/api/sign-in", json={"name": name, "password": password}))
        return client


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def refused(response, status, code):
    assert (response.status_code, response.json()["error"]) == (status, code), response.text
    return response.json()


def my_id(client):
    return ok(client.get("/api/me"))["id"]


@pytest.fixture
def home(folder):
    home = Home(folder)
    yield home
    home.app.state.database.close()


@pytest.fixture
def admin(home):
    return home.set_up()


@pytest.fixture
def family(home, admin):
    """An owner with one person, shared with an editor and a viewer, and a stranger."""
    names = ("Olga", "Emil", "Vera", "Stan")
    owner, editor, viewer, stranger = (home.join(admin, name) for name in names)
    person = ok(owner.post("/api/people", json={"name": "Alex Sample", "birth_date": "1974-05-06"}))
    for name, role in (("Emil", "edit"), ("Vera", "view")):
        ok(owner.post(f"/api/people/{person['id']}/shares", json={"name": name, "role": role}))
    return {"owner": owner, "editor": editor, "viewer": viewer, "stranger": stranger,
            "admin": admin, "nobody": home.browser(), "person": person["id"]}


@pytest.fixture
def server():
    """A language model without the app."""
    model = FakeModel()
    yield model
    model.close()


@pytest.fixture
def model(home):
    """A language model that is switched on and set up."""
    model = FakeModel()
    with home.app.state.database.write() as session:
        save_model(session, home.folder, ModelSettings(url=model.url, model="sample-model"))
        session.commit()
    yield model
    model.close()
