"""The unit in which an account wants to see a marker.

Only what is shown changes. What a report printed stays saved as it is, and status, risks and
texts are worked out from that.
"""

from blutbild_buddy.assess import in_unit
from blutbild_buddy.glucose import CONTEXTS, marker_id
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.model import Marker

GLUCOSE = ("glucose", "glucose_fasting", *(marker_id(one) for one in CONTEXTS))
# Markers that are compared with each other share one choice.
FAMILIES = (GLUCOSE, (
    "total_cholesterol", "ldl_cholesterol", "hdl_cholesterol", "non_hdl_cholesterol",
    "vldl_cholesterol", "triglycerides"))
# As laboratories print them: 48 mmol/mol and 6.5 %.
# Scales show one decimal place.
_PLACES = {("hba1c", "%"): 1, ("hba1c", "mmol/mol"): 0, ("weight", "kg"): 1, ("weight", "lb"): 1}


def family(marker: str) -> tuple[str, ...]:
    return next((one for one in FAMILIES if marker in one), (marker,))


def choices(knowledge: Knowledge, marker: Marker) -> list[str]:
    """Units with a checked conversion into another one that gives another number."""
    return [one for one in marker.units if any(
        in_unit(knowledge, marker, 1, one, other) not in (None, 1)
        for other in marker.units if other != one)]


def converted(knowledge: Knowledge, marker: Marker | None, value: float | None,
              source: str | None, to: str | None) -> float | None:
    """The number to show, without more digits than the conversion can promise."""
    if marker is None or value is None:
        return None
    found = in_unit(knowledge, marker, value, source, to)
    if found is None or source == to:
        return found
    if (marker.id, to) in _PLACES:
        return round(found, _PLACES[marker.id, to])
    same = knowledge.units[source].dimension == knowledge.units[to].dimension
    digits = max(6 if same else 3, len(str(int(abs(found)))))
    return float(f"{found:.{digits}g}")


def show(knowledge: Knowledge, chosen: dict[str, str], name: str | None, out: dict) -> dict:
    """`out` with `value`, `unit` and `range` in the chosen unit, and as it was in `original`."""
    unit, marker = chosen.get(name), knowledge.markers.get(name)
    if not unit or out["unit"] == unit:
        return out
    value = converted(knowledge, marker, out["value"], out["unit"], unit)
    if value is None:
        return out
    shown = out | {"value": value, "unit": unit,
                   "original": {"value": out["value"], "unit": out["unit"]}}
    if bounds := out.get("range"):
        shown["original"]["range"] = bounds
        shown["range"] = bounds | {"unit": unit} | {
            side: converted(knowledge, marker, bounds[side], bounds["unit"], unit)
            for side in ("low", "high")}
    if "same" in out:
        shown["same"] = {"value": value, "unit": unit}
    return shown


def glucose_unit(knowledge: Knowledge, chosen: dict[str, str], readings: list,
                 results: list) -> str:
    """For everything about blood glucose that has no unit of its own."""
    if chosen.get("glucose") in knowledge.units:
        return chosen["glucose"]
    if readings:
        return readings[-1].unit
    return next((one.unit for one in reversed(results)
                 if one.marker_id in GLUCOSE and one.kind == "number" and one.unit), "mg/dl")
