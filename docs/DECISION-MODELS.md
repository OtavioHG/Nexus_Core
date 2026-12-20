# NEXUS Decision Engine — Pesquisa de Modelos Especializados e Arquitetura Híbrida

## 1. Arquitetura Híbrida e 4 Níveis Configuráveis

O **NEXUS Decision Engine** (`nexus2/decision_engine.py`) combina mecanismos locais determinísticos com adaptadores opcionais para modelos externos especializados de decisão (OpenRouter Decisions / System One).

| Nível | Comportamento | Chamada externa de decisão |
|---|---|---|
| `LOW` | Decisões simples e econômicas. Prioriza rotas locais/gratuitas e menor latência. | **Nunca** (100% local determinístico) |
| `MEDIUM` | Decisões intermediárias equilibrando custo, capacidade, saúde e latência. | Apenas quando complexidade >= 2, múltiplas opções elegíveis e modelo configurado |
| `HIGH` | Tarefas complexas (código, arquitetura, múltiplas dependências). Pondera raciocínio e contexto. | Opcional quando há >= 2 opções elegíveis e modelo autorizado |
| `EXTRA_HIGH` | Tarefas críticas ou de elevada complexidade. Prioriza capacidade máxima, raciocínio, contexto e qualidade observada. | Opcional quando autorizado, sempre com validação local e política financeira ativa |

> **Princípio de operação**: mecanismos locais são usados sempre que suficientes. A integração externa é 100% opcional — o NEXUS opera integralmente sem nenhum modelo especializado configurado ou quando o endpoint externo falha ou expira.

---

## 2. Investigação dos Modelos Especializados Candidatos

Os modelos abaixo pertencem ao ecossistema de **modelos System One / OpenRouter Decisions**, que em vez de gerar texto livre, avaliam um estado estruturado frente a perguntas tipadas (`choice`, `noul`, `score`, `multi_choice`, `box`) e retornam probabilidades calibradas.

- **Endpoint de produção OpenRouter**: `POST /api/v1/decisions` (com fallback automático para o endpoint legado `POST /api/alpha/decisions` em caso de HTTP 404/405).
- **Descoberta dinâmica no catálogo**: `GET /api/v1/models?output_modalities=decisions`.
- **Diferenciação de contratos**: **não** presumimos que todos suportam as mesmas primitivas. Modelos voltados a *behavior scoring* binário (`noul`), como a família **Respan Span**, recebem avaliação por perguntas `noul` por candidato em vez de `choice` arbitrário.

### Matriz consolidada dos 17 candidatos + 3 modelos gratuitos verificados

| Modelo | ID de catálogo | Faixa de preço | Primitivas suportadas | Multimodal | Status no NEXUS | Observações técnicas |
|---|---|---|---|---|---|---|
| **Perplexity Decider Flash V1.3** | `perplexity/pplx-decider-flash-v1.3:free` | Gratuito (`:free`) | `choice`, `noul`, `score` | Não | Verificado (prioritário) | Rápido, gratuito e compatível com `choice` |
| **Perplexity Decider V1.3** | `perplexity/pplx-decider-v1.3:free` | Gratuito (`:free`) | `choice`, `noul`, `score` | Não | Verificado (prioritário) | Variante completa gratuita |
| **Ant Digital LingDT Decision Fast 1.0** | `antdigital/lingdt-decision-fast-1.0:free` | Gratuito (`:free`) | `choice`, `noul`, `score` | Não | Verificado (prioritário) | Baixa latência, gratuito |
| **Respan Span-01 Lite Free** | `respan/span-01-lite:free` | Gratuito (`:free`) | `noul` | Não | Catálogo | Focado em pontuação binária de comportamento (`noul`); adaptador converte para avaliação `noul` |
| **Respan Span-01 Lite** | `respan/span-01-lite` | Pago | `noul` | Não | Catálogo | Versão paga leve para guardrails/spans |
| **Respan Span-01** | `respan/span-01` | Pago | `noul` | Não | Catálogo | Open-weight para avaliação de traces (`noul`) |
| **Respan Span-02** | `respan/span-02` | Pago | `noul`, `choice` | Sim | Catálogo | Sucessor multimodal (texto + imagem) |
| **LiquidAI d1-ultra** | `liquid/d1-ultra` | Pago | `choice`, `noul`, `score`, `multi_choice` | Sim | Catálogo | Modelo omnimodal de alta precisão (System One) |
| **TypeSafe Jev 1.13** | `typesafe/jev-1.13` | Pago (input) | `choice`, `noul`, `score`, `multi_choice`, `box` | Sim | Catálogo | Modelo de referência System One; cobrança apenas por tokens de entrada |
| **TypeSafe Jev 1.14** | `typesafe/jev-1.14` | Pago (input) | `choice`, `noul`, `score`, `multi_choice`, `box` | Sim | Catálogo | Evolução do Jev 1.13 com probabilidades calibradas |
| **ScaleDown Classify-1** | `scaledown/classify-1` | Pago | `choice`, `noul`, `score` | Não | Catálogo | Compatível com contrato Jev/Decisions; ótimo para detecção de loops e roteamento |
| **Microsoft Decision-1** | `microsoft/decision-1` | Pago | `choice`, `noul`, `score` | Não | Catálogo | Compacto de baixa latência para decisões operacionais |
| **Cloudflare Clef** | `cloudflare/clef` | Pago | `choice`, `noul`, `score` | Não | Catálogo | Modelo aberto compatível com Jev/Decisions |
| **Cloudflare Clef Flash** | `cloudflare/clef-flash` | Pago | `choice`, `noul`, `score` | Não | Catálogo | Variante ultrarrápida para roteamento |
| **Cloudflare Clef Omni** | `cloudflare/clef-omni` | Pago | `choice`, `noul`, `score` | Sim | Experimental | Validar disponibilidade ativa no catálogo antes de uso |
| **Upstage Solar Decide** | `upstage/solar-decide` | Pago | `choice`, `noul`, `score` | Não | Catálogo | Grande janela de contexto (até 512k tokens) |
| **Upstage Solar Decide Flash** | `upstage/solar-decide-flash` | Pago | `choice`, `noul`, `score` | Não | Experimental | Variante rápida; validar disponibilidade ativa no catálogo |
| **OpenAI GPT-6 Luna Decisions** | `openai/gpt-6-luna-decisions` | Pago | `choice`, `noul`, `score`, `multi_choice` | Não | Experimental | Exige autorização financeira explícita e presença no catálogo |
| **Together Tev1 4B Experimental** | `together/tev1-4b-experimental` | Desconhecido | `choice`, `noul` | Não | Experimental | Modelo compacto experimental de 4B; desabilitado por padrão |
| **Jared Palmer Kev 4B** | `jaredpalmer/kev-4b` | Desconhecido | `choice`, `noul` | Não | Experimental | Modelo compacto experimental de 4B; desabilitado por padrão |

---

## 3. Extensibilidade por Adaptadores

Novos provedores ou protocolos de modelos de decisão podem ser conectados implementando a interface `DecisionAdapter` em `nexus2/decision_engine.py` e registrando-os em `ADAPTERS.register(meu_adaptador)`:

- `supports(provider, model_id, primitive)`
- `build_request(model_id, metrics, primitive)`
- `parse_response(data, options, primitive)`

Toda recomendação externa é **sempre validada localmente** contra a lista de candidatos já aprovados pelas políticas financeiras, cotas e privacidade do NEXUS. Texto da tarefa, arquivos do projeto e credenciais nunca são enviados ao motor de decisão externo.
