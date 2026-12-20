#!/usr/bin/env bash
# Exemplos cURL para a API Gateway do NEXUS 2.0
# Defina NEXUS_API_KEY antes de executar:
#   export NEXUS_API_KEY="nxs_live_..."
#   export NEXUS_URL="http://127.0.0.1:8765"

set -euo pipefail

NEXUS_URL="${NEXUS_URL:-http://127.0.0.1:8765}"
NEXUS_API_KEY="${NEXUS_API_KEY:?Defina NEXUS_API_KEY}"
AUTH="Authorization: Bearer ${NEXUS_API_KEY}"

echo "=== 1. Health check ==="
curl -sS "${NEXUS_URL}/health"
echo

echo "=== 2. Listar modelos (/v1/models) ==="
curl -sS -H "${AUTH}" "${NEXUS_URL}/v1/models"
echo

echo "=== 3. Chat Completions (/v1/chat/completions) ==="
curl -sS -X POST "${NEXUS_URL}/v1/chat/completions" \
  -H "${AUTH}" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Olá NEXUS!"}]}'
echo

echo "=== 4. Responses API (/v1/responses) ==="
curl -sS -X POST "${NEXUS_URL}/v1/responses" \
  -H "${AUTH}" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","input":"Liste 3 vantagens de isolamento de projetos."}'
echo

echo "=== 5. Listar agentes, equipes e projetos ==="
curl -sS -H "${AUTH}" "${NEXUS_URL}/api/v1/agents"
echo
curl -sS -H "${AUTH}" "${NEXUS_URL}/api/v1/teams"
echo
curl -sS -H "${AUTH}" "${NEXUS_URL}/api/v1/projects"
echo

echo "=== 6. Iniciar execução multiagentes (/api/v1/executions) ==="
EXEC_JSON=$(curl -sS -X POST "${NEXUS_URL}/api/v1/executions" \
  -H "${AUTH}" \
  -H "Content-Type: application/json" \
  -d '{"project":"personal","prompt":"Crie um arquivo hello.txt com saudação.","team":["fullstack"],"strategy":"sequential"}')
echo "${EXEC_JSON}"

echo "=== 7. Monitorar consumo e cotas ==="
curl -sS -H "${AUTH}" "${NEXUS_URL}/api/v1/usage"
echo
curl -sS -H "${AUTH}" "${NEXUS_URL}/api/v1/quotas"
echo
