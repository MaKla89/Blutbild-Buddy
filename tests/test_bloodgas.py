"""Arterial or venous: what the report says, which ranges it prints, and the values."""

import pytest
from conftest import ok
from test_reports import get, upload

from blutbild_buddy import bloodgas, samples

ARTERIAL = {"PO2": ("75 - 100", "mmHg"), "O2S": ("94 - 98", "%")}
LOW, HIGH = ("41,0", "72"), ("88,0", "97")


@pytest.fixture
def owner(family):
    return family["owner"]


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


def found(values=LOW, said="", ranges=ARTERIAL, names=("PO2", "O2S"), note="BLUTTYP", **printed):
    entries = [{
        "kind": "value", "questions": [],
        "content": {"marker_id": marker, "value": value, "unit": ranges[key][1],
                    "range": ranges[key][0]},
        "printed": {"name": name, "value": value, "unit": ranges[key][1], "sample": ""} | printed}
        for name, key, marker, value in zip(names, ("PO2", "O2S"), ("po2", "oxygen_saturation"),
                                            values, strict=True)]
    if said:
        entries.append({"kind": "value", "questions": [],
                        "content": {"marker_id": None, "value": said, "unit": "", "range": ""},
                        "printed": {"name": note, "value": said, "unit": "", "sample": ""}})
    return entries


def look(**more):
    """(what is asked about, the markers afterwards)"""
    entries = found(**more)
    asked = [(one["said"], one["ranges"], one["values"]) for one in bloodgas.compare(entries)]
    return asked, [one["content"]["marker_id"] for one in entries[:2]]


NORMAL, MARKED = ["po2", "oxygen_saturation"], ["po2_venous", "oxygen_saturation_venous"]
VENOUS_RANGES = {"PO2": ("35 - 50", "mmHg"), "O2S": ("60 - 80", "%")}
NONE = {"PO2": ("", "mmHg"), "O2S": ("", "%")}


def test_what_fits_together_is_no_question():
    assert look(values=HIGH, said="arteriell") == ([], NORMAL)
    assert look(values=HIGH) == ([], NORMAL)
    assert look(values=LOW, said="venös", ranges=VENOUS_RANGES) == ([], MARKED)
    assert look(values=LOW, said="venös", ranges=NONE) == ([], MARKED)
    assert look(values=LOW, ranges=VENOUS_RANGES) == ([], MARKED)
    # Low, but not typical for venous blood: that is a real finding, and no question.
    assert look(values=("58,0", "89")) == ([], NORMAL)
    # The two values contradict each other.
    assert look(values=("41,0", "95")) == ([], NORMAL)
    assert look(values=("48,0", "84"), said="arterialisiertes Kapillarblut") == ([], NORMAL)


def test_contradictions_are_asked_about_and_change_nothing():
    assert look(said="venös") == ([("venous", "arterial", "venous")], NORMAL)
    assert look(said="venös", values=HIGH, ranges=NONE) == (
        [("venous", None, "arterial")], NORMAL)
    assert look(said="arteriell") == ([("arterial", "arterial", "venous")], NORMAL)
    assert look() == ([(None, "arterial", "venous")], NORMAL)
    assert look(ranges=NONE) == ([(None, None, "venous")], NORMAL)


def test_kilopascal_and_fractions():
    ranges = {"PO2": ("10,0 - 13,3", "kPa"), "O2S": ("0,94 - 0,98", "")}
    assert look(values=("5,5", "0,72"), ranges=ranges)[0] == [(None, "arterial", "venous")]
    assert look(values=("11,8", "0,97"), ranges=ranges) == ([], NORMAL)


@pytest.mark.parametrize("more", [
    {"note": "Type de sang", "said": "veineux"}, {"note": "Muestra", "said": "sangre venosa"},
    {"heading": "Blutgase venös"}, {"column": "ven. 08:10"}, {"names": ("pO2 ven.", "sO2 ven.")}])
def test_where_it_can_be_printed(more):
    assert look(**more)[0] == [("venous", "arterial", "venous")]


@pytest.mark.parametrize(("text", "kind"), [
    ("zentralvenös", "venous"), ("Arterial blood", "arterial"), ("artériel", "arterial"),
    ("kapillär", "capillary"), ("żylna", "venous"), ("Art der Probe", None), ("", None),
    ("vereinzelt", None), ("arteriell/venös", None)])
def test_words(text, kind):
    assert bloodgas.kind_in(text) == kind


def test_notes_and_results():
    assert bloodgas.is_note("Muestra", "sangre venosa") and bloodgas.is_note("BLUTTYP", "x")
    assert not bloodgas.is_note("Befund", "arterielle Hypertonie")
    assert not bloodgas.is_note("PO2", "41,0")


GASES = samples.Sample("gases", "Alex Sample", "", "", "09.06.2026", "", [
    ("Blutgase",),
    ("PO2", ["41,0"], "75 - 100", "mmHg"), ("O2S", ["72"], "94 - 98", "%"),
    ("QPO2/FO2", ["195"], "> 300", "mmHg"), ("Kalium", ["4,0"], "3,5 - 5,1", "mmol/l"),
    ("BLUTTYP", ["venös"], "", "")])


@pytest.mark.parametrize(("answer", "markers", "status"), [
    ("venous", {"po2_venous", "oxygen_saturation_venous", "horovitz_venous"}, "unknown"),
    ("arterial", {"po2", "oxygen_saturation", "horovitz"}, "below"),
    (None, {"po2", "oxygen_saturation", "horovitz"}, "below")])
def test_the_answer_decides(owner, base, home, model, answer, markers, status):
    from fake_model import copied
    model.otherwise = copied(GASES)
    report = upload(owner, base, GASES)
    home.work()
    shown = get(owner, base, report)
    # One question for the sample, and none for its values.
    assert shown["open"] == 1 and not any(one["questions"] for one in shown["items"])
    [question] = shown["head"]["questions"]
    [sample] = question["samples"]
    assert (question["code"], sample["said"], sample["examples"]) == (
        "blood_kind", "venous", ["PO2: 41,0 mmHg", "O2S: 72 %"])
    ok(owner.put(f"{base}/reports/{report}", json={
        "date": shown["date"], "confirmed": True,
        "blood": {sample["id"]: answer} if answer else {}}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    saved = {one["marker_id"]: one for one in ok(owner.get(f"{base}/results"))["results"]}
    assert set(saved) == markers | {"potassium"}
    assert {saved[one]["status"] for one in markers} == {status}
    detail = ok(owner.get(f"{base}/results/{saved[min(markers, key=len)]['id']}"))
    assert detail["printed"]["range"]  # what was printed is never lost
