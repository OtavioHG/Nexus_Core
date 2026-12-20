"""Controlled HTTP backend for browser and DOM tests."""

import base64
import json
import sys
import tempfile
import threading

from nexus2.app import App
from nexus2.core import Store
from nexus2.server import Server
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
            if "--serve" in sys.argv:
                with Server(app, 0) as server:
                    worker = threading.Thread(target=server.serve_forever, daemon=True)
                    worker.start()
                    print(json.dumps({"origin": f"http://127.0.0.1:{server.server_address[1]}"}), flush=True)
                    try:
                        sys.stdin.read()
                    finally:
                        server.shutdown()
                        worker.join()
                return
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
