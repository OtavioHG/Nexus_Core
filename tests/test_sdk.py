"""Exercise the Python SDK against the production HTTP handler without sockets."""
import io
import json
import tempfile
import unittest
import urllib.error
from contextlib import closing
from unittest.mock import patch
from urllib.parse import urlsplit

from nexus2.app import App
from nexus2.core import Store
from sdk.python.nexus_client import NexusClient, NexusError
from tests.fixtures import FixtureTransport, HTTPHarness, KEY, parse


class SDKTest(unittest.TestCase):
    def test_python_client_with_authenticated_gateway(self):
        with tempfile.TemporaryDirectory() as folder, closing(App(Store(folder), FixtureTransport())) as app:
            http = HTTPHarness(app)
            app.gateway.put("openrouter", {"secret": KEY, "blocked": True})
            app.gateway.refresh("openrouter").result(4)
            status, created = parse(http.request("POST", "/api/keys", {
                "name": "SDK fixture", "projects": ["personal"],
            }))
            self.assertEqual(status, 200)

            def open_request(request, timeout):
                url = urlsplit(request.full_url)
                path = url.path + ("?" + url.query if url.query else "")
                headers = dict(request.header_items())
                headers["X-Nexus-Session"] = ""
                status, response_headers, body = http.request(
                    request.get_method(), path,
                    json.loads(request.data) if request.data else None,
                    headers,
                )
                if status >= 400:
                    raise urllib.error.HTTPError(request.full_url, status, "",
                                                 response_headers, io.BytesIO(body))
                return io.BytesIO(body)

            with patch("urllib.request.urlopen", side_effect=open_request):
                client = NexusClient(created["key"])
                self.assertEqual(client.health()["version"], "2.3.0")
                self.assertTrue(client.list_models()["data"])
                messages = [{"role": "user", "content": "Fixture"}]
                model = "openrouter/test/free:free"
                reply = client.chat_completions(messages, model=model)
                self.assertEqual(reply["choices"][0]["message"]["content"], "Olá, mundo!")
                chunks = list(client.chat_completions(messages, model=model, stream=True))
                self.assertTrue(chunks)
                with self.assertRaises(NexusError) as failure:
                    NexusClient("invalid").list_models()
                self.assertEqual(failure.exception.status, 401)
