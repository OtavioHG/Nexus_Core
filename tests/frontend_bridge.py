"""Backend bridge for browser and DOM tests under environments with no TCP listener."""

import base64
import json
import sys
import tempfile

from nexus2.app import App
from nexus2.core import Store
from tests.fixtures import FixtureTransport, HTTPHarness, complete


def main():
    with tempfile.TemporaryDirectory() as folder:
        transport = FixtureTransport()
        transport.reply = lambda *_: complete(
            "Olá da suíte.\n\n**Texto seguro**\n\n<script>window.nexusUnsafe = true</script>\n\n"
            "```python\nprint('Nexus')\n```\n\n| Rota | Estado |\n| --- | --- |\n| Groq | Ativa |")
        app = App(Store(folder), transport)
        http = HTTPHarness(app)
        try:
            for line in sys.stdin:
                request = json.loads(line)
                status, headers, body = http.request(request["method"], request["path"], request.get("body"),
                                                     request.get("headers"))
                print(json.dumps({"id": request["id"], "status": status, "headers": headers,
                                  "body": base64.b64encode(body).decode()}), flush=True)
        finally:
            app.close()


if __name__ == "__main__":
    main()
