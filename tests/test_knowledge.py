import copy
import json
import re
from datetime import date

import pytest
from conftest import ok, refused

from blutbild_buddy.knowledge import checks, store
from blutbild_buddy.knowledge.lookup import Knowledge, age_on
from blutbild_buddy.knowledge.model import RULES, dump
from blutbild_buddy.models import KnowledgeChange

SHIPPED = dump(store.shipped())


@pytest.fixture
def knowledge():
    return Knowledge(store.shipped())


def changed(kind, entry_id, **fields):
    package = copy.deepcopy(SHIPPED)
    entry = next(one for one in package[kind] if one["id"] == entry_id)
    entry.update(fields)
    return package


def codes(package):
    return {fault.code for fault in checks.read(package)[1]}


# The shipped package

def test_shipped_package_has_no_faults():
    assert codes(copy.deepcopy(SHIPPED)) == set()
    assert {one["id"] for one in SHIPPED["rules"]} == set(RULES)
    assert len(SHIPPED["markers"]) > 150


def test_nobody_claims_that_a_doctor_checked_it():
    reviews = [json.loads(text) for text in {json.dumps(part["review"]) for marker in
               SHIPPED["markers"] for name in ("ranges", "limits", "conversions")
               for part in marker.get(name, []) if "review" in part}]
    assert {one["reviewer"] for one in reviews} == {"source-check"}
    assert all(one["source"] for one in reviews)


def test_consequences_can_be_given_to_the_language_model(knowledge):
    """No numbers, because they would be allowed in the text. A side that means nothing for the
    marker, or a marker that is not judged, would never be used."""
    assert len(knowledge.effects) > 100
    for effect in knowledge.package.effects:
        assert (effect.review.state, effect.review.reviewer) == ("checked", "source-check")
        for text in (effect.risk.de, effect.risk.en, effect.symptoms.de, effect.symptoms.en):
            assert not re.search(r"(?<![B\d])\d", text), text
        for part in effect.results:
            marker = knowledge.markers[part.marker]
            assert marker.judged
            assert (marker.direction, part.state) not in (("high", "below"), ("low", "above"))


def test_faults_of_consequences():
    package = copy.deepcopy(SHIPPED)
    package["effects"].append(copy.deepcopy(package["effects"][0]) | {"id": "again"})
    assert codes(package) == {"effect_twice"}
    package["effects"][-1]["results"] = [{"marker": "nothing", "state": "above"}]
    assert codes(package) == {"unknown_marker"}
    # Packages from before there were any.
    del package["effects"]
    assert codes(package) == set()


def test_ranges_of_one_marker_agree_across_units(knowledge):
    compared = 0
    for marker in knowledge.package.markers:
        numbers = [one for one in marker.ranges if one.kind == "number" and one.unit]
        for one in numbers:
            for other in numbers:
                if one is other or (one.sex, one.age_from, one.age_to, one.condition) != (
                        other.sex, other.age_from, other.age_to, other.condition):
                    continue
                for bound, expected in ((one.low, other.low), (one.high, other.high)):
                    if bound is None or expected is None:
                        continue
                    value = knowledge.convert(marker, bound, one.unit, other.unit)
                    if value is not None:
                        compared += 1
                        assert value == pytest.approx(expected, rel=0.03), (marker.id, one, other)
    assert compared >= 4


@pytest.mark.parametrize(("marker", "value", "unit", "to", "expected"), [
    # Pairs that are printed side by side in published tables.
    ("glucose_fasting", 126, "mg/dl", "mmol/l", 7.0),
    ("total_cholesterol", 200, "mg/dl", "mmol/l", 5.17),
    ("triglycerides", 150, "mg/dl", "mmol/l", 1.69),
    ("creatinine", 1.0, "mg/dl", "µmol/l", 88.4),
    ("hemoglobin", 12, "g/dl", "mmol/l", 7.45),
    ("hba1c", 48, "mmol/mol", "%", 6.5),
    ("vitamin_d", 30, "ng/ml", "nmol/l", 74.9),
    ("uric_acid", 6, "mg/dl", "µmol/l", 357),
    ("calcium", 10, "mg/dl", "mmol/l", 2.5),
    ("free_t4", 1.0, "ng/dl", "pmol/l", 12.87),
    ("urea", 6, "mmol/l", "mg/dl", 36),
])
def test_known_conversions(knowledge, marker, value, unit, to, expected):
    found = knowledge.convert(knowledge.markers[marker], value, unit, to)
    assert found == pytest.approx(expected, rel=0.01)
    back = knowledge.convert(knowledge.markers[marker], found, to, unit)
    assert back == pytest.approx(value)


def test_no_conversion_where_none_is_valid(knowledge):
    assert knowledge.convert(knowledge.markers["lipoprotein_a"], 30, "mg/dl", "nmol/l") is None
    assert knowledge.convert(knowledge.markers["ck_mb"], 5, "µg/l", "U/l") is None


def test_default_range_fits_the_person(knowledge):
    def find(marker, unit, sex=None, age=None):
        one = knowledge.default_range(knowledge.markers[marker], "number", unit, sex, age)
        return one and (one.low, one.high)

    assert find("hemoglobin", "g/dl", "female", 40) == (12.0, 15.6)
    assert find("hemoglobin", "g/dl", "male", 40) == (13.5, 17.2)
    assert find("hemoglobin", "g/dl", "male", 70) == (12.5, 17.2)
    # Not knowing it must not end in a range that was made for somebody else.
    for unknown in ((None, 40), ("diverse", 40), ("female", None), ("female", 9)):
        assert find("hemoglobin", "g/dl", *unknown) is None
    # Ranges for a phase of the cycle are never chosen by themselves.
    assert find("estradiol", "ng/l", "female", 30) is None
    low, high = find("potassium", "mEq/l", "male", 40)
    assert (low, high) == (3.7, 5.1)


def test_names_and_units_as_printed(knowledge):
    assert knowledge.find_marker("GPT").id == "alt"
    assert knowledge.find_marker("ldl cholesterin").id == "ldl_cholesterol"
    assert knowledge.find_marker("Leukozyten", "urine").id == "urine_leukocytes"
    assert knowledge.find_marker("Leukozyten").id == "leukocytes"
    assert knowledge.find_marker("Glucose").id == "glucose"
    assert knowledge.find_marker("Fancy new test") is None
    marker = knowledge.markers["leukocytes"]
    for text in ("10^3/µl", "10³/μl", "Tsd/µl", "G/l", "/nl", "x10^3/uL"):
        assert knowledge.find_unit(text, marker).dimension == "/l", text
    assert knowledge.find_unit("g/l", knowledge.markers["albumin"]).id == "g/l"
    assert knowledge.find_unit("Bananen") is None


def test_age_changes_on_the_birthday():
    assert age_on(date(2008, 2, 29), date(2026, 2, 28)) < 18
    assert age_on(date(2008, 2, 29), date(2026, 3, 1)) == 18


# What a package must fulfil

@pytest.mark.parametrize(("kind", "entry_id", "fields", "code"), [
    ("markers", "potassium", {"ranges": [{"low": 5, "high": 3, "unit": "mmol/l"}]}, "range_order"),
    ("markers", "potassium", {"ranges": [{"low": 3, "unit": "mmol/l"}, {"high": 5,
                                                                      "unit": "mmol/l"}]},
     "range_overlap"),
    ("markers", "potassium", {"spellings": ["Natrium"]}, "spelling_twice"),
    ("markers", "potassium", {"area": "nowhere"}, "unknown_area"),
    ("markers", "potassium", {"related": ["nothing"]}, "unknown_marker"),
    ("markers", "potassium", {"range": []}, "wrong_field"),
    ("markers", "potassium", {"limits": [{"level": "act_soon", "side": "above", "value": 4,
                                        "unit": "mmol/l"}]}, "limit_order"),
    # A second limit is only fine for a unit that cannot be converted.
    ("markers", "lipoprotein_a", {"limits": [
        {"level": "notable", "side": "above", "value": value, "unit": unit}
        for value, unit in ((50, "mg/dl"), (0.6, "g/l"))]}, "limit_twice"),
    ("markers", "estradiol", {"limits": [
        {"level": "notable", "side": "above", "value": value, "unit": unit}
        for value, unit in ((900, "ng/l"), (4000, "pmol/l"))]}, "limit_twice"),
    ("markers", "potassium", {"ranges": [{"low": 3, "high": 5, "unit": "mmol/l",
                                        "review": {"state": "checked"}}]}, "review_incomplete"),
    ("markers", "potassium", {"conversions": [{"from": "mmol/l", "to": "mmol/l", "factor": 2}]},
     "conversion_needless"),
    ("areas", "liver", {"core": ["potassium"]}, "core_elsewhere"),
    ("rules", "trend_reports", {"id": "other"}, "rule_missing"),
])
def test_faults_are_found(kind, entry_id, fields, code):
    assert code in codes(changed(kind, entry_id, **fields))


def test_other_files_are_refused():
    for content in (b"", b"[]", b"{}", b'{"format":1}', b"\xff\xfe"):
        assert checks.read_text(content)[1][0].code == "no_package"
    assert codes({**SHIPPED, "format": 2}) == {"other_format"}


# Admins

ENTRY = "/api/admin/knowledge/markers/potassium"
FILE = "/api/admin/knowledge/file"


def file_of(package):
    return json.dumps(package).encode()


def in_use(client, name="potassium"):
    return ok(client.get(f"/api/admin/knowledge/markers/{name}"))


def new_range(client, low, high, state="unchecked", source="", seen=None):
    content = in_use(client)["content"]
    content["ranges"] = [{"low": low, "high": high, "unit": "mmol/l",
                          "review": {"state": state, "source": source}}]
    return client.put(ENTRY, json={"content": content, "seen": seen})


def test_one_range_is_corrected_and_reset(admin):
    ok(new_range(admin, 3.6, 5.2, "checked", "Invented guideline"))
    entry = in_use(admin)
    review = entry["content"]["ranges"][0]["review"]
    assert (review["reviewer"], review["date"]) == ("Admin", date.today().isoformat())
    assert entry["package"]["ranges"][0]["high"] == 5.1 and entry["changed_by"] == "Admin"
    assert not entry["conflict"] and entry["used"]
    seen = next(one for one in ok(admin.get("/api/admin/knowledge"))["markers"]
                if one["id"] == "potassium")
    assert seen["changed"] and seen["ranges"][0]["high"] == 5.2
    refused(new_range(admin, 3.6, 5.3), 409, "changed_meanwhile")
    ok(new_range(admin, 3.6, 5.3, seen=entry["changed_at"]))
    ok(admin.delete(ENTRY))
    assert in_use(admin)["content"] == entry["package"]
    refused(admin.delete(ENTRY), 404, "not_found")


def test_an_admin_cannot_sign_with_another_name(admin):
    content = in_use(admin)["content"]
    content["ranges"][0]["high"] = 5.4
    content["ranges"][0]["review"] = {"state": "checked", "source": "x", "reviewer": "Dr. Sample",
                                      "date": "2020-01-01"}
    ok(admin.put(ENTRY, json={"content": content}))
    assert in_use(admin)["content"]["ranges"][0]["review"]["reviewer"] == "Admin"


def test_wrong_entries_are_refused(admin):
    answer = refused(new_range(admin, 6, 5), 422, "knowledge_faults")
    assert answer["faults"][0]["code"] == "range_order"
    refused(admin.put("/api/admin/knowledge/units/x", json={"content": {}}), 404, "not_found")
    refused(admin.put("/api/admin/knowledge/markers/other", json={
        "content": in_use(admin)["content"]}), 422, "invalid")


def test_add_a_marker(admin):
    content = {"id": "own_marker", "name": {"de": "Eigener", "en": "Own"}, "area": "other",
               "unit": "mg/l", "units": ["mg/l"]}
    ok(admin.put("/api/admin/knowledge/markers/own_marker", json={"content": content}))
    names = [one["id"] for one in ok(admin.get("/api/knowledge"))["markers"]]
    assert "own_marker" in names


def test_a_new_package_is_loaded_without_a_new_app_version(admin):
    ok(new_range(admin, 3.6, 5.2))
    new = changed("markers", "sodium", current_months=6)
    new["version"] = "2099.1.1"
    preview = ok(admin.post(FILE + "/preview", content=file_of(new)))
    assert preview["changes"] == [{"kind": "markers", "id": "sodium", "change": "changed",
                                   "fields": ["current_months"]}]
    assert preview["conflicts"] == [] and preview["status_changes"] == 0
    assert ok(admin.get("/api/admin/knowledge"))["version"] != "2099.1.1"
    ok(admin.post(FILE, content=file_of(new)))
    now = ok(admin.get("/api/admin/knowledge"))
    assert (now["version"], now["loaded_by"]) == ("2099.1.1", "Admin")
    # The own range is still there.
    assert in_use(admin)["content"]["ranges"][0]["high"] == 5.2
    ok(admin.delete(FILE))
    assert ok(admin.get("/api/admin/knowledge"))["version"] == SHIPPED["version"]


def test_if_both_changed_the_admin_decides(admin):
    ok(new_range(admin, 3.6, 5.2))
    new = changed("markers", "potassium", ranges=[{"low": 3.5, "high": 5.0, "unit": "mmol/l"}])
    new["version"] = "2099.1.1"
    assert ok(admin.post(FILE + "/preview", content=file_of(new)))["conflicts"] == ["potassium"]
    ok(admin.post(FILE, content=file_of(new)))
    entry = in_use(admin)
    assert entry["conflict"] and entry["content"]["ranges"][0]["high"] == 5.2
    assert entry["package"]["ranges"][0]["high"] == 5.0
    ok(admin.post(ENTRY + "/keep"))
    assert not in_use(admin)["conflict"]


def test_a_change_that_no_longer_fits_does_not_stop_the_rest(admin):
    ok(admin.put("/api/admin/knowledge/markers/own", json={"content": {
        "id": "own", "name": {"de": "Eigener", "en": "Own"}, "area": "other"}}))
    ok(new_range(admin, 3.6, 5.2))
    new = changed("markers", "sodium", spellings=["Eigener"])
    new["version"] = "2099.1.1"
    assert ok(admin.post(FILE + "/preview", content=file_of(new)))["unusable"] == ["own"]
    ok(admin.post(FILE, content=file_of(new)))
    assert ok(admin.get("/api/admin/knowledge"))["unusable"] == ["own"]
    assert not in_use(admin, "own")["used"]
    assert in_use(admin)["content"]["ranges"][0]["high"] == 5.2


def test_a_change_that_cannot_be_read_does_not_stop_the_rest(home, admin):
    """For example after going back to an older version of the app."""
    ok(new_range(admin, 3.6, 5.2))
    with home.app.state.database.write() as db:
        for kind, content in (("markers", {"id": "odd", "new_field": 1}), ("new_kind", {})):
            db.add(KnowledgeChange(kind=kind, entry_id="odd", content=content, base=None,
                                   changed_by="Admin"))
        db.commit()
    with home.app.state.database.read() as db:
        found = home.app.state.knowledge.in_use(db)
    assert found.unusable == {("markers", "odd"), ("new_kind", "odd")}
    assert found.knowledge.markers["potassium"].ranges[0].high == 5.2


def test_bad_files(admin):
    refused(admin.post(FILE, content=b"{}"), 422, "knowledge_faults")
    old = {**SHIPPED, "version": "2020.1.1"}
    refused(admin.post(FILE, content=file_of(old)), 409, "knowledge_old")
    refused(admin.post(FILE, content=b"x" * (5 * 1024 * 1024)), 413, "file_too_large")


def test_large_files_only_from_someone_signed_in(home, admin):
    refused(home.browser().post(FILE, content=b"x" * 100_000), 413, "too_large")


def test_download_can_be_loaded_again(admin):
    ok(new_range(admin, 3.6, 5.2))
    answer = admin.get("/api/admin/knowledge/download")
    package, faults = checks.read_text(answer.content)
    assert not faults and package.version.endswith("-local")
    assert "attachment" in answer.headers["content-disposition"]
    ok(admin.post(FILE, content=answer.content))


def test_preview_counts_results_that_would_change(family):
    owner, admin = family["owner"], family["admin"]
    ok(owner.post(f"/api/people/{family['person']}/results", json={
        "marker_id": "potassium", "value": "5,8", "unit": "mmol/l", "range": "3,5-5,1",
        "date": "2026-01-02"}))
    new = changed("markers", "potassium", limits=[])  # 5.8 is no longer notable
    new["version"] = "2099.1.1"
    assert ok(admin.post(FILE + "/preview", content=file_of(new)))["status_changes"] == 1
