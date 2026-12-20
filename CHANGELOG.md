# Changelog — NEXUS 2.0

## [2.3.0] — Final Stable Release (2026-12-20)

### Correções de execução real
- **Consolidação sem truncamento em 4.096 tokens**:
  - Elevado o teto configurável de saída de perfis até 16.384 tokens.
  - Coordenador instruído explicitamente a não reproduzir integralmente códigos/documentos já registrados como artefatos e abastecido com resumos compactados + manifesto de artefatos.
  - Adicionada consolidação incremental automática com continuação costurada (até 2 rodadas adicionais) em caso de `output_truncated`, preservando fallback local enriquecido com lista de artefatos verificados.
- **Arquivos reais e artefatos garantidos**:
  - Workspaces persistentes e isolados em disco (`<data_dir>/workspaces/<projeto>/`) sincronizados atomicamente com SQLite e protegidos contra path traversal e symlinks inseguros (`O_NOFOLLOW`).
  - Quando um agente com permissão de escrita gera blocos de código entregáveis (ex.: HTML completo ou blocos com nome de arquivo) sem acionar `create_file`, o NEXUS grava fisicamente o arquivo, valida SHA-256 em disco e registra o artefato real.
  - Declarações meramente textuais de criação sem escrita real deixam de ser aceitas como evidência e geram evento `artifact_unverified`.
- **Exportação ZIP completa**:
  - Exportações de execução agora incluem `execucao.json`, `manifesto.json` (com hashes SHA-256 e integridade), `checkpoints.json` e todos os arquivos reais em `arquivos/`, com redação automática de segredos e chaves NEXUS.

### Novos módulos e capacidades
- **NEXUS Decision Engine (`nexus2/decision_engine.py`)**:
  - Motor híbrido (local determinístico + modelos externos especializados opcionais).
  - 4 níveis configuráveis: `LOW`, `MEDIUM`, `HIGH`, `EXTRA_HIGH`.
  - Catálogo pesquisado de 20 modelos especializados de decisão (17 candidatos + 3 modelos gratuitos verificados), adaptadores extensíveis (`DecisionAdapter`) e suporte ao endpoint `POST /api/v1/decisions` com fallback para `/api/alpha/decisions` e respeito às primitivas de cada modelo (`choice` vs `noul`).
- **NEXUS Token Engine (`nexus2/token_intelligence.py`)**:
  - Orçamentos hierárquicos por tarefa, agente, execução, equipe e projeto.
  - Compactação seletiva com eliminação de duplicatas e resumos intermediários preservando artefatos.
  - Ledger dedicado (`token_ledger`) registrando separadamente consumo real e consumo estimado.
- **NEXUS Quota Manager (`nexus2/quota_manager.py`)**:
  - Separação clara entre cotas internas do NEXUS e cotas/rate-limits dos provedores, com telemetria de eventos HTTP 429 / `Retry-After`.
- **NEXUS Workspace & Artifact Manager (`nexus2/workspace.py`, `nexus2/artifacts.py`)**:
  - Ferramenta `create_directory`, estrutura em árvore (`/tree`), validadores sintáticos para HTML, CSS, JS, TS, Python, JSON, Markdown, TXT e CSV.
  - Registro de artefatos com agente responsável, versão, histórico de alterações, verificação SHA-256, pré-visualização segura em sandbox na UI e download individual.
- **NEXUS API Keys & API Gateway (`nexus2/api_keys.py`, `nexus2/api_gateway.py`)**:
  - Geração criptográfica (`nxs_live_...`), armazenamento exclusivo por verificador `scrypt` com sal, exibição única, escopos por permissão/projeto/modelo, limites de consumo, expiração, rotação e revogação.
  - Endpoints OpenAI-compatíveis (`/v1/models`, `/v1/chat/completions` com streaming SSE, `/v1/responses`) e nativos versionados (`/health`, `/api/v1/agents`, `/api/v1/teams`, `/api/v1/projects`, `/api/v1/executions`, `/api/v1/executions/{id}`, `/api/v1/executions/{id}/cancel`, `/api/v1/executions/{id}/artifacts`, `/api/v1/executions/{id}/export`, `/api/v1/artifacts/{id}/download`, `/api/v1/usage`, `/api/v1/quotas`, `/api/v1/openapi.json`).
  - Nova tela **API & Chaves** na interface web.
- **NEXUS SDK & Documentação**:
  - Clientes funcionais zero-dependência em Python (`sdk/python/`), JavaScript (`sdk/javascript/`) e cURL (`sdk/curl/`).
  - Especificação OpenAPI 3.1 (`docs/openapi.json`), guias de API, instalação, modelos de decisão e roadmap.
- **Schema SQLite 7**:
  - Migração aditiva automática (schemas 1..6 → 7) com backup pré-migração preservando integralmente todos os dados existentes.

## [2.2.0] — Adaptive Intelligence & Cost Policy
- Políticas globais de custo (`strict_free`, `controlled`, `free`), diagnósticos detalhados de bloqueio, roteamento adaptativo, checkpoints por tarefa, microtestes (`probe.py`) e schema 5 → 6.

## [2.1.0] — NEXUS CORE
- Equipes persistentes, execução paralela/híbrida/sequencial em DAG, Execution Center e schema 4.

## [2.0.0] — Release inicial
- Chat SSE multi-provedor, cofre Fernet, projetos SQLite e interface local acessível.
