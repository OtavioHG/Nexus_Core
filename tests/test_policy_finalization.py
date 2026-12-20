import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from nexus2.app import App
from nexus2.core import Cancel, Problem, Store
from nexus2.gateway import upstream
from nexus2.router import Route
from tests.fixtures import KEY, FixtureTransport, HTTPHarness, chunk, complete, grant_free_quota, parse, sse

FREE = "test/free:free"
NVIDIA = "nvidia/nemotron-3.5-super-vl-120b-a12b"


class PolicyFinalization(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name))
        self.transport = FixtureTransport()
        self.app = App(self.store, self.transport, background=False)
        self.addCleanup(self.app.close)
        self.http = HTTPHarness(self.app)

    def provider(self, name, models=None, **data):
        if models:
            self.transport.metadata[name] = {"data": models}
        self.app.gateway.put(name, {"secret": KEY + name, **data})
        self.assertEqual(self.app.gateway.refresh(name).result(5)["status"], "catalog_ok")

    def endpoint(self, name, model):
        return "/api/providers/" + name + "/models/" + quote(model, safe="")

    def post(self, endpoint, data):
        return parse(self.http.request("POST", endpoint, data))

    def infer(self, route=Route()):
        return self.app.router.complete("personal", route, [{"role": "user", "content": "Olá"}], Cancel())

    def posts(self):
        return [(name, payload["model"]) for name, _, payload, _ in self.transport.calls if payload]

    def test_legacy_nvidia_403_is_now_financial_with_manual_free(self):
        restrictions = {"probe": True, "automatic": True, "free": True, "paid": False, "consume_credits": False}
        self.provider("nvidia", [{"id": NVIDIA}], api_policy=restrictions)
        self.app.gateway.edit_model("nvidia", NVIDIA, {"cost": "free"})
        endpoint = self.endpoint("nvidia", NVIDIA)
        # In default Controlled mode, individual key denial (consume_credits=False) blocks unknown-cost NVIDIA.
        code, reply = self.post(endpoint + "/probe", {"infer": True})
        self.assertEqual((code, reply["error"]["code"], reply["error"]["rule"]),
                         (403, "api_policy", "account.consume_credits"))
        self.assertIn("diagnostic", reply["error"])
        # When Strict Free is explicitly activated, global strict zero-cost blocks with finance.unverified.
        self.assertEqual(self.post("/api/settings", {"cost_policy": {"mode": "strict_free"}})[0], 200)
        code, reply = self.post(endpoint + "/probe", {"infer": True})
        self.assertEqual((code, reply["error"]["code"], reply["error"]["rule"]),
                         (403, "billing_policy", "finance.unverified"))
        self.assertEqual(reply["error"]["eligibility"], "BLOCKED_UNKNOWN_COST")
        self.assertEqual(self.posts(), [])
        # Strict Free can be deactivated again via the settings API.
        self.assertEqual(self.post("/api/settings", {"strict_free": False})[0], 200)

    def test_verified_free_survives_manual_label_and_credit_restriction(self):
        self.provider("openrouter", api_policy={"probe": True, "paid": False, "consume_credits": False, "credits": "yes"})
        endpoint = self.endpoint("openrouter", FREE)
        self.post(endpoint, {"cost": "free"})
        self.transport.reply = lambda *_: complete("OK")
        code, metadata = self.post(endpoint + "/probe", {"infer": False})
        self.assertEqual((code, metadata["result"]), (200, "NOT_TESTED"))
        code, probe = self.post(endpoint + "/probe", {"infer": True})
        self.assertEqual((code, probe["result"], probe["upstream_status"]), (200, "PASS", 200))
        payload = next(payload for _, _, payload, _ in self.transport.calls if payload)
        self.assertEqual(payload["provider"]["max_price"]["prompt"], 0)
        self.assertFalse(payload["provider"]["allow_fallbacks"])
        self.assertTrue(all(not plugin["enabled"] for plugin in payload["plugins"]))
        self.assertTrue(self.post(endpoint + "/probe", {"infer": True})[1]["cached"])
        self.app.gateway.put("openrouter", {"api_policy": {"probe": False}})
        code, reply = self.post(endpoint + "/probe", {"infer": True})
        self.assertEqual((code, reply["error"]["code"], reply["error"]["rule"]),
                         (403, "api_policy", "account.probe"))
        self.assertEqual(len(self.posts()), 1)

    def test_model_restriction_reaches_catalog_router_and_gateway(self):
        self.provider("openrouter")
        endpoint = self.endpoint("openrouter", FREE)
        self.app.gateway.manual("openrouter", FREE, {"api_policy": {"automatic": False}})
        row = parse(self.http.request("GET", endpoint))[1]
        self.assertTrue(row["allowed"])
        self.assertEqual(row["operations"]["automatic"]["rule"], "model.automatic")
        summary = parse(self.http.request("GET", "/api/models?purpose=automatic&availability=allowed"))[1]
        self.assertEqual(summary["total"], 0)
        with self.assertRaises(Problem) as denied:
            self.infer()
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(denied.exception.rule, "model.automatic")
        snapshot, _, _ = self.app.gateway.snapshot("openrouter", FREE)
        with self.assertRaises(Problem) as denied:
            self.app.gateway.generate("openrouter", FREE, [], Cancel(), lambda _: None, project="personal",
                                      expected=snapshot, purpose="automatic")
        self.assertEqual(denied.exception.rule, "model.automatic")
        self.assertEqual(self.posts(), [])

    def test_safe_fallback_checks_each_attempt_and_reports_upstream_status(self):
        self.provider("openrouter")
        self.provider("nvidia", [{"id": "backup"}])
        self.provider("deepseek", [{"id": "deepseek-flash"}])
        grant_free_quota(self.store, "nvidia", ["backup"])
        for upstream_code, detail in ((401, None), (403, None), (404, None), (408, None), (429, None),
                                      (429, {"code": "insufficient_quota"}), (503, None)):
            with self.subTest(upstream=upstream_code, detail=detail):
                self.app.router.health.clear()
                self.app.router.provider_wait.clear()
                self.transport.calls.clear()

                def respond(provider, *_):
                    if provider["id"] == "openrouter":
                        raise upstream(upstream_code, retry=3, detail=detail)
                    return complete("OK")

                self.transport.reply = respond
                self.assertEqual(self.infer()["provider"], "nvidia")
                self.assertEqual(self.posts(), [("openrouter", FREE), ("nvidia", "backup")])
        self.app.router.health.clear()
        self.app.router.provider_wait.clear()
        self.transport.reply = lambda *_: self.raise_forbidden()
        with self.assertRaises(Problem) as denied:
            self.infer(Route("manual", "openrouter", FREE))
        self.assertEqual((denied.exception.code, denied.exception.origin, denied.exception.upstream_status),
                         ("forbidden", "provider", 403))
        self.transport.calls.clear()
        self.transport.reply = lambda *_: sse(chunk("Resposta parcial"))
        with self.assertRaises(Problem) as denied:
            self.infer()
        self.assertEqual(denied.exception.code, "interrupted")
        self.assertEqual(self.posts(), [("openrouter", FREE)])

    @staticmethod
    def raise_forbidden():
        raise upstream(403)

    def test_openrouter_rejects_unverified_plan_and_exhausted_free_quota(self):
        self.transport.metadata["openrouter-key"] = {"data": {"is_free_tier": False}}
        self.provider("openrouter")
        with self.assertRaises(Problem) as denied:
            self.infer()
        self.assertEqual(denied.exception.eligibility, "BLOCKED_UNKNOWN_COST")
        self.transport.metadata["openrouter-key"] = {
            "data": {"is_free_tier": True, "free_model_daily_requests": {"remaining": 0}}}
        self.app.gateway.refresh("openrouter").result(5)
        with self.assertRaises(Problem) as denied:
            self.infer()
        self.assertEqual((denied.exception.status, denied.exception.eligibility), (429, "BLOCKED_RATE_LIMIT"))
        self.assertEqual(self.posts(), [])

    def test_chat_correlation_does_not_log_content_or_key(self):
        self.provider("openrouter")
        _, chat = self.post("/api/projects/personal/chats", {})
        endpoint = f"/api/projects/personal/chats/{chat['id']}/generate"
        with self.assertLogs("nexus2", "INFO") as logs:
            status, headers, stream = self.http.request("POST", endpoint, {"text": "Confidencial-784213"})
        self.assertEqual(status, 200)
        self.assertIn(b"event: delta", stream)
        self.assertIn(b"event: done", stream)
        captured = "\n".join(logs.output)
        self.assertIn(headers["X-Request-ID"], captured)
        self.assertIn("ALLOWED_FREE", captured)
        self.assertNotIn("Confidencial-784213", captured)
        self.assertNotIn(KEY, captured)


if __name__ == "__main__":
    unittest.main()
