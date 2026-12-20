# Revisão do legado e das referências

As referências abaixo registram ideias arquiteturais consideradas durante o desenvolvimento.

| Causa no legado | Efeito observado no código e nas evidências | Decisão na nova versão |
|---|---|---|
| Autorização financeira repartida entre `finance.py`, `guard.py`, reserva, transporte e consentimento manual | A rota Groq constava do catálogo autenticado, mas nenhuma inferência passava no modo de custo zero sem prova de plano. A interface e o caminho manual acrescentavam etapas de autorização | Preferência independente por provedor e política compartilhada. Evidência de custo é exigida quando a proteção estiver ativa |
| Catálogo de fontes, inventário operacional e testes separados | Indicadores distintos pareciam representar a mesma disponibilidade. Relatórios anteriores registraram desativação em massa por sincronização parcial ou vazia | Inventário de rotas por provedor com origem, disponibilidade, idade e motivo de bloqueio. Publicação por revisão e preservação em caso de falha |
| Normalização abrangente de fornecedores compatíveis | Alguns IDs visíveis representavam áudio, embeddings, moderação ou operações diferentes de chat | Usar capacidades declaradas, filtrar modalidades reconhecidas e permitir ajuste por ID |
| Fluxo de agentes em `agents.py` com um especialista local e possível revisor | As etapas rodavam sequencialmente, exigiam autorização local e não registravam um grafo recuperável | Fila e DAG persistidos, execução paralela, perfis, checkpoints, contexto de dependências e consolidação |
| Desenvolvimento em rodadas com diagnósticos e políticas sobrepostos | Relatórios anteriores distinguem simulações, inferência local e bloqueios reais. O sucesso de metadados tinha alcance diferente do sucesso de inferência | Testes distinguem código real, fornecedor simulado, interface DOM e homologação externa |
| Causa do incidente histórico de login | Os arquivos anteriores documentam correções locais e evidência insuficiente para atribuir a origem do incidente | Sessão local com token, bloqueio de origem e armazenamento independente |


## Os 17 itens originais

O inventário histórico registra licenças e ideias analisadas nas referências abaixo.

| Referência | Licença e maturidade observada | Ideia considerada e decisão |
|---|---|---|
| `free_llm_api-main` | MIT na auditoria, TypeScript com testes | Classificação de erros e interpretação de `Retry-After` como funções distintas. [Repositório](https://github.com/makerjoe/free_llm_api) |
| `9router-master` | MIT na auditoria, projeto Next.js com ampla suíte | Separar preâmbulo SSE da saída utilizável. Evitar troca de rota após iniciar a resposta. [Repositório](https://github.com/decolua/9router) |
| `bla-main` | MIT na raiz, testes de limites | Limitar tamanho e caminhos. O NEXUS usa arquivos virtuais por projeto com validação própria. [Licença](https://github.com/qybaihe/bla/blob/main/LICENSE) |
| `BrighTO_Router-main` | Apache-2.0 na auditoria, gateway Rust com CI | Considerar ocupação de execução e limitar recursos. A coordenação permanece local. [Repositório](https://github.com/thusinh1969/BrighTO_Router) |
| `free-ai-router-master` | MIT declarado, sem texto de licença no ZIP inventariado | Distinguir descoberta de estimativas de franquia. [Repositório](https://github.com/ihuzaifashoukat/free-ai-router) |
| `free-llm-gateway-master` | Licença indeterminada na inspeção anterior | Observar uso de TTL e cache. Preservar somente cache de catálogo e conexões no NEXUS. [Repositório](https://github.com/MrFadiAi/free-llm-gateway) |
| `free-llm-proxy-router-main` | MIT na auditoria, implementação Go com testes | Separar período de recuperação, identidade da rota e tradução de solicitações. [Repositório](https://github.com/kaiser-data/free-llm-proxy-router) |
| `FreeLLM-Gateway-main` | Apache-2.0 e nenhum caminho de teste no ZIP inventariado. Página pública indisponível na consulta atual | Usar limites explícitos de admissão. A alternativa de emergência do projeto amplia o risco de cobrança. Revisão atual baseada no inventário anterior. |
| `freellmapi-extended-main` | MIT na auditoria, TypeScript com testes | Erros por rota e capacidades específicas. O protocolo MCP do projeto serviria como referência de integração futura. [Repositório](https://github.com/SeyhmusKaya/freellmapi-extended) |
| `freellmapi-main` | MIT na auditoria, CI com testes de SSE e fallback | Separar tentativa, janela de recuperação e sinais observados. [Repositório](https://github.com/tashfeenahmed/freellmapi) |
| `Hermes-router-main` | MIT na auditoria, CI e testes conhecidos | Recuperar contexto pertinente e filtrar modelos de modalidades especiais. [Repositório](https://github.com/Shaf2665/Hermes-router) |
| `llm-router-main` | MIT na auditoria, suíte ampla | Limitar etapas e dependências. Evitar introduzir um segundo gateway. [Repositório](https://github.com/ypollak2/llm-router) |
| `models.dev-dev` | MIT, licenças e gerador disponíveis localmente | Separar catálogo padronizado e condições da credencial. A normalização do NEXUS é própria e lê APIs operacionais diretamente. [Repositório](https://github.com/anomalyco/models.dev) |
| `quantum-free-router-main` | MIT na auditoria, exemplos e scripts, nenhum teste no ZIP | Validar URLs e configuração explícita. O runtime independente é dispensável no escopo local. [Repositório](https://github.com/Zanshin15/quantum-free-router) |
| `rea-main` | MIT na raiz da auditoria, avisos próprios em fixtures e terceiros | Fronteira explícita de sessão e ferramentas. O NEXUS limita as ferramentas ao projeto. [Licença](https://github.com/morluto/rea/blob/main/LICENSE) |
| `VansRouter-main` | MIT na auditoria, fork com testes e releases | Isolar erros transitórios, tradução de eventos e disponibilidade. [Repositório](https://github.com/Vanszs/VansRouter) |
| `free-api-catalogs` | Coleção local com MIT, CC0, CC BY e fontes com licença indeterminada | Preservar procedência e idade. O estado comercial de catálogos públicos é informativo. |

A reconstrução tem código próprio. Nenhuma dessas referências é dependência ou conteúdo redistribuído. O relatório registra licenças por referência e procedência da inspeção. A maturidade descrita usa sinais de código, testes e manutenção, sem homologação comparativa de CI.

## Revisão para o NEXUS CORE

O frontend instalado usa HTML, CSS e JavaScript nativos, entregues pelo mesmo processo Python. A atualização usa `dialog`, `details`, navegação por hash, ícones próprios, CSS responsivo e desenho nativo do grafo. O catálogo usa paginação da API. Tailwind, shadcn/ui, Radix, Magic UI e Aceternity foram considerados para componentes e temas. Adotá-los nesta versão exigiria ampliar a cadeia de build ou introduzir React. A animação discreta cabe em CSS, o grafo é de leitura e o editor atual lida com texto. Motion, React Flow, Monaco, CodeMirror e TanStack Virtual ficaram fora do runtime. O Markdown mantém um subconjunto implementado com nós de texto e controles nativos.

- A cópia local MIT de models.dev foi revisitada para confrontar o catálogo de capacidades e preços com sua fonte. O NEXUS mantém dados declarados e resultados observados por conta em campos próprios. A biblioteca usa os metadados do catálogo operacional existente. [models.dev](https://github.com/anomalyco/models.dev)
- Os repositórios públicos 9router e llm-router, ambos MIT, foram consultados sobre despacho, alternativas e consumo. No CORE, o roteamento permanece no gateway existente. O scheduler e os checkpoints locais cuidam de integridade do plano e coordenação. [9router](https://github.com/decolua/9router) · [llm-router](https://github.com/ypollak2/llm-router)
- O inventário original, a auditoria anterior e as licenças presentes nos catálogos locais continuam sendo a evidência para as demais referências. A revisão CORE não reexecutou o CI nem reinspecionou ZIPs ausentes. As referências são inspiração arquitetural. Nenhum código de terceiros ou pacote de UI foi incorporado.
