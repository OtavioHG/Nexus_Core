# NEXUS 2.0 — Limitações Conhecidas e Roadmap de Melhorias Futuras

## Limitações conhecidas (v2.3.0)

1. **Validação sem execução arbitrária de código**: `check_file` e `test_project` realizam validação sintática e estrutural (Python, JSON, HTML, CSS, JS, TS, CSV, MD, TXT) sem executar comandos shell arbitrários, preservando o modelo defensivo de segurança.
2. **Modelos de decisão experimentais**: modelos marcados como `experimental` (ex.: `cloudflare/clef-omni`, `upstage/solar-decide-flash`, `openai/gpt-6-luna-decisions`, `together/tev1-4b-experimental`, `jaredpalmer/kev-4b`) permanecem desabilitados por padrão e exigem disponibilidade ativa no catálogo do provedor e autorização financeira explícita antes do uso.
3. **Execução de chamadas reais em provedores externos**: a validação automatizada desta entrega utiliza mocks determinísticos para falhas HTTP 429, truncamento e fluxos multiagentes para respeitar orçamentos e evitar consumo não autorizado de créditos. Para homologação ao vivo com Groq/NVIDIA/OpenRouter, utilize chaves próprias e verifique os limites configurados em **Política de custos e consumo**.
4. **Estimativa de tokens pré-despacho**: a reserva prévia utiliza estimativa conservadora baseada em bytes UTF-8; provedores com raciocínio interno oculto podem reportar consumo real superior ao estimado (ambos são registrados separadamente em `token_ledger`).
5. **Acesso remoto**: desabilitado por padrão (`127.0.0.1`). Quando ativado com `--allow-remote`, exige TLS (`--tls-cert` / `--tls-key`). Para ambientes corporativos multi-usuário, recomenda-se um reverse proxy com mTLS/WAF à frente.

---

## Roadmap incremental pós-v2.3.0

### v2.4 — Observabilidade avançada e Webhooks
- Webhooks assinados (HMAC) para notificação de conclusão/falha de execuções assíncronas via API.
- Exportação de métricas no formato OpenTelemetry / Prometheus.
- Painel gráfico de latência e custo histórico por modelo e equipe.

### v2.5 — Execução em Sandbox Isolada (Opt-in)
- Runner opcional em contêiner/namespace isolado sem rede para execução controlada de suítes de testes (`pytest`, `node --test`) mediante aprovação explícita por projeto.
- Diff visual interativo no Artifact Manager comparando versões do histórico de alterações.

### v2.6 — Novos Adaptadores e Integrações Universais
- Adaptadores nativos adicionais para modelos de decisão hospedados localmente (ex.: Ollama/vLLM structured classification).
- Suporte a tool-calling pass-through completo em `POST /v1/chat/completions` e clientes MCP (Model Context Protocol) com governança por projeto.
- Suporte a arquivos binários limitados (imagens geradas, PDFs) no Workspace e Artifact Manager.
