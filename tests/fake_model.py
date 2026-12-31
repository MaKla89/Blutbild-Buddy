"""A stand-in for a language model server on the local network.

It can answer correctly, slowly or wrongly, so that the tests cover what the many
real programs do. It copies the invented pages of samples.py.
"""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from blutbild_buddy import aireview, home_pages, meaning, samples


def copied(one: samples.Sample, **head) -> dict:
    """The correct answer for a sample page."""
    dates = one.dates or [""]
    columns = [{"index": 0, "header": "Untersuchung", "role": "name", "date": ""}]
    columns += [{"index": number + 1, "header": header or "Ergebnis", "role": "result",
                 "date": header} for number, header in enumerate(dates)]
    last = len(columns)
    columns += [{"index": last, "header": "Einheit", "role": "unit", "date": ""},
                {"index": last + 1, "header": "Referenzbereich", "role": "range", "date": ""}]
    material, rows = "blood", []
    for row in one.rows:
        if len(row) == 1:
            material = "urine" if row[0].startswith("Urin") else "blood"
            continue
        rows.append({"name": row[0], "heading": "", "material": material, "unit": row[3],
                     "range": row[2], "unsure": False,
                     "values": [{"column": number + 1, "text": value}
                                for number, value in enumerate(row[1])]})
    findings = [{"quote": text, "title": text.rstrip("."), "area": "urine",
                 "follow_up": "empfehlen" in text} for text in one.remarks]
    return {"person": one.patient, "birth_date": one.birth_date, "sample_date": one.taken,
            "report_date": one.reported, "laboratory": one.laboratory, "columns": columns,
            "rows": rows, "findings": findings} | head


class Cut(str):
    """An answer that ends in the middle, because there is no more room."""


class FakeModel:
    def __init__(self):
        self.answers: list = []  # used one after the other: text, dict or (status, text)
        self.otherwise = copied(samples.BLOOD)
        self.requests: list[dict] = []
        # What names and words mean, by their printed text. Asked for in a separate request.
        self.meanings: dict[str, str] = {}
        self.asked: list[str] = []
        # The page as it really is, for the AI review: copied(...). Else the answer from above.
        self.truth: dict | None = None
        self.checked: list[str] = []
        # What kind of page a file begins with, one after the other. Else it is a report.
        self.kinds: list = []
        self.looked = 0
        self.pictures: list[int] = []  # how many came with each of these questions
        self.most_pictures = 9
        self.keys: list[str | None] = []
        self.models = ["sample-model", "second-model"]
        self.pages: dict[str, dict] = {}  # what else the program answers, by its address
        self.key = ""
        self.delay = 0.0  # between two pieces
        self.first_delay = 0.0
        self.refuse: tuple[str, ...] = ()  # fields that lead to an error
        self.broken = threading.Event()  # set when the app closed a request
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _json(self, status, value):
                body = value.encode() if isinstance(value, str) else json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _allowed(self):
                outer.keys.append(self.headers.get("Authorization"))
                if outer.key and outer.keys[-1] != f"Bearer {outer.key}":
                    self._json(401, {"error": {"message": "invalid key"}})
                    return False
                return True

            def do_GET(self):
                if self._allowed():
                    if self.path == "/v1/models":
                        self._json(200, {"data": [one if isinstance(one, dict) else {"id": one}
                                              for one in outer.models]})
                    elif self.path in outer.pages:
                        self._json(200, outer.pages[self.path])
                    else:
                        self._json(404, "not found")

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self._allowed():
                    return
                if body["messages"][0]["content"] == meaning.SYSTEM:
                    outer.asked.append(body["messages"][1]["content"])
                    self._stream(json.dumps(outer.meant(outer.asked[-1])))
                    return
                if body["messages"][0]["content"] == home_pages.SYSTEM:
                    outer.looked += 1
                    answer = outer.kind_of(body)
                    self._stream(answer if isinstance(answer, str) else json.dumps(answer))
                    return
                if body["messages"][0]["content"] == aireview.SYSTEM:
                    *pictures, text = body["messages"][1]["content"]
                    if len(pictures) > outer.most_pictures:
                        self._json(400, {"error": {"message": "At most 1 image(s)"}})
                        return
                    outer.pictures.append(len(pictures))
                    outer.checked.append(text["text"])
                    self._stream(json.dumps(outer.look(outer.checked[-1])))
                    return
                outer.requests.append(body)
                if self.path != "/v1/chat/completions":
                    self._json(404, "not found")
                    return
                if body["model"] not in [one["id"] if isinstance(one, dict) else one
                                         for one in outer.models]:
                    self._json(404, {"error": {"message": "model not found"}})
                    return
                for name in outer.refuse:
                    kind = body.get("response_format", {}).get("type")
                    if name in body or kind == name:
                        self._json(400, {"error": {"message": f"unknown field {name}"}})
                        return
                answer = outer.answers.pop(0) if outer.answers else outer.otherwise
                if callable(answer):
                    answer = answer(body)
                if isinstance(answer, tuple):
                    self._json(*answer)
                    return
                text = answer if isinstance(answer, str) else json.dumps(answer)
                self._stream(text)

            def _stream(self, text):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    time.sleep(outer.first_delay)
                    for start in range(0, len(text), 400):
                        piece = {"choices": [{"delta": {"content": text[start:start + 400]}}]}
                        self.wfile.write(b"data: " + json.dumps(piece).encode() + b"\n\n")
                        self.wfile.flush()
                        time.sleep(outer.delay)
                    reason = "length" if isinstance(text, Cut) else "stop"
                    end = {"choices": [{"delta": {}, "finish_reason": reason}]}
                    self.wfile.write(b"data: " + json.dumps(end).encode()
                                     + b"\n\ndata: [DONE]\n\n")
                except OSError:
                    outer.broken.set()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def kind_of(self, _body: dict) -> dict | str:
        return self.kinds.pop(0) if self.kinds else {"kind": "report", "readings": []}

    def meant(self, question: str) -> dict:
        tests, words = question.split("\nTESTS\n")[1].split("\nWORDS\n")
        return {kind: [{"number": number, "id": next(
            (one for text, one in self.meanings.items() if json.dumps(
                text, ensure_ascii=False) in line), "")}
            for number, line in enumerate(lines.strip().splitlines(), 1) if line != "none"]
            for kind, lines in (("tests", tests), ("words", words))}

    def look(self, question: str) -> dict:
        """One detail of the page, for the AI review."""
        page = self.truth or self.otherwise
        quoted = re.findall(r'"(.*?)"', question)
        if "begins with" in question:
            found = next((one for one in page["findings"] if one["quote"].startswith(quoted[0])),
                         None)
            return {"quote": found["quote"] if found else "", "about": "patient",
                    "clear": bool(found)}
        if "Does it hold measured results" in question:
            return {"id": "result", "clear": True}
        if "TESTS (id" in question or "MEANINGS (id" in question:
            return {"id": self.meanings.get(quoted[0], ""), "clear": True}
        number = re.search(r"take number (\d+)\)", question.split("column of results")[0])
        rows = [one for one in page["rows"] if one["name"] == quoted[0]]
        columns = [one for one in page["columns"] if one["role"] == "result"]
        if "column of results" in question:
            header = re.search(r'with the heading "(.*?)"', question)[1]
            columns = [one for one in columns if one["header"] == header]
        row = rows[int(number[1]) - 1 if number else 0] if rows else None
        cell = row and next((one["text"] for one in row["values"]
                             if one["column"] == columns[0]["index"]), None)
        if cell is None:
            return {"value": "", "unit": "", "range": "", "date": "", "clear": False}
        return {"value": cell, "unit": row["unit"], "range": row["range"],
                "date": columns[0]["date"] or page["sample_date"], "clear": True}

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
