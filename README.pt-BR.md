<img src="docs/assets/nexus-mark.svg" width="80" height="80" alt="NEXUS Core">

# NEXUS

**Orquestração de inteligência artificial · v2.3.0**

[English](README.md) · [Referência da API](docs/API.md) · [Changelog](CHANGELOG.md)

Plataforma de código aberto para orquestração de IA com execução multiagentes, roteamento adaptativo de modelos, gerenciamento de tokens, workspaces isolados, geração de artefatos e gateway unificado. Executa localmente com backend Python, SQLite e interface web.

## Arquitetura

```mermaid
flowchart TD
  UI[Interface web] --> Core[NEXUS Core]
  SDK[SDK Python e JavaScript] --> API[API Gateway autenticado]
  API --> Core
  Core --> Agents[Motor de agentes e equipes]
  Agents --> Decision[Decision Engine híbrido]
  Decision --> Router[Roteador de modelos]
  Agents --> Token[Token Engine]
  Router --> Quota[Quota Manager e política financeira]
  Quota --> Providers[Provedores configurados]
  Agents --> Workspace[Workspace por projeto]
  Workspace --> Artifacts[Artifact Manager]
  Core --> Storage[(SQLite e cofre criptografado)]
  Artifacts --> Files[Arquivos e exportação ZIP]
```

| Módulo | Função |
| --- | --- |
| Core | SQLite schema 7, migrações, cofre criptografado e política financeira |
| Agent Engine | Execução sequencial, paralela e híbrida em DAG, checkpoints e recuperação |
| Decision Engine | Decisão determinística local e modelos especializados opcionais em quatro níveis |
| Token Engine | Orçamentos hierárquicos, compactação seletiva e consumo estimado e reportado |
| Quota Manager | Cotas internas e observadas, HTTP 429, cooldown e fallback autorizado |
| Workspace | Arquivos persistentes e isolados por projeto com validação estrutural |
| Artifact Manager | SHA-256, histórico de versões, prévia, downloads e exportação ZIP |
| API Gateway | Chaves Bearer revogáveis e com escopo, API nativa e endpoints compatíveis com OpenAI |
| SDK | Clientes Python e JavaScript e exemplos cURL |

## Instalação e configuração

Requisitos: Python 3.11–3.14, SQLite e navegador. Node.js 22+ para desenvolvimento JavaScript e testes da interface.

```bash
git clone https://github.com/OtavioHG/Nexus_Core.git
cd Nexus_Core
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m nexus2 doctor
python -m nexus2 serve
```

Abra http://127.0.0.1:8765. Configure o provedor e modelo na interface, revise a política financeira e crie uma chave em **API & Chaves**. Para escolher o diretório de dados use `--data /caminho/dados` antes do comando. Consulte [instalação, atualização e backup](docs/INSTALACAO.md).

## API e SDK

```bash
curl http://127.0.0.1:8765/health
curl -H "Authorization: Bearer $NEXUS_API_KEY" http://127.0.0.1:8765/v1/models
```

Defina a variável `NEXUS_API_KEY` com a chave criada na interface. Os exemplos dos SDKs também aceitam `NEXUS_URL`.

```python
import os
from sdk.python.nexus_client import NexusClient
client = NexusClient(api_key=os.environ["NEXUS_API_KEY"])
print(client.list_models())
```

```javascript
import { NexusClient } from "./sdk/javascript/nexus_client.mjs";
const client = new NexusClient({ apiKey: process.env.NEXUS_API_KEY });
console.log(await client.listModels());
```

A API oferece subconjuntos documentados de Models, Chat Completions e Responses do padrão OpenAI, incluindo SSE. A API nativa disponibiliza projetos, equipes, execuções, artefatos, consumo e cotas. Consulte [API](docs/API.md), [OpenAPI](docs/openapi.json) e [SDK](sdk/). Inferência requer provedor configurado e pode gerar cobranças.

## Segurança e contribuição

A aplicação usa loopback por padrão e exige TLS para acesso remoto explícito. As chaves da API têm verificadores scrypt com sal, permissões e revogação. Os workspaces protegem limites de caminhos e symlinks. Mantenha credenciais, bancos, backups e logs privados. Consulte [segurança](SECURITY.md), [documentação técnica](docs/SEGURANCA.md) e [contribuição](CONTRIBUTING.md).

```bash
python -m unittest discover -v
node --check nexus2/web/app.js
node tests/sdk.mjs
npm install --no-save jsdom@26.1.0 axe-core@4.10.3 playwright@1.65.1
NEXUS_AXE=axe-core node tests/frontend.mjs
npx playwright install chromium
node tests/frontend.mjs --browser
```

Os testes automatizados utilizam respostas controladas de provedores. Veja [validação](docs/RELEASE-VALIDATION.md).

## Roadmap e limitações

O roteiro inclui webhooks, observabilidade, runner isolado opcional, comparação de artefatos e novas integrações. A validação de arquivos é sintática e estrutural. Disponibilidade, custos e compatibilidade ao vivo dependem dos provedores. Consulte [roadmap](docs/ROADMAP.md).

## Licença

O NEXUS é licenciado sob a [Apache-2.0](LICENSE).
