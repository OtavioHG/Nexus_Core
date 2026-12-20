import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from nexus2.app import App
from nexus2.core import SCHEMA, SCHEMA_2, Cancel, Problem, Store, encode
from nexus2.maintenance import backup
from nexus2.router import Route
from tests.fixtures import KEY, MODELS, FakeReply, FixtureTransport, HTTPHarness, complete, grant_free_quota, parse


class ManagementTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = Store(self.root / "nexus")
        self.start()

    def start(self, background=False):
        self.transport = FixtureTransport()
        self.app = App(self.store, self.transport, background=background)
        self.addCleanup(self.app.close)
        self.http = HTTPHarness(self.app)

    def reopen(self):
        self.app.close()
        self.store = Store(self.store.root)
        self.start()

    def api(self, endpoint, data=None, status=200):
        result = parse(self.http.request("GET" if data is None else "POST", "/api" + endpoint, data))
        self.assertEqual(result[0], status, result[1])
        return result[1]

    def provider(self, name, models, **data):
        self.transport.metadata[name] = {"data": models}
        self.app.gateway.put(name, {"secret": KEY, **data})
        self.assertEqual(self.app.gateway.refresh(name).result(3)["status"], "catalog_ok")

    def infer(self, provider="", model=""):
        route = Route("manual", provider, model) if model else Route("auto", provider)
        return self.app.router.complete("personal", route, [{"role": "user", "content": "Olá"}], Cancel())

    def dispatches(self):
        return [(provider, payload["model"]) for provider, _, payload, _ in self.transport.calls if payload]

    def test_cost_matrix_and_usability(self):
        self.store.settings({"strict_free": False})
        self.provider("openrouter", [*MODELS, {"id": "unknown"}, {"id": "variable", "pricing": {"overrides": [{}]}}])
        self.assertFalse(self.app.gateway.providers()[0]["blocked"])
        for model in ("test/free:free", "test/paid", "unknown", "variable"):
            self.assertEqual(self.infer("openrouter", model)["requested"], model)
        self.api("/providers/openrouter", {"blocked": True})
        self.assertEqual(self.infer("openrouter", "test/free:free")["requested"], "test/free:free")
        blocked_free = self.api("/providers/openrouter/models/test%2Ffree%3Afree", {"cost":"paid"})
        self.assertFalse(blocked_free["allowed"])
        self.api("/providers/openrouter/models/test%2Ffree%3Afree", {"cost":"automatic"})
        for model in ("test/paid", "unknown", "variable"):
            with self.assertRaises(Problem) as blocked:
                self.infer("openrouter", model)
            self.assertEqual(blocked.exception.code, "billing_policy")
        with self.assertRaises(Problem) as blocked:
            self.infer("openrouter", "unknown")
        self.assertEqual(blocked.exception.public()["eligibility"], "BLOCKED_UNKNOWN_COST")
        row = self.api("/providers/openrouter/models/unknown", {"cost": "free"})
        self.assertEqual((row["automatic_cost"], row["manual_cost"], row["effective_cost"]), ("unknown", "free", "free"))
        with self.assertRaises(Problem):
            self.infer("openrouter", "unknown")
        row = self.api("/providers/openrouter/models/unknown", {"cost": "paid"})
        self.assertFalse(row["allowed"])
        self.api("/providers/openrouter", {"blocked": False})
        self.assertEqual(self.infer("openrouter", "unknown")["requested"], "unknown")
        row = self.api("/providers/openrouter/models/unknown", {"cost": "automatic"})
        self.assertIsNone(row["manual_cost"])
        self.assertEqual(row["effective_cost"], "unknown")
        self.transport.metadata["lmstudio"] = {"data": [{"id": "local"}]}
        self.app.gateway.put("lmstudio", {"blocked": True})
        self.app.gateway.refresh("lmstudio").result(3)
        self.assertEqual(self.infer("lmstudio", "local")["provider"], "lmstudio")

    def test_sources_price_changes_and_no_financial_calls_on_inference(self):
        table = ("| MODEL ID | SPEED | PRICE PER 1M TOKENS | RATE LIMITS (DEVELOPER PLAN) |\n"
                 "| [GPT OSS](/docs/model/openai/gpt-oss-20b)openai/gpt-oss-20b | 1000 | $0.17 input$0.36 output | 250K |")
        self.transport.metadata["groq-pricing"] = table.encode()
        self.provider("groq", [{"id": "openai/gpt-oss-20b"}, {"id": "unknown"}, {"id": "whisper-large-v3"}], blocked=True)
        row = self.api("/providers/groq/models/openai%2Fgpt-oss-20b")
        self.assertEqual(row["automatic_cost"], "variable")
        self.assertEqual(row["cost_details"]["developer_pricing"]["saída / 1M tokens"], "0.36")
        self.assertEqual(row["cost_source"], "https://console.groq.com/docs/models.md")
        self.assertEqual(self.api("/providers/groq/models/whisper-large-v3")["reason_code"], "capability")
        self.assertEqual(self.api("/providers/groq/models/unknown")["reason_code"], "billing_policy")
        self.api("/providers/groq/models/unknown", {"cost": "free"})
        self.app.gateway.refresh("groq").result(3)
        self.assertEqual(sum(call[0] == "groq-pricing" for call in self.transport.calls), 1)
        before = sum(not call[2] for call in self.transport.calls)
        original = FakeReply.getheader
        with patch.object(FakeReply, "getheader", lambda response, name, default=None:
                          "99" if name == "x-ratelimit-remaining-requests" else original(response, name, default)):
            grant_free_quota(self.store, "groq", ["unknown"])
            for _ in range(3):
                self.assertEqual(self.infer()["requested"], "unknown")
        self.assertEqual(self.api("/providers")["providers"][0]["rate_limits"]["requests"], 99)
        self.assertEqual(self.api("/providers/groq/models/unknown")["automatic_cost"], "free_tier")
        self.assertEqual(sum(not call[2] for call in self.transport.calls), before)
        self.transport.metadata["groq"] = {"data": [{"id": "unknown", "pricing": {"prompt": ".1", "completion": ".2"}}]}
        self.app.gateway.refresh("groq").result(3)
        saved = self.api("/providers/groq/models/unknown")
        self.assertEqual((saved["automatic_cost"], saved["effective_cost"]), ("variable", "free"))
        self.assertTrue(saved["cost_conflict"])
        self.reopen()
        saved = self.api("/providers/groq/models/unknown")
        self.assertEqual((saved["automatic_cost"], saved["manual_cost"]), ("variable", "free"))
        with self.assertRaises(Problem) as denied:
            self.infer("groq", "unknown")
        self.assertEqual(denied.exception.eligibility, "BLOCKED_UNKNOWN_COST")

    def test_provider_credential_and_model_lifecycle(self):
        for name in ("groq", "nvidia"):
            self.provider(name, [{"id": "shared"}], blocked=True)
        self.api("/providers/groq/models/shared", {"cost": "free"})
        self.assertFalse(self.api("/providers/nvidia/models/shared")["allowed"])
        previous = self.api("/providers/groq/models/shared")
        self.api("/providers/groq", {"blocked": False, "secret": "other-account-token"})
        self.app.gateway.refresh("groq").result(3)
        self.api("/providers/groq/models/shared", {"cost":"free","revision":previous["cost_revision"]}, status=409)
        new = self.api("/providers/groq/models/shared")
        self.assertIsNone(new["manual_cost"])
        self.assertFalse(new["allowed"])
        self.api("/providers/groq", {"blocked": True, "secret": KEY})
        self.app.gateway.refresh("groq").result(3)
        self.assertEqual(self.api("/providers/groq/models/shared")["manual_cost"], "free")
        self.api("/providers/groq/models/shared", {"action": "hide"})
        self.app.gateway.refresh("groq").result(3)
        self.assertEqual(self.api("/models?provider=groq&visibility=visible")["total"], 0)
        self.assertEqual(self.api("/models?provider=groq&visibility=hidden")["total"], 1)
        self.assertFalse(self.api("/providers/groq/models/shared")["allowed"])
        self.api("/providers/groq/models/shared", {"action": "restore"})
        self.api("/providers/groq/models", {"id": "manual", "cost": "free"})
        self.api("/providers/groq/models/manual", {"action": "delete"})
        self.api("/providers/groq/models/manual", status=404)
        self.api("/providers/groq/models", {"id": "shared", "label": "Personalizado"})
        self.api("/providers/groq/models/shared", {"action": "delete"})
        self.assertEqual(self.api("/providers/groq/models/shared")["source"], "api")
        self.api("/providers/groq", {"secret": ""})
        self.assertFalse(self.api("/providers")["providers"][0]["has_key"])
        self.api("/providers/groq", {"action": "delete"})
        self.assertEqual(self.api("/models?provider=groq")["total"], 0)
        self.assertEqual(self.store.rows("SELECT * FROM cost_overrides WHERE provider='groq'"), [])
        self.assertEqual(self.api("/models?provider=nvidia")["total"], 1)

    def test_quota_exhaustion_in_parallel(self):
        self.provider("nvidia", [{"id": "metered"}], blocked=True)
        # Normalized evidence fixture for a provider that caps free requests at the source.
        with self.store.db(True) as db:
            details = {"request_quota": {"no_overage": True, "remaining": 2, "expires": time.time() + 60}}
            db.execute("UPDATE cost_evidence SET cost='free_tier',details=?", (encode(details),))
        barrier = threading.Barrier(4)

        def try_route():
            barrier.wait(3)
            try:
                return self.infer("nvidia", "metered")["requested"]
            except Problem as error:
                return error.code

        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda _: try_route(), range(4)))
        self.assertCountEqual(results, ["metered","metered","billing_policy","billing_policy"])
        self.assertEqual(len(self.dispatches()), 2)
        self.app.gateway.put("nvidia", {"blocked": False})
        with self.assertRaises(Problem) as denied:
            self.infer("nvidia", "metered")
        self.assertEqual(denied.exception.eligibility, "BLOCKED_RATE_LIMIT")

    def test_parallel_agents_share_manual_classification(self):
        self.provider("nvidia", [{"id": "alpha"}, {"id": "beta"}], blocked=True)
        grant_free_quota(self.store, "nvidia", ["alpha", "beta"])
        self.api("/providers/nvidia/models/alpha", {"cost": "free"})
        self.api("/providers/nvidia/models/beta", {"cost": "free"})
        for key in ("alpha", "beta"):
            self.api("/agents/" + key, {"label": key, "instructions": key,
                                        "route": {"mode": "manual", "provider": "nvidia", "model": key}})
        barrier = threading.Barrier(2)

        def reply(_, payload, __):
            if "Consolide" not in payload["messages"][1]["content"]:
                barrier.wait(3)
            return complete(payload["model"])

        self.transport.reply = reply
        tasks = [{"id": key, "agent": key, "prompt": "Teste"} for key in ("alpha", "beta")]
        run = self.api("/projects/personal/runs", {"prompt": "Equipe", "tasks": tasks})
        self.app.agents.dispatch()
        self.wait_tasks(run["id"], {"alpha", "beta"})
        self.api("/providers/nvidia/models/beta", {"cost": "paid"})
        self.app.agents.dispatch()
        self.assertEqual(self.wait_tasks(run["id"], {"final"})["state"], "done")
        self.assertEqual(self.dispatches()[-1], ("nvidia", "alpha"))
        self.api("/projects/personal/runs/" + run["id"], {"action":"delete_result"})
        self.assertIsNone(self.api("/projects/personal/runs/" + run["id"])["result"])
        blocked = self.api("/projects/personal/runs", {"prompt": "Equipe", "tasks": [tasks[1]]})
        self.app.agents.dispatch()
        self.assertEqual(self.wait_tasks(blocked["id"], {"beta"})["error"]["code"], "billing_policy")

    def wait_tasks(self, run, keys):
        for _ in range(100):
            row = self.api("/projects/personal/runs/" + run)
            if keys <= {task["id"] for task in row["tasks"] if task["state"] in {"done", "failed"}}:
                return row
            time.sleep(.02)
        self.fail("Tarefas não concluídas.")

    def test_safe_v2_migration_and_backup(self):
        root = self.root / "legacy"
        root.mkdir()
        key = root / "vault.key"
        key.write_bytes(self.store.vault_key)
        key.chmod(0o600)
        with closing(sqlite3.connect(root / "nexus.sqlite")) as db, db:
            db.executescript(SCHEMA + SCHEMA_2)
            db.execute("INSERT INTO projects VALUES ('personal','V2','{}',0)")
            db.execute("INSERT INTO providers(id,kind,label,base,secret,blocked,enabled,revision) VALUES (?,?,?,?,?,1,1,'v2')",
                       ("groq","groq","Groq", "https://api.groq.com/openai/v1", self.store.protect(KEY)))
            db.execute("INSERT INTO models VALUES ('groq','known','Rota','[\"chat\"]',NULL,'free','manual',0,1)")
            db.execute("INSERT INTO chats VALUES ('chat','personal','Histórico',0)")
            db.execute("INSERT INTO messages VALUES (1,'chat','user','Antes da migração','{}')")
        backup(root,self.root/"legacy.nxb","fixture passphrase")
        with closing(sqlite3.connect(root / "nexus.sqlite")) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        migrated = Store(root)
        app = App(migrated,FixtureTransport(),background=False)
        self.addCleanup(app.close)
        self.assertEqual(app.chat_info("personal","chat")["messages"][0]["content"], "Antes da migração")
        model = app.gateway.model_list("groq")[0]
        self.assertEqual((model["automatic_cost"], model["manual_cost"], model["allowed"]), ("unknown","free",False))
        self.assertTrue(app.gateway.providers()[0]["blocked"])
        self.assertEqual(migrated.rows("PRAGMA foreign_key_check"), [])

    def test_conversations_and_trash_persist(self):
        self.provider("nvidia", [{"id": "fixture"}])
        grant_free_quota(self.store, "nvidia", ["fixture"])
        chat = self.api("/projects/personal/chats", {})["id"]
        base = "/projects/personal/chats/" + chat
        stream = self.http.request("POST", "/api" + base + "/generate", {"text": "Antes"})
        self.assertEqual(stream[0], 200)
        user, assistant = self.api(base)["messages"]
        self.api(base, {"title": "Título escolhido"})
        self.api(base + "/messages/" + str(user["id"]), {"content": "Editado"})
        self.api(base + "/messages/" + str(assistant["id"]), {"action":"delete"})
        self.api(base, {"action": "archive"})
        self.assertEqual(self.api("/projects/personal/chats"), [])
        self.assertEqual(self.api("/projects/personal/chats?archived=1")[0]["title"], "Título escolhido")
        self.assertEqual(self.http.request("POST", "/api" + base + "/generate", {"text": "Arquivo"})[0], 409)
        empty_chat = self.api("/projects/personal/chats", {})["id"]
        self.api("/projects/personal/chats", {"action":"delete","ids":[chat,empty_chat]})
        self.reopen()
        self.api(base,status=404)
        self.assertEqual(len(self.api("/trash")), 2)
        self.api("/trash", {"action":"restore","kind":"chat","id":chat})
        saved = self.api(base)
        self.assertTrue(saved["archived"])
        self.assertEqual([message["content"] for message in saved["messages"]], ["Editado"])
        self.api(base, {"action":"restore"})
        self.api("/projects/personal/chats", {"action":"clear"})
        self.api("/trash", {"action":"empty"})
        self.assertEqual(self.api("/trash"), [])
        self.assertEqual(self.store.rows("SELECT * FROM messages"), [])
        self.assertEqual(self.store.rows("SELECT * FROM requests"), [])
        self.assertEqual(self.store.rows("PRAGMA foreign_key_check"), [])

    def test_projects_files_agents_run_tasks_and_recovery(self):
        self.api("/projects", {"id":"case","label":"Original"})
        base = "/projects/case"
        created = self.api(base + "/files", {"path":"same.txt","content":"workspace"})
        self.api("/projects/personal/files", {"path":"same.txt","content":"Outro projeto"})
        self.api(base + "/files", {"action":"rename","path":"same.txt","target":"new.txt","revision":created["updated"]})
        self.api(base + "/files", {"action":"delete","path":"new.txt","revision":created["updated"]}, status=409)
        self.api(base + "/notes", {"body":"Memória"})
        self.api(base, {"label":"Renomeado"})
        self.api("/agents/custom", {"label":"Especialista","instructions":"Perfil"})
        duplicate = self.api("/agents/custom", {"action":"duplicate"})
        self.api(base, {"team":[duplicate["id"]]})
        self.api("/agents/" + duplicate["id"], {"action":"delete"})
        self.api("/trash", {"action":"restore","kind":"agent","id":duplicate["id"]})
        self.assertIn(duplicate["id"], [item["id"] for item in self.api("/agents")["profiles"]])
        run = self.api(base + "/runs", {"prompt":"Tarefas", "tasks":[{"id":"a","agent":duplicate["id"],"prompt":"Etapa"}]})
        endpoint = base + "/runs/" + run["id"]
        self.api(endpoint, {"action":"cancel"})
        self.api(endpoint + "/tasks/a", {"action":"delete"})
        self.assertEqual(self.api(endpoint)["tasks"][0]["spec"]["depends"], [])
        self.api(endpoint, {"action":"resume"}, status=409)
        self.assertEqual(self.api(base + "/runs", {"action":"clear"})["deleted"], 1)
        with zipfile.ZipFile(io.BytesIO(self.http.request("GET", "/api" + base + "/export?full=1")[2])) as archive:
            snapshot = json.loads(archive.read("projeto.json"))
            self.assertEqual(snapshot["project"]["label"], "Renomeado")
            self.assertEqual(snapshot["notes"][0]["body"], "Memória")
            self.assertEqual(archive.read("arquivos/new.txt"), b"workspace")
        self.api(base, {"action":"delete"})
        self.api(base + "/files", status=404)
        self.reopen()
        self.api("/trash", {"action":"restore","kind":"project","id":"case"})
        self.assertEqual(self.api(base + "/notes")[0]["body"], "Memória")
        self.assertEqual(self.api(base + "/files")[0]["path"], "new.txt")
        self.api(base + "/notes", {"action":"clear"})
        self.assertEqual(self.api(base + "/notes"), [])
        self.api(base, {"action":"delete"})
        self.api("/trash", {"action":"purge","kind":"project","id":"case"})
        self.api("/agents/" + duplicate["id"], {"action":"delete"})
        self.api("/trash", {"action":"purge","kind":"agent","id":duplicate["id"]})
        self.assertEqual(self.api("/projects/personal/files")[0]["path"], "same.txt")
        self.assertEqual(self.store.rows("PRAGMA foreign_key_check"), [])

    def test_project_deletion_cancels_only_its_active_runs(self):
        self.provider("nvidia", [{"id": "fixture"}])
        grant_free_quota(self.store, "nvidia", ["fixture"])
        self.api("/projects", {"id":"isolated","label":"Isolado"})
        started, cancelled = threading.Event(), threading.Event()

        def reply(_, payload, cancel):
            if "Interromper" in payload["messages"][1]["content"]:
                started.set()
                if cancel.event.wait(4):
                    cancelled.set()
                cancel.check()
            return complete("Concluído")

        self.transport.reply = reply
        tasks = [{"id":"task","agent":"analyst","prompt":"Executar"}]
        isolated = self.api("/projects/isolated/runs", {"prompt":"Interromper", "tasks":tasks})
        personal = self.api("/projects/personal/runs", {"prompt":"Continuar", "tasks":tasks})
        self.app.agents.dispatch()
        self.assertTrue(started.wait(3))
        self.api("/projects/isolated", {"action":"delete"})
        self.assertTrue(cancelled.wait(3))
        self.api("/trash", {"action":"restore","kind":"project","id":"isolated"})
        self.assertEqual(self.api("/projects/isolated/runs/" + isolated["id"])["state"], "cancelled")
        self.wait_tasks(personal["id"], {"task"})
        self.app.agents.dispatch()
        self.assertEqual(self.wait_tasks(personal["id"], {"final"})["state"], "done")
