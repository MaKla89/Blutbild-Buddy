"""The differences between the programs that provide a language model."""

import threading
import time

import pytest
from fake_model import Cut, FakeModel

from blutbild_buddy import llm, settings


@pytest.fixture
def server():
    model = FakeModel()
    yield model
    model.close()


def client(server, **more):
    return llm.Client(server.url, model="sample-model", **more)


def failing(call) -> str:
    with pytest.raises(llm.ModelError) as found:
        call()
    return found.value.code


def test_models_and_a_short_answer(server):
    server.answers = ["Yes."]
    one = client(server)
    assert one.models() == ["sample-model", "second-model"]
    assert one.chat("system", "question") == "Yes."
    assert server.keys == [None, None]


def test_access_key(server):
    server.key = "invented-key"
    assert failing(client(server).models) == "key_wrong"
    assert client(server, key="invented-key").models()


def test_what_the_server_does_not_know_is_left_out(server):
    server.refuse = ("chat_template_kwargs", "json_schema")
    server.answers = ['{"a": 1}'] * 4
    one = client(server)
    assert llm.find_json(one.chat("s", "q", {"type": "object"}, thinking=False)) == {"a": 1}
    assert one.answers == "json"
    count = len(server.requests)
    one.chat("s", "q", {"type": "object"}, thinking=False)
    assert len(server.requests) == count + 1  # remembered
    server.refuse = ("response_format", "chat_template_kwargs")
    one.chat("s", "q", {"type": "object"}, thinking=False)
    assert one.answers == "text"


def test_a_text_without_room_is_written_without_thinking(server):
    one = client(server)
    server.answers = [Cut("<think>Well, first of all"), "A text.", "Another."]
    assert [one.write("s", "q"), one.write("s", "q")] == ["A text.", "Another."]
    assert ["chat_template_kwargs" in body for body in server.requests] == [False, True, True]
    assert server.requests[0]["max_tokens"] > server.requests[1]["max_tokens"]
    # Only thoughts, or a program that refuses because so much room does not fit.
    for first in ("<think>Only thoughts</think>", (400, "maximum context length exceeded")):
        server.answers = [first, "A text."]
        assert client(server).write("s", "q") == "A text."
    # It is asked once more, not for ever, and not at all for other reasons.
    before = len(server.requests)
    server.answers = [Cut("a"), Cut("b")]
    assert failing(lambda: client(server).write("s", "q")) == "answer_cut"
    server.answers = [(401, "no")]
    assert failing(lambda: client(server).write("s", "q")) == "key_wrong"
    assert len(server.requests) == before + 3


def test_a_program_without_room_for_the_longest_answer(server):
    """vLLM refuses if the page and 16000 tokens do not fit together."""
    server.answers = [(400, "maximum context length is 16384 tokens"), "A page.", "Another."]
    one = client(server)
    read = lambda: one.chat("s", "q", max_tokens=16000, thinking=False, shrink=True)  # noqa: E731
    assert (read(), read()) == ("A page.", "Another.")
    assert [body["max_tokens"] for body in server.requests] == [16000, 8000, 8000]  # remembered
    # The page itself is too long. This ends, and says so.
    server.answers = [(400, "maximum context length exceeded")] * 9
    assert failing(lambda: client(server).chat(
        "s", "q", max_tokens=16000, thinking=False, shrink=True)) == "too_long"
    assert [body["max_tokens"] for body in server.requests[3:]] == [16000, 8000, 4000, 2000]


def test_answers_fit_into_the_context_that_is_set(server):
    server.otherwise = "A text."
    page = [{"type": "text", "text": "Copy this page."}, llm.Image(b"jpeg").part()]

    def asked(context, content, **more):
        client(server, context=context).chat("s" * 3000, content, thinking=False, **more)
        return server.requests[-1]["max_tokens"]

    assert asked(0, page, max_tokens=16000) == 16000
    assert 8000 < asked(16384, page, max_tokens=16000) < 16384 - 1000 - llm.IMAGE_TOKENS
    assert asked(65536, page, max_tokens=16000) == 16000  # a limit, not a wish
    assert asked(4096, page, max_tokens=16000) == 1024
    # A model with much room may think longer before it writes.
    for context, most in ((0, 8000), (16384, 8000), (65536, 16384), (1_000_000, 32000)):
        client(server, context=context).write("s", "q")
        assert server.requests[-1]["max_tokens"] == most
    # The assistant thinks about everything that is known, so it gets half of the room.
    for context, most in ((0, 16000), (65536, 32000), (1_000_000, 32000)):
        client(server, context=context).write("s", "q", long=True)
        assert server.requests[-1]["max_tokens"] == most
    client(server, context=16384).write("s" * 9000, "q", long=True)
    assert server.requests[-1]["max_tokens"] == 16384 - 3000


def test_much_room_to_think_only_if_the_program_allows_it(server):
    server.answers = [(400, "maximum context length exceeded")] * 2 + ["A text."]
    assert client(server).write("s", "q", long=True) == "A text."
    assert [one["max_tokens"] for one in server.requests] == [16000, 8000, 8000]
    assert ["chat_template_kwargs" in one for one in server.requests] == [False, False, True]
    server.requests.clear()
    server.answers = [Cut("a"), "A text."]
    assert client(server).write("s", "q", long=True) == "A text."
    assert [one["max_tokens"] for one in server.requests] == [16000, 8000]
    server.requests.clear()  # the question itself is too long
    server.answers = [(400, "maximum context length exceeded")] * 9
    assert failing(lambda: client(server).write("s", "q", long=True)) == "too_long"
    assert [one["max_tokens"] for one in server.requests] == [16000, 8000, 8000, 4000, 2000]


def test_digits_need_more_room_than_letters():
    """The tokenizers of Qwen 3, Gemma 3, Llama 3 and Mistral count 27 to 36 here. A third of
    the length would be 14, so twice as much would have been sent as there is room for."""
    line = "- [R1] 03.03.2018: 96 µg/l, range 13 to 148"
    assert 27 <= llm.tokens([{"content": line}]) <= 36


def test_some_programs_say_how_much_room_there_is(server):
    server.models = [
        {"id": "vllm", "max_model_len": 32768}, {"id": "llama", "context_length": 8192},
        {"id": "trained", "meta": {"n_ctx_train": 262144}}, {"id": "odd", "context_length": "?"}]
    one = client(server)
    assert one.models() == ["llama", "odd", "trained", "vllm"]
    assert one.rooms == {"vllm": 32768, "llama": 8192, "trained": 0, "odd": 0}


@pytest.mark.parametrize("text", [
    '<think>First {"a": 5}</think>{"a": 1}', 'thoughts</think>\n{"a": 1}',
    'Here you are:\n```json\n{"a": 1}\n```\nDone.', '{"a": 1} And more.',
])
def test_json_is_found(text):
    assert llm.find_json(text) == {"a": 1}


def test_thoughts_are_never_shown(server):
    server.answers = ["<think>secret</think>Answer", "<think>only thoughts"]
    assert client(server).chat("s", "q") == "Answer"
    assert failing(lambda: client(server).chat("s", "q")) == "answer_empty"


@pytest.mark.parametrize(("status", "text", "code"), [
    (404, '{"error": "model \\"x\\" not found"}', "model_unknown"),
    (404, "page not found", "address_wrong"),
    (400, "this model does not support image input", "no_images"),
    (500, "image input is not supported - hint: provide the mmproj", "no_images"),
    (400, "the request exceeds the available context size", "too_long"),
    (503, "Loading model", "busy"), (401, "", "key_wrong"),
    (418, "", "refused"),
])
def test_refusals_are_explained(server, status, text, code):
    server.answers = [(status, text)] * 5
    assert failing(lambda: client(server).chat("s", "q")) == code


def test_computer_is_off():
    assert failing(llm.Client("http://127.0.0.1:9/v1").models) == "unreachable"


def test_silence_is_noticed_but_slowness_is_not(server):
    server.first_delay = 0.6
    assert failing(lambda: client(server, silence=0.2).chat("s", "q")) == "silent"
    server.first_delay, server.delay, server.answers = 0, 0.1, ["x" * 2400]
    assert len(client(server, silence=0.4).chat("s", "q")) == 2400


def test_stopping_closes_the_request(server):
    server.delay, server.answers = 0.05, ["x" * 400 * 100]
    one = client(server)
    threading.Timer(0.3, one.stop).start()
    start = time.monotonic()
    with pytest.raises(llm.Stopped):
        one.chat("s", "q")
    assert time.monotonic() - start < 2
    assert server.broken.wait(5)  # the graphics card is free again


@pytest.mark.parametrize(("url", "cloud"), [
    ("http://192.168.1.20:8080/v1", False), ("http://10.0.0.5/v1", False),
    ("http://localhost:11434/v1", False), ("http://gaming-pc:8080/v1", False),
    ("http://pc.local/v1", False), ("http://pc.fritz.box/v1", False),
    ("http://[fd00::1]:8080/v1", False), ("https://api.example.com/v1", True),
    ("http://8.8.8.8/v1", True), ("", False), ("http://fritz.box/v1", False),
    ("http://somebody.box/v1", True), ("http://notfritz.box/v1", True),
    # Other ways to write 8.8.8.8.
    ("http://134744072/v1", True), ("http://0x08080808/v1", True),
    ("http://[::ffff:8.8.8.8]/v1", True), ("http://[::ffff:192.168.1.20]/v1", False),
    ("http://pc2/v1", False), ("http://0xpc/v1", False),
])
def test_cloud_or_home(url, cloud):
    assert settings.is_cloud(url) is cloud


@pytest.mark.parametrize("typed", [
    "192.168.1.20:8080", "http://192.168.1.20:8080/", "http://192.168.1.20:8080/v1/",
    "http://192.168.1.20:8080/v1/chat/completions", " http://192.168.1.20:8080/v1/models",
])
def test_address_with_and_without_ending(typed):
    found = settings.with_url(settings.ModelSettings(), typed)
    assert found.url == "http://192.168.1.20:8080/v1"
    assert not found.ready  # no model yet


def test_nothing_goes_unencrypted_to_the_internet_by_mistake():
    found = settings.with_url(settings.ModelSettings(), "api.example.com/v1")
    assert found.url == "https://api.example.com/v1"


def test_key_is_encrypted_with_a_file_outside_the_database(folder):
    hidden = settings.encrypt(folder, "invented-key")
    assert "invented" not in hidden and settings.decrypt(folder, hidden) == "invented-key"
    assert folder.key.stat().st_mode & 0o077 == 0
    folder.key.unlink()
    assert settings.decrypt(folder, hidden) == ""
