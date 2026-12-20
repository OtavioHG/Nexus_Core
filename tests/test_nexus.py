import http.client
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from nexus2.agents import graph
from nexus2.app import App
from nexus2.core import Cancel, Problem, SCHEMA, Store
from nexus2.gateway import Transport, address, normalize_model, retry_after, upstream
from nexus2.maintenance import backup, instance_lock, restore
from nexus2.router import Route, StreamRedactor
from nexus2.workspace import file_path

from tests.fixtures import (FixtureTransport, HTTPHarness, KEY, MODELS, MemoryConnection, chunk, complete,
                            grant_free_quota, parse, sse)

ROOT = Path(__file__).resolve().parents[1]
CHAT = [{"role": "user", "content": "Olá"}]
BASE = "/api/projects/personal"
ROUTE = {"mode": "manual", "provider": "openrouter", "model": "test/free:free"}


class Nexus(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.transport = FixtureTransport()
        self.store = Store(self.root / "data")
        self.app = App(self.store, self.transport)
        self.addCleanup(self.app.close)
        self.http = HTTPHarness(self.app)

    def provider(self, key="openrouter", **data):
        self.app.gateway.put(key, {"secret": KEY, "blocked": True, **data})
        self.app.gateway.refresh(key).result(3)

    def call(self, method, endpoint, body=None):
        return parse(self.http.request(method, endpoint, body))

    def route(self, name="test/free:free", provider="openrouter"):
        return Route("manual", provider, name)

    def infer(self, route=None, **kwargs):
        return self.app.router.complete("personal", route or self.route(), CHAT, Cancel(), **kwargs)

    def queued(self, key, desired):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            row = self.app.agents.get("personal", key)
            if row["state"] in desired:
                return row
            time.sleep(.018)
        self.fail(row)

    def test_browser_entry_and_real_http_chat_stream(self):
        status, headers, html = self.http.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"O que vamos criar?", html)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(self.call("GET", "/api/session"), (200, {"session": "fixture-session"}))
        self.assertEqual(self.call("POST", "/api/providers/openrouter", {"secret": KEY})[0], 200)
        self.app.gateway.refresh("openrouter").result(3)
        _, chat = self.call("POST", BASE + "/chats", {})
        endpoint = BASE + "/chats/" + chat["id"]
        text = "Teste de streaming"
        status, headers, body = self.http.request("POST", endpoint + "/generate",
                                                 {"id": "request-123", "text": text, "route": ROUTE})
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/event-stream"))
        for event in ("route", "delta", "done"):
            self.assertIn(("event: " + event).encode(), body)
        self.assertIn("Olá, mundo!".encode(), body)
        _, saved = self.call("GET", endpoint)
        self.assertEqual([m["role"] for m in saved["messages"]], ["user", "assistant"])
        self.assertEqual(saved["messages"][-1]["meta"]["requested"], "test/free:free")
        self.assertEqual(saved["messages"][-1]["meta"]["usage"]["total_tokens"], 8)
        status, duplicate = self.call("POST", endpoint + "/generate", {"id": "request-123", "text": text, "route": ROUTE})
        self.assertEqual((status, duplicate["error"]["code"]), (409, "duplicate"))
        self.assertEqual(sum(call[2] is not None for call in self.transport.calls), 1)
        self.assertEqual(self.http.request("POST", endpoint + "/generate",
                                           {"id": "request-retry", "regenerate": True, "route": ROUTE})[0], 200)
        self.assertEqual(sum(m["role"] == "user" for m in self.call("GET", endpoint)[1]["messages"]), 1)

    def test_discovery_asynchronous_and_no_inference(self):
        started, release = threading.Event(), threading.Event()

        def delayed(_):
            started.set()
            release.wait(3)
            return {"data": MODELS}

        self.transport.metadata["openrouter"] = delayed
        self.assertEqual(self.call("POST", "/api/providers/openrouter", {"secret": KEY})[0], 200)
        self.assertTrue(started.wait(1))
        self.assertTrue(self.call("GET", "/api/providers")[1]["providers"][0]["refreshing"])
        self.assertEqual(self.call("GET", "/api/models")[1]["total"], 0)
        future = self.app.gateway.refresh("openrouter")
        self.assertIs(future, self.app.gateway.refresh("openrouter"))
        release.set()
        self.assertEqual(future.result(3)["count"], 2)
        self.assertEqual([call[1] for call in self.transport.calls], ["/api/v1/key", "/api/v1/models"])
        self.assertTrue(all(call[2] is None for call in self.transport.calls))

    def test_public_catalog_cannot_mask_rejected_openrouter_key(self):
        self.transport.metadata["openrouter-key"] = lambda _: (_ for _ in ()).throw(upstream(401))
        self.provider()
        provider = self.call("GET", "/api/providers")[1]["providers"][0]
        self.assertEqual(provider["status"]["code"], "authentication")
        self.assertFalse(provider["verified"])
        self.assertEqual({call[1] for call in self.transport.calls}, {"/api/v1/key"})

    def test_finance_independent_paid_unknown_and_free(self):
        self.provider()
        self.provider("groq", blocked=False)
        self.assertEqual(self.infer()["text"], "Olá, mundo!")
        self.assertEqual(self.infer()["requested"], "test/free:free")
        self.assertEqual(self.transport.calls[-1][2]["provider"]["max_price"]["request"], 0)
        with self.assertRaisesRegex(Problem, "Bloqueio de cobrança"):
            self.infer(self.route("test/paid"))
        with self.assertRaisesRegex(Problem, "Bloqueio de cobrança"):
            self.infer(self.route("test/paid", "groq"))
        self.store.settings({"strict_free": False})
        self.assertEqual(self.infer(self.route("test/paid", "groq"))["provider"], "groq")
        self.provider("openai", blocked=False)
        self.app.gateway.manual("openai", "external/unknown", {"cost": "unknown"})
        self.assertEqual(self.infer(self.route("external/unknown", "openai"))["provider"], "openai")
        self.app.gateway.put("groq", {"blocked": True})
        with self.assertRaises(Problem):
            self.infer(self.route("test/paid", "groq"))
        self.assertEqual(self.infer()["provider"], "openrouter")
        self.assertEqual(self.infer(self.route("external/unknown", "openai"))["provider"], "openai")

    def test_paid_and_variable_metadata_and_freshness(self):
        self.provider()
        with self.store.db(True) as handle:
            handle.execute("UPDATE models SET updated=0 WHERE id='test/free:free'")
        with self.assertRaisesRegex(Problem, "custo zero"):
            self.infer()
        self.app.gateway.manual("openrouter", "test/manual:free", {"cost": "free"})
        with self.assertRaises(Problem) as denied:
            self.infer(self.route("test/manual:free"))
        self.assertEqual(denied.exception.eligibility, "BLOCKED_UNKNOWN_COST")
        self.assertEqual(normalize_model("openrouter", {"id": "x:free", "pricing": {"prompt":"0","completion":"-1"}})["cost"],"unknown")
        self.assertEqual(normalize_model("ollama", {"name": "x:latest", "remote_host": "opaque"})["cost"], "variable")

    def test_catalog_preserves_routes_after_failure_and_credential_change(self):
        self.provider()
        self.transport.metadata["openrouter"] = {"data": []}
        self.assertEqual(self.app.gateway.refresh("openrouter").result(3)["status"], "empty_catalog")
        self.assertTrue(self.app.gateway.model_list()[0]["available"])
        self.app.gateway.put("openrouter", {"secret": "rotated-test-key"})
        self.app.gateway.refresh("openrouter").result(3)
        self.assertFalse(self.app.gateway.model_list()[0]["available"])

    def test_stale_catalog_refresh_cannot_override_new_credentials(self):
        began, release = threading.Event(), threading.Event()

        def blocked(_):
            began.set()
            release.wait(3)
            return {"data": [{"id":"stale-model"}]}

        self.transport.metadata["groq"] = blocked
        self.app.gateway.put("groq", {"secret":KEY, "blocked":False})
        old = self.app.gateway.refresh("groq")
        self.assertTrue(began.wait(1))
        self.transport.metadata["groq"] = {"data":[{"id":"current-model"}]}
        try:
            self.app.gateway.put("groq", {"secret":"another-fixture-secret"})
            current = self.app.gateway.refresh("groq")
            self.assertIsNot(current, old)
            self.assertEqual(current.result(2)["status"], "catalog_ok")
        finally:
            release.set()
        self.assertEqual(old.result(2)["status"], "superseded")
        self.assertEqual([model["id"] for model in self.app.gateway.model_list()], ["current-model"])

    def test_latest_api_catalog_never_overwrites_manual_metadata(self):
        self.provider()
        self.app.gateway.manual("openrouter", "test/paid", {"caps":["chat","tools"],"label":"Manual"})
        self.app.gateway.refresh("openrouter").result(3)
        rows = {m["id"]:m for m in self.app.gateway.model_list()}
        self.assertEqual(rows["test/paid"]["label"], "Manual")
        self.assertFalse(rows["test/paid"]["allowed"])

    def test_authentication_and_network_failures_are_distinct(self):
        cases = {401:"authentication", 402:"payment", 403:"forbidden", 404:"not_found", 429:"rate_limit", 503:"upstream_server"}
        for status, code in cases.items():
            self.assertEqual(upstream(status).code, code)
        self.transport.metadata["groq"] = lambda _: (_ for _ in ()).throw(upstream(403))
        self.provider("groq")
        doc = self.call("GET","/api/providers")[1]["providers"][0]["status"]
        self.assertEqual(doc["code"],"forbidden")
        self.assertNotIn(KEY, str(doc))
        for trigger,code in ((socket.gaierror(),"dns"),(TimeoutError(),"timeout"),(OSError(),"connection")):
            class Failing(Transport):
                def connection(self, base):
                    raise trigger
            with self.assertRaises(Problem) as error:
                with Failing().open({"base":"http://127.0.0.1:1234","kind":"lmstudio"}, "", "/v1/models", None, Cancel()):
                    pass
            self.assertEqual(error.exception.code,code)

    def test_retry_after_and_exact_manual_versus_automatic_fallback(self):
        self.provider()
        self.provider("groq", blocked=False)
        self.transport.metadata["groq"] = {"data": [{"id": "compatible"}]}
        self.app.gateway.refresh("groq").result(3)
        grant_free_quota(self.store, "groq", ["compatible"])

        def reply(provider, payload, cancel):
            if provider["id"] == "openrouter":
                raise upstream(429, retry=22)
            return complete("Alternativa")
        self.transport.reply = reply
        with self.assertRaises(Problem) as error:
            self.infer()
        self.assertEqual(error.exception.code,"rate_limit")
        posts = [call[0] for call in self.transport.calls if call[2] is not None]
        self.assertEqual(posts,["openrouter"])
        self.assertEqual(self.infer(Route())["provider"], "groq")
        self.assertEqual(retry_after("15"), 15)

    def test_billable_timeout_does_not_replay_or_fallback(self):
        self.store.settings({"strict_free": False})
        self.provider("groq", blocked=False)
        self.provider("openai", blocked=False)

        def reply(*_):
            raise Problem(504, "timeout", "Timeout")
        self.transport.reply = reply
        with self.assertRaisesRegex(Problem,"Timeout"):
            self.infer(Route())
        self.assertEqual(sum(call[2] is not None for call in self.transport.calls),1)

    def test_reasoning_only_empty_interruption_and_secret_split(self):
        self.provider()
        self.transport.reply = lambda *_: sse(chunk(None,reasoning_content="Não mostrar"),"[DONE]")
        with self.assertRaises(Problem) as error:
            self.infer()
        self.assertEqual(error.exception.code,"empty")
        seen = []
        self.transport.reply = lambda *_: sse(chunk("Começo ",reasoning_content="Não mostrar"),chunk("interrompido"))
        with self.assertRaises(Problem) as error:
            self.infer(on_text=seen.append)
        self.assertEqual(error.exception.code,"interrupted")
        self.assertEqual("".join(seen),"Começo interrompido")
        output = []
        stream = StreamRedactor([KEY],output.append)
        stream.send("O segredo " + KEY[:6])
        stream.send(KEY[6:] + " foi ocultado")
        stream.flush()
        self.assertEqual("".join(output),"O segredo [credencial removida] foi ocultado")

    def test_anthropic_native_models_messages_tools_and_usage(self):
        self.store.settings({"strict_free": False})
        self.transport.metadata["anthropic"] = {"data":[{"id":"claude-test","display_name":"Claude"}]}
        self.provider("anthropic",blocked=False)
        self.transport.reply = lambda *_: sse(
            {"type":"message_start","message":{"model":"claude-test","usage":{"input_tokens":9}}},
            {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"toolu_1","name":"list_files","input":{}}},
            {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{}"}},
            {"type":"message_delta","usage":{"output_tokens":4}},{"type":"message_stop"})
        tools = self.app.workspace.schemas("personal",["list_files"])
        result = self.infer(self.route("claude-test","anthropic"),tools=tools)
        self.assertEqual(result["calls"][0],{"id":"toolu_1","name":"list_files","args":"{}"})
        self.assertEqual(result["usage"],{"input_tokens":9,"output_tokens":4})
        self.assertEqual(self.transport.calls[-1][1],"/v1/messages")
        self.assertIn("input_schema",self.transport.calls[-1][2]["tools"][0])

    def test_metadata_official_fallback_and_chat_capability(self):
        self.transport.metadata["minimax"] = lambda _: (_ for _ in ()).throw(upstream(404))
        self.provider("minimax", blocked=False)
        models = self.app.gateway.model_list("minimax")
        self.assertEqual({row["source"] for row in models}, {"official"})
        self.assertIn("MiniMax-M4", {row["id"] for row in models})
        self.assertFalse(self.app.gateway.providers()[0]["verified"])
        row = {"id":"test/batch", "endpoints":["/api/v1/batches"],
               "pricing":{"prompt":"0.01", "completion":"0.01", "overrides":[{"prompt":"0.02"}]}}
        model = normalize_model("openrouter", row)
        self.assertNotIn("chat", model["caps"])
        self.assertEqual(model["cost"], "variable")

    def test_transport_serialization_over_in_memory_http(self):
        body = b'{"data":[]}'
        wire = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: " +
                str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
        memory = MemoryConnection(wire)

        class TransportFixture(Transport):
            def connection(self, base):
                connection = http.client.HTTPConnection("example.test")
                connection.sock = memory
                return connection

        provider = {"kind": "gemini", "base": "https://example.test/v1beta/openai"}
        with TransportFixture().open(provider, KEY, "/v1beta/models", None, Cancel()) as response:
            self.assertEqual(response.read(), body)
        sent = memory.sent.getvalue()
        self.assertIn(b"GET /v1beta/models HTTP/1.1", sent)
        self.assertIn(b"x-goog-api-key: " + KEY.encode(), sent)
        self.assertNotIn(b"Authorization:", sent)
        self.assertNotIn(KEY.encode(), sent.split(b"\r\n", 1)[0])

    def test_gemini_paginated_discovery_and_structured_response(self):
        self.store.settings({"strict_free": False})
        paths = []
        def metadata(target):
            paths.append(target)
            if "pageToken" not in target:
                return {"models":[{"name":"models/embedding-one","supportedGenerationMethods":["embedContent"]}],
                        "nextPageToken":"+second=="}
            return {"models":[{"name":"models/gen-one","inputTokenLimit":20480,"supportedGenerationMethods":["generateContent"]}]}
        self.transport.metadata["gemini"] = metadata
        self.provider("gemini",blocked=False)
        self.transport.reply = lambda *_: complete('{"teste":true}')
        result = self.infer(self.route("gen-one","gemini"),structured=True)
        self.assertEqual(result["json"],{"teste":True})
        self.assertTrue(any("pageToken=%2Bsecond%3D%3D" in item for item in paths))
        self.assertEqual(self.transport.calls[-1][1],"/v1beta/openai/chat/completions")
        self.assertEqual(self.transport.calls[-1][2]["response_format"],{"type":"json_object"})

    def test_chat_cancellation_from_second_request(self):
        self.provider()
        entered = threading.Event()
        _, chat = self.call("POST",BASE + "/chats",{})
        endpoint = BASE + "/chats/" + chat["id"]

        def long(provider,payload,cancel):
            entered.set()
            cancel.event.wait(2)
            cancel.check()
            return complete("não deveria aparecer")
        self.transport.reply = long
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.http.request,"POST",endpoint + "/generate",{"text":"longo","route":ROUTE})
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.call("POST",endpoint + "/cancel",{})[1]["cancelled"])
            body = pending.result(3)[2]
        self.assertIn(b'"status":"cancelled"',body)
        self.assertNotIn(b"deveria aparecer",body)

    def test_workspace_permissions_conflicts_export_and_backup(self):
        ws = self.app.workspace
        self.provider()
        self.store.settings({"theme":"light","parallel":5})
        result = ws.write("personal","src/example.py","def add(a,b):\n    return a+b\n")
        with self.assertRaises(Problem):
            ws.write("personal","src/example.py","pass")
        ws.write("personal","src/example.py","def add(a,b):\n    return a+b\n",result["updated"])
        other = ws.add_project({"label":"Outra área"})["id"]
        with self.assertRaises(Problem):
            ws.read(other,"src/example.py")
        with self.assertRaises(Problem):
            ws.invoke("personal","update_file",{},["update_file"],Cancel())
        self.assertEqual(ws.invoke("personal","test_project",{},["test_project"],Cancel())["checked"],1)
        with zipfile.ZipFile(io.BytesIO(ws.export("personal"))) as archive:
            self.assertEqual(archive.namelist(),["src/example.py"])
        with self.store.db() as handle:
            ciphertext = handle.execute("SELECT secret FROM providers").fetchone()[0]
        self.assertNotIn(KEY.encode(),ciphertext)
        target = self.root / "backup.nxb"
        backup(self.store.root,target,"fixture passphrase")
        self.assertNotIn(KEY.encode(),target.read_bytes())
        with self.assertRaises(Problem):
            restore(target,self.root / "wrong","incorrect password")
        restored = self.root / "restored"
        restore(target,restored,"fixture passphrase")
        test = Store(restored)
        self.assertEqual(test.settings()["parallel"],5)
        self.assertEqual(test.reveal(test.rows("SELECT secret FROM providers")[0]["secret"]),KEY)
        self.assertEqual(test.rows("SELECT path FROM files")[0]["path"],"src/example.py")

    def test_access_and_path_validation(self):
        for forbidden in ("../x","a/../x","/tmp/test","a\\b","C:/x","file//x",".env.local","keys/vault.key","NUL.md"):
            with self.subTest(forbidden=forbidden), self.assertRaises(Problem):
                file_path(forbidden)
        self.assertEqual(address("https://api.example.com/v1/v1/","compatible"),"https://api.example.com/v1")
        for invalid in ("https://name:secret@example.com","http://example.com","https://example.com/s#part"):
            with self.assertRaises(Problem):
                address(invalid,"compatible")
        with self.assertRaises(Problem):
            address("http://192.168.1.1:1234","local")
        self.assertEqual(self.http.request("GET","/api/projects",headers={"Host":"external.invalid"})[0],403)
        self.assertEqual(self.http.request("GET","/api/session",headers={"Origin":"https://external.invalid"})[0],403)
        self.assertEqual(self.http.request("GET","/api/projects",headers={"X-Nexus-Session":"bad"})[0],403)

    def test_privacy_blocks_cloud_ollama_and_generic_loopback(self):
        self.transport.metadata["ollama"] = {"models": [
            {"name":"ours:latest","capabilities":["completion","tools"]},
            {"name":"opaque:latest","remote_host":"https://example.invalid"}]}
        self.app.gateway.put("ollama",{"blocked":False})
        self.app.gateway.refresh("ollama").result(3)
        self.app.workspace.configure("personal",{"remote":False})
        self.assertEqual(self.infer(self.route("ours:latest","ollama"))["provider"],"ollama")
        with self.assertRaises(Problem) as denied:
            self.infer(self.route("opaque:latest","ollama"))
        self.assertEqual(denied.exception.code,"privacy")
        self.assertEqual(sum(call[2] is not None for call in self.transport.calls),1)

    def test_parallel_agents_checkpoint_artifacts_and_tool_calls(self):
        self.provider()
        parallel = threading.Barrier(2)
        initial = {"api":"server.py","web":"index.html"}
        wrote = set()

        def reply(provider,payload,cancel):
            text = payload["messages"][1]["content"]
            tool_message = next((m for m in payload["messages"] if m["role"] == "tool"),None)
            if tool_message:
                self.assertNotIn('"erro"', tool_message["content"])
                return complete("Arquivo criado e verificado.")
            for marker,file in initial.items():
                if f"Tarefa atual:\nMonte {marker}" in text:
                    parallel.wait(timeout=2)
                    body = (
                        "from pathlib import Path\n"
                        "def app(environ, start_response):\n"
                        "    page = Path(__file__).with_name('index.html').read_text(encoding='utf-8')\n"
                        "    start_response('200 OK', [('Content-Type', 'text/html; charset=utf-8')])\n"
                        "    return [page.replace('{{title}}', 'Nexus').encode('utf-8')]\n"
                    ) if marker == "api" else "<h1>{{title}}</h1>"
                    wrote.add(file)
                    return sse(chunk(None,tool_calls=[{"index":0,"id":"tool_"+marker,"function":{
                        "name":"create_file","arguments":json.dumps({"path":file,"content":body})}}]),
                        {"choices":[{"delta":{},"finish_reason":"tool_calls"}]},"[DONE]")
            if "Tarefa atual:\nValidar arquivos" in text:
                self.assertIn('"api":"Arquivo criado e verificado."',text)
                self.assertIn('"web":"Arquivo criado e verificado."',text)
                return complete("Revisão concluída.")
            self.assertIn('"validar":"Revisão concluída."',text)
            return complete("Projeto consolidado.")
        self.transport.reply = reply
        jobs = [{"id":"api","agent":"backend","prompt":"Monte api"},{"id":"web","agent":"frontend","prompt":"Monte web"},
                {"id":"validar","agent":"tester","prompt":"Validar arquivos","depends":["api","web"]}]
        _, run = self.call("POST",BASE + "/runs",{"prompt":"Crie uma aplicação","tasks":jobs})
        final = self.queued(run["id"],{"done","failed"})
        self.assertEqual(final["state"],"done",final)
        self.assertEqual(final["result"],"Projeto consolidado.")
        self.assertEqual(wrote,{"server.py","index.html"})
        self.assertEqual({item["detail"]["path"] for item in final["events"]},wrote)
        self.assertEqual({t["attempts"] for t in final["tasks"]},{1})
        data = self.http.request("GET",BASE + "/export")[2]
        exported = self.root / "export"
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(set(archive.namelist()), {"server.py","index.html"})
            archive.extractall(exported)
        smoke = (
            "from runpy import run_path\n"
            "from wsgiref.util import setup_testing_defaults\n"
            "from wsgiref.validate import validator\n"
            "app = validator(run_path('server.py')['app'])\n"
            "env, statuses = {}, []\n"
            "setup_testing_defaults(env)\n"
            "env['QUERY_STRING'] = ''\n"
            "reply = app(env, lambda status, headers: statuses.append(status))\n"
            "with __import__('contextlib').closing(reply):\n"
            "    assert b''.join(reply) == b'<h1>Nexus</h1>'\n"
            "assert statuses == ['200 OK']\n"
        )
        result = subprocess.run([sys.executable,"-I","-c",smoke],cwd=exported,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_agents_recover_without_repeating_checkpoint(self):
        self.provider()
        hits = {}

        def reply(provider,payload,cancel):
            description = payload["messages"][1]["content"]
            name = description.split("Tarefa atual:\n",1)[1].splitlines()[0]
            hits[name] = hits.get(name,0) + 1
            if name == "segunda" and hits[name] < 3:
                raise upstream(503)
            return complete("Resultado")
        self.transport.reply = reply
        jobs = [{"id":"a","agent":"analyst","prompt":"primeira"},
                {"id":"b","agent":"reviewer","prompt":"segunda","depends":["a"]}]
        run = self.app.agents.create("personal",{"prompt":"Recuperação","tasks":jobs,"route":ROUTE})
        self.assertEqual(self.queued(run["id"],{"failed"})["state"],"failed")
        hits["segunda"] = 2  # The fixture represents a provider that recovered while paused.
        self.app.agents.control("personal",run["id"],"resume")
        data = self.queued(run["id"],{"done","failed"})
        self.assertEqual(data["state"],"done",data)
        self.assertEqual(hits["primeira"],1)
        self.assertEqual([t["attempts"] for t in data["tasks"]],[1,2,1])

    def test_parallel_agents_own_policy_and_cancel(self):
        self.store.settings({"strict_free": False})
        self.provider()
        self.provider("groq",blocked=False)
        started = threading.Event()
        manual = {"mode":"manual","provider":"groq","model":"test/paid"}
        self.app.agents.save("allowed",{"label":"Permitido","instructions":"A","route":manual})
        self.app.agents.save("denied",{"label":"Bloqueado","instructions":"B",
                                      "route":manual | {"provider":"openrouter"}})
        def reply(provider,payload,cancel):
            started.set()
            cancel.event.wait(2)
            cancel.check()
            return complete("ok")
        self.transport.reply = reply
        jobs = [{"id":"a","agent":"allowed","prompt":"etapa a"},{"id":"b","agent":"denied","prompt":"etapa b"}]
        run = self.app.agents.create("personal",{"prompt":"Isolamento financeiro","tasks":jobs})
        self.assertTrue(started.wait(2))
        failed = self.queued(run["id"],{"failed"})
        self.assertEqual(failed["error"]["code"],"billing_policy")
        posts = [call for call in self.transport.calls if call[2] is not None]
        self.assertEqual([call[0] for call in posts],["groq"])
        self.app.agents.close()

    def test_project_team_and_dynamic_delegation_barrier(self):
        self.provider()
        self.app.agents.save("specialist", {"label":"Especialista", "instructions":"Delegue a revisão.",
                                            "tools":["delegate_task"]})
        status, settings = self.call("POST", BASE, {"team":["specialist","reviewer"], "tools":["delegate_task"]})
        self.assertEqual(status, 200)
        self.assertEqual(settings["team"], ["reviewer","specialist"])

        def reply(provider, payload, cancel):
            task = payload["messages"][1]["content"]
            if "Tarefa atual:\nParte principal" in task:
                if not any(message["role"] == "tool" for message in payload["messages"]):
                    fn = {"name":"delegate_task", "arguments":json.dumps({"agent":"reviewer","prompt":"Revisão delegada"})}
                    return sse(chunk(None,tool_calls=[{"index":0,"id":"delegar","function":fn}]),
                               {"choices":[{"delta":{},"finish_reason":"tool_calls"}]},"[DONE]")
                return complete("Checkpoint do especialista")
            if "Tarefa atual:\nRevisão delegada" in task:
                self.assertIn("Checkpoint do especialista",task)
                return complete("Checkpoint da subtarefa")
            self.assertIn("Checkpoint da subtarefa",task)
            return complete("Consolidei os dois resultados")
        self.transport.reply = reply
        _, run = self.call("POST", BASE + "/runs", {"prompt":"Delegação","tasks":[
            {"id":"root","agent":"specialist","prompt":"Parte principal"}]})
        result = self.queued(run["id"], {"done","failed"})
        self.assertEqual(result["state"], "done", result)
        complete_task = next(task for task in result["tasks"] if task["id"] == "final")
        new_task = next(task for task in result["tasks"] if task["spec"]["agent"] == "reviewer")
        self.assertIn(new_task["id"], complete_task["spec"]["depends"])
        self.assertTrue(any(event["detail"].get("task") == new_task["id"] for event in result["events"]))

    def test_agents_coordinator_plan_and_explicit_cancel(self):
        self.provider()
        locked = threading.Event()
        def reply(provider,payload,cancel):
            text = payload["messages"][1]["content"]
            if "Planejar a execução" in text:
                return complete('{"tasks":[{"id":"inspect","agent":"analyst","prompt":"Inspecione"}]}')
            locked.set()
            cancel.event.wait(2)
            cancel.check()
            return complete("ok")
        self.transport.reply = reply
        run = self.app.agents.create("personal",{"prompt":"Analise","team":["analyst"]})
        self.assertTrue(locked.wait(2))
        cancelled = self.app.agents.control("personal",run["id"],"cancel")
        self.assertEqual(cancelled["state"],"cancelled")
        self.assertEqual(cancelled["tasks"][0]["state"],"done")
        self.assertTrue(all(t["state"] == "cancelled" for t in cancelled["tasks"][1:]))
        with self.assertRaises(Problem):
            graph([{"id":"a","agent":"analyst","prompt":"a","depends":["b"]},
                   {"id":"b","agent":"analyst","prompt":"b","depends":["a"]}],{"analyst"})

    def test_reopen_interrupted_run_and_single_instance(self):
        with instance_lock(self.store.root):
            with self.assertRaises(Problem):
                with instance_lock(self.store.root):
                    pass
        self.app.close()
        with self.store.db(True) as db:
            db.execute("INSERT INTO runs(id,project,prompt,state,spec,created,updated) "
                       "VALUES ('stopped','personal','prompt','running','{}',0,0)")
            db.execute("INSERT INTO tasks(run,id,spec,state,updated) VALUES ('stopped','t','{}','running',0)")
        new = App(Store(self.store.root),FixtureTransport())
        self.addCleanup(new.close)
        self.assertEqual(new.agents.get("personal","stopped")["state"],"interrupted")
        self.assertEqual(new.agents.get("personal","stopped")["tasks"][0]["state"],"interrupted")

    def test_migration_from_schema_one_preserves_data(self):
        root = self.root / "legacy"
        root.mkdir()
        key = root / "vault.key"
        key.write_bytes(self.store.vault_key)
        key.chmod(0o600)
        with closing(sqlite3.connect(root / "nexus.sqlite")) as db, db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO settings VALUES ('theme','\"light\"')")
            db.execute("INSERT INTO projects VALUES ('personal','V1','{}',0)")
        migrated = Store(root)
        self.assertEqual(migrated.settings()["theme"], "light")
        self.assertEqual(migrated.rows("PRAGMA user_version")[0]["user_version"], 7)
        self.assertEqual(migrated.settings()["cost_policy"]["mode"], "controlled")
        self.assertFalse(migrated.settings()["strict_free"])
        self.assertTrue((root / "migration_backups").is_dir())
        self.assertEqual(migrated.project("personal")["label"], "V1")
        self.assertEqual(migrated.rows("SELECT * FROM task_events"), [])


class InstallerTest(unittest.TestCase):
    def test_install_update_uninstall_in_empty_prefix(self):
        runtime_mode = os.environ.get("NEXUS_INSTALL_TEST_MODE", "--system-packages")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prefix, data = root / "install", root / "data"
            command = [sys.executable,str(ROOT / "install.py")]
            def run(args):
                result = subprocess.run(args,cwd=root,capture_output=True,text=True,timeout=40)
                self.assertEqual(result.returncode,0,result.stdout + result.stderr)
                return result.stdout
            run(command + ["install","--prefix",str(prefix),runtime_mode])
            launch = [sys.executable,str(prefix / "launch.py"),"--data","data","doctor"]
            result = json.loads(run(launch))
            self.assertEqual(result["sqlite_integrity"],"PASS")
            self.assertEqual(result["vault"],"PASS")
            self.assertTrue((data / "vault.key").exists())
            run(command + ["update","--prefix",str(prefix),runtime_mode])
            self.assertEqual(json.loads(run(launch))["version"],"2.3.0")
            run(command + ["uninstall","--prefix",str(prefix),"--yes"])
            self.assertTrue(data.exists())
            self.assertFalse(prefix.exists())


if __name__ == "__main__":
    unittest.main()
