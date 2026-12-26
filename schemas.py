import math
import re

from pydantic import BaseModel, Field, model_validator


# ── Table layout (column-confusion guard) ────────────────────────────────────
# The extractor's characteristic failure: a lab report table has several numeric
# columns (often one per draw date) plus ONE reference column, and a vision
# model silently reads the reference cell as the measurement. The fix is
# structural — the model must first declare which columns exist and what each
# one means, and every entry must name the result column it came from. Roles
# are normalised because models word them inconsistently (German/English,
# "Ref.", "Normbereich", …).
_COLUMN_ROLE_ALIASES = {
    "name": "name", "bezeichnung": "name", "parameter": "name", "test": "name",
    "analyse": "name", "biomarker": "name", "marker": "name", "label": "name",
    "result": "result", "value": "result", "messwert": "result", "wert": "result",
    "messergebnis": "result", "ergebnis": "result", "measured": "result",
    "measurement": "result",
    "reference": "reference", "ref": "reference", "referenz": "reference",
    "referenzbereich": "reference", "references": "reference",
    "reference range": "reference", "sollbereich": "reference",
    "normbereich": "reference", "norm": "reference", "target": "reference",
    "unit": "unit", "einheit": "unit", "uom": "unit",
    "flag": "flag", "status": "flag", "hinweis": "flag", "note": "flag",
    "abnormal": "flag", "abnormality": "flag",
}


def _normalise_column_role(raw: object) -> str:
    """Map a free-form role word to one of name|result|reference|unit|flag|other."""
    key = str(raw or "").strip().lower()
    if key in _COLUMN_ROLE_ALIASES:
        return _COLUMN_ROLE_ALIASES[key]
    compact = key.replace("_", "").replace("-", "").replace(" ", "")
    if compact in _COLUMN_ROLE_ALIASES:
        return _COLUMN_ROLE_ALIASES[compact]
    # Prefix match either way: "reference value" → reference, "result column" → result.
    for alias, role in _COLUMN_ROLE_ALIASES.items():
        if compact and (compact.startswith(alias) or alias.startswith(compact)):
            return role
    return "other"


# ── German-aware number parsing ──────────────────────────────────────────────
# German lab reports print "13,18" (decimal comma) and "250.000" (thousands
# dot); the LLM sometimes passes these through verbatim and sometimes rewrites
# them English-style. Every place that turns printed text into a number goes
# through parse_number() so they can never disagree on what "7.500" means.

# Per-volume cell counts printed WITHOUT a scale prefix: their values are large
# integers (Leukozyten 7.500 /µl, Thrombozyten 250.000 /µl), so a "x.yyy" there
# is a thousands group. Scaled count units (Tsd/µl, /nl, G/l, 10^3/µl) are NOT
# listed — their values are small decimals (7,5 Tsd/µl).
_COUNT_UNITS = {"/µl", "/μl", "/ul", "/mm3", "/mm³"}
_NUMBER_BODY = re.compile(r"\d[\d.,]*")
_DOT_GROUPS = re.compile(r"\d{1,3}(?:\.\d{3})+")
_COMMA_GROUPS = re.compile(r"\d{1,3}(?:,\d{3})+")


def _is_count_unit(unit: str | None) -> bool:
    return bool(unit) and re.sub(r"\s+", "", str(unit)).lower() in _COUNT_UNITS


def _dot_is_thousands(body: str) -> bool:
    """True when a '.'-only number is unambiguously thousands-grouped.

    '1.234.567' (several groups) and '12.500' / '250.000' (a 2–3 digit integer
    part with exactly three decimals — implausible precision for a lab value)
    are thousands. '1.250' (single-digit integer part) is ambiguous and
    '0.250' (leading zero) is always a decimal, so both return False.
    """
    if not _DOT_GROUPS.fullmatch(body) or body.startswith("0"):
        return False
    return body.count(".") > 1 or len(body.split(".", 1)[0]) >= 2


def parse_number(text, unit: str | None = None, *, dot_thousands: bool = False) -> float | None:
    """Parse one printed number, German or English notation. None if not a number.

    Rules (separators inside the number; surrounding whitespace is ignored and
    a leading +/-/− sign is kept):
      * both '.' and ',' present → the LAST one is the decimal separator, the
        other one groups thousands: '1.234,5' → 1234.5, '1,234.5' → 1234.5.
      * ',' only → decimal comma (German reports): '13,18' → 13.18, and also
        '1,234' → 1.234. Several commas ('1,234,567') can only be grouping.
      * '.' only → decimal point, EXCEPT a strict thousands pattern
        ``^[1-9]\\d{0,2}(\\.\\d{3})+$`` that is one of
          - several groups: '1.234.567' → 1234567
          - a 2–3 digit integer part: '12.500' → 12500, '250.000' → 250000
          - a single-digit integer part ('7.500', '1.250') — genuinely
            ambiguous (1.25 mg/l vs 1250 /µl), so thousands ONLY when ``unit``
            is an unscaled per-volume count (/µl, /ul, /mm³) or the caller
            passes ``dot_thousands=True`` (the other bound of the same range
            was unambiguously grouped). Otherwise decimal, as before.
        A leading zero ('0.250') is always a decimal.
    """
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = re.sub(r"\s+", "", str(text))
    sign = ""
    if s[:1] in ("+", "-", "−"):
        sign = "-" if s[0] != "+" else ""
        s = s[1:]
    if s[-1:] in (".", ","):
        s = s[:-1]  # '5.' / '5,' — a dangling separator, as float() accepted
    if not _NUMBER_BODY.fullmatch(s):
        return None
    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        sep = "," if dec == "." else "."
        int_part, frac = s.rsplit(dec, 1)
        if dec in int_part or not re.fullmatch(r"\d{1,3}(?:%s\d{3})*" % re.escape(sep), int_part):
            return None
        s = int_part.replace(sep, "") + "." + frac
    elif "," in s:
        if s.count(",") > 1:
            if not _COMMA_GROUPS.fullmatch(s):
                return None
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s:
        if _dot_is_thousands(s) or (
            _DOT_GROUPS.fullmatch(s) and not s.startswith("0")
            and (dot_thousands or _is_count_unit(unit))
        ):
            s = s.replace(".", "")
        elif s.count(".") > 1:
            return None
    try:
        return float(sign + s)
    except ValueError:
        return None


# A number token inside a range: optional sign, digits with . , separators.
_NUM_TOKEN = r"[+\-−]?\d[\d.,]*"
_RANGE_SEP = r"(?:–|—|−|-|~|bis)"
_ONE_SIDED = re.compile(r"^(<=|>=|=<|=>|≤|≥|<|>|bis)\s*(%s)(.*)$" % _NUM_TOKEN, re.IGNORECASE)
_TWO_SIDED = re.compile(r"^(%s)\s*%s\s*(%s)(.*)$" % (_NUM_TOKEN, _RANGE_SEP, _NUM_TOKEN), re.IGNORECASE)


def reference_bounds_error(low, high) -> str | None:
    """Return why a numeric reference pair is unsafe, or None when valid.

    One-sided ranges are valid, but a supplied bound must still be numeric.
    Two-sided ranges must already be ordered; they are never silently sorted
    because that would change the printed meaning.
    """
    if low is None and high is None:
        return None
    try:
        low_value = float(low) if low is not None else None
        high_value = float(high) if high is not None else None
    except (TypeError, ValueError):
        return "invalid_reference_bounds"
    if (low_value is not None and not math.isfinite(low_value)) \
            or (high_value is not None and not math.isfinite(high_value)):
        return "invalid_reference_bounds"
    if low_value is not None and high_value is not None \
            and low_value > high_value:
        return "reversed_reference_range"
    return None


def _is_trailing_text(rest: str) -> bool:
    """What follows a range must be nothing or a unit ('mmol/l', '10^3/µl'),
    never a further separator or comparison ('4-6-7', '< 5 - 6')."""
    rest = rest.strip()
    return not rest or not re.match(r"[.,+\-–—−~<>=≤≥]", rest)


def parse_range_parts(text: str | None, unit: str | None = None
                      ) -> tuple[float | None, float | None, str | None] | None:
    """Split a printed reference range into (low, high, trailing_text).

    Shared by the extractor (PDF reference column) and database._parse_ref_range
    (proposed/hand-typed ranges). Handles '4,2-6,1', '4.2 – 6.1', '-3 - 3'
    (negative bound), '0 bis 5', one-sided '< 5', '<= 5', '≤ 5', '≥ 5', 'bis 5',
    and a trailing unit ('3.5 - 5.0 mmol/l' → trailing 'mmol/l'). Numbers go
    through :func:`parse_number`; for the ambiguous 'x.yyy' case the trailing
    unit (or ``unit``) is used as context, and when one bound of a range is
    unambiguously thousands-grouped ('4.000-10.000') the other bound is read the
    same way. Returns None when the text is not a range.
    """
    if not text:
        return None
    s = str(text).strip()
    if _titer_limit(s) is not None:
        return None  # '< 1:80' is a dilution, not the number 1
    m = _ONE_SIDED.match(s)
    if m:
        op, num, rest = m.group(1), m.group(2), m.group(3)
        if not _is_trailing_text(rest):
            return None
        val = parse_number(num, unit or rest.strip() or None)
        if val is None:
            return None
        is_upper = op.lower() == "bis" or "<" in op or "≤" in op
        return (None, val, rest.strip()) if is_upper else (val, None, rest.strip())
    m = _TWO_SIDED.match(s)
    if m:
        a, b, rest = m.group(1), m.group(2), m.group(3)
        if not _is_trailing_text(rest):
            return None
        ctx = unit or rest.strip() or None
        grouped = any(_dot_is_thousands(re.sub(r"\s+", "", x).lstrip("+-−")) for x in (a, b))
        low = parse_number(a, ctx, dot_thousands=grouped)
        high = parse_number(b, ctx, dot_thousands=grouped)
        if low is None or high is None or reference_bounds_error(low, high):
            return None
        return low, high, rest.strip()
    return None


def is_number(s: str) -> bool:
    s = s.strip().lstrip("<>=≤≥").strip()
    return parse_number(s) is not None


def looks_like_range(s: str) -> bool:
    """True for a range-shaped cell, including signed and reversed ranges.

    Detection is deliberately separate from :func:`parse_range_parts`: a
    reversed range is still range-shaped and must not be read as a signed
    numeric prefix. The parser subsequently rejects its invalid bound order.
    """
    if not s:
        return False
    match = _TWO_SIDED.match(str(s).strip())
    return bool(match and _is_trailing_text(match.group(3)))


def bare_number(s: str | None, unit: str | None = None) -> float | None:
    """A single number with no range separator and no comparison sign.

    '5.2' → 5.2. '4.2-6.1', '< 5.2', 'negativ' → None. A bare number sitting in
    the reference field is the signature of a column mix-up: reference cells are
    ranges or qualitative words, result cells are single numbers.
    """
    if not s:
        return None
    s = s.strip()
    if not s or s.startswith(("<", ">", "=", "≤", "≥")):
        return None
    for sep in ("–", "—", "−", "~"):
        if sep in s:
            return None
    # A '-' only starts a range when a number follows it ('-5' is negative,
    # '4-6' is a range).
    if "-" in s[1:] or s.count("-") > 1:
        return None
    return parse_number(s, unit)


def _parse_value(v: str | float | None, unit: str | None = None) -> float | None:
    """Parse a biomarker value string, handling LLM quirks like '<5,0' or '1,2'.

    The LLM sometimes returns values with German comma decimals, thousands
    dots ('250.000') or with comparison prefixes (<, >, <=, >=, ≤, ≥) that
    should be stripped. ``unit`` disambiguates '7.500' (see parse_number).

    This helper intentionally retains its historical numeric return value for
    callers that only need a number.  Extraction must additionally inspect
    :func:`value_comparison_operator`: a comparison is not an exact measurement
    and must be quarantined rather than silently classified as one.
    """
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v if isinstance(v, float) else float(v)

    s = str(v).strip()
    if not s:
        return None

    # Strip comparison prefixes the LLM may attach: <, >, <=, >=, ≤, ≥
    s = s.lstrip("<>=≤≥").strip()

    return parse_number(s, unit)


# Qualitative results are kept as text, but common spelling variants are
# normalized to stable machine values.  The original cell text remains in
# ``value_raw``; these canonical values are used for editing and comparisons.
_QUALITATIVE_ALIASES = {
    "positiv": "positive", "positive": "positive", "pos": "positive",
    "negativ": "negative", "negative": "negative", "neg": "negative",
    "nachweisbar": "detected", "detected": "detected",
    "nicht nachweisbar": "not_detected", "not detected": "not_detected",
    "nicht nachgewiesen": "not_detected", "kein nachweis": "not_detected",
    "n.n": "not_detected", "n. n": "not_detected", "keine": "not_detected",
    "nachgewiesen": "detected",
    "nicht reaktiv": "negative", "nichtreaktiv": "negative",
    "nicht-reaktiv": "negative", "non reactive": "negative",
    "non-reactive": "negative", "nonreactive": "negative",
    "reaktiv": "positive", "reactive": "positive",
    "o.b": "normal", "o. b": "normal", "opb": "normal",
    "nicht detected": "not_detected", "nicht erkannt": "not_detected",
    "not_detected": "not_detected",
    "normal": "normal", "unauffällig": "normal", "unauffaellig": "normal",
    "erhöht": "abnormal", "erhoeht": "abnormal", "abnormal": "abnormal",
    "nicht erhöht": "normal", "not elevated": "normal",
    "erniedrigt": "low", "niedrig": "low", "low": "low",
    "pathologisch": "abnormal", "grenzwertig": "borderline",
    "borderline": "borderline", "equivocal": "equivocal",
    "nicht bestimmbar": "not_determinable", "not determinable": "not_determinable",
    "nicht bestimmt": "not_determinable", "kein befund": "normal",
    "kein befund vorhanden": "normal", "ohne befund": "normal",
}
_QUALITATIVE_MISSING = {
    "", "—", "-", "–", "n.a", "n.a.", "n/a", "na",
    "keine angabe", "keine angaben", "unbekannt", "nicht angegeben",
}


def _qualitative_key(text: object) -> str:
    """Comparison key: case, spacing and a decorating sign do not matter.

    'Negativ (-)', 'neg.' and 'negativ' are the same reading.
    """
    key = re.sub(r"\s+", " ", str(text or "").strip().lower())
    key = re.sub(r"(?<=\S)\s*\(\s*(?:-|–|−|ø|\++)\s*\)$", "", key)
    return key.rstrip(".*! ") or key


# A printed scale step ('+', '++', '2+', '(+)') is a grade, not a number.
_GRADE = re.compile(r"\(?\s*(?:\d+\s*\++|\++)\s*\)?")
# A dilution ('1:320', '1 : 80'): kept as printed. Reading it as the number 1
# would make every titer look the same.
_TITER = re.compile(r"1\s*:\s*(\d+(?:[.,]\d{3})*)")


def is_scale_reading(text: object) -> bool:
    """True for a grade ('2+') or a titer ('1:320') as printed in a result cell."""
    raw = str(text or "").strip()
    return bool(raw and (_GRADE.fullmatch(raw) or _TITER.fullmatch(raw)))


def _titer_dilution(text: object) -> int | None:
    match = _TITER.fullmatch(str(text or "").strip())
    return int(re.sub(r"[.,]", "", match.group(1))) if match else None


# One number at the start of a cell. Spaces group thousands ('150 000').
_LEADING_NUMBER = re.compile(
    r"^([-+−]?\s*(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?![\d^])(?:[.,]\d+)?|\d[\d.,]*))(.*)$",
    re.DOTALL)
# What follows a number and turns it into something else: a ratio ('1:80',
# '120/80'), a power ('5 x 10^3', '0,5 E3', '10^3'), a deviation or a second
# number. Reading only the first part would store a wrong measurement.
_SCALED_UNIT = re.compile(r"^[x×*·]?\s*10\s*(?:\^|\*\*|[³⁶⁹⁰-⁹])?\s*\d*\s*/\s*[a-zµμ]", re.IGNORECASE)
_NOT_A_UNIT = re.compile(
    r"^(?:[:^±]|\+\s*/?\s*-|/\s*\d+(?!\s*[a-zµμ\d.,])|[x×*·]\s*\d|e\s*[-+]?\d|\d|[-–—]\s*\d)"
    r"|(?<![\d.,])(?!1[.,]73)\d+[.,]\d+", re.IGNORECASE)


def _split_leading_number(raw: str) -> tuple[str, str] | None:
    """('13.18', 'mg/l') for one number plus unit or flag, else None."""
    match = _LEADING_NUMBER.match(raw)
    if not match:
        return None
    number, rest = match.group(1), match.group(2).strip()
    if rest and _NOT_A_UNIT.search(rest) and not _SCALED_UNIT.match(rest):
        return None
    return number, rest


def canonical_qualitative_value(text: object) -> str | None:
    """Return a stable qualitative value, or None for an empty cell.

    Known German/English aliases become English canonical keys (for example
    ``negativ`` -> ``negative``). Other qualitative readings are kept as
    collapsed whitespace text; extraction can therefore retain less common
    laboratory states without losing their meaning.
    """
    if text is None:
        return None
    raw = re.sub(r"\s+", " ", str(text).strip())
    if not raw or _qualitative_key(raw) in _QUALITATIVE_MISSING:
        return None
    return _QUALITATIVE_ALIASES.get(_qualitative_key(raw), raw)


def parse_measurement_result(text: object, unit: str | None = None, *,
                             allow_free_form: bool = False,
                             allowed_qualitative: list[str] | None = None,
                             user_entered: bool = False) -> dict:
    """Parse one result cell into numeric, qualitative, missing or invalid state.

    ``user_entered`` accepts any reading that contains a letter ('Typ 2',
    'trüb'): a person typed it for a qualitative result, so there is no
    misread number to protect against.

    The numeric part intentionally accepts the same German separators and a
    trailing unit as the manual editor.  A range-shaped result is rejected so
    a value/reference column mix-up cannot be silently persisted.  Unknown
    alphabetic text is accepted only during extraction (``allow_free_form``)
    or when explicitly declared in ``allowed_qualitative``; this keeps a
    meaningless manual entry such as ``abc`` from becoming a measurement.
    """
    if text is None:
        return {"value": None, "qualitative_value": None, "value_kind": "missing",
                "value_raw": None, "error": None}
    if isinstance(text, bool):
        return {"value": None, "qualitative_value": None, "value_kind": "invalid",
                "value_raw": str(text), "error": "not_a_number"}
    if isinstance(text, (int, float)):
        return {"value": float(text), "qualitative_value": None, "value_kind": "numeric",
                "value_raw": None, "error": None}

    raw = str(text).strip()
    key = _qualitative_key(raw)
    if not raw or key in _QUALITATIVE_MISSING:
        return {"value": None, "qualitative_value": None, "value_kind": "missing",
                "value_raw": raw or None, "error": None}

    # A range in the result cell is the classic column-confusion signature.
    # Use the shared recognizer so a leading sign cannot hide '-3 - 3' and
    # turn it into the numeric measurement '-3'.
    if looks_like_range(raw):
        return {"value": None, "qualitative_value": None, "value_kind": "invalid",
                "value_raw": raw, "error": "range_not_a_value"}

    # Dipstick grades are scale steps, not measurements: ``2+`` must not be
    # read as the numeric value 2. Check this before the numeric prefix.
    # Titers are kept as printed for the same reason.
    if is_scale_reading(raw):
        return {"value": None, "qualitative_value": re.sub(r"\s+", "", raw),
                "value_kind": "qualitative", "value_raw": raw, "error": None}

    # A leading number may be followed by a unit or a flag (``13.18 mg/l``,
    # ``12 (H)``), but by nothing that changes what the number means.
    leading = _split_leading_number(raw)
    if leading:
        parsed = parse_number(leading[0].strip().rstrip(".,"), unit)
        if parsed is not None:
            return {"value": parsed, "qualitative_value": None, "value_kind": "numeric",
                    "value_raw": raw, "error": None}

    qualitative = canonical_qualitative_value(raw)
    allowed_keys = {_qualitative_key(v) for v in (allowed_qualitative or [])}
    is_known = key in _QUALITATIVE_ALIASES or key in allowed_keys
    is_free_form = (
        (allow_free_form or user_entered) and qualitative is not None
        and any(char.isalpha() for char in raw)
        and (not any(char.isdigit() for char in raw)
             or (user_entered and not raw[:1].isdigit()))
    )
    if qualitative is not None and (is_known or is_free_form):
        return {"value": None, "qualitative_value": qualitative,
                "value_kind": "qualitative", "value_raw": raw, "error": None}

    return {"value": None, "qualitative_value": None, "value_kind": "invalid",
            "value_raw": raw, "error": "not_a_number"}


def _titer_limit(text: object) -> tuple[int, bool] | None:
    """('< 1:80') -> (80, True): the dilution and whether it is excluded."""
    raw = str(text or "").strip()
    match = re.match(r"(bis|up to|<=|≤|<)?\s*(.*)$", raw, re.IGNORECASE | re.DOTALL)
    dilution = _titer_dilution(match.group(2))
    return None if dilution is None else (dilution, match.group(1) == "<")


def is_qualitative_reference(text: object) -> bool:
    """True when a printed reference can judge a qualitative reading."""
    return _titer_limit(text) is not None or (
        parse_measurement_result(text)["value_kind"] == "qualitative")


def qualitative_result_is_abnormal(qualitative_value: object,
                                   reference_raw: object) -> bool:
    """Compare a qualitative result with a printed qualitative reference.

    This is deliberately conservative: numeric references and missing or
    unparseable references never produce an abnormal flag. Readings that mean
    the same thing ("nicht nachweisbar" and "negativ") agree; a result the lab
    could not determine is not abnormal. Two titers are compared by dilution.
    """
    result = canonical_qualitative_value(qualitative_value)
    if result is None or reference_raw is None or result == "not_determinable":
        return False
    dilution = _titer_dilution(result)
    limit = _titer_limit(reference_raw)
    if limit is not None:
        if dilution is None:
            return False
        return dilution >= limit[0] if limit[1] else dilution > limit[0]
    reference = parse_measurement_result(reference_raw, allow_free_form=True)
    if reference["value_kind"] != "qualitative":
        return False
    expected = canonical_qualitative_value(reference["qualitative_value"])
    if expected is None:
        return False

    def meaning(value):
        key = _qualitative_key(value)
        if key in {"negative", "not_detected", "normal"}:
            return "unremarkable"
        if key in {"positive", "detected"}:
            return "positive"
        return key

    return meaning(result) != meaning(expected)


_COMPARISON_PREFIX = re.compile(r"^\s*(<=|>=|=<|=>|≤|≥|<|>)\s*")


def value_comparison_operator(value: object, raw: object = None) -> str | None:
    """Return the comparison operator printed on a measurement, if any.

    ``raw`` is the uncoerced LLM string and is preferred because ``value`` may
    already have been converted to a float.  The operator is kept as ``<``,
    ``>``, ``<=`` or ``>=`` (with the common ``=<``/``=>`` spellings normalised).
    A plain number returns None.  The extractor uses this to fail closed: the
    numeric part may be useful for review, but it is not an exact result.
    """
    text = raw if raw is not None else value
    if text is None or isinstance(text, (int, float, bool)):
        return None
    match = _COMPARISON_PREFIX.match(str(text))
    if not match:
        return None
    operator = match.group(1)
    return {"=<": "<=", "=>": ">="}.get(operator, operator)


_UNPARSEABLE_REFERENCE_WORDS = {
    "n.a.", "n.a", "n/a", "na", "keine angabe", "keine angaben",
    "unbekannt", "nicht angegeben", "—", "-", "..",
}


def _reference_bound(raw: object, unit: str | None) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    return parse_number(str(raw).strip(), unit)


def _normalise_reference_status(raw: object, low: float | None,
                                high: float | None, invalid: bool = False) -> str:
    """Classify a printed reference without confusing it with an absent one."""
    if raw is not None:
        status = str(raw).strip().lower().replace("_", "-")
        aliases = {
            "normal": "numeric", "numeric": "numeric", "number": "numeric",
            "numeric-range": "numeric", "one-sided": "numeric",
            "missing": "missing", "none": "missing", "absent": "missing",
            "qualitative": "qualitative", "qualitativ": "qualitative",
            "unparseable": "unparseable", "unparseable-range": "unparseable",
        }
        if status in aliases:
            return aliases[status]
    if invalid:
        return "unparseable"
    if low is not None or high is not None:
        return "numeric"
    text = "" if raw is None else str(raw).strip()
    if not text:
        return "missing"
    compact = re.sub(r"\s+", " ", text.lower())
    if compact in _UNPARSEABLE_REFERENCE_WORDS:
        return "unparseable"
    if is_qualitative_reference(text):
        return "qualitative"
    # A non-empty reference that did not yield numeric bounds is printed
    # reference information, not a missing reference.  Keep it distinguishable
    # so ingestion never replaces it with a registry default.
    return "unparseable"


def _normalise_confidence(raw: object) -> float | None:
    """Coerce a model-reported confidence into a float in [0, 1], or None.

    Models word/scale this inconsistently ('high', '0.9', 90, 'unsicher'). A
    number >1 is read as a percentage; a word maps to a fixed point; anything
    unrecognisable becomes None so the extractor never flags an entry the model
    did not actually rate.
    """
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
    else:
        text = str(raw).strip().lower()
        if not text:
            return None
        words = {
            "high": 0.95, "sehr hoch": 0.95, "sicher": 0.95, "certain": 0.95,
            "medium": 0.6, "mittel": 0.6, "medium-high": 0.75, "unsicher": 0.4,
            "low": 0.3, "niedrig": 0.3, "gering": 0.3, "uncertain": 0.4,
        }
        if text in words:
            return words[text]
        try:
            val = float(text.replace(",", "."))
        except ValueError:
            return None
    if val > 1.0:  # reported as a percentage (e.g. 90)
        val = val / 100.0
    return max(0.0, min(1.0, val))


class TableColumn(BaseModel):
    """One column of a report's results table, as declared by the extractor.

    The model lists these left-to-right BEFORE reading any row, which is what
    makes a reference/measurement mix-up detectable: an entry whose
    ``column_index`` is not a declared ``result`` column, or a page whose entry
    count does not match its declared result-column count, is a layout error
    rather than a plausible-looking number.
    """
    index: int | None = Field(default=None, description="0-based column position, left to right")
    header: str | None = Field(
        default=None,
        description="Column header exactly as printed, e.g. '02.05.2024' or 'Referenzbereich'")
    role: str = Field(default="other", description="name | result | reference | unit | flag | other")
    result_date: str | None = Field(
        default=None,
        description="ISO date (YYYY-MM-DD) this result column was measured on, when its "
                    "header is a date (reports with several draw dates). Null otherwise.")

    @model_validator(mode="before")
    @classmethod
    def coerce_role(cls, data):
        if isinstance(data, dict):
            data["role"] = _normalise_column_role(data.get("role"))
        return data


_SPECIMEN_WORDS = {
    "blood": "blood", "blut": "blood", "serum": "blood", "plasma": "blood",
    "urine": "urine", "urin": "urine", "harn": "urine",
    "stool": "stool", "stuhl": "stool", "feces": "stool",
    "csf": "csf", "liquor": "csf", "other": "other",
}


class BiomarkerEntry(BaseModel):
    name: str = Field(description="Name of the biomarker/test")
    value: float | None = Field(default=None, description="Numeric value of the result")
    unit: str | None = Field(default=None, description="Unit of measurement (e.g. g/dl, U/l)")
    reference_range: str | None = Field(default=None, description="Reference range as string, e.g. '4.2-6.1' or '< 5.2'")
    # Structured reference fields are optional so older models and the existing
    # raw range representation remain valid.  They let the extractor distinguish
    # a genuinely missing reference from a printed qualitative/unparseable one.
    reference_low: float | None = Field(default=None, description="Lower reference bound when supplied structurally")
    reference_high: float | None = Field(default=None, description="Upper reference bound when supplied structurally")
    reference_unit: str | None = Field(default=None, description="Unit printed with the reference range")
    reference_raw: str | None = Field(default=None, description="Verbatim reference cell/text before parsing")
    reference_status: str | None = Field(
        default=None,
        description="missing | qualitative | unparseable | numeric; null is normalised by the schema",
    )
    # Internal extraction flag for contradictory structured/raw reference
    # evidence. It is excluded from serialized raw_text; the persisted status
    # and raw cell retain the audit information instead.
    reference_invalid: bool = Field(default=False, exclude=True)
    # Which declared result column this entry was read from. None when the page
    # declared no layout at all (single-column tables, older models) — the
    # extractor only validates it when a layout IS declared.
    column_index: int | None = Field(
        default=None,
        description="Index of the result column this value was read from; must match a "
                    "declared column whose role is 'result'")
    # The un-coerced value string, kept whenever the model returned a string so a
    # value/reference swap can be undone AND the review UI can show exactly what
    # was printed. A range-shaped string in "value" becomes None via _parse_value,
    # and without the original text the range would be unrecoverable; for an
    # ordinary number it lets the Mapping tab show the printed form ('13,18')
    # beside the parsed value (13.18) so the user can eyeball the read.
    value_raw: str | None = Field(default=None, description="Raw value string as returned, before numeric coercion")
    # Canonical non-numeric result and its explicit state. These are derived
    # from value/value_raw by the validator, so older LLM prompts remain valid.
    qualitative_value: str | None = Field(default=None, description="Canonical qualitative result (e.g. positive or negative)")
    value_kind: str | None = Field(default=None, description="numeric | qualitative | missing | invalid")
    # The model's own confidence (0..1) that THIS value came from the right cell.
    # Opt-in: only present when the extraction prompt asks for it. The extractor
    # turns a low value into a review finding; None (not reported) is never flagged.
    confidence: float | None = Field(
        default=None,
        description="Model self-reported confidence 0..1 that this value was read "
                    "correctly; null when the model did not report one")
    # What was measured. Urine sections print bare names ("Leukozyten") that
    # would otherwise be filed under the blood marker of the same name.
    specimen: str | None = Field(
        default=None, description="blood | urine | stool | csf | other; null when unknown")
    value_operator: str | None = Field(
        default=None,
        description="Comparison printed on the measurement (<, >, <=, >=), when applicable")

    @model_validator(mode="before")
    @classmethod
    def coerce_value(cls, data):
        if isinstance(data, dict):
            specimen = data.get("specimen")
            data["specimen"] = _SPECIMEN_WORDS.get(
                specimen.strip().lower()) if isinstance(specimen, str) else None
            raw = data.get("value")
            raw_text = data.get("value_raw")
            if isinstance(raw, str):
                text = raw.strip()
                # Keep the printed text whenever the model returned a string:
                # always when coercion loses content (a range/qualitative string),
                # and otherwise too so the review UI can show the exact reading.
                if text:
                    data["value_raw"] = text
                    raw_text = text
                parsed = parse_measurement_result(raw, data.get("unit"),
                                                  allow_free_form=True)
                data["value"] = parsed["value"]
                data["qualitative_value"] = parsed["qualitative_value"]
                data["value_kind"] = parsed["value_kind"]
            elif raw is not None and not isinstance(raw, bool):
                data["value"] = float(raw)
                data["qualitative_value"] = None
                data["value_kind"] = "numeric"
            elif raw is None and raw_text:
                # Some models return value=null plus a separate raw cell.
                parsed = parse_measurement_result(raw_text, data.get("unit"),
                                                  allow_free_form=True)
                data["value"] = parsed["value"]
                data["qualitative_value"] = parsed["qualitative_value"]
                data["value_kind"] = parsed["value_kind"]
            elif raw is None and data.get("qualitative_value"):
                data["qualitative_value"] = canonical_qualitative_value(
                    data["qualitative_value"])
                data["value_kind"] = (
                    "qualitative" if data["qualitative_value"] else "missing")
            elif raw is None:
                data["value_kind"] = "missing"
            operator = value_comparison_operator(data.get("value"), data.get("value_raw"))
            if operator:
                data["value_operator"] = operator
            elif data.get("value_operator") is not None:
                data["value_operator"] = value_comparison_operator(data.get("value_operator"))

            # Accept either the old raw range field or the new structured
            # fields. Keep the printed text even when it cannot be parsed.
            raw_reference = data.get("reference_raw")
            range_reference = data.get("reference_range")
            if raw_reference is None and range_reference is not None:
                raw_reference = str(range_reference).strip() or None
                data["reference_raw"] = raw_reference
            if range_reference is None and raw_reference is not None:
                data["reference_range"] = str(raw_reference)
            reference_unit = data.get("reference_unit")
            if reference_unit is not None:
                reference_unit = str(reference_unit).strip() or None
                data["reference_unit"] = reference_unit
            unit_for_reference = reference_unit or data.get("unit")

            if _titer_limit(data.get("reference_range") or raw_reference) is not None:
                # A dilution has no numeric bounds, whatever the model supplied.
                data["reference_low"] = data["reference_high"] = None
                data["reference_status"] = "qualitative"

            invalid_reference = False
            structured_bounds = {}
            for field in ("reference_low", "reference_high"):
                supplied = data.get(field)
                parsed = _reference_bound(supplied, unit_for_reference)
                if supplied is not None:
                    structured_bounds[field] = parsed
                    if parsed is None:
                        invalid_reference = True
                data[field] = parsed

            raw_range_text = data.get("reference_range") or data.get("reference_raw")
            parsed_range = parse_range_parts(raw_range_text, unit_for_reference)
            # A range-shaped cell that cannot be parsed is still evidence of a
            # bad reference (not a missing reference). In particular, reversed
            # bounds must never fall through as two usable numbers.
            if looks_like_range(raw_range_text) and parsed_range is None:
                invalid_reference = True
            if parsed_range is not None:
                low, high, trailing = parsed_range
                # Explicit structural bounds win when supplied; otherwise use
                # the parsed printed range. A one-sided range keeps its None
                # bound rather than being turned into a two-sided default.
                if data.get("reference_low") is None:
                    data["reference_low"] = low
                if data.get("reference_high") is None:
                    data["reference_high"] = high
                # Non-None structured values that disagree with the printed
                # range are contradictory evidence, not permission to choose
                # whichever representation looks safer.
                for field, parsed_value in (("reference_low", low),
                                            ("reference_high", high)):
                    supplied_value = structured_bounds.get(field)
                    if supplied_value is not None and parsed_value is not None \
                            and supplied_value != parsed_value:
                        invalid_reference = True
                if not reference_unit and trailing:
                    data["reference_unit"] = trailing

            if reference_bounds_error(data.get("reference_low"),
                                      data.get("reference_high")):
                invalid_reference = True
            if invalid_reference:
                # Keep the verbatim reference for audit, but withhold every
                # numeric bound. The extractor turns this into a pending review
                # finding instead of activating a reversed/contradictory range.
                data["reference_low"] = None
                data["reference_high"] = None
                data["reference_status"] = "unparseable"
                data["reference_invalid"] = True
            else:
                status_source = data.get("reference_status")
                if status_source is None:
                    status_source = data.get("reference_raw")
                data["reference_status"] = _normalise_reference_status(
                    status_source, data.get("reference_low"),
                    data.get("reference_high"), invalid_reference,
                )
            if "confidence" in data:
                data["confidence"] = _normalise_confidence(data.get("confidence"))
        return data


class ArtifactEntry(BaseModel):
    """A non-numeric finding from a report's written text (not a lab value).

    Qualitative results, clinical observations, conditions or general health
    notes. Stored as a ReportArtifact tied to the report; the user can disable
    any single one to exclude it from LLM analyses.
    """
    category: str = Field(
        description="Kind of artifact: 'qualitative_result' (a non-numeric test "
                    "result, e.g. 'Urinkultur: negativ'), 'clinical_observation' "
                    "(a finding/observation stated in the text), 'condition' (a "
                    "diagnosed/pre-existing condition or medication mentioned), "
                    "or 'general_insight' (an overall remark about the patient's health)."
    )
    text: str = Field(description="Concise, faithful statement of the finding (one bullet).")
    source_excerpt: str | None = Field(
        default=None,
        description="Short verbatim snippet from the report the finding was derived from (null if none)."
    )


class ExtractedPage(BaseModel):
    patient_name: str | None = Field(default=None, description="Full name of the patient as printed on the report")
    report_date: str | None = Field(default=None, description="Date of the lab report (as printed)")
    panel_type: str | None = Field(default=None, description="Type of panel, e.g. 'Blutbild', 'Leberwerte', 'Lipidstatus'")
    entries: list[BiomarkerEntry] = Field(description="All extracted biomarker entries from this page")
    # The declared table layout (STEP 1 of the prompt). Empty when the model
    # returned no layout — the extractor then skips layout validation instead of
    # failing, so a weaker model degrades to the old flat behaviour.
    columns: list[TableColumn] = Field(
        default_factory=list,
        description="The results table's columns, declared left-to-right before any row "
                    "is read, each with its role (name/result/reference/unit/flag).")
    # Non-numeric findings from the report's written text. Default empty so
    # pages without artifacts (and older callers/mocks) need no change.
    artifacts: list[ArtifactEntry] = Field(
        default_factory=list,
        description="Qualitative results / clinical observations / conditions / "
                    "general health insights extracted from this page's written text.",
    )
    # Batch mode only (R3-12): 0-based position of this page within the
    # requested image batch. Used to verify the LLM returned every page.
    page_index: int | None = Field(default=None, description="Zero-based index of this page within the batch (batch mode only)")


# ── Second-pass column audit (see llm_client.verify_page_extraction) ─────────

class VerifyProblem(BaseModel):
    """One disagreement the audit pass found on an already-extracted page.

    Never applied automatically — each problem becomes a DataQualityFinding the
    user accepts or dismisses in the Mapping tab.
    """
    entry_index: int | None = Field(default=None, description="0-based position in the page's entries list")
    problem: str = Field(default="", description="value_from_reference_column | reference_holds_result | wrong_result_column | missing_result_column | layout_mismatch")
    value: str | None = Field(default=None, description="Correct value exactly as printed, or null")
    reference_range: str | None = Field(default=None, description="Correct reference range exactly as printed, or null")
    column_index: int | None = Field(default=None, description="Result column the value actually belongs to")
    evidence: str | None = Field(default=None, description="Short verbatim quote of the printed row")

    @model_validator(mode="before")
    @classmethod
    def coerce_str_entry(cls, data):
        # Some models return a bare string per problem instead of an object.
        if isinstance(data, str):
            return {"problem": data, "evidence": data}
        return data


class VerifyPageResult(BaseModel):
    columns_ok: bool | None = Field(default=None, description="False when the declared layout does not match the printed table")
    columns: list[TableColumn] = Field(default_factory=list, description="Corrected layout, when the audit disagrees")
    problems: list[VerifyProblem] = Field(default_factory=list, description="Per-entry column problems; empty when the page is correct")


class ExtractedReport(BaseModel):
    pages: list[ExtractedPage]


class NormalizationMapping(BaseModel):
    # Values are str | None: the "unit" key echoes the unit of the extracted
    # entry a mapping was made for and is null when that entry had no unit.
    mappings: list[dict] = Field(
        description="List of {'original': '...', 'unit': '... or null', 'canonical': '...'} mappings"
    )
