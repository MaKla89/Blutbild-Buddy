"""The levels of thinking, as each program says them. The answers are shortened real ones."""

import pytest

from blutbild_buddy import efforts, llm
from blutbild_buddy.efforts import Efforts


@pytest.mark.parametrize("model, expected", [
    # Basalt
    ({"reasoning": {"supported_efforts": ["xhigh", "medium", "low", "none"],
                    "default_effort": "xhigh"}},
     Efforts(("xhigh", "medium", "low", "none"), "xhigh")),
    ({"reasoning": {"supported_efforts": ["none"], "default_effort": None}}, Efforts(("none",))),
    # Unsloth Studio: a switch, levels with a switch, only levels, always on, never
    ({"capabilities": {"reasoning": True, "reasoning_style": "enable_thinking"}},
     Efforts(("on", "none"))),
    ({"capabilities": {"reasoning": True, "reasoning_style": "enable_thinking_effort",
                       "reasoning_effort_levels": ["high", "max"],
                       "reasoning_effort_default": "high"}},
     Efforts(("max", "high", "none"), "high")),
    ({"capabilities": {"reasoning": True, "reasoning_style": "reasoning_effort",
                       "reasoning_effort_levels": ["low", "medium", "high"]}},
     Efforts(("high", "medium", "low"))),
    ({"capabilities": {"reasoning": True, "reasoning_style": "enable_thinking",
                       "reasoning_always_on": True}}, Efforts(("on",))),
    ({"capabilities": {"reasoning": False}}, Efforts(())),
    # Others say nothing, or something else under the same name
    ({}, None), ({"reasoning": True}, None), ({"capabilities": ["completion"]}, None),
    ({"reasoning": {"supported_efforts": "high"}}, None),
    ({"reasoning": {"supported_efforts": [1, "much"]}}, None),
])
def test_what_the_list_of_models_says(model, expected):
    assert efforts.in_list(model) == expected


def said(server) -> dict:
    client = llm.Client(server.url)
    client.models()
    return client.efforts()


def test_lm_studio_says_it_in_a_list_of_its_own(server):
    server.models = [{"id": one, "owned_by": "organization_owner"}
                     for one in ("google/gemma", "my-gpt", "plain")]
    assert said(server) == {}  # an older version
    server.pages["/api/v1/models"] = {"models": [
        {"key": "google/gemma", "loaded_instances": [], "variants": ["google/gemma@q4_k_m"],
         "capabilities": {"reasoning": {"allowed_options": ["off", "on"], "default": "on"}}},
        {"key": "openai/gpt-oss", "loaded_instances": [{"id": "my-gpt"}],
         "capabilities": {"reasoning": {"allowed_options": ["low", "medium", "high"],
                                        "default": "low"}}},
        {"key": "plain", "capabilities": {"vision": False}}]}
    found = said(server)
    assert found["google/gemma"] == found["google/gemma@q4_k_m"] == Efforts(("on", "none"), "on")
    assert found["my-gpt"] == Efforts(("high", "medium", "low"), "low")
    assert "plain" not in found


def test_strata_says_it_only_for_some_models(server):
    server.models = [{"id": "hy4", "owned_by": "strata"}]
    server.pages["/props"] = {"chat_template": "..."}
    assert said(server) == {}
    server.pages["/props"]["reasoning_efforts"] = ["no_think", "low", "high", "max"]
    assert said(server) == {"hy4": Efforts(("max", "high", "low", "none"))}


def test_other_programs_are_not_asked_for_more(server):
    server.pages["/api/v1/models"] = server.pages["/props"] = {"models": 5}
    assert said(server) == {} and len(server.keys) == 1


def asked(server) -> list:
    return [(one.get("reasoning_effort"), one.get("chat_template_kwargs"),
             one.get("response_format", {}).get("type")) for one in server.requests]


@pytest.mark.parametrize("effort, sent", [
    ("", (None, None, None)), ("xhigh", ("xhigh", None, None)), ("on", ("medium", None, None)),
    ("none", ("none", {"enable_thinking": False}, None)),
])
def test_the_level_is_sent_for_texts(server, effort, sent):
    server.otherwise = "A text."
    client = llm.Client(server.url, model="sample-model", effort=effort)
    assert client.write("s", "q") == "A text."
    assert asked(server) == [sent]


def test_a_refused_level_is_left_out(server):
    server.otherwise = "A text."
    server.refuse = ("reasoning_effort",)
    client = llm.Client(server.url, model="sample-model", effort="xhigh")
    assert client.write("s", "q") == client.write("s", "q") == "A text."
    assert [one[0] for one in asked(server)] == ["xhigh", None, None]  # and not tried again


def test_a_level_stays_if_something_else_was_refused(server):
    server.otherwise = "{}"
    server.refuse = ("json_schema",)
    client = llm.Client(server.url, model="sample-model", effort="low")
    client.write("s", "q", {"type": "object"})
    assert asked(server) == [("low", None, "json_schema"), (None, None, "json_schema"),
                             ("low", None, "json_object")]


def test_a_refusal_that_names_the_model_is_still_about_the_level(server):
    server.answers = [(400, "Unknown reasoning_effort 'max' for this model"), "A text."]
    assert llm.Client(server.url, model="sample-model", effort="max").write("s", "q") == "A text."
