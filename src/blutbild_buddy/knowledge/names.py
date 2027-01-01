"""Recognizes the many ways in which laboratories print the name of a marker.

A name is only taken without a question if nothing in it is left over that could
mean something else. "HbA1c nach NGSP" is HbA1c, but "Testosteron (frei)" is not
testosterone, and "Borrelien-Antikörper (IgG)" is not immunoglobulin G.
"""

import re
import unicodedata
from functools import lru_cache


def _words(text: str) -> set[str]:
    return set(text.split())


# How, in what and in which form something was measured.
_NOISE = _words("""
    im in nach mit wert werte konzentration serum plasma blut edta edtablut citrat zitrat
    citratplasma heparin heparinplasma naf fluorid venos venoses kapillar ngsp dcct ifcc hplc tdh
    dgkc nac elisa eclia clia cmia meia fia ria cedia enzymatisch enzym enz jaffe kinetisch
    photometrisch photometrie turbidimetrisch immunturbidimetrisch nephelometrisch impedanz
    durchflusszytometrisch friedewald martin hopkins abs absolut absolute rel relativ relative
    anteil quantitativ quantitative quant qn basal berechnet kalkuliert calc calculated hs hoch
    hochsensitiv hochsensitives hochsens high sens sensitiv sensitive sensitives sensitivity
    ultrasensitiv gen generation neu
""")
_SAME = {
    "ges": "gesamt", "total": "gesamt", "gesamtes": "gesamt",
    "freies": "frei", "freie": "frei", "freier": "frei", "free": "frei",
    "direktes": "direkt", "dir": "direkt", "direct": "direkt",
    "ionisiertes": "ionisiert", "ion": "ionisiert", "ionised": "ionisiert",
    "vit": "vitamin", "chol": "cholesterin", "bili": "bilirubin", "phosph": "phosphatase",
    "anorganisches": "anorg", "anorganisch": "anorg",
    "antikorper": "ak", "antikoerper": "ak", "autoantikorper": "ak", "autoak": "ak", "aak": "ak",
    "akk": "ak", "ab": "ak", "antibody": "ak", "antibodies": "ak", "anti": "ak",
    "anticorps": "ak", "anticuerpos": "ak", "anticorpi": "ak", "anticorpos": "ak",
}
CLASSES = {"igg", "iga", "igm", "ige"}  # of antibodies
# Rows with such a name only make sense together with the heading above them.
_GENERIC = CLASSES | _words("""
    ig ak titer index ratio quotient blot westernblot immunoblot western line lineblot suchtest
    suchtiter screening bestatigungstest ergebnis resultat aviditat gesamt antigen ag
""")
_GENERAL_HEADINGS = _words("""
    immunglobuline immunglobulin immunologie serologie proteine protein eiweiss klinische chemie
    labor untersuchung untersuchungen infektionsserologie infektionen autoimmundiagnostik
    blutgase blutgasanalyse poct gerinnung blutbild elektrolyte notfall hormone
    autoantikorper ak hamatologie sonstige weitere und der die
""")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("ß", "ss")
    text = "".join(one for one in unicodedata.normalize("NFD", text)
                   if not unicodedata.combining(one))
    return text.replace("ae", "a").replace("oe", "o")


def _tokens(text: str) -> list[str]:
    """In printed order, with the same word for different spellings."""
    # i.S.: in serum, n. IFCC: after the method of IFCC
    text = re.sub(r"\bi\.?\s?[spbv]\b\.?|\b[in]\.\s", " ", _plain(text))
    text = re.sub(r"\b\d\d\s?°\s?c\b|\b(?:19|20)\d\d\b", " ", text)  # 37 °C, 2009
    found = []
    # A line between two names may be a ratio: LDL/HDL is not "HDL-LDL".
    for one in re.findall(r"[^\W_]+|/", text):
        one = _SAME.get(one, one)
        if len(one) > 9 and one.startswith("gesamt"):
            found += ["gesamt", one[6:]]
        elif (parts := re.fullmatch(r"(.{3,})(?:auto)?antikorper", one)):
            found += [parts[1], "ak"]
        else:
            found.append(one)
    return found


def _without_noise(tokens: list[str]) -> list[str]:
    left = [one for one in tokens if one not in _NOISE]
    while left and left[-1] == "/":
        left.pop()
    return left[1:] if left[:1] == ["/"] else left


def _fold(token: str) -> str:
    """Leukocyten and Leukozyten, Calcium and Kalzium."""
    return re.sub("[cz]", "k", token) if len(token) > 3 else token


def _keys(tokens: list[str]) -> set[str]:
    """In printed order without spaces, and in any order."""
    folded = [_fold(one) for one in tokens]
    if "/" in folded:
        return {"".join(folded)}
    return {"".join(folded), " ".join(sorted(set(folded)))} if folded else set()


def keys(name: str) -> set[str]:
    """What a name in the knowledge is found by."""
    return _keys(_tokens(name))


def searches(name: str) -> list[set[str]]:
    """What to look for, the most exact first."""
    name = re.sub(r"^(?:[SPB]|Se|Pl)-(?!(?i:lymph|zell|cell))(?=[^\W\d_]{4})", "", name.strip())
    # The unit is sometimes a part of the name: "HbA1c in %", "HbA1c mmol/mol".
    short = re.sub(r"[\s,]+(?:in\s+)?[\[(]?(?:%|[^\s()]{1,8}/[^\s()/]{1,8})[\])]?$", "", name)
    found = [_keys(_tokens(name)), _keys(_without_noise(_tokens(name)))]
    if short and short != name and re.search(r"%|[mµunpg]?(?:mol|g|u|l|h|ml|dl|µl)$",
                                             name.casefold().rstrip(")]")):
        found.append(_keys(_without_noise(_tokens(short))))
    return [one for one in found if one]


# Where or in what it was measured: NL-NA and HB-BGA in the emergency laboratory.
_DEVICES = {"nl", "bga", "poct", "poc", "abl", "istat"}
_PLACES = _DEVICES | {"s", "p", "b", "se", "pl", "sr", "vb", "art", "ven", "kap", "cap"}


def without_place(name: str) -> str | None:
    parts = [one for one in re.split(r"[-_\s.]+", name.strip()) if one]
    if len(parts) < 2 or parts[-1].casefold().startswith(("lymph", "zell", "cell")):
        return None
    while len(parts) > 1 and parts[0].casefold() in _PLACES:
        parts.pop(0)
    while len(parts) > 1 and parts[-1].casefold() in _DEVICES:  # but not "Protein S"
        parts.pop()
    left = " ".join(parts)
    return left if len(left) < len(" ".join(re.split(r"[-_\s.]+", name.strip()))) else None


def is_note(name: str) -> bool:
    """Says how the sample was taken. Not a result."""
    return "".join(_tokens(name)) in {
        "bluttyp", "blutart", "probenart", "probentyp", "probenmaterial", "material",
        "entnahmeart", "entnahmeort", "abnahmeart", "abnahmeort", "sampletype", "specimen",
        "specimentype"}


def classes(name: str) -> set[str]:
    return set(_tokens(name)) & CLASSES


def says_nothing(text: str) -> bool:
    """What stands in brackets, and does not change what was measured."""
    left = _without_noise(_tokens(text))
    return all(one in CLASSES or one.isdigit() for one in left) and not re.search(r"\d,\d", text)


@lru_cache(4096)  # asked for every result, and there are only a few hundred names
def is_antibody(name: str) -> bool:
    """An antibody against something, and not the amount of a whole class or subclass."""
    left = set(_without_noise(_tokens(name)))
    if left & {"subklasse", "subklassen", "subkl", "subclass", "liquor", "csf", "xa"}:
        return False  # anti-Xa measures a medicine
    return bool(left & (CLASSES | {"ak", "ig"})) and any(
        one not in _GENERIC and not one.isdigit() for one in left)


def is_generic(name: str) -> bool:
    """"IgG", "Antikörper (IgM)", "Index": of what?"""
    left = _without_noise(_tokens(name))
    return bool(left) and all(one in _GENERIC for one in left)


def with_heading(name: str, heading: str) -> str:
    """"IgG" below "Borrelien-Antikörper" is "Borrelien-Antikörper IgG"."""
    heading = heading.strip(" :;,.-")
    words = _without_noise(_tokens(heading))
    if not is_generic(name) or not words or all(
            one in _GENERAL_HEADINGS or one in _GENERIC for one in words):
        return name
    return f"{heading} {name}"[:100]


def asks_for_class_only(name: str) -> bool:
    """Total immunoglobulin, and not an antibody against something."""
    left = set(_without_noise(_tokens(name)))
    return bool(left & CLASSES or "immunglobulin" in left or "immunoglobulin" in left) and not (
        left - CLASSES - {"gesamt", "immunglobulin", "immunglobuline", "immunoglobulin",
                          "g", "a", "m", "e"})


# Blood glucose means something else after a meal, so these two are never mixed up.
FASTING, NOT_FASTING = GLUCOSE = ("glucose_fasting", "glucose")
_FASTING = (r"(?:nu?e?chtern\w*|fast(?:ing|ed)|a jeun|ayun\w*|digiuno|jejum|nuchter|czczo|lacno"
            r"|натощак)")
_AFTER_FOOD = re.compile(
    r"\b(?:nicht|non?|not|nao|niet|nie|ne|не)\W*(?:(?:im|in|en|em|a|na)\W+)?" + _FASTING
    + r"|\bunfasted\b|\bpost\W?prandial|\bgelegenheits|\brandom\b|\bcasual\b"
    r"|\bnach\s+(?:dem\s+essen|einer\s+mahlzeit)\b|\bafter\s+(?:a\s+)?meals?\b")
_NOBODY_KNOWS = re.compile(r"\bohne angabe\b|\bnot stated\b")


@lru_cache(4096)
def says_fasting(name: str) -> bool | None:
    """Whether a name of blood glucose says that the person had not eaten, or that they had.
    `None`: it says neither."""
    text = _plain(name)
    if _NOBODY_KNOWS.search(text):  # the name of the marker up to version 2.8
        return None
    left = _AFTER_FOOD.sub(" ", text)
    after, before = left != text, bool(re.search(_FASTING, left))
    return None if after == before else before


def fasting_open(result) -> bool:
    """Saved before the app asked, or with a name that was explained later: nobody has said
    whether the person was fasting. An answer is kept in the name of the result."""
    return result.marker_id == NOT_FASTING and all(
        says_fasting(one or "") is None for one in (result.name, result.printed.get("name")))
