import http.client
import io
import json
from contextlib import contextmanager
from types import SimpleNamespace

from nexus2.core import encode
from nexus2.server import Handler

KEY = "fixture-key-123456"
MODELS = [
    {"id": "test/free:free", "name": "Rota gratuita", "pricing": {"prompt": "0", "completion": "0"},
     "supported_parameters": ["tools", "response_format"], "context_length": 32000},
    {"id": "test/paid", "name": "Rota paga", "pricing": {"prompt": "1", "completion": "1"},
     "supported_parameters": ["tools", "response_format"]},
]


def sse(*frames):
    return b"".join(b"data: " + (frame.encode() if isinstance(frame, str) else encode(frame).encode()) + b"\r\n\r\n"
                    for frame in frames)


def chunk(content, **fields):
    return {"choices": [{"index": 0, "delta": {"content": content, **fields}}]}


def complete(text, model=None):
    frames = [chunk(text), {"choices": [{"delta": {}, "finish_reason": "stop"}]},
              {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}}]
    if model:
        frames[0]["model"] = model
    return sse(*frames, "[DONE]")


class FakeReply(io.BytesIO):
    status = 200

    def __init__(self, value, content_type):
        super().__init__(value)
        self.content_type = content_type

    def getheader(self, key, default=None):
        return self.content_type if key.lower() == "content-type" else default


class FixtureTransport:
    def __init__(self):
        self.calls = []
        self.metadata = {}
        self.reply = None

    def close(self):
        pass

    @contextmanager
    def open(self, provider, secret, target, payload, cancel):
        cancel.check()
        self.calls.append((provider["id"], target, payload, secret))
        if payload is None:
            if target == "/api/v1/key":
                data = self.metadata.get("openrouter-key", {"data": {"is_free_tier": True}})
            else:
                data = self.metadata.get(provider["id"], {"data": MODELS})
            if callable(data):
                data = data(target)
        else:
            data = self.reply(provider, payload, cancel) if self.reply else complete("Olá, mundo!")
        if isinstance(data, bytes):
            content_type = "text/event-stream"
        else:
            content_type = "application/json"
            data = encode(data).encode()
        with FakeReply(data, content_type) as response:
            yield response


def grant_free_quota(store, provider, models, remaining=500):
    """Fixture for an adapter that guarantees requests stop before paid overage."""
    import time

    with store.db(True) as db:
        for model in models:
            row = db.execute("SELECT details FROM cost_evidence WHERE provider=? AND model=?", (provider, model)).fetchone()
            details = json.loads(row["details"])
            details["request_quota"] = {"no_overage": True, "uses_credits": False,
                                        "remaining": remaining, "expires": time.time() + 300}
            db.execute("UPDATE cost_evidence SET cost='free_tier',details=? WHERE provider=? AND model=?",
                       (encode(details), provider, model))


class MemoryConnection:
    def __init__(self, data=b""):
        self.source = io.BytesIO(data)
        self.sent = io.BytesIO()

    def settimeout(self, _):
        pass

    def makefile(self, mode, *args):
        if mode == "rb":
            return self.source
        raise ValueError(mode)

    def sendall(self, data):
        self.sent.write(data)

    def close(self):
        pass


class HTTPHarness:
    """Exercise stdlib HTTP parsing and the production handler with in-memory byte streams."""
    def __init__(self, app):
        self.server = SimpleNamespace(app=app, session="fixture-session", hosts={"localhost"})

    def request(self, method, path, body=None, headers=None):
        headers = {"Host": "localhost", "X-Nexus-Session": self.server.session, "Connection": "close", **(headers or {})}
        if body is not None:
            body = encode(body).encode()
            headers.setdefault("Content-Type", "application/json")
            headers["Content-Length"] = str(len(body))
        head = "\r\n".join([f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, v in headers.items())])
        request = MemoryConnection(head.encode() + b"\r\n\r\n" + (body or b""))
        Handler(request, "", self.server)
        response = http.client.HTTPResponse(MemoryConnection(request.sent.getvalue()), method=method)
        response.begin()
        return response.status, dict(response.getheaders()), response.read()


def parse(result):
    return result[0], json.loads(result[2])
