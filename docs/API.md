# NEXUS 2.0 — Referência da API Gateway

O **NEXUS API Gateway** disponibiliza uma API própria, independente de provedores externos, com:

1. **Interface compatível com o padrão OpenAI (`/v1/*`)** para integração direta com clientes, bibliotecas e agentes compatíveis.
2. **Interface nativa versionada (`/api/v1/*`)** para orquestração multiagentes, equipes, projetos, artefatos verificados, telemetria de tokens e gestão de cotas.

Especificação formal: [openapi.json](openapi.json) ou em tempo de execução em `GET /api/v1/openapi.json`.

---

## Autenticação (NEXUS API Keys)

- Crie chaves diretamente na interface em **API & Chaves** (`#apikeys`).
- Cada chave usa o formato `nxs_live_<prefixo>_<segredo>` gerado com entropia criptográfica (`secrets`).
- A chave completa é exibida **apenas uma vez** na criação. O banco SQLite armazena somente o verificador `scrypt` com sal aleatório — nunca o segredo em texto puro.
- Envie o cabeçalho:

```http
Authorization: Bearer nxs_live_...
```

- **Segurança**: as chaves do NEXUS **nunca revelam** chaves de Groq, NVIDIA, OpenRouter ou outros provedores cadastrados no cofre.
- Cada chave suporta permissões granulares, projetos autorizados (isolamento estrito), padrões de modelos autorizados, limites de consumo (`rpm`, `daily_requests`, `monthly_requests`, `daily_tokens`, `monthly_tokens`), expiração opcional, rotação atômica e revogação imediata.

---

## Matriz de compatibilidade: OpenAI vs Exclusivo NEXUS

| Recurso | Endpoint | Compatibilidade | Observações |
|---|---|---|---|
| Saúde da instância | `GET /health` | NEXUS nativo | Sem autenticação; retorna versão e status |
| Listar modelos | `GET /v1/models` | **Compatível OpenAI** + metadados `nexus` | IDs no formato `<provedor>/<modelo>`, filtrados pelas permissões da chave |
| Chat Completions | `POST /v1/chat/completions` | **Compatível OpenAI** (JSON + SSE `stream: true`) | Suporta `model: "auto"`, `"<provedor>/<modelo>"`, `response_format`, `max_tokens`; extensão opcional `project` |
| Responses API | `POST /v1/responses` | **Compatível OpenAI** (JSON + SSE `stream: true`) | Suporta `input` (string ou mensagens), `instructions`, `max_output_tokens`; extensão opcional `project` |
| Agentes | `GET /api/v1/agents` | **Exclusivo NEXUS** | Lista perfis e capacidades dos agentes |
| Equipes | `GET /api/v1/teams` | **Exclusivo NEXUS** | Lista equipes (filtro opcional `?project=`) |
| Projetos | `GET /api/v1/projects` | **Exclusivo NEXUS** | Lista apenas os projetos autorizados para a chave |
| Iniciar execução | `POST /api/v1/executions` | **Exclusivo NEXUS** | Dispara execução multiagentes assíncrona com retorno imediato do ID |
| Consultar execução | `GET /api/v1/executions/{id}` | **Exclusivo NEXUS** | Retorna estado, `execution_status`, tarefas, checkpoints, chamadas e artefatos |
| Cancelar execução | `POST /api/v1/executions/{id}/cancel` | **Exclusivo NEXUS** | Interrompe tarefas pendentes e ativas |
| Listar artefatos | `GET /api/v1/executions/{id}/artifacts` | **Exclusivo NEXUS** | Retorna artefatos verificados + `manifesto` com SHA-256 |
| Exportar ZIP | `GET /api/v1/executions/{id}/export` | **Exclusivo NEXUS** | ZIP com arquivos reais, `manifesto.json`, `checkpoints.json` e `execucao.json` |
| Baixar artefato | `GET /api/v1/artifacts/{id}/download` | **Exclusivo NEXUS** | Download individual do arquivo real com redação de segredos |
| Consumo de tokens | `GET /api/v1/usage` | **Exclusivo NEXUS** | Consumo real e estimado separados por provedor, modelo, projeto, agente e chave |
| Cotas e limites | `GET /api/v1/quotas` | **Exclusivo NEXUS** | Separação explícita entre cotas internas do NEXUS e cotas observadas nos provedores |

---

## Acesso local vs Acesso remoto

- **Padrão seguro**: o NEXUS escuta exclusivamente em `127.0.0.1:8765`.
- **Acesso remoto**: somente é habilitado mediante configuração explícita com TLS obrigatório:

```bash
nexus serve --host 0.0.0.0 --port 8765 --allow-remote \
  --tls-cert /caminho/privado/cert.pem \
  --tls-key /caminho/privado/key.pem \
  --cors-origin https://sua-aplicacao.exemplo
```

Sem `--allow-remote` e sem certificado/chave TLS válidos, o NEXUS recusa abrir escuta fora de loopback.

---

## Exemplos de integração (SDK)

- **Python** (stdlib, zero dependências): [nexus_client.py](../sdk/python/nexus_client.py) · [examples.py](../sdk/python/examples.py)
- **JavaScript / Node.js** (ESM, `fetch` nativo): [nexus_client.mjs](../sdk/javascript/nexus_client.mjs) · [examples.mjs](../sdk/javascript/examples.mjs)
- **cURL**: [examples.sh](../sdk/curl/examples.sh)
