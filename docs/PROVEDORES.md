# Matriz de provedores

O gateway usa chat compatível com OpenAI, a API Messages da Anthropic e as rotas nativas de metadados de Gemini e Ollama. Campos de raciocínio ficam fora da resposta exibida. Ferramentas e resposta JSON exigem suporte identificado para o modelo. Quando faltam dados de capacidade, o cadastro manual permite informar o contrato conhecido da rota.

| Integração | Descoberta | Chat e streaming | Ferramentas e JSON | Base padrão e fonte |
|---|---|---|---|---|
| OpenRouter | GET `/api/v1/models` | Chat compatível | Metadados de parâmetros por rota | `openrouter.ai/api/v1` · [API pública](https://openrouter.ai/api/v1/models) |
| Groq | GET `/openai/v1/models` | Chat compatível | Capacidades informadas ou cadastro | `api.groq.com/openai/v1` · [Modelos](https://console.groq.com/docs/models) |
| NVIDIA NIM | GET `/v1/models` quando disponibilizado | Chat compatível | Capacidades informadas ou cadastro | `integrate.api.nvidia.com/v1` · [Modelos](https://docs.api.nvidia.com/nim/reference/models-1) |
| Gemini | GET nativo paginado `/v1beta/models` | Chat compatível | Ferramentas e JSON para modelos de texto elegíveis | `generativelanguage.googleapis.com/v1beta/openai` · [Compatibilidade](https://ai.google.dev/gemini-api/docs/openai) |
| OpenAI | GET `/v1/models` | Chat compatível | Cadastro de capacidades por ID conforme o endpoint | `api.openai.com/v1` · [Chat](https://platform.openai.com/docs/api-reference/chat/create) |
| Anthropic | GET paginado `/v1/models` | Messages e SSE nativos | Ferramentas nativas. JSON no chat via contrato comum está pendente | `api.anthropic.com/v1` · [SSE nativo](https://platform.claude.com/docs/en/build-with-claude/streaming) |
| DeepSeek | GET `/v1/models` | Chat compatível | Capacidades informadas ou cadastro | `api.deepseek.com/v1` · [API](https://api-docs.deepseek.com/) |
| MiniMax | GET `/v1/models`, catálogo oficial se a operação estiver indisponível | Chat compatível | Ferramentas quando declaradas. Continuação de raciocínio entre turnos ainda requer homologação | `api.minimax.io/v1` · [API compatível](https://platform.minimax.io/docs/api-reference/text-openai-api) |
| Kimi | GET `/v1/models` quando disponibilizado | Chat compatível | Capacidades informadas ou cadastro | `api.moonshot.ai/v1` · [Plataforma](https://platform.moonshot.ai/docs) |
| Mistral | GET `/v1/models` | Chat compatível | Ferramentas pelas capacidades de modelo. JSON por parâmetros ou cadastro | `api.mistral.ai/v1` · [Modelos](https://docs.mistral.ai/api/endpoint/models) |
| Cerebras | GET `/v1/models` | Chat compatível | Capacidades informadas ou cadastro | `api.cerebras.ai/v1` · [Modelos](https://inference-docs.cerebras.ai/api-reference/models/list-models) |
| Together AI | GET `/v1/models` | Chat compatível | Capacidades informadas ou cadastro | `api.together.ai/v1` · [Compatibilidade](https://docs.together.ai/docs/inference/openai-compatibility) |
| Hugging Face | GET `/v1/models` | Chat compatível | Metadados ou cadastro | `router.huggingface.co/v1` · [Inference Providers](https://huggingface.co/docs/inference-providers/en/index) |
| Ollama | GET nativo `/api/tags` | Chat compatível | Ferramentas se declaradas na listagem | `127.0.0.1:11434/v1` · [API compatível](https://docs.ollama.com/api/openai-compatibility) |
| LM Studio | GET `/v1/models` | Chat compatível | Cadastro de capacidades por ID | `127.0.0.1:1234/v1` · [API compatível](https://lmstudio.ai/docs/developer/openai-compat) |
| HTTPS personalizado | GET `/models` na base, com cadastro manual disponível | Chat compatível | Por contrato declarado | Informe a base HTTPS pública do operador |
| Runtime local personalizado | GET `/models` na base, com cadastro manual disponível | Chat compatível | Por contrato declarado | Informe loopback HTTP com porta explícita |

**Testar conexão** agenda uma leitura de catálogo. No OpenRouter, a descoberta também confirma a credencial por um GET autenticado antes de consultar os modelos. [Metadados da chave OpenRouter](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-key)

 Alguns catálogos são públicos e uma listagem bem-sucedida confirma o endpoint, os dados de descoberta e, quando a API exigir, o acesso a essa listagem. A inferência confirma a permissão real para o modelo escolhido. O NEXUS diferencia 401, 402, 403, 404, 429, 5xx, DNS, timeout, conexão, TLS, protocolo, saída vazia e interrupção de stream.

## Bloqueio de possíveis cobranças

| Configuração | Comportamento |
|---|---|
| Ativada | Admite custo zero verificado, declaração manual gratuita, modelos locais reconhecidos e franquia com disponibilidade e custo zero verificáveis. Bloqueia pago, desconhecido, custo variável sem garantia e franquia esgotada com possibilidade de cobrança. |
| Desativada | Admite rotas disponíveis, incluindo franquia, custo desconhecido, créditos e cobrança. A interface indica que a conta pode ser cobrada. |

A configuração é independente por provedor cadastrado. Novos cadastros começam com o bloqueio desativado. A atualização conserva as escolhas anteriores. Com o bloqueio desativado, os dados financeiros orientam a seleção automática e permanecem informativos.

**Editar classificação de custo** oferece **Automático**, **Gratuito**, **Pago** e **Desconhecido**. A declaração tem prioridade e fica vinculada ao cadastro, à identidade local da credencial com o endpoint e ao ID real do modelo. Trocar chave inicia um novo escopo. Recolocar a chave anterior recupera as declarações daquele escopo. Selecionar **Automático** remove a declaração. Um indicador sinaliza divergências com evidências recentes. A declaração gratuita autoriza a chamada no NEXUS e o provedor pode aplicar sua própria cobrança.

O OpenRouter informa preços no catálogo e disponibiliza plano e limite da chave no endpoint autenticado de metadados. O NEXUS inclui teto de preço zero nas chamadas protegidas elegíveis pela evidência automática. [Rotas gratuitas](https://openrouter.ai/collections/free-models/) · [Preço máximo e fallback](https://openrouter.ai/docs/guides/routing/provider-selection) · [Metadados da chave](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-key)

A Groq publica preços para Developer e condições separadas para o plano Free. Quando a tabela oficial contém o ID da rota e a chave não informa o plano, o catálogo exibe custo variável e a tarifa publicada quando disponível. Na NVIDIA, a oferta pública de endpoints gratuitos e a listagem de modelos não revelam a cobertura da chave em uso. Sem metadados conclusivos, o custo continua desconhecido. [Preços Groq](https://console.groq.com/docs/models.md) · [Planos Groq](https://console.groq.com/docs/billing-faqs) · [Catálogo NVIDIA](https://build.nvidia.com/explore)

Quando a Groq devolve os contadores de requisições e tokens na resposta, o painel do provedor exibe a observação recente. Esses limites técnicos são informações operacionais de volume. [Cabeçalhos de limite Groq](https://console.groq.com/docs/rate-limits#rate-limit-headers)

A instância confia nos runtimes locais selecionados pelo operador. O Ollama pode publicar modelos que encaminham requisições à nuvem. A descoberta identifica modelos remotos pela rota e pela convenção de nomes, e a proteção usa os dados recentes da listagem. Use `OLLAMA_NO_CLOUD=1` no runtime quando precisar garantir operação local entre alterações externas de tags. Servidores genéricos de loopback podem encaminhar chamadas, portanto a política os classifica por custo desconhecido e exige permitir inferência remota. [Metadados do Ollama](https://github.com/ollama/ollama/blob/main/api/types.go) · [Configuração de nuvem](https://github.com/ollama/ollama/blob/main/docs/faq.mdx)

**Homologação.** O transporte e os casos principais passaram com fornecedores de teste. A matriz descreve capacidades implementadas, condicionadas à configuração e às APIs, com a validação observada em [VALIDACAO.md](VALIDACAO.md).
