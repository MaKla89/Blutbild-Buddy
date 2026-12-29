"""Everything that no person has confirmed yet in one list, each beside its row in the report."""

import dataclasses
import io

import pytest
from conftest import ok
from fake_model import copied
from PIL import Image
from test_ai_review import read, unsure_page
from test_reports import get, send

from blutbild_buddy import samples


@pytest.fixture
def owner(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={
        "sex": "female", "birth_date": "1980-03-15"}))
    return family["owner"]


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


def unconfirmed(client, base):
    return ok(client.get(f"{base}/unconfirmed"))


def test_everything_unconfirmed_in_one_list(owner, base, home, model):
    first, _before = read(owner, base, home, model, samples.BLOOD)
    page = dataclasses.replace(samples.URINE, remarks=[
        "Wir empfehlen eine Kontrolle in einem Jahr."])
    second, _before = read(owner, base, home, model, page)
    found = unconfirmed(owner, base)
    everything = ok(owner.get(f"{base}/results"))
    assert {one["item"]["id"] for one in found} == {
        one["id"] for kind in ("results", "findings") for one in everything[kind] if one["ai"]}
    # Report by report, and there as on the page.
    assert len({one["report_id"] for one in found}) == 2
    order = [one["report_id"] for one in found]
    assert order == sorted(order, key=order.index)
    names = [one["printed"]["name"] for one in found if one["report_id"] == first]
    assert names == [row[0] for row in samples.BLOOD.rows if len(row) > 1]
    [finding] = [one for one in found if one["kind"] == "finding"]
    assert (finding["report_id"], finding["item"]["quote"]) == (second, page.remarks[0])
    # What a person has looked at leaves the list, whatever was decided.
    one, two = (each["item"]["id"] for each in found if each["report_id"] == first
                and each["printed"]["name"] in ("CRP", "TSH"))
    ok(owner.put(f"{base}/results/{one}/confirm"))
    ok(owner.put(f"{base}/results/{two}/used", json={"used": False}))
    assert len(unconfirmed(owner, base)) == len(found) - 2


def test_where_the_values_stand(owner, base, home, model):
    report, _before = read(owner, base, home, model, samples.BLOOD)
    found = {one["printed"]["name"]: one["item"]["id"] for one in unconfirmed(owner, base)}
    places = ok(owner.get(f"{base}/reports/{report}/places"))
    assert set(places) == set(found.values())
    one, below = places[found["Natrium"]], places[found["Kalium"]]
    assert one["mark"][1] <= below["mark"][0] + 0.01 < below["mark"][1]
    for place in (one, below):
        assert place["strip"][0] < place["mark"][0] < place["mark"][1] < place["strip"][1]
        assert place["left"] < place["cell"][0] < place["cell"][1] < place["right"]
        assert place["heading"][1] < place["mark"][0]
    ok(owner.put(f"{base}/results/{found['Kalium']}/confirm"))
    assert found["Kalium"] not in ok(owner.get(f"{base}/reports/{report}/places"))


def test_no_place_on_a_photo(owner, base, home, model):
    model.otherwise = model.truth = copied(samples.BLOOD)
    stream = io.BytesIO()
    Image.new("RGB", (900, 1200), "white").save(stream, "JPEG")
    report = ok(send(owner, base, stream.getvalue(), "photo.jpg"))["id"]
    home.work()
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    home.work()
    assert unconfirmed(owner, base)
    assert ok(owner.get(f"{base}/reports/{report}/places")) == {}


@pytest.mark.usefixtures("no_text")
def test_a_finding_that_was_not_wanted_stays_away(owner, base, home, model):
    page, first = unsure_page()
    page = dataclasses.replace(page, remarks=["Wir empfehlen eine Kontrolle in einem Jahr."])
    first["findings"] = copied(page)["findings"]
    report, _before = read(owner, base, home, model, page, first)
    [finding] = ok(owner.get(f"{base}/results"))["findings"]
    ok(owner.delete(f"{base}/findings/{finding['id']}"))
    # Another answer in the same review, and its end, do not save it again.
    [left] = [one for one in get(owner, base, report)["items"]
              if one["questions"] and one["decision"] is None]
    ok(owner.put(f"{base}/reports/{report}/entries/{left['id']}", json={"decision": "skip"}))
    assert ok(owner.get(f"{base}/results"))["findings"] == []
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert ok(owner.get(f"{base}/results"))["findings"] == []
