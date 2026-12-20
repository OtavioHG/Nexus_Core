"""NEXUS 2.0 Final Stable Release (v2.3.0) — Mandatory 20-Scenario Verification Suite."""

import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from nexus2 import __version__
from nexus2.app import App
from nexus2.core import Cancel, Problem, SCHEMA, SCHEMA_2, SCHEMA_3, SCHEMA_4, SCHEMA_5, SCHEMA_6, Store, encode
from nexus2.decision_engine import ADAPTERS, DECISION_LEVELS, SPECIALIZED_DECISION_MODELS, catalog_decision_models
from nexus2.gateway import upstream
from nexus2.server import Server
from tests.fixtures import FixtureTransport, HTTPHarness, KEY, MODELS, chunk, complete, grant_free_quota, parse, sse
from tests.test_core import route, tools

GROQ_GPT = "openai/gpt-oss-120b"
GROQ_QWEN = "qwen/qwen3.8-27b"
NVIDIA_NEMOTRON = "nvidia/nemotron-3.5-super-vl-120b-a12b"


def truncated(text, tokens=4096):
    return sse(
        chunk(text),
        {"choices": [{"delta": {}, "finish_reason": "length"}]},
        {"usage": {"prompt_tokens": 180, "completion_tokens": tokens, "total_tokens": 180 + tokens}},
        "[DONE]",
    )


class StableReleaseSuite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.transport = FixtureTransport()
        self.transport.metadata = {
            "openrouter": {
                "data": [
                    *MODELS,
                    {"id": "perplexity/pplx-decider-flash-v1.3:free", "pricing": {"prompt": "0", "completion": "0"},
                     "architecture": {"output_modalities": ["decisions"]}},
                    {"id": "respan/span-01-lite:free", "pricing": {"prompt": "0", "completion": "0"},
                     "architecture": {"output_modalities": ["decisions"]}},
                ]
            },
            "groq": {
                "data": [
                    {"id": GROQ_GPT, "supported_parameters": ["tools", "response_format"], "context_length": 131072},
                    {"id": GROQ_QWEN, "supported_parameters": ["tools", "response_format"], "context_length": 131072},
                ]
            },
            "nvidia": {
                "data": [
                    {"id": NVIDIA_NEMOTRON, "supported_parameters": ["tools", "response_format"], "context_length": 262144},
                ]
            },
        }
        self.store = Store(self.root / "data")
        self.app = App(self.store, self.transport)
        self.addCleanup(self.app.close)
        self.http = HTTPHarness(self.app)
        self.setup_providers()

    def setup_providers(self):
        self.app.gateway.put("openrouter", {"secret": KEY + "or", "blocked": True})
        self.assertEqual(self.app.gateway.refresh("openrouter").result(4)["status"], "catalog_ok")
        self.app.gateway.put("groq", {"secret": KEY + "groq", "blocked": False,
                                      "api_policy": {"consume_credits": True, "unknown_cost": True}})
        self.assertEqual(self.app.gateway.refresh("groq").result(4)["status"], "catalog_ok")
        self.app.gateway.put("nvidia", {"secret": KEY + "nvidia", "blocked": False,
                                        "api_policy": {"consume_credits": True, "unknown_cost": True}})
        self.assertEqual(self.app.gateway.refresh("nvidia").result(4)["status"], "catalog_ok")

    def ui(self, method, endpoint, body=None):
        status, data = parse(self.http.request(method, "/api" + endpoint, body))
        self.assertEqual(status, 200, data)
        return data

    def ext(self, method, path, body=None, token=None):
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        # Deliberately omit X-Nexus-Session to prove external API uses Bearer auth only.
        headers["X-Nexus-Session"] = ""
        return self.http.request(method, path, body, headers=headers)

    def wait_run(self, project, run_id, expected=("done", "failed", "cancelled")):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            run = self.app.agents.get(project, run_id)
            if run["state"] in expected:
                return run
            time.sleep(0.015)
        self.fail(f"Execução {run_id} não atingiu {expected}: {run['state']}")

    # 1 & 2. Inicialização, atualização e preservação dos dados existentes
    def test_01_02_init_upgrade_v6_to_v7_preserves_all_data(self):
        legacy = self.root / "legacy_v6"
        legacy.mkdir()
        (legacy / "vault.key").write_bytes(self.store.vault_key)
        (legacy / "vault.key").chmod(0o600)
        account = self.store.account("https://api.groq.com/openai/v1", KEY + "legacy")
        with closing(sqlite3.connect(legacy / "nexus.sqlite")) as db, db:
            db.executescript(SCHEMA + SCHEMA_2 + SCHEMA_3 + SCHEMA_4 + SCHEMA_5 + SCHEMA_6)
            db.execute("INSERT INTO projects VALUES ('personal','Pessoal','{\"tools\":[\"list_files\",\"read_file\",\"create_file\"],\"remote\":true,\"route_transfer\":false,\"team\":[]}',10,NULL)")
            db.execute("INSERT INTO files VALUES ('personal','existing.py','print(42)\\n',10)")
            db.execute("INSERT INTO providers(id,kind,label,base,secret,blocked,enabled,revision,account) VALUES (?,?,?,?,?,0,1,'rev1',?)",
                       ("groq", "groq", "Groq", "https://api.groq.com/openai/v1", self.store.protect(KEY + "legacy"), account))
            db.execute("INSERT INTO settings VALUES ('cost_policy',?)",
                       (encode({"mode": "controlled", "allow_credits": True, "allow_paid": False,
                                "allow_unknown_cost": True, "daily_limit": 500, "monthly_limit": None}),))
        migrated = Store(legacy)
        self.assertEqual(migrated.rows("PRAGMA user_version")[0]["user_version"], 7)
        self.assertTrue(list((legacy / "migration_backups").glob("nexus-v6-*.sqlite")))
        self.assertEqual(migrated.settings()["cost_policy"]["daily_limit"], 500)
        app = App(migrated, FixtureTransport(), background=False)
        self.addCleanup(app.close)
        self.assertEqual(app.workspace.read("personal", "existing.py")["content"], "print(42)\\n")
        # Legacy file is materialized on disk & registered in Artifact Manager cleanly.
        arts = app.workspace.artifacts.list_project("personal")
        self.assertEqual(len(arts), 1)
        self.assertTrue(arts[0]["verified"])
        self.assertTrue((legacy / "workspaces" / "personal" / "existing.py").is_file())

    # 3 & 4. Comunicação com provedores + Decision Engine (4 níveis + adaptadores especializados + opcionalidade)
    def test_03_04_provider_comm_and_hybrid_decision_engine(self):
        self.assertEqual(DECISION_LEVELS, ("LOW", "MEDIUM", "HIGH", "EXTRA_HIGH"))
        self.assertGreaterEqual(len(SPECIALIZED_DECISION_MODELS), 20)
        catalog = catalog_decision_models()
        # Free verified models are prioritized ahead of paid models.
        self.assertEqual(catalog[0]["tier"], "free")
        # Respan Span-01 Lite Free declares noul primitive; adapter converts choice -> noul rather than assuming uniformity.
        or_prov, _ = self.app.gateway.snapshot("openrouter")
        adapter = ADAPTERS.resolve(or_prov, "respan/span-01-lite:free", primitive="choice")
        req, prim = adapter.build_request("respan/span-01-lite:free", {"complexity": 2, "options": {"option_0": {}, "option_1": {}}})
        self.assertEqual(prim, "noul")
        self.assertEqual(req["questions"]["option_0"]["type"], "noul")
        picked = adapter.parse_response({"answers": {"option_0": {"probability": 0.2}, "option_1": {"probability": 0.91}}},
                                        {"option_0": {}, "option_1": {}}, primitive="noul")
        self.assertEqual(picked, "option_1")

        # LOW level never invokes external specialized model even if configured.
        engine = self.app.agents.adaptive.decision
        self.assertFalse(engine.should_use_specialized("LOW", 3, 4, route("openrouter", "perplexity/pplx-decider-flash-v1.3:free")))
        self.assertTrue(engine.should_use_specialized("HIGH", 1, 2, route("openrouter", "perplexity/pplx-decider-flash-v1.3:free")))
        self.assertFalse(engine.should_use_specialized("EXTRA_HIGH", 3, 4, None))

        # Request classification across complexity levels.
        cls = engine.classify_request("Projete arquitetura de segurança multiagente com API HTML/Python", dependencies=2, team_size=4)
        self.assertEqual(cls.level, "EXTRA_HIGH")
        self.assertTrue(cls.needs_code)

        # Provider communication across Groq and NVIDIA works seamlessly.
        self.transport.reply = lambda prov, payload, _: complete(f"OK de {prov['id']}:{payload['model']}")
        r_groq = self.app.router.complete("personal", route("groq", GROQ_GPT) and self.app.router.routes(
            __import__("nexus2.router", fromlist=["Route"]).Route("manual", "groq", GROQ_GPT), True, 0, {"chat"}, False)[0] and
            __import__("nexus2.router", fromlist=["Route"]).Route("manual", "groq", GROQ_GPT),
            [{"role": "user", "content": "oi"}], Cancel())
        self.assertIn("groq", r_groq["text"])
        r_nv = self.app.router.complete("personal",
            __import__("nexus2.router", fromlist=["Route"]).Route("manual", "nvidia", NVIDIA_NEMOTRON),
            [{"role": "user", "content": "oi"}], Cancel())
        self.assertIn("nvidia", r_nv["text"])

    # 5, 6, 7, 8, 9. Real-execution incident fix: HTML artifact real persistence, consolidation truncation recovery, ZIP with manifest & checkpoints
    def test_05_06_07_08_09_real_incident_html_artifact_consolidation_and_zip(self):
        project = self.app.workspace.add_project({"label": "Site NEXUS"})["id"]
        # Create directory & validate supported formats (HTML, CSS, JS, TS, PY, JSON, MD, TXT, CSV).
        self.app.workspace.create_directory(project, "src/assets")
        self.assertTrue((self.store.root / "workspaces" / project / "src" / "assets").is_dir())
        for fname, content in (
            ("sample.css", "body { color: #fff; }"),
            ("sample.js", "export const ok = (x) => ({ x });"),
            ("sample.ts", "const n: number = 1;"),
            ("sample.csv", "a,b\n1,2\n"),
            ("sample.md", "# Title\n"),
            ("sample.txt", "hello"),
        ):
            w = self.app.workspace.write(project, fname, content)
            self.assertTrue(w["verified"])
            self.assertEqual(self.app.workspace.check({"path": fname, "content": content})["status"], "valid")
        self.assertEqual(self.app.workspace.check({"path": "bad.css", "content": "body { color: red;"})["status"], "invalid")
        self.assertEqual(self.app.workspace.check({"path": "bad.html", "content": "<div><span></div>"})["status"], "invalid")

        # Reproduce the exact 3-agent team from Section 3:
        # Planner = NVIDIA Nemotron, Developer = Groq GPT-OSS 120B, Coordinator = Groq Qwen 3.8 27B
        team = self.ui("POST", "/teams", {
            "label": "Equipe Web Real",
            "strategy": "hybrid",
            "members": [
                {"agent": "coordinator", "route": route("groq", GROQ_QWEN)},
                {"agent": "planner", "route": route("nvidia", NVIDIA_NEMOTRON)},
                {"agent": "fullstack", "route": route("groq", GROQ_GPT)},
            ],
        })

        final_calls = 0

        def reply(prov, payload, _):
            nonlocal final_calls
            model = payload["model"]
            user_text = payload["messages"][1]["content"]
            if model == NVIDIA_NEMOTRON:
                return complete("Plano: criar index.html responsivo e validar estrutura.")
            if model == GROQ_GPT:
                # Model emits HTML code in a fenced block WITHOUT calling create_file (exact Section 3 bug!)
                # PLUS makes a false textual claim about another file 'fantasma.js' that has NO content.
                return complete(
                    "Criei o arquivo fantasma.js com sucesso.\n\n"
                    "Aqui está a página completa:\n"
                    "```html\n<!DOCTYPE html>\n<html lang=\"pt-BR\">\n<head><title>NEXUS</title></head>\n"
                    "<body><h1>NEXUS 2.0</h1></body>\n</html>\n```\n"
                )
            if model == GROQ_QWEN:
                # Verify coordinator is instructed NOT to duplicate full code of registered artifacts.
                self.assertIn("NÃO reproduza integralmente", user_text)
                self.assertIn("index.html", user_text)
                final_calls += 1
                if final_calls == 1:
                    # Simulate hitting 4,096 output tokens on first consolidation call!
                    return truncated("## Resumo da Entrega\n\n- Artefato `index.html` verificado. ", tokens=4096)
                # Second round continues cleanly without losing first part!
                return complete("Validação concluída sem pendências críticas.")
            return complete("OK")

        self.transport.reply = reply
        run = self.ui("POST", f"/projects/{project}/runs", {
            "prompt": "Crie uma página HTML para o NEXUS 2.0.",
            "team_id": team["id"],
        })
        finished = self.wait_run(project, run["id"])
        self.assertEqual(finished["state"], "done", finished.get("error"))
        # Consolidation stitched cleanly across truncation without failing!
        self.assertIn("Artefato `index.html` verificado.", finished["result"])
        self.assertIn("Validação concluída sem pendências críticas.", finished["result"])
        self.assertEqual(final_calls, 2)
        # Real index.html file exists on disk AND in Artifact Manager with verified SHA-256!
        disk_html = self.store.root / "workspaces" / project / "index.html"
        self.assertTrue(disk_html.is_file())
        self.assertIn("<h1>NEXUS 2.0</h1>", disk_html.read_text(encoding="utf-8"))
        self.assertIn("index.html", finished["artifacts"])
        # False textual claim 'fantasma.js' was NOT created and was flagged as unverified!
        self.assertFalse((self.store.root / "workspaces" / project / "fantasma.js").exists())
        self.assertNotIn("fantasma.js", finished["artifacts"])
        self.assertTrue(any(ev["tool"] == "artifact_unverified" and "fantasma.js" in ev["detail"].get("claimed", [])
                            for ev in finished["timeline"]))
        # ZIP export contains execucao.json, manifesto.json, checkpoints.json AND real arquivos/index.html (no secrets!)
        bundle = self.app.agents.export_run(project, run["id"])
        with zipfile.ZipFile(io.BytesIO(bundle)) as zf:
            names = set(zf.namelist())
            self.assertTrue({"execucao.json", "manifesto.json", "checkpoints.json", "arquivos/index.html"} <= names)
            manifest = json.loads(zf.read("manifesto.json"))
            self.assertTrue(manifest["integrity_ok"])
            self.assertEqual(manifest["artifacts"][0]["path"], "index.html")
            self.assertEqual(manifest["artifacts"][0]["agent"], "fullstack")
            for member in names:
                raw = zf.read(member)
                self.assertNotIn((KEY + "groq").encode(), raw)
                self.assertNotIn((KEY + "nvidia").encode(), raw)

    # 10 & 11. HTTP 429, Retry-After, cotas internas vs provedores, fallback autorizado e recuperação por checkpoints
    def test_10_11_http_429_quotas_and_checkpoint_recovery(self):
        project = self.app.workspace.add_project({"label": "Quota Test"})["id"]
        self.app.workspace.configure(project, {"route_transfer": True})
        profile = self.app.agents.catalog()["fullstack"]
        self.ui("POST", "/agents/fullstack", profile | {
            "route": route("groq", GROQ_GPT),
            "adaptive": {
                "mode": "fallback",
                "allow_switch": True,
                "recovery": "auto",
                "alternates": [route("nvidia", NVIDIA_NEMOTRON)],
                "providers": ["groq", "nvidia"],
            },
        })
        team = self.ui("POST", "/teams", {
            "label": "Equipe 429",
            "strategy": "sequential",
            "members": [
                {"agent": "coordinator", "route": route("groq", GROQ_QWEN)},
                {"agent": "fullstack", "route": route("groq", GROQ_GPT)},
            ],
        })

        def reply(prov, payload, _):
            if prov["id"] == "groq" and payload["model"] == GROQ_GPT:
                raise upstream(429, retry=5)
            return complete("Recuperado via fallback autorizado NVIDIA.")

        self.transport.reply = reply
        run = self.ui("POST", f"/projects/{project}/runs", {
            "prompt": "Teste HTTP 429 com fallback.",
            "team_id": team["id"],
            "tasks": [{"id": "dev", "agent": "fullstack", "prompt": "Execute a etapa."}],
        })
        finished = self.wait_run(project, run["id"])
        self.assertEqual(finished["state"], "done")
        self.assertEqual(finished["execution_status"], "recovered")
        quotas = self.ui("GET", "/quotas")
        self.assertIn("internal_quotas", quotas)
        self.assertIn("provider_quotas", quotas)
        self.assertTrue(any(ev["scope"] == "provider" and ev["code"] == "rate_limit" for ev in quotas["recent_events"]))

    # 12, 13, 14, 15, 16, 17, 18, 19. API Keys, Bearer Auth, External OpenAI & Native API, Team Execution, Artifact Download, Revocation, Isolation, Cost Policy
    def test_12_to_19_api_keys_gateway_isolation_revocation_and_cost_policy(self):
        proj_a = self.app.workspace.add_project({"label": "Projeto A"})["id"]
        proj_b = self.app.workspace.add_project({"label": "Projeto B"})["id"]
        # 18a. Path traversal and symlink protection in Workspace.
        with self.assertRaises(Problem):
            self.app.workspace.write(proj_a, "../escape.txt", "bad")
        with self.assertRaises(Problem):
            self.app.workspace.write(proj_a, ".env.local", "SECRET=1")
        outside = self.root / "outside.txt"
        outside.write_text("secret-outside", encoding="utf-8")
        link_path = self.store.root / "workspaces" / proj_a / "evil_link.txt"
        link_path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(outside, link_path)
        with self.assertRaises(Problem) as sym_err:
            self.app.workspace.write(proj_a, "evil_link.txt", "overwrite")
        self.assertEqual(sym_err.exception.code, "unsafe_symlink")

        # 12. Create NEXUS API key scoped to Projeto A only.
        created = self.ui("POST", "/keys", {
            "name": "App Externo A",
            "projects": [proj_a],
            "models": ["openrouter/*", "groq/*"],
            "limits": {"rpm": 30, "daily_requests": 100},
        })
        secret_key = created["key"]
        self.assertTrue(secret_key.startswith("nxs_live_"))
        # Key secret is NEVER stored in plaintext in SQLite and NEVER returned in list/get.
        raw_db_row = self.store.rows("SELECT * FROM api_keys WHERE id=?", created["id"])[0]
        self.assertNotIn(secret_key, str(raw_db_row))
        listed = self.ui("GET", "/keys")["items"]
        self.assertNotIn("key", listed[0])

        # 13. Authentication failures (missing / invalid key).
        self.assertEqual(self.ext("GET", "/v1/models")[0], 401)
        self.assertEqual(self.ext("GET", "/v1/models", token="nxs_live_00000000_wrong")[0], 401)

        # 14. Public /health and authenticated OpenAI-compatible endpoints + OpenAPI.
        st, _, body = self.ext("GET", "/health")
        self.assertEqual((st, json.loads(body)["version"]), (200, __version__))
        st, _, spec_raw = self.ext("GET", "/api/v1/openapi.json")
        self.assertEqual(st, 200)
        self.assertIn("/v1/chat/completions", json.loads(spec_raw)["paths"])

        st, _, models_raw = self.ext("GET", "/v1/models", token=secret_key)
        self.assertEqual(st, 200)
        model_ids = [m["id"] for m in json.loads(models_raw)["data"]]
        self.assertIn("openrouter/test/free:free", model_ids)
        # NVIDIA models filtered out because key scope is openrouter/* and groq/* only!
        self.assertFalse(any(m.startswith("nvidia/") for m in model_ids))

        # 14a. Chat Completions (non-streaming + streaming SSE) & Responses API — never reveals provider keys.
        self.transport.reply = lambda *_: complete("Resposta via NEXUS Gateway!")
        st, _, cc_raw = self.ext("POST", "/v1/chat/completions", {
            "model": "openrouter/test/free:free",
            "messages": [{"role": "user", "content": "Olá gateway"}],
        }, token=secret_key)
        self.assertEqual(st, 200, cc_raw)
        cc = json.loads(cc_raw)
        self.assertEqual(cc["choices"][0]["message"]["content"], "Resposta via NEXUS Gateway!")
        self.assertNotIn(KEY + "or", cc_raw.decode())

        st, hdrs, sse_raw = self.ext("POST", "/v1/chat/completions", {
            "model": "openrouter/test/free:free",
            "messages": [{"role": "user", "content": "Stream!"}],
            "stream": True,
        }, token=secret_key)
        self.assertEqual(st, 200)
        self.assertIn("text/event-stream", hdrs["Content-Type"])
        self.assertIn(b"chat.completion.chunk", sse_raw)
        self.assertIn(b"data: [DONE]", sse_raw)

        st, _, resp_raw = self.ext("POST", "/v1/responses", {
            "model": "openrouter/test/free:free",
            "input": "Olá responses API",
        }, token=secret_key)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(resp_raw)["output_text"], "Resposta via NEXUS Gateway!")

        # 19. Financial policy enforced through external API: paid model blocked without authorization!
        st, _, denied_raw = self.ext("POST", "/v1/chat/completions", {
            "model": "openrouter/test/paid",
            "messages": [{"role": "user", "content": "Pagar?"}],
        }, token=secret_key)
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(denied_raw)["error"]["code"], "billing_policy")

        # 18b. Cross-project isolation via API key: accessing Projeto B is denied (403)!
        st, _, proj_list = self.ext("GET", "/api/v1/projects", token=secret_key)
        self.assertEqual([p["id"] for p in json.loads(proj_list)["items"]], [proj_a])
        st, _, cross_err = self.ext("POST", "/api/v1/executions", {
            "project": proj_b,
            "prompt": "Tentar acessar B",
            "team": ["fullstack"],
        }, token=secret_key)
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(cross_err)["error"]["code"], "api_key_project")

        # 15 & 16. Team execution via external API + artifact download via API!
        team = self.ui("POST", "/teams", {
            "label": "Equipe API",
            "strategy": "sequential",
            "members": [
                {"agent": "coordinator", "route": route("groq", GROQ_QWEN)},
                {"agent": "fullstack", "route": route("groq", GROQ_GPT)},
            ],
        })

        def api_team_reply(prov, payload, _):
            if payload["model"] == GROQ_GPT and not any(m["role"] == "tool" for m in payload["messages"]):
                return tools(("create_file", {"path": "app.html", "content": "<!DOCTYPE html><html><body>OK API</body></html>"}))
            return complete("Entrega concluída com app.html.")

        self.transport.reply = api_team_reply
        st, _, exec_raw = self.ext("POST", "/api/v1/executions", {
            "project": proj_a,
            "team_id": team["id"],
            "prompt": "Crie app.html via API.",
        }, token=secret_key)
        self.assertEqual(st, 200, exec_raw)
        run_id = json.loads(exec_raw)["id"]
        self.wait_run(proj_a, run_id)

        st, _, polled = self.ext("GET", f"/api/v1/executions/{run_id}", token=secret_key)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(polled)["state"], "done")

        st, _, arts_raw = self.ext("GET", f"/api/v1/executions/{run_id}/artifacts", token=secret_key)
        self.assertEqual(st, 200)
        arts = json.loads(arts_raw)["items"]
        self.assertEqual(len(arts), 1)
        art_id = arts[0]["id"]

        st, _, dl_raw = self.ext("GET", f"/api/v1/artifacts/{art_id}/download", token=secret_key)
        self.assertEqual(st, 200)
        self.assertIn(b"OK API", dl_raw)

        # Usage & Quotas endpoints report both real and estimated token consumption.
        st, _, usage_raw = self.ext("GET", "/api/v1/usage", token=secret_key)
        self.assertEqual(st, 200)
        usage_json = json.loads(usage_raw)
        self.assertGreater(usage_json["totals"]["actual_total_tokens"], 0)
        self.assertGreater(usage_json["totals"]["estimated_total_tokens"], 0)

        st, _, quotas_raw = self.ext("GET", "/api/v1/quotas", token=secret_key)
        self.assertEqual(st, 200)
        self.assertIn("internal_quotas", json.loads(quotas_raw))

        # 17. Key rotation and revocation immediately invalidate old secret.
        rotated = self.ui("POST", f"/keys/{created['id']}", {"action": "rotate"})
        new_key = rotated["key"]
        self.assertEqual(self.ext("GET", "/v1/models", token=secret_key)[0], 401)
        self.assertEqual(self.ext("GET", "/v1/models", token=new_key)[0], 200)
        self.ui("POST", f"/keys/{rotated['id']}", {"action": "revoke"})
        self.assertEqual(self.ext("GET", "/v1/models", token=new_key)[0], 401)

        # Remote bind without --allow-remote + TLS is refused.
        with self.assertRaises(Problem) as remote_err:
            Server(self.app, 0, host="0.0.0.0")
        self.assertEqual(remote_err.exception.code, "remote_disabled")

    # 20. Reinicialização sem perda de dados
    def test_20_restart_without_data_loss(self):
        project = self.app.workspace.add_project({"label": "Persistente"})["id"]
        written = self.app.workspace.write(project, "dados/config.json", '{"ok":true}')
        key_rec = self.ui("POST", "/keys", {"name": "Chave Persistente"})
        secret_key = key_rec["key"]
        self.app.close()

        reopened_store = Store(self.root / "data")
        reopened_app = App(reopened_store, self.transport)
        self.addCleanup(reopened_app.close)
        reopened_http = HTTPHarness(reopened_app)

        # File, artifact integrity, providers, and API key all survive restart!
        self.assertEqual(reopened_app.workspace.read(project, "dados/config.json")["content"], '{"ok":true}')
        art = reopened_app.workspace.artifacts.get(written["artifact_id"], project=project)
        self.assertTrue(art["verified"])
        st, _, raw = reopened_http.request("GET", "/v1/models", headers={"Authorization": f"Bearer {secret_key}", "X-Nexus-Session": ""})
        self.assertEqual(st, 200)
        self.assertTrue(len(json.loads(raw)["data"]) >= 2)


if __name__ == "__main__":
    unittest.main()
