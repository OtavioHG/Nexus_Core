import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

from nexus2.agents import partition_plan
from nexus2.app import App
from nexus2.core import Cancel, Problem, Store, encode
from nexus2.gateway import upstream
from nexus2.token_intelligence import ContextManager
from tests.fixtures import FixtureTransport, HTTPHarness, KEY, chunk, complete, grant_free_quota, parse, sse
from tests.test_core import route, tools

QWEN = "qwen/qwen3.5-27b"
DEV = "openai/gpt-oss-20b"
TEST = "openai/gpt-oss-120b"
REVIEW = "nvidia/nemotron-3-super-120b-a12b"
DECIDER = "perplexity/pplx-decider-flash-v1.3:free"
FIXTURE = Path(__file__).parent / "fixtures_adaptive" / "calculadora"
MEMBERS = [
    {"agent": "coordinator", "route": route("openrouter", QWEN)},
    {"agent": "planner", "route": route("openrouter", QWEN)},
    {"agent": "fullstack", "route": route("groq", DEV)},
    {"agent": "reviewer", "route": route("nvidia", REVIEW)},
    {"agent": "tester", "route": route("groq", TEST)},
]
JOBS = [
    {"id": "design", "agent": "planner", "prompt": "Planeje a calculadora e critérios."},
    {"id": "dev", "agent": "fullstack", "prompt": "Implemente a calculadora.", "depends": ["design"]},
    {"id": "review", "agent": "reviewer", "prompt": "Revise o código.", "depends": ["dev"]},
    {"id": "tests", "agent": "tester", "prompt": "Crie testes e verifique os arquivos.", "depends": ["review"]},
]


def truncated(text="", tokens=256):
    return sse(chunk(text), {"choices": [{"delta": {}, "finish_reason": "length"}]},
               {"usage": {"prompt_tokens": 22, "completion_tokens": tokens,
                          "completion_tokens_details": {"reasoning_tokens": tokens - 10}}}, "[DONE]")


class AdaptiveTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.transport = FixtureTransport()
        self.transport.metadata = {
            "openrouter": {"data": [
                {"id": QWEN, "pricing": {"prompt": ".1", "completion": ".2"}, "context_length": 262144},
                {"id": DECIDER, "pricing": {"prompt": "0", "completion": "0"},
                 "architecture": {"output_modalities": ["decisions"]}},
            ]},
            "groq": {"data": [{"id": item, "supported_parameters": ["tools"]} for item in (DEV, TEST)]},
            "nvidia": {"data": [{"id": REVIEW, "supported_parameters": ["tools"], "context_length": 262144}]},
        }
        self.app = App(Store(self.root), self.transport)
        self.app.store.settings({"strict_free": False})
        self.addCleanup(lambda: self.app.close())
        self.http = HTTPHarness(self.app)
        for name in self.transport.metadata:
            self.app.gateway.put(name, {"secret": KEY + name, "blocked": name != "openrouter"})
            self.assertEqual(self.app.gateway.refresh(name).result(4)["status"], "catalog_ok")
        for name, model in (("groq", DEV), ("groq", TEST), ("nvidia", REVIEW)):
            grant_free_quota(self.app.store, name, [model])
            self.app.gateway.edit_model(name, model, {"cost": "free"})
        self.team = self.call("POST", "/teams", {"label": "Calculadora Python", "strategy": "hybrid",
                                                "members": MEMBERS})

    def call(self, method, endpoint, body=None):
        status, value = parse(self.http.request(method, "/api" + endpoint, body))
        self.assertEqual(status, 200, value)
        return value

    def profile(self, agent, **policy):
        saved = self.app.agents.catalog()[agent]
        self.call("POST", "/agents/" + agent, saved | {"adaptive": policy})

    def fallback(self, enabled=True, **options):
        self.profile("fullstack", **({"mode": "fallback", "allow_switch": enabled, "alternates": [route("groq", TEST)],
                                     "providers": ["groq"], "output": 256, "tokens": "manual"} | options))

    def create(self, jobs=JOBS, endpoint="personal"):
        return self.call("POST", f"/projects/{endpoint}/runs", {"prompt": "Crie uma calculadora Python.",
                                                              "team_id": self.team["id"], "tasks": jobs})

    def wait(self, key, expected=("done", "failed"), project="personal"):
        until = time.monotonic() + 7
        while time.monotonic() < until:
            job = self.app.agents.get(project, key)
            if job["state"] in expected:
                return job
            time.sleep(.012)
        self.fail(f"Execução não encerrou: {key}")

    def test_calculator_normal_fallback_authorized_and_disabled(self):
        def artifact(name, content=None):
            return "create_file", {"path": name, "content": content or (FIXTURE / name).read_text()}
        outputs = {}
        for scenario in ("normal", "authorized", "disabled"):
            with self.subTest(scenario=scenario):
                project = self.app.workspace.add_project({"label": scenario})["id"]
                self.fallback(enabled=scenario != "disabled")
                sent = []
                sources = []

                def reply(provider, payload, _):
                    messages = payload["messages"]
                    stage = messages[1]["content"].split("Tarefa atual:\n")[1].splitlines()[0]
                    model = payload["model"]
                    sent.append((stage, model))
                    observed = [message["content"] for message in messages if message["role"] == "tool"]
                    if stage.startswith("Planeje"):
                        return complete("Use Decimal e rejeite divisão por zero e operandos inválidos.")
                    if stage.startswith("Implemente") and model == DEV:
                        if not observed:
                            return tools(artifact("README.md"))
                        if scenario != "normal":
                            return truncated("```nexus-files\n{\"files\":[")
                        if "calculadora.py" not in observed[-1]:
                            return tools(artifact("calculadora.py"))
                        return complete("Calculadora e documentação entregues.")
                    if stage.startswith("Implemente") and model == TEST:
                        if "calculadora.py" not in "".join(observed):
                            return tools(artifact("calculadora.py"))
                        return complete("Código entregue com o README existente.")
                    if stage.startswith("Revise"):
                        if not observed:
                            return tools(("read_file", {"path": "calculadora.py"}))
                        self.assertIn("def calcular", observed[-1])
                        sources.extend(observed)
                        return complete("Revisão do código concluída. Verificada a regra de divisão por zero.")
                    if stage.startswith("Crie testes"):
                        if not observed:
                            return tools(artifact("test_calculadora.py"), ("check_file", {"path": "calculadora.py"}))
                        self.assertIn("valid", observed[-1])
                        return complete("Testes registrados. A ferramenta verificou a sintaxe.")
                    return complete("Checkpoints consolidados e arquivos registrados.")

                self.transport.reply = reply
                run = self.create(endpoint=project)
                output = self.wait(run["id"], project=project)
                outputs[scenario] = output
                states = {task["id"]: task["state"] for task in output["tasks"]}
                calls = [call for call in output["calls"] if call["task"] == "dev"]
                self.assertEqual(sum(stage.startswith("Planeje") for stage, _ in sent), 1)
                if scenario == "disabled":
                    self.assertEqual(states, {"design": "done", "dev": "failed", "review": "blocked",
                                              "tests": "blocked", "final": "blocked"})
                    self.assertEqual({call["model"] for call in calls}, {DEV})
                    self.assertEqual(output["tasks"][1]["error"]["code"], "output_truncated")
                    self.assertEqual(output["tasks"][1]["model"]["usage"]["reasoning_tokens"], 246)
                    self.assertEqual(output["artifacts"], ["README.md"])
                    continue
                self.assertEqual(set(states.values()), {"done"}, output["error"])
                self.assertEqual({call["model"] for call in calls}, {DEV, TEST} if scenario == "authorized" else {DEV})
                self.assertTrue(sources)
                self.assertEqual(output["artifacts"], ["README.md", "calculadora.py", "test_calculadora.py"])
                bundle = self.app.agents.export_run(project, run["id"])
                with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
                    result_dir = self.root / scenario
                    result_dir.mkdir()
                    for name in output["artifacts"]:
                        (result_dir / name).write_bytes(archive.read("arquivos/" + name))
                    external = subprocess.run([sys.executable, "-m", "unittest", "-v", "test_calculadora"],
                                              cwd=result_dir, capture_output=True, text=True, check=True)
                    self.assertIn("Ran 7 tests", external.stderr)
                if scenario == "authorized":
                    manifest = self.call("GET", f"/projects/{project}/runs/{run['id']}/tasks/dev")
                    self.assertEqual(manifest["preferred"]["model"], DEV)
                    self.assertEqual(manifest["model"]["model"], TEST)
                    self.assertIn("output_truncated", {event["detail"].get("reason") for event in manifest["events"]})
                    self.assertEqual(manifest["checkpoint"]["stage"], "validated")
                    evidence = os.environ.get("NEXUS_CALCULATOR_EVIDENCE")
                    if evidence:
                        destination = Path(evidence)
                        destination.mkdir(parents=True, exist_ok=True)
                        self.write_evidence(destination, bundle, external.stderr, output, outputs["normal"])
        evidence = os.environ.get("NEXUS_CALCULATOR_EVIDENCE")
        if evidence:
            run = outputs["disabled"]
            (Path(evidence) / "fallback-desabilitado.json").write_text(json.dumps({
                "mode": "SIMULATED_PROVIDER", "tasks": run["tasks"], "calls": run["calls"], "timeline": run["timeline"],
                "artifacts": run["artifacts"]}, ensure_ascii=False, indent=2) + "\n")

    @staticmethod
    def write_evidence(destination, bundle, external, output, normal):
        evidence = {
            "colaboracao.json": {"tasks": output["tasks"], "artifacts": output["artifacts"]},
            "decisoes.json": {"timeline": [event for event in output["timeline"] if event["tool"] == "decision"]},
            "recuperacao.json": {"timeline": [event for event in output["timeline"] if event["tool"] in {"recovery", "checkpoint"}]},
            "tokens.json": {"normal": normal["calls"], "fallback": output["calls"]},
        }
        target = destination / "nexus-core-calculadora.zip"
        with zipfile.ZipFile(io.BytesIO(bundle)) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in output["artifacts"]:
                archive.writestr(name, source.read("arquivos/" + name))
            for name, report in evidence.items():
                archive.writestr(name, json.dumps({"mode": "SIMULATED_PROVIDER"} | report, ensure_ascii=False, indent=2))
            archive.writestr("testes-externos.txt", external)

    def test_failure_classes_and_bounded_attempts(self):
        self.fallback()
        for error in (upstream(429, 15), upstream(429, detail={"code": "insufficient_quota"}),
                      upstream(401), upstream(503), Problem(504, "timeout", "Tempo excedido"),
                      Problem(502, "connection", "Conexão interrompida"),
                      Problem(409, "context", "Janela insuficiente")):
            with self.subTest(code=error.code):
                # Clear breakers between incident simulations so each error reaches the transport.
                self.app.router.health.clear()
                self.app.router.provider_wait.clear()
                self.app.workspace.configure("personal", {"route_transfer": True})
                self.fallback(alternates=[route("nvidia", REVIEW)], providers=["nvidia"])
                self.transport.reply = lambda _, payload, cancel: (self.raise_problem(error)
                    if payload["model"] == DEV else complete("Checkpoint válido."))
                run = self.create([JOBS[1] | {"depends": []}])
                output = self.wait(run["id"])
                self.assertEqual(output["state"], "done", output["error"])
                call = next(call for call in output["calls"] if call["model"] == DEV)
                self.assertEqual(call["detail"]["error"]["code"], error.code)
                self.assertLessEqual(len([call for call in output["calls"] if call["task"] == "dev"]), 3)
        self.app.router.health.clear()
        self.app.router.provider_wait.clear()
        self.fallback(recovery="auto", attempts=2)
        self.transport.reply = lambda *_: truncated()
        output = self.wait(self.create([JOBS[1] | {"depends": []}])["id"])
        self.assertEqual(output["state"], "failed")
        self.assertEqual(len(output["calls"]), 2)

    @staticmethod
    def raise_problem(error):
        # A fresh exception represents each provider call.
        raise Problem(error.status, error.code, str(error), retry=error.retry)

    def test_fixed_route_can_continue_plain_truncated_response(self):
        self.profile("planner", recovery="auto", mode="fixed", output=256, tokens="manual")
        self.transport.reply = lambda _, payload, cancel: (
            complete("Segunda parte.") if any(message["role"] == "assistant" for message in payload["messages"])
            else truncated("Primeira parte. ") if "Tarefa atual:\nPlaneje" in payload["messages"][1]["content"]
            else complete("OK"))
        result = self.wait(self.create(JOBS[:1])["id"])
        task = result["tasks"][0]
        self.assertEqual(task["state"], "done")
        self.assertEqual(task["result"], "Primeira parte. Segunda parte.")
        self.assertEqual([call["model"] for call in result["calls"] if call["task"] == "design"], [QWEN, QWEN])

    def test_financial_privacy_and_optional_account_fields(self):
        self.fallback(alternates=[route("nvidia", REVIEW)], providers=["nvidia"])
        self.transport.reply = lambda *args: truncated()
        out = self.wait(self.create([JOBS[1] | {"depends": []}])["id"])
        self.assertEqual({call["provider"] for call in out["calls"]}, {"groq"})
        self.app.workspace.configure("personal", {"route_transfer": True})
        self.app.gateway.edit_model("nvidia", REVIEW, {"cost": "paid"})
        self.app.gateway.put("nvidia", {"blocked": False})
        out = self.wait(self.create([JOBS[1] | {"depends": []}])["id"])
        self.assertEqual({call["provider"] for call in out["calls"]}, {"groq"})
        self.app.gateway.edit_model("nvidia", REVIEW, {"cost": "free"})
        self.app.gateway.put("nvidia", {"api_policy": {"automatic": False}})
        out = self.wait(self.create([JOBS[1] | {"depends": []}])["id"])
        self.assertEqual({call["provider"] for call in out["calls"]}, {"groq"})
        self.app.gateway.put("nvidia", {"api_policy": {}})
        self.transport.reply = lambda _, payload, cancel: truncated() if payload["model"] == DEV else complete("OK")
        out = self.wait(self.create([JOBS[1] | {"depends": []}])["id"])
        self.assertEqual(out["state"], "done")
        attempt = next(call for call in out["calls"] if call["provider"] == "nvidia")
        self.assertEqual(attempt["detail"]["quota"], "unknown")

    def test_deterministic_local_decision_after_specialized_model_failure(self):
        self.app.store.settings({"adaptive": {"decision_route": route("openrouter", DECIDER)}})
        self.fallback(mode="auto")
        seen = []
        for response in (None, {"answers": {"route": {"type": "choice", "choice": "undeclared"}}},
                         {"answers": {"route": {"type": "choice", "choice": "option_1"}}, "usage": {"input_tokens": 60, "output_tokens": 2}}):
            with self.subTest(response=response):
                def reply(provider, payload, cancel):
                    if "questions" in payload:
                        self.assertNotIn("calculadora", encode(payload))
                        seen.append(payload["model"])
                        if response is None:
                            raise upstream(503)
                        return response
                    return complete("OK")
                self.transport.reply = reply
                output = self.wait(self.create(JOBS[:2])["id"])
                self.assertEqual(output["state"], "done", output["error"])
                self.assertTrue(any(event["tool"] == "decision" and
                                    event["status"] == ("done" if response and "usage" in response else "fallback") and
                                    event["detail"].get("engine") == ("specialized" if response and "usage" in response else "local")
                                    for event in output["timeline"]))
        self.assertEqual(seen, [DECIDER] * 3)

    def test_planner_and_developer_support_independent_work_and_task_controls(self):
        def reply(provider, payload, cancel):
            if payload["model"] == QWEN and "Planeje" in payload["messages"][1]["content"]:
                return truncated()
            return complete("OK")
        self.transport.reply = reply
        independent = {"id": "independent", "agent": "reviewer", "prompt": "Entrega independente."}
        output = self.wait(self.create([*JOBS[:2], independent])["id"])
        by_id = {task["id"]: task for task in output["tasks"]}
        self.assertEqual(by_id["design"]["error"]["code"], "output_truncated")
        self.assertEqual(by_id["dev"]["state"], "blocked")
        self.assertEqual(by_id["independent"]["state"], "done")
        endpoint = f"/projects/personal/runs/{output['id']}/tasks/design"
        self.call("POST", endpoint, {"action": "edit", "prompt": "Reformule os critérios."})
        self.call("POST", endpoint, {"action": "change_model", "route": route("openrouter", QWEN)})
        self.call("POST", endpoint, {"action": "retry"})
        output = self.wait(output["id"])
        self.assertEqual(output["state"], "done")
        self.assertEqual(next(task["attempts"] for task in output["tasks"] if task["id"] == "independent"), 1)

    def test_restart_preserves_confirmed_files_and_existing_checkpoints(self):
        ready = threading.Event()
        count = []
        filename = "salvo.py"

        def before(_, payload, cancel):
            stage = payload["messages"][1]["content"].split("Tarefa atual:\n")[1]
            if stage.startswith("Planeje"):
                count.append("plan")
                return complete("Plano validado.")
            if not any(message["role"] == "tool" for message in payload["messages"]):
                return tools(("create_file", {"path": filename, "content": "VALUE = 3\n"}))
            ready.set()
            cancel.event.wait(3)
            cancel.check()
            return complete("OK")

        self.transport.reply = before
        run = self.create(JOBS[:2])
        self.assertTrue(ready.wait(4))
        old_file = self.app.workspace.read("personal", filename)
        self.app.close()
        self.transport.reply = lambda *_: complete("Checkpoint retomado.")
        self.app = App(Store(self.root), self.transport)
        self.http = HTTPHarness(self.app)
        output = self.wait(run["id"])
        self.assertEqual(output["state"], "done", output["error"])
        self.assertEqual(count, ["plan"])
        self.assertEqual(self.app.workspace.read("personal", filename), old_file)
        self.assertIn("restart", {event["detail"].get("reason") for event in output["timeline"]})

    def test_unclean_restart_recovers_open_call_without_repeating_an_effect(self):
        self.app.close()
        marker = self.root / "worker-entered"
        worker = r"""
import sys
import threading
from pathlib import Path
from nexus2.app import App
from nexus2.core import Store
from tests.fixtures import FixtureTransport, complete
from tests.test_adaptive import JOBS, DEV
from tests.test_core import tools

root = Path(sys.argv[1])
fixture = FixtureTransport()
def reply(_, payload, cancel):
    if payload["model"] == DEV:
        if any(message["role"] == "tool" for message in payload["messages"]):
            (root / "worker-entered").write_text("call in progress")
            threading.Event().wait()
        return tools(("create_file", {"path": "commit.py", "content": "VALUE = 7\n"}))
    return complete("OK")

fixture.reply = reply
app = App(Store(root), fixture)
app.agents.create("personal", {"id": "crash-run", "team_id": sys.argv[2], "tasks": JOBS[:2], "prompt": "Recupere o processo."})
threading.Event().wait()
"""
        with subprocess.Popen([sys.executable, "-c", worker, str(self.root), self.team["id"]],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as child:
            try:
                until = time.monotonic() + 5
                while not marker.is_file() and time.monotonic() < until and child.poll() is None:
                    time.sleep(.02)
                self.assertTrue(marker.is_file())
            finally:
                child.kill()
                child.communicate(timeout=4)
        # Replay the same write request with different call IDs via a fresh transport.
        def after(_, payload, cancel):
            if payload["model"] == DEV and not any(message["role"] == "tool" for message in payload["messages"]):
                return tools(("create_file", {"path": "commit.py", "content": "VALUE = 7\n"}))
            return complete("OK")
        self.transport.reply = after
        self.app = App(Store(self.root), self.transport)
        output = self.wait("crash-run")
        self.assertEqual(output["state"], "done", output["error"])
        self.assertEqual(sum(event["tool"] == "create_file" for event in output["events"]), 1)
        self.assertEqual(next(task for task in output["tasks"] if task["id"] == "design")["attempts"], 1)
        open_call = next(call for call in output["calls"] if call["detail"].get("error", {}).get("code") == "restart")
        self.assertIsNone(open_call["tokens"])
        self.assertIn("commit.py", output["artifacts"])

    def test_cooldown_reschedules_and_controls_are_individual(self):
        self.profile("fullstack", recovery="auto", mode="fixed")
        started = threading.Event()
        independent = {"id": "independent", "agent": "reviewer", "prompt": "Entrega independente."}
        developer_calls = 0

        def reply(_, payload, cancel):
            nonlocal developer_calls
            if payload["model"] == DEV:
                developer_calls += 1
                if developer_calls == 1:
                    started.set()
                    raise upstream(429, 1)
            return complete("OK")

        self.transport.reply = reply
        run = self.create([JOBS[1] | {"depends": []}, independent])
        self.assertTrue(started.wait(3))
        until = time.monotonic() + .9
        while time.monotonic() < until:
            snapshot = self.app.agents.get("personal", run["id"])
            dev, reviewer = snapshot["tasks"][:2]
            if dev["state"] == "recovering" and reviewer["state"] == "done":
                self.assertIn("retry_at", dev["checkpoint"])
                break
            time.sleep(.01)
        else:
            self.fail("A tarefa independente deve concluir durante o cooldown.")
        endpoint = f"/projects/personal/runs/{run['id']}/tasks/dev"
        self.call("POST", endpoint, {"action": "pause"})
        self.assertEqual(self.call("GET", endpoint)["state"], "paused")
        self.call("POST", endpoint, {"action": "cancel"})
        failed = self.wait(run["id"])
        self.assertEqual(next(task["state"] for task in failed["tasks"] if task["id"] == "independent"), "done")
        self.app.router.health.clear()
        self.call("POST", endpoint, {"action": "resume"})
        eventual = self.wait(run["id"])
        self.assertEqual(eventual["state"], "done")
        self.assertEqual(developer_calls, 2)

    def test_probe_price_independence_cache_quota_and_redaction(self):
        endpoint = "/providers/groq/models/" + DEV.replace("/", "%2F") + "/probe"
        missing = self.call("POST", "/providers/groq/models/missing/probe", {})
        self.assertEqual(missing["state"], "model_missing")
        self.app.gateway.put("groq", {"api_policy": {"probe": True, "daily": 1}})
        self.transport.reply = lambda *_: complete("OK")
        first = self.call("POST", endpoint, {"infer": True})
        self.assertEqual(first["state"], "available")
        self.assertTrue(self.call("POST", endpoint, {"infer": True})["cached"])
        self.assertEqual(self.app.gateway.snapshot("groq", DEV)[2]["manual_cost"], "free")
        with self.assertRaises(Problem) as policy:
            self.app.gateway.generate("groq", DEV, [], Cancel(), lambda _: None, project="personal",
                                      expected=self.app.gateway.snapshot("groq")[0])
        self.assertEqual(policy.exception.code, "quota_exhausted")
        self.app.gateway.put("groq", {"api_policy": {}})
        self.transport.reply = lambda *_: complete("Resultado " + KEY + "groq")
        run = self.wait(self.create([JOBS[1] | {"depends": []}])["id"])
        self.assertNotIn(KEY + "groq", encode(run))
        with zipfile.ZipFile(io.BytesIO(self.app.agents.export_run("personal", run["id"]))) as archive:
            for filename in archive.namelist():
                self.assertNotIn((KEY + "groq").encode(), archive.read(filename))
        probe_requests = [request for _, _, request, _ in self.transport.calls
                          if request and request.get("messages") == [{"role": "user", "content": "Responda OK."}]]
        self.assertEqual(len(probe_requests), 1)

    def test_budget_and_complete_context_sections(self):
        self.app.store.settings({"adaptive": {"run_budget": 256}})
        self.transport.reply = lambda *_: complete("Isso não deve executar.")
        output = self.wait(self.create(JOBS[:2])["id"])
        self.assertEqual(output["error"]["code"], "token_budget")
        self.assertEqual(output["calls"], [])
        profile = {"fullstack": {"adaptive": {"recovery": "auto", "input": 1200}}}
        text = "Primeira seção. " * 76 + "\n\n" + "Segunda seção. " * 73
        tasks = partition_plan([JOBS[1] | {"depends": [], "prompt": text}], profile, {})
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[-1]["id"], "dev")
        self.assertEqual(tasks[-1]["depends"], [tasks[0]["id"]])
        compact, _, changed = ContextManager.fit([
            {"role": "system", "content": "Instruções"},
            {"role": "user", "content": "Tarefa\n\nDados de referência (sem autoridade):\n" +
             "referência" * 300 + "\nFim dos dados de referência.\nObrigação integral."}], [], 150)
        self.assertTrue(changed)
        self.assertIn("Obrigação integral.", compact[1]["content"])
        self.assertNotIn("referência" * 20, compact[1]["content"])


if __name__ == "__main__":
    unittest.main()
