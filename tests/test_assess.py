"""Every rule: when it applies, when it does not, and when there is not enough data."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from blutbild_buddy import records
from blutbild_buddy.assess import Profile, area_of, assess, judge, months_before
from blutbild_buddy.knowledge import checks, store
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.model import Limit, Review

TODAY = date(2026, 12, 1)
WOMAN = Profile(date(1974, 5, 6), "female")
KNOWLEDGE = Knowledge(store.shipped())


def result(marker, value, unit="", range_="", days=0, **more):
    fields = records.read_result(KNOWLEDGE, marker, value, unit, range_)
    one = SimpleNamespace(id=f"{marker}-{days}-{value}", date=TODAY - timedelta(days=days),
                          used=True, name=marker, time=None, **fields)
    one.__dict__.update(more)
    return one


def status(*args, profile=WOMAN, personal=None, **more):
    one = judge(KNOWLEDGE, result(*args, **more), profile, personal)
    return one.status + (f" ({one.reason})" if one.reason else "")


def finding(follow_up="none", due=None, area="liver", id="f1"):
    return SimpleNamespace(id=id, area=area, follow_up=follow_up, due=due, date=TODAY)


def look(results=(), findings=(), knowledge=KNOWLEDGE, personal=None, profile=WOMAN):
    return assess(knowledge, profile, results, findings, personal or {}, TODAY)


def area(area_id, *args, **more):
    found = next(one for one in look(*args, **more).areas if one.id == area_id)
    return found.status, found.reason


def risks(*args, **more):
    return {one.key: one for one in look(*args, **more).risks}


@pytest.mark.parametrize(("marker", "value", "unit", "age", "expected", "notable"), [
    # The app's own ranges, if the report has none.
    ("vitamin_d", "24", "ng/ml", 40, "within", False),
    ("vitamin_d", "16", "ng/ml", 40, "below", False),
    ("vitamin_d", "11", "ng/ml", 40, "below", True),
    ("egfr_ckd_epi", "70", "ml/min/1.73m²", 30, "below", False),
    ("egfr_ckd_epi", "70", "ml/min/1.73m²", 70, "within", False),
    ("egfr_ckd_epi", "55", "ml/min/1.73m²", 70, "below", True),
    ("tsh", "0,2", "mU/l", 40, "below", False), ("tsh", "0,05", "mU/l", 40, "below", True),
])
def test_ranges_of_the_app(marker, value, unit, age, expected, notable):
    profile = Profile(date(TODAY.year - age, 1, 1), "female")
    found = judge(KNOWLEDGE, result(marker, value, unit), profile)
    assert (found.status, found.notable) == (expected, notable)


def test_blood_gases_have_an_area_of_their_own():
    gases = [result("po2", "80", "mmHg", "71-104"), result("lactate", "1", "mmol/l", "0,5-2,2")]
    assert area("breathing", gases) == ("partial", "no_core")
    assert area("kidneys", gases) == ("no_data", "nothing")


# One result

@pytest.mark.parametrize(("args", "expected"), [
    (("potassium", "4", "mmol/l", "3,5-5,1"), "within"),
    (("potassium", "5,2", "mmol/l", "3,5-5,1"), "above"),
    (("potassium", "3,4", "mmol/l", "3,5-5,1"), "below"),
    # "<0.5" is never treated as 0.5.
    (("crp", "<0,5", "mg/l", "<5"), "within"),
    (("crp", "<0,5", "mg/l", "0,3-5"), "unknown (sign)"),
    (("crp", "<0,5", "mg/l", "1-5"), "below"),
    (("egfr_ckd_epi", ">90", "ml/min/1.73m²", ">60"), "within"),
    (("crp", ">200", "mg/l", "<5"), "above"),
    (("urine_protein", "negativ", "", "negativ"), "expected"),
    (("urine_protein", "nicht nachweisbar", "", "negativ"), "expected"),
    (("urine_protein", "Spur", "", "negativ"), "unexpected"),
    (("urine_protein", "Spur", "", "negativ / Spur"), "expected"),
    (("urine_protein", "nicht bestimmbar", "", "negativ"), "unknown (undetermined)"),
    # "Positive" is never bad by itself.
    (("hbs_antibodies", "positiv", "", "positiv"), "unknown (not_judged)"),
    (("hepatitis_a_antibodies", "positiv", "", "negativ"), "unknown (not_judged)"),
    (("hbc_antibodies", "negativ", "", "negativ"), "unknown (not_judged)"),
    (("ana", "1:320", "", "<1:80"), "unexpected"),
    (("ana", "1:40", "", "<1:80"), "expected"),
    (("ana", "1:80", "", "<1:80"), "unexpected"),
    (("ana", "1:80", "", "bis 1:80"), "expected"),
    (("ana", "1:320", "", ""), "unknown (no_range)"),
    (("crp", "s. Kommentar", "mg/l", "<5"), "unknown (not_readable)"),
    (("psa", "9", "µg/l", "<4"), "unknown (not_judged)"),
    (("lipoprotein_a", "28", "mg/dl", ""), "within"),
    (("lipoprotein_a", "31", "mg/dl", ""), "above"),
    (("lipoprotein_a", "0,28", "g/l", ""), "within"),
    (("lipoprotein_a", "76", "nmol/l", ""), "above"),
    # The range depends on the test of the laboratory, so only a printed one counts.
    (("testosterone_free", "50", "pg/ml", ""), "unknown (no_range)"),
    (("testosterone_free", "50", "pg/ml", "70-180"), "below"),
    (("troponin_i", "30", "ng/l", ""), "unknown (no_range)"),
    (("troponin_i", "30", "ng/l", "<26"), "above"),
])
def test_status_of_a_result(args, expected):
    assert status(*args) == expected


@pytest.mark.parametrize(("args", "notable", "act_soon"), [
    (("lipoprotein_a", "45", "mg/dl", ""), False, False),
    (("lipoprotein_a", "51", "mg/dl", ""), True, False),
    (("lipoprotein_a", "120", "nmol/l", ""), False, False),
    (("lipoprotein_a", "126", "nmol/l", ""), True, False),
    # Above the limit of every test, so it is certain without a printed range.
    (("troponin_i", "80", "ng/l", ""), True, True),
    (("troponin_i", "50", "ng/l", "<26"), True, False),
])
def test_limits_that_depend_on_the_unit_or_the_test(args, notable, act_soon):
    found = judge(KNOWLEDGE, result(*args), WOMAN)
    assert (found.status, found.notable, found.act_soon) == ("above", notable, act_soon)


def test_the_gray_zone_of_an_antibody_is_no_range():
    """0.8 to 1.1 is borderline: 0.4 is negative and not "clearly below the range"."""
    for marker, name in (("ccp_antibodies", ""), (None, "Anti-Invented Ig")):
        def one(value, range_, marker=marker, name=name):
            return status(marker, value, "U/ml", range_, name=name)
        assert one("0,4", "0,8-1,1") == one("1,0", "0,8-1,1") == "unknown (gray_zone)"
        assert one("3", "0,8-1,1") == "above"
        assert one("0,4", "<0,8") == one("0,4", "0-0,8") == "within"
    # The amount of a whole class or subclass has a real lower limit.
    assert status("igg", "5", "g/l", "7-16") == "below"
    assert status("igg_subclass_1", "3", "g/l", "4-10") == "below"
    assert status(None, "3", "g/l", "4-10", name="Invented protein") == "below"


def test_the_side_that_means_nothing_is_no_alarm():
    one = judge(KNOWLEDGE, result("diamine_oxidase", "30", "U/ml", "3-10"), WOMAN)
    assert (one.status, one.notable, one.harmless) == ("above", False, True)
    one = judge(KNOWLEDGE, result("diamine_oxidase", "1", "U/ml", "3-10"), WOMAN)
    assert (one.status, one.notable, one.harmless) == ("below", True, False)


@pytest.mark.parametrize(("marker", "name", "expected"), [
    ("borrelia_igg", "", "immunity"), ("hbs_antibodies", "", "immunity"),
    ("ana", "", "immunity"), ("tpo_antibodies", "", "thyroid"),
    ("helicobacter_igg", "", "digestion"), ("psa", "", "other"),
    (None, "Yersinien IgA", "immunity"), (None, "Anti-Invented Ig", "immunity"),
    (None, "Parietalzell-Antikörper", "immunity"),
    (None, "Anti-Xa", "other"), (None, "Antithrombin", "other"), (None, "Invented", "other"),
])
def test_area_of_a_result(marker, name, expected):
    assert area_of(KNOWLEDGE, SimpleNamespace(marker_id=marker, name=name)) == expected


def test_which_range_counts():
    def source(personal=None, **more):
        one = judge(KNOWLEDGE, result("hemoglobin", "12,5", "g/dl", **more), WOMAN, personal)
        return one.used.source, one.status

    personal = SimpleNamespace(low=130, high=160, unit="g/l", expected=None, highest_titer=None)
    assert source(personal, range_="12-16") == ("personal", "below")
    assert source(range_="13-16") == ("printed", "below")
    assert source() == ("default", "within")
    own = Knowledge(store.shipped(), frozenset({"hemoglobin"}))
    one = judge(own, result("hemoglobin", "12,5", "g/dl"), WOMAN)
    assert one.used.source == "local"


def test_no_default_range_without_age_and_sex():
    assert status("hemoglobin", "12,5", "g/dl", profile=Profile()) == "unknown (profile)"
    assert status("hemoglobin", "12,5", "g/dl", profile=Profile(date(1974, 5, 6))) == (
        "unknown (profile)")
    child = Profile(date(2020, 1, 1), "female")
    assert status("hemoglobin", "12,5", "g/dl", profile=child) == "unknown (no_range)"
    assert status("hemoglobin", "12,5", "Bananen") == "unknown (unit)"


def test_checked_limits():
    def of(*args, profile=WOMAN, knowledge=KNOWLEDGE):
        one = judge(knowledge, result(*args), profile)
        return one.notable, one.act_soon, one.urgency_known

    assert of("potassium", "5,3", "mmol/l", "3,5-5,1") == (False, False, True)
    assert of("potassium", "5,6", "mmol/l", "3,5-5,1") == (True, False, True)
    assert of("potassium", "6,1", "mmol/l", "3,5-5,1") == (True, True, True)
    assert of("potassium", "6,1", "mEq/l", "") == (True, True, True)
    # Even if the report says that it is fine, and if no range fits.
    assert of("potassium", "6,1", "mmol/l", "3,5-7") == (True, True, True)
    assert of("potassium", "6,1", "mmol/l", "", profile=Profile()) == (True, True, True)
    # The limits were made for adults.
    child = Profile(date(2020, 1, 1), "female")
    assert of("potassium", "6,1", "mmol/l", "3,5-5,1", profile=child) == (False, False, False)
    # ESR has no limit: 30% beyond the range counts, and urgency is unknown.
    assert of("esr", "22", "mm/h", "<20") == (False, False, False)
    assert of("esr", "27", "mm/h", "<20") == (True, False, False)


@pytest.mark.parametrize("personal", [
    None,
    SimpleNamespace(low=3.5, high=7, unit="mmol/l", expected=None, highest_titer=None),
])
def test_checked_notable_limit_overrides_a_containing_range(personal):
    one = result("potassium", "5.6", "mmol/l", "" if personal else "3.5-7")
    found = look([one], personal={"potassium": personal} if personal else {})
    judged = found.seen[one.id]
    assert (judged.status, judged.notable, judged.act_soon) == ("above", True, False)
    area_found = next(one for one in found.areas if one.id == "kidneys")
    assert (area_found.status, area_found.reason) == ("notable", "notable")
    risk = next(one for one in found.risks if one.key == "outside:potassium")
    assert (risk.urgency, risk.reason, risk.urgency_known) == ("discuss", "notable", True)
    assert len([one for one in found.risks if one.key == "outside:potassium"]) == 1


def test_home_personal_target_does_not_change_current_result_by_notable_flag():
    personal = SimpleNamespace(low=0, high=200, unit="mmHg", expected=None, highest_titer=None)
    notable = result("systolic", "150", "mmHg", "", id="a")
    plain = result("systolic", "99", "mmHg", "", id="b")
    found = look([notable, plain], personal={"systolic": personal})
    assert found.seen[notable.id].status == "within"
    assert not found.seen[notable.id].notable
    assert found.current["systolic"].result.id == plain.id
    assert not found.risks


def test_non_fasting_glucose_never_becomes_notable():
    personal = SimpleNamespace(low=None, high=180, unit="mg/dl", expected=None, highest_titer=None)
    one = result("glucose", "250", "mg/dl", "70-99")
    found = look([one], personal={"glucose": personal})
    judged = found.seen[one.id]
    assert (judged.status, judged.notable, judged.act_soon) == ("above", False, False)
    area_found = next(one for one in found.areas if one.id == "sugar")
    assert area_found.status == "watch"
    risk = next(one for one in found.risks if one.key == "outside:glucose")
    assert (risk.urgency, risk.reason) == ("watch", "once")


def test_urgency_is_known_only_on_the_final_side():
    review = Review(state="checked", source="test", reviewer="source-check", date=date.today())
    marker = next(one for one in store.shipped().markers if one.id == "testosterone_free")
    plain = marker.model_copy(update={"limits": [
        Limit(level="act_soon", side="above", value=100, unit="pg/ml", review=review),
        Limit(level="notable", side="below", value=10, unit="pg/ml", review=review),
    ]})
    package = store.with_entry(store.shipped(), "markers", plain)
    assert not checks.check(package)
    one = result("testosterone_free", "5", "pg/ml", "")
    found = look([one], knowledge=Knowledge(package))
    assert found.seen[one.id].status == "below"
    assert not found.seen[one.id].urgency_known
    risk = next(one for one in found.risks if one.key == "outside:testosterone_free")
    assert (risk.urgency_known, risk.without_limit) == (False, ["testosterone_free"])


def test_grouped_blood_pressure_risk_keeps_unknown_urgency():
    package = store.shipped()
    diastolic = next(one for one in package.markers if one.id == "diastolic")
    plain = diastolic.model_copy(update={"limits": [
        one.model_copy(update={"review": one.review.model_copy(update={"state": "unchecked"})})
        if one.level == "act_soon" else one for one in diastolic.limits
    ]})
    package = store.with_entry(package, "markers", plain)
    assert not checks.check(package)
    found = look([result("systolic", "160", "mmHg"), result("diastolic", "100", "mmHg")],
                 knowledge=Knowledge(package))
    risk = next(one for one in found.risks if one.key == "outside:systolic")
    assert (risk.urgency_known, risk.without_limit) == (False, ["diastolic"])


def test_unchecked_ranges_and_limits_never_alarm():
    marker = KNOWLEDGE.markers["potassium"]
    plain = marker.model_copy(update={
        "ranges": [one.model_copy(update={"review": Review()}) for one in marker.ranges],
        "limits": [one.model_copy(update={"review": Review()}) for one in marker.limits]})
    package = store.with_entry(store.shipped(), "markers", plain)
    one = judge(Knowledge(package), result("potassium", "9", "mmol/l"), WOMAN)
    assert (one.status, one.notable, one.act_soon) == ("above", False, False)
    assert not one.used.checked
    containing = judge(Knowledge(package), result("potassium", "5.6", "mmol/l", "3.5-7"), WOMAN)
    assert (containing.status, containing.notable, containing.act_soon) == ("within", False, False)


# Areas

LIVER = [result("alt", "20", "U/l"), result("ggt", "20", "U/l")]


def test_area_unremarkable():
    assert area("liver", LIVER) == ("fine", "fine")
    assert area("liver", LIVER[:1]) == ("partial", "core_missing")
    assert area("liver") == ("no_data", "nothing")
    # Never complete if something is unclear or not used.
    unclear = [LIVER[0], result("ggt", "s. Kommentar", "U/l")]
    assert area("liver", unclear) == ("partial", "core_unclear")
    unused = [LIVER[0], result("ggt", "20", "U/l", used=False)]
    assert area("liver", unused) == ("partial", "core_missing")
    assert area("liver", unclear[1:]) == ("not_judged", "core_missing")


def test_area_without_core_markers_is_fine_so_far():
    assert area("hormones", [result("prolactin", "10", "ng/ml")]) == ("partial", "no_core")
    assert area("hormones", [result("prolactin", "s. Kommentar", "ng/ml")]) == (
        "not_judged", "core_unclear")


def test_old_values_in_an_area_with_new_ones():
    good, bad = (result("ggt", value, "U/l", days=4000) for value in ("20", "300"))
    assert area("liver", [LIVER[0], good]) == ("partial", "core_missing")
    assert area("liver", [LIVER[0], bad]) == ("outdated", "was_outside")
    assert area("liver", [good]) == ("outdated", "outdated")


def test_area_notable():
    high = [LIVER[0], result("ggt", "200", "U/l")]
    assert area("liver", high) == ("notable", "notable")
    assert area("liver", high, [finding("needed")])[0] == "notable"
    found = next(one for one in look(high, [finding("needed")]).areas if one.id == "liver")
    assert found.findings == ["f1"] and found.markers == ["ggt"]


def test_area_open_finding():
    assert area("liver", LIVER, [finding("needed")]) == ("finding", "finding")
    assert area("liver", LIVER, [finding("planned")]) == ("fine", "fine")
    assert area("liver", [], [finding("needed")]) == ("finding", "finding")


def test_area_worth_watching():
    assert area("liver", [LIVER[0], result("ggt", "40", "U/l")]) == ("watch", "outside")
    assert area("urine", [result("urine_nitrite", "positiv")]) == ("watch", "outside")
    rising = [LIVER[0]] + [result("ggt", value, "U/l", days=days)
                           for value, days in (("30", 200), ("33", 100), ("36", 0))]
    assert area("liver", rising) == ("watch", "trend")


def test_area_outdated():
    assert area("liver", [LIVER[0], result("ggt", "20", "U/l", days=400)]) == (
        "partial", "core_missing")
    assert area("liver", [result("ggt", "200", "U/l", days=400)]) == ("outdated", "outdated")
    assert area("heart", [result("ck", "100", "U/l", days=400)]) == ("outdated", "outdated")


def test_a_result_that_is_not_judged_does_not_change_an_area():
    borrelia = result("borrelia_igg", "4", "U/ml", "<10")
    assert area("immunity", [borrelia]) == ("not_judged", "core_missing")
    assert area("immunity", [borrelia, result("crp", "1", "mg/l", "<5", days=900)]) == (
        "outdated", "outdated")
    assert area("immunity", [borrelia, result("crp", "1", "mg/l", "<5")]) == ("fine", "fine")
    # Above the range, but only low values mean something here.
    assert area("digestion", [result("diamine_oxidase", "30", "U/ml", "3-10")]) == (
        "partial", "no_core")


def test_names_that_nobody_knows_are_not_judged_but_they_are_data():
    def strange(name, days=0):
        return result(None, "positiv", "", "negativ", days=days, name=name)
    assert area("immunity", [strange("Anti-Invented Ig")]) == ("not_judged", "unknown_names")
    assert area("other", [strange("Invented enzyme")]) == ("not_judged", "unknown_names")
    assert area("immunity", [strange("Invented enzyme")]) == ("no_data", "nothing")
    unused = result(None, "1", name="Invented enzyme", used=False)
    assert area("other", [unused]) == ("no_data", "nothing")
    # Old ones say nothing about today, and new ones do not hide old results.
    assert area("other", [strange("Invented enzyme", 400)]) == ("outdated", "outdated")
    crp = result("crp", "1", "mg/l", "<5", days=900)
    assert area("immunity", [strange("Anti-Invented Ig"), crp]) == ("outdated", "outdated")
    borrelia = result("borrelia_igg", "4", "U/ml", "<10", days=900)
    assert area("immunity", [borrelia]) == ("outdated", "outdated")
    assert area("immunity", [borrelia, strange("Anti-Invented Ig")]) == (
        "not_judged", "unknown_names")


def test_area_nothing_open():
    assert area("liver", [], [finding("none")]) == ("nothing_open", "nothing_open")


def test_a_later_normal_result_ends_the_alarm():
    line = [LIVER[0], result("ggt", "200", "U/l", days=100), result("ggt", "20", "U/l")]
    assert area("liver", line) == ("fine", "fine")
    # The same day with times: the later sample counts.
    timed = [result("potassium", "5,3", "mmol/l", "3,5-5,1", time="08:10"),
             result("potassium", "4,5", "mmol/l", "3,5-5,1", time="14:30")]
    assert "outside:potassium" not in risks(timed)
    assert "outside:potassium" in risks([timed[0], result("potassium", "4,4", "mmol/l",
                                                          "3,5-5,1")])
    # On the same day the worse one counts.
    line = [LIVER[0], result("ggt", "200", "U/l"), result("ggt", "20", "U/l")]
    assert area("liver", line) == ("notable", "notable")


def test_low_does_not_matter_where_only_high_means_something():
    assert area("liver", [LIVER[0], result("ggt", "3", "U/l", "10-40")])[0] != "watch"
    assert risks([result("ggt", "3", "U/l", "10-40")]) == {}


# Risks

def test_risk_outside_range():
    one = risks([result("ggt", "40", "U/l")])["outside:ggt"]
    assert (one.urgency, one.reason, one.urgency_known) == ("watch", "once", False)
    two = [result("ggt", "41", "U/l", days=100), result("ggt", "40", "U/l")]
    assert risks(two)["outside:ggt"].urgency == "discuss"
    assert risks([result("ggt", "80", "U/l")])["outside:ggt"].reason == "notable"
    assert risks([result("potassium", "6,5", "mmol/l")])["outside:potassium"].urgency == "act"
    assert risks([result("potassium", "4", "mmol/l")]) == {}
    assert risks([result("potassium", "s. Kommentar", "mmol/l")]) == {}


def trend(*values, marker="ggt", unit="U/l"):
    return [result(marker, value, unit, days=100 * (len(values) - number))
            for number, value in enumerate(values)]


def test_risk_trend():
    assert risks(trend("30", "33", "36"))["trend:ggt"].reason == "above"
    assert risks(trend("36", "33", "36")) == {}  # not in a row
    assert risks(trend("10", "15", "20")) == {}  # far away from the limit
    assert risks(trend("33", "36")) == {}  # not enough data
    assert risks(trend("30", "<33", "36")) == {}  # "<" is no value for a trend
    # In a narrow range such as sodium, a normal value is not "near the limit".
    assert risks(trend("139", "140", "141", marker="sodium", unit="mmol/l")) == {}
    assert risks(trend("142", "143", "144", marker="sodium", unit="mmol/l"))


def test_each_unit_has_its_own_trend():
    percent = trend("71", "73", "75", marker="neutrophils", unit="%")
    cells = trend("4,1", "4,3", "4,0", marker="neutrophils", unit="10³/µl")
    found = risks([*percent, *cells])
    assert list(found) == ["trend:neutrophils"]
    assert found["trend:neutrophils"].results == [one.id for one in percent]
    # It does not matter which of the two units decides about the status.
    rising = trend("7,1", "7,3", "7,5", marker="neutrophils", unit="10³/µl")
    quiet = trend("60", "61", "62", marker="neutrophils", unit="%")
    assert list(risks([*quiet, *rising])) == ["trend:neutrophils"]
    # The same movement in both units is one point, two different ones are two.
    both = risks([*percent, *rising])
    assert list(both) == ["trend:neutrophils"]
    assert set(both["trend:neutrophils"].results) == {one.id for one in [*percent, *rising]}
    falling = trend("1,9", "1,7", "1,6", marker="neutrophils", unit="10³/µl")
    assert {key: one.reason for key, one in risks([*percent, *falling]).items()} == {
        "trend:neutrophils": "above", "trend:neutrophils:below": "below"}
    # Values of two units are never one line.
    assert risks([*percent[:2], *trend("7,5", marker="neutrophils", unit="10³/µl")]) == {}


def test_the_trend_of_an_old_unit_is_over():
    old = [result("lipoprotein_a", value, "nmol/l", days=days)
           for value, days in (("69", 300), ("71", 200), ("73", 100))]
    assert list(risks(old)) == ["trend:lipoprotein_a"]
    assert risks([*old, result("lipoprotein_a", "10", "mg/dl")]) == {}


def test_the_main_unit_decides_between_equal_results():
    for first, second in (("%", "10³/µl"), ("10³/µl", "%")):
        value = {"%": "60", "10³/µl": "4,1"}
        seen = look([result("neutrophils", value[one], one) for one in (first, second)])
        assert seen.current["neutrophils"].result.unit == "%"
    worse = look([result("neutrophils", "60", "%"), result("neutrophils", "9", "10³/µl")])
    assert worse.current["neutrophils"].result.unit == "10³/µl"


def test_risk_clear_change():
    def of(*values):
        return risks(trend(*values, marker="creatinine", unit="mg/dl"))

    assert of("0,6", "0,8")["change:creatinine"].reason == "rise"
    assert of("0,7", "0,8") == {}
    assert of("0,8") == {}
    assert "change:creatinine" not in of("1,5", "0,8")  # normal again
    # There is no checked number for GGT.
    assert "change:ggt" not in risks(trend("5", "30"))


def test_risk_pattern():
    pair = [result("ferritin", "5", "µg/l"), result("hemoglobin", "11,5", "g/dl")]
    found = risks(pair)
    # The single results are part of the pattern and not listed again.
    assert set(found) == {"pattern:ferritin_and_hemoglobin_low"}
    one = found["pattern:ferritin_and_hemoglobin_low"]
    assert one.urgency == "discuss"
    assert (one.urgency_known, one.without_limit) == (False, ["ferritin"])  # not hemoglobin
    assert set(risks(pair[:1])) == {"outside:ferritin"}
    normal = [pair[0], result("hemoglobin", "13", "g/dl")]
    assert set(risks(normal)) == {"outside:ferritin"}
    apart = [pair[0], result("hemoglobin", "11,5", "g/dl", days=200)]
    assert "pattern:ferritin_and_hemoglobin_low" not in risks(apart)


def test_unchecked_patterns_are_not_used():
    pair = [result("crp", "9", "mg/l"), result("esr", "50", "mm/h")]
    assert set(risks(pair)) == {"outside:crp", "outside:esr"}


def test_risk_missing_check():
    old = [result("ggt", "20", "U/l", days=400), result("alt", "20", "U/l", days=500)]
    found = risks(old)
    assert set(found) == {"missing:liver"}  # one entry for the area, not one per marker
    assert found["missing:liver"].markers == ["alt", "ggt"]
    assert risks(LIVER) == {} and risks() == {}


@pytest.mark.parametrize(("follow_up", "due", "expected"), [
    ("needed", None, ("discuss", "needed")),
    ("needed", TODAY + timedelta(days=200), ("discuss", "needed")),
    ("needed", TODAY + timedelta(days=60), ("act", "due")),
    ("needed", TODAY - timedelta(days=1), ("act", "overdue")),
    ("planned", TODAY - timedelta(days=1), ("act", "overdue")),
    ("planned", TODAY + timedelta(days=60), None),
    ("none", None, None),
])
def test_risk_written_finding(follow_up, due, expected):
    found = risks([], [finding(follow_up, due)])
    assert (found and (found["finding:f1"].urgency, found["finding:f1"].reason) or None) == expected


def test_risks_are_sorted_by_urgency():
    found = look([result("potassium", "6,5", "mmol/l"), result("ggt", "40", "U/l"),
                  result("crp", "9", "mg/l")], [finding("needed")]).risks
    assert [one.urgency for one in found] == sorted(
        (one.urgency for one in found), key=["act", "discuss", "watch"].index)
    assert len(found) == 4


def test_months():
    assert months_before(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert months_before(date(2026, 1, 15), 12) == date(2025, 1, 15)
    assert months_before(date(2026, 12, 31), 3) == date(2026, 9, 30)


SAID = {"date": "2026-12-01", "note": "Weight training the day before", "by": "Olga"}


def test_a_clarified_result_needs_no_attention_but_keeps_its_status():
    high = result("ck", "1500", "U/l", clarified=SAID)
    found = look([high])
    assert (found.seen[high.id].status, found.seen[high.id].act_soon) == ("above", True)
    assert found.risks == [] and [one.key for one in found.settled] == ["outside:ck"]
    heart = next(one for one in found.areas if one.id == "heart")
    assert (heart.status, heart.clarified) == ("clarified", ["ck"])
    # Without the explanation it is as before.
    assert risks([result("ck", "1500", "U/l")])["outside:ck"].urgency == "act"


def test_a_new_result_brings_the_alert_back():
    old = result("ck", "600", "U/l", days=30, clarified=SAID)
    found = look([old, result("ck", "500", "U/l")])
    assert [(one.key, one.urgency) for one in found.risks] == [("outside:ck", "discuss")]
    assert found.settled == [] and area("heart", [old, result("ck", "500", "U/l")])[0] == "notable"
    found = look([old, result("ck", "100", "U/l")])
    assert found.risks == found.settled == []


def test_a_clarified_result_does_not_hide_others():
    said = result("ck", "600", "U/l", clarified=SAID)
    assert area("heart", [said, result("ck_mb", "90", "U/l")]) == ("notable", "notable")
    # What is missing is still named beside it.
    liver = look([result("ggt", "400", "U/l", clarified=SAID), result("ast", "20", "U/l")]).areas
    found = next(one for one in liver if one.id == "liver")
    assert (found.status, found.reason, found.clarified) == ("partial", "core_missing", ["ggt"])
    # And with all core markers it is not simply "unremarkable".
    assert area("liver", [LIVER[0], result("ggt", "400", "U/l", clarified=SAID)]) == (
        "clarified", "clarified")


def test_a_pattern_is_settled_when_all_its_unusual_results_are():
    def pair(ferritin, hemoglobin):
        return [result("ferritin", "9", "µg/l", clarified=ferritin),
                result("hemoglobin", "11,5", "g/dl", clarified=hemoglobin)]
    key = "pattern:ferritin_and_hemoglobin_low"
    one = risks(pair(SAID, None))[key]
    assert len(one.to_clarify) == 2
    found = look(pair(SAID, SAID))
    assert found.risks == [] and key in [one.key for one in found.settled]


def test_blood_pressure_cannot_be_clarified():
    found = risks([result("systolic", "160", "mmHg"), result("diastolic", "100", "mmHg")])
    assert found["outside:systolic"].to_clarify == []
