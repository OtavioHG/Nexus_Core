<img src="docs/assets/nexus-mark.svg" width="80" height="80" alt="NEXUS Core">

# NEXUS

**AI orchestration · v2.3.0**

[Português (Brasil)](README.pt-BR.md) · [API reference](docs/API.md) · [Changelog](CHANGELOG.md)

NEXUS is an open-source AI orchestration platform featuring multi-agent execution, adaptive model routing, intelligent token management, secure workspaces, artifact generation, and a unified API gateway. It runs locally with a Python backend, SQLite persistence and a browser interface.

## Architecture

```mermaid
flowchart TD
  UI[Web interface] --> Core[NEXUS Core]
  SDK[Python / JavaScript SDK] --> API[Authenticated API Gateway]
  API --> Core
  Core --> Agents[Agent Engine / Teams]
  Agents --> Decision[Hybrid Decision Engine]
  Decision --> Router[Model router]
  Agents --> Token[Token Engine]
  Router --> Quota[Quota Manager / cost policy]
  Quota --> Providers[Configured model providers]
  Agents --> Workspace[Project Workspace]
  Workspace --> Artifacts[Artifact Manager]
  Core --> Storage[(SQLite and encrypted vault)]
  Artifacts --> Files[Files and ZIP exports]
```

| Module | Function |
| --- | --- |
| Core | SQLite schema 7, migrations, encrypted credential vault and financial policy |
| Agent Engine | Sequential, parallel and hybrid DAG execution, checkpoints and recovery |
| Decision Engine | Deterministic local decisions and optional specialized models with four decision levels |
| Token Engine | Hierarchical budgets, selective context compaction and separate estimated/reported usage |
| Quota Manager | Internal limits, observed provider limits, HTTP 429 cooldown and authorized fallback |
| Workspace | Persistent project-specific files and structural validation |
| Artifact Manager | SHA-256 verification, version history, preview, downloads and ZIP manifests |
| API Gateway | Revocable scoped Bearer keys, native API and documented OpenAI-compatible endpoints |
| SDK | Python standard-library client, JavaScript ESM client and cURL examples |

## Quick start

Requirements: Python 3.11–3.14, SQLite and a supported browser. Node.js 22+ is used for JavaScript development and interface tests.

```bash
git clone https://github.com/OtavioHG/Nexus_Core.git
cd Nexus_Core
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m nexus2 doctor
python -m nexus2 serve
```

Open http://127.0.0.1:8765. Configure a provider and model in the interface, review the cost policy, and create a scoped NEXUS key under **API & Chaves**. Provider credentials are stored in the local vault. For a dedicated data directory, pass `--data /path/to/data` before the command. See the [installation guide](docs/INSTALACAO.md) for updates, backups and Windows instructions.

## API and SDK

Health checks require no provider credentials.

```bash
curl http://127.0.0.1:8765/health
curl -H "Authorization: Bearer $NEXUS_API_KEY" http://127.0.0.1:8765/v1/models
```

Set `NEXUS_API_KEY` to a key created in the interface. The SDKs also accept `NEXUS_URL` in their examples.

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

The API supports documented subsets of OpenAI Models, Chat Completions and Responses, including SSE streaming. Native endpoints expose projects, teams, executions, artifacts, usage and quotas. See the [API guide](docs/API.md), [OpenAPI specification](docs/openapi.json) and [SDK](sdk/). Inference requires a configured provider and may consume quota or incur charges.

## Security and development

The server binds to loopback by default. Remote access requires explicit TLS configuration. API keys use salted scrypt verifiers, scoped permissions and revocation. Project workspaces enforce path boundaries and protect against unsafe symlinks. Keep credentials, data directories, backups and logs private. See [security](SECURITY.md) and [technical security notes](docs/SEGURANCA.md).

```bash
python -m unittest discover -v
node --check nexus2/web/app.js
node tests/sdk.mjs
npm install --no-save jsdom@26.1.0 axe-core@4.10.3 playwright@1.65.1
NEXUS_AXE=axe-core node tests/frontend.mjs
npx playwright install chromium
node tests/frontend.mjs --browser
```

Automated tests use controlled provider responses. Live provider tests are optional and require explicit configuration. See [contributing](CONTRIBUTING.md) and [validation](docs/RELEASE-VALIDATION.md).

## Roadmap and limitations

Planned incremental work includes webhooks and observability, an optional isolated runner, artifact diffs and additional integrations. File validation currently checks syntax and structure. Provider availability, actual costs and live compatibility depend on external services. See [roadmap](docs/ROADMAP.md).

## License

NEXUS is licensed under [Apache-2.0](LICENSE). See [contribution guidelines](CONTRIBUTING.md).
