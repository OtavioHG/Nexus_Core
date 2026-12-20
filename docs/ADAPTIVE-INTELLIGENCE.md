# NEXUS CORE 2.2.0 · Adaptive Intelligence

Esta versão mantém a aplicação local Python/SQLite, o catálogo financeiro, o chat SSE, o Agents Studio, os projetos e o Execution Center. A migração para schema 5 acrescenta políticas por credencial, reservas de chamadas, checkpoints, histórico de inferência e cópias dos artefatos produzidos.

## Auditoria do incidente

O cenário de regressão reproduz falhas de truncamento em execuções híbridas com SSE simulado. O agendador anterior bloqueava tarefas dependentes após falha definitiva. A recuperação adaptativa trata esse cenário.

## Configurar e operar

1. Abra **Agents Studio**, edite um perfil e selecione **Modelo preferencial**. Em **Roteamento adaptativo e tokens**, os campos em branco herdam as preferências globais quando estas existem.
2. Escolha **Fixo** para manter uma rota por tarefa, **Fallback** para começar pela rota preferencial e tentar alternativas em caso de falha, **Adaptativo** para ordenar as rotas antes da primeira chamada ou **Automático** para incluir o catálogo dos provedores autorizados e, opcionalmente, consultar o Decider. A troca exige a autorização do perfil ou da configuração global herdada e permanece subordinada ao interruptor global de alternativas. Informe os IDs dos provedores e as rotas alternativas. A mudança entre provedores de uma tarefa exige também a permissão do projeto. Uma equipe importada com políticas adaptativas começa com a troca desabilitada para os perfis importados.
3. Defina **Recuperação no mesmo modelo** quando quiser retomar automaticamente ou aguardar um cooldown. O padrão preserva as rotas e a recuperação manual dos perfis legados. Defina os limites de entrada, saída e raciocínio. Orçamentos de tarefa, agente e execução abrangem os turnos de ferramenta, as novas tentativas e o Decider. Um limite individual de tarefa pode apertar o valor herdado. Os limites diários e mensais das chaves contam solicitações no calendário UTC, a partir da ativação do limite.
4. Em **Provedores**, expanda **Política da chave**. A classificação Sim, Não ou Desconhecido sobre cotas e créditos é declarativa. Um campo em branco conserva a política existente. As restrições por chave e modelo se acumulam. A classificação financeira manual continua disponível na biblioteca. A restrição financeira da rota preferencial acompanha a recuperação.
5. Na biblioteca, abra **Disponibilidade**. **Consultar metadados** usa o catálogo recente ou a consulta individual da Groq. **Enviar microteste** exige permissão de inferência na política da chave e passa pela mesma barreira financeira. Um teste válido registra disponibilidade observada. O resultado e o prazo de expiração são específicos ao modelo, à conta e à revisão da credencial.
6. No **Execution Center**, abra a tarefa para ver a rota preferencial e a utilizada, chamadas e limites, falhas, dependências, checkpoints e arquivos. **Consultar diagnóstico** e **Exportar registros** incluem a sequência completa da tarefa. **Pausar**, **Cancelar**, **Editar**, **Alterar modelo**, **Repetir** e **Retomar** agem na tarefa selecionada. Ao recuperar uma dependência, o agendador libera descendentes bloqueados e mantém os checkpoints das tarefas já validadas. Repetir uma tarefa concluída é uma ação explícita. A consolidação e os dependentes que já concluíram preservam seus próprios checkpoints.

### Decisões e capacidades verificadas

| Candidato | Integração verificada na documentação |
|---|---|
| Perplexity Decider Flash V1.3 | OpenRouter `perplexity/pplx-decider-flash-v1.3:free`, com decisões estruturadas. [Catálogo e endpoint](https://openrouter.ai/perplexity/pplx-decider-flash-v1.3:free) |
| Perplexity Decider V1.3 | OpenRouter `perplexity/pplx-decider-v1.3:free`, com decisões estruturadas. A Perplexity também publica um endpoint próprio e pesos abertos. [OpenRouter](https://openrouter.ai/perplexity/pplx-decider-v1.3:free) · [Perplexity](https://www.perplexity.ai/en-GB/hub/blog/perplexity-decider) |
| Ant Digital LingDT Decision Fast 1.0 | OpenRouter `antdigital/lingdt-decision-fast-1.0:free`, apresentado como modelo de decisão com suporte ao protocolo do provedor. [Catálogo](https://openrouter.ai/antdigital/lingdt-decision-fast-1.0:free) · [Protocolo Decisions](https://openrouter.ai/docs/guides/features/decisions) |
| NVIDIA NIM Decider | O NIM documenta uma variante com esquema de decisões. O adaptador da 2.2 usa o endpoint OpenRouter e os três IDs acima. [NVIDIA NIM](https://build.nvidia.com/perplexity-ai/pplx-decider-v1-3/modelcard) |

Para habilitar, informe a integração OpenRouter e o ID exato em **Configurações → Roteamento adaptativo e tokens → Modelo de decisão** e atualize o catálogo da integração. Uma resposta especializada só pode recomendar uma das opções previamente elegíveis. Ela recebe indicadores operacionais e identificadores temporários de opções. O texto da tarefa, arquivos e saldo da conta ficam na instância. O NEXUS valida a escolha e aplica novamente as políticas antes de inferir. Chamadas especializadas ficam restritas a decisões de maior complexidade com múltiplas opções. Erros, respostas recusadas e escolhas fora da lista usam a ordenação local.

## Arquitetura

| Componente | Implementação |
|---|---|
| Adaptive Model Router e Decision Engine | `adaptive.py` determina candidatos e registra critérios e justificativas. A ordenação local considera compatibilidade, custo efetivo, contexto, saída, sinais de cota, complexidade, latência e sucessos ou falhas observados. |
| Model Capability Registry e Provider Health Monitor | `model_capabilities.py`, `router.py` e `gateway.py` usam identificadores exatos, capacidades do catálogo, observação de chamadas e cooldowns por rota ou credencial. |
| API Policy Manager e Financial Policy Guard | `api_policy.py`, `finance.py` e `Gateway.authorize_dispatch` aplicam permissões e limites junto ao despacho. Classificação financeira continua independente de evidências de inferência. |
| MicroProbe Engine | `probe.py` combina metadados, inferência explícita, cache persistente, deduplicação e cooldown. |
| Token Intelligence, Context Manager e Execution Telemetry | `token_intelligence.py` reserva entrada estimada e saída máxima em uma transação, consolida uso informado e reduz referências opcionais. A informação estruturada das ferramentas entra na estimativa. Código escrito fica acessível por caminho e revisão. |
| Recovery Engine, Checkpoint Manager e Execution Scheduler | `adaptive.py`, `agents.py` e `workspace.py` mantêm o DAG, persistem tentativas e efeitos, guardam respostas parciais limitadas, retomam após reinício e reabrem dependências. A pausa cooperativa da execução inteira segue disponível. |

## Validação

Os 45 testes da 2.1 foram preservados, com as asserções de versão e schema atualizadas. A suíte ampliada cobre HTTP 429 com cooldown persistido até o próximo despacho, cota esgotada, autenticação, HTTP 503, conexão, timeout, contexto, saída vazia truncada, orçamento, permissões financeiras e de privacidade, campos opcionais, falhas do planejador e do desenvolvedor, Decider indisponível ou inválido, independência do DAG, controle individual, reinicialização normal e encerramento forçado de processo. O teste de encerramento forçado confirma que a chamada sem retorno continua registrada com consumo desconhecido, e que uma gravação repetida reutiliza o efeito persistido. A suíte tem 56 testes. A inspeção de tarefa e os ajustes de tokens foram exercitados no DOM com o handler HTTP de produção em memória. O axe-core passou nas regras selecionadas de nomes acessíveis, rótulos, ARIA e landmarks.

### Aceitação da calculadora

| Papel | Provedor e identificador usados na simulação |
|---|---|
| Planejador | OpenRouter `qwen/qwen3.5-27b`. O mesmo modelo foi usado na consolidação. [Catálogo oficial](https://openrouter.ai/qwen/qwen3.5-27b) |
| Desenvolvedor | Groq `openai/gpt-oss-20b`. [Catálogo oficial](https://console.groq.com/docs/model/openai/gpt-oss-20b) |
| Revisor | NVIDIA `nvidia/nemotron-3-super-120b-a12b`. [Referência do endpoint](https://docs.api.nvidia.com/nim/reference/nvidia-nemotron-3-super-120b-a12b-infer) |
| Testador e alternativa autorizada do desenvolvedor | Groq `openai/gpt-oss-120b`. [Catálogo oficial](https://console.groq.com/docs/model/openai/gpt-oss-120b) |

- **Normal.** Os quatro papéis e a consolidação concluíram. A suíte externa executou sete testes a partir dos arquivos exportados.
- **Fallback autorizado.** O desenvolvedor gravou o README antes de receber `length` durante a geração do código. O NEXUS registrou o uso informado e transferiu a tarefa de 20B para 120B na Groq. O mesmo fluxo continuou para revisão, testes e consolidação. A suíte externa executou sete testes.
- **Fallback desabilitado.** O desenvolvedor terminou com `output_truncated`, com o README preservado. Nenhum modelo alternativo foi chamado. Revisão, testes e consolidação ficaram bloqueados.

As respostas e os arquivos fornecidos durante a execução vieram de uma fixture determinística. O NEXUS executou o agendamento, o despacho pelo adaptador, a análise de streaming, a validação dos checkpoints, as ferramentas e a exportação. O Python de um subprocesso executou os testes dos arquivos exportados.

```bash
python -m unittest discover -v
NEXUS_CALCULATOR_EVIDENCE=docs/evidencias python -m unittest tests.test_adaptive.AdaptiveTest.test_calculator_normal_fallback_authorized_and_disabled -v
NEXUS_JSDOM=/caminho/para/jsdom node tests/frontend.mjs
```

### Desempenho e comparação

| Área | CORE 2.1 | CORE 2.2 |
|---|---|---|
| Roteamento de agentes | Seleção automática legada ou uma rota manual por agente | Preferência, alternativas autorizadas e quatro estratégias |
| Tokens | Limite de saída por perfil e uso de tarefas concluídas | Reserva de entrada e saída, uso por tentativa e orçamentos por tarefa, agente e execução |
| Falhas e reinício | Tarefa interrompida ou definitiva e retomada pelo histórico | Continuação ou troca autorizada, cooldown persistido e retomada de checkpoints após reinício |
| Contas e cobrança | Bloqueio por provedor e classificação manual | Mesmas classificações com permissões por credencial e modelo, limites de chamadas e disponibilidade observada |
| Inspeção e exportação | Tarefa expansível e ZIP com arquivos disponíveis | Diagnóstico individual, decisões nas tentativas, controles por tarefa e versões persistidas dos artefatos |

O benchmark usa o mesmo AMD Ryzen 3 2200G, Python 3.14.10, SQLite 3.55.0 e transportes simulados para as duas versões. São 50 amostras para catálogo e chat, dez para `doctor` e cinco execuções de oito especialistas mais consolidação por nível de paralelismo. Cada chamada de agente espera 25 ms na fixture.

| Medida | CORE 2.1.0 | CORE 2.2.0 |
|---|---:|---:|
| Inicialização de App e SQLite, ms | 7,57 | 10,84 |
| doctor em processo novo, p50 ms | 164,01 | 168,03 |
| RSS em repouso, MiB | 42,38 | 42,80 |
| RSS de pico, MiB | 46,60 | 47,54 |
| Catálogo, p50 ms | 1,67 | 1,73 |
| Chat SSE, p50 ms | 10,70 | 10,43 |
| Chat concorrente, requisições/s | 116,60 | 123,90 |
| DAG, 1 em paralelo, p50 ms | 372,62 | 466,45 |
| DAG, 4 em paralelo, p50 ms | 161,31 | 222,99 |
| DAG, 8 em paralelo, p50 ms | 136,02 | 220,84 |

A persistência adicional tem custo mensurável, especialmente em tarefas muito curtas executadas em paralelo. A diferença de memória residente em repouso ficou abaixo de 1 MiB. Rede, renderização do navegador e CPU em repouso ficam fora desta medição. [Amostras e p95](benchmark-adaptive.json)

## Atualização, backup e rollback

1. Encerre a instalação em uso e gere um backup criptografado antes de migrar. Guarde o arquivo e a senha separadamente.
2. Execute o atualizador com o mesmo `--prefix`. O instalador prepara uma nova pasta e muda o marcador de forma atômica. O código instalado anteriormente permanece disponível.
3. Use `doctor` ou `serve` com o diretório de dados que deseja migrar. A migração do SQLite é aditiva. Confira as rotas e a nova política de troca em um projeto antes de autorizar o fallback.

```bash
nexus backup /caminho/privado/nexus-antes-2.2.nxb
python3 install.py update --prefix /caminho/nexus
/caminho/nexus/nexus --data /caminho/dados doctor
/caminho/nexus/nexus --data /caminho/dados serve
```

Para reverter, encerre a instância, preserve os dados criados após a atualização em um backup separado e selecione a instalação anterior. Restaure o backup **anterior à migração** em uma pasta nova usando a versão anterior. O schema 5 requer a 2.2 ou posterior.

```bash
python3 install.py rollback --prefix /caminho/nexus
/caminho/nexus/nexus restore /caminho/privado/nexus-antes-2.2.nxb /caminho/dados-restaurados
/caminho/nexus/nexus --data /caminho/dados-restaurados doctor
```

A instalação e o rollback foram testados em um prefixo isolado, incluindo integridade referencial e funcionamento do cofre.

## Limitações verificadas

- Inferência autenticada em Groq, NVIDIA e OpenRouter e cobrança real ficaram fora da execução deste trabalho. Os identificadores foram verificados nas referências dos provedores. Para homologar, configure as três chaves autorizadas, atualize os catálogos e confira cada identificador para a conta. A equipe e o projeto precisam autorizar explicitamente os modelos e as permissões financeiras aplicáveis. Reproduza primeiro a calculadora com os orçamentos definidos. A presença pública de um modelo ou o sucesso de um microteste, isoladamente, não comprovam gratuidade para a chave.
- A suíte de navegador encontrou um bloqueio de sandbox. O Chromium encerrou em `sandbox_host_linux.cc:41` com `Operation not permitted`. O ambiente também negou o bind TCP de loopback. A verificação em DOM e pela ponte HTTP em memória passou. Para validar geometria, teclado e contraste renderizados localmente, execute `node tests/frontend.mjs --browser` com Playwright e Chromium compatíveis.
- A janela usa estimativa conservadora de bytes serializados. Um provedor pode contabilizar mais tokens que a reserva, especialmente com instruções próprias e raciocínio interno. A aplicação contabiliza o uso informado após a chamada e mantém a reserva quando o consumo não é devolvido. Os limites locais de chamadas contam despachos e não consultam faturamento em tempo real.
- A divisão determinística atua sobre enunciados com seções e dentro dos limites do DAG. A continuação textual automática pede o trecho restante para respostas simples. Blocos de arquivos incompletos e respostas estruturadas precisam de uma nova resposta válida. Arquivos não são reduzidos para caber no contexto. A verificação dos agentes continua limitada à sintaxe e aos registros das ferramentas. Execução de testes funcionais ocorreu fora do NEXUS.
- Idempotência abrange criação, atualização e notas virtuais com a mesma operação registrada. Se uma requisição externa já saiu e o processo termina, a cobrança e a continuidade no provedor são desconhecidas. O próximo despacho pode fazer outra inferência autorizada. A saúde agregada dos provedores permanece em memória. Checkpoints, tentativas observadas, cooldown agendado e arquivos permanecem no SQLite.
- As exportações removem as credenciais cadastradas e formatos comuns de chaves. Evite incluir senhas ou segredos arbitrários em prompts ou arquivos, pois valores sem um formato reconhecível não são detectáveis apenas pelo texto. A exportação histórica de artefatos produzidos antes da 2.2 usa o arquivo atual do projeto quando disponível.
