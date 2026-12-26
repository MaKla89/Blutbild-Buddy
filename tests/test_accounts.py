import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from conftest import PASSWORD, my_id, ok, refused
from sqlalchemy import update

from blutbild_buddy.access import IDLE
from blutbild_buddy.models import Link, SignIn, now

NEW = "another-password-2"


def account(admin, name):
    found = ok(admin.get("/api/admin/accounts"))["accounts"]
    return next(one for one in found if one["name"] == name)


def test_first_launch(home):
    client = home.browser()
    assert ok(client.get("/api/start")) == {"setup": True}
    code = home.codes[0]
    body = {"code": "AAAA-BBBB-CCCC", "name": "Admin", "password": PASSWORD}
    refused(client.post("/api/setup", json=body), 400, "setup_code_wrong")
    refused(client.post("/api/setup", json={**body, "code": code, "password": "short"}),
            400, "password_short")
    ok(client.post("/api/setup", json={**body, "code": code.lower().replace("-", " ")}))
    assert ok(client.get("/api/me"))["is_admin"]
    assert ok(client.get("/api/start")) == {"setup": False}
    refused(home.browser().post("/api/setup", json={**body, "code": code, "name": "Second"}),
            400, "setup_code_wrong")
    refused(home.browser().post("/api/setup", json={**body, "code": "", "name": "Second"}),
            400, "setup_code_wrong")


def test_setup_code_cannot_be_guessed(home):
    client = home.browser()
    body = {"code": "AAAA-BBBB-CCCC", "name": "Admin", "password": PASSWORD}
    for _ in range(5):
        refused(client.post("/api/setup", json=body), 400, "setup_code_wrong")
    refused(client.post("/api/setup", json={**body, "code": home.codes[0]}),
            429, "too_many_attempts")


def test_sign_in_and_out(home, admin):
    client = home.browser()
    refused(client.post("/api/sign-in", json={"name": "Admin", "password": "wrong-password"}),
            400, "sign_in_wrong")
    answer = client.post("/api/sign-in", json={"name": "  aDMIN ", "password": PASSWORD})
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "secure" not in cookie
    token = client.cookies["bb_session"]
    ok(client.post("/api/sign-out"))
    refused(client.get("/api/me"), 401, "signed_out")
    # The old cookie is worthless, not just deleted in the browser.
    refused(home.browser().get("/api/me", cookies={"bb_session": token}), 401, "signed_out")


def test_cookie_is_secure_behind_https(home, admin):
    answer = home.browser().post("/api/sign-in", json={"name": "Admin", "password": PASSWORD},
                                 headers={"x-forwarded-proto": "https"})
    assert "secure" in answer.headers["set-cookie"].lower()


def test_unknown_and_wrong_look_the_same(home, admin):
    client = home.browser()
    for _ in range(7):
        known = client.post("/api/sign-in", json={"name": "Admin", "password": "x" * 12})
        unknown = client.post("/api/sign-in", json={"name": "Nobody", "password": "x" * 12})
        assert (known.status_code, known.json()["error"]) == (
            unknown.status_code, unknown.json()["error"])
    refused(known, 429, "too_many_attempts")
    # Even the right password has to wait now.
    refused(client.post("/api/sign-in", json={"name": "Admin", "password": PASSWORD}),
            429, "too_many_attempts")
    actions = [one["action"] for one in ok(admin.get("/api/admin/activity"))["entries"]]
    assert actions.count("sign_in_failed") == 1


def test_sign_in_expires(home, admin):
    with home.app.state.database.write() as db:
        db.execute(update(SignIn).values(last_used_at=now() - IDLE - timedelta(minutes=1)))
        db.commit()
    refused(admin.get("/api/me"), 401, "signed_out")


def test_last_use_is_written_rarely(home, admin):
    def used():
        return ok(admin.get("/api/me/devices"))[0]["last_used_at"]

    first = used()
    assert used() == first
    with home.app.state.database.write() as db:
        db.execute(update(SignIn).values(last_used_at=now() - timedelta(hours=2)))
        db.commit()
    ok(admin.get("/api/me"))
    assert used() >= first


def test_invitation_works_once(home, admin):
    token = ok(admin.post("/api/admin/invitations", json={"name": "Robin"}))["token"]
    refused(admin.post("/api/admin/invitations", json={"name": "robin"}), 409, "name_taken")
    client = home.browser()
    assert ok(client.post("/api/links/check", json={"token": token})) == {
        "kind": "invite", "name": "Robin"}
    refused(client.post("/api/links/use", json={"token": token, "password": "Robin"}),
            400, "password_short")
    ok(client.post("/api/links/use", json={"token": token, "password": PASSWORD}))
    assert not ok(client.get("/api/me"))["is_admin"]
    refused(home.browser().post("/api/links/use", json={"token": token, "password": PASSWORD}),
            404, "link_invalid")


def test_invitation_used_twice_at_the_same_moment(home, admin):
    token = ok(admin.post("/api/admin/invitations", json={"name": "Robin"}))["token"]
    clients = [home.browser() for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda one: one.post("/api/links/use", json={
            "token": token, "password": PASSWORD}).status_code, clients))
    assert sorted(answers) == [200, 404, 404, 404]


def test_invitation_expires_and_can_be_withdrawn(home, admin):
    token = ok(admin.post("/api/admin/invitations", json={"name": "Robin"}))["token"]
    with home.app.state.database.write() as db:
        db.execute(update(Link).values(expires_at=now() - timedelta(seconds=1)))
        db.commit()
    refused(home.browser().post("/api/links/check", json={"token": token}), 404, "link_invalid")
    token = ok(admin.post("/api/admin/invitations", json={"name": "Robin"}))["token"]
    link = ok(admin.get("/api/admin/accounts"))["invitations"][0]
    ok(admin.delete(f"/api/admin/invitations/{link['id']}"))
    refused(home.browser().post("/api/links/check", json={"token": token}), 404, "link_invalid")


def test_password_reset_signs_out_and_leaves_a_notice(home, admin):
    robin = home.join(admin, "Robin")
    token = ok(admin.post(f"/api/admin/accounts/{my_id(robin)}/reset"))["token"]
    assert ok(robin.get("/api/me"))["reset_notice_at"]  # still signed in, and told about it
    client = home.browser()
    ok(client.post("/api/links/use", json={"token": token, "password": NEW}))
    refused(robin.get("/api/me"), 401, "signed_out")
    refused(home.browser().post("/api/sign-in", json={"name": "Robin", "password": PASSWORD}),
            400, "sign_in_wrong")
    assert ok(client.get("/api/me"))["reset_notice_at"]
    ok(client.post("/api/me/notice-seen"))
    assert ok(client.get("/api/me"))["reset_notice_at"] is None


def test_change_password_signs_out_the_other_devices(home, admin):
    other = home.sign_in("Admin")
    refused(admin.post("/api/me/password", json={"current": "wrong-password", "new": NEW}),
            400, "password_wrong")
    ok(admin.post("/api/me/password", json={"current": PASSWORD, "new": NEW}))
    ok(admin.get("/api/me"))
    refused(other.get("/api/me"), 401, "signed_out")
    home.sign_in("Admin", NEW)


@pytest.mark.parametrize("password, code", [
    ("short", "password_short"), ("a" * 20, "password_simple"), ("x1" * 150, "password_long"),
    ("Administrator", "password_simple")])
def test_weak_passwords(home, admin, password, code):
    ok(admin.patch("/api/me", json={"name": "administrator"}))
    refused(admin.post("/api/me/password", json={"current": PASSWORD, "new": password}), 400, code)


def test_devices(home, admin):
    phone = home.browser("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0) Version/19 Safari/604")
    ok(phone.post("/api/sign-in", json={"name": "Admin", "password": PASSWORD}))
    devices = ok(admin.get("/api/me/devices"))
    assert {(one["device"], one["current"]) for one in devices} == {
        ("Firefox, Linux", True), ("Safari, iPhone", False)}
    robin = home.join(admin, "Robin")
    theirs = next(one for one in devices if not one["current"])["id"]
    refused(robin.delete(f"/api/me/devices/{theirs}"), 404, "not_found")
    ok(admin.delete(f"/api/me/devices/{theirs}"))
    refused(phone.get("/api/me"), 401, "signed_out")


def test_settings_of_the_account(admin):
    ok(admin.patch("/api/me", json={"language": "de", "theme": "light"}))
    ok(admin.patch("/api/me", json={"theme": None}))
    me = ok(admin.get("/api/me"))
    assert (me["language"], me["theme"]) == ("de", None)
    refused(admin.patch("/api/me", json={"language": "xx"}), 422, "invalid")
    refused(admin.patch("/api/me", json={"name": None}), 422, "invalid")


def test_names_are_unique(home, admin):
    robin = home.join(admin, "Robin")
    refused(robin.patch("/api/me", json={"name": " ADMIN"}), 409, "name_taken")
    ok(robin.patch("/api/me", json={"name": "ROBIN"}))


def test_an_admin_always_remains(home, admin):
    second = home.join(admin, "Second", is_admin=True)
    own = my_id(admin)
    for call in (lambda: admin.put(f"/api/admin/accounts/{own}/role", json={"role": "user"}),
                 lambda: admin.put(f"/api/admin/accounts/{own}/blocked", json={"blocked": True}),
                 lambda: admin.delete(f"/api/admin/accounts/{own}")):
        refused(call(), 400, "own_account")
    # Both take the role from each other at the same moment: only one succeeds.
    pairs = [(admin, my_id(second)), (second, own)]
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda pair: pair[0].put(
            f"/api/admin/accounts/{pair[1]}/role", json={"role": "user"}).status_code, pairs))
    assert sorted(answers) == [200, 404]


def test_account_with_people_cannot_be_deleted(family):
    admin, owner = family["admin"], family["owner"]
    olga = account(admin, "Olga")["id"]
    refused(admin.delete(f"/api/admin/accounts/{olga}"), 400, "owns_people")
    ok(owner.post(f"/api/people/{family['person']}/transfer", json={"name": "Emil"}))
    ok(admin.delete(f"/api/admin/accounts/{olga}"))
    refused(owner.get("/api/me"), 401, "signed_out")
    assert ok(family["editor"].get(f"/api/people/{family['person']}"))["role"] == "owner"


def test_activity_pages(home, admin):
    for number in range(60):
        ok(admin.post("/api/people", json={"name": f"Sample {number}"}))
    first = ok(admin.get("/api/admin/activity"))
    assert first["more"] and len(first["entries"]) == 50
    second = ok(admin.get("/api/admin/activity", params={"before": first["entries"][-1]["id"]}))
    assert not second["more"] and second["entries"][-1]["action"] == "setup"


def test_errors_never_repeat_the_input(home):
    secret = "very-secret-" * 60
    answer = home.browser().post("/api/sign-in", json={"name": "Admin", "password": secret})
    assert refused(answer, 422, "invalid")["fields"] == ["password"]
    assert not re.search("very-secret", answer.text)
