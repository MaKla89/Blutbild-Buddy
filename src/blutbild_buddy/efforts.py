"""How much a model may think: which levels a program says that its models have.

OpenAI's format has no field for this, so every program has its own. Read in their source code
or documentation in December 2026.
"""

from dataclasses import dataclass

NONE = "none"
# The model thinks or it does not: no levels in between.
ON = "on"
HIGHEST_FIRST = ("max", "xhigh", "high", "medium", "low", "minimal", ON, NONE)
_SAME = {"off": NONE, "no_think": NONE}


@dataclass(frozen=True)
class Efforts:
    levels: tuple[str, ...]  # highest first. Empty: the model does not think
    default: str = ""  # what it does if nobody asks for a level. Empty: not known


def word(effort: str) -> str:
    """What a program understands. None knows “on”, and models without levels take any as “on”."""
    return "medium" if effort == ON else effort


def _efforts(levels: object, default: object = None) -> Efforts | None:
    if not isinstance(levels, list):
        return None
    known = {_SAME.get(one, one) for one in levels if isinstance(one, str)}
    found = tuple(one for one in HIGHEST_FIRST if one in known)
    if levels and not found:
        return None
    default = _SAME.get(default, default) if isinstance(default, str) else ""
    return Efforts(found, default if default in found else "")


def in_list(model: dict) -> Efforts | None:
    """From a model in /v1/models. None: the program does not say it there."""
    said = model.get("reasoning")
    if isinstance(said, dict):  # Basalt
        return _efforts(said.get("supported_efforts"), said.get("default_effort"))
    said = model.get("capabilities")
    if isinstance(said, dict) and type(said.get("reasoning")) is bool:  # Unsloth Studio
        return _unsloth(said)
    return None


def _unsloth(said: dict) -> Efforts | None:
    if not said["reasoning"]:
        return Efforts(())
    levels = said.get("reasoning_effort_levels")
    levels = list(levels) if isinstance(levels, list) else []
    style = said.get("reasoning_style")
    if style == "enable_thinking" or not levels:
        levels = [ON]
    if style != "reasoning_effort" and said.get("reasoning_always_on") is not True:
        levels.append(NONE)  # a switch of its own, so it is not among the levels
    return _efforts(levels, said.get("reasoning_effort_default"))


def lm_studio(answer: object) -> dict[str, Efforts]:
    """From LM Studio's own list, /api/v1/models. It leaves out what it does not know."""
    found = {}
    for model in _dicts(answer, "models"):
        said = model.get("capabilities")
        said = said.get("reasoning") if isinstance(said, dict) else None
        efforts = _efforts(said.get("allowed_options"), said.get("default")) if isinstance(
            said, dict) else None
        if efforts:
            variants = model.get("variants")
            names = [model.get("key"), *(variants if isinstance(variants, list) else ()),
                     *(one.get("id") for one in _dicts(model, "loaded_instances"))]
            found |= {name: efforts for name in names if isinstance(name, str)}
    return found


def strata(answer: object) -> Efforts | None:
    """From Strata's /props. It names the levels only for some models, such as Hy4."""
    return _efforts(answer.get("reasoning_efforts")) if isinstance(answer, dict) else None


def _dicts(answer: object, name: str) -> list[dict]:
    listed = answer.get(name) if isinstance(answer, dict) else None
    return [one for one in listed if isinstance(one, dict)] if isinstance(listed, list) else []
