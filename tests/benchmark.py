"""Reproducible local benchmark. Provider transport is a fixture."""

import argparse
import json
import math
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nexus2.app import App
from nexus2.core import Store
from tests.fixtures import FixtureTransport, HTTPHarness, KEY, complete, parse


def timed(operation):
    start = time.perf_counter()
    value = operation()
    return (time.perf_counter() - start) * 1000, value


def stats(values):
    values = sorted(values)

    def quantile(level):
        return round(values[max(0, math.ceil(level * len(values)) - 1)], 3)

    return {"n": len(values), "p50_ms": quantile(.5), "p95_ms": quantile(.95), "max_ms": quantile(1)}


def peak_mib():
    try:
        import resource
    except ImportError:
        return None
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(value / (1024 ** 2 if sys.platform == "darwin" else 1024), 2)


def current_mib():
    path = Path("/proc/self/status")
    if path.exists():
        for line in path.read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 2)
    return None


def agent_run(app, parallel, delay, count=8):
    app.store.settings({"parallel": parallel})
    jobs = [{"id": f"task-{i}", "agent": "analyst", "prompt": f"Uma tarefa {i}"} for i in range(count)]
    run = app.agents.create("personal", {"prompt": "Benchmark de agentes", "tasks": jobs})
    for _ in range(3000):
        result = app.agents.get("personal", run["id"])
        if result["state"] == "done":
            return len(result["tasks"]), delay
        if result["state"] == "failed":
            raise RuntimeError(result["error"])
        time.sleep(.002)
    raise RuntimeError("Execução de benchmark não terminou.")


def bench(samples):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        start = []
        for i in range(10):
            elapsed, check = timed(lambda: subprocess.run(
                [sys.executable, "-m", "nexus2", "--data", str(root / f"cold-{i}"), "doctor"],
                capture_output=True, text=True, check=True))
            start.append(elapsed)
        fixture = FixtureTransport()
        startup, app = timed(lambda: App(Store(root / "run"), fixture))
        try:
            app.gateway.put("openrouter", {"secret": KEY})
            app.gateway.refresh("openrouter").result(3)
            http = HTTPHarness(app)
            idle = current_mib()
            api, generate = [], []
            prefix = "/api/projects/personal/chats"

            def generation(_):
                status, chat = parse(http.request("POST", prefix, {}))
                assert status == 200
                status, _, body = http.request("POST", prefix + "/" + chat["id"] + "/generate", {"text": "Benchmark"})
                assert status == 200 and b'"status":"done"' in body

            for i in range(samples):
                elapsed, response = timed(lambda: http.request("GET", "/api/models"))
                assert response[0] == 200
                api.append(elapsed)
                elapsed, _ = timed(lambda: generation(i))
                generate.append(elapsed)
            with ThreadPoolExecutor(max_workers=8) as pool:
                elapsed, _ = timed(lambda: list(pool.map(generation, range(samples))))
            concurrent = {"jobs": samples, "workers": 8, "wall_ms": round(elapsed, 3),
                          "requests_per_second": round(samples / (elapsed / 1000), 1)}

            artificial = .025

            def response(provider, payload, cancel):
                cancel.event.wait(artificial)
                cancel.check()
                return complete("Resultado do teste.")

            fixture.reply = response
            work = {}
            for parallel in (1, 4, 8):
                cases = [timed(lambda: agent_run(app, parallel, artificial))[0] for _ in range(5)]
                work[str(parallel)] = stats(cases)
            return {
                "mode": "SIMULATED_PROVIDER",
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "system": platform.system(),
                "arch": platform.machine(),
                "cold_process_doctor": stats(start),
                "app_initialization_ms": round(startup, 3),
                "idle_rss_mib_linux": idle,
                "peak_rss_mib": peak_mib(),
                "catalog_handler": stats(api),
                "create_chat_and_generate_sse": stats(generate),
                "concurrent_chat": concurrent,
                "agent_runs": {"independent_tasks": 8, "consolidation_tasks": 1, "fixture_ms_per_call": artificial * 1000,
                               "results_by_parallelism": work},
            }
        finally:
            app.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=100)
    options = parser.parse_args()
    if options.samples < 1:
        parser.error("Informe ao menos uma amostra.")
    print(json.dumps(bench(options.samples), indent=2))
