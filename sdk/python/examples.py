"""Exemplos funcionais do SDK Python do NEXUS 2.0.

Uso:
    export NEXUS_API_KEY="nxs_live_..."
    export NEXUS_URL="http://127.0.0.1:8765"
    python3 sdk/python/examples.py
"""

import os
from pathlib import Path

from nexus_client import NexusClient


def main():
    api_key = os.environ.get("NEXUS_API_KEY", "")
    base_url = os.environ.get("NEXUS_URL", "http://127.0.0.1:8765")
    if not api_key:
        raise SystemExit("Defina NEXUS_API_KEY com uma chave gerada na aba 'API & Chaves' do NEXUS.")

    client = NexusClient(api_key=api_key, base_url=base_url)

    # 1. Saúde e catálogo de modelos
    print("Health:", client.health())
    models = client.list_models()["data"]
    print(f"Modelos disponíveis ({len(models)}):", [m["id"] for m in models[:5]])

    # 2. Chat Completions (compatível com OpenAI)
    reply = client.chat_completions(
        [{"role": "user", "content": "Explique em duas frases o que é orquestração multiagentes."}],
        model="auto",
    )
    print("Chat:", reply["choices"][0]["message"]["content"])

    # 3. Streaming SSE
    print("Stream:", end=" ", flush=True)
    for chunk in client.chat_completions(
        [{"role": "user", "content": "Conte de 1 a 3."}],
        model="auto",
        stream=True,
    ):
        delta = chunk.get("choices", [{}])[0].get("delta", {}).get("content", "")
        print(delta, end="", flush=True)
    print()

    # 4. Executar equipe / agentes e baixar artefatos
    teams = client.list_teams()["items"]
    if teams:
        run = client.create_execution(
            prompt="Crie um arquivo index.html simples com título NEXUS 2.0.",
            project="personal",
            team_id=teams[0]["id"],
        )
        finished = client.wait_execution(run["id"])
        print("Execução:", finished["id"], "estado:", finished["execution_status"])
        artifacts = client.list_execution_artifacts(finished["id"])["items"]
        for art in artifacts:
            content = client.download_artifact(art["id"])
            Path(art["path"].split("/")[-1]).write_bytes(content)
            print(f"Artefato baixado: {art['path']} ({len(content)} bytes, sha256={art['sha256'][:12]})")

    # 5. Consumo e cotas
    print("Uso (30d):", client.usage(days=30)["totals"])
    print("Cotas internas:", client.quotas()["internal_quotas"]["global_requests"])


if __name__ == "__main__":
    main()
