"""Opt-in provider discovery and inference on independently protected routes."""

import argparse
import json
import os
import socket
import tempfile

from nexus2.app import App
from nexus2.core import Problem, Store

KEYS = {"openrouter": ("OPENROUTER_API_KEY",), "groq": ("GROQ_API_KEY",),
        "nvidia": ("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"), "deepseek": ("DEEPSEEK_API_KEY",)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=[*KEYS, "ollama", "lmstudio"], default="openrouter")
    parser.add_argument("--model", help="Identificador exato do modelo")
    parser.add_argument("--infer", action="store_true", help="Testar inferência numa rota protegida ou local")
    settings = parser.parse_args()
    names = KEYS.get(settings.provider, ())
    secret = next((os.environ[key] for key in names if os.environ.get(key)), None)
    if names and not secret:
        print(json.dumps({"status": "BLOCKED", "reason": "Credencial indisponível", "environment": names}))
        return 2
    try:
        with socket.socket():
            pass
    except OSError:
        print(json.dumps({"status": "BLOCKED", "reason": "O ambiente restringe sockets de rede."}))
        return 2
    with tempfile.TemporaryDirectory() as folder:
        app = App(Store(folder))
        try:
            data = {"blocked": True, "api_policy": {"probe": settings.infer}}
            if secret:
                data["secret"] = secret
            app.gateway.put(settings.provider, data)
            evidence = app.gateway.refresh(settings.provider).result(70)
            if evidence["status"] != "catalog_ok":
                blocked = evidence["status"] in {"dns", "connection", "timeout"}
                print(json.dumps({"status": "BLOCKED" if blocked else "FAIL", "phase": "metadata", "code": evidence["status"]}))
                return 2 if blocked else 1
            print(json.dumps({"status": "LIVE VERIFIED", "phase": "metadata", "models": evidence["count"]}))
            if not settings.infer:
                return 0
            candidates = [row for row in app.gateway.model_list(settings.provider, active=True)
                          if row["operations"].get("probe", {}).get("allowed") and
                          (not settings.model or settings.model == row["id"])]
            if not candidates:
                print(json.dumps({"status": "BLOCKED", "phase": "inference", "reason": "Sem rota protegida elegível."}))
                return 2
            model = candidates[0]["id"]
            result = app.probe.run("personal", settings.provider, model, {"infer": True})
            print(json.dumps({"status": result["result"], "phase": "inference", "provider": settings.provider,
                              "model": model, "http_status": result.get("upstream_status"),
                              "latency_ms": result.get("latency_ms"), "authentication": result.get("authentication"),
                              "usage": result.get("usage"), "verified_cost": result.get("verified_cost"),
                              "streamed": result.get("response_streamed"), "reason": result.get("reason")}))
            return {"PASS": 0, "FAIL": 1}.get(result["result"], 2)
        except Problem as error:
            print(json.dumps({"status": "FAIL", "code": error.code, "http_status": error.status}))
            return 1
        finally:
            app.close()


if __name__ == "__main__":
    raise SystemExit(main())
