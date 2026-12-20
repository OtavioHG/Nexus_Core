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

from nexus2.agents import graph
from nexus2.app import App
from nexus2.core import Cancel, Problem, Store, encode
from nexus2.gateway import upstream
from tests.fixtures import FixtureTransport, HTTPHarness, KEY, chunk, complete, grant_free_quota, parse, sse

SNAKE = Path(__file__).parent / "fixtures_core" / "snake"
GPT = "openai/gpt-oss-120b"
QWEN = "qwen/qwen3-32b"
NEMOTRON = "nvidia/nemotron-test"


def route(provider, model):
    return {"mode": "manual", "provider": provider, "model": model}


def tools(*items):
    calls = [{"index": index, "id": f"call_{index}", "function": {"name": name, "arguments": encode(args)}}
             for index, (name, args) in enumerate(items)]
    return sse(chunk(None, tool_calls=calls), {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}, "[DONE]")


class CoreTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.transport = FixtureTransport()
        self.transport.metadata = {
            "groq": {"data": [{"id": GPT}, {"id": QWEN, "supported_parameters": ["tools"]}]},
            "nvidia": {"data": [{"id": NEMOTRON, "supported_parameters": ["tools"]}]},
        }
        self.app = App(Store(self.root / "store"), self.transport)
        self.addCleanup(self.app.close)
        self.http = HTTPHarness(self.app)
        for provider, models in (("groq", [GPT, QWEN]), ("nvidia", [NEMOTRON])):
            self.app.gateway.put(provider, {"secret": KEY + provider, "blocked": True})
            self.assertEqual(self.app.gateway.refresh(provider).result(4)["status"], "catalog_ok")
            grant_free_quota(self.app.store, provider, models)

    def call(self, method, endpoint, data=None):
        code, value = parse(self.http.request(method, "/api" + endpoint, data))
        self.assertEqual(code, 200, value)
        return value

    def team(self, strategy="auto", members=None):
        return self.call("POST", "/teams", {"label": "Entrega Python", "objective": "Implementar, revisar e validar.",
            "strategy": strategy, "members": members or [
                {"agent": "coordinator", "route": route("groq", GPT)},
                {"agent": "architect", "route": route("groq", QWEN)},
                {"agent": "fullstack", "route": route("nvidia", NEMOTRON)},
                {"agent": "reviewer", "route": route("groq", GPT)},
                {"agent": "tester", "route": route("groq", QWEN)},
            ]})

    def wait(self, project, key, condition=None):
        condition = condition or (lambda run: run["state"] in {"failed", "done"})
        for _ in range(400):
            run = self.app.agents.get(project, key)
            if condition(run):
                return run
            time.sleep(.015)
        self.fail("Tempo excedido. " + repr(run))

    def test_snake_wrapped_plan_mixed_provider_acceptance(self):
        final_source = (SNAKE / "snake.py").read_text()
        initial_source = final_source.replace("proposal != (-dx, -dy)", "proposal != (dx, dy)")
        parallel = threading.Barrier(2)
        hits = []
        plan = [
            {"id": "arch", "agent": "architect", "prompt": "Desenhe a arquitetura"},
            {"id": "case", "agent": "tester", "prompt": "Prepare casos"},
            {"id": "dev", "agent": "fullstack", "prompt": "Implemente jogo", "depends": ["arch", "case"]},
            {"id": "review", "agent": "reviewer", "prompt": "Revise código", "depends": ["dev"]},
            {"id": "fix", "agent": "fullstack", "prompt": "Corrija a reversão", "depends": ["review"]},
            {"id": "tests", "agent": "tester", "prompt": "Valide a entrega", "depends": ["fix", "case"]},
        ]

        def reply(provider, payload, _):
            text = payload["messages"][1]["content"]
            stage = text.split("Tarefa atual:\n", 1)[1].splitlines()[0]
            tool_data = [json.loads(item["content"].split(": ", 1)[1]) for item in payload["messages"] if item["role"] == "tool"]
            hits.append((stage, provider["id"], payload["model"]))
            if stage == "Planejar a execução.":
                return complete("Segue o plano:\n```json\n" + encode({"tasks": plan}) + "\n```\nVamos seguir essas etapas.")
            if stage in {"Desenhe a arquitetura", "Prepare casos"}:
                parallel.wait(timeout=3)
                return complete("Game.step recebe direção e Tk desenha a grade." if stage == "Desenhe a arquitetura"
                                else "Cobrir colisão, crescimento, reversão e passagem pela cauda.")
            if stage == "Implemente jogo":
                self.assertIn("Tk desenha a grade", text)
                self.assertIn("passagem pela cauda", text)
                if not tool_data:
                    return tools(("create_file", {"path": "snake.py", "content": initial_source}),
                                 ("create_file", {"path": "README.md", "content": (SNAKE / "README.md").read_text()}))
                self.assertEqual([item["path"] for item in tool_data], ["snake.py", "README.md"])
                return complete("Implementação em snake.py. Revisar a proteção contra reversão.")
            if stage == "Revise código":
                self.assertIn("snake.py", text)
                return complete("O arquivo permite reversão imediata. Compare a proposta com (-dx, -dy).")
            if stage == "Corrija a reversão":
                self.assertIn("permite reversão imediata", text)
                if not tool_data:
                    return tools(("read_file", {"path": "snake.py"}))
                if len(tool_data) == 1:
                    self.assertIn("proposal != (dx, dy)", tool_data[0]["content"])
                    return tools(("update_file", {"path": "snake.py", "content": final_source,
                                                  "revision": tool_data[0]["updated"]}))
                return complete("Reversão corrigida em snake.py.")
            if stage == "Valide a entrega":
                self.assertIn("Reversão corrigida", text)
                if not tool_data:
                    return tools(("create_file", {"path": "test_snake.py", "content": (SNAKE / "test_snake.py").read_text()}),
                                 ("test_project", {}))
                self.assertEqual(tool_data[1]["mode"], "syntax")
                self.assertEqual(tool_data[1]["checked"], 2)
                self.assertTrue(all(check["status"] == "valid" for check in tool_data[1]["checks"]))
                return complete("Sintaxe Python validada. Testes funcionais incluídos para execução externa.")
            self.assertIn("Reversão corrigida", text)
            self.assertIn("Sintaxe Python validada", text)
            return complete("Jogo entregue com fonte, instruções e testes.")

        self.transport.reply = reply
        project = self.call("POST", "/projects", {"label": "Cobrinha"})["id"]
        self.call("POST", f"/projects/{project}", {"tools": ["list_files", "read_file", "create_file", "update_file", "test_project"]})
        team = self.team()
        self.assertFalse(self.call("GET", "/runs"))
        self.call("POST", "/teams/" + team["id"], {"action": "attach", "project": project})
        self.assertEqual(self.call("GET", f"/teams?project={project}")[0]["id"], team["id"])
        run = self.call("POST", f"/projects/{project}/runs", {"team_id": team["id"], "prompt": "Crie o jogo da cobrinha em Python"})
        self.call("POST", "/teams/" + team["id"], {"label": "Equipe atualizada", "revision": team["updated"]})
        result = self.wait(project, run["id"])
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(result["team"]["label"], team["label"])
        self.assertEqual(result["result"], "Jogo entregue com fonte, instruções e testes.")
        self.assertEqual(sum(stage == "Planejar a execução." for stage, *_ in hits), 1)
        self.assertEqual({(provider, model) for _, provider, model in hits}, {("groq", GPT), ("groq", QWEN), ("nvidia", NEMOTRON)})
        self.assertSetEqual({task["state"] for task in result["tasks"]}, {"done"})
        self.assertTrue(any(event["tool"] == "update_file" for event in result["events"]))
        status, _, delivery = self.http.request("GET", f"/api/projects/{project}/runs/{run['id']}/export")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(delivery)) as archive:
            self.assertIn("arquivos/snake.py", archive.namelist())
            self.assertEqual(json.loads(archive.read("execucao.json"))["state"], "done")
        package = self.http.request("GET", f"/api/projects/{project}/export")[2]
        output = self.root / "game"
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            self.assertEqual(set(archive.namelist()), {"snake.py", "test_snake.py", "README.md"})
            self.assertEqual(archive.read("snake.py").decode(), final_source)
            archive.extractall(output)
        test = subprocess.run([sys.executable, "-m", "unittest", "-v", "test_snake"], cwd=output,
                              capture_output=True, timeout=10)
        self.assertEqual(test.returncode, 0, test.stderr)
        if export := os.environ.get("NEXUS_SNAKE_OUTPUT"):
            Path(export).write_bytes(package)

    def test_corrupt_plan_is_repaired_or_replaced_once(self):
        team = self.team()
        attempts = []
        invalid = {"tasks": [{"id": "a", "agent": "architect", "prompt": "Trabalho", "depends": ["a"]}]}

        def reply(provider, payload, _):
            if "Retorne apenas JSON" in payload["messages"][1]["content"]:
                attempts.append(payload["model"])
                return complete(encode(invalid)) if len(attempts) == 1 else complete("Continuo sem JSON.")
            return complete("Checkpoint útil.")
        self.transport.reply = reply
        run = self.app.agents.create("personal", {"team_id": team["id"], "prompt": "Plano alternativo", "standalone": True})
        result = self.wait("personal", run["id"])
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(attempts, [GPT, GPT])
        self.assertTrue(result["standalone"])
        self.assertTrue(any(event["tool"] == "planner_fallback" for event in result["events"]))
        self.assertTrue(all(task["state"] == "done" for task in result["tasks"]))

    def test_independent_models_continue_when_coordinator_is_unavailable(self):
        team = self.team("auto", [{"agent": "coordinator", "route": route("groq", "absent-model")},
                                  {"agent": "fullstack", "route": route("nvidia", NEMOTRON)}])
        run = self.app.agents.create("personal", {"team_id": team["id"], "prompt": "Continue sem coordenador remoto"})
        result = self.wait("personal", run["id"])
        self.assertEqual(result["state"], "done", result)
        self.assertIn("Resultados reunidos", result["result"])
        self.assertEqual({event["tool"] for event in result["events"]}, {"planner_fallback", "consolidation_fallback"})
        self.assertEqual([call[0] for call in self.transport.calls if call[2] is not None], ["nvidia"])

    def test_strategies_and_selective_checkpoint_retry(self):
        for strategy in ("sequential", "parallel", "hybrid"):
            with self.subTest(strategy=strategy):
                team = self.team(strategy)
                run = self.app.agents.create("personal", {"team_id": team["id"], "prompt": "Planejamento determinístico"})
                result = self.wait("personal", run["id"])
                self.assertEqual(result["state"], "done")
                tasks = [task["spec"] for task in result["tasks"] if task["id"] != "final"]
                deps = {task["agent"]: task["depends"] for task in tasks}
                if strategy == "sequential":
                    self.assertEqual([len(task["depends"]) for task in tasks], [0, 1, 1, 1])
                elif strategy == "parallel":
                    self.assertFalse(any(task["depends"] for task in tasks))
                else:
                    self.assertEqual(deps["reviewer"], deps["tester"])
                    self.assertTrue(deps["fullstack"])

        finished = threading.Event()
        calls = []

        def reply(_, payload, cancel):
            text = payload["messages"][1]["content"]
            if "Independente" in text:
                calls.append("independent")
                finished.wait(2)
                cancel.check()
            elif "Sujeito a falha" in text:
                calls.append("failure")
                if calls.count("failure") == 1:
                    finished.set()
                    raise upstream(503)
            return complete("Checkpoint")
        self.transport.reply = reply
        jobs = [{"id": "a", "agent": "architect", "prompt": "Independente"},
                {"id": "b", "agent": "fullstack", "prompt": "Sujeito a falha"},
                {"id": "c", "agent": "reviewer", "prompt": "Dependente", "depends": ["b"]}]
        run = self.app.agents.create("personal", {"team_id": self.team()["id"], "prompt": "Falha isolada", "tasks": jobs})
        result = self.wait("personal", run["id"])
        self.assertEqual({task["id"]: task["state"] for task in result["tasks"]},
                         {"a": "done", "b": "failed", "c": "blocked", "final": "blocked"})
        self.call("POST", f"/projects/personal/runs/{run['id']}/tasks/b", {"action": "retry"})
        result = self.wait("personal", run["id"])
        self.assertEqual(result["state"], "done")
        self.assertEqual(calls.count("independent"), 1)
        self.assertEqual(calls.count("failure"), 2)

    def test_pause_and_visual_work_is_persistent(self):
        release, started = threading.Event(), threading.Event()
        def reply(_, payload, cancel):
            if "entregue sua parte" in payload["messages"][1]["content"].lower():
                started.set()
                release.wait(3)
                cancel.check()
            return complete("Resultado persistente.")
        self.transport.reply = reply
        team = self.team("sequential")
        run = self.app.agents.create("personal", {"team_id": team["id"], "prompt": "Pausa cooperativa"})
        self.assertTrue(started.wait(2))
        self.app.agents.control("personal", run["id"], "pause")
        release.set()
        result = self.wait("personal", run["id"], lambda run: run["tasks"][0]["state"] == "done")
        self.assertEqual(result["state"], "paused")
        self.assertEqual(result["tasks"][1]["attempts"], 0)
        self.app.agents.control("personal", run["id"], "resume")
        self.assertEqual(self.wait("personal", run["id"])["state"], "done")
        self.assertEqual(open_snapshot(self.app.store.root, team["id"], run["id"]), ("Entrega Python", "done"))

    def test_toolless_artifact_is_atomic_and_permissions_checked(self):
        team = self.team("parallel", [{"agent": "fullstack", "route": route("groq", GPT)}])
        content = "print('snake')\n"

        def reply(_, payload, _cancel):
            if "Consolide os resultados" in payload["messages"][1]["content"]:
                return complete("Resultado consolidado")
            self.assertNotIn("tools", payload)
            return complete("```nexus-files\n" + encode({"files": [{"path": "snake.py", "content": content}]}) + "\n```")
        self.transport.reply = reply
        run = self.app.agents.create("personal", {"team_id": team["id"], "prompt": "Crie snake.py"})
        self.assertEqual(self.wait("personal", run["id"])["state"], "done")
        self.assertEqual(self.app.workspace.read("personal", "snake.py")["content"], content)
        with self.assertRaises(Problem):
            self.app.workspace.create_batch("personal", [{"path": "valid.py", "content": "pass"},
                {"path": "snake.py", "content": "conflict"}], ["create_file"], Cancel())
        self.assertEqual([item["path"] for item in self.app.workspace.files("personal")], ["snake.py"])

    def test_team_import_preserves_custom_profiles_and_local_conflicts(self):
        self.call("POST", "/agents/custom-dev", {"label": "Python", "instructions": "Implemente o projeto.",
                  "specialization": "Desenvolvimento", "tools": ["create_file"], "route": route("groq", QWEN)})
        team = self.team("hybrid", [{"agent": "custom-dev", "responsibility": "Entregar documentação e código"}])
        payload = self.call("GET", "/teams/" + team["id"] + "/export")
        duplicate = self.call("POST", "/teams/import", payload)
        self.assertNotEqual(duplicate["id"], team["id"])
        self.assertEqual(duplicate["members"][1]["agent"], "custom-dev")
        self.call("POST", "/agents/custom-dev", {"label": "Perfil local", "instructions": "Trabalho local."})
        restored = self.call("POST", "/teams/import", payload)
        self.assertNotEqual(restored["members"][1]["agent"], "custom-dev")
        self.assertEqual(restored["members"][1]["profile"]["route"], route("groq", QWEN))
        self.assertEqual(self.app.agents.catalog()["custom-dev"]["label"], "Perfil local")

    def test_plan_graph_rejects_cycles(self):
        with self.assertRaises(Problem):
            graph([{"id": "a", "agent": "architect", "prompt": "Ciclo", "depends": ["a"]}], {"architect"})


def open_snapshot(root, team, run):
    app = App(Store(root), FixtureTransport(), background=False)
    try:
        return app.agents.teams.get(team)["label"], app.agents.get("personal", run)["state"]
    finally:
        app.close()


if __name__ == "__main__":
    unittest.main()
