"""Does the maths for the language model, and works out common values by itself.

The model only names a formula. Measured values stand in it as references such as [R3], so
that they are always the saved ones. Plain numbers are the fixed ones of the formula.
"""

import ast
import math
import operator
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from blutbild_buddy import numbers

_LINE = re.compile(r"^[^\w\n]*CALC\b[*`:\s]*([^\n]+)$", re.MULTILINE)
_NAME = re.compile(r"\[\s*(R\d+|AGE|HEIGHT|WEIGHT)\s*\]|\b(R\d+|AGE|HEIGHT|WEIGHT)\b")
_TWO = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow}
_FUNCTIONS = {"sqrt": (math.sqrt, 1), "ln": (math.log, 1), "log10": (math.log10, 1),
              "exp": (math.exp, 1), "min": (min, 2), "max": (max, 2)}
LONGEST = 300
_YEARS = "2009 2021"  # in names such as "eGFR CKD-EPI 2021"

# Common values that need no question to the model: name, formula, unit of every marker.
# HOMA-IR and FIB-4 were compared by an AI on 2026-12-28 with table 1 of
# https://pmc.ncbi.nlm.nih.gov/articles/PMC9860755/, never by a doctor. FIB-4 is for adults.
# The other two are only a difference and a ratio.
COMMON = (
    ("Non-HDL", "non_hdl_cholesterol", "{total_cholesterol} - {hdl_cholesterol}",
     {"total_cholesterol": "mg/dl", "hdl_cholesterol": "mg/dl"}, "mg/dl"),
    ("HOMA-IR", "homa_index", "{glucose_fasting} * {insulin_fasting} / 405",
     {"glucose_fasting": "mg/dl", "insulin_fasting": "mU/l"}, ""),
    ("AST/ALT (De Ritis)", None, "{ast} / {alt}", {"ast": "U/l", "alt": "U/l"}, ""),
    ("FIB-4", None, "[AGE] * {ast} / ({platelets} * sqrt({alt}))",
     {"ast": "U/l", "alt": "U/l", "platelets": "10³/µl"}, ""),
)
# For adults: the first upper limit that is not reached. Compared by an AI on 2026-12-28 with the
# WHO, https://apps.who.int/nutrition/landscape/help.aspx?helpid=420, never by a doctor.
_BMI = ((18.5, "underweight"), (25, "normal weight"), (30, "overweight"), (math.inf, "obesity"))


class Impossible(Exception):
    """Says why, for the model."""


@dataclass(frozen=True)
class Value:
    number: float
    shown: str  # with its unit
    day: date | None = None


@dataclass(frozen=True)
class Request:
    label: str
    formula: str


@dataclass(frozen=True)
class Result:
    request: Request
    number: float

    def shown(self, language: str) -> str:
        return rounded(self.number, language)

    def ways(self) -> str:
        """Every sensible way to round it, for the check of the numbers."""
        return " ; ".join([*(f"{self.number:.{places}f}" for places in range(4)),
                           self.shown("en")])


def rounded(value: float, language: str) -> str:
    size = abs(value)
    text = f"{value:.{0 if size >= 100 else 1 if size >= 10 else 2}f}"
    if size and not float(text):
        text = f"{value:.2g}"
    return text.replace(".", ",") if language == "de" else text


def requests(text: str) -> list[Request]:
    """The lines "CALC name = formula". A result that the model added is ignored."""
    found = []
    for line in _LINE.findall(text):
        label, *rest = (one.strip(" `") for one in line.split("="))
        found.append(Request(label if rest else "", rest[0] if rest else label))
    return list(dict.fromkeys(found))


def without_requests(text: str) -> str:
    return _LINE.sub("", text).strip()


def names(formula: str) -> list[str]:
    return list(dict.fromkeys(one or other for one, other in _NAME.findall(formula)))


def run(request: Request, values: dict[str, Value], given: Iterable[float] = ()) -> Result:
    """`given`: numbers that the person wrote, such as "if I weighed 95 kg"."""
    formula = request.formula
    if len(formula) > LONGEST:
        raise Impossible("the formula is too long")
    if len(request.label) > 60 or numbers.strange(request.label, _YEARS):
        raise Impossible("the name must be short and without values")
    used = names(formula)
    unknown = [one for one in used if one not in values]
    if unknown:
        raise Impossible(f"{', '.join(unknown)} is not known as an exact number")
    plain = _NAME.sub(lambda match: match[1] or match[2], formula)
    plain = plain.replace("^", "**").replace("×", "*").replace("·", "*").replace("÷", "/")
    try:
        tree = ast.parse(plain.replace("−", "-").strip(), mode="eval").body
        if not used and not {float(one.value) for one in ast.walk(tree)
                             if isinstance(one, ast.Constant)} & {*given}:
            raise Impossible("it uses no value of this person")
        number = _work_out(tree, values)
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError,
            MemoryError) as error:
        raise Impossible("the formula cannot be read or has no result. Allowed are + - * / ^, "
                         "brackets, sqrt, ln, log10, exp, min(a, b), max(a, b), references, and "
                         "numbers with a decimal point and without units") from error
    if not math.isfinite(number):
        raise Impossible("it has no result")
    return Result(request, number)


def _work_out(node: ast.AST, values: dict[str, Value]) -> float:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in values:
        return float(values[node.id].number)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        inner = _work_out(node.operand, values)
        return -inner if isinstance(node.op, ast.USub) else inner
    if isinstance(node, ast.BinOp) and type(node.op) in _TWO:
        found = _TWO[type(node.op)](_work_out(node.left, values), _work_out(node.right, values))
        return float(found)  # refuses complex numbers with a TypeError
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        function, count = _FUNCTIONS.get(node.func.id, (None, 0))
        if function and len(node.args) == count:
            return float(function(*(_work_out(one, values) for one in node.args)))
    raise ValueError


def written(result: Result, values: dict[str, Value], language: str) -> str:
    """The whole calculation for people, with the references behind the values."""
    def value(match) -> str:
        name = match[1] or match[2]
        return values[name].shown + (f" [{name}]" if name.startswith("R") else "")

    formula = result.request.formula
    if language == "de":
        # "min(a, 1)" keeps its comma apart from the decimal ones.
        formula = re.sub(r"(?<=\d)\.(?=\d)", ",", re.sub(r",\s*", "; ", formula))
    formula = _NAME.sub(value, formula.replace("**", "^").replace("*", "×"))
    label = f"{result.request.label} = " if result.request.label else ""
    return f"{label}{formula} = {result.shown(language)}"


def bmi(height_cm: float, weight_kg: float, age: float | None, language: str) -> str:
    number = round(weight_kg / (height_cm / 100) ** 2, 1)
    text = (f"BMI: {rounded(number, language)} kg/m², calculated by the app from height and "
            "weight")
    if age is not None and age < 18:
        return f"{text}. The limits for adults do not apply at this age."
    name = next(name for limit, name in _BMI if number < limit)
    return f"{text}. For adults this counts as {name}."
