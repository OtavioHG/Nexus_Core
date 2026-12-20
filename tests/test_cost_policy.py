"""Comprehensive automated tests for the 3-mode cost policy, diagnostics, and multi-provider routing."""

import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from nexus2.app import App
from nexus2.core import SCHEMA, SCHEMA_2, SCHEMA_3, SCHEMA_4, SCHEMA_5, Cancel, Problem, Store, encode
from nexus2.gateway import upstream
from nexus2.router import Route
from tests.fixtures import KEY, MODELS, FixtureTransport, HTTPHarness, complete, parse

GROQ_MODEL = "llama-3.3-70b-versatile"
NVIDIA_MODEL = "nvidia/nemotron-3-super-120b-a12b"
PAID_MODEL = "deepseek-chat"
FREE_MODEL = "test/free:free"
OPENROUTER_PAID = "test/paid"


class CostPolicySuite(unittest.TestCase):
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
        code, body = parse(self.http.request("GET" if data is None else "POST", "/api" + endpoint, data))
        self.assertEqual(code, status, body)
        return body

    def provider(self, name, models=None, **data):
        if models is not None:
            self.transport.metadata[name] = {"data": models}
        self.app.gateway.put(name, {"secret": KEY + "-" + name, **data})
        self.assertEqual(self.app.gateway.refresh(name).result(5)["status"], "catalog_ok")

    def infer(self, provider="", model="", mode=None):
        route = Route(mode or ("manual" if model else "auto"), provider, model)
        return self.app.router.complete("personal", route, [{"role": "user", "content": "Olá"}], Cancel())

    def posts(self):
        return [(name, payload["model"]) for name, _, payload, _ in self.transport.calls if payload]

    def assertDiagnostic(self, error_dict, *, provider=None, model=None, missing=None):
        self.assertIn("diagnostic", error_dict)
        diag = error_dict["diagnostic"]
        for field in ("provider", "model", "route", "policy", "missing_permission",
                      "config_origin", "reason", "resolution"):
            self.assertTrue(diag.get(field), f"Campo diagnóstico ausente: {field} em {diag}")
        serialized = encode(error_dict)
        self.assertNotIn(KEY, serialized)
        if provider is not None:
            self.assertEqual(diag["provider"], provider)
        if model is not None:
            self.assertEqual(diag["model"], model)
        if missing is not None:
            self.assertEqual(diag["missing_permission"], missing)

    def test_01_free_model_with_known_price_all_modes(self):
        """Modelo gratuito com preço conhecido (OpenRouter :free verificado e local LM Studio)."""
        self.provider("openrouter", MODELS)
        self.transport.metadata["lmstudio"] = {"data": [{"id": "local-llama"}]}
        self.app.gateway.put("lmstudio", {"blocked": True})
        self.app.gateway.refresh("lmstudio").result(5)

        for mode in ("controlled", "strict_free", "free"):
            with self.subTest(mode=mode):
                self.api("/settings", {"cost_policy": {"mode": mode}})
                res_or = self.infer("openrouter", FREE_MODEL)
                self.assertEqual((res_or["provider"], res_or["requested"]), ("openrouter", FREE_MODEL))
                res_local = self.infer("lmstudio", "local-llama")
                self.assertEqual((res_local["provider"], res_local["requested"]), ("lmstudio", "local-llama"))

    def test_02_free_model_with_unknown_price_never_classified_as_verified_free(self):
        """Modelo considerado gratuito com preço desconhecido (Groq e NVIDIA), mesmo com marcação manual 'free'."""
        self.provider("groq", [{"id": GROQ_MODEL}])
        self.provider("nvidia", [{"id": NVIDIA_MODEL}])
        self.api("/providers/groq/models/" + quote(GROQ_MODEL, safe=""), {"cost": "free"})
        self.api("/providers/nvidia/models/" + quote(NVIDIA_MODEL, safe=""), {"cost": "free"})

        # Manual 'free' must NEVER upgrade verified_cost to 'free'.
        groq_view = self.api("/providers/groq/models/" + quote(GROQ_MODEL, safe=""))
        self.assertEqual(groq_view["verified_cost"], "unknown")
        self.assertFalse(groq_view["allowed"])
        self.assertDiagnostic(groq_view["operations"]["manual"], provider="groq", model=GROQ_MODEL, missing="unknown_cost")

        # Mode 2 (Controlled) default blocks unknown cost until explicitly authorized.
        for prov, mod in (("groq", GROQ_MODEL), ("nvidia", NVIDIA_MODEL)):
            with self.assertRaises(Problem) as denied:
                self.infer(prov, mod)
            self.assertEqual(denied.exception.code, "billing_policy")
            self.assertEqual(denied.exception.eligibility, "BLOCKED_UNKNOWN_COST")
            self.assertDiagnostic(denied.exception.public(), provider=prov, model=mod, missing="unknown_cost")

        # Authorizing ONLY unknown_cost still requires consume_credits (unknown cost is potentially chargeable).
        self.api("/settings", {"cost_policy": {"mode": "controlled", "allow_unknown_cost": True, "allow_credits": False}})
        with self.assertRaises(Problem) as denied:
            self.infer("groq", GROQ_MODEL)
        self.assertEqual(denied.exception.rule, "finance.credits_required")
        self.assertDiagnostic(denied.exception.public(), provider="groq", model=GROQ_MODEL, missing="consume_credits")

        # Authorizing both unknown_cost and consume_credits allows Groq and NVIDIA.
        self.api("/settings", {"cost_policy": {"mode": "controlled", "allow_unknown_cost": True, "allow_credits": True}})
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")
        self.assertEqual(self.infer("nvidia", NVIDIA_MODEL)["provider"], "nvidia")

    def test_03_credit_consumption_authorized(self):
        """Consumo de créditos autorizado (globalmente e individualmente por chave)."""
        self.provider("groq", [{"id": GROQ_MODEL}],
                      api_policy={"automatic": True, "probe": True, "free": True,
                                  "consume_credits": True, "unknown_cost": True})
        # Default global mode is Controlled with allow_credits=False, allow_unknown_cost=False.
        settings = self.api("/settings")
        self.assertEqual(settings["cost_policy"]["mode"], "controlled")
        self.assertFalse(settings["strict_free"])
        self.assertFalse(settings["cost_policy"]["allow_credits"])

        # Per-key authorization succeeds in manual, auto, and probe inference.
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")
        self.assertEqual(self.infer("groq")["provider"], "groq")
        self.transport.reply = lambda *_: complete("OK")
        probe = self.api("/providers/groq/models/" + quote(GROQ_MODEL, safe="") + "/probe", {"infer": True})
        self.assertEqual(probe["result"], "PASS")

    def test_04_credit_consumption_denied(self):
        """Consumo de créditos negado (por chave sobrescreve permissão global, e negado globalmente)."""
        self.provider("nvidia", [{"id": NVIDIA_MODEL}],
                      api_policy={"consume_credits": False, "unknown_cost": True, "probe": True})
        # Even in Mode 3 (Free) or Controlled with global allow_credits=True, per-key consume_credits=False wins.
        for payload in (
            {"cost_policy": {"mode": "controlled", "allow_credits": True, "allow_unknown_cost": True}},
            {"cost_policy": {"mode": "free"}},
        ):
            self.api("/settings", payload)
            with self.assertRaises(Problem) as denied:
                self.infer("nvidia", NVIDIA_MODEL)
            self.assertEqual((denied.exception.code, denied.exception.rule), ("api_policy", "account.consume_credits"))
            self.assertDiagnostic(denied.exception.public(), provider="nvidia", model=NVIDIA_MODEL, missing="consume_credits")
        self.assertEqual(self.posts(), [])

    def test_05_paid_model_authorized(self):
        """Modelo pago autorizado em Modo Controlado e Modo Livre."""
        self.provider("deepseek", [{"id": PAID_MODEL}])
        # Controlled mode with per-key paid + consume_credits.
        self.api("/providers/deepseek", {"api_policy": {"paid": True, "consume_credits": True}})
        self.assertEqual(self.infer("deepseek", PAID_MODEL)["provider"], "deepseek")

        # Mode 3 (Free) with default global permissions.
        self.api("/providers/deepseek", {"api_policy": {}})
        self.api("/settings", {"cost_policy": {"mode": "free"}})
        self.assertEqual(self.infer("deepseek", PAID_MODEL)["provider"], "deepseek")

    def test_06_paid_model_unauthorized(self):
        """Modelo pago não autorizado (mesmo quando unknown_cost e consume_credits estão ativos)."""
        self.provider("deepseek", [{"id": PAID_MODEL}])
        self.api("/settings", {"cost_policy": {
            "mode": "controlled", "allow_credits": True, "allow_unknown_cost": True, "allow_paid": False
        }})
        with self.assertRaises(Problem) as denied:
            self.infer("deepseek", PAID_MODEL)
        self.assertEqual((denied.exception.code, denied.exception.rule), ("billing_policy", "finance.paid_permission"))
        self.assertDiagnostic(denied.exception.public(), provider="deepseek", model=PAID_MODEL, missing="paid")

        # Also blocked when Mode 3 Free is active but key explicitly sets paid=False.
        self.api("/settings", {"cost_policy": {"mode": "free"}})
        self.api("/providers/deepseek", {"api_policy": {"paid": False}})
        with self.assertRaises(Problem) as denied:
            self.infer("deepseek", PAID_MODEL)
        self.assertEqual((denied.exception.code, denied.exception.rule), ("api_policy", "account.paid"))
        self.assertDiagnostic(denied.exception.public(), provider="deepseek", model=PAID_MODEL, missing="paid")
        self.assertEqual(self.posts(), [])

    def test_07_and_08_global_policy_disabled_and_reactivated(self):
        """Política global Strict Free desativada inicialmente, reativável e desativável pela API/UI."""
        self.provider("groq", [{"id": GROQ_MODEL}], api_policy={"consume_credits": True, "unknown_cost": True, "probe": True})
        # Initial state: Controlled (Strict Free OFF) -> Groq works.
        initial = self.api("/settings")
        self.assertEqual(initial["cost_policy"]["mode"], "controlled")
        self.assertFalse(initial["strict_free"])
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")

        # Reactivate Mode 1 (Strict Free) -> Groq is blocked globally across manual, auto, catalog, and probe.
        strict = self.api("/settings", {"cost_policy": {"mode": "strict_free"}})
        self.assertTrue(strict["strict_free"])
        self.assertTrue(strict["effective_cost_policy"]["strict_free"])
        with self.assertRaises(Problem) as denied:
            self.infer("groq", GROQ_MODEL)
        self.assertEqual((denied.exception.code, denied.exception.rule), ("billing_policy", "finance.unverified"))
        self.assertDiagnostic(denied.exception.public(), provider="groq", model=GROQ_MODEL, missing="verified_zero_cost")
        self.assertFalse(self.api("/providers/groq/models/" + quote(GROQ_MODEL, safe=""))["allowed"])
        probe_err = self.api("/providers/groq/models/" + quote(GROQ_MODEL, safe="") + "/probe", {"infer": True}, status=403)
        self.assertDiagnostic(probe_err["error"], provider="groq", model=GROQ_MODEL, missing="verified_zero_cost")

        # Disable Strict Free again (back to Controlled) -> Groq works again without altering key permissions!
        controlled = self.api("/settings", {"cost_policy": {"mode": "controlled"}})
        self.assertFalse(controlled["strict_free"])
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")

        # Reset safe defaults preserves per-key permissions and sets global Controlled with allow_*=False.
        self.api("/settings", {"cost_policy": {"mode": "free", "daily_limit": 50}})
        reset = self.api("/settings", {"action": "reset_safe_cost_policy"})
        self.assertEqual(reset["cost_policy"], {
            "mode": "controlled", "allow_credits": False, "allow_paid": False,
            "allow_unknown_cost": False, "daily_limit": None, "monthly_limit": None,
        })
        # Groq's individual key policy was NOT touched.
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")

    def test_09_persistence_after_restart_and_legacy_v5_migration_backup(self):
        """Persistência após reinicialização e migração segura v5 -> v6 com backup."""
        self.provider("groq", [{"id": GROQ_MODEL}], api_policy={"consume_credits": True, "unknown_cost": True})
        self.api("/settings", {"cost_policy": {
            "mode": "controlled", "allow_credits": True, "allow_paid": False,
            "allow_unknown_cost": True, "daily_limit": 25, "monthly_limit": 250,
        }})
        self.reopen()
        reloaded = self.api("/settings")
        self.assertEqual(reloaded["cost_policy"], {
            "mode": "controlled", "allow_credits": True, "allow_paid": False,
            "allow_unknown_cost": True, "daily_limit": 25, "monthly_limit": 250,
        })
        self.assertFalse(reloaded["strict_free"])
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")

        # Also test persistence of Mode 1 (Strict Free) across restart.
        self.api("/settings", {"cost_policy": {"mode": "strict_free"}})
        self.reopen()
        self.assertTrue(self.api("/settings")["strict_free"])
        with self.assertRaises(Problem):
            self.infer("groq", GROQ_MODEL)

        # Simulate a legacy v5 database where strict_free=true was persisted and individual key had permissions.
        legacy_root = self.root / "legacy_v5"
        legacy_root.mkdir()
        key_file = legacy_root / "vault.key"
        key_file.write_bytes(self.store.vault_key)
        key_file.chmod(0o600)
        account_id = self.store.account("https://api.groq.com/openai/v1", KEY)
        with closing(sqlite3.connect(legacy_root / "nexus.sqlite")) as db, db:
            db.executescript(SCHEMA + SCHEMA_2 + SCHEMA_3 + SCHEMA_4 + SCHEMA_5)
            db.execute("INSERT INTO projects VALUES ('personal','Pessoal','{}',0,NULL)")
            db.execute("INSERT INTO settings VALUES ('strict_free','true')")
            db.execute("INSERT INTO providers(id,kind,label,base,secret,blocked,enabled,revision,account) "
                       "VALUES (?,?,?,?,?,0,1,'r1',?)",
                       ("groq", "groq", "Groq", "https://api.groq.com/openai/v1", self.store.protect(KEY), account_id))
            db.execute("INSERT INTO api_policies VALUES ('groq',?,'',?)",
                       (account_id, encode({"consume_credits": True, "probe": True, "paid": False})))
        migrated = Store(legacy_root)
        self.assertEqual(migrated.rows("PRAGMA user_version")[0]["user_version"], 7)
        self.assertEqual(migrated.settings()["cost_policy"]["mode"], "controlled")
        self.assertFalse(migrated.settings()["strict_free"])
        # Individual key policy must remain untouched.
        saved_policy = migrated.rows("SELECT spec FROM api_policies WHERE provider='groq'")[0]["spec"]
        self.assertEqual(saved_policy, encode({"consume_credits": True, "probe": True, "paid": False}))
        # Backup before migration must exist.
        backups = list((legacy_root / "migration_backups").glob("settings-v5-*.json"))
        self.assertTrue(backups)

    def test_10_individual_key_and_model_permissions_isolation(self):
        """Permissões individuais por chave e por modelo, sem vazamento entre provedores."""
        # OpenRouter has blocked=True, Groq has blocked=False + individual permissions, NVIDIA has no permissions.
        self.provider("openrouter", MODELS, blocked=True)
        self.provider("groq", [{"id": GROQ_MODEL}, {"id": "groq-locked"}],
                      blocked=False, api_policy={"consume_credits": True, "unknown_cost": True})
        self.provider("nvidia", [{"id": NVIDIA_MODEL}], blocked=False)

        # Model-level restriction blocks only 'groq-locked'.
        self.api("/providers/groq/models/groq-locked", {
            "action": "policy", "revision": self.app.gateway.snapshot("groq")[0]["revision"],
            "api_policy": {"unknown_cost": False},
        })
        self.assertEqual(self.infer("groq", GROQ_MODEL)["requested"], GROQ_MODEL)
        with self.assertRaises(Problem) as locked:
            self.infer("groq", "groq-locked")
        self.assertEqual(locked.exception.rule, "model.unknown_cost")
        with self.assertRaises(Problem) as nv_denied:
            self.infer("nvidia", NVIDIA_MODEL)
        self.assertEqual(nv_denied.exception.rule, "finance.unknown_cost_permission")
        # OpenRouter's blocked=True MUST NOT leak to Groq in auto-routing!
        self.assertEqual(self.infer("groq")["provider"], "groq")

    def test_11_provider_switching_across_chat_and_agents(self):
        """Troca de provedor no Chat e em Agentes (Execution Center) com Groq e NVIDIA."""
        self.provider("groq", [{"id": GROQ_MODEL}],
                      api_policy={"consume_credits": True, "unknown_cost": True, "automatic": True})
        self.provider("nvidia", [{"id": NVIDIA_MODEL}],
                      api_policy={"consume_credits": True, "unknown_cost": True, "automatic": True})

        # Chat SSE switching from Groq to NVIDIA.
        chat = self.api("/projects/personal/chats", {})
        status1, _, body1 = self.http.request("POST", f"/api/projects/personal/chats/{chat['id']}/generate", {
            "text": "Oi Groq", "route": {"mode": "manual", "provider": "groq", "model": GROQ_MODEL}
        })
        self.assertEqual(status1, 200)
        self.assertIn(b'"provider":"groq"', body1)
        status2, _, body2 = self.http.request("POST", f"/api/projects/personal/chats/{chat['id']}/generate", {
            "text": "Oi NVIDIA", "route": {"mode": "manual", "provider": "nvidia", "model": NVIDIA_MODEL}
        })
        self.assertEqual(status2, 200)
        self.assertIn(b'"provider":"nvidia"', body2)

        # Background agent task run on Groq and switched to NVIDIA.
        self.api("/agents/worker-groq", {"label": "Worker Groq", "instructions": "Responda brevemente.",
                                         "route": {"mode": "manual", "provider": "groq", "model": GROQ_MODEL}})
        self.api("/agents/worker-nv", {"label": "Worker NVIDIA", "instructions": "Responda brevemente.",
                                       "route": {"mode": "manual", "provider": "nvidia", "model": NVIDIA_MODEL}})
        run = self.api("/projects/personal/runs", {
            "prompt": "Executar nos dois provedores",
            "route": {"mode": "manual", "provider": "groq", "model": GROQ_MODEL},
            "tasks": [
                {"id": "step-g", "agent": "worker-groq", "prompt": "Parte Groq"},
                {"id": "step-n", "agent": "worker-nv", "prompt": "Parte NVIDIA"},
            ],
        })
        for _ in range(80):
            self.app.agents.dispatch()
            state = self.api("/projects/personal/runs/" + run["id"])
            if state["state"] in {"done", "failed"}:
                break
            time.sleep(0.02)
        self.assertEqual(state["state"], "done", state.get("error"))
        providers_used = {task["model"]["provider"] for task in state["tasks"] if task["id"].startswith("step-")}
        self.assertEqual(providers_used, {"groq", "nvidia"})

    def test_12_and_13_auto_routing_and_fallback_with_policy_enforcement(self):
        """Roteamento automático e fallback respeitando permissões individuais e sem vazamento de blocked."""
        # OpenRouter has blocked=True (only :free eligible), Groq is authorized, NVIDIA is NOT authorized.
        self.provider("openrouter", MODELS, blocked=True)
        self.provider("groq", [{"id": GROQ_MODEL}],
                      blocked=False, api_policy={"consume_credits": True, "unknown_cost": True, "automatic": True})
        self.provider("nvidia", [{"id": NVIDIA_MODEL}], blocked=False)

        # Auto-routing prefers verified free (OpenRouter :free) first!
        self.assertEqual(self.infer()["provider"], "openrouter")

        # When OpenRouter :free returns rate_limit (429), fallback skips unauthorized NVIDIA and lands on authorized Groq!
        self.transport.calls.clear()
        self.transport.reply = lambda provider, *_: (
            (_ for _ in ()).throw(upstream(429, retry=5)) if provider["id"] == "openrouter" else complete("Via Groq")
        )
        result = self.infer()
        self.assertEqual((result["provider"], result["text"]), ("groq", "Via Groq"))
        self.assertEqual(self.posts(), [("openrouter", FREE_MODEL), ("groq", GROQ_MODEL)])

        # If Groq disables automatic routing, auto-routing skips Groq and fails cleanly (never hits unauthorized NVIDIA).
        self.app.router.health.clear()
        self.app.router.provider_wait.clear()
        self.transport.calls.clear()
        self.api("/providers/groq", {"api_policy": {"consume_credits": True, "unknown_cost": True, "automatic": False}})
        with self.assertRaises(Problem) as err:
            self.infer()
        self.assertEqual(err.exception.code, "rate_limit")
        self.assertEqual(self.posts(), [("openrouter", FREE_MODEL)])

    def test_14_financial_and_request_limits_global_and_individual(self):
        """Respeito aos limites financeiros/chamadas diários e mensais (globais, por chave e por modelo)."""
        self.provider("groq", [{"id": GROQ_MODEL}],
                      api_policy={"consume_credits": True, "unknown_cost": True})
        self.provider("nvidia", [{"id": NVIDIA_MODEL}],
                      api_policy={"consume_credits": True, "unknown_cost": True})

        # 1. Global daily limit = 2 across all remote providers.
        self.api("/settings", {"cost_policy": {"mode": "controlled", "daily_limit": 2, "monthly_limit": 10}})
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")
        self.assertEqual(self.infer("nvidia", NVIDIA_MODEL)["provider"], "nvidia")
        with self.assertRaises(Problem) as limited:
            self.infer("groq", GROQ_MODEL)
        self.assertEqual((limited.exception.status, limited.exception.code, limited.exception.rule),
                         (429, "quota_exhausted", "global.daily"))
        self.assertDiagnostic(limited.exception.public(), provider="groq", model=GROQ_MODEL, missing="global_daily_limit")

        # 2. Global monthly limit = 2 (already 2 requests recorded this month).
        self.api("/settings", {"cost_policy": {"mode": "controlled", "daily_limit": 50, "monthly_limit": 2}})
        with self.assertRaises(Problem) as monthly:
            self.infer("nvidia", NVIDIA_MODEL)
        self.assertEqual((monthly.exception.status, monthly.exception.code, monthly.exception.rule),
                         (429, "quota_exhausted", "global.monthly"))
        self.assertDiagnostic(monthly.exception.public(), provider="nvidia", model=NVIDIA_MODEL, missing="global_monthly_limit")

        # 3. Per-key daily limit = 1.
        self.api("/settings", {"cost_policy": {"mode": "controlled", "daily_limit": None, "monthly_limit": None}})
        self.api("/providers/groq", {"api_policy": {"consume_credits": True, "unknown_cost": True, "daily": 1}})
        self.assertEqual(self.infer("groq", GROQ_MODEL)["provider"], "groq")
        with self.assertRaises(Problem) as key_limit:
            self.infer("groq", GROQ_MODEL)
        self.assertEqual((key_limit.exception.status, key_limit.exception.code, key_limit.exception.rule),
                         (429, "quota_exhausted", "account.daily"))
        self.assertDiagnostic(key_limit.exception.public(), provider="groq", model=GROQ_MODEL, missing="account_daily_limit")

        # 4. Local LM Studio is NOT blocked by global remote financial limits.
        self.api("/settings", {"cost_policy": {"mode": "controlled", "daily_limit": 1}})
        self.transport.metadata["lmstudio"] = {"data": [{"id": "local-ok"}]}
        self.app.gateway.put("lmstudio", {})
        self.app.gateway.refresh("lmstudio").result(5)
        self.assertEqual(self.infer("lmstudio", "local-ok")["provider"], "lmstudio")
        self.assertEqual(self.infer("lmstudio", "local-ok")["provider"], "lmstudio")

    def test_15_chat_sse_emits_full_diagnostic_without_leaking_secrets(self):
        """Chat SSE retorna diagnóstico estruturado completo quando bloqueado e nunca expõe chaves."""
        self.provider("nvidia", [{"id": NVIDIA_MODEL}])
        chat = self.api("/projects/personal/chats", {})
        status, _, body = self.http.request("POST", f"/api/projects/personal/chats/{chat['id']}/generate", {
            "text": "Teste bloqueio", "route": {"mode": "manual", "provider": "nvidia", "model": NVIDIA_MODEL}
        })
        self.assertEqual(status, 200)
        text = body.decode("utf-8")
        self.assertIn("event: error", text)
        self.assertIn('"diagnostic"', text)
        self.assertIn('"missing_permission":"unknown_cost"', text)
        self.assertNotIn(KEY, text)


if __name__ == "__main__":
    unittest.main()
