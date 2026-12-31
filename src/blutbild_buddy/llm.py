"""A small client for every server with the OpenAI chat format.

Built on the standard library, because the app needs only a few requests: a chat, the
list of models, and what some programs say about their models elsewhere. Answers arrive
piece by piece, so that a slow model is not mistaken for a dead one, and can be stopped at
any time.
"""

import base64
import http.client
import json
import re
import socket
import ssl
import threading
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from blutbild_buddy import efforts

CONNECT_SECONDS = 10
# For one text. Many models think before they write, and both have to fit.
TEXT_TOKENS, TEXT_TOKENS_WITHOUT_THINKING = 8000, 4000
# For the assistant and the holistic analysis, which think about everything that is known.
LONG_TOKENS, LONG_TOKENS_WITHOUT_THINKING = 16000, 8000
MOST_TEXT_TOKENS = 32000  # if there is much room
LEAST_CONTEXT, MOST_CONTEXT = 2048, 10_000_000
LEAST_TOKENS = 2000  # with less room, asking for a page again makes no sense
IMAGE_TOKENS = 5000  # about, for a whole page. It depends on the model.


class ModelError(Exception):
    """`code` is translated by the interface."""

    def __init__(self, code: str, status: int | None = None, details: str = ""):
        super().__init__(code)
        self.code = code
        self.status = status
        self.details = details  # only for the model: they can contain parts of a report


class Unreachable(ModelError):
    """The computer or the program is off. Waiting helps."""


class Stopped(Exception):
    pass


@dataclass(frozen=True)
class Image:
    jpeg: bytes

    def part(self) -> dict:
        data = base64.b64encode(self.jpeg).decode()
        return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}


_THINKING = re.compile(r"<(think|thinking|reasoning)>.*?(</\1>|$)", re.DOTALL | re.IGNORECASE)
_THINKING_END = re.compile(r"^.*?</(?:think|thinking|reasoning)>", re.DOTALL | re.IGNORECASE)


_SINGLE = re.compile(r"\d|[^\w\s]")  # digits and signs


def without_thinking(text: str) -> str:
    """Some programs send the thoughts of the model as part of the answer."""
    text = _THINKING.sub("", text)
    return _THINKING_END.sub("", text).strip()


def find_json(text: str) -> object:
    """The JSON in an answer, also inside a code block or between sentences."""
    plain = without_thinking(text)
    block = re.search(r"```(?:json)?\s*(.*?)```", plain, re.DOTALL)
    for part in ([block[1]] if block else []) + [plain]:
        start = part.find("{")
        if start >= 0:
            try:
                return json.JSONDecoder().raw_decode(part[start:])[0]
            except ValueError:
                continue
    raise ModelError("answer_invalid")


def tokens(messages: list[dict]) -> int:
    """About how much room a question takes. Rather too much: nobody knows how a model counts.

    Many models take one token for every digit and sign, and results are full of them.
    """
    count = 0
    for one in messages:
        content = one["content"]
        for part in [{"text": content}] if isinstance(content, str) else content:
            count += _in_text(part["text"]) if "text" in part else IMAGE_TOKENS
    return count


def _in_text(text: str) -> int:
    single = len(_SINGLE.findall(text))
    return single + (len(text) - single) // 3


def _room(model: dict) -> int:
    """How many tokens fit into a model of the list. Only some programs say it. 0: not known."""
    # vLLM, and llama.cpp. The room that a model was trained for says nothing about the program.
    for name in ("max_model_len", "context_length"):
        if type(model.get(name)) is int and model[name] >= LEAST_CONTEXT:
            return min(model[name], MOST_CONTEXT)
    return 0


class Client:
    def __init__(self, url: str, key: str = "", model: str = "", answers: str = "schema",
                 silence: float = 600, context: int = 0, effort: str = ""):
        self.url = urlsplit(url)
        self.key = key
        self.model = model
        self.answers = answers  # gets simpler when the server refuses it
        self.silence = silence
        self.context = context  # tokens for the question and the answer. 0: not known
        self.effort = effort  # how much to think before a text. Empty: the program decides
        self.rooms: dict[str, int] = {}  # what the program says about its models, see models()
        self._listed: list[dict] = []
        self._most = 0  # what a program accepted after it had refused more
        self._extras = True  # asks the model not to think before it reads a page
        self._thinks = True  # before it writes a text
        self.takes_effort = True  # the program accepts the level in `effort`
        self._socket: socket.socket | None = None
        self._stopped = threading.Event()

    def stop(self) -> None:
        """From another thread. Closes the request, so that the model is free again."""
        self._stopped.set()
        current = self._socket
        if current is not None:
            try:
                current.shutdown(socket.SHUT_RDWR)
            except OSError:
                return

    def _send(self, method: str, path: str, body: dict | None = None, own: bool = False):
        """`own`: an address that belongs to the program and not to OpenAI's format."""
        if self._stopped.is_set():
            raise Stopped
        host, port = self.url.hostname or "", self.url.port
        if self.url.scheme == "https":
            connection = http.client.HTTPSConnection(
                host, port, timeout=CONNECT_SECONDS, context=ssl.create_default_context())
        else:
            connection = http.client.HTTPConnection(host, port, timeout=CONNECT_SECONDS)
        headers = {"Accept": "application/json", "User-Agent": "blutbild-buddy"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection.connect()
        except ssl.SSLError as error:
            raise ModelError("bad_certificate") from error
        except OSError as error:
            connection.close()
            raise Unreachable("unreachable") from error
        self._socket = connection.sock
        connection.sock.settimeout(self.silence)
        try:
            start = self.url.path.rstrip("/")
            connection.request(method, (start.removesuffix("/v1") if own else start) + path,
                               None if body is None else json.dumps(body).encode(), headers)
            return connection, connection.getresponse()
        except (OSError, http.client.HTTPException) as error:
            connection.close()
            raise self._broken(error) from error

    def _broken(self, error: Exception) -> Exception:
        if self._stopped.is_set():
            return Stopped()
        if isinstance(error, TimeoutError):
            return ModelError("silent")
        return Unreachable("interrupted")

    @staticmethod
    def _refusal(status: int, text: str) -> ModelError:
        text = text.lower()
        if status in (400, 422) and "effort" in text:
            return ModelError("refused", status)  # often names the model as well
        if status in (401, 403):
            return ModelError("key_wrong", status)
        if status == 404:
            return ModelError("model_unknown" if "model" in text else "address_wrong", status)
        if status == 413 or ("context" in text and re.search(r"exceed|length|size|long", text)):
            return ModelError("too_long", status)
        if "image" in text or "vision" in text or "mmproj" in text or "multimodal" in text:
            return ModelError("no_images", status)
        if "model" in text and re.search(r"not found|not exist|unknown|not loaded", text):
            return ModelError("model_unknown", status)
        if status in (408, 429, 500, 502, 503, 504):
            # Many programs answer like this while they load a model.
            return Unreachable("busy", status)
        return ModelError("refused", status)

    def _get(self, path: str, own: bool = False) -> str:
        connection, response = self._send("GET", path, own=own)
        try:
            text = response.read(2_000_000).decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as error:
            raise self._broken(error) from error
        finally:
            connection.close()
        if response.status != 200:
            raise self._refusal(response.status, text)
        return text

    def models(self) -> list[str]:
        text = self._get("/models")
        try:
            found = json.loads(text)["data"]
            self.rooms = {str(one["id"]): _room(one) for one in found}
            self._listed = found
            return sorted(self.rooms)[:200]
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ModelError("address_wrong") from error

    def efforts(self) -> dict[str, efforts.Efforts]:
        """The levels of the models from models(), as far as the program says them."""
        found = {str(one["id"]): said for one in self._listed if (said := efforts.in_list(one))}
        owners = {one.get("owned_by") for one in self._listed}
        try:
            if "organization_owner" in owners:  # what LM Studio writes there
                return found | efforts.lm_studio(json.loads(self._get("/api/v1/models", True)))
            if "strata" in owners and not found:
                said = efforts.strata(json.loads(self._get("/props", True)))
                return {str(one["id"]): said for one in self._listed
                        if one.get("owned_by") == "strata"} if said else {}
        except (ModelError, ValueError):
            pass  # an older version. The list of models is there all the same
        return found

    def chat(self, system: str, content: str | list, schema: dict | None = None,
             max_tokens: int = 8000, thinking: bool = True, history: list | None = None,
             on_text: Callable[[int], None] | None = None, shrink: bool = False,
             temperature: float = 0.1) -> str:
        """The answer without thoughts. With a schema it is hoped to be JSON.

        Whoever asked for JSON has to check it: not every program holds to it.
        Some programs refuse if the question and the longest answer do not fit together. With
        `shrink`, they are asked again for a shorter one, which is usually long enough.
        """
        messages = [{"role": "system", "content": system}, *(history or []),
                    {"role": "user", "content": content}]
        if self.context:
            room = self.context - tokens(messages) - (
                _in_text(json.dumps(schema)) if schema else 0)
            max_tokens = min(max_tokens, max(room, self.context // 4))
        if shrink and self._most:
            max_tokens = min(max_tokens, self._most)
        while True:
            body = {
                "model": self.model, "stream": True, "temperature": temperature,
                "max_tokens": max_tokens, "messages": messages,
            }
            if schema and self.answers == "schema":
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "answer", "strict": True, "schema": schema}}
            elif schema and self.answers == "json":
                body["response_format"] = {"type": "json_object"}
            if self.effort and self.takes_effort and (thinking or self.effort == efforts.NONE):
                body["reasoning_effort"] = efforts.word(self.effort)
            if self._extras and not thinking:
                body["chat_template_kwargs"] = {"enable_thinking": False}
            try:
                return self._stream(body, on_text)
            except ModelError as error:
                if (shrink and error.code == "too_long" and error.status != 413
                        and max_tokens // 2 >= LEAST_TOKENS):
                    max_tokens = self._most = max_tokens // 2
                    continue
                if error.status not in (400, 422, 500, 501) or error.code in (
                        "too_long", "no_images", "model_unknown"):
                    raise
                # Leave out one special wish after the other.
                if "reasoning_effort" in body:
                    self.takes_effort = False
                elif "chat_template_kwargs" in body:
                    self._extras = False
                    self.takes_effort = True  # it was not the level, or not only
                elif "response_format" in body:
                    self.takes_effort = True
                    self.answers = "json" if self.answers == "schema" else "text"
                else:
                    raise

    def write(self, system: str, question: str, schema: dict | None = None,
              history: list | None = None, temperature: float = 0.1, long: bool = False) -> str:
        """A text. The model may think first, unless that leaves no room for the text.

        `long`: it has to think about everything that is known, not only about one result.
        """
        usual, least, share = ((LONG_TOKENS, LONG_TOKENS_WITHOUT_THINKING, 2) if long
                               else (TEXT_TOKENS, TEXT_TOKENS_WITHOUT_THINKING, 4))
        most = max(usual, min(self.context // share, MOST_TEXT_TOKENS))
        while self._thinks:
            try:
                return self.chat(system, question, schema, most, history=history,
                                 thinking=self.effort != efforts.NONE, temperature=temperature)
            except ModelError as error:
                if error.code not in ("answer_cut", "answer_empty", "too_long"):
                    raise
                # Some programs refuse if the room for the answer does not fit.
                if error.code == "too_long" and error.status != 413 and most > TEXT_TOKENS:
                    most = max(most // 2, TEXT_TOKENS)
                    continue
                self._thinks = False
        return self.chat(system, question, schema, least, thinking=False, history=history,
                         shrink=True, temperature=temperature)

    def _stream(self, body: dict, on_text) -> str:
        connection, response = self._send("POST", "/chat/completions", body)
        parts, ended, reason = [], False, None
        try:
            if response.status != 200:
                raise self._refusal(response.status,
                                    response.read(20_000).decode("utf-8", "replace"))
            if "event-stream" not in (response.getheader("Content-Type") or ""):
                answer = json.loads(response.read(5_000_000))
                choice = answer["choices"][0]
                parts, ended, reason = ([choice["message"].get("content") or ""], True,
                                        choice.get("finish_reason"))
            while not ended:
                line = response.readline(1_000_000)
                if not line:
                    break
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    ended = True
                    break
                event = json.loads(data)
                if event.get("error"):
                    raise self._refusal(400, json.dumps(event["error"]))
                for choice in event.get("choices") or []:
                    # Thoughts come as "reasoning_content" and are not even collected.
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        parts.append(piece)
                        if on_text:
                            on_text(len(parts))
                    if choice.get("finish_reason"):
                        reason, ended = choice["finish_reason"], True
        except (OSError, http.client.HTTPException) as error:
            raise self._broken(error) from error
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            raise ModelError("answer_invalid") from error
        finally:
            connection.close()
            self._socket = None
        if self._stopped.is_set():
            raise Stopped
        if not ended:
            raise Unreachable("interrupted")
        if reason == "length":
            raise ModelError("answer_cut")
        text = without_thinking("".join(parts))
        if not text:
            raise ModelError("answer_empty")
        return text
